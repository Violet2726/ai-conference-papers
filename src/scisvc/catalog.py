import hashlib
import json
from pathlib import Path
from urllib.parse import urljoin

import httpx

from scisvc.config import Settings
from scisvc.errors import ServiceError
from scisvc.security import validate_download_destination, validate_download_url

VENUES = {"neurips", "icml", "iclr", "cvpr", "iccv", "acl", "aaai", "kdd", "acmmm", "www", "sigir"}
MAX_MANIFEST_BYTES = 10 * 1024 * 1024
MAX_SHARD_BYTES = 40 * 1024 * 1024


class PaperCatalog:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self.transport = transport
        self._manifest: dict | None = None
        self._records: dict[str, dict] = {}

    @property
    def enabled(self) -> bool:
        return bool(self.settings.paper_snapshot_ref and self.settings.paper_manifest_sha256)

    def snapshot_base(self) -> str:
        if not self.enabled:
            raise ServiceError(
                "PAPER_LIBRARY_DISABLED",
                "Paper-library lookup is not configured on this service.",
                503,
            )
        return f"https://raw.githubusercontent.com/Violet2726/ai-conference-papers/{self.settings.paper_snapshot_ref}/data/"

    async def _get_bytes(self, client: httpx.AsyncClient, url: str, limit: int) -> bytes:
        try:
            if self.transport is None:
                await validate_download_destination(url)
            async with client.stream("GET", url) as response:
                if response.status_code != 200:
                    raise ServiceError(
                        "PAPER_SOURCE_UNAVAILABLE",
                        "The configured paper snapshot or PDF could not be retrieved.",
                        502,
                    )
                chunks = bytearray()
                async for chunk in response.aiter_bytes():
                    chunks.extend(chunk)
                    if len(chunks) > limit:
                        raise ServiceError(
                            "PAPER_SOURCE_TOO_LARGE",
                            "The paper source exceeds the configured download limit.",
                            413,
                        )
                return bytes(chunks)
        except ServiceError:
            raise
        except httpx.TimeoutException:
            raise ServiceError(
                "PAPER_SOURCE_TIMEOUT", "The paper source request timed out.", 504
            ) from None
        except httpx.HTTPError:
            raise ServiceError(
                "PAPER_SOURCE_UNAVAILABLE", "The paper source could not be reached.", 502
            ) from None

    async def _load_manifest(self, client: httpx.AsyncClient) -> dict:
        if self._manifest is not None:
            return self._manifest
        raw = await self._get_bytes(
            client, urljoin(self.snapshot_base(), "manifest.json"), MAX_MANIFEST_BYTES
        )
        if hashlib.sha256(raw).hexdigest() != self.settings.paper_manifest_sha256:
            raise ServiceError(
                "PAPER_SNAPSHOT_CHECKSUM_FAILED",
                "The pinned paper snapshot manifest failed its SHA-256 check.",
                502,
            )
        try:
            manifest = json.loads(raw)
        except json.JSONDecodeError:
            raise ServiceError(
                "PAPER_SNAPSHOT_INVALID", "The pinned paper snapshot manifest is invalid.", 502
            ) from None
        if not isinstance(manifest, dict) or not isinstance(manifest.get("files"), list):
            raise ServiceError(
                "PAPER_SNAPSHOT_INVALID",
                "The pinned paper snapshot manifest has an unsupported structure.",
                502,
            )
        self._manifest = manifest
        return manifest

    async def resolve(self, paper_id: str) -> dict:
        parts = paper_id.split("-", 2)
        if len(parts) != 3 or parts[0] not in VENUES or not parts[1].isdigit():
            raise ServiceError(
                "PAPER_NOT_FOUND", "The paper ID is not in the supported main snapshot format.", 404
            )
        slug, year, _ = parts
        expected_path = f"papers/{slug}/{year}.jsonl"
        if paper_id in self._records:
            return self._records[paper_id]

        timeout = httpx.Timeout(45, connect=20)
        async with httpx.AsyncClient(
            timeout=timeout, follow_redirects=False, trust_env=False, transport=self.transport
        ) as client:
            manifest = await self._load_manifest(client)
            entry = next(
                (
                    item
                    for item in manifest["files"]
                    if isinstance(item, dict) and item.get("path") == expected_path
                ),
                None,
            )
            if not entry or not isinstance(entry.get("sha256"), str):
                raise ServiceError(
                    "PAPER_NOT_FOUND", "The paper does not exist in the pinned main snapshot.", 404
                )
            raw = await self._get_bytes(
                client, urljoin(self.snapshot_base(), expected_path), MAX_SHARD_BYTES
            )
            if hashlib.sha256(raw).hexdigest() != entry["sha256"]:
                raise ServiceError(
                    "PAPER_SNAPSHOT_CHECKSUM_FAILED",
                    "The paper snapshot shard failed its SHA-256 check.",
                    502,
                )
            for line in raw.splitlines():
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if record.get("id") == paper_id:
                    if not record.get("pdf_url"):
                        raise ServiceError(
                            "PDF_NOT_AVAILABLE",
                            "No PDF is listed in the snapshot; upload a legally obtained PDF.",
                            422,
                        )
                    result = {
                        "paper_id": paper_id,
                        "snapshot_ref": self.settings.paper_snapshot_ref or "",
                        "title": record.get("title"),
                        "pdf_url": record["pdf_url"],
                        "landing_page": record.get("url"),
                        "venue": record.get("venue"),
                        "year": record.get("year"),
                    }
                    self._records[paper_id] = result
                    return result
        raise ServiceError(
            "PAPER_NOT_FOUND", "The paper does not exist in the pinned main snapshot.", 404
        )

    async def download(self, paper: dict, destination: Path) -> tuple[str, int]:
        allowed = self.settings.paper_pdf_hosts
        url = validate_download_url(str(paper["pdf_url"]), allowed)
        timeout = httpx.Timeout(60, connect=20)
        destination.parent.mkdir(parents=True, exist_ok=True)
        size = 0
        digest = hashlib.sha256()
        try:
            async with httpx.AsyncClient(
                timeout=timeout, follow_redirects=False, trust_env=False, transport=self.transport
            ) as client:
                for _ in range(4):
                    if self.transport is None:
                        await validate_download_destination(url)
                    async with client.stream("GET", url) as response:
                        if response.status_code in {301, 302, 303, 307, 308}:
                            location = response.headers.get("location")
                            if not location:
                                raise ServiceError(
                                    "PAPER_SOURCE_UNAVAILABLE",
                                    "The paper source returned an invalid redirect.",
                                    502,
                                )
                            url = validate_download_url(urljoin(url, location), allowed)
                            continue
                        if response.status_code != 200:
                            raise ServiceError(
                                "PAPER_SOURCE_UNAVAILABLE",
                                "The paper publisher did not provide the requested PDF.",
                                502,
                            )
                        content_length = response.headers.get("content-length")
                        if content_length:
                            try:
                                if int(content_length) > self.settings.max_pdf_bytes:
                                    raise ServiceError(
                                        "PDF_TOO_LARGE",
                                        "The paper PDF exceeds the configured upload limit.",
                                        413,
                                    )
                            except ValueError:
                                raise ServiceError(
                                    "PAPER_SOURCE_UNAVAILABLE",
                                    "The paper source returned an invalid size.",
                                    502,
                                ) from None
                        with destination.open("wb") as output:
                            async for chunk in response.aiter_bytes():
                                size += len(chunk)
                                if size > self.settings.max_pdf_bytes:
                                    raise ServiceError(
                                        "PDF_TOO_LARGE",
                                        "The paper PDF exceeds the configured upload limit.",
                                        413,
                                    )
                                output.write(chunk)
                                digest.update(chunk)
                        break
                else:
                    raise ServiceError(
                        "PAPER_REDIRECT_LIMIT",
                        "The paper URL exceeded the safe redirect limit.",
                        502,
                    )
        except BaseException:
            destination.unlink(missing_ok=True)
            raise
        with destination.open("rb") as source:
            prefix = source.read(8)
        if size < 8 or not prefix.startswith(b"%PDF-"):
            destination.unlink(missing_ok=True)
            raise ServiceError(
                "INVALID_PDF", "The publisher response was not a valid PDF file.", 422
            )
        return digest.hexdigest(), size
