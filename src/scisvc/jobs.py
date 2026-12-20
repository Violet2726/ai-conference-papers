import asyncio
import hashlib
import json
import logging
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from scisvc.config import Settings
from scisvc.database import Database, now_iso
from scisvc.errors import SAFE_ERRORS, ServiceError
from scisvc.models import ProviderInput, TranslationRequest
from scisvc.providers import CompletionUsage, public_usage

logger = logging.getLogger(__name__)
_PROCESS_LOCK_GUARD = threading.Lock()
_PROCESS_LOCK_PATHS: set[str] = set()
_MAX_WORKER_EVENT_BYTES = 1024 * 1024


def _normalize_no_proxy(value: str) -> str:
    """Return NO_PROXY entries in the form httpx accepts.

    httpx brackets bare IPv6 entries itself ("::1" is valid), but a
    pre-bracketed entry ("[::1]") makes it build an invalid proxy
    mount and raise InvalidURL, which would keep asset warmup from
    ever succeeding even with every asset already cached. Some
    environments export both forms side by side.
    """
    entries = []
    for entry in value.split(","):
        entry = entry.strip()
        if not entry:
            continue
        host, slash, prefix = entry.partition("/")
        if host.startswith("[") and host.endswith("]") and host.count(":") >= 2:
            entry = f"{host[1:-1]}{slash}{prefix}"
        if entry not in entries:
            entries.append(entry)
    return ",".join(entries)


@contextmanager
def _asset_warmup_environment():
    """Temporarily normalize NO_PROXY for BabelDOC's httpx client.

    Asset warmup is the one egress path that trusts the process proxy
    environment; provider and catalog clients use trust_env=False.
    The caller's environment is restored afterwards.
    """
    saved = {key: os.environ.get(key) for key in ("NO_PROXY", "no_proxy")}
    for key, value in saved.items():
        if value:
            os.environ[key] = _normalize_no_proxy(value)
    try:
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _canonical_hash(value: dict) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def _idempotency_hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _provider_host(provider: ProviderInput) -> str:
    return (urlsplit(provider.base_url).hostname or "").lower()


def _provider_worker_payload(provider: ProviderInput) -> dict:
    # Derived from the model so a future field cannot be silently
    # forgotten here (supports_reasoning_effort was, which left full
    # PDF translation running without the declared reasoning effort).
    # The secret is injected explicitly because model_dump masks it.
    payload = provider.model_dump(mode="json")
    payload["base_url"] = provider.base_url.rstrip("/")
    payload["api_key"] = provider.api_key.get_secret_value()
    return payload


def _usage_with_price(provider: ProviderInput, raw: dict) -> dict:
    usage = public_usage(
        provider,
        CompletionUsage(
            raw.get("prompt_tokens"),
            raw.get("completion_tokens"),
            raw.get("status", "unknown"),
            raw.get("model_requests", 0),
            raw.get("unreported_requests", 0),
        ),
    )
    return usage.model_dump(mode="json")


@dataclass(eq=False, slots=True)
class Admission:
    client_id: str
    idempotency_hash: str
    request_hash: str
    source_reservation_bytes: int
    event: asyncio.Event
    upload_id: str | None = None


class TaskManager:
    def __init__(self, settings: Settings, database: Database):
        self.settings = settings
        self.database = database
        self.pending: deque[str] = deque()
        self.wakeup = asyncio.Event()
        self.runtime: dict[str, ProviderInput] = {}
        self.processes: dict[str, subprocess.Popen] = {}
        self.admissions: dict[tuple[str, str], Admission] = {}
        self.admission_clients: dict[str, tuple[str, str]] = {}
        self.leased_uploads: dict[str, int] = {}
        self.upload_reservations: dict[str, int] = {}
        self.active_upload_staging: set[str] = set()
        self.active_intake: set[str] = set()
        self.artifact_downloads: dict[str, int] = {}
        self.resource_failures: dict[str, str] = {}
        self.resource_metrics: dict[str, dict[str, int | float]] = {}
        self.runner: asyncio.Task | None = None
        self.cleanup_runner: asyncio.Task | None = None
        self.asset_runner: asyncio.Task | None = None
        self._assets_ready = False
        self._asset_error: str | None = None
        self.lock = asyncio.Lock()
        self._cleanup_healthy = True
        self._stopping = False
        self._process_lock_file = None
        self._process_lock_path: str | None = None

    @property
    def task_system_ready(self) -> bool:
        return bool(
            not self._stopping
            and self._process_lock_file is not None
            and self.runner is not None
            and not self.runner.done()
            and self.cleanup_runner is not None
            and not self.cleanup_runner.done()
            and self._cleanup_healthy
        )

    @property
    def ready(self) -> bool:
        return self.task_system_ready and self._assets_ready

    def _retained_artifact_bytes(self, client_id: str | None = None) -> int:
        total = 0
        for task in self.database.succeeded_jobs(client_id):
            task_dir = (self.settings.task_root / task["id"]).resolve()
            for relative in (task.get("artifacts") or {}).values():
                path = (task_dir / relative).resolve()
                try:
                    path.relative_to(task_dir)
                except ValueError:
                    continue
                if path.is_file():
                    total += path.stat().st_size
        return total

    async def start(self) -> None:
        self._stopping = False
        self._assets_ready = False
        self._asset_error = None
        self._acquire_process_lock()
        try:
            await self._start_locked()
        except BaseException:
            self._release_process_lock()
            raise

    async def _start_locked(self) -> None:
        self.database.initialize()
        self.ensure_private_directory(self.settings.task_root)
        self.ensure_private_directory(self.settings.upload_root)
        self.ensure_private_directory(self.settings.intake_root)
        for job_id in self.database.recover_interrupted():
            self._remove_tree(self.settings.task_root / job_id)
        for row in self.database.job_storage_rows():
            task_dir = self.settings.task_root / row["id"]
            if row["status"] in {"failed", "cancelled", "expired"}:
                self._remove_tree(task_dir)
            elif row["status"] == "succeeded":
                self._remove_file(task_dir / "source.pdf")
                self._remove_tree(task_dir / "work")
        known_uploads = self.database.upload_ids()
        for child in self.settings.upload_root.iterdir():
            if child.is_dir() and child.name not in known_uploads:
                self._remove_tree(child)
        for child in self.settings.intake_root.iterdir():
            if child.is_dir():
                self._remove_tree(child)
        await self.cleanup_once()
        self.runner = asyncio.create_task(self._run_queue(), name="translation-queue")
        self.cleanup_runner = asyncio.create_task(self._run_cleanup(), name="translation-cleanup")
        self.asset_runner = asyncio.create_task(self._warm_assets(), name="babeldoc-assets")

    @property
    def assets_ready(self) -> bool:
        return self._assets_ready

    @property
    def asset_state(self) -> str:
        if self._assets_ready:
            return "ready"
        return "unavailable" if self._asset_error else "initializing"

    @property
    def asset_error_type(self) -> str | None:
        return self._asset_error

    async def _warm_assets(self) -> None:
        while not self._stopping:
            try:
                from babeldoc.assets.assets import async_warmup

                with _asset_warmup_environment():
                    await async_warmup()
                self._assets_ready = True
                self._asset_error = None
                return
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._assets_ready = False
                self._asset_error = type(exc).__name__
                logger.error("BabelDOC asset initialization failed (%s)", type(exc).__name__)
                await asyncio.sleep(60)

    @staticmethod
    def worker_environment() -> dict[str, str]:
        allowed = {
            "PATH",
            "SYSTEMROOT",
            "WINDIR",
            "TEMP",
            "TMP",
            "USERPROFILE",
            "APPDATA",
            "LOCALAPPDATA",
            "LANG",
            "LC_ALL",
            "TZ",
        }
        env = {key: value for key, value in os.environ.items() if key in allowed}
        env["PYTHONUTF8"] = "1"
        # Workers and asset warmup must import the same scisvc package as
        # this process, including from a source checkout where the package
        # is only reachable through PYTHONPATH.
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
        # BabelDOC resolves its asset cache from Path.home() at import
        # time. Without HOME in the stripped worker environment it falls
        # back to the passwd entry, which can differ from the service
        # process home that asset warmup populated.
        env["HOME"] = str(Path.home())
        return env

    async def stop(self) -> None:
        self._stopping = True
        try:
            await self._stop_active_work()
        finally:
            self._release_process_lock()

    async def _stop_active_work(self) -> None:
        async with self.lock:
            active = self.database.active_job_rows()
            for task in active:
                self.database.set_terminal(
                    task["id"],
                    "failed",
                    "WORKER_SHUTDOWN",
                    SAFE_ERRORS["WORKER_SHUTDOWN"][0],
                )
            self.runtime.clear()
            self.pending.clear()
            self.wakeup.set()
            processes = list(self.processes.values())
            admissions = list(self.admissions.values())
            self.admissions.clear()
            self.admission_clients.clear()
            self.leased_uploads.clear()
            self.upload_reservations.clear()
            self.active_upload_staging.clear()
            self.active_intake.clear()
            for admission in admissions:
                admission.event.set()
        for process in processes:
            await self._terminate(process)
        if self.runner:
            self.runner.cancel()
            try:
                await self.runner
            except asyncio.CancelledError:
                pass
        if self.cleanup_runner:
            self.cleanup_runner.cancel()
            try:
                await self.cleanup_runner
            except asyncio.CancelledError:
                pass
        if self.asset_runner:
            self.asset_runner.cancel()
            try:
                await self.asset_runner
            except asyncio.CancelledError:
                pass
        for task in active:
            latest = self._get_job_any_owner(task["id"])
            task_dir = self.settings.task_root / task["id"]
            if latest and latest["status"] == "succeeded":
                self._remove_file(task_dir / "source.pdf")
                self._remove_tree(task_dir / "work")
            else:
                self._remove_tree(task_dir)

    def _acquire_process_lock(self) -> None:
        path = str((self.settings.data_dir / ".services.lock").resolve())
        with _PROCESS_LOCK_GUARD:
            if path in _PROCESS_LOCK_PATHS:
                raise RuntimeError(
                    "Another services application instance already owns this data directory."
                )
            stream = (self.settings.data_dir / ".services.lock").open("a+b")
            stream.seek(0, os.SEEK_END)
            if stream.tell() == 0:
                stream.write(b"\0")
                stream.flush()
            stream.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                stream.close()
                raise RuntimeError(
                    "Another services process already owns this data directory."
                ) from exc
            _PROCESS_LOCK_PATHS.add(path)
            self._process_lock_file = stream
            self._process_lock_path = path

    def _release_process_lock(self) -> None:
        stream = self._process_lock_file
        path = self._process_lock_path
        if stream is None or path is None:
            return
        with _PROCESS_LOCK_GUARD:
            try:
                if os.name == "nt":
                    import msvcrt

                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
            finally:
                stream.close()
                _PROCESS_LOCK_PATHS.discard(path)
                self._process_lock_file = None
                self._process_lock_path = None

    def check_idempotent(
        self, client_id: str, request: TranslationRequest, source_identity: str
    ) -> dict | None:
        key_hash = _idempotency_hash(str(request.idempotency_key))
        request_hash = self._request_hash(request, source_identity)
        existing = self.database.get_job_by_idempotency(client_id, key_hash)
        if existing:
            if existing["request_hash"] != request_hash:
                raise ServiceError(
                    "IDEMPOTENCY_KEY_REUSED",
                    "This idempotency key was already used for a different request.",
                    409,
                )
            return existing
        return None

    @staticmethod
    def _request_hash(request: TranslationRequest, source_identity: str) -> str:
        provider = request.provider
        # Every provider field except the secret is part of the request
        # identity, derived from the model so a future field cannot be
        # silently forgotten here (supports_reasoning_effort was).
        provider_fingerprint = provider.model_dump(mode="json", exclude={"api_key"})
        provider_fingerprint["base_url"] = provider.base_url.rstrip("/")
        fingerprint = {
            "source": source_identity,
            # Reader context is part of the submitted request: reusing
            # the idempotency key with a different paper association is
            # a different request, not a silent re-label.
            "reader_paper_id": getattr(request.source, "reader_paper_id", None),
            "reader_paper_title": getattr(request.source, "reader_paper_title", None),
            "provider": provider_fingerprint,
            "source_language": request.source_language,
            "target_language": request.target_language,
            "start_page": request.start_page,
            "end_page": request.end_page,
            "outputs": sorted(request.outputs),
            "engine": "babeldoc-0.8.1",
        }
        return _canonical_hash(fingerprint)

    def _check_existing(self, client_id: str, key_hash: str, request_hash: str) -> dict | None:
        existing = self.database.get_job_by_idempotency(client_id, key_hash)
        if existing and existing["request_hash"] != request_hash:
            raise ServiceError(
                "IDEMPOTENCY_KEY_REUSED",
                "This idempotency key was already used for a different request.",
                409,
            )
        return existing

    def _active_source_bytes(self, client_id: str | None = None) -> int:
        total = 0
        for job in self.database.active_job_rows():
            if client_id is not None and job["client_id"] != client_id:
                continue
            path = self.settings.task_root / job["id"] / "source.pdf"
            try:
                total += path.stat().st_size
            except OSError:
                continue
        return total

    def storage_bytes(self, stop_after: int | None = None) -> int:
        total = 0
        root = self.settings.data_dir
        if not root.exists():
            return 0
        for path in root.rglob("*"):
            try:
                if path.is_file() and not path.is_symlink():
                    total += path.stat().st_size
                    if stop_after is not None and total > stop_after:
                        return total
            except OSError:
                self._cleanup_healthy = False
                return self.settings.max_total_storage_bytes + 1
        return total

    async def reserve_submission(
        self,
        client_id: str,
        request: TranslationRequest,
        source_identity: str,
        *,
        source_size: int | None = None,
        paper_download: bool = False,
        upload_id: str | None = None,
    ) -> tuple[dict | None, Admission | None]:
        key_hash = _idempotency_hash(str(request.idempotency_key))
        request_hash = self._request_hash(request, source_identity)
        admission_key = (client_id, key_hash)
        while True:
            waiter: asyncio.Event | None = None
            async with self.lock:
                existing = self._check_existing(client_id, key_hash, request_hash)
                if existing:
                    return existing, None
                current = self.admissions.get(admission_key)
                if current is not None:
                    waiter = current.event
                else:
                    if not self.ready:
                        raise ServiceError(
                            "SERVICE_NOT_READY",
                            "The translation service is not ready to accept PDF tasks.",
                            503,
                        )
                    if client_id in self.admission_clients or self.database.active_jobs_for_client(
                        client_id
                    ):
                        raise ServiceError(
                            "CLIENT_JOB_LIMIT",
                            "This client already has a queued or running PDF task.",
                            429,
                        )
                    in_admission = len(self.admissions)
                    if self.database.active_jobs() + in_admission >= self.settings.max_active_jobs:
                        raise ServiceError("QUEUE_FULL", "The PDF translation queue is full.", 503)
                    active_total = self.database.active_jobs()
                    reserved_outputs = active_total + in_admission + 1
                    (
                        retained_total_bytes,
                        retained_client_bytes,
                        storage_used_bytes,
                        active_source_bytes,
                        active_client_source_bytes,
                    ) = await asyncio.gather(
                        asyncio.to_thread(self._retained_artifact_bytes),
                        asyncio.to_thread(self._retained_artifact_bytes, client_id),
                        asyncio.to_thread(
                            self.storage_bytes, self.settings.max_total_storage_bytes
                        ),
                        asyncio.to_thread(self._active_source_bytes),
                        asyncio.to_thread(self._active_source_bytes, client_id),
                    )
                    if (
                        retained_total_bytes
                        + reserved_outputs * self.settings.max_task_output_bytes
                        > self.settings.max_total_artifact_bytes
                    ):
                        raise ServiceError(
                            "ARTIFACT_STORAGE_LIMIT",
                            "Service artifact storage is full; delete tasks or wait for expiry.",
                            507,
                        )
                    if (
                        retained_client_bytes + self.settings.max_task_output_bytes
                        > self.settings.max_client_artifact_bytes
                    ):
                        raise ServiceError(
                            "ARTIFACT_STORAGE_LIMIT",
                            "Client artifact storage is full; delete old tasks or wait for expiry.",
                            507,
                        )
                    reservation_bytes = (
                        source_size
                        if source_size is not None
                        else self.settings.max_pdf_bytes
                        if paper_download
                        else 0
                    )
                    intake_reserved = sum(
                        item.source_reservation_bytes for item in self.admissions.values()
                    )
                    reserved_storage = (
                        (active_total + in_admission + 1) * self.settings.max_task_output_bytes
                        + self.settings.max_task_workspace_bytes
                        + intake_reserved
                        + reservation_bytes
                        + self.reserved_upload_bytes
                    )
                    if (
                        storage_used_bytes + reserved_storage
                        > self.settings.max_total_storage_bytes
                    ):
                        raise ServiceError(
                            "TOTAL_STORAGE_LIMIT",
                            "Service storage is full; delete artifacts or wait for cleanup.",
                            507,
                        )
                    total_uploads = self.database.upload_usage()[1]
                    client_uploads = self.database.upload_usage(client_id)[1]
                    if upload_id:
                        # The retained upload is copied into the task; its
                        # bytes are the reservation below, not additional
                        # pending input on top of themselves.
                        leased = self.database.get_upload(client_id, upload_id)
                        if leased is not None:
                            total_uploads -= int(leased["bytes"])
                            client_uploads -= int(leased["bytes"])
                    total_reserved = (
                        sum(item.source_reservation_bytes for item in self.admissions.values())
                        + self.reserved_upload_bytes
                    )
                    client_reserved = sum(
                        item.source_reservation_bytes
                        for item in self.admissions.values()
                        if item.client_id == client_id
                    ) + self.upload_reservations.get(client_id, 0)
                    if (
                        total_uploads + active_source_bytes + total_reserved + reservation_bytes
                        > self.settings.max_pending_upload_bytes_total
                    ):
                        raise ServiceError(
                            "INPUT_STORAGE_LIMIT", "The service input-storage budget is full.", 503
                        )
                    if (
                        client_uploads
                        + active_client_source_bytes
                        + client_reserved
                        + reservation_bytes
                        > self.settings.max_pending_upload_bytes_per_client
                    ):
                        raise ServiceError(
                            "INPUT_STORAGE_LIMIT", "The client input-storage budget is full.", 429
                        )
                    if source_size is not None and source_size > self.settings.max_pdf_bytes:
                        raise ServiceError(
                            "PDF_TOO_LARGE", "The source PDF exceeds the configured limit.", 413
                        )
                    admission = Admission(
                        client_id,
                        key_hash,
                        request_hash,
                        reservation_bytes,
                        asyncio.Event(),
                        upload_id,
                    )
                    self.admissions[admission_key] = admission
                    self.admission_clients[client_id] = admission_key
                    if upload_id:
                        self._lease_upload_locked(upload_id)
                    return None, admission
            if waiter is not None:
                await waiter.wait()

    def _release_admission_locked(self, admission: Admission) -> None:
        key = (admission.client_id, admission.idempotency_hash)
        if self.admissions.get(key) is admission:
            self.admissions.pop(key, None)
            self.admission_clients.pop(admission.client_id, None)
            if admission.upload_id:
                self._unlease_upload_locked(admission.upload_id)
            admission.event.set()

    async def release_admission(self, admission: Admission) -> None:
        async with self.lock:
            self._release_admission_locked(admission)

    async def make_room_for_upload(self, client_id: str, incoming_bytes: int | None = None) -> int:
        async with self.lock:
            return self._make_room_for_upload_locked(client_id, incoming_bytes)

    def _make_room_for_upload_locked(
        self, client_id: str, incoming_bytes: int | None = None
    ) -> int:
        """Evict least-recently-used retained uploads until a new upload fits.

        Retained uploads are a reuse cache (page-range preview, then the full
        task), not pending work: once a count or byte quota is full, the
        least recently used reusable upload gives way instead of rejecting
        every later paper until expiry. Only uploads already used by a task
        (or expired) are evictable: an upload the user has not submitted yet
        is pending work and is never evicted, nor is one leased by a
        submission or still staging. Room is reserved for the actual
        incoming size, so a small paper does not evict a large retained
        one. The global byte quota is served the same way across clients,
        since the cache must not block other clients' first uploads.

        Eviction is all-or-nothing: the victim set is simulated first, and
        if evicting every candidate still cannot make the upload fit,
        nothing is evicted and the caller's quota check rejects explicitly
        with the retained cache intact.
        """
        byte_room = min(
            incoming_bytes
            if incoming_bytes is not None and incoming_bytes > 0
            else self.settings.max_pdf_bytes,
            self.settings.max_pdf_bytes,
            self.settings.max_pending_upload_bytes_per_client,
        )
        client_rows = self.database.client_uploads(client_id)
        all_rows = self.database.all_uploads()
        now = now_iso()
        victims: list[dict] = []
        while True:
            total_bytes = sum(int(row["bytes"]) for row in client_rows)
            client_fits = (
                len(client_rows) < self.settings.max_pending_uploads_per_client
                and total_bytes + byte_room <= self.settings.max_pending_upload_bytes_per_client
            )
            global_bytes = sum(int(row["bytes"]) for row in all_rows)
            global_fits = global_bytes + byte_room <= self.settings.max_pending_upload_bytes_total
            if client_fits and global_fits:
                break
            pool = client_rows if not client_fits else all_rows
            victim = next(
                (
                    row
                    for row in pool
                    if (row.get("used_at") or row["expires_at"] <= now)
                    and row["id"] not in self.leased_uploads
                    and row["id"] not in self.active_upload_staging
                ),
                None,
            )
            if victim is None:
                return 0
            victims.append(victim)
            client_rows = [row for row in client_rows if row["id"] != victim["id"]]
            all_rows = [row for row in all_rows if row["id"] != victim["id"]]
        evicted = 0
        for victim in victims:
            if not self._remove_tree(self.settings.upload_root / victim["id"]):
                return evicted
            if not self.database.delete_upload(victim["client_id"], victim["id"]):
                # Row already gone (concurrent removal): stop instead of
                # spinning on the same victim while holding the lock.
                return evicted
            evicted += 1
        return evicted

    async def delete_upload(self, client_id: str, upload_id: str) -> bool:
        async with self.lock:
            if upload_id in self.leased_uploads or upload_id in self.active_upload_staging:
                raise ServiceError("UPLOAD_IN_USE", "The upload is being submitted as a task.", 409)
            deleted = self.database.delete_upload(client_id, upload_id)
            if deleted:
                self._remove_tree(self.settings.upload_root / upload_id)
            return deleted

    @property
    def reserved_upload_bytes(self) -> int:
        return sum(self.upload_reservations.values())

    @staticmethod
    def ensure_private_directory(path: Path, *, exist_ok: bool = True) -> None:
        path.mkdir(parents=True, exist_ok=exist_ok, mode=0o700)
        if os.name != "nt":
            path.chmod(0o700)

    async def reserve_upload_bytes(self, client_id: str, size: int) -> None:
        async with self.lock:
            active = self.database.active_jobs()
            pending = len(self.admissions)
            existing_reserved = self.reserved_upload_bytes
            client_reserved = self.upload_reservations.get(client_id, 0)
            # Staging bytes count against total storage only: the pending
            # upload quotas are enforced atomically at commit, after the
            # new PDF has been received and validated and eviction has
            # made room, so a failed upload never evicts the retained
            # cache and a full quota does not block receiving.
            storage_used_bytes = await asyncio.to_thread(
                self.storage_bytes, self.settings.max_total_storage_bytes
            )
            storage_reserved = (
                (active + pending) * self.settings.max_task_output_bytes
                + (self.settings.max_task_workspace_bytes if active + pending else 0)
                + sum(item.source_reservation_bytes for item in self.admissions.values())
                + existing_reserved
                + size
            )
            if storage_used_bytes + storage_reserved > self.settings.max_total_storage_bytes:
                raise ServiceError(
                    "TOTAL_STORAGE_LIMIT", "The service storage budget is full.", 507
                )
            self.upload_reservations[client_id] = client_reserved + size

    async def release_upload_bytes(self, client_id: str, size: int) -> None:
        async with self.lock:
            remaining = self.upload_reservations.get(client_id, 0) - size
            if remaining > 0:
                self.upload_reservations[client_id] = remaining
            else:
                self.upload_reservations.pop(client_id, None)

    async def submit_reserved(
        self,
        admission: Admission,
        client: dict[str, str],
        request: TranslationRequest,
        source_path: Path,
        source_sha256: str,
        source_info: dict[str, str | int | None],
        source_identity: str,
    ) -> dict:
        client_id = client["id"]
        if client_id != admission.client_id or admission.request_hash != self._request_hash(
            request, source_identity
        ):
            raise ServiceError(
                "SUBMISSION_RESERVATION_INVALID", "The submission reservation is invalid.", 409
            )
        async with self.lock:
            existing = self._check_existing(
                client_id, admission.idempotency_hash, admission.request_hash
            )
            if existing:
                return existing
            if not source_path.is_file():
                raise ServiceError(
                    "SOURCE_NOT_FOUND", "The selected PDF is no longer available.", 404
                )

            source_resolved = source_path.resolve()
            try:
                source_resolved.relative_to(self.settings.data_dir.resolve())
            except ValueError:
                raise ServiceError(
                    "INVALID_JOB_PATH", SAFE_ERRORS["INVALID_JOB_PATH"][0], 500
                ) from None
            if source_path.is_symlink():
                raise ServiceError("INVALID_JOB_PATH", SAFE_ERRORS["INVALID_JOB_PATH"][0], 500)
            actual_sha256, size = await asyncio.to_thread(
                self._hash_source, source_resolved, self.settings.max_pdf_bytes
            )
            if actual_sha256 != source_sha256:
                raise ServiceError(
                    "SOURCE_CHECKSUM_MISMATCH", "The source PDF changed after intake.", 422
                )

            job_id = str(uuid4())
            task_dir = self.settings.task_root / job_id
            task_dir.mkdir(parents=True, exist_ok=False, mode=0o700)
            if os.name != "nt":
                task_dir.chmod(0o700)
            task_source = task_dir / "source.pdf"
            reusable_upload = source_info.get("type") == "upload"
            try:
                if reusable_upload:
                    await asyncio.to_thread(self._copy_file, source_resolved, task_source)
                else:
                    await asyncio.to_thread(self._move_file, source_resolved, task_source)
                created = datetime.now(UTC)
                values = {
                    "id": job_id,
                    "client_id": client_id,
                    "idempotency_hash": admission.idempotency_hash,
                    "request_hash": admission.request_hash,
                    "created_at": created.isoformat(timespec="seconds"),
                    "updated_at": created.isoformat(timespec="seconds"),
                    "expires_at": (
                        created + timedelta(hours=self.settings.artifact_retention_hours)
                    ).isoformat(timespec="seconds"),
                    "source_type": str(source_info["type"]),
                    "source_ref": str(
                        source_info.get("paper_id") or source_info.get("upload_id") or ""
                    ),
                    "source_sha256": source_sha256,
                    "source_info": source_info,
                    "provider_model": request.provider.model,
                    "provider_host": _provider_host(request.provider),
                    "target_language": request.target_language,
                    "start_page": request.start_page,
                    "end_page": request.end_page,
                    "outputs": sorted(request.outputs),
                }
                task = self.database.insert_job(values)
            except sqlite3.IntegrityError:
                if reusable_upload:
                    recovered = self._remove_tree(task_dir)
                else:
                    recovered = self._restore_source(task_source, source_resolved)
                if not recovered:
                    self._cleanup_healthy = False
                    raise ServiceError(
                        "SOURCE_RECOVERY_FAILED", SAFE_ERRORS["SOURCE_RECOVERY_FAILED"][0], 500
                    ) from None
                existing = self.database.get_job_by_idempotency(
                    client_id, admission.idempotency_hash
                )
                if existing and existing["request_hash"] == admission.request_hash:
                    return existing
                raise ServiceError(
                    "IDEMPOTENCY_KEY_REUSED",
                    "This idempotency key was already used for a different request.",
                    409,
                ) from None
            except BaseException:
                if reusable_upload:
                    recovered = self._remove_tree(task_dir)
                else:
                    recovered = self._restore_source(task_source, source_resolved)
                if not recovered:
                    self._cleanup_healthy = False
                    logger.error("Source recovery failed after task admission")
                raise
            if reusable_upload and source_info.get("upload_id"):
                self.database.mark_upload_used(client_id, str(source_info["upload_id"]))
            self.runtime[job_id] = request.provider
            self.pending.append(job_id)
            self.wakeup.set()
            return task

    @staticmethod
    def _hash_source(path: Path, max_bytes: int) -> tuple[str, int]:
        digest = hashlib.sha256()
        size = 0
        with path.open("rb") as source:
            while chunk := source.read(1024 * 1024):
                size += len(chunk)
                if size > max_bytes:
                    raise ServiceError(
                        "PDF_TOO_LARGE", "The source PDF exceeds the configured limit.", 413
                    )
                digest.update(chunk)
        return digest.hexdigest(), size

    @staticmethod
    def _move_file(source: Path, destination: Path) -> None:
        try:
            os.replace(source, destination)
        except OSError:
            temporary = destination.with_name(f".{destination.name}.{uuid4().hex}.copying")
            try:
                shutil.copyfile(source, temporary)
                os.replace(temporary, destination)
                source.unlink()
            finally:
                temporary.unlink(missing_ok=True)

    @staticmethod
    def _copy_file(source: Path, destination: Path) -> None:
        TaskManager.ensure_private_directory(destination.parent)
        temporary = destination.with_name(f".{destination.name}.{uuid4().hex}.copying")
        try:
            for attempt in range(2):
                try:
                    shutil.copyfile(source, temporary)
                    os.replace(temporary, destination)
                    return
                except FileNotFoundError as exc:
                    missing_path = Path(exc.filename) if exc.filename else None
                    if (
                        attempt
                        or missing_path not in {temporary, destination}
                        or not source.is_file()
                    ):
                        raise
                    logger.warning(
                        "Task source staging path disappeared during copy; retrying once"
                    )
                    TaskManager.ensure_private_directory(destination.parent)
        finally:
            temporary.unlink(missing_ok=True)

    @staticmethod
    def _restore_source(task_source: Path, original_source: Path) -> bool:
        if not task_source.is_file():
            return original_source.is_file()
        original_source.parent.mkdir(parents=True, exist_ok=True)
        try:
            TaskManager._move_file(task_source, original_source)
        except OSError:
            return False
        return True

    def _remove_tree(self, path: Path) -> bool:
        try:
            if path.exists():
                shutil.rmtree(path)
            return True
        except OSError as exc:
            self._cleanup_healthy = False
            logger.error("Storage cleanup failed (%s)", type(exc).__name__)
            return False

    def _remove_file(self, path: Path) -> bool:
        try:
            path.unlink(missing_ok=True)
            return True
        except OSError as exc:
            self._cleanup_healthy = False
            logger.error("Storage cleanup failed (%s)", type(exc).__name__)
            return False

    def add_upload_staging(self, upload_id: str) -> bool:
        if upload_id in self.active_upload_staging:
            return False
        self.active_upload_staging.add(upload_id)
        return True

    def remove_upload_staging(self, upload_id: str) -> None:
        self.active_upload_staging.discard(upload_id)

    def _lease_upload_locked(self, upload_id: str) -> None:
        self.leased_uploads[upload_id] = self.leased_uploads.get(upload_id, 0) + 1

    def _unlease_upload_locked(self, upload_id: str) -> None:
        remaining = self.leased_uploads.get(upload_id, 0) - 1
        if remaining > 0:
            self.leased_uploads[upload_id] = remaining
        else:
            self.leased_uploads.pop(upload_id, None)

    async def lease_upload(self, upload_id: str) -> None:
        async with self.lock:
            self._lease_upload_locked(upload_id)

    async def unlease_upload(self, upload_id: str) -> None:
        async with self.lock:
            self._unlease_upload_locked(upload_id)

    def add_intake(self, intake_id: str) -> None:
        self.active_intake.add(intake_id)

    def remove_intake(self, intake_id: str) -> None:
        self.active_intake.discard(intake_id)

    async def get(self, client_id: str, job_id: str) -> dict | None:
        return self.database.get_job(client_id, job_id)

    async def cancel(self, client_id: str, job_id: str) -> dict:
        async with self.lock:
            task = self.database.get_job(client_id, job_id)
            if not task:
                raise ServiceError("TASK_NOT_FOUND", "The translation task does not exist.", 404)
            if task["status"] in {"succeeded", "failed", "cancelled", "expired"}:
                return task
            self.database.set_terminal(
                job_id, "cancelled", "TASK_CANCELLED", SAFE_ERRORS["TASK_CANCELLED"][0]
            )
            try:
                self.pending.remove(job_id)
            except ValueError:
                pass
            self.runtime.pop(job_id, None)
            process = self.processes.get(job_id)
            cancelled = {
                **task,
                "status": "cancelled",
                "error_code": "TASK_CANCELLED",
                "error_message": SAFE_ERRORS["TASK_CANCELLED"][0],
            }
        if process is not None:
            await self._terminate(process)
        async with self.lock:
            latest = self.database.get_job(client_id, job_id)
            if latest is None:
                # A concurrent delete removed the row while the worker was
                # terminating; the cancellation itself still happened, so
                # report it instead of returning a missing task.
                return cancelled
            if latest["status"] == "cancelled":
                self._remove_tree(self.settings.task_root / job_id)
            return latest

    async def delete(self, client_id: str, job_id: str) -> None:
        async with self.lock:
            task = self.database.get_job(client_id, job_id)
            if not task:
                raise ServiceError("TASK_NOT_FOUND", "The translation task does not exist.", 404)
            if self.artifact_downloads.get(job_id):
                raise ServiceError("TASK_IN_USE", "The task has an active artifact download.", 409)
            process = self.processes.get(job_id)
            if task["status"] in {"queued", "running"}:
                self.database.set_terminal(
                    job_id, "cancelled", "TASK_CANCELLED", SAFE_ERRORS["TASK_CANCELLED"][0]
                )
                try:
                    self.pending.remove(job_id)
                except ValueError:
                    pass
            self.runtime.pop(job_id, None)
        if process is not None:
            await self._terminate(process)
        async with self.lock:
            # A download may have been acquired while the worker was
            # terminating; never remove artifacts under an active reader.
            if self.artifact_downloads.get(job_id):
                raise ServiceError("TASK_IN_USE", "The task has an active artifact download.", 409)
            self._remove_tree(self.settings.task_root / job_id)
            self.database.delete_job(client_id, job_id)

    async def acquire_artifact(self, client_id: str, job_id: str, kind: str) -> tuple[dict, Path]:
        async with self.lock:
            result = self._artifact_locked(client_id, job_id, kind)
            self.artifact_downloads[job_id] = self.artifact_downloads.get(job_id, 0) + 1
            return result

    async def release_artifact(self, job_id: str) -> None:
        async with self.lock:
            count = self.artifact_downloads.get(job_id, 0)
            if count <= 1:
                self.artifact_downloads.pop(job_id, None)
            else:
                self.artifact_downloads[job_id] = count - 1

    def _prune_missing_artifacts(
        self, job_id: str, task_dir: Path, artifacts: dict[str, str]
    ) -> dict[str, str]:
        """Drop artifact kinds whose files are gone, keeping survivors.

        Returns the surviving artifacts. The task directory is removed
        only when nothing survives; a single missing output must never
        destroy the other downloadable PDF.
        """
        surviving: dict[str, str] = {}
        for kind, relative in artifacts.items():
            path = (task_dir / relative).resolve()
            try:
                path.relative_to(task_dir)
            except ValueError:
                continue
            if path.is_file():
                surviving[kind] = relative
        if surviving != artifacts or not surviving:
            self.database.set_artifacts(job_id, surviving)
            if not surviving:
                self._remove_tree(task_dir)
        return surviving

    def _artifact_locked(self, client_id: str, job_id: str, kind: str) -> tuple[dict, Path]:
        task = self.database.get_job(client_id, job_id)
        if not task:
            raise ServiceError("TASK_NOT_FOUND", "The translation task does not exist.", 404)
        if task["status"] == "succeeded" and task["expires_at"] <= now_iso():
            self.database.expired_jobs(now_iso())
            # Expiry must not destroy a download already in progress;
            # cleanup removes the expired tree once readers release it.
            if not self.artifact_downloads.get(job_id):
                self._remove_tree(self.settings.task_root / job_id)
            raise ServiceError("ARTIFACT_EXPIRED", "The translation artifact has expired.", 410)
        if task["status"] == "expired":
            raise ServiceError("ARTIFACT_EXPIRED", "The translation artifact has expired.", 410)
        if (
            task["status"] != "succeeded"
            or not task.get("artifacts")
            or kind not in task["artifacts"]
        ):
            raise ServiceError(
                "ARTIFACT_NOT_READY", "The requested PDF artifact is not available.", 409
            )
        task_dir = (self.settings.task_root / job_id).resolve()
        path = (task_dir / task["artifacts"][kind]).resolve()
        try:
            path.relative_to(task_dir)
        except ValueError:
            self._prune_missing_artifacts(job_id, task_dir, task["artifacts"])
            raise ServiceError(
                "ARTIFACT_NOT_FOUND", "The requested artifact is not available.", 404
            ) from None
        if not path.is_file():
            self._prune_missing_artifacts(job_id, task_dir, task["artifacts"])
            raise ServiceError(
                "ARTIFACT_EXPIRED", "The stored artifact is no longer available.", 410
            )
        return task, path

    async def _run_queue(self) -> None:
        while True:
            job_id: str | None = None
            provider: ProviderInput | None = None
            try:
                await self.wakeup.wait()
                async with self.lock:
                    if not self.pending:
                        self.wakeup.clear()
                        continue
                    job_id = self.pending.popleft()
                    if not self.pending:
                        self.wakeup.clear()
                    task = self.database.get_job_any_owner(job_id)
                    if not task or task["status"] != "queued":
                        self.runtime.pop(job_id, None)
                        continue
                    provider = self.runtime.pop(job_id, None)
                    if provider is None:
                        self.database.set_terminal(
                            job_id,
                            "failed",
                            "WORKER_RESTARTED",
                            SAFE_ERRORS["WORKER_RESTARTED"][0],
                        )
                        self._remove_tree(self.settings.task_root / job_id)
                        continue
                    self.database.set_running(job_id)
                try:
                    async with asyncio.timeout(self.settings.max_task_seconds):
                        result = await self._run_worker(job_id, provider)
                except TimeoutError:
                    self.database.set_terminal(
                        job_id, "failed", "TASK_TIMEOUT", SAFE_ERRORS["TASK_TIMEOUT"][0]
                    )
                    self._remove_tree(self.settings.task_root / job_id)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.exception("Translation worker failed (%s)", type(exc).__name__)
                    self.database.set_terminal(
                        job_id,
                        "failed",
                        "ENGINE_WORKER_FAILED",
                        SAFE_ERRORS["ENGINE_WORKER_FAILED"][0],
                    )
                    self._remove_tree(self.settings.task_root / job_id)
                else:
                    latest = self.database.get_job_any_owner(job_id)
                    if latest is None or latest["status"] != "running":
                        if latest is None:
                            self._remove_tree(self.settings.task_root / job_id)
                    elif result.get("type") == "failed":
                        code = result.get("code", "TRANSLATION_FAILED")
                        if code not in SAFE_ERRORS:
                            code = "TRANSLATION_FAILED"
                        message, _ = SAFE_ERRORS[code]
                        usage = result.get("usage")
                        priced = _usage_with_price(provider, usage) if usage else None
                        self.database.set_terminal(
                            job_id,
                            "failed",
                            code,
                            message,
                            priced,
                            result.get("metrics"),
                        )
                        self._remove_tree(self.settings.task_root / job_id)
                    else:
                        usage = result.get("usage") or {}
                        priced = _usage_with_price(provider, usage)
                        expected_pages = result.get("source_pages")
                        artifacts = result.get("artifacts")
                        if (
                            not isinstance(expected_pages, int)
                            or expected_pages < 1
                            or not artifacts
                        ):
                            self.database.set_terminal(
                                job_id,
                                "failed",
                                "OUTPUT_COVERAGE_FAILED",
                                SAFE_ERRORS["OUTPUT_COVERAGE_FAILED"][0],
                                priced,
                                result.get("metrics"),
                            )
                            self._remove_tree(self.settings.task_root / job_id)
                        else:
                            expires = (
                                datetime.now(UTC)
                                + timedelta(hours=self.settings.artifact_retention_hours)
                            ).isoformat(timespec="seconds")
                            self.database.set_succeeded(
                                job_id,
                                priced,
                                result.get("metrics", {}),
                                artifacts,
                                expected_pages,
                                expires,
                            )
                            self._remove_file(self.settings.task_root / job_id / "source.pdf")
                            self._remove_tree(self.settings.task_root / job_id / "work")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.error(
                    "Task runner recovered from an internal error (%s)", type(exc).__name__
                )
                if job_id:
                    try:
                        task = self.database.get_job_any_owner(job_id)
                        if task and task["status"] in {"queued", "running"}:
                            self.database.set_terminal(
                                job_id,
                                "failed",
                                "ENGINE_WORKER_FAILED",
                                SAFE_ERRORS["ENGINE_WORKER_FAILED"][0],
                            )
                        self.runtime.pop(job_id, None)
                        self._remove_tree(self.settings.task_root / job_id)
                    except Exception as recovery_error:
                        logger.error(
                            "Task failure recovery failed (%s)", type(recovery_error).__name__
                        )
                await asyncio.sleep(0.25)

    async def _run_worker(self, job_id: str, provider: ProviderInput) -> dict:
        job_dir = (self.settings.task_root / job_id).resolve()
        payload = {
            "job_dir": str(job_dir),
            "source_path": str(job_dir / "source.pdf"),
            "output_dir": str(job_dir / "output"),
            "work_dir": str(job_dir / "work"),
            "max_pdf_bytes": self.settings.max_pdf_bytes,
            "max_pdf_pages": self.settings.max_pdf_pages,
            "max_output_bytes": self.settings.max_task_output_bytes,
            "max_workspace_bytes": self.settings.max_task_workspace_bytes,
            "max_memory_bytes": self.settings.max_worker_memory_bytes,
            "max_total_storage_bytes": self.settings.max_total_storage_bytes,
            "rate_limit_database": str(self.settings.database_path),
            "rate_limit_owner": job_id,
            "source_language": "en",
            "target_language": "zh-CN",
            "start_page": None,
            "end_page": None,
            "outputs": [],
            "provider": _provider_worker_payload(provider),
        }
        job = self.database.get_job_any_owner(job_id)
        if job is None:
            return {"type": "failed", "code": "ENGINE_WORKER_FAILED"}
        payload["start_page"] = job["start_page"]
        payload["end_page"] = job["end_page"]
        payload["outputs"] = job["outputs"]
        # The worker derives the cache file from these fields (see
        # translation_cache_binding): a retry of the same document
        # by the same client with the same model reuses every row a
        # previous attempt already validated, even though the
        # previous job directory was deleted with its failure.
        payload["translation_cache_root"] = str(self.settings.translation_cache_root)
        payload["client_id"] = job["client_id"]
        payload["source_sha256"] = job["source_sha256"]

        async with self.lock:
            current = self._get_job_any_owner(job_id)
            if current is None or current["status"] != "running":
                return {"type": "failed", "code": "TASK_CANCELLED"}
            process_kwargs = (
                {"start_new_session": True}
                if os.name != "nt"
                else {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
            )
            # Popen, not asyncio subprocess: uvicorn forces the selector
            # event loop on Windows, whose subprocess transport raises
            # NotImplementedError, so worker IO runs on threads instead.
            process = subprocess.Popen(
                [sys.executable, "-m", "scisvc.worker"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=Path(__file__).resolve().parents[2],
                env=self.worker_environment(),
                **process_kwargs,
            )
            self.processes[job_id] = process
            self.resource_metrics[job_id] = {
                "worker_tree_cpu_seconds": 0.0,
                "worker_tree_peak_memory_bytes": 0,
                "workspace_peak_bytes": 0,
                "total_storage_peak_bytes": 0,
            }
        assert process.stdin and process.stdout and process.stderr
        loop = asyncio.get_running_loop()
        events: asyncio.Queue[bytes | None] = asyncio.Queue()

        def _pump_stdout() -> None:
            assert process.stdout
            try:
                while True:
                    line = process.stdout.readline(_MAX_WORKER_EVENT_BYTES + 1)
                    if not line:
                        break
                    loop.call_soon_threadsafe(events.put_nowait, line)
                    if len(line) > _MAX_WORKER_EVENT_BYTES:
                        break
            except (OSError, ValueError):
                pass
            loop.call_soon_threadsafe(events.put_nowait, None)

        threading.Thread(target=_pump_stdout, daemon=True).start()
        stderr_task = asyncio.create_task(asyncio.to_thread(self._drain, process.stderr))
        monitor_task = asyncio.create_task(self._monitor_process(job_id, process, job_dir))
        result: dict | None = None
        sampled_resources: dict[str, int | float] = {}
        try:
            process.stdin.write(json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n")
            process.stdin.close()
            payload["provider"]["api_key"] = ""
            del payload
            last_progress_stage: str | None = None
            last_progress_percent = -1.0
            last_progress_write = 0.0
            while True:
                line = await events.get()
                if not line:
                    break
                if len(line) > 65536:
                    if len(line) > _MAX_WORKER_EVENT_BYTES:
                        result = {
                            "type": "failed",
                            "code": "ENGINE_WORKER_FAILED",
                            "metrics": {"worker_event_limit_bytes": _MAX_WORKER_EVENT_BYTES},
                        }
                        await self._terminate(process)
                        break
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if event.get("type") == "preflight":
                    self.database.set_progress(
                        job_id, "Inspecting PDF", 1, int(event.get("source_pages", 0)) or None
                    )
                elif event.get("type") == "progress":
                    stage = str(event.get("stage") or "Processing")
                    try:
                        percent = min(99.9, max(0.0, float(event.get("percent", 0))))
                    except (TypeError, ValueError):
                        percent = 0.0
                    now = time.monotonic()
                    if (
                        stage != last_progress_stage
                        or percent - last_progress_percent >= 1.0
                        or now - last_progress_write >= 1.0
                    ):
                        self.database.set_progress(job_id, stage, percent)
                        last_progress_stage = stage
                        last_progress_percent = percent
                        last_progress_write = now
                elif event.get("type") == "usage":
                    self.database.set_usage(
                        job_id, _usage_with_price(provider, event.get("usage") or {})
                    )
                elif event.get("type") in {"complete", "failed"}:
                    result = event
                    break
            await asyncio.to_thread(process.wait)
        finally:
            if process.poll() is None:
                await self._terminate(process)
            self.database.finish_abandoned_model_requests(job_id)
            self.processes.pop(job_id, None)
            sampled_resources = self.resource_metrics.pop(job_id, {})
            monitor_task.cancel()
            try:
                await monitor_task
            except asyncio.CancelledError:
                pass
            stderr_task.cancel()
            try:
                await stderr_task
            except asyncio.CancelledError:
                pass
        resource_failure = self.resource_failures.pop(job_id, None)
        if resource_failure:
            return {
                "type": "failed",
                "code": "WORKER_RESOURCE_LIMIT",
                "metrics": sampled_resources,
            }
        if process.returncode != 0 and not result:
            return {"type": "failed", "code": "ENGINE_WORKER_FAILED", "metrics": sampled_resources}
        if result is None:
            return {"type": "failed", "code": "ENGINE_WORKER_FAILED", "metrics": sampled_resources}
        if sampled_resources:
            result.setdefault("metrics", {}).update(sampled_resources)
        if result.get("type") == "complete":
            total_output_bytes = 0
            for relative in result.get("artifacts", {}).values():
                path = (job_dir / relative).resolve()
                try:
                    path.relative_to(job_dir)
                except ValueError:
                    return {
                        "type": "failed",
                        "code": "OUTPUT_INVALID",
                        "metrics": sampled_resources,
                    }
                if not path.is_file() or path.suffix.lower() != ".pdf" or path.stat().st_size < 8:
                    return {
                        "type": "failed",
                        "code": "OUTPUT_INVALID",
                        "metrics": sampled_resources,
                    }
                total_output_bytes += path.stat().st_size
            if total_output_bytes > self.settings.max_task_output_bytes:
                return {"type": "failed", "code": "OUTPUT_TOO_LARGE", "metrics": sampled_resources}
        return result

    async def _monitor_process(self, job_id: str, process: subprocess.Popen, job_dir: Path) -> None:
        import psutil

        workspace_bytes = 0
        total_storage_bytes = 0
        last_workspace_scan = 0.0
        last_storage_scan = 0.0
        while process.poll() is None:
            await asyncio.sleep(0.5)
            if process.poll() is not None:
                return
            try:
                processes = [psutil.Process(process.pid)]
                processes.extend(processes[0].children(recursive=True))
                live_processes = [
                    child
                    for child in processes
                    if child.is_running() and child.status() != psutil.STATUS_ZOMBIE
                ]
                memory = sum(child.memory_info().rss for child in live_processes)
                cpu_seconds = sum(
                    child.cpu_times().user + child.cpu_times().system for child in live_processes
                )
            except (psutil.Error, OSError):
                memory = 0
                cpu_seconds = 0.0
            metrics = self.resource_metrics.setdefault(job_id, {})
            metrics["worker_tree_cpu_seconds"] = max(
                float(metrics.get("worker_tree_cpu_seconds", 0)), cpu_seconds
            )
            metrics["worker_tree_peak_memory_bytes"] = max(
                int(metrics.get("worker_tree_peak_memory_bytes", 0)), memory
            )
            now = time.monotonic()
            if now - last_workspace_scan >= 1:
                workspace_bytes = await asyncio.to_thread(
                    self._directory_bytes,
                    job_dir,
                    self.settings.max_task_workspace_bytes,
                )
                last_workspace_scan = now
                metrics["workspace_peak_bytes"] = max(
                    int(metrics.get("workspace_peak_bytes", 0)), workspace_bytes
                )
            if now - last_storage_scan >= 10:
                total_storage_bytes = await asyncio.to_thread(
                    self.storage_bytes, self.settings.max_total_storage_bytes
                )
                last_storage_scan = now
                metrics["total_storage_peak_bytes"] = max(
                    int(metrics.get("total_storage_peak_bytes", 0)), total_storage_bytes
                )
            if (
                memory > self.settings.max_worker_memory_bytes
                or workspace_bytes > self.settings.max_task_workspace_bytes
                or total_storage_bytes > self.settings.max_total_storage_bytes
            ):
                self.resource_failures[job_id] = "WORKER_RESOURCE_LIMIT"
                await self._terminate(process)
                return

    @staticmethod
    def _directory_bytes(root: Path, stop_after: int) -> int:
        total = 0
        try:
            for path in root.rglob("*"):
                if path.is_file() and not path.is_symlink():
                    total += path.stat().st_size
                    if total > stop_after:
                        return total
        except OSError:
            return stop_after + 1
        return total

    def _get_job_any_owner(self, job_id: str) -> dict | None:
        return self.database.get_job_any_owner(job_id)

    @staticmethod
    def _drain(stream) -> None:
        try:
            while stream.read(65536):
                pass
        except (OSError, ValueError):
            pass

    async def _terminate(self, process: subprocess.Popen) -> None:
        import psutil

        if os.name == "nt":
            tracked: list[psutil.Process] = []
            try:
                owner = psutil.Process(process.pid)
                tracked = [*owner.children(recursive=True), owner]
                for child in tracked:
                    child.terminate()
            except psutil.NoSuchProcess:
                pass
            _, alive = psutil.wait_procs(tracked, timeout=3)
            for child in alive:
                try:
                    child.kill()
                except psutil.NoSuchProcess:
                    pass
            if alive:
                psutil.wait_procs(alive, timeout=3)
            if process.poll() is None:
                await asyncio.to_thread(process.wait)
            return

        if process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        try:
            await asyncio.wait_for(asyncio.to_thread(process.wait), timeout=3)
        except TimeoutError:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            await asyncio.to_thread(process.wait)
        else:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

    async def _run_cleanup(self) -> None:
        while True:
            await asyncio.sleep(60)
            try:
                await self.cleanup_once()
            except Exception as exc:
                self._cleanup_healthy = False
                logger.error("Background cleanup failed (%s)", type(exc).__name__)

    async def cleanup_once(self) -> None:
        async with self.lock:
            self._cleanup_healthy = True
            self.database.prune_model_rate_reservations()
            self.ensure_private_directory(self.settings.task_root)
            self.ensure_private_directory(self.settings.upload_root)
            self.ensure_private_directory(self.settings.intake_root)
            self.ensure_private_directory(self.settings.translation_cache_root)
            # Translation caches hold paper text, so they live no
            # longer than the artifacts they help produce: a cache
            # untouched for the retention period is deleted. An
            # active worker keeps its file's mtime fresh by
            # appending each validated row.
            cache_stale_before = (
                datetime.now(UTC).timestamp() - self.settings.artifact_retention_hours * 3600
            )
            for child in self.settings.translation_cache_root.iterdir():
                if child.is_file() and child.suffix == ".jsonl":
                    try:
                        if child.stat().st_mtime <= cache_stale_before:
                            self._remove_file(child)
                    except OSError:
                        self._cleanup_healthy = False
            now = datetime.now(UTC).isoformat(timespec="seconds")
            for upload in self.database.expired_uploads(now):
                upload_id = upload["id"]
                if upload_id in self.leased_uploads or upload_id in self.active_upload_staging:
                    continue
                if self._remove_tree(self.settings.upload_root / upload_id):
                    self.database.delete_upload(upload["client_id"], upload_id)
            self.database.expired_jobs(now)
            rows = self.database.job_storage_rows()
            known_jobs = {row["id"] for row in rows}
            for task in self.database.succeeded_jobs():
                job_id = task["id"]
                if self.artifact_downloads.get(job_id):
                    continue
                task_dir = (self.settings.task_root / job_id).resolve()
                self._prune_missing_artifacts(job_id, task_dir, task.get("artifacts") or {})
            for row in rows:
                job_id = row["id"]
                if row["status"] in {"failed", "cancelled", "expired"}:
                    if not self.artifact_downloads.get(job_id) and job_id not in self.processes:
                        self._remove_tree(self.settings.task_root / job_id)
            known_uploads = self.database.upload_ids()
            for child in self.settings.upload_root.iterdir():
                if (
                    child.is_dir()
                    and child.name not in known_uploads
                    and child.name not in self.active_upload_staging
                ):
                    self._remove_tree(child)
            for child in self.settings.task_root.iterdir():
                if child.is_dir() and child.name not in known_jobs:
                    self._remove_tree(child)
            stale_before = datetime.now(UTC).timestamp() - 3600
            for child in self.settings.intake_root.iterdir():
                if child.is_dir() and child.name not in self.active_intake:
                    try:
                        if child.stat().st_mtime <= stale_before:
                            self._remove_tree(child)
                    except OSError:
                        self._cleanup_healthy = False
            self.database.delete_old_job_rows(
                (datetime.now(UTC) - timedelta(days=30)).isoformat(timespec="seconds")
            )
            self.database.prune_upload_tombstones(
                (datetime.now(UTC) - timedelta(days=30)).isoformat(timespec="seconds")
            )
