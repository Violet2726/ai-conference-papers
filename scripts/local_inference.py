"""Opt-in CPU inference check using public test inputs and a pinned, offline local llama.cpp."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import socket
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient

from scisvc.app import create_app
from scisvc.config import Settings
from scisvc.database import Database, sha
from scripts.test_support import reference_papers

WEIGHTS_SHA = "3605803b982cb64aead44f6c1b2ae36e3acdb41d8e46c8a94c6533bc4c67e597"
SERVER_SHA = "065762153b9abb761eb56d280efd96ba82f8f9b98fc4fee433e0a97f51cdaac5"
MODEL = "Qwen3-4B-Instruct-2507-Q4_K_M"


def verify(path: Path, expected: str):
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
            raise SystemExit(
                "Unrecognized test input. Expected pinned file from the test protocol."
            )


def await_health(endpoint, process):
    with httpx.Client(base_url=endpoint, timeout=3, trust_env=False) as http:
        end = time.monotonic() + 180
        while time.monotonic() < end:
            if process.poll() is not None:
                raise RuntimeError("The local inference process exited before startup.")
            try:
                if http.get("/health").status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.25)
        raise TimeoutError("Local inference did not become ready.")


@contextmanager
def local_service(args):
    if {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise SystemExit("Run in the isolated loopback namespace described in docs/verification.md")
    verify(args.weights, WEIGHTS_SHA)
    verify(args.server, SERVER_SHA)
    with tempfile.TemporaryDirectory(prefix="scisvc-inference-") as tmp:
        root = Path(tmp)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        endpoint = f"http://127.0.0.1:{port}"
        command = [
            str(args.server.resolve()),
            "--model",
            str(args.weights.resolve()),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--alias",
            MODEL,
            "--offline",
            "--no-webui",
            "--no-cache-prompt",
            "--no-context-shift",
            "--no-repack",
            "--n-gpu-layers",
            "0",
            "--threads",
            "6",
            "--threads-batch",
            "6",
            "--ctx-size",
            "8192",
            "--parallel",
            "1",
            "--temp",
            "0",
            "--seed",
            "4661",
            "--reasoning",
            "off",
            "--log-disable",
        ]
        process = subprocess.Popen(
            command,
            cwd=root,
            env={"PATH": os.defpath, "HOME": str(root), "LANG": "C.UTF-8"},
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
        )
        try:
            await_health(endpoint, process)
            settings = Settings(
                _env_file=None,
                data_dir=root / "store",
                catalog_dir=None,
                snapshot=None,
                providers=[
                    dict(
                        id="offline",
                        label="Private CPU",
                        base_url=endpoint + "/v1",
                        models=[MODEL],
                        max_parallel_requests=1,
                        max_output_tokens_per_request=2048,
                        timeout_seconds=240,
                        input_usd_per_million_tokens=0,
                        output_usd_per_million_tokens=0,
                    )
                ],
                max_task_seconds=3600,
                pdf_enabled=bool(args.document),
                assets_dir=args.assets,
                bwrap_path=args.bwrap,
                paper_pdf_host_allowlist="",
            )
            token = secrets.token_urlsafe(32)
            db = Database(settings.database_path)
            db.initialize()
            db.create_client(str(uuid4()), "Local inference benchmark", sha(token))
            with TestClient(create_app(settings)) as client:
                client.headers["Authorization"] = "Bearer " + token
                yield client
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(8)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


def translate(client, body, output: Path, case: str):
    key = str(uuid4())
    headers = {"Idempotency-Key": key}
    started = time.monotonic()
    task = client.post("/v1/translations", json=body, headers=headers)
    if task.status_code != 202:
        return {"rejected": task.json()["code"]}
    route = task.headers["location"]
    states = []
    end = started + body["limits"]["seconds"] + 15
    while time.monotonic() < end:
        state = client.get(route).json()
        stage = state["progress"]["stage"]
        if not states or states[-1][0] != stage:
            states.append([stage, round(time.monotonic() - started, 2)])
        if state["status"] in ("failed", "cancelled", "succeeded"):
            break
        time.sleep(0.4)
    else:
        client.post(route + "/cancel")
        raise TimeoutError("Local inference exceeded its time limit.")
    replay = client.post("/v1/translations", json=body, headers=headers).json()
    assert replay["id"] == state["id"]
    result = dict(
        status=state["status"],
        error=state["error"],
        quality=state["quality"],
        elapsed=round(time.monotonic() - started, 3),
        usage=state["usage"],
        stages=states,
        source_sha256=state["source_sha256"],
        replay_same_task=True,
        outputs={},
    )
    for kind in state["available_outputs"]:
        response = client.get(route + "/artifacts/" + kind)
        response.raise_for_status()
        digest = hashlib.sha256(response.content).hexdigest()
        assert digest == response.headers["x-content-sha256"]
        suffix = ".json" if kind == "text" else ".pdf"
        path = output / f"{case}-{kind}{suffix}"
        with path.open("xb") as f:
            f.write(response.content)
        result["outputs"][kind] = dict(bytes=len(response.content), sha256=digest)
    assert client.delete(route).status_code == 204
    return result


def run(args):
    if args.document:
        from scripts.layout_acceptance import PUBLIC

        verify(args.document, PUBLIC[args.document.stem][0])
    args.output.mkdir(parents=True, exist_ok=True)
    result = dict(
        model=MODEL,
        weights_sha256=WEIGHTS_SHA,
        server_sha256=SERVER_SHA,
        engine="llama.cpp b13595 CPU",
        temperature=0,
        threads=6,
        context=8192,
        seed=4661,
        network="isolated loopback",
        semantic_review="not_performed",
        cases={},
    )
    with local_service(args) as client:
        common = dict(
            target_language="zh-CN", provider_id="offline", model=MODEL, rights_confirmed=True
        )
        if args.document:
            assert client.get("/v1/capabilities").json()["pdf"]
            upload = client.post(
                "/v1/uploads",
                headers={
                    "Content-Type": "application/pdf",
                    "X-Rights-Confirmed": "true",
                    "Idempotency-Key": str(uuid4()),
                },
                content=args.document.read_bytes(),
            )
            upload.raise_for_status()
            uid = upload.json()["upload_id"]
            req = common | dict(
                kind="pdf",
                source=dict(type="upload", upload_id=uid),
                pages=dict(first=args.page, last=args.page),
                outputs=["monolingual", "bilingual"],
                limits=dict(requests=80, input_tokens=220000, output_tokens=45000, seconds=2500),
            )
            result["cases"][args.document.stem] = translate(
                client, req, args.output, args.document.stem
            )
            assert client.delete("/v1/uploads/" + uid).status_code == 204
        else:
            for idx, paper in enumerate(reference_papers(), 1):
                case = f"sample-{idx}"
                req = common | dict(
                    kind="summary",
                    source=dict(type="text", title=paper["title"], abstract=paper["abstract"]),
                    outputs=["text"],
                    limits=dict(requests=4, input_tokens=32000, output_tokens=8000, seconds=420),
                )
                result["cases"][case] = dict(
                    source_url=paper["source_url"], **translate(client, req, args.output, case)
                )
                print(case, result["cases"][case].get("status"), flush=True)
                (args.output / "measurements.json").write_text(json.dumps(result, indent=2))
    (args.output / "measurements.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("weights", "server", "output"):
        parser.add_argument("--" + name, required=True, type=Path)
    for name in ("document", "assets", "bwrap"):
        parser.add_argument("--" + name, type=Path)
    parser.add_argument("--page", type=int, default=1)
    run(parser.parse_args())
