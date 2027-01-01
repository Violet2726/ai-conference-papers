"""Exercise a separate loopback process and fixed local model without printing credentials."""

from __future__ import annotations

import argparse
import hashlib
import json
import secrets
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import httpx

from scripts.test_support import paper_pdf, reference_papers


def client_receipts(jobs, *, record):
    """Compare the two fixed loopback orders with the Swift/Web replay.

    Discard run identities, not the input fingerprints or page checks.
    The reference model estimates token counts from the literal prompts,
    so prompt edits should not require refreshing a delivery fixture.
    """
    target = Path(__file__).resolve().parents[2] / "tests/translation-receipts.json"
    baseline = {} if record else json.loads(target.read_bytes())
    for i, kind in enumerate(("summary", "pdf"), 1):
        job = jobs[kind]
        job.update(
            id=f"00000000-0000-4000-8000-{i:012}",
            created_at="2026-01-01T00:00:00Z",
            updated_at="2026-01-01T00:00:01Z",
            expires_at="2026-01-02T00:00:01Z",
        )
        if kind == "pdf":
            job["source"]["upload_id"] = "00000000-0000-4000-8000-000000000003"
        usage = job["usage"]
        assert usage["prompt_tokens"] + usage["completion_tokens"] == usage["total_tokens"]
        if not record:
            for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
                usage[key] = baseline[kind]["usage"][key]
    if record:
        target.write_text(json.dumps(jobs, indent=2, sort_keys=True) + "\n")
    elif jobs != baseline:
        raise ValueError("Delivery contract changed. Inspect both receipts before updating them.")


def run(args):
    ref = reference_papers()[0]
    origin = "http://127.0.0.1:5173"
    command = [sys.executable, "-m", "scripts.local_session", "--origin", origin]
    if args.pdf:
        command.extend(["--pdf", "--assets", str(args.assets), "--bwrap", str(args.bwrap)])
    if args.catalog:
        command.extend(["--catalog", str(args.catalog), "--snapshot", args.snapshot])
    proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        token = secrets.token_urlsafe(32)
        proc.stdin.write(token + "\n")
        proc.stdin.close()
        url = json.loads(proc.stdout.readline())["url"]
        result = {"server": "uvicorn-loopback", "model": "fixed-local-responses", "checks": []}
        with httpx.Client(
            base_url=url, timeout=60, trust_env=False, headers={"Origin": origin}
        ) as client:

            def check(response, status=200):
                if response.status_code != status:
                    raise AssertionError((status, response.status_code, response.text[:360]))
                assert response.headers.get("access-control-allow-origin") == origin
                assert (
                    token not in response.text
                    if response.headers.get("content-type", "").startswith("application/json")
                    else True
                )
                return response.json() if status != 204 else None

            for _ in range(200):
                try:
                    response = client.get("/readyz")
                    if response.status_code == 200:
                        break
                except httpx.ConnectError:
                    pass
                time.sleep(0.1)
            else:
                raise RuntimeError("No readiness response")
            preflight = client.options(
                "/v1/translations",
                headers={
                    "Access-Control-Request-Method": "POST",
                    "Access-Control-Request-Headers": (
                        "authorization,content-type,idempotency-key,x-provider-key"
                    ),
                },
            )
            assert preflight.status_code == 200
            result["checks"].extend(["ready", "preflight"])
            result["capabilities"] = check(client.get("/v1/capabilities"))
            assert result["capabilities"]["pdf"] is args.pdf
            assert client.get("/v1/session").status_code == 401
            client.headers.update({"Authorization": "Bearer " + token})
            session = check(client.get("/v1/session"))
            assert session["providers"][0]["id"] == "local"
            result["checks"].append("authenticated-session")
            submitted = dict(
                provider_id="local",
                model="reference",
                target_language="zh-CN",
                rights_confirmed=True,
                limits=dict(requests=20, input_tokens=40000, output_tokens=12000, seconds=120),
            )

            jobs = {}

            def translate(body):
                key = str(uuid4())
                headers = {"Idempotency-Key": key}
                task = check(client.post("/v1/translations", json=body, headers=headers), 202)
                path = f"/v1/translations/{task['id']}"
                replay = check(client.post("/v1/translations", json=body, headers=headers), 202)
                assert replay["id"] == task["id"]
                receipt = check(client.get(f"/v1/operations/{key}"))
                assert receipt["task"]["id"] == task["id"]
                expected_stages = (
                    [
                        "queued",
                        "preflight",
                        "parse",
                        "translate",
                        "render",
                        "verify",
                        "publish",
                        "done",
                    ]
                    if body["kind"] == "pdf"
                    else ["queued", "translate", "publish", "done"]
                )
                progress = [task["progress"]]
                deadline = time.monotonic() + 125
                while task["status"] in {"queued", "running"} and time.monotonic() < deadline:
                    time.sleep(0.15)
                    task = check(client.get(path))
                    progress.append(task["progress"])
                if task["status"] != "succeeded":
                    raise AssertionError(task.get("error"))
                assert task["artifact_state"] == "available" and task["usage_state"] == "known"
                assert task["quality"]["semantic_review"] == "not_performed"
                observed = list(dict.fromkeys(p["stage"] for p in progress))
                stages = [expected_stages.index(p["stage"]) for p in progress]
                percentages = [p["percent"] for p in progress]
                # Each PDF part can enter parsing, translation and layout again.
                # The publication boundary and progress figure must never regress.
                phases = [
                    2 if name == "done" else 1 if name == "publish" else 0 for name in observed
                ]
                assert phases == sorted(phases) and stages[-1] == len(expected_stages) - 1
                assert percentages == sorted(percentages) and percentages[-1] == 100
                report = dict(
                    observed_stages=observed,
                    progress_monotone=True,
                    model_requests=task["usage"]["model_requests"],
                    usage_state=task["usage_state"],
                    quality=task["quality"],
                    files={},
                )
                for kind in task["available_outputs"]:
                    artifact = client.get(f"{path}/artifacts/{kind}")
                    assert (
                        artifact.status_code == 200
                        and artifact.headers["cache-control"] == "no-store"
                    )
                    assert (
                        hashlib.sha256(artifact.content).hexdigest()
                        == artifact.headers["X-Content-SHA256"]
                    )
                    if kind == "text":
                        assert artifact.json() == dict(
                            title=ref["title_zh"],
                            abstract=ref["abstract_zh"],
                            source_language="en",
                            target_language="zh-CN",
                        )
                    else:
                        assert artifact.content.startswith(b"%PDF-")
                        if args.artifacts:
                            args.artifacts.mkdir(exist_ok=True, parents=True)
                            (args.artifacts / (kind + ".pdf")).write_bytes(artifact.content)
                    report["files"][kind] = len(artifact.content)
                assert check(client.get("/v1/translations"))["items"][0]["id"] == task["id"]
                assert check(client.post(path + "/cancel"))["status"] == "succeeded"
                check(client.delete(path), 204)
                assert client.get(path).status_code == 404
                assert client.get(f"/v1/operations/{key}").status_code == 410
                result[body["kind"]] = report
                jobs[body["kind"]] = task
                result["checks"].append(body["kind"] + "-submit-replay-history-download-delete")

            translate(
                dict(
                    **submitted,
                    kind="summary",
                    outputs=["text"],
                    source=dict(
                        type="text",
                        title=ref["title"],
                        abstract=ref["abstract"],
                        reader_paper_id=ref["paper_id"],
                    ),
                )
            )
            if args.pdf:
                upload_key = str(uuid4())
                upload = check(
                    client.post(
                        "/v1/uploads",
                        content=paper_pdf(),
                        headers={
                            "Idempotency-Key": upload_key,
                            "Content-Type": "application/pdf",
                            "X-Rights-Confirmed": "true",
                        },
                    ),
                    201,
                )
                assert (
                    check(client.get("/v1/operations/" + upload_key))["upload"]["upload_id"]
                    == upload["upload_id"]
                )
                translate(
                    dict(
                        **submitted,
                        kind="pdf",
                        outputs=["bilingual", "monolingual"],
                        source=dict(type="upload", upload_id=upload["upload_id"]),
                        pages={"first": 1, "last": 1},
                    )
                )
                check(client.delete("/v1/uploads/" + upload["upload_id"]), 204)
                result["checks"].append("upload-receipt-delete")
                client_receipts(jobs, record=args.record_receipts)
                result["checks"].append("client-receipts")
            return result
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", action="store_true")
    parser.add_argument("--assets", type=Path)
    parser.add_argument("--bwrap", type=Path)
    parser.add_argument("--catalog", type=Path)
    parser.add_argument("--snapshot")
    parser.add_argument("--artifacts", type=Path)
    parser.add_argument("--record-receipts", action="store_true")
    options = parser.parse_args()
    if options.record_receipts and not options.pdf:
        parser.error("--record-receipts requires --pdf")
    print(json.dumps(run(options), ensure_ascii=False, indent=2))
