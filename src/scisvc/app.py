"""Serve private translations. A receipt is durable before any provider dispatch."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
from contextlib import asynccontextmanager
from importlib.metadata import version
from typing import Annotated, Literal
from uuid import UUID

import httpx
from fastapi import Depends, FastAPI, Header, Query, Request, Response, Security
from fastapi.responses import FileResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from scisvc.catalog import PaperCatalog
from scisvc.config import Settings
from scisvc.database import Database, encode
from scisvc.errors import ServiceError
from scisvc.http_boundary import PROBLEMS, TranslationAPI, install_boundaries
from scisvc.jobs import TaskManager
from scisvc.models import (
    PAPER_ID_PATTERN,
    Capabilities,
    History,
    Operation,
    Session,
    TaskResponse,
    TranslationRequest,
    UploadResponse,
)

bearer = HTTPBearer(
    auto_error=False, description="Ephemeral client token issued by the local operator."
)
Key = Annotated[
    UUID,
    Header(
        alias="Idempotency-Key",
        description="A fresh random UUID for this intent, reused only for recovery.",
    ),
]


def _cursor(owner: str, paper_id: str | None, row: dict) -> str:
    bind = hashlib.sha256(encode([owner, paper_id]).encode()).hexdigest()
    return (
        base64.urlsafe_b64encode(encode([bind, row["created_at"], row["id"]]).encode())
        .decode()
        .rstrip("=")
    )


def _after(owner: str, paper_id: str | None, token: str | None) -> tuple[str, str] | None:
    if token is None:
        return None
    try:
        _, date, rid = json.loads(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)))
        if (
            not isinstance(date, str)
            or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z", date)
            or not isinstance(rid, str)
            or str(UUID(rid)) != rid
            or token != _cursor(owner, paper_id, dict(id=rid, created_at=date))
        ):
            raise ValueError
        return date, rid
    except (TypeError, ValueError, KeyError):
        raise ServiceError("INVALID_CURSOR", "Restart history without the cursor.", 422) from None


class LeasedFile(FileResponse):
    """Release even if the connection disappears before FileResponse finishes sending."""

    def __init__(self, *args, manager: TaskManager, rid: str, **kwargs):
        super().__init__(*args, **kwargs)
        self.manager = manager
        self.rid = rid

    async def __call__(self, scope, receive, send):
        try:
            async with asyncio.timeout(300):
                # A pathsend extension can release a path before the server opens it.
                extensions = dict(scope.get("extensions", {}))
                extensions.pop("http.response.pathsend", None)
                await super().__call__({**scope, "extensions": extensions}, receive, send)
        finally:
            self.manager.artifacts.release(self.rid)


def create_app(
    settings: Settings | None = None, *, paper_transport: httpx.AsyncBaseTransport | None = None
) -> FastAPI:
    settings = settings or Settings()
    db = Database(settings.database_path)
    catalog = PaperCatalog(settings, paper_transport)
    manager = TaskManager(settings, db, catalog)

    @asynccontextmanager
    async def lifespan(_app):
        await manager.start()
        try:
            yield
        finally:
            await manager.stop()

    app = TranslationAPI(
        title="AI Conference Papers · Private translation",
        version=version("ai-conference-services"),
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        description="Self-hosted research translation with explicit consent and local receipts.",
        responses=PROBLEMS,
    )
    app.state.manager = manager
    app.state.db = db
    install_boundaries(app, settings)

    async def identity(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Security(bearer)],
    ) -> dict:
        if not credentials or not 16 <= len(credentials.credentials) <= 512:
            raise ServiceError("UNAUTHORIZED", "A valid client token is required.", 401)
        return db.authenticate(credentials.credentials)

    current_client = Depends(identity)

    async def owner(client: dict = current_client) -> str:
        return client["id"]

    @app.get("/healthz", tags=["health"])
    async def health() -> dict:
        return {"alive": True}

    @app.get("/readyz", tags=["health"])
    async def ready() -> dict:
        value = bool(manager.ready and manager.healthy)
        if not value:
            raise ServiceError("SERVICE_NOT_READY", "The service is starting or recovering.", 503)
        return {"ready": True}

    @app.get("/v1/capabilities", response_model=Capabilities, tags=["service"])
    async def capabilities():
        ready = bool(manager.ready and manager.healthy)
        enabled = ready and bool(settings.providers)
        pdf = enabled and manager.sandbox.ready
        return Capabilities(
            instance_id=db.instance_id,
            ready=ready,
            summary=enabled,
            pdf=pdf,
            paper_source=pdf and catalog.enabled,
            snapshot=settings.snapshot if not manager.catalog_error else None,
            limits=settings.limits(),
        )

    @app.get("/v1/session", response_model=Session, tags=["service"])
    async def session(client: dict = current_client):
        return Session(
            client_id=client["id"],
            label=client["label"],
            providers=[p.public() for p in settings.providers],
            limits=settings.limits(),
            retention_hours=settings.retention_hours,
            receipt_hours=settings.receipt_hours,
        )

    @app.post(
        "/v1/uploads",
        response_model=UploadResponse,
        status_code=201,
        tags=["sources"],
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {"application/pdf": {"schema": {"type": "string", "format": "binary"}}},
            }
        },
    )
    async def upload(
        request: Request,
        key: Key,
        consent: Annotated[Literal["true"], Header(alias="X-Rights-Confirmed")],
        client_id: str = Depends(owner),
    ):
        if request.headers.get("content-type", "").split(";")[0].lower() != "application/pdf":
            raise ServiceError("INVALID_CONTENT_TYPE", "Send raw PDF bytes.", 400)
        raw = request.headers.get("content-length")
        if raw is not None and (not raw.isdecimal() or len(raw) > 10):
            raise ServiceError("INVALID_LENGTH", "Check the file size.", 400)
        return await manager.upload(
            client_id, str(key), request.stream(), int(raw) if raw is not None else None
        )

    @app.delete("/v1/uploads/{upload_id}", status_code=204, tags=["sources"])
    async def delete_upload(upload_id: UUID, client_id: str = Depends(owner)):
        manager.intake.delete_upload(client_id, str(upload_id))
        return Response(status_code=204)

    @app.post(
        "/v1/translations", status_code=202, response_model=TaskResponse, tags=["translations"]
    )
    async def submit(
        body: TranslationRequest,
        response: Response,
        key: Key,
        credential: Annotated[
            str | None,
            Header(alias="X-Provider-Key", description="Only if the selected model requires it."),
        ] = None,
        client_id: str = Depends(owner),
    ):
        info = await manager.submit(client_id, str(key), body, credential)
        response.headers["Location"] = "/v1/translations/" + info["id"]
        response.headers["Retry-After"] = "1"
        return info

    @app.get("/v1/translations", response_model=History, tags=["translations"])
    async def history(
        limit: Annotated[int, Query(ge=1, le=50)] = 20,
        cursor: Annotated[str | None, Query(max_length=512)] = None,
        paper_id: Annotated[str | None, Query(pattern=PAPER_ID_PATTERN, max_length=160)] = None,
        client_id: str = Depends(owner),
    ):
        rows = db.list(client_id, limit + 1, _after(client_id, paper_id, cursor), paper_id)
        page = rows[:limit]
        items = [manager.artifacts.reconcile(client_id, r) for r in page]
        return History(
            items=items,
            next_cursor=_cursor(client_id, paper_id, items[-1]) if len(rows) > limit else None,
        )

    @app.get(
        "/v1/operations/{key}",
        response_model=Operation,
        tags=["recovery"],
    )
    async def operation(key: UUID, client_id: str = Depends(owner)):
        return manager.operation(client_id, str(key))

    @app.get("/v1/translations/{job_id}", response_model=TaskResponse, tags=["translations"])
    async def get_task(job_id: UUID, client_id: str = Depends(owner)):
        return manager.artifacts.get(client_id, str(job_id))

    @app.post(
        "/v1/translations/{job_id}/cancel", response_model=TaskResponse, tags=["translations"]
    )
    async def cancel(job_id: UUID, client_id: str = Depends(owner)):
        return manager.cancel(client_id, str(job_id))

    @app.delete("/v1/translations/{job_id}", status_code=204, tags=["translations"])
    async def delete(job_id: UUID, client_id: str = Depends(owner)):
        manager.delete(client_id, str(job_id))
        return Response(status_code=204)

    @app.get(
        "/v1/translations/{job_id}/artifacts/{kind}",
        tags=["artifacts"],
        response_class=Response,
        responses={
            200: {
                "description": "Private verified result",
                "content": {
                    "application/pdf": {"schema": {"type": "string", "format": "binary"}},
                    "application/json": {
                        "schema": {
                            "type": "object",
                            "properties": {
                                k: {"type": "string"}
                                for k in ("title", "abstract", "source_language", "target_language")
                            },
                        }
                    },
                },
            }
        },
    )
    async def artifact(
        job_id: UUID,
        kind: Literal["bilingual", "monolingual", "text"],
        client_id: str = Depends(owner),
    ):
        rid = str(job_id)
        file, meta = await manager.artifacts.acquire(client_id, rid, kind)
        return LeasedFile(
            file,
            manager=manager,
            rid=rid,
            filename=None if kind == "text" else f"{rid}-{kind}.pdf",
            media_type="application/json" if kind == "text" else "application/pdf",
            headers={"X-Content-SHA256": meta["sha256"], "Cache-Control": "no-store"},
        )

    return app


app = create_app()
