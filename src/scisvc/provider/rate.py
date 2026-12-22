"""Coordinate per-model throughput and concurrency across translations using SQLite."""

import hashlib
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from scisvc.database import MODEL_RATE_SCHEMA
from scisvc.errors import ServiceError
from scisvc.provider.profile import ProviderInput


@dataclass(eq=False, slots=True)
class _RateReservation:
    id: str
    started_at: float
    tokens: int


class _ModelRequestGate:
    """Share provider-account RPM, TPM, and concurrency across service workers."""

    def __init__(
        self,
        provider: ProviderInput,
        base_url: str,
        database_path: str | None,
        owner_id: str,
    ):
        self.provider = provider
        self.database_path = str(database_path or ":memory:")
        self.owner_id = owner_id
        self.lease_seconds = provider.timeout_seconds + 30
        self.account_hash = hashlib.sha256(
            "\0".join(
                (
                    base_url.rstrip("/").casefold(),
                    provider.model.casefold(),
                    provider.api_key.get_secret_value(),
                )
            ).encode("utf-8")
        ).hexdigest()
        self._lock = threading.Lock()
        self._memory_connection: sqlite3.Connection | None = None
        if self.database_path == ":memory:":
            self._memory_connection = self._new_connection()
            self._ensure_schema(self._memory_connection)
        else:
            path = Path(self.database_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            connection = self._new_connection()
            try:
                self._ensure_schema(connection)
            finally:
                connection.close()

    def _new_connection(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.database_path, timeout=30, isolation_level=None, check_same_thread=False
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=30000")
        return connection

    @staticmethod
    def _ensure_schema(connection: sqlite3.Connection) -> None:
        connection.executescript(MODEL_RATE_SCHEMA)

    def _connection(self) -> tuple[sqlite3.Connection, bool]:
        if self._memory_connection is not None:
            return self._memory_connection, False
        return self._new_connection(), True

    def acquire(
        self, reserved_tokens: int, cancelled: threading.Event
    ) -> tuple[_RateReservation, float]:
        queued_at = time.monotonic()
        own_tpm = self.provider.max_tokens_per_minute
        if own_tpm is not None and reserved_tokens > own_tpm:
            raise ServiceError(
                "MODEL_BUDGET_EXCEEDED",
                "One bounded model request exceeds the configured tokens-per-minute limit.",
                422,
            )

        while True:
            if cancelled.is_set():
                raise ServiceError("TASK_CANCELLED", "Task closed.", 409)
            now = time.time()
            connection, close_connection = self._connection()
            delay = 0.0
            reservation: _RateReservation | None = None
            try:
                with self._lock:
                    connection.execute("BEGIN IMMEDIATE")
                    connection.execute(
                        "DELETE FROM model_rate_reservations "
                        "WHERE started_at<=? AND (finished_at IS NOT NULL OR lease_until<=?)",
                        (now - 60, now),
                    )
                    recent = connection.execute(
                        "SELECT * FROM model_rate_reservations "
                        "WHERE account_hash=? AND started_at>? ORDER BY started_at",
                        (self.account_hash, now - 60),
                    ).fetchall()
                    active = connection.execute(
                        "SELECT * FROM model_rate_reservations "
                        "WHERE account_hash=? AND finished_at IS NULL AND lease_until>?",
                        (self.account_hash, now),
                    ).fetchall()

                    rpm_limit = min(
                        [self.provider.max_requests_per_minute]
                        + [row["requests_per_minute"] for row in recent]
                    )
                    parallel_limit = min(
                        [self.provider.max_parallel_requests]
                        + [row["parallel_requests"] for row in recent]
                        + [row["parallel_requests"] for row in active]
                    )
                    tpm_limits = [
                        limit
                        for limit in (
                            self.provider.max_tokens_per_minute,
                            *(row["tokens_per_minute"] for row in recent),
                        )
                        if limit is not None
                    ]
                    tpm_limit = min(tpm_limits) if tpm_limits else None

                    delays = []
                    if len(recent) >= rpm_limit:
                        delays.append(recent[0]["started_at"] + 60 - now)
                    if recent:
                        delays.append(recent[-1]["started_at"] + 60 / rpm_limit - now)
                    if tpm_limit is not None:
                        used_tokens = sum(
                            row["actual_tokens"]
                            if row["actual_tokens"] is not None
                            else row["reserved_tokens"]
                            for row in recent
                        )
                        excess = used_tokens + reserved_tokens - tpm_limit
                        if excess > 0:
                            released_tokens = 0
                            for row in recent:
                                released_tokens += (
                                    row["actual_tokens"]
                                    if row["actual_tokens"] is not None
                                    else row["reserved_tokens"]
                                )
                                if released_tokens >= excess:
                                    delays.append(row["started_at"] + 60 - now)
                                    break
                    if len(active) >= parallel_limit:
                        delays.append(min(row["lease_until"] for row in active) - now)

                    delay = max((0.0, *delays))
                    if delay <= 0:
                        request_id = secrets.token_hex(16)
                        reservation = _RateReservation(request_id, now, reserved_tokens)
                        connection.execute(
                            """INSERT INTO model_rate_reservations (
                                id, account_hash, owner_id, started_at, lease_until,
                                reserved_tokens, actual_tokens, requests_per_minute,
                                tokens_per_minute, parallel_requests, finished_at
                            ) VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, NULL)""",
                            (
                                request_id,
                                self.account_hash,
                                self.owner_id,
                                now,
                                now + self.lease_seconds,
                                reserved_tokens,
                                self.provider.max_requests_per_minute,
                                self.provider.max_tokens_per_minute,
                                self.provider.max_parallel_requests,
                            ),
                        )
                    connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
            finally:
                if close_connection:
                    connection.close()

            if reservation is not None:
                return reservation, time.monotonic() - queued_at
            time.sleep(min(max(delay, 0.01), 0.25))

    def finish(self, reservation: _RateReservation, actual_tokens: int | None) -> None:
        connection, close_connection = self._connection()
        try:
            with self._lock, connection:
                connection.execute(
                    "UPDATE model_rate_reservations SET actual_tokens=?, finished_at=? WHERE id=?",
                    (actual_tokens, time.time(), reservation.id),
                )
        finally:
            if close_connection:
                connection.close()

    def cancel(self, reservation: _RateReservation) -> None:
        connection, close_connection = self._connection()
        try:
            with self._lock, connection:
                connection.execute(
                    "DELETE FROM model_rate_reservations WHERE id=?", (reservation.id,)
                )
        finally:
            if close_connection:
                connection.close()

    def close(self) -> None:
        if self._memory_connection is not None:
            with self._lock:
                self._memory_connection.close()
                self._memory_connection = None
