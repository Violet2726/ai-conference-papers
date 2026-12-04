"""Integrity checks for the data directory (run in CI on every push)."""
from __future__ import annotations

from collections import Counter
from datetime import date
import json
from pathlib import Path
from typing import Optional

from . import schema, stats
from .dataset import DEFAULT_YEARS, VENUES, has_edition


class Report:
    def __init__(self) -> None:
        self.errors: list[str] = []
        self.warnings: list[str] = []
        self.papers = 0
        self.files = 0

    def error(self, message: str) -> None:
        self.errors.append(message)

    @property
    def ok(self) -> bool:
        return not self.errors


def validate(data_root: Path, *, complete: bool = False, max_errors: int = 50) -> Report:
    """Check the data and manifest. With complete=True require every scheduled edition."""
    report = Report()
    papers_dir = data_root / "papers"
    if not papers_dir.is_dir():
        report.error(f"{papers_dir} does not exist")
        return report
    editions = set()
    for path in sorted(papers_dir.rglob("*")):
        if path.is_dir():
            if path.parent != papers_dir or path.name not in VENUES:
                report.error(f"unexpected directory {path.relative_to(data_root)}")
            continue
        rel = path.relative_to(data_root).as_posix()
        if path.suffix != ".jsonl" or path.parent.parent != papers_dir or path.parent.name not in VENUES or not (
            len(path.stem) == 4 and path.stem.isascii() and path.stem.isdigit()
        ):
            report.error(f"unexpected file {rel}")
            continue
        report.files += 1
        slug, year = path.parent.name, int(path.stem)
        editions.add((slug, year))
        if not has_edition(slug, year):
            report.error(f"{rel}: {VENUES[slug]} has no {year} edition")
        try:
            raw = path.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError) as error:
            report.error(f"{rel}: {error}")
            continue
        if "\r" in raw:
            report.error(f"{rel}: carriage return in file (expected LF)")
        if not raw:
            report.error(f"{rel}: empty shard")
            continue
        if not raw.endswith("\n"):
            report.error(f"{rel}: missing final newline")
        previous_key = None
        titles = Counter()
        seen = {}
        for number, line in enumerate(raw.removesuffix("\n").split("\n"), 1):
            if len(report.errors) >= max_errors:
                report.error("too many errors; stopping")
                return report
            where = f"{rel}:{number}"
            try:
                record = json.loads(line)
            except ValueError as error:
                report.error(f"{where}: invalid JSON ({error})")
                continue
            report.papers += 1
            problems = schema.check_record(record, slug, year)
            if problems:
                for problem in problems:
                    report.error(f"{where}: {problem}")
                continue
            if duplicate := schema.duplicate_identity(record, seen):
                report.error(f"{where}: {duplicate}")
            key = schema.sort_key(record)
            if previous_key is not None and key < previous_key:
                report.error(f"{where}: records are not sorted by (title, id)")
            previous_key = key
            titles[key[0]] += 1
        for title, count in titles.items():
            if count > 1:
                report.warnings.append(f"{rel}: {count} records share the title {title!r}")

    if complete:
        for slug, venue in VENUES.items():
            for year in DEFAULT_YEARS:
                if has_edition(slug, year) and (slug, year) not in editions:
                    report.error(f"missing scheduled edition: {venue} {year}")
    if not report.files:
        report.error("no paper shards found")
    if report.errors:
        return report

    try:
        manifest = stats.load_manifest(data_root)
    except (ValueError, OSError) as error:
        report.error(f"invalid data/manifest.json ({error})")
        return report
    if not isinstance(manifest, dict) or not isinstance(manifest.get("files"), list):
        report.error("missing or invalid data/manifest.json (run `python -m confpapers stats --write`)")
        return report
    listed = {}
    for entry in manifest["files"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            report.error("invalid file entry in manifest")
            continue
        path = entry["path"]
        if path in listed:
            report.error(f"manifest lists {path} more than once")
        listed[path] = entry
        sources = entry.get("sources")
        retrieved = entry.get("retrieved")
        if not isinstance(sources, list) or any(not isinstance(url, str) or not schema.HTTPS_URL.fullmatch(url) for url in sources):
            report.error(f"{path}: invalid source URLs in manifest")
        elif complete and (not sources or retrieved is None):
            report.error(f"{path}: missing source URLs or retrieval date")
        if retrieved is not None:
            try:
                if date.fromisoformat(retrieved).isoformat() != retrieved:
                    raise ValueError(retrieved)
            except (TypeError, ValueError):
                report.error(f"{path}: invalid retrieval date {retrieved!r}")
    if report.errors:
        return report
    expected = stats.compute_manifest(data_root, previous=manifest)
    for key in ("name", "description", "schema", "venues", "years", "totals"):
        if manifest.get(key) != expected[key]:
            report.error(f"manifest {key} is stale; run `python -m confpapers stats --write`")
    for entry in expected["files"]:
        current = listed.pop(entry["path"], None)
        if current is None:
            report.error(f"manifest does not list {entry['path']}")
            continue
        for key in ("venue", "year", "papers", "bytes", "sha256", "tracks", "coverage"):
            if current.get(key) != entry[key]:
                report.error(f"manifest is stale for {entry['path']} ({key}); run `python -m confpapers stats --write`")
                break
    for path in listed:
        report.error(f"manifest lists missing file {path}")
    return report


def summary(report: Report, out=None) -> str:
    lines = [f"checked {report.files} files, {report.papers:,} records"]
    lines += [f"warning: {w}" for w in report.warnings[:20]]
    if len(report.warnings) > 20:
        lines.append(f"... {len(report.warnings) - 20} more warnings")
    lines += [f"error: {e}" for e in report.errors]
    lines.append("OK" if report.ok else f"FAILED with {len(report.errors)} error(s)")
    return "\n".join(lines)


def main(data_root: Optional[Path] = None, *, complete: bool = False) -> int:
    from .dataset import local_data_dir

    root = data_root or local_data_dir()
    if root is None:
        print("no local data directory found")
        return 1
    report = validate(root, complete=complete)
    print(summary(report))
    return 0 if report.ok else 1
