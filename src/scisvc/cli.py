import argparse
import asyncio
import hashlib
import json
import secrets
import shutil
import sys
from pathlib import Path
from uuid import uuid4

from scisvc.config import Settings
from scisvc.database import Database
from scisvc.jobs import TaskManager


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def _engine_smoke(
    pdf: Path, output_dir: Path, max_bytes: int, max_pages: int, max_output_bytes: int
) -> int:
    import pymupdf

    pdf = pdf.resolve()
    if not pdf.is_file() or pdf.stat().st_size > max_bytes:
        raise SystemExit("Input PDF is missing or too large.")
    with pymupdf.open(pdf) as document:
        if not document.is_pdf or document.is_encrypted or not document.page_count:
            raise SystemExit("Input is not a readable PDF.")
        page_count = document.page_count
        if page_count > max_pages:
            raise SystemExit(f"PDF has {page_count} pages; configured smoke limit is {max_pages}.")

    job_dir = output_dir.resolve()
    job_dir.mkdir(parents=True, exist_ok=False)
    shutil.copyfile(pdf, job_dir / "source.pdf")
    payload = {
        "job_dir": str(job_dir),
        "source_path": str(job_dir / "source.pdf"),
        "output_dir": str(job_dir / "output"),
        "work_dir": str(job_dir / "work"),
        "max_pdf_bytes": max_bytes,
        "max_pdf_pages": max_pages,
        "max_output_bytes": max_output_bytes,
        "source_language": "en",
        "target_language": "zh-CN",
        "start_page": None,
        "end_page": None,
        "outputs": ["monolingual"],
        "parse_only": True,
    }
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "scisvc.worker",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        cwd=Path(__file__).resolve().parents[2],
        env=TaskManager.worker_environment(),
    )
    assert process.stdin and process.stdout
    process.stdin.write(json.dumps(payload).encode() + b"\n")
    await process.stdin.drain()
    process.stdin.close()
    complete = None
    try:
        while line := await process.stdout.readline():
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if event["type"] == "progress":
                print(f"{event['percent']:5.1f}%  {event['stage']}")
            elif event["type"] == "preflight":
                print(f"PDF opened: {event['source_pages']} pages")
            elif event["type"] in {"complete", "failed"}:
                complete = event
                break
        await process.wait()
    finally:
        if process.returncode is None:
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), timeout=3)
            except TimeoutError:
                process.kill()
                await process.wait()
    if process.returncode != 0 or complete is None or complete["type"] != "complete":
        code = (complete or {}).get("code", "ENGINE_WORKER_FAILED")
        error_type = (complete or {}).get("error_type", "")
        suffix = f" ({error_type})" if error_type else ""
        print(f"Engine smoke failed: {code}{suffix}", file=sys.stderr)
        return 1
    print("BabelDOC parse-only output:")
    for kind, relative in complete["artifacts"].items():
        print(f"  {kind}: {job_dir / relative}")
    print(f"Processing seconds: {complete['metrics']['processing_seconds']}")
    print(f"Peak memory bytes: {complete['metrics']['peak_memory_bytes']}")
    print("This checks PDF parsing and layout output; it does not run or evaluate translation.")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(prog="scisvc")
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create-client", help="Create a client token and print it once")
    create.add_argument("--label", required=True)
    revoke = commands.add_parser(
        "revoke-client", help="Revoke a client and remove its private tasks"
    )
    revoke.add_argument("--client-id", required=True)
    smoke = commands.add_parser(
        "engine-smoke", help="Run real parse-only PDF engine validation without a model key"
    )
    smoke.add_argument("--pdf", required=True, type=Path)
    smoke.add_argument("--output-dir", type=Path)
    args = parser.parse_args()

    settings = Settings()
    if args.command == "engine-smoke":
        out = args.output_dir or settings.data_dir / "smoke" / str(uuid4())
        raise SystemExit(
            asyncio.run(
                _engine_smoke(
                    args.pdf,
                    out,
                    settings.max_pdf_bytes,
                    settings.max_pdf_pages,
                    settings.max_task_output_bytes,
                )
            )
        )

    database = Database(settings.database_path)
    database.initialize()
    if args.command == "create-client":
        token = secrets.token_urlsafe(32)
        client_id = str(uuid4())
        label = " ".join(args.label.split())[:80]
        if not label:
            raise SystemExit("Client label cannot be blank.")
        database.create_client(client_id, label, _token_hash(token))
        print(f"client_id: {client_id}")
        print(f"client_token (shown once): {token}")
        return
    if args.command == "revoke-client":
        with database.connect() as conn:
            row = conn.execute("SELECT id FROM clients WHERE id=?", (args.client_id,)).fetchone()
            if row is None:
                raise SystemExit("Client not found.")
            active = conn.execute(
                "SELECT count(*) FROM jobs WHERE client_id=? AND status IN ('queued','running')",
                (args.client_id,),
            ).fetchone()[0]
            if active:
                raise SystemExit(
                    "Cancel active tasks or stop the service before revoking this client."
                )
            task_ids = [
                item["id"]
                for item in conn.execute(
                    "SELECT id FROM jobs WHERE client_id=?", (args.client_id,)
                ).fetchall()
            ]
            upload_ids = [
                item["id"]
                for item in conn.execute(
                    "SELECT id FROM uploads WHERE client_id=?", (args.client_id,)
                ).fetchall()
            ]
            conn.execute("DELETE FROM clients WHERE id=?", (args.client_id,))
        for task_id in task_ids:
            shutil.rmtree(settings.task_root / task_id, ignore_errors=True)
        for upload_id in upload_ids:
            shutil.rmtree(settings.upload_root / upload_id, ignore_errors=True)
        print("Client revoked.")
        return
    if args.command == "engine-smoke":
        out = args.output_dir or settings.data_dir / "smoke" / str(uuid4())
        raise SystemExit(
            asyncio.run(
                _engine_smoke(
                    args.pdf,
                    out,
                    settings.max_pdf_bytes,
                    settings.max_pdf_pages,
                    settings.max_task_output_bytes,
                )
            )
        )


if __name__ == "__main__":
    main()
