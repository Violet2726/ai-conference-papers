#!/usr/bin/env python3
"""Regenerate the site's data from main.

Usage:  python3 tools/update_data.py
        python3 tools/update_data.py --revision <sha> --manifest-sha256 <sha256>

Fetches a pinned commit's manifest and JSONL files, verifies their hashes
and counts, then publishes content-addressed gzip shards before replacing
the manifest.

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
import time
import sys
import urllib.error
import urllib.request
from pathlib import Path

REPO = "Violet2726/ai-conference-papers"
BASE = f"https://raw.githubusercontent.com/{REPO}"
API = "https://api.github.com/repos/" + REPO
SNAPSHOT_LOCK = ".update.lock"
# A single transient failure (dropped connection, 5xx, timeout) must not fail
# a whole rebuild: retry a few times with a short backoff. 4xx responses are
# permanent, so they fail immediately instead of being retried.
FETCH_ATTEMPTS = 3
FETCH_BACKOFF_SECONDS = (1, 2)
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


def fetch(url, dest=None):
    """Fetch a URL: stream it into dest, or return the bytes when dest is None.

    Transient network failures (connection errors, timeouts, HTTP 5xx) are
    retried; a retry re-opens dest, so a partial write is overwritten, never
    appended to. Client errors (HTTP 4xx) raise on the first attempt.
    """
    headers = {"User-Agent": "confpapers-frontend"}
    if os.environ.get("GH_TOKEN"):
        headers["Authorization"] = "Bearer " + os.environ["GH_TOKEN"]
    req = urllib.request.Request(url, headers=headers)
    last_error = None
    for attempt in range(FETCH_ATTEMPTS):
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                if dest is None:
                    return resp.read()
                with dest.open("wb") as out:
                    for chunk in iter(lambda: resp.read(1 << 20), b""):
                        out.write(chunk)
            return None
        except urllib.error.HTTPError as error:
            if error.code < 500:
                raise
            last_error = error
        except (urllib.error.URLError, TimeoutError) as error:
            last_error = error
        if attempt < FETCH_ATTEMPTS - 1:
            time.sleep(FETCH_BACKOFF_SECONDS[attempt])
    raise last_error


def latest_main_snapshot(revision=None):
    if revision is None:
        commit = json.loads(fetch(API + "/commits/main"))
        revision = commit.get("sha", "")
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("unable to resolve an immutable main commit")
    manifest = fetch(f"{BASE}/{revision}/data/manifest.json")
    return revision, hashlib.sha256(manifest).hexdigest(), manifest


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


def sync_revision(root, revision, manifest_digest, manifest=None):
    """Validate one immutable upstream snapshot before changing its pin."""
    root = Path(root)
    if not re.fullmatch(r"[0-9a-f]{40}", revision) or not re.fullmatch(r"[0-9a-f]{64}", manifest_digest):
        raise ValueError("invalid upstream snapshot identity")
    with snapshot_lock(root / "assets" / SNAPSHOT_LOCK):
        stamp = json.loads((root / "data-version.json").read_text(encoding="utf-8"))
        if stamp.get("manifest_sha256") == manifest_digest:
            return False
        _build_snapshot(root, revision, manifest_digest, manifest)
        write_data_version(root, revision, manifest_digest)
        return True


def sync_latest_main(root, revision=None):
    revision, digest, manifest = latest_main_snapshot(revision)
    return sync_revision(root, revision, digest, manifest), revision, digest


def to_compact(record):
    return [record[f] for f in FIELDS]


def convert_jsonl(src, dest):
    records = []
    with src.open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                record = json.loads(line)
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


def build_snapshot(root, revision, manifest_digest=None, manifest=None):
    root = Path(root)
    with snapshot_lock(root / "assets" / SNAPSHOT_LOCK):
        _build_snapshot(root, revision, manifest_digest, manifest)


def _build_snapshot(root, revision, manifest_digest, manifest=None):
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("invalid upstream revision")
    assets = root / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    base = f"{BASE}/{revision}/data"
    with tempfile.TemporaryDirectory(prefix=".update-", dir=assets) as temporary:
        staging = Path(temporary)
        manifest_path = staging / "upstream.json"
        if manifest is None:
            fetch(f"{base}/manifest.json", manifest_path)
        else:
            manifest_path.write_bytes(manifest)
        if manifest_digest and sha256(manifest_path) != manifest_digest:
            raise ValueError("upstream manifest SHA-256 mismatch")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        total = 0
        total_gz = 0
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
            count = convert_jsonl(src, gz)
            if count != entry["papers"]:
                raise ValueError(f"count mismatch: {entry['path']}")
            total += count
            gz_bytes = gz.stat().st_size
            total_gz += gz_bytes
            digest = sha256(gz)
            dest = assets / "data" / slug / f"{year}.{digest}.json.gz"
            files.append({
                "path": entry["path"], "venue": entry["venue"], "year": entry["year"],
                "papers": count, "bytes": entry["bytes"], "bytes_gz": gz_bytes, "hash": digest,
                "tracks": entry.get("tracks", {}), "coverage": entry.get("coverage", {}),
                "sha256": entry["sha256"], "retrieved": entry.get("retrieved"),
                "sources": entry.get("sources", []),
            })
            staged_files.append((gz, dest))
        if total != manifest["totals"]["papers"]:
            raise ValueError("total mismatch")
        stripped = {
            "updated": manifest["updated"], "revision": revision, "venues": manifest["venues"],
            "totals": {**manifest["totals"], "bytes_gz": total_gz}, "files": files,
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
        # Sweep the whole shard tree, not just the years in the new manifest:
        # a venue/year dropped upstream leaves its old shard behind otherwise.
        # Only names the generator itself produces are removed.
        shard_name = re.compile(r"\d{4}(?:\.[a-f0-9]{64})?\.json\.gz")
        data_root = assets / "data"
        if data_root.is_dir():
            for candidate in data_root.rglob("*.json.gz"):
                if candidate not in current and shard_name.fullmatch(candidate.name):
                    candidate.unlink()
        print(f"revision {revision}: {total} papers, {len(files)} shards")


def main(argv=None, root=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision", help="immutable source commit SHA; with --sync-main, use this main commit")
    parser.add_argument("--manifest-sha256",
                        help="expected SHA-256 of the upstream manifest; "
                             "verifies the manifest when given with --revision")
    parser.add_argument("--sync-main", action="store_true", help="pin the latest main commit after a complete verified build")
    args = parser.parse_args(argv)
    root = Path(root) if root is not None else Path(__file__).resolve().parent.parent
    if args.sync_main:
        if args.manifest_sha256:
            parser.error("--manifest-sha256 is resolved from the selected main commit with --sync-main")
        changed, revision, digest = sync_latest_main(root, args.revision)
        print(("updated" if changed else "unchanged") + f" main snapshot {revision} ({digest})")
        output = os.environ.get("GITHUB_OUTPUT")
        if output:
            with open(output, "a", encoding="utf-8") as stream:
                stream.write(f"changed={str(changed).lower()}\n")
                stream.write(f"revision={revision}\n")
                stream.write(f"manifest_sha256={digest}\n")
        return 0
    if args.revision:
        if args.manifest_sha256 and not re.fullmatch(r"[0-9a-f]{64}", args.manifest_sha256):
            parser.error("--manifest-sha256 must be 64 lowercase hex characters")
        if not args.manifest_sha256:
            print("warning: --revision without --manifest-sha256 skips "
                  "manifest digest verification", file=sys.stderr)
        build_snapshot(root, args.revision, args.manifest_sha256)
        return 0
    stamp = json.loads((root / "data-version.json").read_text(encoding="utf-8"))
    build_snapshot(root, stamp["revision"], stamp["manifest_sha256"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
