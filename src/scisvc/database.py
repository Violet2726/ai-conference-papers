"""Owner-scoped resources and durable operation receipts in one local database."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from scisvc.errors import ServiceError
from scisvc.models import Usage

SCHEMA = """
CREATE TABLE IF NOT EXISTS metadata(name TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS clients(
 id TEXT PRIMARY KEY,label TEXT NOT NULL,token_hash TEXT NOT NULL UNIQUE,created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS uploads(
 id TEXT PRIMARY KEY,client_id TEXT NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
 sha256 TEXT NOT NULL,bytes INTEGER NOT NULL,pages INTEGER NOT NULL,expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tasks(
 id TEXT PRIMARY KEY,client_id TEXT NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
 fingerprint TEXT NOT NULL,paper_id TEXT,created_at TEXT NOT NULL,expires_at TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN
 ('queued','running','cancelling','succeeded','failed','cancelled')),
 artifact_state TEXT NOT NULL CHECK(artifact_state IN
 ('none','available','unavailable','expired','deleted')),
 artifact_bytes INTEGER NOT NULL DEFAULT 0,
 artifacts TEXT NOT NULL DEFAULT '{}',state TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS tasks_owner_history ON tasks(client_id,created_at DESC,id DESC);
CREATE INDEX IF NOT EXISTS tasks_owner_paper ON tasks(client_id,paper_id,created_at DESC,id DESC);
CREATE INDEX IF NOT EXISTS tasks_active ON tasks(status,client_id,fingerprint);
CREATE INDEX IF NOT EXISTS tasks_expiry ON tasks(expires_at);
CREATE TABLE IF NOT EXISTS operations(
 client_id TEXT NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
 key_hash TEXT NOT NULL,kind TEXT NOT NULL,fingerprint TEXT NOT NULL,
 resource_id TEXT NOT NULL,expires_at TEXT NOT NULL,PRIMARY KEY(client_id,key_hash)
);
CREATE INDEX IF NOT EXISTS operations_expiry ON operations(expires_at);
CREATE INDEX IF NOT EXISTS operations_resource ON operations(resource_id);
"""
MODEL_RATE_SCHEMA = """
CREATE TABLE IF NOT EXISTS model_rate_reservations (
    id TEXT PRIMARY KEY, account_hash TEXT NOT NULL, owner_id TEXT NOT NULL,
    started_at REAL NOT NULL, lease_until REAL NOT NULL, reserved_tokens INTEGER NOT NULL,
    actual_tokens INTEGER, requests_per_minute INTEGER NOT NULL, tokens_per_minute INTEGER,
    parallel_requests INTEGER NOT NULL, finished_at REAL
);
CREATE INDEX IF NOT EXISTS model_rate_account_start
 ON model_rate_reservations(account_hash,started_at);
CREATE INDEX IF NOT EXISTS model_rate_owner_active ON model_rate_reservations(owner_id,finished_at);
"""
ACTIVE = ("queued", "running", "cancelling")


def now_iso(hours: int = 0) -> str:
    return (
        (datetime.now(UTC) + timedelta(hours=hours))
        .isoformat(timespec="microseconds")
        .replace("+00:00", "Z")
    )


def encode(value) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")
    )


def sha(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def unpack(row) -> dict | None:
    if row is None:
        return None
    return dict(
        **json.loads(row["state"]),
        id=row["id"],
        status=row["status"],
        created_at=row["created_at"],
        expires_at=row["expires_at"],
        artifact_state=row["artifact_state"],
    )


def missing() -> ServiceError:
    return ServiceError("NOT_FOUND", "The requested resource is not available.", 404)


class Database:
    def __init__(self, path: Path):
        self.path = path
        self.instance_id = ""

    @contextmanager
    def connect(self, *, write=False):
        conn = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA secure_delete=ON")
            if write:
                conn.execute("BEGIN IMMEDIATE")
            yield conn
            if conn.in_transaction:
                conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def initialize(self):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.path.is_symlink():
            raise RuntimeError("Invalid database path")
        if not self.path.exists():
            self.path.touch(mode=0o600, exist_ok=True)
        os.chmod(self.path, 0o600)
        with self.connect() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(SCHEMA + MODEL_RATE_SCHEMA)
            c.execute("INSERT OR IGNORE INTO metadata VALUES ('instance',?)", (str(uuid4()),))
            self.instance_id = c.execute(
                "SELECT value FROM metadata WHERE name='instance'"
            ).fetchone()[0]

    def create_client(self, client_id: str, label: str, token_hash: str) -> None:
        with self.connect(write=True) as c:
            c.execute(
                "INSERT INTO clients VALUES (?,?,?,?)", (client_id, label, token_hash, now_iso())
            )

    def authenticate(self, token: str) -> dict:
        with self.connect() as c:
            row = c.execute(
                "SELECT id,label FROM clients WHERE token_hash=?", (sha(token),)
            ).fetchone()
        if not row:
            raise ServiceError("UNAUTHORIZED", "A valid client token is required.", 401)
        return dict(row)

    def lookup(
        self, owner: str, key: str, kind: str | None = None, fingerprint: str | None = None
    ) -> dict | None:
        with self.connect() as c:
            row = c.execute(
                "SELECT * FROM operations WHERE client_id=? AND key_hash=?", (owner, sha(key))
            ).fetchone()
            if not row:
                return None
            if kind is not None and (row["kind"] != kind or row["fingerprint"] != fingerprint):
                raise ServiceError(
                    "IDEMPOTENCY_CONFLICT", "The key is bound to another operation.", 409
                )
            rid = row["resource_id"]
            if row["kind"] == "upload":
                resource = c.execute(
                    "SELECT id AS upload_id,sha256,bytes,pages,expires_at FROM uploads WHERE "
                    "id=? AND client_id=? AND expires_at>?",
                    (rid, owner, now_iso()),
                ).fetchone()
                if resource:
                    return dict(kind="upload", id=rid, upload=dict(resource))
            else:
                task = unpack(
                    c.execute(
                        "SELECT * FROM tasks WHERE id=? AND client_id=?", (rid, owner)
                    ).fetchone()
                )
                if task:
                    return dict(kind="translation", id=rid, task=task)
        raise ServiceError(
            "OPERATION_CLOSED", "The receipt is closed. Review before making another request.", 410
        )

    @staticmethod
    def _receipt(c, owner: str, key: str, kind: str, fingerprint: str, rid: str, until: str):
        c.execute(
            "INSERT INTO operations VALUES(?,?,?,?,?,?)",
            (owner, sha(key), kind, fingerprint, rid, until),
        )

    def record_upload(self, owner: str, key: str, upload: dict, until: str):
        with self.connect(write=True) as c:
            c.execute(
                "INSERT INTO uploads VALUES(?,?,?,?,?,?)",
                (
                    upload["upload_id"],
                    owner,
                    upload["sha256"],
                    upload["bytes"],
                    upload["pages"],
                    upload["expires_at"],
                ),
            )
            self._receipt(c, owner, key, "upload", upload["sha256"], upload["upload_id"], until)

    def upload(self, owner: str, rid: str) -> dict:
        with self.connect() as c:
            row = c.execute(
                "SELECT * FROM uploads WHERE id=? AND client_id=?", (rid, owner)
            ).fetchone()
        if not row:
            raise missing()
        if row["expires_at"] <= now_iso():
            raise ServiceError("UPLOAD_EXPIRED", "The upload has expired.", 410)
        return dict(row)

    def upload_usage(self, owner: str) -> tuple[int, int, int]:
        with self.connect() as c:
            count, total = c.execute(
                "SELECT count(*),coalesce(sum(bytes),0) FROM uploads WHERE client_id=?", (owner,)
            ).fetchone()
            return (
                count,
                total,
                c.execute("SELECT coalesce(sum(bytes),0) FROM uploads").fetchone()[0],
            )

    def drop_upload(self, owner: str, rid: str):
        with self.connect(write=True) as c:
            if not c.execute(
                "DELETE FROM uploads WHERE client_id=? AND id=?", (owner, rid)
            ).rowcount:
                raise missing()

    def active(self, owner: str, fingerprint: str, key: str, until: str) -> dict | None:
        with self.connect(write=True) as c:
            row = c.execute(
                "SELECT * FROM tasks WHERE client_id=? AND fingerprint=? AND status IN "
                "('queued','running')",
                (owner, fingerprint),
            ).fetchone()
            if row:
                self._receipt(c, owner, key, "translation", fingerprint, row["id"], until)
            return unpack(row)

    def enqueue(self, owner: str, key: str, fingerprint: str, info: dict, until: str):
        data = info.copy()
        rid = data.pop("id")
        created = data.pop("created_at")
        expires = data.pop("expires_at")
        paper = data["source"].get("paper_id") or data["source"].get("reader_paper_id")
        with self.connect(write=True) as c:
            c.execute(
                "INSERT INTO tasks(id,client_id,fingerprint,paper_id,created_at,expires_at,"
                "status,artifact_state,state) VALUES (?,?,?,?,?,?,'queued','none',?)",
                (rid, owner, fingerprint, paper, created, expires, encode(data)),
            )
            self._receipt(c, owner, key, "translation", fingerprint, rid, until)

    def read_task(self, owner: str, rid: str) -> tuple[dict, dict]:
        with self.connect() as c:
            row = c.execute(
                "SELECT * FROM tasks WHERE client_id=? AND id=?", (owner, rid)
            ).fetchone()
        if row is None:
            raise missing()
        return unpack(row), json.loads(row["artifacts"])

    def list(
        self, owner: str, limit: int, after: tuple[str, str] | None, paper_id: str | None
    ) -> list[tuple[dict, dict]]:
        sql = "SELECT * FROM tasks WHERE client_id=?"
        args = [owner]
        if paper_id:
            sql += " AND paper_id=?"
            args.append(paper_id)
        if after:
            sql += " AND (created_at,id)<(?,?)"
            args.extend(after)
        sql += " ORDER BY created_at DESC,id DESC LIMIT ?"
        with self.connect() as c:
            return [(unpack(r), json.loads(r["artifacts"])) for r in c.execute(sql, (*args, limit))]

    def update(
        self,
        rid: str,
        when: tuple[str, ...],
        *,
        status: str | None = None,
        artifacts: dict | None = None,
        artifact_state: str | None = None,
        expires_at: str | None = None,
        **values,
    ) -> bool:
        """Advance state inside a short writer transaction, checking the old status."""
        with self.connect(write=True) as c:
            row = c.execute("SELECT * FROM tasks WHERE id=?", (rid,)).fetchone()
            if not row or row["status"] not in when:
                return False
            state = json.loads(row["state"])
            if values.get("error") and "progress" not in values:
                values["error"]["stage"] = state["progress"]["stage"]
                values["progress"] = dict(stage=status, percent=state["progress"]["percent"])
            state.update(values, updated_at=now_iso())
            files = artifacts if artifacts is not None else json.loads(row["artifacts"])
            state["available_outputs"] = sorted(files)
            size = sum(f["bytes"] for f in files.values())
            result = c.execute(
                "UPDATE tasks SET status=?,state=?,artifact_state=?,artifacts=?,"
                "artifact_bytes=?,expires_at=? WHERE id=? AND status=?",
                (
                    status or row["status"],
                    encode(state),
                    artifact_state or row["artifact_state"],
                    encode(files),
                    size,
                    expires_at or row["expires_at"],
                    rid,
                    row["status"],
                ),
            )
            return result.rowcount == 1

    def usage(self, rid: str, usage: Usage) -> None:
        state = "known" if usage.status == "complete" else usage.status
        if not self.update(
            rid, ("running", "cancelling"), usage=usage.model_dump(), usage_state=state
        ):
            raise ServiceError("TASK_CANCELLED", "The task no longer accepts model calls.", 409)

    def stored_bytes(self, owner: str) -> tuple[int, int]:
        with self.connect() as c:
            return tuple(
                c.execute(
                    "SELECT coalesce(sum(CASE WHEN client_id=? THEN artifact_bytes "
                    "END),0),coalesce(sum(artifact_bytes),0) FROM tasks",
                    (owner,),
                ).fetchone()
            )

    def drop_task(self, owner: str, rid: str):
        with self.connect(write=True) as c:
            if not c.execute("DELETE FROM tasks WHERE client_id=? AND id=?", (owner, rid)).rowcount:
                raise missing()

    def recover(self):
        # The store lock excludes live workers. Release their local slots but
        # keep dispatched requests and worst-case tokens in the rate window.
        with self.connect(write=True) as c:
            c.execute(
                "UPDATE model_rate_reservations SET finished_at=? WHERE finished_at IS NULL",
                (time.time(),),
            )
            ids = [
                r[0]
                for r in c.execute(
                    "SELECT id FROM tasks WHERE status IN ('running','queued','cancelling')"
                )
            ]
        for rid in ids:
            self.update(
                rid,
                ACTIVE,
                status="failed",
                error={
                    "code": "WORKER_RESTARTED",
                    "message": "The service restarted. Check recorded usage before retrying.",
                },
                progress={"stage": "interrupted", "percent": 0},
            )

    def prune(self, receipt_hours: int) -> tuple[set[str], set[str]]:
        now = now_iso()
        with self.connect(write=True) as c:
            c.execute("DELETE FROM uploads WHERE expires_at<=?", (now,))
            c.execute(
                "DELETE FROM tasks WHERE expires_at<=? AND status NOT IN "
                "('running','queued','cancelling')",
                (now_iso(-receipt_hours),),
            )
            c.execute(
                "DELETE FROM operations WHERE expires_at<=? AND resource_id NOT IN (SELECT "
                "id FROM tasks UNION SELECT id FROM uploads)",
                (now,),
            )
            c.execute(
                "DELETE FROM model_rate_reservations WHERE "
                "started_at<strftime('%s','now')-120 AND (finished_at IS NOT NULL OR "
                "lease_until<strftime('%s','now'))"
            )
            uploads = {r[0] for r in c.execute("SELECT id FROM uploads")}
            expired = [
                r[0]
                for r in c.execute(
                    "SELECT id FROM tasks WHERE expires_at<=? AND artifact_state IN "
                    "('available','unavailable')",
                    (now,),
                )
            ]
            jobs = {
                r[0]
                for r in c.execute(
                    "SELECT id FROM tasks WHERE (artifact_state='available' AND "
                    "expires_at>?) OR status IN ('running','queued','cancelling')",
                    (now,),
                )
            }
        for rid in expired:
            self.update(rid, ("succeeded",), artifact_state="expired", artifacts={}, quality=None)
        return jobs, uploads
