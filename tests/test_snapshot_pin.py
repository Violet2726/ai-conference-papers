import hashlib
import importlib.util
import json
from pathlib import Path
from unittest.mock import patch

import pytest

SPEC = importlib.util.spec_from_file_location(
    "update_snapshot_pin", Path(__file__).resolve().parents[1] / "scripts/update_snapshot_pin.py"
)
updater = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(updater)

CONFIG = """paper_snapshot_ref: str | None = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
paper_manifest_sha256: str | None = (
    "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"
)
"""


def test_update_snapshot_pin_changes_both_values_atomically(tmp_path):
    config = tmp_path / "config.py"
    config.write_text(CONFIG, encoding="utf-8")

    changed = updater.update_pin(config, "b" * 40, "d" * 64)

    assert changed is True
    result = config.read_text(encoding="utf-8")
    assert 'paper_snapshot_ref: str | None = "' + "b" * 40 + '"' in result
    assert '"' + "d" * 64 + '"' in result


def test_update_snapshot_pin_skips_an_unchanged_manifest(tmp_path):
    config = tmp_path / "config.py"
    config.write_text(CONFIG, encoding="utf-8")

    assert updater.update_pin(config, "b" * 40, "c" * 64) is False
    assert config.read_text(encoding="utf-8") == CONFIG


def test_update_snapshot_pin_rejects_mutable_or_malformed_identity(tmp_path):
    config = tmp_path / "config.py"
    config.write_text(CONFIG, encoding="utf-8")

    with pytest.raises(ValueError, match="lowercase SHA"):
        updater.update_pin(config, "main", "d" * 64)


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
