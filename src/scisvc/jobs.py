"""Admit, execute and cancel local translations using per-task request budgets."""

from __future__ import annotations

import asyncio
import hashlib
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from scisvc.admission import Admission
from scisvc.catalog import PaperCatalog
from scisvc.config import Settings
from scisvc.database import Database, encode, missing, now_iso, sha
from scisvc.errors import SAFE_ERRORS, ServiceError
from scisvc.models import (
    PageRange,
    PaperSource,
    QualityReview,
    QualityReviewReason,
    SummaryRequest,
    TextSource,
    TranslationRequest,
    Usage,
)
from scisvc.provider.budget import RequestBudget, public_usage
from scisvc.provider.gateway import ModelGateway
from scisvc.provider.profile import ProviderInput
from scisvc.provider.summary import translate_summary
from scisvc.quality.claims import needs_claim_review
from scisvc.renderer import PageSelection, render
from scisvc.sandbox import Sandbox, failure
from scisvc.security import authorized
from scisvc.storage import Artifacts, _copy, _remove, _uuid, publish, store_lock


def _summary(
    provider: ProviderInput, budget: RequestBudget, source: TextSource
) -> tuple[bytes, dict]:
    with ModelGateway(provider, budget) as gateway:
        title, abstract, _ = translate_summary(gateway, source.title, source.abstract)
    values = {"title": title, "abstract": abstract}
    flagged = [
        name for name, item in values.items() if needs_claim_review(getattr(source, name), item)
    ]
    count = 1 + int(bool(source.abstract))
    quality = QualityReview(
        level="review" if flagged else "checked",
        coverage={"required": count, "verified": count, "retained": 0},
        reasons=[QualityReviewReason(code="claim_direction", fields=flagged)] if flagged else [],
    )
    data = encode(dict(**values, source_language="en", target_language="zh-CN")).encode()
    return data, quality.model_dump()


@dataclass
class Active:
    reservation: int
    directory: Path
    budget: RequestBudget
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
        self._upload = asyncio.Semaphore(2)
        # Source downloads may take seconds. A text job never waits behind a PDF transfer.
        self._submit = {"summary": asyncio.Lock(), "pdf": asyncio.Lock()}
        self.admission = Admission(settings, db)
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
                active.budget.cancelled.set()
                if active.task:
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

    def _directory(self) -> Path:
        path = self.settings.intake_root / str(uuid4())
        path.mkdir(mode=0o700)
        return path

    def _until(self) -> str:
        return now_iso(self.settings.retention_hours + self.settings.receipt_hours)

    async def upload(self, owner: str, key: str, stream, content_length: int | None) -> dict:
        self._check_ready(pdf=True)
        cap = self.settings.max_pdf_bytes
        if content_length is not None and (content_length > cap or content_length <= 0):
            raise ServiceError("PDF_TOO_LARGE", "Check the permitted document size.", 413)
        async with self._upload:
            slot = str(uuid4())
            await self.admission.reserve(slot, owner, "upload", content_length or cap)
            work = None
            try:
                work = self._directory()
                path = work / "input.pdf"
                checksum = hashlib.sha256()
                size = 0
                header = bytearray()
                with path.open("xb") as out:
                    async with asyncio.timeout(90):
                        async for chunk in stream:
                            size += len(chunk)
                            if size > cap or (content_length is not None and size > content_length):
                                raise ServiceError(
                                    "PDF_TOO_LARGE", "The document exceeds its byte limit.", 413
                                )
                            if len(header) < 5:
                                header.extend(chunk[: 5 - len(header)])
                                if not b"%PDF-".startswith(header):
                                    raise failure("INVALID_PDF")
                            checksum.update(chunk)
                            out.write(chunk)
                if header != b"%PDF-" or (content_length is not None and size != content_length):
                    raise failure("INVALID_PDF")
                content = checksum.hexdigest()
                old = self.db.lookup(owner, key, "upload", content)
                if old:
                    return old["upload"]

                details = await self.sandbox.inspect(path, "inspect")
                # Another upload may have completed while the sandbox inspected these bytes.
                old = self.db.lookup(owner, key, "upload", content)
                if old:
                    return old["upload"]
                count, client, global_size = self.db.upload_usage(owner)
                if (
                    count >= self.settings.max_pending_uploads_per_client
                    or client + size > self.settings.max_pending_upload_bytes_per_client
                    or global_size + size > self.settings.max_pending_upload_bytes_total
                ):
                    raise failure("UPLOAD_QUOTA_EXCEEDED")
                upload = dict(
                    upload_id=str(uuid4()),
                    sha256=content,
                    bytes=size,
                    pages=details["pages"],
                    expires_at=now_iso(self.settings.retention_hours),
                )
                destination = self.settings.upload_root / upload["upload_id"]
                work.rename(destination)
                try:
                    self.db.record_upload(owner, key, upload, self._until())
                except BaseException:
                    self.cleanup(destination)
                    raise
                return upload
            finally:
                self.admission.release(slot)
                if work is not None:
                    self.cleanup(work)

    def delete_upload(self, owner: str, rid: str):
        self.db.drop_upload(owner, rid)
        self.cleanup(self.settings.upload_root / rid)

    async def _prepare(
        self, owner: str, request: TranslationRequest, work: Path
    ) -> tuple[dict, str, int | None, PageSelection | None]:
        source = request.source
        if isinstance(source, TextSource):
            return (
                source.model_dump(exclude={"title", "abstract"}, exclude_none=True),
                sha(encode({"title": source.title, "abstract": source.abstract})),
                None,
                None,
            )
        file = work / "source.pdf"
        if isinstance(source, PaperSource):
            if self.catalog_error:
                raise ServiceError("CATALOG_INTEGRITY_FAILED", "Reinstall the locator data.", 503)
            paper = await asyncio.to_thread(self.catalog.resolve, source)
            checksum, _ = await asyncio.to_thread(self.catalog.download, paper, file)
        else:
            rid = str(source.upload_id)
            uploaded = self.db.upload(owner, rid)
            checksum = uploaded["sha256"]
            await asyncio.to_thread(
                _copy,
                self.settings.upload_root / rid / "input.pdf",
                file,
                checksum,
                self.settings.max_pdf_bytes,
            )
        limits = request.pages.model_dump() if isinstance(request.pages, PageRange) else {}
        details = await self.sandbox.inspect(file, "extract", **limits)
        selection = PageSelection(
            limits.get("first", 1),
            limits.get("last", details["pages"]),
            details.get("starts_in_references") is True,
            details.get("references_only") is True,
            details.get("links_incomplete") is True,
        )
        return (
            source.model_dump(mode="json", exclude_none=True),
            checksum,
            details["pages"],
            selection,
        )

    async def submit(
        self, owner: str, key: str, request: TranslationRequest, credential: str | None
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
            duplicate = self.db.active(owner, fingerprint, key, self._until())
            if duplicate:
                return duplicate

            rid = str(uuid4())
            reservation = await self.admission.reserve(rid, owner, request.kind)
            work = None
            try:
                work = self._directory()
                async with asyncio.timeout(120):
                    source, checksum, count, selection = await self._prepare(owner, request, work)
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
                budget = RequestBudget(
                    provider,
                    on_update=lambda usage: self.db.usage(rid, public_usage(provider, usage)),
                    rate_limit_database=str(self.settings.database_path),
                    rate_limit_owner=rid,
                )
                self.db.enqueue(owner, key, fingerprint, info, self._until())
                if request.kind == "summary":
                    self.admission.record_summary(owner)
                active = Active(reservation, work, budget, selection)
                self.active[rid] = active
                active.task = asyncio.create_task(
                    self._execute(rid, active, request, provider, limits.seconds)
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

    def _failed(self, rid: str, code: str):
        if code not in SAFE_ERRORS:
            code = "TRANSLATION_FAILED"
        cancelled = code == "TASK_CANCELLED"
        state = "cancelled" if cancelled else "failed"
        self.db.update(
            rid,
            ("queued", "running", "cancelling"),
            status=state,
            progress=dict(stage=state, percent=0),
            error=dict(code=code, message=SAFE_ERRORS[code][0]),
        )

    async def _execute(
        self,
        rid: str,
        active: Active,
        request: TranslationRequest,
        provider: ProviderInput,
        seconds: int,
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
                        progress={"stage": "translate", "percent": 1},
                    ):
                        return
                    if isinstance(request, SummaryRequest):
                        data, report = await asyncio.to_thread(
                            _summary, provider, active.budget, request.source
                        )
                        files = {"text": work / "text.json"}
                        files["text"].write_bytes(data)
                    else:
                        last = -1

                        def progress(stage, percent):
                            nonlocal last
                            if percent > last:
                                last = percent
                                self.db.update(
                                    rid,
                                    ("running",),
                                    progress=dict(stage=stage, percent=round(percent, 1)),
                                )

                        if active.selection is None:
                            raise failure("PAGE_RANGE_OUT_OF_BOUNDS")
                        with ModelGateway(provider, active.budget) as gateway:
                            files, report = await render(
                                self.sandbox,
                                work,
                                request.outputs,
                                gateway,
                                progress,
                                active.selection,
                            )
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
            self._failed(rid, exc.code)
        except Exception:
            self._failed(rid, "TRANSLATION_FAILED")
        finally:
            active.budget.cancelled.set()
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
            current.budget.cancelled.set()
            if current.task:
                current.task.cancel()
        return self.artifacts.get(owner, rid)

    def delete(self, owner: str, rid: str):
        self.cancel(owner, rid)
        self.db.drop_task(owner, rid)
        self.artifacts.retire(rid)
