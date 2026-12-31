"""Exercise an installed scisvc executable on an empty store with no model configured."""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID

import httpx


def invoke(command, args, config, *, ok=True):
    result = subprocess.run(
        [command, *args], cwd=config["DATA_DIR"], env=config, capture_output=True, timeout=35
    )
    if (result.returncode == 0) != ok:
        raise RuntimeError(f"Unexpected CLI status for {args[0]}")
    return result.stdout.decode("utf-8")


def created(value: str) -> tuple[str, str]:
    fields = value.splitlines()
    client = str(UUID(fields[0].split(": ", 1)[1]))
    secret = fields[1].split(": ", 1)[1]
    if len(fields) != 2 or not 32 <= len(secret) < 128:
        raise RuntimeError("Expected exactly one identity")
    return client, secret


@contextmanager
def serve(command, config, container):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    args = [command, "serve", "--port", str(port)]
    if container:
        args.append("--container")
    process = subprocess.Popen(
        args,
        cwd=config["DATA_DIR"],
        env=config,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=8) as http:
            end = time.monotonic() + 35
            while time.monotonic() < end:
                if process.poll() is not None:
                    raise RuntimeError("The test service exited during startup")
                try:
                    if http.get("/readyz").status_code == 200:
                        break
                except httpx.ConnectError:
                    pass
                time.sleep(0.1)
            else:
                raise TimeoutError("No readiness response from the test process")
            caps = http.get("/v1/capabilities").json()
            assert caps["ready"] and not (caps["pdf"] or caps["summary"] or caps["paper_source"])
            preflight = {
                "Origin": "http://127.0.0.1:8765",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "authorization",
            }
            reply = http.options("/v1/session", headers=preflight)
            assert reply.status_code == 200
            assert reply.headers["Access-Control-Allow-Origin"] == preflight["Origin"]
            preflight["Origin"] = "http://127.0.0.1:8766"
            assert http.options("/v1/session", headers=preflight).status_code == 400
            yield http, caps["instance_id"]
    finally:
        process.terminate()
        try:
            process.wait(12)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            raise RuntimeError("Test service did not stop gracefully") from None


def validate(container=False):
    command = Path(sys.executable).with_name("scisvc")
    if container:
        if {name for _, name in socket.if_nameindex()} != {"lo"} or os.getuid() != 10001:
            raise ValueError("Requires the isolated non-root deployment test environment")
        assert os.statvfs("/app").f_flag & os.ST_RDONLY
    with tempfile.TemporaryDirectory(dir="/var/lib/scisvc" if container else None) as folder:
        root = Path(folder)
        config = dict(
            PATH=os.defpath,
            HOME=str(root),
            LANG="C.UTF-8",
            DATA_DIR=str(root),
            PROVIDERS="[]",
            PDF_ENABLED="false",
            PYTHONDONTWRITEBYTECODE="1",
        )
        with serve(command, config, container) as (http, instance):
            assert http.get("/v1/session").status_code == 401
            client, first = created(invoke(command, ["create-client", "--label", "Reader"], config))
            http.headers["Authorization"] = "Bearer " + first
            assert http.get("/v1/session").json()["client_id"] == client
            for name in ("rotate-client", "revoke-client"):
                invoke(command, [name, "--client-id", client], config, ok=False)
            assert http.get("/v1/session").status_code == 200
        same, second = created(invoke(command, ["rotate-client", "--client-id", client], config))
        assert client == same and first != second
        with serve(command, config, container) as (http, again):
            assert instance == again
            http.headers["Authorization"] = "Bearer " + first
            assert http.get("/v1/session").status_code == 401
            http.headers["Authorization"] = "Bearer " + second
            assert http.get("/v1/session").json()["client_id"] == same
        invoke(command, ["revoke-client", "--client-id", client], config)
        with serve(command, config, container) as (http, again):
            assert instance == again
            http.headers["Authorization"] = "Bearer " + second
            assert http.get("/v1/session").status_code == 401
        for file in root.rglob("*"):
            if file.is_file():
                raw = file.read_bytes()
                assert first.encode() not in raw and second.encode() not in raw
    return dict(
        uid=os.getuid(),
        interpreter=sys.version.split()[0],
        loopback_namespace=container,
        readonly_app_verified=container,
        providers=0,
        boots=3,
        portable_origin=True,
        adjacent_origin_rejected=True,
        online_create=True,
        online_rotation_refused=True,
        offline_rotation=True,
        instance_retained=True,
        old_token_refused=True,
        revocation=True,
        no_stored_plaintext=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--isolated-container", action="store_true")
    print(json.dumps(validate(parser.parse_args().isolated_container), indent=2))
