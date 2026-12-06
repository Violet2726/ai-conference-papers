#!/usr/bin/env python3
"""Regenerate the site's data from main.

Usage:  python3 tools/update_data.py

Fetches a pinned commit's manifest and JSONL files, verifies their hashes
and counts, then publishes content-addressed gzip shards before replacing
the manifest.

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
from contextlib import contextmanager
import gzip
import hashlib
import json
import os
import re
import tempfile
import sys
import urllib.request
from pathlib import Path

REPO = "Violet2726/ai-conference-papers"
BASE = f"https://raw.githubusercontent.com/{REPO}"
API = "https://api.github.com/repos/" + REPO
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
    headers = {"User-Agent": "confpapers-frontend"}
    if os.environ.get("GH_TOKEN"):
        headers["Authorization"] = "Bearer " + os.environ["GH_TOKEN"]
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=120) as resp, dest.open("wb") as out:
        for chunk in iter(lambda: resp.read(1 << 20), b""):
            out.write(chunk)


def fetch_bytes(url):
    headers = {"User-Agent": "confpapers-frontend"}
    if os.environ.get("GH_TOKEN"):
        headers["Authorization"] = "Bearer " + os.environ["GH_TOKEN"]
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=120) as response:
        return response.read()


def latest_main_snapshot():
    commit = json.loads(fetch_bytes(API + "/commits/main"))
    revision = commit.get("sha", "")
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("unable to resolve an immutable main commit")
    manifest = fetch_bytes(f"{BASE}/{revision}/data/manifest.json")
    return revision, hashlib.sha256(manifest).hexdigest()


def write_data_version(root, revision, manifest_digest):
    path = Path(root) / "data-version.json"
    payload = {"revision": revision, "manifest_sha256": manifest_digest}
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, prefix=".data-version-", delete=False) as output:
        temporary = Path(output.name)
        json.dump(payload, output, indent=2)
        output.write("\n")
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def sync_revision(root, revision, manifest_digest):
    """Validate one immutable upstream snapshot before changing its pin."""
    root = Path(root)
    if not re.fullmatch(r"[0-9a-f]{40}", revision) or not re.fullmatch(r"[0-9a-f]{64}", manifest_digest):
        raise ValueError("invalid upstream snapshot identity")
    with snapshot_lock(root / "assets" / ".sync.lock"):
        stamp = json.loads((root / "data-version.json").read_text(encoding="utf-8"))
        if stamp.get("manifest_sha256") == manifest_digest:
            return False
        build_snapshot(root, revision, manifest_digest)
        write_data_version(root, revision, manifest_digest)
        return True


def sync_latest_main(root):
    revision, digest = latest_main_snapshot()
    return sync_revision(root, revision, digest), revision, digest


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


@contextmanager
def snapshot_lock(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as lockfile:
        if os.name == "nt":
            import msvcrt
            lockfile.seek(0, os.SEEK_END)
            if lockfile.tell() == 0:
                lockfile.write(b"\0")
                lockfile.flush()
            lockfile.seek(0)
            msvcrt.locking(lockfile.fileno(), msvcrt.LK_LOCK, 1)
            unlock = lambda: msvcrt.locking(lockfile.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(lockfile.fileno(), fcntl.LOCK_EX)
            unlock = lambda: fcntl.flock(lockfile.fileno(), fcntl.LOCK_UN)
        try:
            yield
        finally:
            unlock()


def build_snapshot(root, revision, manifest_digest=None):
    root = Path(root)
    with snapshot_lock(root / "assets" / ".update.lock"):
        _build_snapshot(root, revision, manifest_digest)


def _build_snapshot(root, revision, manifest_digest):
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("invalid upstream revision")
    assets = root / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    base = f"{BASE}/{revision}/data"
    with tempfile.TemporaryDirectory(prefix=".update-", dir=assets) as temporary:
        staging = Path(temporary)
        manifest_path = staging / "upstream.json"
        fetch(f"{base}/manifest.json", manifest_path)
        if manifest_digest and sha256(manifest_path) != manifest_digest:
            raise ValueError("upstream manifest SHA-256 mismatch")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        fixes = load_title_fixes(root)
        applied = set()
        total = 0
        files = []
        staged_files = []
        for entry in manifest["files"]:
            match = re.fullmatch(r"papers/([a-z0-9]+)/(\d{4})\.jsonl", entry["path"])
            if not match:
                raise ValueError(f"invalid data path: {entry['path']}")
            slug, year = match.groups()
            src = staging / f"{slug}_{year}.jsonl"
            gz = staging / f"{slug}_{year}.json.gz"
            fetch(f"{base}/{entry['path']}", src)
            if sha256(src) != entry["sha256"]:
                raise ValueError(f"SHA-256 mismatch: {entry['path']}")
            count = convert_jsonl(src, gz, fixes, applied)
            if count != entry["papers"]:
                raise ValueError(f"count mismatch: {entry['path']}")
            total += count
            digest = sha256(gz)
            dest = assets / "data" / slug / f"{year}.{digest}.json.gz"
            files.append({
                "path": entry["path"], "venue": entry["venue"], "year": entry["year"],
                "papers": count, "bytes": entry["bytes"], "hash": digest,
            })
            staged_files.append((gz, dest))
        if total != manifest["totals"]["papers"]:
            raise ValueError("total mismatch")
        missing = sorted(set(fixes) - applied)
        if missing:
            raise ValueError(f"title fixes did not match any paper: {', '.join(missing)}")
        stripped = {
            "updated": manifest["updated"], "revision": revision, "venues": manifest["venues"],
            "totals": manifest["totals"], "files": files,
        }
        result = staging / "manifest.json"
        result.write_text(json.dumps(stripped, ensure_ascii=False, indent=2), encoding="utf-8")
        # Immutable content-named shards are installed first. The manifest is
        # switched last, so failed or overlapping runs never expose mixed data.
        for src, dest in staged_files:
            dest.parent.mkdir(parents=True, exist_ok=True)
            os.replace(src, dest)
        os.replace(result, assets / "manifest.json")
        current = {dest for _, dest in staged_files}
        for entry in files:
            slug, filename = entry["path"].split("/")[-2:]
            year = Path(filename).stem
            directory = assets / "data" / slug
            for candidate in directory.glob(year + "*.json.gz"):
                if candidate not in current and re.fullmatch(
                    year + r"(?:\.[a-f0-9]{64})?\.json\.gz", candidate.name
                ):
                    candidate.unlink()
        print(f"revision {revision}: {total} papers, {len(files)} shards")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision", help="immutable upstream commit SHA")
    parser.add_argument("--sync-main", action="store_true", help="pin the latest main commit after a complete verified build")
    args = parser.parse_args(argv)
    root = Path(__file__).resolve().parent.parent
    if args.sync_main:
        changed, revision, digest = sync_latest_main(root)
        print(("updated" if changed else "unchanged") + f" main snapshot {revision} ({digest})")
        output = os.environ.get("GITHUB_OUTPUT")
        if output:
            with open(output, "a", encoding="utf-8") as stream:
                stream.write(f"changed={str(changed).lower()}\n")
        return 0
    stamp = json.loads((root / "data-version.json").read_text(encoding="utf-8"))
    build_snapshot(root, args.revision or stamp["revision"], None if args.revision else stamp["manifest_sha256"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
