"""Dataset layout, file discovery and record loading.

The canonical data lives in ``data/papers/<venue>/<year>.jsonl`` inside the
repository. When the package is used outside a checkout (for example after
``pip install git+https://github.com/...``), the files listed in
``data/manifest.json`` are downloaded from GitHub on first use and cached.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import threading
import time
import urllib.request
from pathlib import Path
from typing import Iterable, Iterator, Optional, Union

REPOSITORY = "Violet2726/ai-conference-papers"

# Directory slug -> display name. The order is the canonical venue order.
VENUES = {
    "neurips": "NeurIPS", "icml": "ICML", "iclr": "ICLR", "cvpr": "CVPR",
    "iccv": "ICCV", "acl": "ACL", "aaai": "AAAI", "kdd": "KDD",
    "acmmm": "ACM MM", "www": "WWW", "sigir": "SIGIR",
}
DEFAULT_YEARS = (2023, 2024, 2025, 2026)

# Field order of every record in the JSONL files.
FIELDS = (
    "id", "venue", "year", "title", "authors", "abstract", "track", "topic",
    "presentation", "url", "pdf_url", "doi", "openreview_id",
)

# Keep manifest selection and shard publication on one cache snapshot per process.
_REMOTE_READ_LOCK = threading.RLock()

PACKAGE_DIR = Path(__file__).resolve().parent
REPO_DIR = PACKAGE_DIR.parent

VenueArg = Union[str, Iterable[str], None]
YearArg = Union[int, str, Iterable[Union[int, str]], None]


def venue_slug(name: str) -> str:
    """Map a case-insensitive venue name (including "ACM MM") to its directory slug."""
    slug = "".join(str(name).casefold().split())
    if slug not in VENUES:
        raise ValueError(f"unknown venue {name!r}; choose from {', '.join(VENUES.values())}")
    return slug


def has_edition(slug: str, year: int) -> bool:
    """ICCV takes place in odd-numbered years. The other venues are annual."""
    return slug != "iccv" or year % 2 == 1


def parse_venues(value: VenueArg) -> Optional[list[str]]:
    """Normalise a venue filter (name, comma list or iterable) to sorted slugs."""
    if value is None:
        return None
    items = [value] if isinstance(value, str) else list(value)
    slugs = {venue_slug(part) for item in items for part in str(item).split(",") if part.strip()}
    order = list(VENUES)
    return sorted(slugs, key=order.index) or None


def parse_years(value: YearArg) -> Optional[list[int]]:
    """Normalise a year filter: ``2025``, ``"2024-2026"``, ``"2023,2025"`` or an iterable."""
    if value is None:
        return None
    items = [value] if isinstance(value, (int, str)) else list(value)
    years: set[int] = set()
    for item in items:
        if isinstance(item, int):
            years.add(item)
            continue
        for part in str(item).split(","):
            part = part.strip()
            if not part:
                continue
            if "-" in part:
                start, end = (int(x) for x in part.split("-", 1))
                years.update(range(min(start, end), max(start, end) + 1))
            else:
                years.add(int(part))
    return sorted(years) or None


def cache_dir() -> Path:
    """Directory for the search index and downloads (``CONFPAPERS_CACHE`` overrides)."""
    env = os.environ.get("CONFPAPERS_CACHE")
    if env:
        return Path(env)
    if (REPO_DIR / "data" / "papers").is_dir():
        return REPO_DIR / ".cache"
    return Path.home() / ".cache" / "confpapers"


def local_data_dir() -> Optional[Path]:
    """The data directory of a checkout, or ``CONFPAPERS_DATA`` if set."""
    env = os.environ.get("CONFPAPERS_DATA")
    if env:
        return Path(env)
    local = REPO_DIR / "data"
    return local if (local / "papers").is_dir() else None


def remote_base() -> str:
    """Base URL of the published ``data/`` directory (``CONFPAPERS_REMOTE`` / ``CONFPAPERS_REF``)."""
    base = os.environ.get("CONFPAPERS_REMOTE")
    if base:
        return base.rstrip("/")
    ref = os.environ.get("CONFPAPERS_REF", "main")
    return f"https://raw.githubusercontent.com/{REPOSITORY}/{ref}/data"


def _download(url: str, target: Path, sha256: Optional[str] = None) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": "confpapers"})
    with tempfile.NamedTemporaryFile(dir=target.parent, suffix=".part", delete=False) as out:
        temp = Path(out.name)
    try:
        with urllib.request.urlopen(request, timeout=120) as response, temp.open("wb") as out:
            for chunk in iter(lambda: response.read(1 << 20), b""):
                out.write(chunk)
        if sha256 is not None and _sha256(temp) != sha256:
            raise ValueError(f"SHA-256 mismatch for {url}")
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _manifest_snapshot_id(value: dict) -> str:
    content = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(content).hexdigest()


def _copy_verified(source: Path, target: Path, sha256: str) -> None:
    """Publish an existing verified cache entry under its immutable snapshot path."""
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, suffix=".part", delete=False) as handle:
        temp = Path(handle.name)
    try:
        with source.open("rb") as src, temp.open("wb") as dst:
            shutil.copyfileobj(src, dst)
        if _sha256(temp) != sha256:
            raise ValueError(f"SHA-256 mismatch for cached {source}")
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)


def _remote_dir() -> Path:
    return cache_dir() / "remote" / hashlib.sha256(remote_base().encode()).hexdigest()[:12]


def _valid_remote_manifest(value: object) -> bool:
    return isinstance(value, dict) and isinstance(value.get("files"), list) and all(
        isinstance(entry, dict) and isinstance(entry.get("path"), str) and isinstance(entry.get("sha256"), str)
        for entry in value["files"]
    )


def _immutable_remote_ref() -> bool:
    ref = os.environ.get("CONFPAPERS_REF", "main")
    return len(ref) == 40 and all(character in "0123456789abcdefABCDEF" for character in ref)


def manifest(refresh: bool = False) -> dict:
    """Return the local or cached remote data manifest."""
    local = local_data_dir()
    if local is not None:
        path = local / "manifest.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"files": []}
    path = _remote_dir() / "manifest.json"
    with _REMOTE_READ_LOCK:
        if refresh and _immutable_remote_ref():
            refresh = False
        if refresh or not path.is_file() or time.time() - path.stat().st_mtime > 86400:
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name + ".", suffix=".stage", delete=False) as handle:
                staged = Path(handle.name)
            staged.unlink()
            try:
                try:
                    _download(f"{remote_base()}/manifest.json", staged)
                    value = json.loads(staged.read_text(encoding="utf-8"))
                    if not _valid_remote_manifest(value):
                        raise ValueError("remote data manifest is incomplete")
                    staged.replace(path)
                except Exception:
                    # A failed refresh must not hide a previously verified,
                    # complete snapshot that can still satisfy an offline read.
                    if not path.is_file():
                        raise
                    value = json.loads(path.read_text(encoding="utf-8"))
                    if not _valid_remote_manifest(value):
                        raise ValueError("cached data manifest is incomplete")
                    return value
            finally:
                staged.unlink(missing_ok=True)
        value = json.loads(path.read_text(encoding="utf-8"))
        if not _valid_remote_manifest(value):
            raise ValueError("cached data manifest is incomplete")
        return value


def data_files(venue: VenueArg = None, year: YearArg = None) -> list[Path]:
    """Paths of the JSONL files matching the filters, in venue/year order."""
    venues = parse_venues(venue)
    years = parse_years(year)
    order = list(VENUES)

    def wanted(slug: str, yr: int) -> bool:
        return slug in VENUES and has_edition(slug, yr) and (
            venues is None or slug in venues
        ) and (years is None or yr in years)

    local = local_data_dir()
    if local is not None:
        found = []
        for path in (local / "papers").glob("*/*.jsonl"):
            if path.stem.isdigit() and wanted(path.parent.name, int(path.stem)):
                found.append((order.index(path.parent.name), int(path.stem), path))
        return [path for _, _, path in sorted(found)]

    with _REMOTE_READ_LOCK:
        root = _remote_dir()
        legacy_root = root
        attempts = 1 if _immutable_remote_ref() else 2
        for attempt in range(attempts):
            snapshot = manifest(refresh=attempt > 0)
            snapshot_root = root / "snapshots" / _manifest_snapshot_id(snapshot)
            selected = []
            try:
                for entry in snapshot["files"]:
                    slug, name = entry["path"].split("/")[-2:]
                    if not wanted(slug, int(Path(name).stem)):
                        continue
                    checksum = entry["sha256"]
                    path = snapshot_root / entry["path"]
                    if not path.is_file() or _sha256(path) != checksum:
                        legacy_path = legacy_root / entry["path"]
                        if legacy_path.is_file() and _sha256(legacy_path) == checksum:
                            _copy_verified(legacy_path, path, checksum)
                        else:
                            _download(f"{remote_base()}/{entry['path']}", path, checksum)
                    selected.append((order.index(slug), int(Path(name).stem), path))
            except ValueError as error:
                if attempt + 1 < attempts and "SHA-256 mismatch" in str(error):
                    continue
                if "SHA-256 mismatch" in str(error):
                    raise ValueError("upstream data changed while reading; refresh the manifest and retry") from error
                raise
            return [path for _, _, path in sorted(selected)]
        raise ValueError("upstream data changed while reading; refresh the manifest and retry")


def iter_papers(venue: VenueArg = None, year: YearArg = None) -> Iterator[dict]:
    """Yield paper records (dicts) for the given venue(s) and year(s)."""
    for path in data_files(venue, year):
        with path.open(encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    yield json.loads(line)


def load(venue: VenueArg = None, year: YearArg = None) -> list[dict]:
    """Load paper records into a list, e.g. ``load(["ACM MM", "CVPR"], "2024-2026")``."""
    return list(iter_papers(venue, year))


def get(paper_id: str) -> Optional[dict]:
    """Return a single record by its ``id`` (``acl-2024-long.1``, ``iclr-2025-<openreview id>`` ...)."""
    slug, _, rest = paper_id.partition("-")
    year = rest.split("-", 1)[0]
    if slug not in VENUES or not year.isdigit():
        return None
    for record in iter_papers(slug, int(year)):
        if record["id"] == paper_id:
            return record
    return None
