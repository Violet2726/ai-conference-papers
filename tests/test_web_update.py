import gzip
import hashlib
import importlib.util
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import pytest

SPEC = importlib.util.spec_from_file_location("update_data", Path(__file__).resolve().parents[1] / "web/tools/update_data.py")
updater = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(updater)


def source(revision, title):
    row = {"id": "neurips-2026-1", "venue": "NeurIPS", "year": 2026, "title": title,
           "authors": ["A"], "abstract": None, "track": "Main", "topic": None,
           "presentation": None, "url": "https://example.com", "pdf_url": None,
           "doi": None, "openreview_id": None}
    shard = (json.dumps(row) + "\n").encode()
    manifest = {"updated": "same", "venues": ["NeurIPS"], "totals": {"papers": 1},
                "files": [{"path": "papers/neurips/2026.jsonl", "venue": "NeurIPS",
                           "year": 2026, "papers": 1, "bytes": len(shard),
                           "sha256": hashlib.sha256(shard).hexdigest(), "tracks": {"Main": 1},
                           "coverage": {"abstract": 0, "topic": 0}, "retrieved": "2026-12-04",
                           "sources": ["https://example.com/source"]}]}
    return {f"/{revision}/data/manifest.json": json.dumps(manifest).encode(),
            f"/{revision}/data/papers/neurips/2026.jsonl": shard}


def test_snapshot_atomic_failure_and_overlapping_runs(tmp_path):
    first, second = "a" * 40, "b" * 40
    data = source(first, "Original") | source(second, "Corrected")
    def fetch(url, destination):
        destination.write_bytes(next(body for suffix, body in data.items() if url.endswith(suffix)))
    def inspect():
        manifest = json.loads((tmp_path / "assets/manifest.json").read_text())
        entry = manifest["files"][0]
        shard = tmp_path / "assets/data/neurips" / f"2026.{entry['hash']}.json.gz"
        assert updater.sha256(shard) == entry["hash"]
        return json.loads(gzip.decompress(shard.read_bytes()))[0][3]

    def inspect_provenance():
        manifest = json.loads((tmp_path / "assets/manifest.json").read_text())
        return manifest["files"][0]
    stale = tmp_path / "assets/data/neurips/2026.json.gz"
    stale.parent.mkdir(parents=True)
    stale.write_bytes(b"previous format")
    with patch.object(updater, "fetch", fetch):
        updater.build_snapshot(tmp_path, first)
        initial = (tmp_path / "assets/manifest.json").read_bytes()
        provenance = inspect_provenance()
        assert provenance["tracks"] == {"Main": 1}
        assert provenance["coverage"] == {"abstract": 0, "topic": 0}
        assert provenance["sha256"] == hashlib.sha256(data[f"/{first}/data/papers/neurips/2026.jsonl"]).hexdigest()
        assert provenance["retrieved"] == "2026-12-04"
        assert provenance["sources"] == ["https://example.com/source"]
        assert not stale.exists()
        updater.build_snapshot(tmp_path, first)
        assert (tmp_path / "assets/manifest.json").read_bytes() == initial
        with patch.object(updater, "convert_jsonl", side_effect=OSError("interrupted")):
            with pytest.raises(OSError):
                updater.build_snapshot(tmp_path, second)
        assert (tmp_path / "assets/manifest.json").read_bytes() == initial
        assert inspect() == "Original"
        original_replace = os.replace
        def fail_publish(source_path, destination):
            if destination.name == "manifest.json":
                raise OSError("publication interrupted")
            original_replace(source_path, destination)
        with patch.object(updater.os, "replace", side_effect=fail_publish):
            with pytest.raises(OSError):
                updater.build_snapshot(tmp_path, second)
        assert (tmp_path / "assets/manifest.json").read_bytes() == initial
        assert inspect() == "Original"
        updater.build_snapshot(tmp_path, second)
        assert inspect() == "Corrected"
        assert (tmp_path / "assets/manifest.json").read_bytes() != initial
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda revision: updater.build_snapshot(tmp_path, revision), [first, second]))
        assert inspect() in ("Original", "Corrected")


def test_sync_skips_same_manifest_digest(tmp_path):
    root = tmp_path / "web"
    root.mkdir()
    revision, digest = "a" * 40, "c" * 64
    updater.write_data_version(root, revision, digest)
    before = (root / "data-version.json").read_bytes()
    with patch.object(updater, "build_snapshot") as build:
        assert updater.sync_revision(root, "b" * 40, digest) is False
    build.assert_not_called()
    assert (root / "data-version.json").read_bytes() == before


def test_sync_uses_manifest_digest_even_when_paper_count_is_unchanged(tmp_path):
    root = tmp_path / "web"
    root.mkdir()
    original = json.dumps({"totals":{"papers":1},"record":"before"}, separators=(",", ":")).encode()
    corrected = json.dumps({"totals":{"papers":1},"record":"after"}, separators=(",", ":")).encode()
    old_digest = hashlib.sha256(original).hexdigest()
    new_digest = hashlib.sha256(corrected).hexdigest()
    updater.write_data_version(root, "a" * 40, old_digest)
    with patch.object(updater, "build_snapshot") as build:
        assert updater.sync_revision(root, "b" * 40, new_digest) is True
    build.assert_called_once_with(root, "b" * 40, new_digest)
    assert json.loads((root / "data-version.json").read_text()) == {
        "revision": "b" * 40, "manifest_sha256": new_digest
    }


def test_sync_failure_preserves_previous_pin_and_manifest(tmp_path):
    root = tmp_path / "web"
    root.mkdir()
    old_digest = "c" * 64
    updater.write_data_version(root, "a" * 40, old_digest)
    assets = root / "assets"
    assets.mkdir()
    previous_manifest = b'{"totals":{"papers":1},"complete":true}'
    (assets / "manifest.json").write_bytes(previous_manifest)
    with patch.object(updater, "build_snapshot", side_effect=OSError("interrupted shard download")):
        with pytest.raises(OSError):
            updater.sync_revision(root, "b" * 40, "d" * 64)
    assert json.loads((root / "data-version.json").read_text()) == {
        "revision": "a" * 40, "manifest_sha256": old_digest
    }
    assert (assets / "manifest.json").read_bytes() == previous_manifest
