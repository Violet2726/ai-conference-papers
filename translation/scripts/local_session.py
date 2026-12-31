"""Temporary loopback service for fixed and live local model acceptance."""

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
from scisvc.renderer import SavedCompletions
from scripts.test_support import LocalOpenAIModel, paper_pdf, reference_papers

# Only publicly licensed, pinned fixtures can produce a shareable checkpoint.
# A PDF with a different checksum is refused by TaskManager before inference.
PUBLIC_SAMPLES = {
    "d4e9e7ebb223af1fcdb4933e9a177e62a304647576984bcba6615bd6212b2358",
    "db94931982d58ca9ab25842bf03a4a710fe4b555bd4c24ac2dfbf9b86ca78dbc",
    "b37ebd9db0c44bb85c37cb3034de46ce4275963a8affe3a86919a7506bd0258d",
}


def record_benchmark(manager, checksum: str, output: Path):
    """Reuse the cloud resume protocol for reproducible public PDF evaluations."""
    if checksum not in PUBLIC_SAMPLES:
        raise ValueError("Unknown benchmark document")
    submit = manager.submit
    memory = SavedCompletions(checksum, {}, {})

    def save(replies):
        # No prompts, API keys, headers, filesystem paths or request identities.
        data = dict(source_sha256=checksum, completed=memory.by_kind, replies=replies)
        tmp = output.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False))
        tmp.replace(output)

    memory.persist = save

    async def record(owner, key, request, credential):
        session = memory if request.kind == "pdf" else None
        return await submit(owner, key, request, credential, memory=session)

    manager.submit = record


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
    parser.add_argument("--model-port", type=int)
    parser.add_argument("--model", default="reference")
    parser.add_argument("--public-benchmark", nargs=2, metavar=("SHA256", "FILE"))
    args = parser.parse_args()
    if args.public_benchmark and not (args.model_port and args.pdf):
        parser.error("Benchmark recording requires a local inference server and PDF engine.")
    if args.sample_pdf:
        with args.sample_pdf.open("xb") as f:
            f.write(paper_pdf())
        return
    token = sys.stdin.readline(256).strip()
    if not re.fullmatch(r"[a-zA-Z0-9_-]{32,128}", token):
        raise SystemExit("Pass a fresh random test token through a private stdin pipe.")
    with tempfile.TemporaryDirectory(prefix="scisvc-local-") as tmp:
        model = (
            None
            if args.model_port
            else LocalOpenAIModel(reference_papers=reference_papers(), delay_seconds=args.delay)
        )
        provider = dict(
            id="local",
            label="Local fixed responses" if model else "Local inference",
            base_url=model.base_url if model else f"http://127.0.0.1:{args.model_port}/v1",
            models=["reference" if model else args.model],
            max_requests_per_minute=3000,
        )
        if model is None:
            provider.update(timeout_seconds=7000, max_parallel_requests=2)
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
                providers=[provider],
                max_task_seconds=1800 if model else 7200,
            )
            db = Database(settings.database_path)
            db.initialize()
            db.create_client(str(uuid4()), "Temporary local integration", sha(token))
            del token
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.bind(("127.0.0.1", args.port))
                host, port = sock.getsockname()
                print(
                    json.dumps(
                        {
                            "url": f"http://{host}:{port}",
                            "mode": "fixed-local-responses" if model else "local-inference",
                        }
                    ),
                    flush=True,
                )
                app = create_app(settings)
                if args.public_benchmark:
                    checksum, output = args.public_benchmark
                    record_benchmark(app.state.manager, checksum, Path(output))
                server = uvicorn.Server(
                    uvicorn.Config(
                        app,
                        access_log=False,
                        proxy_headers=False,
                        log_level="warning",
                        timeout_graceful_shutdown=10,
                    )
                )
                server.run(sockets=[sock])
        finally:
            if model:
                model.close()


if __name__ == "__main__":
    main()
