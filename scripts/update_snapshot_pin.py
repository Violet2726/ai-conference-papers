"""Pin the service to main's latest data manifest without copying its data."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import tempfile
import urllib.request
from pathlib import Path

REPOSITORY = "Violet2726/ai-conference-papers"
API = f"https://api.github.com/repos/{REPOSITORY}"
RAW = f"https://raw.githubusercontent.com/{REPOSITORY}"
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")


def fetch(url: str) -> bytes:
    headers = {"User-Agent": "ai-conference-papers-services"}
    token = os.environ.get("GH_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read()


def main_snapshot() -> tuple[str, str]:
    commit = json.loads(fetch(f"{API}/commits/main"))
    revision = commit.get("sha", "")
    if not SHA_RE.fullmatch(revision):
        raise ValueError("GitHub did not return an immutable main commit SHA")
    manifest_bytes = fetch(f"{RAW}/{revision}/data/manifest.json")
    manifest = json.loads(manifest_bytes)
    files = manifest.get("files")
    total = manifest.get("totals", {}).get("papers")
    if (
        not isinstance(files, list)
        or not files
        or sum(item.get("papers", 0) for item in files) != total
    ):
        raise ValueError("main manifest has an invalid file list or paper total")
    return revision, hashlib.sha256(manifest_bytes).hexdigest()


def update_pin(config_path: Path, revision: str, digest: str) -> bool:
    if not SHA_RE.fullmatch(revision) or not DIGEST_RE.fullmatch(digest):
        raise ValueError("snapshot revision and manifest digest must be lowercase SHA values")

    path = Path(config_path)
    source = path.read_text(encoding="utf-8")
    ref_pattern = re.compile(
        r'(^\s*paper_snapshot_ref: str \| None = ")[0-9a-f]{40}("$)', re.MULTILINE
    )
    digest_pattern = re.compile(r'(^\s*"?)([0-9a-f]{64})("?\s*\)$)', re.MULTILINE)

    ref_match = ref_pattern.search(source)
    digest_line = re.search(
        r"^\s*paper_manifest_sha256: str \| None = \(\s*$", source, re.MULTILINE
    )
    if ref_match is None or digest_line is None:
        raise ValueError("could not locate the immutable snapshot defaults in config.py")
    digest_match = digest_pattern.search(source, digest_line.end())
    if digest_match is None:
        raise ValueError("could not locate the manifest digest default in config.py")

    current_digest = digest_match.group(2)
    if current_digest == digest:
        return False

    updated = ref_pattern.subn(
        lambda match: match.group(1) + revision + match.group(2), source, count=1
    )
    source = updated[0]
    if updated[1] != 1:
        raise ValueError("snapshot reference update was not unique")
    digest_match = digest_pattern.search(source, digest_line.end())
    assert digest_match is not None
    source = source[: digest_match.start(2)] + digest + source[digest_match.end(2) :]

    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, prefix=".snapshot-", delete=False
    ) as stream:
        temporary = Path(stream.name)
        stream.write(source)
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision", help="immutable main commit SHA; resolve main when omitted")
    parser.add_argument("--manifest-sha256", help="exact SHA-256 of main/data/manifest.json")
    args = parser.parse_args()
    if bool(args.revision) != bool(args.manifest_sha256):
        parser.error("--revision and --manifest-sha256 must be supplied together")

    revision, digest = (args.revision, args.manifest_sha256) if args.revision else main_snapshot()
    config_path = Path(__file__).resolve().parents[1] / "src" / "scisvc" / "config.py"
    changed = update_pin(config_path, revision, digest)
    print(("updated" if changed else "unchanged") + f" main snapshot {revision} ({digest})")
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as stream:
            stream.write(f"changed={str(changed).lower()}\n")
            stream.write(f"revision={revision}\n")
            stream.write(f"manifest_sha256={digest}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
