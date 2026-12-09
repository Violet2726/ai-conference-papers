import hashlib
import importlib.util
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from scisvc.config import Settings

SPEC = importlib.util.spec_from_file_location(
    "update_snapshot_pin", Path(__file__).resolve().parents[1] / "scripts/update_snapshot_pin.py"
)
updater = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(updater)

INITIAL = {"revision": "a" * 40, "manifest_sha256": "c" * 64}


def test_update_snapshot_pin_changes_both_values_atomically(tmp_path):
    snapshot = tmp_path / "data-version.json"
    snapshot.write_text(json.dumps(INITIAL, indent=2) + "\n", encoding="utf-8")

    changed = updater.update_pin(snapshot, "b" * 40, "d" * 64)

    assert changed is True
    assert json.loads(snapshot.read_text(encoding="utf-8")) == {
        "revision": "b" * 40,
        "manifest_sha256": "d" * 64,
    }


def test_update_snapshot_pin_skips_an_unchanged_manifest(tmp_path):
    snapshot = tmp_path / "data-version.json"
    original = json.dumps(INITIAL, indent=2) + "\n"
    snapshot.write_text(original, encoding="utf-8")

    assert updater.update_pin(snapshot, "b" * 40, "c" * 64) is False
    assert snapshot.read_text(encoding="utf-8") == original


def test_update_snapshot_pin_rejects_mutable_or_malformed_identity(tmp_path):
    snapshot = tmp_path / "data-version.json"
    snapshot.write_text(json.dumps(INITIAL), encoding="utf-8")

    with pytest.raises(ValueError, match="lowercase SHA"):
        updater.update_pin(snapshot, "main", "d" * 64)


def test_settings_defaults_read_the_versioned_snapshot(monkeypatch):
    for name in ("PAPER_SNAPSHOT_REF", "PAPER_MANIFEST_SHA256"):
        monkeypatch.delenv(name, raising=False)
    snapshot = json.loads(
        (Path(__file__).resolve().parents[1] / "src/scisvc/data-version.json").read_text(
            encoding="utf-8"
        )
    )

    settings = Settings(_env_file=None)

    assert settings.paper_snapshot_ref == snapshot["revision"]
    assert settings.paper_manifest_sha256 == snapshot["manifest_sha256"]


def test_snapshot_environment_overrides_must_be_supplied_as_a_pair(monkeypatch):
    monkeypatch.delenv("PAPER_MANIFEST_SHA256", raising=False)
    monkeypatch.setenv("PAPER_SNAPSHOT_REF", "b" * 40)
    with pytest.raises(ValueError, match="must be set together"):
        Settings(_env_file=None)

    monkeypatch.delenv("PAPER_SNAPSHOT_REF", raising=False)
    monkeypatch.setenv("PAPER_MANIFEST_SHA256", "d" * 64)
    with pytest.raises(ValueError, match="must be set together"):
        Settings(_env_file=None)


def test_main_snapshot_uses_one_commit_and_hashes_exact_manifest_bytes():
    revision = "b" * 40
    manifest = json.dumps(
        {"totals": {"papers": 1}, "files": [{"papers": 1}]}, separators=(",", ":")
    ).encode()
    with patch.object(
        updater,
        "fetch",
        side_effect=[json.dumps({"sha": revision}).encode(), manifest],
    ) as fetch:
        result = updater.main_snapshot()

    assert result == (revision, hashlib.sha256(manifest).hexdigest())
    assert fetch.call_count == 2
