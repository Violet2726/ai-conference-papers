"""Integrity checks for the data directory (run in CI on every push)."""
from __future__ import annotations

import collections
import json
from pathlib import Path
from typing import Optional

from . import schema, stats
from .dataset import VENUES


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


def validate(data_root: Path, *, max_errors: int = 50) -> Report:
    """Check every data file and the manifest; never raises on bad data."""
    report = Report()
    papers_dir = data_root / "papers"
    if not papers_dir.is_dir():
        report.error(f"{papers_dir} does not exist")
        return report
    seen_ids: dict[str, str] = {}
    for path in sorted(papers_dir.rglob("*")):
        if path.is_dir():
            if path.parent != papers_dir or path.name not in VENUES:
                report.error(f"unexpected directory {path.relative_to(data_root)}")
            continue
        rel = path.relative_to(data_root).as_posix()
        if path.suffix != ".jsonl" or path.parent.name not in VENUES or not path.stem.isdigit():
            report.error(f"unexpected file {rel}")
            continue
        report.files += 1
        slug, year = path.parent.name, int(path.stem)
        raw = path.read_bytes()
        if b"\r\n" in raw:
            report.error(f"{rel}: CRLF line endings (expected LF)")
        if raw and not raw.endswith(b"\n"):
            report.error(f"{rel}: missing final newline")
        previous_key = None
        titles = collections.Counter()
        for number, line in enumerate(raw.decode("utf-8").split("\n")[:-1], 1):
            where = f"{rel}:{number}"
            try:
                record = json.loads(line)
            except ValueError as error:
                report.error(f"{where}: invalid JSON ({error})")
                continue
            report.papers += 1
            for problem in schema.check_record(record, slug, year):
                report.error(f"{where}: {problem}")
            if not isinstance(record, dict) or "id" not in record:
                continue
            pid = record["id"]
            if pid in seen_ids:
                report.error(f"{where}: duplicate id {pid} (also in {seen_ids[pid]})")
            seen_ids[pid] = where
            if isinstance(record.get("title"), str):
                key = schema.sort_key(record)
                if previous_key is not None and key < previous_key:
                    report.error(f"{where}: records are not sorted by (title, id)")
                previous_key = key
                titles[record["title"].casefold()] += 1
            if len(report.errors) >= max_errors:
                report.error("too many errors; stopping")
                return report
        for title, count in titles.items():
            if count > 1:
                report.warnings.append(f"{rel}: {count} records share the title {title!r}")

    manifest = stats.load_manifest(data_root)
    if manifest is None:
        report.error("data/manifest.json is missing (run `python -m confpapers build --offline` or `stats --write`)")
        return report
    expected = stats.compute_manifest(data_root, previous=manifest)
    listed = {entry["path"]: entry for entry in manifest.get("files", [])}
    for entry in expected["files"]:
        current = listed.pop(entry["path"], None)
        if current is None:
            report.error(f"manifest does not list {entry['path']}")
            continue
        for key in ("papers", "bytes", "sha256", "tracks", "coverage"):
            if current.get(key) != entry[key]:
                report.error(f"manifest is stale for {entry['path']} ({key}); run `python -m confpapers stats --write`")
                break
    for path in listed:
        report.error(f"manifest lists missing file {path}")
    if manifest.get("totals") != expected["totals"]:
        report.error("manifest totals are stale; run `python -m confpapers stats --write`")
    return report


def summary(report: Report, out=None) -> str:
    lines = [f"checked {report.files} files, {report.papers:,} records"]
    lines += [f"warning: {w}" for w in report.warnings[:20]]
    if len(report.warnings) > 20:
        lines.append(f"... {len(report.warnings) - 20} more warnings")
    lines += [f"error: {e}" for e in report.errors]
    lines.append("OK" if report.ok else f"FAILED with {len(report.errors)} error(s)")
    return "\n".join(lines)


def main(data_root: Optional[Path] = None) -> int:
    from .dataset import local_data_dir

    root = data_root or local_data_dir()
    if root is None:
        print("no local data directory found")
        return 1
    report = validate(root)
    print(summary(report))
    return 0 if report.ok else 1
