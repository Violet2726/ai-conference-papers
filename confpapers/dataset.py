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
import time
import urllib.request
from pathlib import Path
from typing import Iterable, Iterator, Optional, Union

REPOSITORY = "Violet2726/ai-conference-papers"

# Directory slug -> display name. The order is the canonical venue order.
VENUES = {"acl": "ACL", "aaai": "AAAI", "icml": "ICML", "neurips": "NeurIPS", "iclr": "ICLR"}

# Field order of every record in the JSONL files.
FIELDS = (
    "id", "venue", "year", "title", "authors", "abstract", "track", "topic",
    "presentation", "url", "pdf_url", "doi", "openreview_id",
)

PACKAGE_DIR = Path(__file__).resolve().parent
REPO_DIR = PACKAGE_DIR.parent

VenueArg = Union[str, Iterable[str], None]
YearArg = Union[int, str, Iterable[Union[int, str]], None]


def venue_slug(name: str) -> str:
    """Map ``"NeurIPS"``, ``"neurips"`` or ``"NEURIPS"`` to the directory slug."""
    slug = str(name).strip().lower()
    if slug not in VENUES:
        raise ValueError(f"unknown venue {name!r}; choose from {', '.join(VENUES.values())}")
    return slug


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


def _download(url: str, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": "confpapers"})
    with urllib.request.urlopen(request, timeout=120) as response:
        data = response.read()
    temp = target.with_name(target.name + ".part")
    temp.write_bytes(data)
    temp.replace(target)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _remote_dir() -> Path:
    return cache_dir() / "remote" / hashlib.sha256(remote_base().encode()).hexdigest()[:12]


def manifest() -> dict:
    """Return ``data/manifest.json`` (downloaded and cached for a day when no checkout exists)."""
    local = local_data_dir()
    if local is not None:
        path = local / "manifest.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"files": []}
    path = _remote_dir() / "manifest.json"
    if not path.is_file() or time.time() - path.stat().st_mtime > 86400:
        _download(f"{remote_base()}/manifest.json", path)
    return json.loads(path.read_text(encoding="utf-8"))


def data_files(venue: VenueArg = None, year: YearArg = None) -> list[Path]:
    """Paths of the JSONL files matching the filters, in venue/year order."""
    venues = parse_venues(venue)
    years = parse_years(year)
    order = list(VENUES)

    def wanted(slug: str, yr: int) -> bool:
        return slug in VENUES and (venues is None or slug in venues) and (years is None or yr in years)

    local = local_data_dir()
    if local is not None:
        found = []
        for path in (local / "papers").glob("*/*.jsonl"):
            if path.stem.isdigit() and wanted(path.parent.name, int(path.stem)):
                found.append((order.index(path.parent.name), int(path.stem), path))
        return [path for _, _, path in sorted(found)]

    root = _remote_dir()
    selected = []
    for entry in manifest().get("files", []):
        slug, name = entry["path"].split("/")[-2:]
        if not wanted(slug, int(Path(name).stem)):
            continue
        path = root / entry["path"]
        if not path.is_file() or _sha256(path) != entry.get("sha256"):
            _download(f"{remote_base()}/{entry['path']}", path)
        selected.append((order.index(slug), int(Path(name).stem), path))
    return [path for _, _, path in sorted(selected)]


def iter_papers(venue: VenueArg = None, year: YearArg = None) -> Iterator[dict]:
    """Yield paper records (dicts) for the given venue(s) and year(s)."""
    for path in data_files(venue, year):
        with path.open(encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    yield json.loads(line)


def load(venue: VenueArg = None, year: YearArg = None) -> list[dict]:
    """Load paper records into a list, e.g. ``load("ICLR", 2025)`` or ``load(["ACL", "ICML"], "2024-2026")``."""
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
