"""Run exactly one authenticated action in a fresh, non-persistent Vercel Sandbox.

The same manager, intake, local database, model gateway and Bubblewrap worker serve
both modes. Nothing listens on a port. Only the supervisor receives signed file
capabilities and the provider credential, through a single stdin frame.
"""

import asyncio
import json
import logging
import os
import re
import resource
import signal
import sys
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from pydantic import SecretStr, TypeAdapter, ValidationError

from scisvc.catalog import PaperCatalog
from scisvc.config import MiB, ProviderProfile, Settings
from scisvc.database import Database, encode, sha
from scisvc.errors import SAFE_ERRORS, ServiceError, classify_provider_error
from scisvc.jobs import TaskManager
from scisvc.models import PaperSource, TaskResponse, TranslationRequest, UploadSource
from scisvc.provider.gateway import ModelGateway, list_models
from scisvc.provider.profile import ProviderInput
from scisvc.provider.summary import translate_summary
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
    )
    if data["action"] == "models":
        return {"models": await list_models(provider)}
    async with ModelGateway(provider) as gateway:
        await translate_summary(gateway, "Learning from noisy observations", "")
        return {"ok": True, "requests": gateway.budget.usage().model_requests}


async def receive(client: httpx.AsyncClient, manager: TaskManager, owner: str, source: dict):
    async with client.stream("GET", source["url"], headers={"accept-encoding": "identity"}) as r:
        if r.status_code != 200:
            raise failure("ARTIFACT_UNAVAILABLE")
        receipt = await manager.upload(owner, str(uuid4()), r.aiter_raw(), source["bytes"])
        if receipt["sha256"] != source["sha256"]:
            raise failure("INVALID_PDF")
        return receipt


async def send(client: httpx.AsyncClient, url: str, body: bytes | Path, mime: str):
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
        if not response.is_success:
            raise failure("ARTIFACT_UNAVAILABLE")


class _CloudCatalog(PaperCatalog):
    """Keep the full paper outside the workspace that preflight replaces with selected pages."""

    @property
    def original(self) -> Path:
        return self.settings.data_dir / "original.pdf"

    async def download(self, paper: dict, destination: Path) -> tuple[str, int]:
        checksum, size = await super().download(paper, destination)
        await asyncio.to_thread(
            _copy, destination, self.original, checksum, self.settings.max_pdf_bytes
        )
        return checksum, size


async def execute(data: dict, client: httpx.AsyncClient, key: str) -> dict:
    inspection = data["action"] == "inspect"
    order = None if inspection else REQUEST.validate_python(data["order"])
    pdf = inspection or order.kind == "pdf"
    catalog = order and isinstance(order.source, PaperSource)
    settings = Settings(
        _env_file=None,
        providers=[] if inspection else [profile(data["profile"], key)],
        pdf_enabled=pdf,
        assets_dir=Path("/vercel/.cache/babeldoc"),
        bwrap_path=Path("/usr/bin/bwrap"),
        max_task_output_bytes=140 * MiB,
        max_active_jobs=1,
        catalog_dir=Path("catalog") if catalog else None,
        snapshot=Path("catalog.pin").read_text().strip() if catalog else None,
        paper_pdf_host_allowlist=",".join(data.get("publishers", [])) if catalog else "",
    )
    db = Database(settings.database_path)
    source_catalog = _CloudCatalog(settings)
    manager = TaskManager(settings, db, source_catalog)
    owner = str(uuid4())
    await manager.start()
    try:
        db.create_client(owner, "job", sha(str(uuid4())))
        if inspection:
            item = await receive(client, manager, owner, data["input"])
            return {"pages": item["pages"], "sha256": item["sha256"], "bytes": item["bytes"]}
        original = order.source.model_dump(
            mode="json", exclude_none=True, exclude={"title", "abstract"}
        )
        if isinstance(order.source, UploadSource):
            item = await receive(client, manager, owner, data["input"])
            order.source = order.source.model_copy(update={"upload_id": item["upload_id"]})
        rid = (await manager.submit(owner, str(uuid4()), order, key))["id"]
        del key
        copy = source_catalog.original

        def current():
            row = TaskResponse.model_validate(manager.artifacts.get(owner, rid)).model_dump(
                mode="json"
            )
            row.update(id=data["id"], source=original)
            return row

        while rid in manager.active:
            row = current()
            if row["status"] in ("queued", "running", "cancelling"):
                save({"task": row})
            await asyncio.sleep(0.7)

        row = current()
        files = {}
        if row["status"] == "succeeded":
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
            if catalog:
                files["original"] = {"sha256": row["source_sha256"], "bytes": copy.stat().st_size}
            try:
                for kind in files:
                    await send(
                        client,
                        data["output"][kind],
                        copy if kind == "original" else settings.task_root / rid / kind,
                        "application/json" if kind == "text" else "application/pdf",
                    )
            except (ServiceError, httpx.HTTPError, OSError):
                row.update(
                    status="failed",
                    artifact_state="unavailable",
                    available_outputs=[],
                    progress={"stage": "failed", "percent": 0},
                    quality=None,
                    error={
                        "code": "ARTIFACT_UNAVAILABLE",
                        "message": SAFE_ERRORS["ARTIFACT_UNAVAILABLE"][0],
                    },
                )
                files = {}
        return {"task": row, "files": files}
    finally:
        await manager.stop()


async def dispatch(data: dict, client: httpx.AsyncClient) -> dict:
    key = data.pop("key", "")
    try:
        if data["action"] in ("models", "test"):
            return await check(data, key)
        return await execute(data, client, key)
    except ServiceError as exc:
        return {"code": exc.code if exc.code in SAFE_ERRORS else "TRANSLATION_FAILED"}
    except (ValueError, ValidationError, KeyError, TypeError):
        return {"code": "INVALID_REQUEST"}
    except httpx.HTTPError as exc:
        return {
            "code": classify_provider_error(exc).code
            if data["action"] in ("models", "test")
            else "ARTIFACT_UNAVAILABLE"
        }
    except Exception:
        return {"code": "TRANSLATION_FAILED"}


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
        # The terminal manifest is the commit marker, independent of the reader and callback.
        final = encode(result).encode()
        await send(client, data["finish"], final, "application/json")
        save({"finished": True})
        await client.post(data["notify"], json=data["receipt"], timeout=12)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception:
        sys.exit(1)
