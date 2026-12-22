"""Manifest (per-file statistics, checksums, provenance) and README statistics tables."""

from __future__ import annotations

import collections
import datetime as dt
import hashlib
import json
import tempfile
from pathlib import Path

from .dataset import VENUES

COVERAGE_FIELDS = ("abstract", "topic", "presentation", "pdf_url", "doi", "openreview_id")
MANIFEST_NAME = "manifest.json"
DESCRIPTION = (
    f"Main-conference papers at {', '.join(VENUES.values())} (CCF-A), one paper per JSONL line."
)


def file_stats(path: Path) -> dict:
    """Counts and checksum of one data file."""
    data = path.read_bytes()
    records = [json.loads(line) for line in data.decode("utf-8").split("\n") if line.strip()]
    tracks = collections.Counter(r["track"] for r in records)
    return {
        "path": f"papers/{path.parent.name}/{path.name}",
        "venue": VENUES[path.parent.name],
        "year": int(path.stem),
        "papers": len(records),
        "tracks": dict(sorted(tracks.items(), key=lambda kv: (-kv[1], kv[0]))),
        "coverage": {name: sum(1 for r in records if r.get(name)) for name in COVERAGE_FIELDS},
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def compute_manifest(
    data_root: Path, previous: dict | None = None, provenance: dict | None = None
) -> dict:
    """Recompute the manifest from the files on disk.

    ``provenance`` maps ``papers/<venue>/<year>.jsonl`` to ``{"retrieved": ..., "sources": [...]}``
    for freshly built files; other files keep the provenance recorded in ``previous``.
    """
    old = {entry["path"]: entry for entry in (previous or {}).get("files", [])}
    provenance = provenance or {}
    order = list(VENUES)
    paths = sorted(
        (
            p
            for p in (data_root / "papers").glob("*/*.jsonl")
            if p.parent.name in VENUES and p.stem.isdigit()
        ),
        key=lambda p: (order.index(p.parent.name), int(p.stem)),
    )
    files = []
    for path in paths:
        entry = file_stats(path)
        source = provenance.get(entry["path"]) or {
            key: old.get(entry["path"], {}).get(key) for key in ("retrieved", "sources")
        }
        entry["retrieved"] = source.get("retrieved")
        entry["sources"] = source.get("sources") or []
        files.append(entry)
    totals = {
        "papers": sum(f["papers"] for f in files),
        "coverage": {name: sum(f["coverage"][name] for f in files) for name in COVERAGE_FIELDS},
        "bytes": sum(f["bytes"] for f in files),
    }
    years = sorted({f["year"] for f in files})
    return {
        "name": "confpapers",
        "description": DESCRIPTION,
        "schema": "schema/paper.schema.json",
        "updated": dt.date.today().isoformat(),
        "venues": [VENUES[slug] for slug in order if any(f["venue"] == VENUES[slug] for f in files)],
        "years": [years[0], years[-1]] if years else [],
        "totals": totals,
        "files": files,
    }


def load_manifest(data_root: Path) -> dict | None:
    path = data_root / MANIFEST_NAME
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def write_manifest(data_root: Path, manifest: dict) -> Path:
    path = data_root / MANIFEST_NAME
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", newline="\n", dir=data_root, suffix=".tmp", delete=False
    ) as out:
        temp = Path(out.name)
        try:
            json.dump(manifest, out, ensure_ascii=False, indent=2)
            out.write("\n")
            out.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)
    return path
