"""Coordinate storage, client quotas and concurrent work across text, PDF and upload paths."""

from __future__ import annotations

import asyncio
import shutil
import time
from collections import defaultdict, deque
from dataclasses import dataclass

from scisvc.config import MiB, Settings
from scisvc.database import Database
from scisvc.errors import ServiceError
from scisvc.sandbox import failure, folder_size


@dataclass(frozen=True, slots=True)
class Reservation:
    owner: str
    kind: str
    reservation: int
    storage: int


class Admission:
    """Make the quota decision before reading a source or contacting a provider."""

    def __init__(self, settings: Settings, db: Database):
        self.settings = settings
        self.db = db
        self._checking = asyncio.Lock()
        self._reservations: dict[str, Reservation] = {}
        self._summary_rate: dict[str, deque[float]] = defaultdict(deque)

    def release(self, rid: str):
        self._reservations.pop(rid, None)

    def record_summary(self, owner: str):
        self._summary_rate[owner].append(time.monotonic())

    async def reserve(self, rid: str, owner: str, kind: str, upload_size: int = 0) -> int:
        limit = self.settings.max_task_output_bytes
        if kind == "pdf":
            output = limit
            storage = self.settings.max_task_workspace_bytes + output + self.settings.max_pdf_bytes
        elif kind == "summary":
            output = storage = min(limit, MiB)
        else:
            output = 0
            storage = upload_size
        async with self._checking:
            if kind != "upload":
                self._admit(owner, kind, output)
            await self._capacity(storage)
            self._reservations[rid] = Reservation(owner, kind, output, storage)
        return output

    async def _capacity(self, required: int):
        root = self.settings.data_dir
        total = self.settings.max_total_storage_bytes
        reserved = sum(j.storage for j in self._reservations.values())
        size = await asyncio.to_thread(folder_size, root, total)
        if size + required + reserved > total:
            raise failure("TOTAL_STORAGE_LIMIT")
        if shutil.disk_usage(root).free < required + reserved + 64 * MiB:
            raise failure("INSUFFICIENT_DISK_SPACE")

    def _admit(self, owner: str, kind: str, bytes_reserved: int):
        if (
            sum(job.kind != "upload" for job in self._reservations.values())
            >= self.settings.max_active_jobs
        ):
            raise ServiceError("QUEUE_FULL", "Wait for a task to finish.", 429)
        if kind == "pdf" and any(
            a.owner == owner and a.kind == "pdf" for a in self._reservations.values()
        ):
            raise ServiceError("PDF_BUSY", "One document per client may be active.", 429)
        if kind == "summary":
            requests = self._summary_rate[owner]
            while requests and requests[0] < time.monotonic() - 60:
                requests.popleft()
            if len(requests) >= self.settings.max_text_requests_per_minute:
                raise ServiceError("RATE_LIMITED", "The text request limit has been reached.", 429)
        client, total = self.db.stored_bytes(owner)
        client += sum(a.reservation for a in self._reservations.values() if a.owner == owner)
        total += sum(a.reservation for a in self._reservations.values())
        if (
            client + bytes_reserved > self.settings.max_client_artifact_bytes
            or total + bytes_reserved > self.settings.max_total_artifact_bytes
        ):
            raise failure("ARTIFACT_STORAGE_LIMIT")
