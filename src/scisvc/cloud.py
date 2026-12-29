"""Run exactly one authenticated action in a fresh, non-persistent Vercel Sandbox.

The same manager, intake, local database, model gateway and Bubblewrap worker serve
both modes. Nothing listens on a port. Only the supervisor receives signed file
capabilities and the provider credential, through a single stdin frame.
"""

import asyncio
import hashlib
import json
import logging
import os
import re
import resource
import signal
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
from pydantic import SecretStr, TypeAdapter, ValidationError

from scisvc.catalog import PaperCatalog
from scisvc.config import MiB, ProviderProfile, Settings
from scisvc.database import Database, encode, sha
from scisvc.errors import SAFE_ERRORS, ServiceError, classify_provider_error, diagnostics
from scisvc.jobs import TaskManager
from scisvc.models import PaperSource, TaskResponse, TranslationRequest, UploadSource
from scisvc.provider.gateway import ModelGateway, list_models
from scisvc.provider.profile import ProviderInput
from scisvc.provider.summary import translate_summary
from scisvc.renderer import SavedCompletions
from scisvc.retry import backoff
from scisvc.sandbox import failure
from scisvc.storage import _copy

STATE = Path("/tmp/translation-state.json")
REQUEST = TypeAdapter(TranslationRequest)


def save(record: dict):
    temp = STATE.with_suffix(".tmp")
    temp.write_text(encode(record))
    temp.replace(STATE)


def profile(data: dict, key: str) -> ProviderProfile:
    """No operator flags, local hosts or DNS exceptions in managed jobs."""
    base = data["base_url"]
    host = urlsplit(base).hostname or ""
    if (
        not base.startswith("https://")
        or not re.fullmatch(r"(?:[a-z0-9][a-z0-9-]{0,62}\.)+[a-z]{2,63}", host)
        or host.endswith((".localhost", ".local", ".internal", ".home.arpa"))
        or len(key) < 8
        or len(key) > 8192
        or not key.isascii()
        or not key.isprintable()
        or key.strip() != key
        or key in base
        or key in data["model"]
    ):
        raise failure("EGRESS_DENIED")
    return ProviderProfile(
        id=data["id"],
        label="Personal",
        base_url=base,
        models=[data["model"]],
        requires_key=True,
        supports_reasoning_effort=data["reasoning"],
        legacy_max_tokens=data.get("legacy_max_tokens", False),
        json_mode=data.get("json_mode", True),
        max_parallel_requests=4,
        timeout_seconds=180,
    )


async def check(data: dict, key: str) -> dict:
    p = profile(data["profile"], key)
    provider = ProviderInput(
        model=p.models[0],
        base_url=p.base_url,
        api_key=SecretStr(key),
        timeout_seconds=45,
        max_model_requests=3,
        max_output_tokens_per_request=1024,
        supports_reasoning_effort=p.supports_reasoning_effort,
        legacy_max_tokens=p.legacy_max_tokens,
        json_mode=p.json_mode,
    )
    if data["action"] == "models":
        return {"models": await list_models(provider)}
    async with ModelGateway(provider) as gateway:
        await translate_summary(gateway, "Learning from noisy observations", "")
        return {"ok": True, "requests": gateway.budget.usage().model_requests}


async def receive(client: httpx.AsyncClient, manager: TaskManager, owner: str, source: dict):
    for attempt in range(1, 4):
        try:
            return await _download(client, manager, owner, source)
        except httpx.TransportError:
            if not await backoff(attempt):
                raise failure("ARTIFACT_UNAVAILABLE") from None


async def _download(client: httpx.AsyncClient, manager: TaskManager, owner: str, source: dict):
    async with client.stream("GET", source["url"], headers={"accept-encoding": "identity"}) as r:
        if r.status_code != 200:
            raise failure("ARTIFACT_UNAVAILABLE")
        receipt = await manager.upload(owner, str(uuid4()), r.aiter_raw(), source["bytes"])
        if receipt["sha256"] != source["sha256"]:
            raise failure("INVALID_PDF")
        return receipt


async def send(client: httpx.AsyncClient, url: str, body: bytes | Path, mime: str):
    # Signed PUTs target one immutable object. A lost response is never
    # permission to overwrite it, and never causes another model request.
    for attempt in range(1, 4):
        retry = None
        try:
            response = await _put(client, url, body, mime)
            if response.is_success:
                return
            if response.status_code not in (408, 429, 500, 502, 503, 504):
                break
            retry = response.headers.get("retry-after")
        except httpx.TransportError:
            pass
        if not await backoff(attempt, retry):
            break
    raise failure("CLOUD_PUBLICATION_FAILED")


async def _put(client: httpx.AsyncClient, url: str, body: bytes | Path, mime: str):
    async def stream(path: Path):
        with path.open("rb") as src:
            while chunk := src.read(256 * 1024):
                yield chunk

    size = len(body) if isinstance(body, bytes) else body.stat().st_size
    async with client.stream(
        "PUT",
        url,
        content=body if isinstance(body, bytes) else stream(body),
        headers={"content-type": mime, "content-length": str(size)},
    ) as response:
        return response


class _CloudCatalog(PaperCatalog):
    """Keep the full paper outside the workspace that preflight replaces with selected pages."""

    mark = None
    archive = None
    origin = None

    async def _fetch(self, client, url, destination):
        self.origin = urlsplit(url).hostname
        return await super()._fetch(client, url, destination)

    @property
    def original(self) -> Path:
        return self.settings.data_dir / "original.pdf"

    async def download(self, paper: dict, destination: Path) -> tuple[str, int]:
        if self.mark:
            self.mark("fetch")
        checksum, size = await super().download(paper, destination)
        if self.mark:
            self.mark("preflight")
        await asyncio.to_thread(
            _copy, destination, self.original, checksum, self.settings.max_pdf_bytes
        )
        if self.archive:
            await self.archive(self.original, checksum, size)
        return checksum, size


# This file is separate from the task record and never exposed as a downloadable
# artifact. Only an explicit continuation of the same source, pages and profile
# is issued a read capability. It contains no prompts, headers or failed replies.
MAX_SAVED = 24 * MiB
LOCAL_CHECKPOINT = Path("/tmp/translation-checkpoint.json")
MAX_COUNTER = 2_147_483_647
RECOVERABLE = {
    "CHECKPOINT_READY",
    "TASK_TIMEOUT",
    "MODEL_BUDGET_EXCEEDED",
    "PROVIDER_RATE_LIMITED",
    "PROVIDER_UNREACHABLE",
    "PROVIDER_TIMEOUT",
    "PROVIDER_ERROR",
    "CLOUD_PUBLICATION_FAILED",
    "ENGINE_WORKER_FAILED",
    "MODEL_CHANNEL_INVALID",
    "WORKER_RESOURCE_LIMIT",
}


async def restore(client: httpx.AsyncClient, previous: dict | None) -> SavedCompletions:
    if previous is None:
        return SavedCompletions(None, {}, {})
    try:
        async with client.stream(
            "GET", previous["url"], headers={"accept-encoding": "identity"}
        ) as r:
            if r.status_code != 200:
                raise failure("RESUME_UNAVAILABLE")
            raw = bytearray()
            async for chunk in r.aiter_bytes(64 * 1024):
                if len(raw) + len(chunk) > MAX_SAVED:
                    raise failure("RESUME_UNAVAILABLE")
                raw.extend(chunk)
        if len(raw) != previous["bytes"] or hashlib.sha256(raw).hexdigest() != previous["sha256"]:
            raise failure("RESUME_UNAVAILABLE")
        rows = json.loads(raw)
        if (
            not isinstance(rows, dict)
            or not rows
            or len(rows) != previous["count"]
            or not all(
                re.fullmatch("[a-f0-9]{64}", k) and isinstance(v, str) and v
                for k, v in rows.items()
            )
        ):
            raise failure("RESUME_UNAVAILABLE")
        return SavedCompletions(previous["source_sha256"], rows, {})
    except (httpx.HTTPError, ValueError, KeyError):
        raise failure("RESUME_UNAVAILABLE") from None


async def checkpoint(client: httpx.AsyncClient, url: str, memory: SavedCompletions) -> dict | None:
    rows = memory.checkpoint()
    if not rows:
        return None
    body = encode(rows).encode()
    if len(body) > MAX_SAVED:
        return None
    try:
        async with asyncio.timeout(25):
            await send(client, url, body, "application/json")
    except (ServiceError, httpx.HTTPError, OSError):
        return None
    return {"bytes": len(body), "sha256": hashlib.sha256(body).hexdigest(), "count": len(rows)}


async def import_pdf(
    client: httpx.AsyncClient, catalog: PaperCatalog, manager: TaskManager, owner: str, data: dict
) -> dict:
    # No user cookies or authorization headers are available to the downloader.
    path = manager.settings.data_dir / "import.pdf"
    checksum, size = await catalog.download({"pdf_url": data["url"]}, path)

    async def chunks():
        with path.open("rb") as src:
            while block := src.read(256 * 1024):
                yield block

    item = await manager.upload(owner, str(uuid4()), chunks(), size)
    if item["sha256"] != checksum:
        raise failure("INVALID_PDF")
    await send(client, data["destination"], path, "application/pdf")
    return {"pages": item["pages"], "sha256": checksum, "bytes": size}


async def execute(data: dict, client: httpx.AsyncClient, key: str) -> dict:
    started = time.monotonic()
    original_file = None
    latest = None
    memory = None

    async def archive(path: Path, checksum: str, size: int):
        nonlocal original_file
        await send(client, data["output"]["original"], path, "application/pdf")
        original_file = {"sha256": checksum, "bytes": size}

    def persist(rows: dict[str, str]):
        nonlocal latest
        body = encode(rows).encode()
        if len(body) > MAX_SAVED:
            raise failure("WORKER_RESOURCE_LIMIT")
        temp = LOCAL_CHECKPOINT.with_suffix(".tmp")
        temp.write_bytes(body)
        temp.replace(LOCAL_CHECKPOINT)
        latest = {
            "sha256": hashlib.sha256(body).hexdigest(),
            "bytes": len(body),
            "count": len(rows),
        }

    def mark(stage):
        if data["action"] == "translate":
            if memory:
                memory.stage(stage)
            data["_stage"] = stage
            save({"stage": stage})

    mark("startup")
    inspection = data["action"] in ("inspect", "import")
    order = None if inspection else REQUEST.validate_python(data["order"])
    pdf = inspection or order.kind == "pdf"
    catalog = order and isinstance(order.source, PaperSource)
    linked = order and isinstance(order.source, UploadSource) and order.source.reader_paper_id
    pinned = catalog or linked
    settings = Settings(
        _env_file=None,
        providers=[] if inspection else [profile(data["profile"], key)],
        pdf_enabled=pdf,
        assets_dir=Path("/vercel/.cache/babeldoc"),
        bwrap_path=Path("/usr/bin/bwrap"),
        max_pdf_bytes=96_000_000,
        max_pdf_pages=MAX_COUNTER,
        max_task_workspace_bytes=4096 * MiB,
        max_worker_memory_bytes=3400 * MiB,
        max_task_output_bytes=192 * MiB,
        max_model_requests=MAX_COUNTER,
        max_input_tokens=MAX_COUNTER,
        max_output_tokens=MAX_COUNTER,
        max_task_seconds=2400,
        max_active_jobs=1,
        catalog_dir=Path("catalog") if pinned else None,
        snapshot=Path("catalog.pin").read_text().strip() if pinned else None,
        paper_pdf_host_allowlist=",".join(data.get("publishers", [])),
    )
    db = Database(settings.database_path)
    source_catalog = _CloudCatalog(settings)
    source_catalog.mark = mark
    if catalog:
        source_catalog.archive = archive
    manager = TaskManager(settings, db, source_catalog)
    owner = str(uuid4())
    await manager.start()
    try:
        db.create_client(owner, "job", sha(str(uuid4())))
        if data["action"] == "import":
            return await import_pdf(client, PaperCatalog(settings), manager, owner, data)
        if inspection:
            item = await receive(client, manager, owner, data["input"])
            return {"pages": item["pages"], "sha256": item["sha256"], "bytes": item["bytes"]}
        original = order.source.model_dump(
            mode="json", exclude_none=True, exclude={"title", "abstract"}
        )
        if data.get("resume"):
            mark("restore")
        memory = await restore(client, data.get("resume")) if pdf else None
        if memory is not None:
            memory.persist = persist
            if data.get("slice_seconds") is not None:
                memory.pause_at = started + data["slice_seconds"]
        if catalog and data.get("input"):
            # Resume from the exact archived original, independent of publisher availability.
            mark("preflight")
            item = await receive(client, manager, owner, data["input"])
            original_file = {"sha256": item["sha256"], "bytes": item["bytes"]}
            if "original" in data["output"]:
                # A separate repair or continuation owns its copy, so deleting
                # either history entry cannot invalidate the other.
                path = settings.upload_root / str(item["upload_id"]) / "input.pdf"
                await archive(path, item["sha256"], item["bytes"])
            order.source = UploadSource(type="upload", upload_id=UUID(str(item["upload_id"])))
        elif catalog:
            mark("source")
        elif isinstance(order.source, UploadSource):
            mark("preflight")
            item = await receive(client, manager, owner, data["input"])
            order.source = order.source.model_copy(
                update={
                    "upload_id": item["upload_id"],
                    "snapshot": settings.snapshot if linked else None,
                }
            )
        rid = (await manager.submit(owner, str(uuid4()), order, key, memory=memory))["id"]
        data["_admitted"] = True
        del key

        def current():
            row = TaskResponse.model_validate(manager.artifacts.get(owner, rid)).model_dump(
                mode="json"
            )
            identity = dict(original)
            for field in ("title_checked", "arxiv_id"):
                if field in row["source"]:
                    identity[field] = row["source"][field]
            if source_catalog.origin:
                identity["origin"] = source_catalog.origin
            row.update(id=data["id"], source=identity)
            if memory:
                row["usage"]["metrics"] = memory.metrics()
            return row

        while rid in manager.active:
            row = current()
            if row["status"] in ("queued", "running", "cancelling"):
                save({"task": row, "original": original_file, "checkpoint": latest})
            await asyncio.sleep(0.7)

        row = current()
        files = {}
        if row["status"] == "succeeded":
            data["_stage"] = "publish"
            if memory:
                memory.stage("publish")
            # Files stay private and unadvertised until the complete set is durable.
            save(
                {
                    "task": dict(
                        row,
                        status="running",
                        progress={"stage": "publish", "percent": 99},
                        available_outputs=[],
                        artifact_state="none",
                        quality=None,
                    )
                }
            )
            _, files = db.read_task(owner, rid)
            try:
                for kind in files:
                    await send(
                        client,
                        data["output"][kind],
                        settings.task_root / rid / kind,
                        "application/json" if kind == "text" else "application/pdf",
                    )
            except (ServiceError, httpx.HTTPError, OSError):
                row.update(
                    status="failed",
                    artifact_state="unavailable",
                    available_outputs=[],
                    progress={"stage": "failed", "percent": 99},
                    quality=None,
                    error={
                        "code": "CLOUD_PUBLICATION_FAILED",
                        "stage": "publish",
                        "message": SAFE_ERRORS["CLOUD_PUBLICATION_FAILED"][0],
                    },
                )
                files = {}
        result = {"task": row, "files": files, "original": original_file}
        if memory:
            row["usage"]["metrics"] = memory.metrics()
            result["reserved"] = list(memory.reserved)
            result["elapsed"] = int(time.monotonic() - started) + 1
        if (
            memory
            and data.get("checkpoint")
            and row["error"]
            and row["error"]["code"] in RECOVERABLE
        ):
            if saved := await checkpoint(client, data["checkpoint"], memory):
                result["checkpoint"] = saved
                if row["error"]["code"] == "CHECKPOINT_READY" and memory.fresh:
                    result["continue"] = True
        return result
    finally:
        if source_catalog.origin:
            data["_origin"] = source_catalog.origin
        await manager.stop()


async def dispatch(data: dict, client: httpx.AsyncClient) -> dict:
    key = data.pop("key", "")
    try:
        if data["action"] in ("models", "test"):
            return await check(data, key)
        return await execute(data, client, key)
    except ServiceError as exc:
        result = {"code": exc.code if exc.code in SAFE_ERRORS else "ENGINE_WORKER_FAILED"}
        if data["action"] == "translate":
            result.update(diagnostics(exc.details))
    except (ValueError, ValidationError, KeyError, TypeError):
        result = {"code": "INVALID_REQUEST"}
    except httpx.HTTPError as exc:
        result = {
            "code": classify_provider_error(exc).code
            if data["action"] in ("models", "test")
            else "ARTIFACT_UNAVAILABLE"
        }
    except TimeoutError:
        result = {"code": "PUBLISHER_TIMEOUT" if data.get("_stage") == "fetch" else "TASK_TIMEOUT"}
    except Exception:
        result = {"code": "ENGINE_WORKER_FAILED"}
    if data["action"] == "translate":
        result.update(stage=data.get("_stage", "startup"), before_model=not data.get("_admitted"))
        if data.get("_origin"):
            result["origin"] = data["_origin"]
    return result


async def main():
    # Prevent debug logs, exception reprs, shell history and core dumps carrying credentials.
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    logging.disable(logging.CRITICAL)
    os.umask(0o077)
    signal.alarm(60)
    data = json.loads(sys.stdin.buffer.readline(256 * 1024))
    signal.alarm(0)
    sys.stdin.close()
    async with httpx.AsyncClient(timeout=60, follow_redirects=False, trust_env=False) as client:
        result = await dispatch(data, client)
        if data["action"] != "translate":
            save(result)
            return
        # The queue consumer collects the terminal manifest independently of the browser.
        final = encode(result).encode()
        # The Function can also collect the same bounded terminal result
        # from the isolated process if the final PUT response is lost.
        save({"terminal": result})
        async with asyncio.timeout(40):
            await send(client, data["finish"], final, "application/json")
        save({"finished": True})


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception:
        sys.exit(1)
