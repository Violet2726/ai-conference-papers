"""Exercise an actual lost HTTP response and process restart against a fixed loopback model."""

from __future__ import annotations

import http.client
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import httpx

from scisvc.config import Settings
from scisvc.database import Database, sha
from scripts.test_support import LocalOpenAIModel


@contextmanager
def server(settings: Settings, token: str):
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        port = reserved.getsockname()[1]
    env = {
        "HOME": str(settings.data_dir.parent),
        "PATH": os.defpath,
        "DATA_DIR": str(settings.data_dir),
        "PROVIDERS": json.dumps([p.model_dump() for p in settings.providers]),
        "PDF_ENABLED": "false",
        "LANG": "C.UTF-8",
    }
    process = subprocess.Popen(
        [sys.executable, "-I", "-m", "scisvc.cli", "serve", "--port", str(port)],
        env=env,
        cwd=settings.data_dir.parent,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        with httpx.Client(
            base_url=f"http://127.0.0.1:{port}",
            trust_env=False,
            timeout=4,
            headers={"Authorization": "Bearer " + token},
        ) as client:
            for _ in range(200):
                if process.poll() is not None:
                    raise RuntimeError("Local API did not start")
                try:
                    if client.get("/readyz").status_code == 200:
                        break
                except httpx.ConnectError:
                    pass
                time.sleep(0.05)
            else:
                raise TimeoutError("API readiness timed out")
            yield client, port, process
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(8)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def wait_receipt(client, key, states):
    for _ in range(150):
        r = client.get(f"/v1/operations/{key}")
        if r.status_code == 200 and r.json()["task"]["status"] in states:
            return r.json()["task"]
        time.sleep(0.04)
    raise AssertionError("No matching receipt")


def run():
    model = LocalOpenAIModel()
    received, release = threading.Event(), threading.Event()
    answer = model.answer

    def controlled(request):
        if len(model.requests) == 2:
            received.set()
            release.wait(10)
        return answer(request)

    model.answer = controlled
    try:
        with tempfile.TemporaryDirectory(prefix="scisvc-recovery-") as tmp:
            settings = Settings(
                _env_file=None,
                data_dir=Path(tmp) / "store",
                providers=[
                    dict(
                        id="local",
                        label="Reference",
                        base_url=model.base_url,
                        models=["reference"],
                        max_requests_per_minute=3000,
                    )
                ],
            )
            token = secrets.token_urlsafe(32)
            db = Database(settings.database_path)
            db.initialize()
            db.create_client(str(uuid4()), "Recovery test", sha(token))
            body = dict(
                kind="summary",
                provider_id="local",
                model="reference",
                target_language="zh-CN",
                rights_confirmed=True,
                outputs=["text"],
                source=dict(type="text", title="A Bayesian method"),
                limits=dict(seconds=60, input_tokens=20000, output_tokens=5000, requests=4),
            )
            intent, interrupted = str(uuid4()), str(uuid4())
            path = "/v1/translations"
            with server(settings, token) as (client, port, process):
                identity = client.get("/v1/capabilities").json()["instance_id"]
                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                try:
                    connection.request(
                        "POST",
                        path,
                        json.dumps(body),
                        headers={
                            "Content-Type": "application/json",
                            "Idempotency-Key": intent,
                            "Authorization": "Bearer " + token,
                        },
                    )
                    # The caller has sent the request and loses the socket before any response.
                finally:
                    connection.close()
                first = wait_receipt(client, intent, {"succeeded", "failed"})
                assert first["status"] == "succeeded", first.get("error")
                assert (
                    client.post(path, json=body, headers={"Idempotency-Key": intent}).json()["id"]
                    == first["id"]
                )
                assert len(model.requests) == 1
                res = client.post(path, json=body, headers={"Idempotency-Key": interrupted})
                assert res.status_code == 202 and res.json()["id"] != first["id"]
                assert received.wait(5)
                inflight = wait_receipt(client, interrupted, {"running"})
                assert inflight["usage"]["unreported_requests"] == 1
                process.kill()
                process.wait(5)
                release.set()
            with server(settings, token) as (client, _, _process):
                assert identity == client.get("/v1/capabilities").json()["instance_id"]
                recovered = wait_receipt(client, interrupted, {"failed"})
                assert recovered["error"]["code"] == "WORKER_RESTARTED"
                assert recovered["usage_state"] == "unknown"
                with db.connect() as conn:
                    slot = conn.execute(
                        "SELECT finished_at, actual_tokens FROM model_rate_reservations "
                        "WHERE owner_id=?",
                        (recovered["id"],),
                    ).fetchone()
                    assert slot and slot["finished_at"] and slot["actual_tokens"] is None
                assert recovered["usage"]["model_requests"] == 1
                assert recovered["usage"]["estimated_cost_usd"] is None
                assert all(k not in recovered["source"] for k in ("title", "abstract"))
                assert not recovered["available_outputs"] and recovered["quality"] is None
                replay = client.post(
                    path, json=body, headers={"Idempotency-Key": interrupted}
                ).json()
                assert replay["id"] == inflight["id"] and replay["status"] == "failed"
                old = client.get(f"{path}/{first['id']}/artifacts/text")
                assert old.status_code == 200
                assert old.json()["title"] == "一种贝叶斯方法" and old.json()["abstract"] == ""
                assert not list(settings.intake_root.iterdir())
                assert len(model.requests) == 2
                for rid in [first["id"], recovered["id"]]:
                    assert client.delete(f"{path}/{rid}").status_code == 204
                assert not list(settings.task_root.iterdir())
                for p in settings.data_dir.rglob("*"):
                    if p.is_file():
                        raw = p.read_bytes()
                        assert all(k.encode() not in raw for k in (token, intent, interrupted))
            return {
                "process": "separate Uvicorn service on loopback",
                "model": "local controlled responses",
                "lost_http_response": "found by operation key",
                "first_artifact_survived_restart": True,
                "forced_restart": "in-flight request marked WORKER_RESTARTED",
                "unresolved_usage": recovered["usage_state"],
                "model_dispatches": len(model.requests),
                "explicit_intents": 2,
                "replay_dispatches": 0,
                "private_workspace_empty": True,
                "no_raw_bearer_or_operation_keys": True,
            }
    finally:
        release.set()
        model.close()


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=2))
