"""Manifest (per-file statistics, checksums, provenance) and README statistics tables."""
from __future__ import annotations

import collections
import datetime as dt
import hashlib
import json
import re
import tempfile
from pathlib import Path
from typing import Optional

from .dataset import REPO_DIR, VENUES

COVERAGE_FIELDS = ("abstract", "topic", "presentation", "pdf_url", "doi", "openreview_id")
MANIFEST_NAME = "manifest.json"
DESCRIPTION = f"Main-conference papers at {', '.join(VENUES.values())} (CCF-A), one paper per JSONL line."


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


def compute_manifest(data_root: Path, previous: Optional[dict] = None, provenance: Optional[dict] = None) -> dict:
    """Recompute the manifest from the files on disk.

    ``provenance`` maps ``papers/<venue>/<year>.jsonl`` to ``{"retrieved": ..., "sources": [...]}``
    for freshly built files; other files keep the provenance recorded in ``previous``.
    """
    old = {entry["path"]: entry for entry in (previous or {}).get("files", [])}
    provenance = provenance or {}
    order = list(VENUES)
    paths = sorted(
        (p for p in (data_root / "papers").glob("*/*.jsonl") if p.parent.name in VENUES and p.stem.isdigit()),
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


def load_manifest(data_root: Path) -> Optional[dict]:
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


# --- README tables -----------------------------------------------------------------

LABELS = {
    "zh": {"venue": "会议", "total": "合计", "abstract": "含摘要", "updated": "数据更新日期："},
    "en": {"venue": "Venue", "total": "Total", "abstract": "With abstract", "updated": "Data updated: "},
}
README_FILES = {"README.md": "zh", "README.en.md": "en"}
_MARKERS = re.compile(r"(<!-- stats:begin -->\n).*?(<!-- stats:end -->)", re.S)


def render_table(manifest: dict, lang: str = "zh") -> str:
    """Venue x year paper counts as a Markdown table."""
    labels = LABELS[lang]
    files = manifest["files"]
    years = sorted({f["year"] for f in files})
    counts = {(f["venue"], f["year"]): f["papers"] for f in files}
    abstracts = collections.Counter()
    totals = collections.Counter()
    for f in files:
        abstracts[f["venue"]] += f["coverage"]["abstract"]
        totals[f["venue"]] += f["papers"]
    header = [labels["venue"], *map(str, years), labels["total"], labels["abstract"]]
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join([":---"] + ["---:"] * (len(header) - 1)) + "|"]
    for venue in manifest["venues"]:
        cells = [f"{counts[(venue, y)]:,}" if (venue, y) in counts else "—" for y in years]
        share = abstracts[venue] / totals[venue] if totals[venue] else 0
        lines.append(f"| {venue} | " + " | ".join(cells) + f" | **{totals[venue]:,}** | {share:.2%} |")
    year_totals = [f"**{sum(counts.get((v, y), 0) for v in manifest['venues']):,}**" for y in years]
    grand = manifest["totals"]["papers"]
    share = manifest["totals"]["coverage"]["abstract"] / grand if grand else 0
    lines.append(f"| **{labels['total']}** | " + " | ".join(year_totals) + f" | **{grand:,}** | {share:.2%} |")
    lines.append("")
    lines.append(f"{labels['updated']}{manifest['updated']}")
    return "\n".join(lines) + "\n"


def update_readmes(manifest: dict, root: Path = REPO_DIR) -> list[Path]:
    """Replace the block between the stats markers in each README."""
    changed = []
    for name, lang in README_FILES.items():
        path = root / name
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        table = render_table(manifest, lang)
        new = _MARKERS.sub(lambda m: m.group(1) + table + m.group(2), text)
        if new != text:
            path.write_text(new, encoding="utf-8", newline="\n")
            changed.append(path)
    return changed
