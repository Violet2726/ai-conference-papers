"""A local, manifest-pinned projection. No source URL is accepted from a browser."""

from __future__ import annotations

import hashlib
import json
import re
import zlib
from collections import OrderedDict
from pathlib import Path
from threading import Lock
from urllib.parse import urljoin

import httpx

from scisvc.config import Settings
from scisvc.errors import ServiceError
from scisvc.models import PaperSource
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
        slug, year, _ = source.paper_id.split("-", 2)
        paper = self._shard(slug + "/" + year).get(source.paper_id)
        if not paper:
            raise ServiceError("PAPER_NOT_FOUND", "Paper not found in this snapshot.", 404)
        if paper["status"] not in ("published", "accepted") or not paper.get("pdf_url"):
            raise ServiceError("PAPER_SOURCE_UNAVAILABLE", "No approved PDF is available.", 422)
        validate_download_url(paper["pdf_url"], self.settings.paper_pdf_hosts)
        return paper

    async def download(self, paper: dict, destination: Path) -> tuple[str, int]:
        url = paper["pdf_url"]
        hosts = self.settings.paper_pdf_hosts
        transport = self._transport or PinnedTransport(hosts=hosts)
        cap = self.settings.max_pdf_bytes
        created = complete = False
        try:
            async with httpx.AsyncClient(
                transport=transport,
                timeout=httpx.Timeout(20, connect=5),
                follow_redirects=False,
                trust_env=False,
            ) as client:
                for _ in range(4):
                    validate_download_url(url, hosts)
                    client.cookies.clear()
                    async with client.stream(
                        "GET", url, headers={"Accept": "application/pdf"}
                    ) as response:
                        if response.status_code in (
                            301,
                            302,
                            303,
                            307,
                            308,
                        ) and response.headers.get("location"):
                            url = urljoin(url, response.headers["location"])
                            continue
                        if (
                            response.status_code != 200
                            or response.headers.get("content-encoding", "identity").lower()
                            != "identity"
                        ):
                            break
                        expected = response.headers.get("content-length")
                        if expected is not None and (
                            not expected.isdecimal() or int(expected) > cap
                        ):
                            raise ServiceError(
                                "PDF_TOO_LARGE", "The PDF exceeds the upload limit.", 413
                            )
                        size = 0
                        sha = hashlib.sha256()
                        with destination.open("xb") as out:
                            created = True
                            async for chunk in response.aiter_bytes(65536):
                                if size == 0 and not chunk.startswith(b"%PDF-"):
                                    raise ServiceError(
                                        "INVALID_PDF", "Publisher did not return a PDF.", 422
                                    )
                                size += len(chunk)
                                if size > cap:
                                    raise ServiceError(
                                        "PDF_TOO_LARGE", "The PDF exceeds the upload limit.", 413
                                    )
                                sha.update(chunk)
                                out.write(chunk)
                        if not size or (expected and size != int(expected)):
                            break
                        complete = True
                        return sha.hexdigest(), size
        except (ValueError, httpx.HTTPError, OSError):
            pass
        finally:
            if created and not complete:
                destination.unlink(missing_ok=True)
        raise ServiceError("PAPER_SOURCE_UNAVAILABLE", "Could not obtain the approved PDF.", 502)
