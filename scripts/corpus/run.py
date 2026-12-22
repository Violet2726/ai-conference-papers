"""Exercise authorized synthetic PDFs through the real service with fixed model responses."""

from __future__ import annotations

import argparse
import hashlib
import json
import secrets
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import psutil
from fastapi.testclient import TestClient

from scisvc.app import create_app
from scisvc.config import Settings
from scisvc.database import Database, sha
from scisvc.sandbox import folder_size
from scripts.corpus.evaluate import assess
from scripts.corpus.specimens import DEVELOPMENT_COUNT, TOTAL, make_specimen
from scripts.test_support import LocalOpenAIModel


@contextmanager
def sample_peaks(root):
    process = psutil.Process()
    peaks = dict(rss_sum_bytes=0, workspace_bytes=0)
    stop = threading.Event()

    def monitor():
        while not stop.is_set():
            memory = 0
            for proc in [process, *process.children(recursive=True)]:
                try:
                    memory += proc.memory_info().rss
                except psutil.NoSuchProcess:
                    pass
            peaks["rss_sum_bytes"] = max(peaks["rss_sum_bytes"], memory)
            peaks["workspace_bytes"] = max(peaks["workspace_bytes"], folder_size(root, 10**12))
            stop.wait(0.2)

    worker = threading.Thread(target=monitor, daemon=True)
    worker.start()
    try:
        yield peaks
    finally:
        stop.set()
        worker.join()


@contextmanager
def session(args, model):
    with tempfile.TemporaryDirectory(prefix="scisvc-layouts-") as tmp:
        settings = Settings(
            _env_file=None,
            data_dir=Path(tmp),
            catalog_dir=None,
            snapshot=None,
            pdf_enabled=True,
            assets_dir=args.assets,
            bwrap_path=args.bwrap,
            paper_pdf_host_allowlist="",
            providers=[
                dict(
                    id="fixture",
                    label="Local fixture",
                    base_url=model.base_url,
                    models=["reference"],
                    max_requests_per_minute=3000,
                    max_tokens_per_minute=4_000_000,
                )
            ],
        )
        token = secrets.token_urlsafe(32)
        db = Database(settings.database_path)
        db.initialize()
        db.create_client(str(uuid4()), "Synthetic layouts", sha(token))
        with TestClient(create_app(settings)) as client:
            client.headers["Authorization"] = "Bearer " + token
            if not client.get("/v1/capabilities").json()["pdf"]:
                raise RuntimeError("PDF capability is unavailable. Check scisvc doctor --render.")
            yield client, settings


def submit(client, specimen, directory):
    upload_headers = {
        "Idempotency-Key": str(uuid4()),
        "X-Rights-Confirmed": "true",
        "Content-Type": "application/pdf",
    }
    start = time.monotonic()
    response = client.post("/v1/uploads", headers=upload_headers, content=specimen.data)
    response.raise_for_status()
    upload = response.json()
    assert upload["pages"] == len(specimen.anchors)
    begin = time.monotonic()
    body = dict(
        kind="pdf",
        provider_id="fixture",
        model="reference",
        target_language="zh-CN",
        rights_confirmed=True,
        source={"type": "upload", "upload_id": upload["upload_id"]},
        pages="all",
        outputs=["bilingual", "monolingual"],
        limits=dict(requests=100, input_tokens=360000, output_tokens=200000, seconds=300),
    )
    headers = {"Idempotency-Key": str(uuid4())}
    task = client.post("/v1/translations", headers=headers, json=body)
    task.raise_for_status()
    route = task.headers["location"]
    stages = []
    last_percent = 0.0
    monotone = True
    phases = ["queued", "preflight", "render", "verify", "done"]
    while time.monotonic() - begin < 315:
        state = client.get(route).json()
        stage = state["progress"]["stage"]
        percent = state["progress"]["percent"]
        if stage in phases:
            if stages and phases.index(stage) < phases.index(stages[-1][0]):
                monotone = False
            if not last_percent <= percent <= 100:
                monotone = False
            last_percent = percent
        if not stages or stages[-1][0] != stage:
            stages.append([stage, round(time.monotonic() - begin, 3)])
        if state["status"] in ("succeeded", "cancelled", "failed"):
            break
        time.sleep(0.1)
    else:
        client.post(route + "/cancel")
        raise TimeoutError("Test exceeded the declared task time limit")
    finished = time.monotonic()
    replay = client.post("/v1/translations", headers=headers, json=body)
    replay.raise_for_status()
    outputs = {}
    for kind in state["available_outputs"]:
        artifact = client.get(f"{route}/artifacts/{kind}")
        artifact.raise_for_status()
        digest = hashlib.sha256(artifact.content).hexdigest()
        assert digest == artifact.headers["X-Content-SHA256"]
        outputs[kind] = dict(sha256=digest, bytes=len(artifact.content))
        with (directory / f"{kind}.pdf").open("xb") as stream:
            stream.write(artifact.content)
    assert client.delete(route).status_code == 204
    assert client.get(route).status_code == 404
    assert client.delete("/v1/uploads/" + upload["upload_id"]).status_code == 204
    return dict(
        upload_s=round(begin - start, 3),
        task_s=round(finished - begin, 3),
        total_s=round(time.monotonic() - start, 3),
        observed_stages=stages,
        progress_monotone=monotone and last_percent == 100,
        status=state["status"],
        error=state["error"],
        quality=state["quality"],
        usage=state["usage"],
        replay_same_task=state["id"] == replay.json()["id"],
        outputs=outputs,
    )


class TimedModel(LocalOpenAIModel):
    """Time only the local fixed responses. Total task time includes HTTP and rendering."""

    def __init__(self):
        self.response_seconds = 0
        super().__init__()

    def answer(self, request):
        started = time.perf_counter()
        try:
            return super().answer(request)
        finally:
            with self.lock:
                self.response_seconds += time.perf_counter() - started


def run(args):
    stop = args.start + (args.count - 1) * args.step + 1
    if args.step < 1 or not 1 <= args.start < stop <= TOTAL + 1:
        raise SystemExit("Choose a range within the defined corpus.")
    args.output.mkdir(exist_ok=False, parents=True)
    model = TimedModel()
    failures = 0
    try:
        with session(args, model) as (client, settings):
            for n in range(args.start, stop, args.step):
                sample = make_specimen(n)
                for source, translated in sample.translations.items():
                    model._register_reference(source, translated)
                directory = args.output / f"{n:02d}-{sample.family}"
                directory.mkdir()
                with sample_peaks(settings.data_dir) as peaks:
                    report = submit(client, sample, directory)
                report.update(
                    number=n,
                    family=sample.family,
                    split="development" if n <= DEVELOPMENT_COUNT else "reserved",
                    input_sha256=hashlib.sha256(sample.data).hexdigest(),
                    peak=peaks,
                    backend="fixed_local_response",
                    semantic_review="not_performed",
                    calls_observed=len(model.requests),
                    response_seconds=round(model.response_seconds, 5),
                    unknown_sources=len(model.unmatched_sources),
                    cleanup=all(
                        not any(root.iterdir())
                        for root in (
                            settings.intake_root,
                            settings.upload_root,
                            settings.task_root,
                        )
                    ),
                )
                if model.unmatched_sources:
                    (directory / "unknown.json").write_text(
                        json.dumps(model.unmatched_sources, indent=2, ensure_ascii=False)
                    )
                report["passed"] = assess(report, sample, directory) and report["progress_monotone"]
                failures += int(not report["passed"])
                with (args.output / "measurements.jsonl").open("a") as stream:
                    stream.write(json.dumps(report, sort_keys=True) + "\n")
                print(
                    n,
                    sample.family,
                    report["passed"],
                    report["status"],
                    report["task_s"],
                    report["calls_observed"],
                    report["error"],
                    flush=True,
                )
                model.response_seconds = 0
                model.requests.clear()
                model.responses.clear()
                model.unmatched_sources.clear()
    finally:
        model.close()
    return failures


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("assets", "bwrap", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--start", type=int, default=1)
    parser.add_argument("--count", type=int, default=1)
    parser.add_argument("--step", type=int, default=1)
    raise SystemExit(int(run(parser.parse_args()) != 0))
