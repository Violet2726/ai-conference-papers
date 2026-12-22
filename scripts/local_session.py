"""Temporary loopback server with fixed responses and no remote access."""

from __future__ import annotations

import argparse
import json
import re
import socket
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

import uvicorn

from scisvc.app import create_app
from scisvc.config import DEFAULT_ORIGINS, Settings
from scisvc.database import Database, sha
from scripts.test_support import LocalOpenAIModel, paper_pdf, reference_papers


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--origin", action="append", default=[])
    parser.add_argument("--catalog", type=Path)
    parser.add_argument("--snapshot")
    parser.add_argument("--pdf", action="store_true")
    parser.add_argument("--assets", type=Path)
    parser.add_argument("--bwrap", type=Path)
    parser.add_argument("--sample-pdf", type=Path)
    parser.add_argument("--delay", type=float, default=0)
    args = parser.parse_args()
    if args.sample_pdf:
        with args.sample_pdf.open("xb") as f:
            f.write(paper_pdf())
        return
    token = sys.stdin.readline(256).strip()
    if not re.fullmatch(r"[a-zA-Z0-9_-]{32,128}", token):
        raise SystemExit("Pass a fresh random test token through a private stdin pipe.")
    with tempfile.TemporaryDirectory(prefix="scisvc-local-") as tmp:
        model = LocalOpenAIModel(reference_papers=reference_papers(), delay_seconds=args.delay)
        try:
            settings = Settings(
                _env_file=None,
                data_dir=Path(tmp),
                cors_origins=",".join(args.origin) or DEFAULT_ORIGINS,
                catalog_dir=args.catalog,
                snapshot=args.snapshot,
                pdf_enabled=args.pdf,
                assets_dir=args.assets,
                bwrap_path=args.bwrap,
                paper_pdf_host_allowlist="",
                providers=[
                    dict(
                        id="local",
                        label="Local fixed responses",
                        base_url=model.base_url,
                        models=["reference"],
                        max_requests_per_minute=3000,
                    )
                ],
            )
            db = Database(settings.database_path)
            db.initialize()
            db.create_client(str(uuid4()), "Temporary local integration", sha(token))
            del token
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.bind(("127.0.0.1", args.port))
                host, port = sock.getsockname()
                print(
                    json.dumps({"url": f"http://{host}:{port}", "mode": "fixed-local-responses"}),
                    flush=True,
                )
                server = uvicorn.Server(
                    uvicorn.Config(
                        create_app(settings),
                        access_log=False,
                        proxy_headers=False,
                        log_level="warning",
                        timeout_graceful_shutdown=10,
                    )
                )
                server.run(sockets=[sock])
        finally:
            model.close()


if __name__ == "__main__":
    main()
