"""Deliver job data using only the single-attempt capabilities provided by the host."""

import asyncio
import hashlib
from pathlib import Path

import httpx

from scisvc.database import encode
from scisvc.errors import ServiceError
from scisvc.retry import backoff
from scisvc.sandbox import failure


async def send(client: httpx.AsyncClient, url: str, body: bytes | Path, mime: str):
    # Immutable PUTs. Never overwrite on an ambiguous response or call a model again.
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


async def acknowledged(
    client: httpx.AsyncClient, delivery: dict, channel: str, body: bytes
) -> bool:
    """Only an acknowledgement for these exact bytes replaces a durable PUT."""
    if not delivery.get(channel):
        return False
    try:
        async with asyncio.timeout(12):
            async with client.stream(
                "POST",
                delivery[channel],
                headers={
                    "authorization": "Bearer " + delivery["token"],
                    "content-type": "application/json",
                    "x-acp-client": "1",
                },
                content=body,
                follow_redirects=False,
            ) as response:
                return (
                    response.status_code == 204
                    and response.headers.get("x-acp-received") == hashlib.sha256(body).hexdigest()
                )
    except (httpx.HTTPError, OSError):
        return False


async def archive(
    client: httpx.AsyncClient, delivery: dict, destination: str, path: Path, info: dict
):
    # The host commits a reference only to a copy of the exact bytes we just read.
    if not await acknowledged(client, delivery, "original", encode(info).encode()):
        await send(client, destination, path, "application/pdf")


async def deliver(
    client: httpx.AsyncClient, delivery: dict, destination: str | None, record: dict
) -> bool:
    body = encode(record).encode()
    if await acknowledged(client, delivery, "result", body):
        return True
    if not destination:
        return False
    try:
        async with asyncio.timeout(40):
            await send(client, destination, body, "application/json")
    except (ServiceError, httpx.HTTPError, OSError):
        return False
    return True
