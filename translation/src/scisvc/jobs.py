"""Admit, execute and cancel local translations using per-task request budgets."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from scisvc.admission import Admission
from scisvc.catalog import PaperCatalog
from scisvc.config import Settings
from scisvc.database import Database, encode, missing, now_iso, sha
from scisvc.errors import SAFE_ERRORS, ServiceError, diagnostics
from scisvc.execution import generate
from scisvc.intake import Intake, receipt_until
from scisvc.models import (
    PaperSource,
    TranslationRequest,
    Usage,
)
from scisvc.provider.budget import RequestBudget, public_usage
from scisvc.provider.profile import ProviderInput
from scisvc.renderer import PageSelection, SavedCompletions
from scisvc.sandbox import Sandbox
from scisvc.security import authorized
from scisvc.storage import Artifacts, _remove, _uuid, publish, store_lock


@dataclass
class Active:
    reservation: int
    directory: Path
    selection: PageSelection | None
    task: asyncio.Task | None = None


class TaskManager:
    def __init__(self, settings: Settings, db: Database, catalog: PaperCatalog):
        self.settings = settings
        self.db = db
        self.catalog = catalog
        self.sandbox = Sandbox(settings)
        self.active: dict[str, Active] = {}
        self.artifacts = Artifacts(settings.task_root, db, self.cleanup)
        self.ready = False
        self._pdf = asyncio.Semaphore(1)
        self._text = asyncio.Semaphore(2)
        # Source downloads may take seconds. A text job never waits behind a PDF transfer.
        self._submit = {"summary": asyncio.Lock(), "pdf": asyncio.Lock()}
        self.admission = Admission(settings, db)
        self.intake = Intake(settings, db, self.sandbox, self.admission, self.cleanup)
        self._sweeper: asyncio.Task | None = None
        self._ownership = store_lock(settings.data_dir)
        self.healthy = True
        self.catalog_error = False

    async def start(self):
        self._ownership.__enter__()
        try:
            for directory in (
                self.settings.task_root,
                self.settings.upload_root,
                self.settings.intake_root,
            ):
                if directory.is_symlink():
                    raise RuntimeError("Invalid resource path")
                directory.mkdir(parents=True, mode=0o700, exist_ok=True)
            self.db.initialize()
            self.db.recover()
            for folder in self.settings.intake_root.iterdir():
                if _uuid(folder.name) or folder.name.startswith("scisvc-"):
                    self.cleanup(folder)
            await self.cleanup_once()
            try:
                await asyncio.to_thread(self.catalog.load)
            except ServiceError:
                self.catalog_error = True
            await self.sandbox.probe()
            self._sweeper = asyncio.create_task(self._sweep())
            self.ready = True
        except BaseException:
            self._ownership.__exit__(None, None, None)
            raise

    async def stop(self):
        self.ready = False
        try:
            if self._sweeper:
                self._sweeper.cancel()
                await asyncio.gather(self._sweeper, return_exceptions=True)
            tasks = []
            for active in list(self.active.values()):
                if active.task:
                    if not active.task.cancelling():
                        active.task.cancel()
                    tasks.append(active.task)
            await asyncio.gather(*tasks, return_exceptions=True)
            self.db.recover()
            await self.cleanup_once()
        finally:
            self._ownership.__exit__(None, None, None)

    def cleanup(self, path: Path):
        try:
            _remove(path)
        except OSError:
            self.healthy = False

    async def cleanup_once(self):
        jobs, uploads = self.db.prune(self.settings.receipt_hours)
        for directory, keep in (
            (self.settings.task_root, jobs),
            (self.settings.upload_root, uploads),
        ):
            for folder in directory.iterdir():
                if (
                    _uuid(folder.name)
                    and folder.name not in keep
                    and not self.artifacts.leases.get(folder.name)
                ):
                    self.cleanup(folder)

    async def _sweep(self):
        while True:
            await asyncio.sleep(30)
            try:
                self.healthy = True
                await self.cleanup_once()
            except Exception:
                self.healthy = False

    def _check_ready(self, pdf: bool = False):
        if not self.ready or not self.healthy or (pdf and not self.sandbox.ready):
            raise ServiceError("SERVICE_NOT_READY", "The requested capability is not ready.", 503)

    async def upload(self, owner: str, key: str, stream, content_length: int | None) -> dict:
        self._check_ready(pdf=True)
        return await self.intake.upload(owner, key, stream, content_length)

    async def submit(
        self,
        owner: str,
        key: str,
        request: TranslationRequest,
        credential: str | None,
        *,
        memory: SavedCompletions | None = None,
    ) -> dict:
        if (
            isinstance(request.source, PaperSource)
            and request.source.snapshot != self.settings.snapshot
        ):
            raise ServiceError(
                "SNAPSHOT_MISMATCH", "Choose a matching snapshot or upload a file.", 409
            )
        fingerprint = sha(encode(request.model_dump(mode="json", exclude_none=True)))

        async with self._submit[request.kind]:
            old = self.db.lookup(owner, key, "translation", fingerprint)
            if old:
                return self.artifacts.get(owner, old["id"])
            self._check_ready(request.kind == "pdf")
            provider, limits = authorized(self.settings, request, credential)
            duplicate = self.db.active(owner, fingerprint, key, receipt_until(self.settings))
            if duplicate:
                return duplicate

            rid = str(uuid4())
            reservation = await self.admission.reserve(rid, owner, request.kind)
            work = None
            try:
                work = self.intake.directory()
                async with asyncio.timeout(120):
                    source, checksum, count, selection = await self.intake.prepare(
                        owner, request, work, None if self.catalog_error else self.catalog
                    )
                if memory and memory.source_sha256 and memory.source_sha256 != checksum:
                    raise ServiceError("RESUME_MISMATCH", *SAFE_ERRORS["RESUME_MISMATCH"])
                if self.db.lookup(owner, key, "translation", fingerprint):
                    raise ServiceError("IDEMPOTENCY_CONFLICT", "Key is already in use.", 409)
                created = now_iso()
                info = dict(
                    id=rid,
                    kind=request.kind,
                    source=source,
                    source_sha256=checksum,
                    source_pages=count,
                    pages=request.model_dump(mode="json").get("pages"),
                    provider_id=request.provider_id,
                    model=request.model,
                    limits=limits.model_dump(),
                    outputs=request.outputs,
                    target_language=request.target_language,
                    created_at=created,
                    updated_at=created,
                    expires_at=now_iso(self.settings.retention_hours),
                    progress={"stage": "queued", "percent": 0},
                    quality=None,
                    error=None,
                    available_outputs=[],
                    usage_state="known",
                    usage=Usage(status="complete").model_dump(),
                )
                self.db.enqueue(owner, key, fingerprint, info, receipt_until(self.settings))
                if request.kind == "summary":
                    self.admission.record_summary(owner)
                active = Active(reservation, work, selection)
                self.active[rid] = active
                active.task = asyncio.create_task(
                    self._execute(rid, active, request, provider, limits.seconds, memory)
                )
                active.task.add_done_callback(lambda task: self._done(rid, task))
                return self.artifacts.get(owner, rid)
            except BaseException:
                if rid not in self.active:
                    self.admission.release(rid)
                    if work is not None:
                        self.cleanup(work)
                raise

    def _done(self, rid: str, task: asyncio.Task):
        self.admission.release(rid)
        active = self.active.pop(rid, None)
        if active:
            self.cleanup(active.directory)
        if not task.cancelled() and task.exception() is not None:
            self.healthy = False
            self._failed(rid, "TRANSLATION_FAILED")
        elif task.cancelled():
            self._failed(rid, "TASK_CANCELLED" if self.ready else "WORKER_SHUTDOWN")

    def _failed(self, rid: str, code: str, details: dict | None = None):
        if code not in SAFE_ERRORS:
            code = "TRANSLATION_FAILED"
        cancelled = code == "TASK_CANCELLED"
        state = "cancelled" if cancelled else "failed"
        self.db.update(
            rid,
            ("queued", "running", "cancelling"),
            status=state,
            error=dict(code=code, message=SAFE_ERRORS[code][0], **diagnostics(details)),
        )

    async def _execute(
        self,
        rid: str,
        active: Active,
        request: TranslationRequest,
        provider: ProviderInput,
        seconds: int,
        memory: SavedCompletions | None = None,
    ):
        work = active.directory
        target = self.settings.task_root / rid
        published = False
        try:
            async with asyncio.timeout(seconds):
                async with self._text if request.kind == "summary" else self._pdf:
                    if not self.db.update(
                        rid,
                        ("queued",),
                        status="running",
                        progress={
                            "stage": "translate" if request.kind == "summary" else "preflight",
                            "percent": 1,
                        },
                    ):
                        return

                    def progress(stage: str, percent: float, details: dict | None = None) -> None:
                        self.db.update(
                            rid,
                            ("running",),
                            progress=dict(stage=stage, percent=percent, **(details or {})),
                        )

                    budget = RequestBudget(
                        provider,
                        on_update=lambda usage: self.db.usage(rid, public_usage(provider, usage)),
                        rate_limit_database=str(self.settings.database_path),
                        rate_limit_owner=rid,
                    )
                    files, report = await generate(
                        request,
                        provider,
                        budget,
                        work,
                        self.sandbox,
                        active.selection,
                        progress,
                        memory,
                    )
                    progress("publish", 98)
                    specs = await publish(work, target, files, active.reservation)
                    published = self.db.update(
                        rid,
                        ("running",),
                        status="succeeded",
                        artifacts=specs,
                        artifact_state="available",
                        quality=report,
                        progress={"stage": "done", "percent": 100},
                        expires_at=now_iso(self.settings.retention_hours),
                    )
        except asyncio.CancelledError:
            self._failed(rid, "TASK_CANCELLED" if self.ready else "WORKER_SHUTDOWN")
        except TimeoutError:
            self._failed(rid, "TASK_TIMEOUT")
        except ServiceError as exc:
            self._failed(rid, exc.code, exc.details)
        except Exception:
            self._failed(rid, "TRANSLATION_FAILED")
        finally:
            if not published:
                self.cleanup(target)

    def operation(self, owner: str, key: str) -> dict:
        op = self.db.lookup(owner, key)
        if not op:
            raise missing()
        if op["kind"] == "translation":
            op["task"] = self.artifacts.get(owner, op["id"])
        return op

    def cancel(self, owner: str, rid: str) -> dict:
        info = self.artifacts.get(owner, rid)
        current = self.active.get(rid)
        if (
            info["status"] in ("queued", "running")
            and current
            and self.db.update(rid, ("queued", "running"), status="cancelling")
        ):
            if current.task:
                current.task.cancel()
        return self.artifacts.get(owner, rid)

    def delete(self, owner: str, rid: str):
        self.cancel(owner, rid)
        self.db.drop_task(owner, rid)
        self.artifacts.retire(rid)
