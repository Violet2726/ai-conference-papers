"""Build ``data/`` from the official sources: fetch -> parse -> check -> write -> manifest."""
from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Callable

from .. import schema, stats
from ..dataset import (
    DEFAULT_YEARS, REPO_DIR, VENUES, VenueArg, YearArg, cache_dir, has_edition, parse_venues, parse_years,
)
from . import aaai, acl, acm, cvf, virtual
from .http import Fetcher


class BuildError(RuntimeError):
    pass


def _collect(slug: str, years: list[int], fetcher: Fetcher, log) -> dict[int, tuple[list[dict], list[str]]]:
    if slug == "acl":
        return acl.collect(years, fetcher, log)
    if slug == "aaai":
        return aaai.collect(years, fetcher, log)
    if slug in ("cvpr", "iccv"):
        return cvf.collect(slug, years, fetcher, log)
    if slug in ("kdd", "acmmm", "www", "sigir"):
        return acm.collect(slug, years, fetcher, log)
    return virtual.collect(slug, years, fetcher, log)


def check(records: list[dict], slug: str, year: int) -> list[str]:
    """Schema errors and repeated paper identifiers for one venue-year."""
    problems = []
    seen = {}
    for record in records:
        errors = schema.check_record(record, slug, year)
        if errors:
            pid = record.get("id") if isinstance(record, dict) else None
            problems.extend(f"{pid}: {error}" for error in errors)
        elif duplicate := schema.duplicate_identity(record, seen):
            problems.append(duplicate)
    return problems


def write_jsonl(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", newline="\n", dir=path.parent, suffix=".tmp", delete=False
    ) as fh:
        temp = Path(fh.name)
        try:
            for record in sorted(records, key=schema.sort_key):
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
            fh.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def build(
    venues: VenueArg = None,
    years: YearArg = None,
    *,
    data_root: Path = REPO_DIR / "data",
    refresh: bool = False,
    offline: bool = False,
    log: Callable[[str], None] = print,
) -> dict:
    """Rebuild the selected venue-years and refresh the manifest and README tables.

    Nothing is written for a venue-year whose records fail the schema checks.
    """
    if refresh and offline:
        raise ValueError("--refresh and --offline cannot be combined")
    slugs = parse_venues(venues) or list(VENUES)
    selected_years = parse_years(years) or DEFAULT_YEARS
    fetcher = Fetcher(cache_dir() / "raw", refresh=refresh, offline=offline, log=log)
    provenance: dict[str, dict] = {}
    failures: list[str] = []

    def fail(message: str) -> None:
        failures.append(message)
        log(f"!! {message}")

    for slug in slugs:
        venue = VENUES[slug]
        editions = []
        for year in selected_years:
            if has_edition(slug, year):
                editions.append(year)
            else:
                log(f"== {venue} {year}: no edition scheduled")
        # The AAAI editions share one OAI-PMH harvest.
        groups = [editions] if slug == "aaai" else [[year] for year in editions]
        for group in groups:
            label = f"{venue} " + ", ".join(map(str, group))
            log(f"== {label}")
            try:
                results = _collect(slug, group, fetcher, log)
            except Exception as error:  # keep building independent editions
                fail(f"{label}: {error}")
                continue
            for year in group:
                records, sources = results.get(year, ([], []))
                if not records:
                    fail(f"{venue} {year}: no records")
                    continue
                problems = check(records, slug, year)
                if problems:
                    fail(f"{venue} {year}: {len(problems)} validation error(s), e.g. {problems[:3]}")
                    continue
                sources = list(dict.fromkeys(sources))
                if not all(isinstance(url, str) and schema.HTTPS_URL.fullmatch(url) for url in sources):
                    fail(f"{venue} {year}: invalid source URL")
                    continue
                retrieved = fetcher.retrieved(sources)
                if not retrieved:
                    fail(f"{venue} {year}: missing source provenance")
                    continue
                rel = f"papers/{slug}/{year}.jsonl"
                write_jsonl(data_root / rel, records)
                provenance[rel] = {"retrieved": retrieved, "sources": sources}
    if not provenance:
        if failures:
            raise BuildError("; ".join(failures))
        return stats.load_manifest(data_root) or stats.compute_manifest(data_root)
    manifest = stats.compute_manifest(data_root, stats.load_manifest(data_root), provenance)
    stats.write_manifest(data_root, manifest)
    if data_root.resolve() == (REPO_DIR / "data").resolve():
        stats.update_readmes(manifest)
    log(f"== wrote {len(provenance)} files; dataset now has {manifest['totals']['papers']:,} papers")
    if failures:
        raise BuildError("; ".join(failures))
    return manifest
