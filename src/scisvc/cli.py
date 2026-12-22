"""Operator-only entry points. Network exposure and identity changes are explicit."""

from __future__ import annotations

import argparse
import asyncio
import json
import secrets
from uuid import UUID, uuid4

from scisvc.config import Settings
from scisvc.database import Database, sha
from scisvc.storage import _remove, store_lock


def _issue(db: Database, label: str | None = None, client_id: str | None = None):
    token = secrets.token_urlsafe(32)
    if client_id:
        with db.connect(write=True) as c:
            if not c.execute(
                "UPDATE clients SET token_hash=? WHERE id=?", (sha(token), client_id)
            ).rowcount:
                raise SystemExit("Unknown client.")
    else:
        client_id = str(uuid4())
        name = " ".join((label or "").split())
        if not name or len(name) > 80:
            raise SystemExit("Choose a client label up to 80 characters.")
        db.create_client(client_id, name, sha(token))
    print(f"client_id: {client_id}")
    print(f"client_token (shown once): {token}")


def main():
    parser = argparse.ArgumentParser(prog="scisvc")
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser(
        "serve", help="Start one local API process with request path logging disabled"
    )
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument(
        "--container", action="store_true", help="Bind inside a network-isolated container"
    )
    checks = sub.add_parser("doctor", help="Report local readiness without calling a provider")
    checks.add_argument("--render", action="store_true", help="Render one generated page locally")
    sub.add_parser("openapi", help="Export the API contract to stdout")
    create = sub.add_parser("create-client", help="Print an independent client token once")
    create.add_argument("--label", required=True)
    for name in ("rotate-client", "revoke-client"):
        sub.add_parser(name).add_argument("--client-id", type=UUID, required=True)
    args = parser.parse_args()
    settings = Settings()
    if args.command == "serve":
        import uvicorn

        uvicorn.run(
            "scisvc.app:app",
            host="0.0.0.0" if args.container else "127.0.0.1",
            port=args.port,
            access_log=False,
            proxy_headers=False,
            workers=1,
            limit_concurrency=64,
        )
        return
    if args.command == "openapi":
        from .app import app

        print(json.dumps(app.openapi(), sort_keys=True, ensure_ascii=False, indent=2))
        return
    if args.command == "doctor":
        from scisvc.diagnostics import doctor

        result = asyncio.run(doctor(settings, render_sample=args.render))
        print(json.dumps(result))
        if (
            (settings.pdf_enabled and result["pdf"] != "ready")
            or result["catalog"] == "invalid"
            or (args.render and result["render"] != "passed")
        ):
            raise SystemExit(1)
        return
    db = Database(settings.database_path)
    db.initialize()
    if args.command == "create-client":
        _issue(db, label=args.label)
        return
    client_id = str(args.client_id)
    try:
        with store_lock(settings.data_dir):
            if args.command == "rotate-client":
                _issue(db, client_id=client_id)
                return
            with db.connect(write=True) as conn:
                dirs = []
                for table, base in (
                    ("tasks", settings.task_root),
                    ("uploads", settings.upload_root),
                ):
                    for row in conn.execute(
                        f"SELECT id FROM {table} WHERE client_id=?", (client_id,)
                    ):
                        dirs.append(base / str(UUID(row[0])))
                if not conn.execute("DELETE FROM clients WHERE id=?", (client_id,)).rowcount:
                    raise SystemExit("Unknown client.")
            for path in dirs:
                _remove(path)
            print("Client revoked.")
    except RuntimeError:
        raise SystemExit("Stop the local service before rotating or revoking a client.") from None


if __name__ == "__main__":
    main()
