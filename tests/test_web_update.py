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
                           "sha256": hashlib.sha256(shard).hexdigest()}]}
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
    stale = tmp_path / "assets/data/neurips/2026.json.gz"
    stale.parent.mkdir(parents=True)
    stale.write_bytes(b"previous format")
    with patch.object(updater, "fetch", fetch):
        updater.build_snapshot(tmp_path, first)
        initial = (tmp_path / "assets/manifest.json").read_bytes()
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
