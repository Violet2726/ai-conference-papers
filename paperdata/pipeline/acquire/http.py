"""Cached, resumable HTTP downloads for the build pipeline (standard library only)."""

from __future__ import annotations

import datetime as dt
import email.utils
import gzip
import http.client
import io
import json
import threading
import time
import urllib.error
import urllib.request
import zlib
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

from ..dataset import REPO_DIR, REPOSITORY

USER_AGENT = f"confpapers/2026 (+https://github.com/{REPOSITORY}; research metadata catalog)"
PERMANENT_HTTP_ERRORS = (400, 401, 403, 404, 410)


HOSTS = set(json.loads((REPO_DIR / "paperdata/sources/hosts.json").read_bytes()))
MAX_BYTES = 96 * 1024**2


class FetchError(RuntimeError):
    """A source could not be downloaded or did not validate."""


class MissingResource(FetchError):
    """Only an explicit 404 or 410 means that a publisher resource is absent."""

    def __init__(self, host: str, status: int):
        super().__init__(f"{host}: HTTP {status}")
        self.status = status


def _host(url: str) -> str:
    target = urlsplit(url)
    if target.scheme != "https" or target.netloc not in HOSTS:
        raise FetchError("unregistered publisher host")
    return target.netloc


def _retry_delay(value: str) -> float:
    if value.isdigit():
        return float(value)
    try:
        return max(0.0, email.utils.parsedate_to_datetime(value).timestamp() - time.time())
    except (ValueError, TypeError, OverflowError):
        return 0.0


class _PolicyRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _host(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def looks_complete(data: bytes, kind: str) -> bool:
    """Cheap structural check that a payload was not truncated."""
    try:
        if kind == "json":
            json.loads(data)
        elif kind == "xml":
            ET.fromstring(data)
        elif kind == "pdf":
            return data[:1024].lstrip().startswith(b"%PDF-") and b"%%EOF" in data[-4096:]
        elif kind == "html":
            return b"</html>" in data[-4096:].lower()
        return bool(data)
    except (ValueError, ET.ParseError):
        return False


class Fetcher:
    """Downloads sources into ``cache_root`` and reuses them on later runs.

    ``refresh`` re-downloads everything; ``offline`` never touches the network.
    """

    def __init__(
        self,
        cache_root: Path,
        *,
        refresh: bool = False,
        offline: bool = False,
        retries: int = 8,
        timeout: int = 120,
        log: Callable[[str], None] = print,
    ) -> None:
        self.root = Path(cache_root)
        self.refresh = refresh
        self.offline = offline
        self.retries = retries
        self.timeout = timeout
        self.log = log
        self.used: dict[str, Path] = {}
        self._lock = threading.Lock()
        self._next: dict[str, float] = {}
        self._http = urllib.request.build_opener(_PolicyRedirect())

    def path(self, name: str) -> Path:
        path = self.root / name
        if not path.resolve().is_relative_to(self.root.resolve()):
            raise FetchError("invalid cache key")
        return path

    def fetch(
        self,
        url: str,
        name: str,
        kind: str,
        *,
        delay: float = 0.0,
        cache: bool = True,
        retries: int | None = None,
        quiet: bool = False,
    ) -> bytes:
        """Return the payload of ``url``, cached at ``<cache_root>/<name>``."""
        host = _host(url)
        path = self.path(name)
        if cache and path.is_file() and not self.refresh:
            data = path.read_bytes()
            if looks_complete(data, kind):
                self.used[url] = path
                return data
        if self.offline:
            raise FetchError(f"{host}: not in cache ({path}) and --offline is set")
        if delay:
            time.sleep(delay)
        last = "unknown error"
        for attempt in range(5):
            if attempt:
                time.sleep(min(5.0 * 2 ** (attempt - 1), 60.0))  # 5, 10, 20, 40 s
            data = self._download(url, retries or self.retries)
            if data[:2] == b"\x1f\x8b":
                try:
                    with gzip.GzipFile(fileobj=io.BytesIO(data)) as payload:
                        data = payload.read(MAX_BYTES + 1)
                    if len(data) > MAX_BYTES:
                        raise FetchError("publisher response exceeded decoded size limit")
                except (OSError, EOFError, zlib.error) as error:
                    last = f"bad gzip body: {error}"
                    continue
            if looks_complete(data, kind):
                path.parent.mkdir(parents=True, exist_ok=True)
                temp = path.with_name(path.name + ".part")
                temp.write_bytes(data)
                temp.replace(path)
                self.used[url] = path
                if not quiet:
                    self.log(f"  downloaded {host} ({len(data):,} bytes)")
                return data
            last = f"payload is not complete {kind} ({len(data):,} bytes)"
            self.log(f"  retrying {host}: {last}")
        raise FetchError(f"{_host(url)}: {last}")

    def _download(self, url: str, retries: int) -> bytes:
        """GET with retries; resumes truncated transfers with HTTP Range requests."""
        data = b""
        total: int | None = None
        last = "no attempt made"
        for attempt in range(retries):
            if attempt:
                time.sleep(min(2.0 * attempt, 30.0))
            headers = {"User-Agent": USER_AGENT, "Accept-Encoding": "identity"}
            if data:
                headers["Range"] = f"bytes={len(data)}-"
            try:
                request = urllib.request.Request(url, headers=headers)
                host = _host(url)
                with self._lock:
                    slot = max(time.monotonic(), self._next.get(host, 0.0))
                    self._next[host] = slot + 0.4
                time.sleep(max(0.0, slot - time.monotonic()))
                with self._http.open(request, timeout=self.timeout) as response:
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
                        if total is not None and total > MAX_BYTES:
                            raise FetchError("publisher response exceeds size limit")
                        chunk = response.read(MAX_BYTES - len(data) + 1)
                        if len(data) + len(chunk) > MAX_BYTES:
                            raise FetchError("publisher response exceeds size limit")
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
                if error.code in (404, 410):
                    raise MissingResource(host, error.code) from None
                if error.code in PERMANENT_HTTP_ERRORS:
                    break
                if error.code in (429, 503):
                    pause = _retry_delay(error.headers.get("Retry-After", ""))
                    if pause > 120:
                        raise FetchError("publisher requested deferral") from None
                    with self._lock:
                        self._next[host] = max(time.monotonic() + pause, self._next[host])
                if error.code == 416:
                    data = b""
            except (OSError, http.client.HTTPException) as error:
                last = f"{type(error).__name__}: {error}"
        raise FetchError(f"{_host(url)}: {last}")

    def available(self, url: str, name: str) -> bool:
        """Test a primary publication link. An outage is not proof of a missing page."""
        _host(url)
        status = self.path(name + ".status.json")
        if self.offline:
            if not status.is_file():
                raise FetchError("no local availability observation")
            evidence = json.loads(status.read_bytes())
            if evidence.get("url") != url or evidence.get("status") not in (200, 404, 410):
                raise FetchError("invalid availability observation")
            self.used[url] = status
            return evidence["status"] == 200
        try:
            self.fetch(url, name + ".html", "html", delay=0.5, cache=False)
            code = 200
        except MissingResource as absent:
            code = absent.status
        status.parent.mkdir(parents=True, exist_ok=True)
        temp = status.with_suffix(".tmp")
        temp.write_text(json.dumps(dict(url=url, status=code)), encoding="utf-8")
        temp.replace(status)
        self.used[url] = status
        return code == 200

    def retrieved(self, urls) -> str | None:
        """Date (YYYY-MM-DD) of the newest cached copy among ``urls``."""
        times = [
            self.used[u].stat().st_mtime for u in urls if u in self.used and self.used[u].is_file()
        ]
        if not times:
            return None
        return dt.datetime.fromtimestamp(max(times), tz=dt.UTC).date().isoformat()
