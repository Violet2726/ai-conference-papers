import gzip
import hashlib
import importlib.util
import json
import os
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import pytest

SPEC = importlib.util.spec_from_file_location("update_data", Path(__file__).resolve().parents[1] / "tools/update_data.py")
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
    stale_short_hash = tmp_path / "assets/data/neurips" / ("2026." + "a" * 64 + ".json.gz")
    stale_short_hash.write_bytes(b"unreferenced full-hash shard")
    with patch.object(updater, "fetch", fetch):
        updater.build_snapshot(tmp_path, first)
        initial = (tmp_path / "assets/manifest.json").read_bytes()
        provenance = inspect_provenance()
        assert provenance["tracks"] == {"Main": 1}
        assert provenance["coverage"] == {"abstract": 0, "topic": 0}
        assert provenance["sha256"] == hashlib.sha256(data[f"/{first}/data/papers/neurips/2026.jsonl"]).hexdigest()
        assert provenance["retrieved"] == "2026-12-04"
        assert provenance["sources"] == ["https://example.com/source"]
        # The published shard size is the gzip-compressed bytes the browser
        # actually downloads, recorded per shard and in the totals.
        shard_path = tmp_path / "assets/data/neurips" / f"2026.{provenance['hash']}.json.gz"
        assert provenance["bytes_gz"] == shard_path.stat().st_size
        assert provenance["bytes_gz"] < provenance["bytes"]
        assert json.loads((tmp_path / "assets/manifest.json").read_text())["totals"]["bytes_gz"] == provenance["bytes_gz"]
        assert not stale.exists()
        assert not stale_short_hash.exists()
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
    root = tmp_path / "frontend"
    root.mkdir()
    revision, latest_revision, digest = "a" * 40, "b" * 40, "c" * 64
    updater.write_data_version(root, revision, digest)
    before = (root / "data-version.json").read_bytes()
    with patch.object(updater, "_build_snapshot") as build:
        assert updater.sync_revision(root, latest_revision, digest) is False
    build.assert_not_called()
    assert (root / "data-version.json").read_bytes() == before


def test_sync_uses_manifest_digest_even_when_paper_count_is_unchanged(tmp_path):
    root = tmp_path / "frontend"
    root.mkdir()
    original = json.dumps({"totals":{"papers":1},"record":"before"}, separators=(",", ":")).encode()
    corrected = json.dumps({"totals":{"papers":1},"record":"after"}, separators=(",", ":")).encode()
    old_digest = hashlib.sha256(original).hexdigest()
    new_digest = hashlib.sha256(corrected).hexdigest()
    updater.write_data_version(root, "a" * 40, old_digest)
    with patch.object(updater, "_build_snapshot") as build:
        assert updater.sync_revision(root, "b" * 40, new_digest) is True
    build.assert_called_once_with(root, "b" * 40, new_digest, None)
    assert json.loads((root / "data-version.json").read_text()) == {
        "revision": "b" * 40, "manifest_sha256": new_digest
    }


def test_sync_failure_preserves_previous_pin_and_manifest(tmp_path):
    root = tmp_path / "frontend"
    root.mkdir()
    old_digest = "c" * 64
    updater.write_data_version(root, "a" * 40, old_digest)
    assets = root / "assets"
    assets.mkdir()
    previous_manifest = b'{"totals":{"papers":1},"complete":true}'
    (assets / "manifest.json").write_bytes(previous_manifest)
    with patch.object(updater, "_build_snapshot", side_effect=OSError("interrupted shard download")):
        with pytest.raises(OSError):
            updater.sync_revision(root, "b" * 40, "d" * 64)
    assert json.loads((root / "data-version.json").read_text()) == {
        "revision": "a" * 40, "manifest_sha256": old_digest
    }
    assert (assets / "manifest.json").read_bytes() == previous_manifest


def test_sync_latest_main_downloads_manifest_once_and_uses_one_lock(tmp_path):
    revision = "a" * 40
    data = source(revision, "Original")
    calls = {"manifest": 0, "shard": 0}
    def fetch(url, dest=None):
        if url.endswith("/commits/main"):
            return json.dumps({"sha": revision}).encode()
        if url.endswith("/data/manifest.json"):
            calls["manifest"] += 1
            body = next(body for suffix, body in data.items() if url.endswith(suffix))
            if dest is None:
                return body
            dest.write_bytes(body)
            return None
        calls["shard"] += 1
        body = next(body for suffix, body in data.items() if url.endswith(suffix))
        dest.write_bytes(body)
    root = tmp_path / "frontend"
    root.mkdir()
    updater.write_data_version(root, "b" * 40, "c" * 64)
    with patch.object(updater, "fetch", fetch):
        changed, pinned, digest = updater.sync_latest_main(root)
    assert changed is True
    assert pinned == revision
    assert digest == hashlib.sha256(data[f"/{revision}/data/manifest.json"]).hexdigest()
    assert calls == {"manifest": 1, "shard": 1}
    assert json.loads((root / "assets/manifest.json").read_text())["revision"] == revision
    assert not (root / "assets" / ".sync.lock").exists()
    assert (root / "assets" / ".update.lock").exists()


def test_sync_latest_main_uses_the_workflow_snapshot_when_supplied(tmp_path):
    revision = "a" * 40
    manifest = json.dumps({"files": [], "totals": {"papers": 0}}).encode()
    digest = hashlib.sha256(manifest).hexdigest()
    with patch.object(updater, "fetch", return_value=manifest) as fetch, patch.object(
        updater, "sync_revision", return_value=True
    ) as sync:
        result = updater.sync_latest_main(tmp_path, revision)

    assert result == (True, revision, digest)
    fetch.assert_called_once_with(f"{updater.BASE}/{revision}/data/manifest.json")
    sync.assert_called_once_with(tmp_path, revision, digest, manifest)


def test_sync_main_exports_the_resolved_snapshot_identity(tmp_path, monkeypatch):
    revision, digest = "a" * 40, "b" * 64
    output = tmp_path / "github-output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    with patch.object(updater, "sync_latest_main", return_value=(True, revision, digest)):
        assert updater.main(["--sync-main"], root=tmp_path) == 0
    assert output.read_text(encoding="utf-8").splitlines() == [
        "changed=true",
        f"revision={revision}",
        f"manifest_sha256={digest}",
    ]


def test_sync_main_exports_the_one_pinned_snapshot_identity(tmp_path, monkeypatch):
    revision, digest = "a" * 40, "b" * 64
    output = tmp_path / "github-output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    with patch.object(updater, "sync_latest_main", return_value=(True, revision, digest)):
        assert updater.main(["--sync-main"], root=tmp_path) == 0
    assert output.read_text(encoding="utf-8").splitlines() == [
        "changed=true", f"revision={revision}", f"manifest_sha256={digest}"
    ]


class _FakeResponse:
    """Minimal urlopen response: read() returns the body once, then b''."""

    def __init__(self, body):
        self._body = body
        self._consumed = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, size=-1):
        if self._consumed:
            return b""
        self._consumed = True
        return self._body


def test_fetch_retries_transient_failures_then_succeeds():
    attempts = {"n": 0}

    def flaky(request, timeout=None):
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise urllib.error.URLError("connection reset")
        return _FakeResponse(b"ok")

    with patch.object(updater.urllib.request, "urlopen", side_effect=flaky), \
            patch.object(updater.time, "sleep") as sleep:
        assert updater.fetch("https://example.com/x") == b"ok"
    assert attempts["n"] == 3
    assert sleep.call_count == 2


def test_fetch_retries_server_errors_but_not_client_errors():
    server_calls = {"n": 0}

    def server_error(request, timeout=None):
        server_calls["n"] += 1
        raise urllib.error.HTTPError(request.full_url, 503, "Unavailable", None, None)

    with patch.object(updater.urllib.request, "urlopen", side_effect=server_error), \
            patch.object(updater.time, "sleep") as sleep:
        with pytest.raises(urllib.error.HTTPError):
            updater.fetch("https://example.com/x")
    assert server_calls["n"] == 3
    assert sleep.call_count == 2

    calls = {"n": 0}

    def client_error(request, timeout=None):
        calls["n"] += 1
        raise urllib.error.HTTPError(request.full_url, 404, "Not Found", None, None)

    with patch.object(updater.urllib.request, "urlopen", side_effect=client_error), \
            patch.object(updater.time, "sleep") as sleep:
        with pytest.raises(urllib.error.HTTPError):
            updater.fetch("https://example.com/x")
    assert calls["n"] == 1
    sleep.assert_not_called()


def test_cleanup_removes_shards_of_deleted_year_and_venue(tmp_path):
    revision = "a" * 40
    data = source(revision, "Original")

    def fetch(url, destination):
        destination.write_bytes(next(body for suffix, body in data.items() if url.endswith(suffix)))

    deleted_year = tmp_path / "assets/data/neurips" / ("2025." + "e" * 64 + ".json.gz")
    deleted_year.parent.mkdir(parents=True)
    deleted_year.write_bytes(b"old year")
    deleted_venue = tmp_path / "assets/data/icml" / ("2024." + "f" * 64 + ".json.gz")
    deleted_venue.parent.mkdir(parents=True)
    deleted_venue.write_bytes(b"old venue")
    unrelated = tmp_path / "assets/data/neurips/notes.txt"
    unrelated.write_text("not a shard")
    with patch.object(updater, "fetch", fetch):
        updater.build_snapshot(tmp_path, revision)
    assert not deleted_year.exists()
    assert not deleted_venue.exists()
    assert unrelated.exists()
    manifest = json.loads((tmp_path / "assets/manifest.json").read_text())
    assert manifest["files"][0]["venue"] == "NeurIPS"


def test_main_revision_verifies_manifest_digest(tmp_path):
    revision = "a" * 40
    data = source(revision, "Original")
    manifest_bytes = data[f"/{revision}/data/manifest.json"]
    digest = hashlib.sha256(manifest_bytes).hexdigest()

    def fetch(url, dest=None):
        body = next(body for suffix, body in data.items() if url.endswith(suffix))
        if dest is None:
            return body
        dest.write_bytes(body)

    with patch.object(updater, "fetch", fetch):
        assert updater.main(["--revision", revision,
                             "--manifest-sha256", digest], root=tmp_path) == 0
    manifest = json.loads((tmp_path / "assets/manifest.json").read_text())
    assert manifest["revision"] == revision
    with patch.object(updater, "fetch", fetch):
        with pytest.raises(ValueError, match="SHA-256 mismatch"):
            updater.main(["--revision", revision,
                          "--manifest-sha256", "0" * 64], root=tmp_path)


def test_main_revision_without_digest_warns_but_builds(tmp_path, capsys):
    revision = "a" * 40
    data = source(revision, "Original")

    def fetch(url, dest=None):
        body = next(body for suffix, body in data.items() if url.endswith(suffix))
        if dest is None:
            return body
        dest.write_bytes(body)

    with patch.object(updater, "fetch", fetch):
        assert updater.main(["--revision", revision], root=tmp_path) == 0
    assert "warning" in capsys.readouterr().err
    assert json.loads((tmp_path / "assets/manifest.json").read_text())["revision"] == revision
