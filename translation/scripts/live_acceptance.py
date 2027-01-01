"""Exercise a real loopback model, the service API, sandbox and delivered files."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import httpx

from scripts.test_support import reference_papers


@contextmanager
def session(args):
    command = [
        sys.executable,
        "-m",
        "scripts.local_session",
        "--model-port",
        str(args.port),
        "--model",
        args.model,
    ]
    if getattr(args, "model_key", None):
        command.append("--require-model-key")
    if args.pdf:
        command.extend(["--pdf", "--assets", str(args.assets), "--bwrap", str(args.bwrap)])
    if args.record_benchmark:
        checksum = hashlib.sha256(args.pdf.read_bytes()).hexdigest()
        command.extend(["--public-benchmark", checksum, str(args.output / "checkpoint.json")])
        if getattr(args, "previous", None):
            command.extend(["--previous-checkpoint", str(args.previous)])
    token = secrets.token_urlsafe(48)
    # A long CPU experiment must keep using the exact worker and fixtures it
    # began with, even as the checkout is edited for the next experiment.
    root = getattr(args, "frozen", None)
    if root:
        command = ["setpriv", "--pdeathsig", "TERM", "--", *command]
    env = dict(os.environ, PYTHONPATH=str(root / "src")) if root else None
    with subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, cwd=root, env=env
    ) as proc:
        try:
            proc.stdin.write(token + "\n")
            proc.stdin.close()
            server = json.loads(proc.stdout.readline())
            assert server["mode"] == "local-inference"
            with httpx.Client(
                base_url=server["url"],
                headers={"Authorization": "Bearer " + token},
                timeout=90,
                trust_env=False,
            ) as client:
                for _ in range(300):
                    try:
                        if client.get("/readyz").status_code == 200:
                            break
                    except httpx.ConnectError:
                        pass
                    time.sleep(0.1)
                else:
                    raise RuntimeError("Service did not become ready")
                assert client.get("/v1/session").raise_for_status().json()["providers"][0][
                    "models"
                ] == [args.model]
                yield client
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                proc.kill()


def evaluate_pdf(data, quality, requested, kind):
    import pymupdf

    with pymupdf.open(stream=data, filetype="pdf") as doc:
        mapping = quality["page_mapping"]
        assert doc.page_count == len(requested) and mapping == [
            {"source_page": source, "output_page": output}
            for output, source in enumerate(requested, 1)
        ]
        counts = []
        for page in doc:
            target = page.rect
            if kind == "bilingual":
                target.x0 = target.width / 2
            preview = page.get_pixmap(
                matrix=pymupdf.Matrix(0.5, 0.5), colorspace=pymupdf.csGRAY, alpha=False, clip=target
            )
            assert preview.width and preview.height and not preview.is_unicolor
            text = page.get_text(clip=target)
            counts.append(
                {
                    "source": requested[page.number],
                    "characters": len(text),
                    "han": len(re.findall(r"[\u3400-\u9fff]", text)),
                    "links": sum(target.intersects(link["from"]) for link in page.get_links()),
                }
            )
        assert sum(row["han"] for row in counts) > 0
        return counts


def observe(output, task, seconds):
    """A nonterminal sample from the public study. Never copy submission or session data."""
    from scisvc.models import TaskProgress, Usage

    record = {
        "observed_seconds": round(seconds, 2),
        "progress": TaskProgress.model_validate(task["progress"]).model_dump(exclude_none=True),
        "usage": Usage.model_validate(task["usage"]).model_dump(),
    }
    tmp = output / "last-observation.tmp"
    tmp.write_text(json.dumps(record, indent=2))
    tmp.replace(output / "last-observation.json")


def translate(client, order, output, prefix, model_key=None, *, resume=False, monitor=False):
    key = str(uuid4())
    start = time.monotonic()
    headers = {"Idempotency-Key": key}
    if model_key:
        headers["X-Provider-Key"] = model_key
    request = client.post("/v1/translations", headers=headers, json=order)
    task = request.raise_for_status().json()
    path = f"/v1/translations/{task['id']}"
    assert client.get(f"/v1/operations/{key}").raise_for_status().json()["task"]["id"] == task["id"]
    stage = None
    observed = None
    prior = 0
    while task["status"] in {"queued", "running"}:
        progress = task["progress"]
        assert progress["percent"] >= prior
        prior = progress["percent"]
        elapsed = time.monotonic() - start
        current = progress["stage"], int(prior // 5), int(elapsed // 60)
        snapshot = current, task["usage"]
        if monitor and snapshot != observed:
            observe(output, task, elapsed)
            observed = snapshot
        if current != stage:
            print(
                prefix,
                progress["stage"],
                prior,
                task["usage"]["model_requests"],
                round(elapsed, 2),
                flush=True,
            )
            stage = current
        time.sleep(2)
        task = client.get(path).raise_for_status().json()
    report = {
        k: task[k]
        for k in [
            "status",
            "usage",
            "quality",
            "source_sha256",
            "pages",
            "source_pages",
            "model",
            "available_outputs",
        ]
    }
    report["seconds"] = round(time.monotonic() - start, 2)
    report["files"] = {}
    receipt = output / (prefix + ".json")
    if task["status"] != "succeeded":
        report["error"] = task["error"]["code"]
        receipt.write_text(json.dumps(report, ensure_ascii=False, indent=2))
        if monitor:
            (output / "last-observation.json").unlink(missing_ok=True)
        print(prefix, report["error"], report["seconds"], flush=True)
        return False
    assert task["artifact_state"] == "available"
    if resume:
        assert task["usage"]["reused"] > 0
    else:
        assert task["usage"]["model_requests"] > 0 and not task["usage"]["reused"]
    assert set(task["available_outputs"]) == set(order["outputs"])
    assert task["progress"]["percent"] == 100
    for kind in task["available_outputs"]:
        artifact = client.get(path + "/artifacts/" + kind).raise_for_status()
        data = artifact.content
        digest = hashlib.sha256(data).hexdigest()
        assert (
            digest == artifact.headers["X-Content-SHA256"]
            and artifact.headers["cache-control"] == "no-store"
        )
        info = {"sha256": digest, "bytes": len(data)}
        suffix = ".json" if kind == "text" else ".pdf"
        (output / (prefix + "-" + kind + suffix)).write_bytes(data)
        if kind == "text":
            for field in ("title", "abstract"):
                assert re.search(r"[\u3400-\u9fff]", artifact.json()[field])
        else:
            pages = order["pages"]
            assert pages == task["pages"]
            requested = (
                range(1, task["source_pages"] + 1)
                if pages == "all"
                else range(pages["first"], pages["last"] + 1)
            )
            info["pages"] = evaluate_pdf(data, task["quality"], requested, kind)
        report["files"][kind] = info
    receipt.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    if monitor:
        (output / "last-observation.json").unlink(missing_ok=True)
    print(
        prefix,
        task["status"],
        report["seconds"],
        report["usage"],
        report["quality"]["level"],
        flush=True,
    )
    client.delete(path).raise_for_status()
    assert client.get(path).status_code == 404
    return True


def run(args) -> bool:
    args.output.mkdir(parents=True, exist_ok=True)
    model_key = getattr(args, "model_key", None)
    results = []
    with session(args) as client:
        caps = client.get("/v1/capabilities").raise_for_status().json()["limits"]
        common = dict(
            model=args.model,
            provider_id="local",
            target_language="zh-CN",
            rights_confirmed=True,
            limits={k: caps[k] for k in ("requests", "input_tokens", "output_tokens", "seconds")},
        )
        if not args.only_pdf:
            for index, paper in enumerate(reference_papers(), 1):
                source = dict(type="text", title=paper["title"], abstract=paper["abstract"])
                order = dict(**common, kind="summary", source=source, outputs=["text"])
                results.append(translate(client, order, args.output, f"summary-{index}", model_key))
        if args.pdf:
            data = args.pdf.read_bytes()
            upload = (
                client.post(
                    "/v1/uploads",
                    content=data,
                    headers={
                        "Idempotency-Key": str(uuid4()),
                        "X-Rights-Confirmed": "true",
                        "Content-Type": "application/pdf",
                    },
                )
                .raise_for_status()
                .json()
            )
            assert upload["sha256"] == hashlib.sha256(data).hexdigest()
            source = dict(type="upload", upload_id=upload["upload_id"])
            if args.paper_id:
                source["reader_paper_id"] = args.paper_id
            order = dict(
                **common,
                kind="pdf",
                source=source,
                outputs=["monolingual", "bilingual"],
                pages=dict(first=args.pages[0], last=args.pages[1]) if args.pages else "all",
            )
            results.append(
                translate(
                    client,
                    order,
                    args.output,
                    "paper",
                    model_key,
                    resume=bool(getattr(args, "previous", None)),
                    monitor=args.record_benchmark,
                )
            )
            client.delete("/v1/uploads/" + upload["upload_id"]).raise_for_status()
    return bool(results) and all(results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--pdf", type=Path)
    parser.add_argument("--assets", type=Path)
    parser.add_argument("--bwrap", type=Path)
    parser.add_argument("--paper-id")
    parser.add_argument("--pages", type=int, nargs=2, metavar=("FIRST", "LAST"))
    parser.add_argument("--only-pdf", action="store_true")
    parser.add_argument("--record-benchmark", action="store_true")
    parser.add_argument("--confirm-rights", action="store_true", required=True)
    params = parser.parse_args()
    if params.pages and (not params.pdf or not 1 <= params.pages[0] <= params.pages[1]):
        parser.error("--pages requires a PDF and a one-based inclusive range.")
    if (
        not 1 <= params.port <= 65535
        or params.pdf
        and not (params.assets and params.bwrap)
        or (params.only_pdf or params.record_benchmark)
        and not params.pdf
    ):
        parser.error(
            "Pass a valid model port, plus PDF, assets and bwrap paths for the PDF engine."
        )
    if not run(params):
        raise SystemExit("At least one live model request failed. Inspect the per-task reports.")
