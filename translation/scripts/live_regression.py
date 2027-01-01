"""Run one or more public studies with a pinned, temporary llama.cpp server on Linux."""

import argparse
import hashlib
import json
import os
import platform
import re
import secrets
import shutil
import signal
import socket
import subprocess
import tarfile
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

import httpx

from scripts import benchmark_checkpoint, public_benchmark
from scripts.inference import BUILD, SERVER, WEIGHTS, cache_root, cpu_threads

SLOTS = 2
SLOT_CONTEXT = 16384


def freeze(target: Path):
    """Copy only code and public fixtures. Fingerprint the bytes the worker will load."""
    source = Path(__file__).resolve().parents[1]
    root = target / "translation"
    for pattern in ("scripts/*.py", "src/scisvc/**/*.py", "tests/fixtures/*.json", "uv.lock"):
        for path in source.glob(pattern):
            destination = root / path.relative_to(source)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, destination)
    (target / "tests").mkdir()
    shutil.copyfile(
        source.parent / "tests/translation-papers.json", target / "tests/translation-papers.json"
    )
    digest = hashlib.sha256()
    for path in sorted(target.rglob("*")):
        if path.is_file():
            digest.update(path.relative_to(target).as_posix().encode() + b"\0")
            digest.update(hashlib.sha256(path.read_bytes()).digest())
    return root, digest.hexdigest()


def continuation(directory: Path, sample: dict, profile: dict, scratch: Path) -> Path:
    """Only a deliberate continuation of an interrupted local PDF, in a new directory."""
    if (directory / "paper.json").exists():
        raise ValueError("This paper already has a terminal receipt")
    identity = dict(profile, llama_cpp=BUILD, source_sha256=sample["sha256"], pages=sample["pages"])
    prior = json.loads((directory / "inference.json").read_bytes())
    if not isinstance(prior, dict) or any(prior.get(k) != v for k, v in identity.items()):
        raise ValueError("Study inputs or model settings changed")
    previous = scratch / "previous.json"
    shutil.copyfile(directory / "checkpoint.json", previous)
    benchmark_checkpoint.read(sample["sha256"], previous, resume=True)
    return previous


def timings(log: Path, *, model_requests: int | None = None) -> dict:
    """Compute per-slot rates, not a wall-clock throughput with overlapping requests."""
    totals = {}
    lines = log.read_text(errors="ignore")
    for stage, ms, count in re.findall(
        r"\|\s+(prompt eval|eval) time =\s*([\d.]+) ms /\s*(\d+) tokens",
        lines,
    ):
        samples = totals.setdefault(stage, [0, 0.0])
        samples[0] += int(count)
        samples[1] += float(ms)
    result = {
        stage.replace(" ", "_"): dict(
            tokens=count, tokens_per_slot_second=round(1000 * count / ms, 2)
        )
        for stage, (count, ms) in totals.items()
        if ms > 0
    }
    # These are measurements at slot release. They include reused prefixes
    # and can exclude the final sampled token. Provider usage stays separate.
    startup = re.search(
        r"(?m)^[\d.]+ I srv\s+load_model: initializing, n_slots = (\d+), n_ctx_slot = (\d+),",
        lines,
    )
    releases = re.findall(
        r"(?m)^[\d.]+ I slot\s+release: id\s+(\d+ \| task \d+) \| stop processing: "
        r"n_tokens = (\d+), truncated = ([01])$",
        lines,
    )
    if startup or releases:
        generations = re.findall(
            r"(?m)^[\d.]+ I slot\s+print_timing: id\s+(\d+ \| task \d+) \|\s+eval time =",
            lines,
        )
        matched = set(generations).intersection(key for key, _, _ in releases)
        result["context"] = {
            "slots": int(startup[1]) if startup else None,
            "tokens_per_slot": int(startup[2]) if startup else None,
            "model_requests": model_requests,
            "generations": len(generations),
            "releases": len(releases),
            "matched": len(matched),
            "max_tokens_at_release": max((int(count) for _, count, _ in releases), default=None),
            "truncated": sum(int(flag) for _, _, flag in releases),
        }
    return result


def check_context(metrics: dict, *, tokens_per_slot: int = SLOT_CONTEXT) -> None:
    context = metrics.get("context", {})
    if context.get("slots") != SLOTS or context.get("tokens_per_slot") != tokens_per_slot:
        raise ValueError("Could not verify the requested llama.cpp context")
    if context["truncated"] or (context["max_tokens_at_release"] or 0) > tokens_per_slot:
        raise ValueError("Model context truncated during the study")
    # Every newly dispatched call needs its own generation and release.
    # The log alone cannot distinguish lost pairs from a cache-only run.
    expected = context["model_requests"]
    if not (expected == context["generations"] == context["releases"] == context["matched"]) or (
        expected == 0 and ("eval" in metrics or "prompt_eval" in metrics)
    ):
        raise ValueError("Slot measurements disagree with task receipts")


def wait_ready(proc, port, token, model):
    with httpx.Client(
        base_url=f"http://127.0.0.1:{port}",
        timeout=1,
        trust_env=False,
        headers={"Authorization": "Bearer " + token},
    ) as client:
        deadline = time.monotonic() + 240
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise RuntimeError(f"llama.cpp exited during startup ({proc.returncode})")
            try:
                if client.get("/health").is_success:
                    models = client.get("/v1/models").raise_for_status().json()["data"]
                    if [item["id"] for item in models] != [model]:
                        raise RuntimeError("Unexpected model on the test port")
                    return
            except (httpx.ConnectError, httpx.TimeoutException):
                pass
            time.sleep(0.25)
    raise TimeoutError("llama.cpp did not become ready")


@contextmanager
def serve(root, archive, model, name, threads, *, tokens_per_slot: int = SLOT_CONTEXT):
    with tarfile.open(archive, "r:gz") as package:
        package.extractall(root, filter="data")
    binary = root / SERVER.name / "llama-server"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    token = secrets.token_urlsafe(48)
    key = root / "key"
    key.write_text(token + "\n")
    log = root / "inference.log"
    options = (
        "--offline --host 127.0.0.1 --cors-origins localhost --no-ui --poll 0 "
        f"--parallel {SLOTS} --ctx-size {SLOTS * tokens_per_slot} --no-context-shift "
        "--cache-ram 384 --ctx-checkpoints 4 "
        "--temp 0 --seed 405 --reasoning off"
    ).split()
    command = [
        *"setpriv --pdeathsig KILL --no-new-privs --".split(),
        binary,
        *options,
        "--model",
        model,
        "--port",
        str(port),
        "--api-key-file",
        key,
        "--alias",
        name,
        "--threads",
        str(threads),
    ]
    start = time.monotonic()
    with (
        log.open("wb") as stream,
        subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=stream,
            stderr=subprocess.STDOUT,
            env={"PATH": os.defpath, "HOME": str(root), "LD_LIBRARY_PATH": str(binary.parent)},
        ) as proc,
    ):
        try:
            wait_ready(proc, port, token, name)
            key.unlink()
            seconds = round(time.monotonic() - start, 2)
            print(f"{name} ready in {seconds}s, {threads} CPU threads", flush=True)
            yield port, token, seconds
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def main():
    import fcntl
    import resource

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, nargs="?")
    parser.add_argument("--engine", choices=list(WEIGHTS), required=True)
    parser.add_argument("--sample", nargs="+", choices=[*public_benchmark.PUBLIC_PAPERS, "holdout"])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--prepare-only", action="store_true", help="Cache the engine and any selected papers"
    )
    mode.add_argument("--resume-from", type=Path, metavar="INTERRUPTED_DIRECTORY")
    parser.add_argument("--threads", type=int, default=cpu_threads())
    parser.add_argument(
        "--tokens-per-slot",
        type=int,
        choices=(8192, SLOT_CONTEXT),
        default=SLOT_CONTEXT,
        help="Context for each of the two concurrent requests (default: %(default)s)",
    )
    args = parser.parse_args()
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        parser.error("The pinned CPU build requires x86-64 Linux")
    if not 1 <= args.threads <= cpu_threads():
        parser.error("Select a positive thread count within the available CPU quota")
    names = public_benchmark.cases(args.sample or [])
    if args.prepare_only:
        if args.output:
            parser.error("Preparation does not write a study")
    elif not args.output or args.output.exists() or not args.sample:
        parser.error("Provide a new directory and --sample for a fresh evaluation")
    else:
        if args.resume_from and len(names) != 1:
            parser.error("Select exactly one interrupted paper to continue")
        args.output = args.output.resolve()
        args.assets = Path(os.environ["SCISVC_TEST_ASSETS"]).resolve(strict=True)
        args.bwrap = Path(os.environ["SCISVC_TEST_BWRAP"]).resolve(strict=True)
    os.umask(0o077)
    cache = cache_root()
    cache.mkdir(parents=True, exist_ok=True)
    if cache.is_symlink() or cache.stat().st_uid != os.getuid() or cache.stat().st_mode & 0o077:
        parser.error("Use a private inference cache directory (mode 0700)")
    spec = WEIGHTS[args.engine]
    if args.prepare_only:
        for name in names:
            public_benchmark.original(name).fetch(cache)
        SERVER.fetch(cache)
        spec.fetch(cache)
        return
    with (cache / "server.lock").open("a") as lock, tempfile.TemporaryDirectory() as tmp:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.error("Another inference study is already using this cache")
        root = Path(tmp)
        frozen, source = freeze(root / "code")
        profile = dict(
            model=spec.name,
            model_sha256=spec.digest,
            binary_sha256=SERVER.digest,
            study_sha256=source,
            threads=args.threads,
            slots=SLOTS,
            tokens_per_slot=args.tokens_per_slot,
        )
        previous = None
        if args.resume_from:
            previous = continuation(
                args.resume_from, public_benchmark.PUBLIC_PAPERS[names[0]], profile, root
            )
        pdfs = public_benchmark.sources(names, cache, root)
        archive = SERVER.fetch(cache)
        model = spec.fetch(cache)
        args.model = spec.name
        start = time.monotonic()
        metrics = {}
        model_requests = None
        try:
            with serve(
                root, archive, model, spec.name, args.threads, tokens_per_slot=args.tokens_per_slot
            ) as (port, key, seconds):
                args.port = port
                profile.update(startup_seconds=seconds, resumed=bool(previous))
                model_requests = public_benchmark.evaluate(
                    args,
                    pdfs,
                    frozen=frozen,
                    model_key=key,
                    profile=profile,
                    previous=previous,
                )
        finally:
            if args.output.is_dir() and (root / "inference.log").exists():
                metrics = timings(root / "inference.log", model_requests=model_requests)
                metrics["study_seconds"] = round(time.monotonic() - start, 2)
                metrics["max_child_rss_kib"] = resource.getrusage(
                    resource.RUSAGE_CHILDREN
                ).ru_maxrss
                (args.output / "timings.json").write_text(json.dumps(metrics, indent=2))
                print(metrics, flush=True)
        # Keep the diagnostics and the original failure on an interrupted
        # study. A successful run must also prove the intended context.
        check_context(metrics, tokens_per_slot=args.tokens_per_slot)


if __name__ == "__main__":

    def terminate(signum, _frame):
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, terminate)
    signal.signal(signal.SIGHUP, terminate)
    main()
