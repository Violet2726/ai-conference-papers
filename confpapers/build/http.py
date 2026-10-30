"""Cached, resumable HTTP downloads for the build pipeline (standard library only)."""
from __future__ import annotations

import datetime as dt
import gzip
import http.client
import json
import time
import urllib.error
import urllib.request
import zlib
from pathlib import Path
from typing import Callable, Optional
from xml.etree import ElementTree as ET

from ..dataset import REPOSITORY

USER_AGENT = f"confpapers/2026 (+https://github.com/{REPOSITORY}; research metadata catalog)"
PERMANENT_HTTP_ERRORS = (400, 401, 403, 404, 410)


class FetchError(RuntimeError):
    """A source could not be downloaded or did not validate."""


def looks_complete(data: bytes, kind: str) -> bool:
    """Cheap structural check that a payload was not truncated."""
    try:
        if kind == "json":
            json.loads(data)
        elif kind == "xml":
            ET.fromstring(data)
        elif kind == "html":
            return b"</html>" in data[-4096:].lower()
        elif kind == "bib":
            return data.rstrip().endswith(b"}")
        return bool(data)
    except (ValueError, ET.ParseError):
        return False


class Fetcher:
    """Downloads sources into ``cache_root`` and reuses them on later runs.

    ``refresh`` re-downloads everything; ``offline`` never touches the network.
    """

    def __init__(self, cache_root: Path, *, refresh: bool = False, offline: bool = False,
                 retries: int = 8, timeout: int = 120, log: Callable[[str], None] = print) -> None:
        self.root = Path(cache_root)
        self.refresh = refresh
        self.offline = offline
        self.retries = retries
        self.timeout = timeout
        self.log = log
        self.used: dict[str, Path] = {}

    def path(self, name: str) -> Path:
        return self.root / name

    def fetch(self, url: str, name: str, kind: str, *, delay: float = 0.0, cache: bool = True,
              retries: Optional[int] = None) -> bytes:
        """Return the payload of ``url``, cached at ``<cache_root>/<name>``."""
        path = self.path(name)
        if cache and path.is_file() and not self.refresh:
            data = path.read_bytes()
            if looks_complete(data, kind):
                self.used[url] = path
                return data
        if self.offline:
            raise FetchError(f"{url}: not in cache ({path}) and --offline is set")
        if delay:
            time.sleep(delay)
        last = "unknown error"
        for attempt in range(5):
            if attempt:
                time.sleep(min(5.0 * 2 ** (attempt - 1), 60.0))  # 5, 10, 20, 40 s
            data = self._download(url, retries or self.retries)
            if data[:2] == b"\x1f\x8b":
                try:
                    data = gzip.decompress(data)
                except (OSError, EOFError, zlib.error) as error:
                    last = f"bad gzip body: {error}"
                    continue
            if looks_complete(data, kind):
                path.parent.mkdir(parents=True, exist_ok=True)
                temp = path.with_name(path.name + ".part")
                temp.write_bytes(data)
                temp.replace(path)
                self.used[url] = path
                self.log(f"  downloaded {url} ({len(data):,} bytes)")
                return data
            last = f"payload is not complete {kind} ({len(data):,} bytes)"
            self.log(f"  retrying {url}: {last}")
        raise FetchError(f"{url}: {last}")

    def _download(self, url: str, retries: int) -> bytes:
        """GET with retries; resumes truncated transfers with HTTP Range requests."""
        data = b""
        total: Optional[int] = None
        last = "no attempt made"
        for attempt in range(retries):
            if attempt:
                time.sleep(min(2.0 * attempt, 30.0))
            headers = {"User-Agent": USER_AGENT, "Accept-Encoding": "identity"}
            if data:
                headers["Range"] = f"bytes={len(data)}-"
            try:
                request = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    if data and response.status != 206:
                        data = b""  # server ignored the Range header: start over
                    content_range = response.headers.get("Content-Range", "")
                    length = response.headers.get("Content-Length")
                    if "/" in content_range and not content_range.endswith("/*"):
                        total = int(content_range.rsplit("/", 1)[1])
                    elif length is not None:
                        total = len(data) + int(length)
                    else:
                        total = None
                    try:
                        chunk = response.read()
                    except http.client.IncompleteRead as error:
                        if total is None:  # chunked response cut short: cannot resume, start over
                            data = b""
                            last = f"truncated chunked response ({len(error.partial):,} bytes)"
                            continue
                        chunk = error.partial
                data += chunk
                if total is None or len(data) >= total:
                    return data
                last = f"incomplete transfer {len(data):,}/{total:,} bytes"
            except urllib.error.HTTPError as error:
                last = f"HTTP {error.code}"
                if error.code in PERMANENT_HTTP_ERRORS:
                    break
                if error.code == 416:
                    data = b""
            except (OSError, http.client.HTTPException) as error:
                last = f"{type(error).__name__}: {error}"
        raise FetchError(f"{url}: {last}")

    def retrieved(self, urls) -> Optional[str]:
        """Date (YYYY-MM-DD) of the newest cached copy among ``urls``."""
        times = [self.used[u].stat().st_mtime for u in urls if u in self.used and self.used[u].is_file()]
        if not times:
            return None
        return dt.datetime.fromtimestamp(max(times), tz=dt.timezone.utc).date().isoformat()
