"""Private acquisition inputs. Only the release compiler may publish derived data."""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path

REPOSITORY = "Violet2726/ai-conference-papers"

# Directory slug -> display name. The order is the canonical venue order.
VENUES = {
    "neurips": "NeurIPS",
    "icml": "ICML",
    "iclr": "ICLR",
    "cvpr": "CVPR",
    "iccv": "ICCV",
    "acl": "ACL",
    "aaai": "AAAI",
    "kdd": "KDD",
    "acmmm": "ACM MM",
    "www": "WWW",
    "sigir": "SIGIR",
}
DEFAULT_YEARS = (2023, 2024, 2025, 2026)

# Field order of every record in the JSONL files.
FIELDS = (
    "id",
    "venue",
    "year",
    "title",
    "authors",
    "abstract",
    "track",
    "topic",
    "presentation",
    "url",
    "pdf_url",
    "doi",
    "openreview_id",
)

REPO_DIR = Path(__file__).resolve().parents[2]
EDITIONS = json.loads((REPO_DIR / "paperdata/sources/editions.json").read_bytes())
VOLUMES = json.loads((REPO_DIR / "paperdata/sources/volumes.json").read_bytes())

VenueArg = str | Iterable[str] | None
YearArg = int | str | Iterable[int | str] | None


def catalog_definitions() -> dict:
    definitions = {
        p.name: json.loads(p.read_bytes())
        for p in sorted((REPO_DIR / "contracts/catalog").glob("*.json"))
    }
    if not definitions:
        raise ValueError("no contracts found")
    return definitions


def venue_slug(name: str) -> str:
    """Map a case-insensitive venue name (including "ACM MM") to its directory slug."""
    slug = "".join(str(name).casefold().split())
    if slug not in VENUES:
        raise ValueError(f"unknown venue {name!r}; choose from {', '.join(VENUES.values())}")
    return slug


def has_edition(slug: str, year: int) -> bool:
    return f"{slug}/{year}" in EDITIONS


def parse_venues(value: VenueArg) -> list[str] | None:
    """Normalise a venue filter (name, comma list or iterable) to sorted slugs."""
    if value is None:
        return None
    items = [value] if isinstance(value, str) else list(value)
    slugs = {venue_slug(part) for item in items for part in str(item).split(",") if part.strip()}
    order = list(VENUES)
    return sorted(slugs, key=order.index) or None


def parse_years(value: YearArg) -> list[int] | None:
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
    return REPO_DIR / ".cache"
