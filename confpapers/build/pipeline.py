"""Build ``data/`` from the official sources: fetch -> parse -> check -> write -> manifest."""
from __future__ import annotations

import collections
import json
from pathlib import Path
from typing import Callable, Optional

from .. import schema, stats
from ..dataset import REPO_DIR, VENUES, cache_dir
from . import aaai, acl, virtual
from .http import Fetcher

DEFAULT_YEARS = list(range(2023, 2027))


class BuildError(RuntimeError):
    pass


def _collect(slug: str, years: list[int], fetcher: Fetcher, log) -> dict:
    if slug == "acl":
        return acl.collect(years, fetcher, log)
    if slug == "aaai":
        return aaai.collect(years, fetcher, log)
    return virtual.collect(slug, years, fetcher, log)


def check(records: list[dict], slug: str, year: int) -> list[str]:
    """Schema errors plus duplicate ids for one venue-year."""
    problems = []
    for record in records:
        problems += [f"{record.get('id')}: {p}" for p in schema.check_record(record, slug, year)]
    duplicates = [pid for pid, n in collections.Counter(r["id"] for r in records).items() if n > 1]
    problems += [f"duplicate id {pid}" for pid in duplicates]
    return problems


def write_jsonl(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    with temp.open("w", encoding="utf-8", newline="\n") as fh:
        for record in sorted(records, key=schema.sort_key):
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    temp.replace(path)


def build(
    venues: Optional[list[str]] = None,
    years: Optional[list[int]] = None,
    *,
    data_root: Path = REPO_DIR / "data",
    refresh: bool = False,
    offline: bool = False,
    log: Callable[[str], None] = print,
) -> dict:
    """Rebuild the selected venue-years and refresh the manifest and README tables.

    Nothing is written for a venue-year whose records fail the schema checks.
    """
    venues = venues or list(VENUES)
    years = years or DEFAULT_YEARS
    fetcher = Fetcher(cache_dir() / "raw", refresh=refresh, offline=offline, log=log)
    provenance: dict[str, dict] = {}
    failures: list[str] = []
    for slug in venues:
        log(f"== {VENUES[slug]} {years[0]}-{years[-1]}")
        try:
            results = _collect(slug, years, fetcher, log)
        except Exception as error:  # keep building the other venues; report at the end
            failures.append(f"{VENUES[slug]}: {error}")
            log(f"!! {VENUES[slug]} failed: {error}")
            continue
        for year, (records, sources) in sorted(results.items()):
            problems = check(records, slug, year)
            if problems:
                failures.append(f"{VENUES[slug]} {year}: {len(problems)} invalid records, e.g. {problems[:3]}")
                continue
            if not records:
                failures.append(f"{VENUES[slug]} {year}: no records")
                continue
            path = data_root / "papers" / slug / f"{year}.jsonl"
            write_jsonl(path, records)
            provenance[f"papers/{slug}/{year}.jsonl"] = {"retrieved": fetcher.retrieved(sources), "sources": sources}
    manifest = stats.compute_manifest(data_root, stats.load_manifest(data_root), provenance)
    stats.write_manifest(data_root, manifest)
    stats.update_readmes(manifest)
    log(f"== wrote {len(provenance)} files; dataset now has {manifest['totals']['papers']:,} papers")
    if failures:
        raise BuildError("; ".join(failures))
    return manifest
