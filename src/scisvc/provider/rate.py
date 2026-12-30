"""Coordinate per-model throughput and concurrency across translations using SQLite."""

import asyncio
import hashlib
import secrets
import sqlite3
import time

from scisvc.database import MODEL_RATE_SCHEMA
from scisvc.errors import ServiceError
from scisvc.provider.profile import ProviderInput


class _ModelRequestGate:
    """Share provider-account limits across jobs. No transaction spans an await."""

    def __init__(
        self,
        provider: ProviderInput,
        database_path: str | None,
        owner_id: str,
    ):
        self.provider = provider
        self.retry_at: float | None = 0.0
        self.owner_id = owner_id
        self.lease_seconds = provider.timeout_seconds + 30
        self.account_hash = hashlib.sha256(
            "\0".join(
                (
                    provider.base_url.rstrip("/").casefold(),
                    provider.model.casefold(),
                    provider.api_key.get_secret_value(),
                )
            ).encode("utf-8")
        ).hexdigest()
        self.connection = sqlite3.connect(
            database_path or ":memory:", isolation_level=None, timeout=0
        )
        self.connection.row_factory = sqlite3.Row
        self.connection.executescript(MODEL_RATE_SCHEMA)

    def defer(self, delay: float | None):
        # Only this active gateway shares an explicit upstream refusal.
        # An exhausted retry budget or excessive wait ends this attempt.
        if delay is None:
            self.retry_at = None
        elif self.retry_at is not None:
            self.retry_at = max(self.retry_at, time.monotonic() + delay)

    async def ready(self):
        while self.retry_at is not None:
            remaining = self.retry_at - time.monotonic()
            if remaining <= 0:
                return
            await asyncio.sleep(remaining)
        raise ServiceError(
            "PROVIDER_RATE_LIMITED",
            "The provider refused additional work.",
            502,
            details={"http_status": 429},
        )

    async def acquire(self, reserved_tokens: int) -> str:
        own_tpm = self.provider.max_tokens_per_minute
        if own_tpm is not None and reserved_tokens > own_tpm:
            raise ServiceError(
                "MODEL_BUDGET_EXCEEDED",
                "One bounded model request exceeds the configured tokens-per-minute limit.",
                422,
            )

        while True:
            await self.ready()
            now = time.time()
            connection = self.connection
            try:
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
            if delay <= 0:
                return request_id
            await asyncio.sleep(min(max(delay, 0.01), 0.25))

    def finish(self, reservation: str, actual_tokens: int | None) -> None:
        self.connection.execute(
            "UPDATE model_rate_reservations SET actual_tokens=?, finished_at=? WHERE id=?",
            (actual_tokens, time.time(), reservation),
        )

    def cancel(self, reservation: str) -> None:
        self.connection.execute("DELETE FROM model_rate_reservations WHERE id=?", (reservation,))

    def close(self) -> None:
        self.connection.close()
