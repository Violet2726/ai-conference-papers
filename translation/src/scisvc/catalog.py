"""A local, manifest-pinned projection. No source URL is accepted from a browser."""

from __future__ import annotations

import hashlib
import json
import re
import zlib
from collections import OrderedDict
from pathlib import Path
from threading import Lock
from urllib.parse import urljoin, urlsplit

import httpx

from scisvc.config import Settings
from scisvc.errors import SAFE_ERRORS, ServiceError
from scisvc.models import PaperSource
from scisvc.retry import backoff
from scisvc.security import PinnedTransport, validate_download_url


def invalid() -> ServiceError:
    return ServiceError("CATALOG_INTEGRITY_FAILED", "Reinstall the verified locator files.", 503)


class PaperCatalog:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self._transport = transport
        self._entries: dict[str, dict] = {}
        self._cache_lock = Lock()
        self._cache: OrderedDict[str, dict] = OrderedDict()

    @property
    def enabled(self):
        return bool(self._entries and self.settings.paper_pdf_hosts)

    def load(self) -> None:
        self._entries.clear()
        with self._cache_lock:
            self._cache.clear()
        root = self.settings.catalog_dir
        if not root or not self.settings.snapshot:
            return
        try:
            manifest = root / "manifest.json"
            if not manifest.is_file() or manifest.is_symlink() or manifest.stat().st_size > 2**21:
                raise invalid()
            raw = manifest.read_bytes()
            if hashlib.sha256(raw).hexdigest() != self.settings.snapshot:
                raise invalid()
            data = json.loads(raw)
            if type(data["contract"]) is not int or data["contract"] != 5:
                raise invalid()
            rows = {e["key"]: e["records"] for e in data["editions"]}
            if (
                not rows
                or len(rows) != len(data["editions"])
                or any(type(size) is not int or size <= 0 for size in rows.values())
            ):
                raise invalid()
            entries = {}
            for info in data["files"]:
                if info["role"] != "locator":
                    continue
                key = info["edition"]
                if (
                    not re.fullmatch("[a-z]{2,16}/[0-9]{4}", key)
                    or key in entries
                    or info["path"] != f"lookup/{key}.json.gz"
                    or info["records"] != rows[key]
                    or not 0 < info["bytes"] <= 16 * 1024**2
                    or not 0 < info["max_decoded_bytes"] <= 64 * 1024**2
                ):
                    raise invalid()
                target = root / info["path"]
                if (
                    not target.is_file()
                    or target.stat().st_size != info["bytes"]
                    or target.is_symlink()
                    or not target.resolve().is_relative_to(root.resolve())
                ):
                    raise invalid()
                if hashlib.sha256(target.read_bytes()).hexdigest() != info["sha256"]:
                    raise invalid()
                entries[key] = info
            if set(entries) != set(rows) or sum(rows.values()) != data["records"]:
                raise invalid()
            self._entries = entries
        except (
            KeyError,
            ValueError,
            IndexError,
            OSError,
            TypeError,
            AttributeError,
            RecursionError,
        ):
            raise invalid() from None

    def _shard(self, edition: str) -> dict:
        with self._cache_lock:
            if edition in self._cache:
                self._cache.move_to_end(edition)
                return self._cache[edition]
        if edition not in self._entries:
            raise ServiceError("PAPER_NOT_FOUND", "Unknown paper in the selected snapshot.", 404)
        info = self._entries[edition]
        try:
            file = self.settings.catalog_dir / info["path"]
            if file.is_symlink() or not file.resolve().is_relative_to(
                self.settings.catalog_dir.resolve()
            ):
                raise invalid()
            with file.open("rb") as f:
                raw = f.read(info["bytes"] + 1)
            if len(raw) != info["bytes"] or hashlib.sha256(raw).hexdigest() != info["sha256"]:
                raise invalid()
            decoder = zlib.decompressobj(zlib.MAX_WBITS + 16)
            block = decoder.decompress(raw, info["max_decoded_bytes"] + 1)
            if len(block) != info["max_decoded_bytes"] or not decoder.eof or decoder.unused_data:
                raise invalid()
            items = json.loads(block)
            mapping = {r["id"]: r for r in items}
            if (
                len(mapping) != len(items)
                or len(items) != info["records"]
                or any(not pid.startswith(edition.replace("/", "-") + "-") for pid in mapping)
                or any(
                    item.get("status") not in ("accepted", "published", "withdrawn", "retracted")
                    or not isinstance(item.get("title"), str)
                    or not isinstance(item.get("url"), str)
                    or item.get("pdf_url") is not None
                    and not isinstance(item["pdf_url"], str)
                    for item in items
                )
            ):
                raise invalid()
        except (
            KeyError,
            ValueError,
            TypeError,
            AttributeError,
            OSError,
            zlib.error,
            RecursionError,
        ):
            raise invalid() from None
        with self._cache_lock:
            self._cache[edition] = mapping
            while len(self._cache) > 3:
                self._cache.popitem(last=False)
        return mapping

    def resolve(self, source: PaperSource) -> dict:
        if source.snapshot != self.settings.snapshot:
            raise ServiceError(
                "SNAPSHOT_MISMATCH", "Choose a matching catalog or an authorized local file.", 409
            )
        if not self.enabled:
            raise ServiceError(
                "PAPER_SOURCE_DISABLED", "This server has no active publication sources.", 503
            )
        paper = self.publication(source.paper_id)
        if not paper.get("pdf_url"):
            raise ServiceError("PAPER_SOURCE_UNAVAILABLE", "No approved PDF is available.", 422)
        validate_download_url(paper["pdf_url"], self.settings.paper_pdf_hosts)
        return paper

    def publication(self, paper_id: str) -> dict:
        slug, year, _ = paper_id.split("-", 2)
        paper = self._shard(slug + "/" + year).get(paper_id)
        if not paper:
            raise ServiceError("PAPER_NOT_FOUND", "Paper not found in this snapshot.", 404)
        if paper["status"] not in ("published", "accepted"):
            raise ServiceError("PAPER_SOURCE_UNAVAILABLE", "No approved PDF is available.", 422)
        return paper

    async def download(self, paper: dict, destination: Path) -> tuple[str, int]:
        url = paper["pdf_url"]
        hosts = self.settings.paper_pdf_hosts
        # These are the two official proceedings hosts for a single NeurIPS
        # file identifier. Never derive a substitute from a title or preprint.
        mirror = None
        if (
            paper.get("id", "").startswith("neurips-")
            and "papers.nips.cc" in hosts
            and re.fullmatch(
                r"https://proceedings\.neurips\.cc/(?:paper_files/paper|paper)/"
                r"\d{4}/file/[a-f0-9]{32}-Paper(?:-[A-Za-z_]+)?\.pdf",
                url,
            )
        ):
            mirror = url.replace("proceedings.neurips.cc", "papers.nips.cc", 1)
        transport = self._transport or PinnedTransport(hosts=hosts)
        async with httpx.AsyncClient(
            transport=transport,
            timeout=httpx.Timeout(20, connect=5),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            # Restart an interrupted GET from the pinned locator, never from an
            # arbitrary redirect or partial file. Access challenges are final.
            for attempt in range(1, 4):
                try:
                    return await self._fetch(client, url, destination)
                except httpx.TimeoutException:
                    error = _source_error("PUBLISHER_TIMEOUT")
                except (httpx.HTTPError, httpx.InvalidURL):
                    error = _source_error("PUBLISHER_INTERRUPTED")
                except ServiceError as exc:
                    if exc.code == "EGRESS_DENIED":
                        exc = _source_error("PUBLISHER_EGRESS_DENIED")
                    error = exc
                except OSError:
                    raise _source_error("INSUFFICIENT_DISK_SPACE") from None
                details = error.details or {}
                retry_after = details.pop("retry_after", None)
                error.details = {**details, "attempts": attempt}
                if (
                    mirror
                    and error.code
                    in {
                        "PUBLISHER_NOT_FOUND",
                        "PUBLISHER_TIMEOUT",
                        "PUBLISHER_UNAVAILABLE",
                        "PUBLISHER_INTERRUPTED",
                    }
                    and attempt < 3
                ):
                    url, mirror = mirror, None
                    continue
                if error.code not in {
                    "PUBLISHER_TIMEOUT",
                    "PUBLISHER_INTERRUPTED",
                    "PUBLISHER_RATE_LIMITED",
                    "PUBLISHER_UNAVAILABLE",
                } or not await backoff(attempt, retry_after):
                    raise error from None
        raise _source_error("PUBLISHER_UNAVAILABLE")

    async def _fetch(
        self, client: httpx.AsyncClient, url: str, destination: Path
    ) -> tuple[str, int]:
        seen: set[str] = set()
        for _ in range(5):
            validate_download_url(url, self.settings.paper_pdf_hosts)
            if url in seen:
                raise _source_error("PUBLISHER_REDIRECT_BLOCKED")
            seen.add(url)
            client.cookies.clear()
            async with client.stream(
                "GET",
                url,
                headers={
                    "Accept": "application/pdf, application/octet-stream;q=0.9",
                    "Accept-Encoding": "identity",
                },
            ) as response:
                status = response.status_code
                if status in (301, 302, 303, 307, 308):
                    try:
                        url = urljoin(url, response.headers["location"])
                        validate_download_url(url, self.settings.paper_pdf_hosts)
                        # Never submit a form, follow a login flow or attach browser credentials.
                        if urlsplit(url).path.rstrip("/").lower() in (
                            "/challenge",
                            "/login",
                            "/signin",
                        ):
                            raise _source_error("PUBLISHER_ACCESS_REQUIRED", status)
                    except (KeyError, ValueError):
                        raise _source_error("PUBLISHER_REDIRECT_BLOCKED", status) from None
                    except ServiceError as exc:
                        if exc.code == "PUBLISHER_ACCESS_REQUIRED":
                            raise
                        raise _source_error("PUBLISHER_REDIRECT_BLOCKED", status) from None
                    continue
                if status in (401, 403, 451):
                    raise _source_error("PUBLISHER_ACCESS_REQUIRED", status)
                if status in (404, 410):
                    raise _source_error("PUBLISHER_NOT_FOUND", status)
                if status in (408, 425, 429, 500, 502, 503, 504):
                    code = "PUBLISHER_RATE_LIMITED" if status == 429 else "PUBLISHER_UNAVAILABLE"
                    raise _source_error(code, status, response.headers.get("retry-after"))
                if status != 200:
                    raise _source_error("PAPER_SOURCE_UNAVAILABLE", status)
                # PMLR regularly supplies application/octet-stream via its official
                # repository. Inspect the bytes, then parse inside Bubblewrap.
                mime = response.headers.get("content-type", "").split(";")[0].strip().lower()
                if (
                    mime in {"text/html", "application/json", "application/xhtml+xml"}
                    or response.headers.get("content-encoding", "identity").lower() != "identity"
                ):
                    raise _source_error("PUBLISHER_NOT_PDF", status)
                return await _save_pdf(response, destination, self.settings.max_pdf_bytes)
        raise _source_error("PUBLISHER_REDIRECT_BLOCKED")


def _source_error(code: str, status: int | None = None, retry_after: str | None = None):
    return ServiceError(
        code, *SAFE_ERRORS[code], details={"http_status": status, "retry_after": retry_after}
    )


async def _save_pdf(response: httpx.Response, destination: Path, cap: int) -> tuple[str, int]:
    expected = response.headers.get("content-length")
    if expected is not None:
        if not expected.isascii() or not expected.isdecimal() or len(expected) > 20:
            raise _source_error("PUBLISHER_INTERRUPTED")
        if int(expected) > cap:
            raise _source_error("PDF_TOO_LARGE")
    size = 0
    sha = hashlib.sha256()
    stream = destination.open("xb")
    try:
        with stream:
            async for chunk in response.aiter_bytes(65536):
                if size == 0 and not chunk.startswith(b"%PDF-"):
                    raise _source_error("PUBLISHER_NOT_PDF", 200)
                size += len(chunk)
                if size > cap:
                    raise _source_error("PDF_TOO_LARGE")
                sha.update(chunk)
                stream.write(chunk)
        if not size or (expected is not None and size != int(expected)):
            raise _source_error("PUBLISHER_INTERRUPTED")
        return sha.hexdigest(), size
    except BaseException:
        destination.unlink(missing_ok=True)
        raise
