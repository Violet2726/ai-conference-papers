import asyncio
import hashlib
import importlib.metadata
import importlib.util
import re
import time
from collections import deque
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated
from urllib.parse import unquote
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import httpx
from fastapi import Depends, FastAPI, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from starlette.background import BackgroundTask
from starlette.exceptions import HTTPException as StarletteHTTPException

from scisvc.catalog import PaperCatalog
from scisvc.config import Settings, get_settings
from scisvc.database import Database
from scisvc.errors import ServiceError
from scisvc.jobs import TaskManager
from scisvc.models import (
    CapabilitiesResponse,
    ErrorBody,
    ProviderCheckRequest,
    ProviderCheckResponse,
    TaskError,
    TaskProgress,
    TaskResponse,
    TextTranslationRequest,
    TextTranslationResponse,
    TranslationRequest,
    UploadResponse,
    UploadSource,
    Usage,
    quality_review_from_metrics,
)
from scisvc.providers import check_provider, public_usage, translate_title_abstract
from scisvc.security import validate_provider_url


class RequestLimiter:
    def __init__(self, limit: int):
        self.limit = limit
        self.requests: dict[str, deque[float]] = {}
        self.lock = asyncio.Lock()

    async def take(self, client_id: str) -> None:
        now = time.monotonic()
        async with self.lock:
            cutoff = now - 60
            queue = self.requests.setdefault(client_id, deque())
            while queue and queue[0] <= cutoff:
                queue.popleft()
            if len(queue) >= self.limit:
                raise ServiceError(
                    "RATE_LIMITED", "The client exceeded the text-translation request limit.", 429
                )
            queue.append(now)
            if len(self.requests) > 10000:
                for key in list(self.requests):
                    if not self.requests[key] or self.requests[key][-1] <= cutoff:
                        self.requests.pop(key, None)


def _task_response(row: dict) -> TaskResponse:
    error = None
    if row.get("error_code"):
        error = TaskError(
            code=row["error_code"], message=row.get("error_message") or "The task failed."
        )
    usage = Usage.model_validate(row["usage"]) if row.get("usage") else None
    page_range = None
    if row.get("start_page") is not None:
        page_range = {"start": int(row["start_page"]), "end": int(row["end_page"])}
    metrics = row.get("metrics") or {}
    if row["status"] == "succeeded":
        pdf_validation_status = "passed"
    elif row["status"] in {"failed", "cancelled", "expired"}:
        pdf_validation_status = (
            "failed"
            if (row.get("error_code") or "").startswith(("OUTPUT", "INVALID_PDF"))
            else "not_run"
        )
    else:
        pdf_validation_status = "pending"
    return TaskResponse(
        id=UUID(row["id"]),
        status=row["status"],
        pdf_validation_status=pdf_validation_status,
        quality_flags=metrics.get("quality_flags", []),
        quality_review=(
            quality_review_from_metrics(metrics)
            if row["status"] == "succeeded"
            else None
        ),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        expires_at=row["expires_at"],
        source_sha256=row["source_sha256"],
        source_pages=row.get("source_pages"),
        source=row.get("source_info") or {"type": row["source_type"], "id": row["source_ref"]},
        provider={"model": row["provider_model"], "host": row["provider_host"]},
        target_language=row["target_language"],
        requested_page_range=page_range,
        outputs=row["outputs"],
        available_outputs=(
            [kind for kind in row["outputs"] if kind in (row.get("artifacts") or {})]
            if row["status"] == "succeeded"
            else []
        ),
        progress=TaskProgress(
            stage=row.get("progress_stage"),
            percent=float(row.get("progress_percent") or 0),
            page_count=row.get("source_pages"),
        ),
        usage=usage,
        metrics=metrics or None,
        error=error,
    )


def _sanitize_filename(value: str | None) -> str:
    raw = unquote(value or "paper.pdf").replace("\\", "/").split("/")[-1]
    raw = "".join(char for char in raw if char.isprintable() and ord(char) >= 32).strip()
    raw = re.sub(r"[^\w.() -]+", "_", raw, flags=re.UNICODE).strip(" .")
    if not raw:
        raw = "paper.pdf"
    return raw[:120]


API_ERROR_RESPONSES = {
    status: {"model": ErrorBody, "description": description}
    for status, description in {
        400: "Malformed request metadata.",
        401: "Client bearer token is missing or invalid.",
        403: "The requested network endpoint is blocked by policy.",
        404: "The owned task, upload, or paper was not found.",
        409: "The idempotency key or task state conflicts with the request.",
        410: "The requested artifact has expired.",
        413: "The PDF or generated output exceeds its size limit.",
        415: "The upload media type is unsupported.",
        422: "Request validation, PDF, model, or protected-content checks failed.",
        429: "The caller exceeded a rate or upload quota.",
        500: "Unexpected service error; details are not returned.",
        502: "An upstream paper source or model provider failed.",
        503: "A service, queue, or storage limit is unavailable.",
        504: "The upstream request or PDF task timed out.",
        507: "Artifact storage quota exceeded.",
    }.items()
}


def create_app(
    settings: Settings | None = None,
    *,
    paper_transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    config = settings or get_settings()
    database = Database(config.database_path)
    catalog = PaperCatalog(config, transport=paper_transport)
    manager = TaskManager(config, database)
    limiter = RequestLimiter(config.max_text_requests_per_minute)
    provider_semaphore = asyncio.Semaphore(4)
    upload_semaphore = asyncio.Semaphore(4)
    upload_lock_guard = asyncio.Lock()
    upload_locks: dict[str, asyncio.Lock] = {}
    bearer = HTTPBearer(auto_error=False)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        await manager.start()
        yield
        await manager.stop()

    app = FastAPI(
        title="AI Conference Papers Research Services",
        version="1.0.0",
        description="Private BYOK academic translation APIs. Provider keys are request-scoped.",
        lifespan=lifespan,
        responses=API_ERROR_RESPONSES,
    )
    app.state.settings = config
    app.state.database = database
    app.state.manager = manager
    app.state.catalog = catalog
    app.add_middleware(
        CORSMiddleware,
        allow_origins=config.cors_origin_list,
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "X-Filename",
            "X-Upload-Idempotency-Key",
        ],
        max_age=600,
    )

    @app.exception_handler(ServiceError)
    async def service_error_handler(_request: Request, exc: ServiceError):
        return JSONResponse(
            status_code=exc.status_code,
            content=ErrorBody(
                error=TaskError(code=exc.code, message=exc.message), usage=exc.usage
            ).model_dump(mode="json", exclude_none=True),
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(_request: Request, _exc: RequestValidationError):
        # Do not echo invalid request values: they can contain caller API keys.
        body = ErrorBody(
            error=TaskError(
                code="INVALID_REQUEST", message="The request did not match the API schema."
            )
        )
        return JSONResponse(status_code=422, content=body.model_dump(mode="json"))

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(_request: Request, exc: StarletteHTTPException):
        body = ErrorBody(
            error=TaskError(
                code=f"HTTP_{exc.status_code}", message="The request could not be completed."
            )
        )
        return JSONResponse(
            status_code=exc.status_code, content=body.model_dump(mode="json"), headers=exc.headers
        )

    @app.exception_handler(Exception)
    async def unexpected_error_handler(_request: Request, _exc: Exception):
        body = ErrorBody(
            error=TaskError(
                code="INTERNAL_ERROR", message="The service could not complete the request."
            )
        )
        return JSONResponse(status_code=500, content=body.model_dump(mode="json"))

    async def client_identity(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ) -> dict[str, str]:
        if credentials is None or credentials.scheme.lower() != "bearer":
            raise ServiceError(
                "AUTHENTICATION_REQUIRED",
                "Send a client bearer token in the Authorization header.",
                401,
            )
        token_hash = hashlib.sha256(credentials.credentials.encode()).hexdigest()
        client = database.get_client_by_token(token_hash)
        if client is None:
            raise ServiceError("INVALID_CLIENT_TOKEN", "The client token is not valid.", 401)
        return client

    ClientDependency = Annotated[dict[str, str], Depends(client_identity)]

    def readiness_state() -> dict[str, bool | str]:
        try:
            database.active_jobs()
            database_ready = True
        except Exception:
            database_ready = False
        try:
            engine_ready = bool(
                importlib.metadata.version("BabelDOC")
                and importlib.util.find_spec("babeldoc._rust_il")
                and importlib.util.find_spec("babeldoc.docvision.doclayout")
            )
        except Exception:
            engine_ready = False
        worker_ready = manager.task_system_ready
        return {
            "ready": database_ready and engine_ready and worker_ready and manager.assets_ready,
            "database": database_ready,
            "engine": engine_ready,
            "worker": worker_ready,
            "assets": manager.assets_ready,
            "asset_state": manager.asset_state,
            "asset_error_type": manager.asset_error_type or "",
        }

    @app.get("/healthz", tags=["health"])
    async def health() -> dict[str, str]:
        return {"status": "alive"}

    @app.get("/readyz", tags=["health"])
    async def readiness():
        state = readiness_state()
        if not state["ready"]:
            return JSONResponse(
                status_code=503,
                content={
                    "status": "not_ready",
                    **state,
                },
            )
        return {"status": "ready", **state}

    @app.get("/v1/capabilities", response_model=CapabilitiesResponse, tags=["service"])
    async def capabilities():
        try:
            engine_version = importlib.metadata.version("BabelDOC")
            installed = True
        except importlib.metadata.PackageNotFoundError:
            engine_version = "unavailable"
            installed = False
        return CapabilitiesResponse(
            api_version="1",
            service={
                **readiness_state(),
                "readiness_path": "/readyz",
                "public_hosting_supported": False,
            },
            translations={
                "title_abstract": True,
                "full_pdf": installed,
                "target_languages": ["zh-CN"],
                "source_languages": ["en"],
                "outputs": ["bilingual", "monolingual"],
                "page_range_preview": True,
                # Clients may declare supports_reasoning_effort on the
                # provider; older services reject the unknown field, so
                # clients send it only when this is advertised.
                "reasoning_effort_declaration": True,
                # GET /v1/translations pages older tasks with a
                # (before_created_at, before_id) keyset cursor; clients
                # offer history paging only when this is advertised.
                "task_history_cursor": True,
                # Upload tasks may carry reader_paper_id/title context,
                # and GET /v1/translations?paper_id= filters history to
                # one catalog paper (paper-source and upload tasks).
                "reader_paper_context": True,
                "progress_transport": "polling",
                "semantic_review_required": True,
                "pdf_validation": "requested_page_count_and_pdf_structure",
            },
            source_options={
                "upload_pdf": True,
                "paper_library": catalog.enabled,
                "snapshot_ref": config.paper_snapshot_ref,
                "manifest_sha256": config.paper_manifest_sha256,
                "manifest_sha256_required_in_request": True,
            },
            limits={
                "max_pdf_bytes": config.max_pdf_bytes,
                "max_pdf_pages": config.max_pdf_pages,
                "max_pending_uploads_per_client": config.max_pending_uploads_per_client,
                "max_pending_upload_bytes_per_client": config.max_pending_upload_bytes_per_client,
                "max_pending_upload_bytes_total": config.max_pending_upload_bytes_total,
                "max_total_storage_bytes": config.max_total_storage_bytes,
                "max_task_output_bytes": config.max_task_output_bytes,
                "max_task_workspace_bytes": config.max_task_workspace_bytes,
                "max_worker_memory_bytes": config.max_worker_memory_bytes,
                "max_client_artifact_bytes": config.max_client_artifact_bytes,
                "max_total_artifact_bytes": config.max_total_artifact_bytes,
                "max_task_seconds": config.max_task_seconds,
                "max_model_requests_per_task": 10000,
                "max_model_requests_per_minute": 6000,
                "max_model_tokens_per_minute": 10000000,
                "max_parallel_model_requests": 16,
                "max_prompt_tokens_per_task": 5000000,
                "max_completion_tokens_per_task": 1000000,
                "max_output_tokens_per_model_request": 16384,
                "artifact_retention_hours": config.artifact_retention_hours,
                "upload_retention_hours": config.upload_retention_hours,
                "max_active_jobs": config.max_active_jobs,
            },
            limitations=[
                "Only English to Simplified Chinese is enabled.",
                "Image-only scanned PDFs may be rejected by the engine's scan gate.",
                "Text inside figures may remain untranslated; figure captions "
                "are translated. Image-only table cells may remain untranslated.",
                "Natural-language pseudocode may remain in English to preserve its layout.",
                "Visible citations remain. Bilingual PDFs restore a page-mapped internal link "
                "when both pages are included; monolingual PDFs and page-range previews may omit "
                "internal links.",
                "Semantic faithfulness still requires human review.",
            ],
            engine={"name": "BabelDOC", "version": engine_version, "isolated_per_task": True},
        )

    @app.get("/v1/session", tags=["service"])
    async def session(client: ClientDependency):
        return {"client_id": client["id"], "label": client["label"]}

    @app.post(
        "/v1/providers/check",
        response_model=ProviderCheckResponse,
        tags=["models"],
        summary="Send a real low-cost translation request to the selected model",
    )
    async def provider_check(body: ProviderCheckRequest, client: ClientDependency):
        await limiter.take(client["id"])
        base_url = await validate_provider_url(body.provider.base_url, config)
        started = time.perf_counter()
        async with provider_semaphore:
            usage, _translated = await asyncio.to_thread(
                check_provider, body.provider, base_url, str(config.database_path)
            )
        return ProviderCheckResponse(
            ok=True,
            protocol=body.provider.protocol,
            model=body.provider.model,
            target_language=body.target_language,
            usage=public_usage(body.provider, usage),
            elapsed_ms=int((time.perf_counter() - started) * 1000),
        )

    @app.post(
        "/v1/translations/text", response_model=TextTranslationResponse, tags=["translations"]
    )
    async def translate_text(body: TextTranslationRequest, client: ClientDependency):
        await limiter.take(client["id"])
        base_url = await validate_provider_url(body.provider.base_url, config)
        async with provider_semaphore:
            title, abstract, usage = await asyncio.to_thread(
                translate_title_abstract,
                body.provider,
                base_url,
                body.title,
                body.abstract,
                str(config.database_path),
            )
        return TextTranslationResponse(
            title=title,
            abstract=abstract,
            source_language="en",
            target_language=body.target_language,
            usage=public_usage(body.provider, usage),
            quality_checks=[
                "protected_markers_verified",
                "strict_json_fields_verified",
                "target_language_detected",
                "field_completeness_checked",
            ],
        )

    async def receive_pdf(
        request: Request, destination: Path | None, byte_limit: int
    ) -> tuple[str, int]:
        content_length = request.headers.get("content-length")
        if content_length:
            try:
                length = int(content_length)
            except ValueError:
                raise ServiceError(
                    "INVALID_CONTENT_LENGTH", "The Content-Length header is invalid.", 400
                ) from None
            if length > config.max_pdf_bytes:
                raise ServiceError(
                    "PDF_TOO_LARGE", "The PDF exceeds the configured upload limit.", 413
                )
            if length > byte_limit:
                raise ServiceError(
                    "UPLOAD_QUOTA_EXCEEDED", "The client's pending upload quota is full.", 429
                )

        digest = hashlib.sha256()
        size = 0
        prefix = bytearray()
        output = destination.open("wb") if destination is not None else None
        try:
            async for chunk in request.stream():
                if not chunk:
                    continue
                size += len(chunk)
                if size > config.max_pdf_bytes:
                    raise ServiceError(
                        "PDF_TOO_LARGE", "The PDF exceeds the configured upload limit.", 413
                    )
                if size > byte_limit:
                    raise ServiceError(
                        "UPLOAD_QUOTA_EXCEEDED",
                        "The client's pending upload quota is full.",
                        429,
                    )
                if len(prefix) < 8:
                    prefix.extend(chunk[: 8 - len(prefix)])
                digest.update(chunk)
                if output is not None:
                    output.write(chunk)
        finally:
            if output is not None:
                output.close()
        if size < 8 or not bytes(prefix).startswith(b"%PDF-"):
            raise ServiceError("INVALID_PDF", "The uploaded file does not have a PDF header.", 422)
        return digest.hexdigest(), size

    async def verify_repeated_upload(
        request: Request, upload_id: str, existing: dict
    ) -> UploadResponse:
        if existing["expires_at"] <= datetime.now(UTC).isoformat(timespec="seconds"):
            raise ServiceError("UPLOAD_EXPIRED", "The retained upload has expired.", 410)
        source_path = config.upload_root / upload_id / "source.pdf"
        if not source_path.is_file():
            raise ServiceError(
                "UPLOAD_NOT_FOUND", "The retained upload source is unavailable.", 404
            )
        # Lease while streaming the retry body so eviction, expiry cleanup
        # or a manual delete cannot remove the upload mid-verification and
        # leave this success response pointing at a deleted upload.
        await manager.lease_upload(upload_id)
        try:
            digest, size = await receive_pdf(request, None, config.max_pdf_bytes)
        finally:
            await manager.unlease_upload(upload_id)
        if digest != existing["sha256"] or size != existing["bytes"]:
            raise ServiceError(
                "UPLOAD_IDEMPOTENCY_MISMATCH",
                "This upload retry key was already used for different PDF bytes.",
                409,
            )
        return UploadResponse(
            upload_id=UUID(upload_id),
            file_name=existing["file_name"],
            sha256=existing["sha256"],
            bytes=existing["bytes"],
            expires_at=existing["expires_at"],
        )

    async def stage_upload(
        request: Request, client_id: str, upload_id: str, byte_limit: int
    ) -> tuple[str, int, str]:
        """Receive and validate the PDF into its staging directory.

        Nothing is evicted and no quota is charged yet: a failed,
        invalid, or tombstone-mismatched upload leaves the retained
        cache exactly as it was. The caller commits (evict + quota +
        database row) atomically under the manager lock, or removes
        the staging tree.
        """
        if not manager.add_upload_staging(upload_id):
            raise ServiceError(
                "UPLOAD_IN_PROGRESS", "An upload with this retry key is already in progress.", 409
            )
        upload_dir = config.upload_root / upload_id
        try:
            manager.ensure_private_directory(upload_dir, exist_ok=False)
            digest, size = await receive_pdf(request, upload_dir / "source.pdf", byte_limit)
            tombstone_sha = database.upload_tombstone_sha(client_id, upload_id)
            if tombstone_sha is not None and tombstone_sha != digest:
                raise ServiceError(
                    "UPLOAD_IDEMPOTENCY_MISMATCH",
                    "This upload retry key was already used for different PDF bytes.",
                    409,
                )
        except BaseException:
            manager._remove_tree(upload_dir)
            manager.remove_upload_staging(upload_id)
            raise
        return digest, size, _sanitize_filename(request.headers.get("x-filename"))

    @app.post(
        "/v1/uploads",
        response_model=UploadResponse,
        tags=["sources"],
        openapi_extra={
            "parameters": [
                {
                    "name": "X-Upload-Idempotency-Key",
                    "in": "header",
                    "required": True,
                    "schema": {"type": "string", "format": "uuid"},
                }
            ],
            "requestBody": {
                "required": True,
                "content": {"application/pdf": {"schema": {"type": "string", "format": "binary"}}},
            },
        },
    )
    async def upload_pdf(request: Request, client: ClientDependency):
        if (
            request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
            != "application/pdf"
        ):
            raise ServiceError(
                "UNSUPPORTED_MEDIA_TYPE", "Upload the source as application/pdf.", 415
            )
        try:
            upload_key = UUID(request.headers.get("x-upload-idempotency-key", ""))
        except (ValueError, TypeError):
            raise ServiceError(
                "INVALID_UPLOAD_IDEMPOTENCY_KEY",
                "Send a UUID in X-Upload-Idempotency-Key and reuse it when retrying this upload.",
                400,
            ) from None
        upload_id = str(uuid5(NAMESPACE_URL, f"{client['id']}:{upload_key}"))
        async with upload_semaphore:
            async with upload_lock_guard:
                client_lock = upload_locks.setdefault(client["id"], asyncio.Lock())
            async with client_lock:
                existing = database.get_upload(client["id"], upload_id)
                if existing is not None:
                    return await verify_repeated_upload(request, upload_id, existing)
                # Receive and validate first, bounded only by the PDF
                # size limit and total storage: eviction and the pending
                # quotas happen at commit, so a failed or invalid upload
                # never evicts the retained cache.
                used_storage_bytes = await asyncio.to_thread(
                    manager.storage_bytes, config.max_total_storage_bytes
                )
                remaining_storage = (
                    config.max_total_storage_bytes
                    - used_storage_bytes
                    - manager.reserved_upload_bytes
                )
                byte_limit = min(config.max_pdf_bytes, remaining_storage)
                if byte_limit < 8:
                    raise ServiceError(
                        "UPLOAD_QUOTA_EXCEEDED",
                        "The service input or storage quota is full.",
                        507,
                    )
                await manager.reserve_upload_bytes(client["id"], byte_limit)
                try:
                    digest, size, file_name = await stage_upload(
                        request, client["id"], upload_id, byte_limit
                    )
                    try:
                        if (
                            size > config.max_pending_upload_bytes_per_client
                            or size > config.max_pending_upload_bytes_total
                        ):
                            raise ServiceError(
                                "UPLOAD_QUOTA_EXCEEDED",
                                "The client's pending upload quota is full.",
                                429,
                            )
                        expires = (
                            datetime.now(UTC) + timedelta(hours=config.upload_retention_hours)
                        ).isoformat(timespec="seconds")
                        async with manager.lock:
                            manager._make_room_for_upload_locked(client["id"], size)
                            count, client_bytes = database.upload_usage(client["id"])
                            if (
                                count >= config.max_pending_uploads_per_client
                                or client_bytes + size > config.max_pending_upload_bytes_per_client
                            ):
                                raise ServiceError(
                                    "UPLOAD_QUOTA_EXCEEDED",
                                    "The client has too many pending uploads.",
                                    429,
                                )
                            _count, total_pending_bytes = database.upload_usage()
                            if total_pending_bytes + size > config.max_pending_upload_bytes_total:
                                raise ServiceError(
                                    "UPLOAD_QUOTA_EXCEEDED",
                                    "The service input or storage quota is full.",
                                    507,
                                )
                            database.add_upload(
                                upload_id, client["id"], file_name, digest, size, expires
                            )
                    except BaseException:
                        manager._remove_tree(config.upload_root / upload_id)
                        raise
                    finally:
                        manager.remove_upload_staging(upload_id)
                    return UploadResponse(
                        upload_id=UUID(upload_id),
                        file_name=file_name,
                        sha256=digest,
                        bytes=size,
                        expires_at=expires,
                    )
                finally:
                    await manager.release_upload_bytes(client["id"], byte_limit)

    @app.delete("/v1/uploads/{upload_id}", status_code=204, tags=["sources"])
    async def delete_upload(upload_id: UUID, client: ClientDependency):
        row = database.get_upload(client["id"], str(upload_id))
        if row is None:
            raise ServiceError("UPLOAD_NOT_FOUND", "The upload does not exist.", 404)
        if not await manager.delete_upload(client["id"], str(upload_id)):
            raise ServiceError("UPLOAD_NOT_FOUND", "The upload does not exist.", 404)
        return Response(status_code=204)

    @app.post(
        "/v1/translations", response_model=TaskResponse, status_code=202, tags=["translations"]
    )
    async def submit_translation(body: TranslationRequest, client: ClientDependency):
        base_url = await validate_provider_url(body.provider.base_url, config)
        body = body.model_copy(
            update={"provider": body.provider.model_copy(update={"base_url": base_url})}
        )
        is_upload = isinstance(body.source, UploadSource)
        if is_upload:
            source_identity = f"upload:{body.source.upload_id}"
        else:
            if not catalog.enabled:
                raise ServiceError(
                    "PAPER_LIBRARY_DISABLED", "Paper-library lookup is not configured.", 503
                )
            if body.source.manifest_sha256 != config.paper_manifest_sha256:
                raise ServiceError(
                    "PAPER_SNAPSHOT_MISMATCH",
                    "The paper-data manifest does not match this service's pinned dataset.",
                    409,
                )
            source_identity = f"paper:{body.source.manifest_sha256}:{body.source.paper_id}"
        existing = manager.check_idempotent(client["id"], body, source_identity)
        if existing:
            return _task_response(existing)

        upload = None
        source_size = None
        if is_upload:
            upload_id = str(body.source.upload_id)
            upload = database.get_upload(client["id"], upload_id)
            if upload is None:
                raise ServiceError(
                    "UPLOAD_NOT_FOUND", "The upload does not exist or has expired.", 404
                )
            if datetime.fromisoformat(upload["expires_at"]) <= datetime.now(UTC):
                raise ServiceError("UPLOAD_EXPIRED", "The retained upload has expired.", 410)
            source_size = int(upload["bytes"])

        existing, admission = await manager.reserve_submission(
            client_id=client["id"],
            request=body,
            source_identity=source_identity,
            source_size=source_size,
            paper_download=not is_upload,
            upload_id=str(body.source.upload_id) if is_upload else None,
        )
        if existing:
            return _task_response(existing)
        assert admission is not None
        intake_dir = None
        task = None
        source_path: Path | None = None
        source_meta: dict[str, str | int | None]
        try:
            if is_upload:
                upload_id = str(body.source.upload_id)
                upload = database.get_upload(client["id"], upload_id)
                if upload is None:
                    raise ServiceError(
                        "UPLOAD_NOT_FOUND", "The upload does not exist or has expired.", 404
                    )
                if datetime.fromisoformat(upload["expires_at"]) <= datetime.now(UTC):
                    raise ServiceError("UPLOAD_EXPIRED", "The retained upload has expired.", 410)
                source_path = config.upload_root / upload_id / "source.pdf"
                if not source_path.is_file():
                    raise ServiceError("UPLOAD_NOT_FOUND", "The uploaded PDF has expired.", 404)
                source_sha = upload["sha256"]
                source_meta = {
                    "type": "upload",
                    "upload_id": upload_id,
                    "file_name": upload["file_name"],
                }
                if body.source.reader_paper_id:
                    source_meta["reader_paper_id"] = body.source.reader_paper_id
                    source_meta["reader_paper_title"] = body.source.reader_paper_title or ""
            else:
                paper = await catalog.resolve(body.source.paper_id)
                intake_dir = config.intake_root / str(uuid4())
                manager.ensure_private_directory(intake_dir, exist_ok=False)
                manager.add_intake(intake_dir.name)
                source_path = intake_dir / "source.pdf"
                source_sha, _size = await catalog.download(paper, source_path)
                source_meta = {
                    "type": "paper",
                    "paper_id": paper["paper_id"],
                    "title": str(paper.get("title") or ""),
                    "venue": str(paper.get("venue") or ""),
                    "year": int(paper.get("year") or 0),
                    "snapshot_ref": str(paper.get("snapshot_ref") or ""),
                    "client_snapshot_ref": body.source.snapshot_ref,
                    "manifest_sha256": body.source.manifest_sha256,
                    "landing_page": str(paper.get("landing_page") or ""),
                }

            task = await manager.submit_reserved(
                admission=admission,
                client=client,
                request=body,
                source_path=source_path,
                source_sha256=source_sha,
                source_info=source_meta,
                source_identity=source_identity,
            )
        finally:
            if intake_dir:
                manager._remove_tree(intake_dir)
                manager.remove_intake(intake_dir.name)
            await manager.release_admission(admission)
        return _task_response(task)

    @app.get("/v1/translations", response_model=list[TaskResponse], tags=["translations"])
    async def recent_translations(
        client: ClientDependency,
        limit: Annotated[int, Query(ge=1, le=50)] = 20,
        before_created_at: str | None = None,
        before_id: UUID | None = None,
        paper_id: str | None = Query(default=None, max_length=160),
    ):
        if (before_created_at is None) != (before_id is None):
            raise ServiceError(
                "INVALID_CURSOR",
                "before_created_at and before_id must be given together.",
                422,
            )
        tasks = database.recent_jobs(
            client["id"],
            limit,
            before_created_at,
            str(before_id) if before_id is not None else None,
            paper_id,
        )
        return [_task_response(task) for task in tasks]

    @app.get("/v1/translations/{job_id}", response_model=TaskResponse, tags=["translations"])
    async def get_translation(job_id: UUID, client: ClientDependency):
        task = await manager.get(client["id"], str(job_id))
        if task is None:
            raise ServiceError("TASK_NOT_FOUND", "The translation task does not exist.", 404)
        return _task_response(task)

    @app.post(
        "/v1/translations/{job_id}/cancel", response_model=TaskResponse, tags=["translations"]
    )
    async def cancel_translation(job_id: UUID, client: ClientDependency):
        task = await manager.cancel(client["id"], str(job_id))
        return _task_response(task)

    @app.delete("/v1/translations/{job_id}", status_code=204, tags=["translations"])
    async def delete_translation(job_id: UUID, client: ClientDependency):
        await manager.delete(client["id"], str(job_id))
        return Response(status_code=204)

    @app.get("/v1/translations/{job_id}/artifacts/{kind}", tags=["artifacts"])
    async def download_artifact(job_id: UUID, kind: str, client: ClientDependency):
        if kind not in {"bilingual", "monolingual"}:
            raise ServiceError(
                "ARTIFACT_NOT_FOUND", "The requested PDF artifact does not exist.", 404
            )
        task, path = await manager.acquire_artifact(client["id"], str(job_id), kind)
        file_name = f"translation_{str(job_id)[:8]}_{kind}.pdf"
        return FileResponse(
            path,
            media_type="application/pdf",
            filename=file_name,
            headers={
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
                "X-Source-SHA256": task["source_sha256"],
            },
            background=BackgroundTask(manager.release_artifact, str(job_id)),
        )

    return app


app = create_app()
