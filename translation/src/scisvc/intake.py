"""Receive bounded PDF uploads and prepare an isolated source for one job."""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import AsyncIterable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4

from scisvc.admission import Admission
from scisvc.catalog import PaperCatalog
from scisvc.config import Settings
from scisvc.database import Database, encode, now_iso, sha
from scisvc.errors import ServiceError
from scisvc.models import PageRange, PaperSource, TextSource, TranslationRequest
from scisvc.renderer import PageSelection
from scisvc.sandbox import Sandbox, failure
from scisvc.storage import _copy


async def receive_pdf(
    path: Path, stream: AsyncIterable[bytes], limit: int, content_length: int | None
) -> tuple[str, int]:
    """Enforce size while streaming, including when the client omits Content-Length."""
    checksum = hashlib.sha256()
    size = 0
    header = bytearray()
    with path.open("xb") as out:
        async with asyncio.timeout(90):
            async for chunk in stream:
                size += len(chunk)
                if size > limit or (content_length is not None and size > content_length):
                    raise ServiceError("PDF_TOO_LARGE", "The document exceeds its byte limit.", 413)
                if len(header) < 5:
                    header.extend(chunk[: 5 - len(header)])
                    if not b"%PDF-".startswith(header):
                        raise failure("INVALID_PDF")
                checksum.update(chunk)
                out.write(chunk)
    if header != b"%PDF-" or (content_length is not None and size != content_length):
        raise failure("INVALID_PDF")
    return checksum.hexdigest(), size


def receipt_until(settings: Settings) -> str:
    return now_iso(settings.retention_hours + settings.receipt_hours)


@dataclass(slots=True)
class Intake:
    settings: Settings
    db: Database
    sandbox: Sandbox
    admission: Admission
    cleanup: Callable[[Path], None]
    _slots: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(2), init=False)

    def directory(self) -> Path:
        path = self.settings.intake_root / str(uuid4())
        path.mkdir(mode=0o700)
        return path

    async def upload(
        self, owner: str, key: str, stream: AsyncIterable[bytes], content_length: int | None
    ) -> dict:
        cap = self.settings.max_pdf_bytes
        if content_length is not None and (content_length > cap or content_length <= 0):
            raise ServiceError("PDF_TOO_LARGE", "Check the permitted document size.", 413)
        async with self._slots:
            slot = str(uuid4())
            await self.admission.reserve(slot, owner, "upload", content_length or cap)
            work = None
            try:
                work = self.directory()
                path = work / "input.pdf"
                content, size = await receive_pdf(path, stream, cap, content_length)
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
                    self.db.record_upload(owner, key, upload, receipt_until(self.settings))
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

    async def prepare(
        self, owner: str, request: TranslationRequest, work: Path, catalog: PaperCatalog | None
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
            if catalog is None:
                raise ServiceError("CATALOG_INTEGRITY_FAILED", "Reinstall the locator data.", 503)
            paper = await asyncio.to_thread(catalog.resolve, source)
            checksum, _ = await catalog.download(paper, file)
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
        reference = {}
        info = source.model_dump(mode="json", exclude_none=True)
        # reader_paper_id alone is a navigation hint. The tuple with a
        # verified snapshot explicitly requests publication identity checking.
        if not isinstance(source, PaperSource) and source.snapshot:
            if not source.reader_paper_id or source.snapshot != self.settings.snapshot:
                raise failure("SNAPSHOT_MISMATCH")
            if not catalog:
                raise failure("CATALOG_INTEGRITY_FAILED")
            row = await asyncio.to_thread(catalog.publication, source.reader_paper_id)
            reference = {"title": row["title"]}
        details = await self.sandbox.inspect(file, "extract", **limits, **reference)
        if reference:
            info["title_checked"] = "true"
        if "arxiv_id" in details:
            info["arxiv_id"] = details["arxiv_id"]
        selection = PageSelection(
            limits.get("first", 1),
            limits.get("last", details["pages"]),
            details["reference_prefix"],
            tuple(details["incomplete_link_pages"]),
        )
        return (
            info,
            checksum,
            details["pages"],
            selection,
        )
