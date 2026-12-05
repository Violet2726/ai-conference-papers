#!/usr/bin/env python3
"""Regenerate the site's data from main.

Usage:  python3 tools/update_data.py

Fetches data/manifest.json and every data/papers/<slug>/<year>.jsonl
from main, verifies each shard's SHA-256 and paper count against the
manifest, and writes assets/data/<slug>/<year>.json.gz plus a stripped
assets/manifest.json (totals and per-shard counts only).

Title corrections: tools/title-fixes.json maps paper id -> correct title
and is applied while converting, because some upstream sources already
ship a broken title and the site cannot render content that is not
there. Each entry must match a real paper id or the build fails, so a
stale fix can never linger silently. Provenance of each entry (keep
this list current):
- iclr-2026-eXidGkRUFt: ICLR's own virtual-programme JSON
  (iclr.cc/static/virtual/data/iclr-2026-orals-posters.json) already
  carries the title as "': One LLM Token ..." -- the "<SOG_k>" prefix
  was lost when OpenReview data was imported into the programme, and
  the repo copies that field verbatim. The true title, per arXiv
  ("<SOG_k>: One LLM Token ...") and the OpenReview page (which
  renders it as math), is "$<SOG_k>$: One LLM Token for Explicit
  Graph Structural Understanding"; with the $...$ the site's KaTeX
  renders it exactly as OpenReview shows it.

Data format (the site's only format): each .json.gz is a gzip-compressed
JSON array; each entry is a compact array, one record, in this order:
  id, venue, year, title, authors, abstract, track, topic,
  presentation, url, pdf_url, doi, openreview_id
Missing values are null. authors is a list of strings.
Standard library only.
"""
import argparse
import gzip
import hashlib
import json
import shutil
import sys
import urllib.request
from pathlib import Path

REPO = "Violet2726/ai-conference-papers"
BASE = f"https://raw.githubusercontent.com/{REPO}/main/data"
FIELDS = (
    "id", "venue", "year", "title", "authors", "abstract", "track",
    "topic", "presentation", "url", "pdf_url", "doi", "openreview_id",
)


def sha256(path):
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch(url, dest):
    req = urllib.request.Request(url, headers={"User-Agent": "confpapers-frontend"})
    with urllib.request.urlopen(req, timeout=120) as resp, dest.open("wb") as out:
        for chunk in iter(lambda: resp.read(1 << 20), b""):
            out.write(chunk)


def to_compact(record):
    return [record[f] for f in FIELDS]


def load_title_fixes(root):
    path = root / "tools" / "title-fixes.json"
    if not path.exists():
        return {}
    fixes = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(fixes, dict):
        raise SystemExit("title-fixes.json must be an object of id -> title")
    for pid, title in fixes.items():
        if not isinstance(title, str) or not title.strip():
            raise SystemExit(f"title fix for {pid} is empty")
    return fixes


def convert_jsonl(src, dest, fixes, applied):
    records = []
    with src.open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                record = json.loads(line)
                if record["id"] in fixes:
                    record["title"] = fixes[record["id"]]
                    applied.add(record["id"])
                records.append(to_compact(record))
    dest.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(records, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    dest.write_bytes(gzip.compress(data, compresslevel=9, mtime=0))
    return len(records)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.parse_args(argv)
    root = Path(__file__).resolve().parent.parent
    data_dir = root / "assets" / "data"
    tmp = root / ".update-tmp"
    tmp.mkdir(exist_ok=True)

    manifest_path = tmp / "manifest.json"
    fetch(f"{BASE}/manifest.json", manifest_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    fixes = load_title_fixes(root)
    applied = set()
    files = manifest["files"]
    total = 0
    stripped_files = []
    for entry in files:
        slug, name = entry["path"].split("/")[-2:]
        year = Path(name).stem
        dest = data_dir / slug / f"{year}.json.gz"
        src = tmp / f"{slug}_{year}.jsonl"
        fetch(f"{BASE}/{entry['path']}", src)
        if sha256(src) != entry["sha256"]:
            raise SystemExit(f"SHA-256 mismatch: {entry['path']}")
        n = convert_jsonl(src, dest, fixes, applied)
        if n != entry["papers"]:
            raise SystemExit(f"count mismatch: {entry['path']}: got {n}, manifest {entry['papers']}")
        total += n
        # Version the served shard by the hash of the generated .gz bytes:
        # the files are served with an immutable 1-year cache, so a data
        # fix at the same URL would never reach a browser that already
        # downloaded the shard. The loader appends ?v=<hash>, so new data
        # is a new URL and old URLs stay validly cached.
        gz_hash = sha256(dest)[:12]
        stripped_files.append({
            "path": entry["path"], "venue": entry["venue"], "year": entry["year"],
            "papers": entry["papers"], "bytes": entry["bytes"], "hash": gz_hash,
        })
        print(f"{slug}/{year}: {n} papers -> {dest.relative_to(root)} ({dest.stat().st_size} bytes)")
    if total != manifest["totals"]["papers"]:
        raise SystemExit(f"total mismatch: got {total}, manifest {manifest['totals']['papers']}")
    missing = sorted(set(fixes) - applied)
    if missing:
        raise SystemExit(f"title fixes did not match any paper: {', '.join(missing)}")
    if applied:
        print(f"title fixes applied: {', '.join(sorted(applied))}")
    stripped = {
        "updated": manifest["updated"], "venues": manifest["venues"],
        "totals": manifest["totals"], "files": stripped_files,
    }
    (root / "assets" / "manifest.json").write_text(
        json.dumps(stripped, ensure_ascii=False, indent=2), encoding="utf-8")
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"total: {total} papers, {len(files)} shards")
    return 0


if __name__ == "__main__":
    sys.exit(main())
