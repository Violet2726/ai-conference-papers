import json
import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS clients (
    id TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS uploads (
    id TEXT PRIMARY KEY,
    client_id TEXT NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    file_name TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    bytes INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_at TEXT
);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    client_id TEXT NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK (status IN (
        'queued', 'running', 'succeeded', 'failed', 'cancelled', 'expired'
    )),
    idempotency_hash TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    source_type TEXT NOT NULL,
    source_ref TEXT NOT NULL,
    source_sha256 TEXT NOT NULL,
    source_pages INTEGER,
    source_info_json TEXT NOT NULL,
    provider_model TEXT NOT NULL,
    provider_host TEXT NOT NULL,
    target_language TEXT NOT NULL,
    start_page INTEGER,
    end_page INTEGER,
    outputs_json TEXT NOT NULL,
    progress_stage TEXT,
    progress_percent REAL NOT NULL DEFAULT 0,
    usage_json TEXT,
    metrics_json TEXT,
    error_code TEXT,
    error_message TEXT,
    artifacts_json TEXT,
    UNIQUE(client_id, idempotency_hash)
);
CREATE INDEX IF NOT EXISTS jobs_owner_status ON jobs(client_id, status);
CREATE INDEX IF NOT EXISTS jobs_expiry ON jobs(expires_at);
CREATE INDEX IF NOT EXISTS uploads_expiry ON uploads(expires_at);
CREATE TABLE IF NOT EXISTS upload_tombstones (
    client_id TEXT NOT NULL,
    upload_id TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    deleted_at TEXT NOT NULL,
    PRIMARY KEY (client_id, upload_id)
);
"""

MODEL_RATE_SCHEMA = """
CREATE TABLE IF NOT EXISTS model_rate_reservations (
    id TEXT PRIMARY KEY,
    account_hash TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    started_at REAL NOT NULL,
    lease_until REAL NOT NULL,
    reserved_tokens INTEGER NOT NULL,
    actual_tokens INTEGER,
    requests_per_minute INTEGER NOT NULL,
    tokens_per_minute INTEGER,
    parallel_requests INTEGER NOT NULL,
    finished_at REAL
);
CREATE INDEX IF NOT EXISTS model_rate_account_start
    ON model_rate_reservations(account_hash, started_at);
CREATE INDEX IF NOT EXISTS model_rate_owner_active
    ON model_rate_reservations(owner_id, finished_at);
"""


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    data = dict(row)
    for key in ("outputs_json", "source_info_json", "usage_json", "metrics_json", "artifacts_json"):
        raw = data.pop(key, None)
        data[key.removesuffix("_json")] = json.loads(raw) if raw else None
    return data


class Database:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            self.path.parent.chmod(0o700)

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10, isolation_level="IMMEDIATE")
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=10000")
        return conn

    def initialize(self) -> None:
        with self.connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA)
            conn.executescript(MODEL_RATE_SCHEMA)
            columns = {row[1] for row in conn.execute("PRAGMA table_info(uploads)")}
            if "used_at" not in columns:
                conn.execute("ALTER TABLE uploads ADD COLUMN used_at TEXT")

    def finish_abandoned_model_requests(self, owner_id: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE model_rate_reservations SET finished_at=? "
                "WHERE owner_id=? AND finished_at IS NULL",
                (datetime.now(UTC).timestamp(), owner_id),
            )

    def prune_model_rate_reservations(self) -> None:
        now = datetime.now(UTC).timestamp()
        with self.connect() as conn:
            conn.execute(
                "DELETE FROM model_rate_reservations "
                "WHERE started_at<=? AND (finished_at IS NOT NULL OR lease_until<=?)",
                (now - 60, now),
            )

    def create_client(self, client_id: str, label: str, token_hash: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO clients(id,label,token_hash,created_at) VALUES(?,?,?,?)",
                (client_id, label, token_hash, now_iso()),
            )

    def get_client_by_token(self, token_hash: str) -> dict[str, str] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT id,label FROM clients WHERE token_hash=?", (token_hash,)
            ).fetchone()
        return dict(row) if row else None

    def add_upload(
        self,
        upload_id: str,
        client_id: str,
        file_name: str,
        sha256: str,
        size: int,
        expires_at: str,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO uploads(
                    id,client_id,file_name,sha256,bytes,created_at,expires_at
                ) VALUES(?,?,?,?,?,?,?)""",
                (upload_id, client_id, file_name, sha256, size, now_iso(), expires_at),
            )
            conn.execute(
                "DELETE FROM upload_tombstones WHERE client_id=? AND upload_id=?",
                (client_id, upload_id),
            )

    def get_upload(self, client_id: str, upload_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM uploads WHERE client_id=? AND id=?", (client_id, upload_id)
            ).fetchone()
        return dict(row) if row else None

    def delete_upload(self, client_id: str, upload_id: str) -> bool:
        # The tombstone keeps the idempotency key bound to the bytes it first
        # carried: after eviction/expiry/deletion the same key may revive the
        # upload only with identical content, never silently point the same
        # upload_id at a different paper.
        with self.connect() as conn:
            row = conn.execute(
                "SELECT sha256 FROM uploads WHERE client_id=? AND id=?",
                (client_id, upload_id),
            ).fetchone()
            if row is None:
                return False
            conn.execute("DELETE FROM uploads WHERE client_id=? AND id=?", (client_id, upload_id))
            conn.execute(
                """INSERT INTO upload_tombstones(client_id,upload_id,sha256,deleted_at)
                   VALUES(?,?,?,?)
                   ON CONFLICT(client_id,upload_id)
                   DO UPDATE SET sha256=excluded.sha256, deleted_at=excluded.deleted_at""",
                (client_id, upload_id, row["sha256"], now_iso()),
            )
        return True

    def upload_tombstone_sha(self, client_id: str, upload_id: str) -> str | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT sha256 FROM upload_tombstones WHERE client_id=? AND upload_id=?",
                (client_id, upload_id),
            ).fetchone()
        return row["sha256"] if row else None

    def prune_upload_tombstones(self, before: str) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM upload_tombstones WHERE deleted_at<?", (before,))

    def mark_upload_used(self, client_id: str, upload_id: str) -> None:
        # used_at is the last-use time: eviction is LRU over the reuse cache,
        # so a preview that was just followed by a full task must not be the
        # first victim merely because it was created earliest.
        with self.connect() as conn:
            conn.execute(
                "UPDATE uploads SET used_at=? WHERE client_id=? AND id=?",
                (now_iso(), client_id, upload_id),
            )

    def client_uploads(self, client_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT * FROM uploads WHERE client_id=?
                   ORDER BY COALESCE(used_at, created_at), created_at, id""",
                (client_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def all_uploads(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM uploads ORDER BY COALESCE(used_at, created_at), created_at, id"
            ).fetchall()
        return [dict(row) for row in rows]

    def upload_usage(self, client_id: str | None = None) -> tuple[int, int]:
        with self.connect() as conn:
            if client_id is None:
                row = conn.execute(
                    "SELECT count(*) AS n,COALESCE(sum(bytes),0) AS size FROM uploads"
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT count(*) AS n,COALESCE(sum(bytes),0) AS size "
                    "FROM uploads WHERE client_id=?",
                    (client_id,),
                ).fetchone()
        return int(row["n"]), int(row["size"])

    def succeeded_jobs(self, client_id: str | None = None) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if client_id is None:
                rows = conn.execute("SELECT * FROM jobs WHERE status='succeeded'").fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM jobs WHERE status='succeeded' AND client_id=?",
                    (client_id,),
                ).fetchall()
        return [_row(row) for row in rows if row]

    def expired_uploads(self, now: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM uploads WHERE expires_at<=?", (now,)).fetchall()
        return [dict(row) for row in rows]

    def insert_job(self, values: dict[str, Any]) -> dict[str, Any]:
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO jobs(
                    id,client_id,status,idempotency_hash,request_hash,created_at,updated_at,expires_at,
                    source_type,source_ref,source_sha256,source_pages,source_info_json,provider_model,provider_host,
                    target_language,start_page,end_page,outputs_json
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    values["id"],
                    values["client_id"],
                    "queued",
                    values["idempotency_hash"],
                    values["request_hash"],
                    values["created_at"],
                    values["updated_at"],
                    values["expires_at"],
                    values["source_type"],
                    values["source_ref"],
                    values["source_sha256"],
                    values.get("source_pages"),
                    json.dumps(values["source_info"]),
                    values["provider_model"],
                    values["provider_host"],
                    values["target_language"],
                    values.get("start_page"),
                    values.get("end_page"),
                    json.dumps(values["outputs"]),
                ),
            )
            row = conn.execute(
                "SELECT * FROM jobs WHERE client_id=? AND id=?",
                (values["client_id"], values["id"]),
            ).fetchone()
        return _row(row)

    def get_job(self, client_id: str, job_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM jobs WHERE client_id=? AND id=?", (client_id, job_id)
            ).fetchone()
        return _row(row)

    def recent_jobs(
        self,
        client_id: str,
        limit: int = 20,
        before_created_at: str | None = None,
        before_id: str | None = None,
        paper_id: str | None = None,
    ) -> list[dict[str, Any]]:
        # Keyset pagination over (created_at, id): both descending, so a
        # page boundary inside a same-timestamp group neither repeats nor
        # skips rows, and new jobs arriving mid-walk never shift older
        # pages the way OFFSET would.
        safe_limit = max(1, min(int(limit), 50))
        query = "SELECT * FROM jobs WHERE client_id=?"
        params: list[Any] = [client_id]
        if paper_id is not None:
            # One catalog paper's tasks: paper-source tasks carry
            # paper_id, uploads submitted from its reader page carry
            # reader_paper_id. Both live in source_info_json.
            query += (
                " AND (json_extract(source_info_json,'$.paper_id')=?"
                " OR json_extract(source_info_json,'$.reader_paper_id')=?)"
            )
            params += [paper_id, paper_id]
        if before_created_at is not None and before_id is not None:
            query += " AND (created_at<? OR (created_at=? AND id<?))"
            params += [before_created_at, before_created_at, before_id]
        query += " ORDER BY created_at DESC, id DESC LIMIT ?"
        params.append(safe_limit)
        with self.connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [_row(row) for row in rows if row is not None]

    def get_job_any_owner(self, job_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return _row(row)

    def get_job_by_idempotency(
        self, client_id: str, idempotency_hash: str
    ) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM jobs WHERE client_id=? AND idempotency_hash=?",
                (client_id, idempotency_hash),
            ).fetchone()
        return _row(row)

    def active_jobs_for_client(self, client_id: str) -> int:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT count(*) AS n FROM jobs WHERE client_id=? "
                "AND status IN ('queued','running')",
                (client_id,),
            ).fetchone()
        return int(row["n"])

    def active_jobs(self) -> int:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT count(*) AS n FROM jobs WHERE status IN ('queued','running')"
            ).fetchone()
        return int(row["n"])

    def active_job_rows(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM jobs WHERE status IN ('queued','running') ORDER BY created_at"
            ).fetchall()
        return [_row(row) for row in rows if row]

    def job_storage_rows(self) -> list[dict[str, str]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT id,status FROM jobs").fetchall()
        return [{"id": str(row["id"]), "status": str(row["status"])} for row in rows]

    def upload_ids(self) -> set[str]:
        with self.connect() as conn:
            rows = conn.execute("SELECT id FROM uploads").fetchall()
        return {str(row["id"]) for row in rows}

    def set_running(self, job_id: str) -> None:
        with self.connect() as conn:
            conn.execute(
                """UPDATE jobs SET status='running', updated_at=?, progress_stage='Starting',
                   progress_percent=0 WHERE id=? AND status='queued'""",
                (now_iso(), job_id),
            )

    def set_progress(
        self, job_id: str, stage: str, percent: float, page_count: int | None = None
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """UPDATE jobs SET updated_at=?,progress_stage=?,progress_percent=?,
                   source_pages=COALESCE(?,source_pages) WHERE id=? AND status='running'""",
                (now_iso(), stage[:100], min(99.9, max(0, percent)), page_count, job_id),
            )

    def set_usage(self, job_id: str, usage: dict[str, Any]) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE jobs SET usage_json=?,updated_at=? WHERE id=? AND status='running'",
                (json.dumps(usage), now_iso(), job_id),
            )

    def set_succeeded(
        self,
        job_id: str,
        usage: dict[str, Any],
        metrics: dict[str, Any],
        artifacts: dict[str, str],
        source_pages: int,
        expires_at: str,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """UPDATE jobs SET status='succeeded', updated_at=?, expires_at=?,
                   progress_stage='Complete', progress_percent=100, source_pages=?,
                   usage_json=?, metrics_json=?, artifacts_json=?, error_code=NULL,
                   error_message=NULL WHERE id=? AND status='running'""",
                (
                    now_iso(),
                    expires_at,
                    source_pages,
                    json.dumps(usage),
                    json.dumps(metrics),
                    json.dumps(artifacts),
                    job_id,
                ),
            )

    def set_terminal(
        self,
        job_id: str,
        status: str,
        code: str,
        message: str,
        usage: dict[str, Any] | None = None,
        metrics: dict[str, Any] | None = None,
    ) -> None:
        if status not in {"failed", "cancelled"}:
            raise ValueError("invalid terminal status")
        with self.connect() as conn:
            conn.execute(
                """UPDATE jobs SET status=?, updated_at=?, error_code=?, error_message=?,
                   usage_json=COALESCE(?,usage_json),metrics_json=COALESCE(?,metrics_json)
                   WHERE id=? AND status IN ('queued','running')""",
                (
                    status,
                    now_iso(),
                    code,
                    message,
                    json.dumps(usage) if usage is not None else None,
                    json.dumps(metrics) if metrics is not None else None,
                    job_id,
                ),
            )

    def recover_interrupted(self) -> list[str]:
        now = now_iso()
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id FROM jobs WHERE status IN ('queued','running')"
            ).fetchall()
            conn.execute(
                """UPDATE jobs SET status='failed', updated_at=?, error_code='WORKER_RESTARTED',
                   error_message=? WHERE status IN ('queued','running')""",
                (now, "The service restarted before the task completed; submit it again."),
            )
        return [str(row["id"]) for row in rows]

    def set_artifacts(self, job_id: str, artifacts: dict[str, str]) -> None:
        """Record which output files still exist for a succeeded job.

        Artifact availability is per kind: losing one output file must not
        expire the task or destroy the surviving outputs. The task only
        expires when no artifact remains.
        """
        with self.connect() as conn:
            if artifacts:
                conn.execute(
                    """UPDATE jobs SET updated_at=?, artifacts_json=?
                       WHERE id=? AND status='succeeded'""",
                    (now_iso(), json.dumps(artifacts), job_id),
                )
            else:
                conn.execute(
                    """UPDATE jobs SET status='expired', updated_at=?,
                       progress_stage='Artifact missing',
                       artifacts_json=NULL, error_code='ARTIFACT_MISSING',
                       error_message='The stored output file is missing.'
                       WHERE id=? AND status='succeeded'""",
                    (now_iso(), job_id),
                )

    def expired_jobs(self, now: str) -> list[str]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id FROM jobs WHERE status='succeeded' AND expires_at<=?", (now,)
            ).fetchall()
            conn.execute(
                """UPDATE jobs SET status='expired', updated_at=?, progress_stage='Expired',
                   artifacts_json=NULL WHERE status='succeeded' AND expires_at<=?""",
                (now, now),
            )
        return [str(row["id"]) for row in rows]

    def delete_job(self, client_id: str, job_id: str) -> bool:
        with self.connect() as conn:
            result = conn.execute(
                "DELETE FROM jobs WHERE client_id=? AND id=?", (client_id, job_id)
            )
        return result.rowcount == 1

    def delete_old_job_rows(self, cutoff: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "DELETE FROM jobs WHERE status IN ('failed','cancelled','expired') "
                "AND updated_at<=?",
                (cutoff,),
            )
