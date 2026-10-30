import json
from pathlib import Path

import pytest

from confpapers import schema, stats
from confpapers.dataset import FIELDS
from confpapers.validate import validate

from conftest import SAMPLE, make_record, write_dataset

SCHEMA_FILE = Path(__file__).resolve().parents[1] / "schema" / "paper.schema.json"


def test_sample_dataset_is_valid(data_root):
    report = validate(data_root)
    assert report.ok, report.errors
    assert report.papers == len(SAMPLE) and report.files == 3


def _rewrite(path: Path, transform):
    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in transform(lines)), encoding="utf-8", newline="\n")


@pytest.mark.parametrize("transform, message", [
    (lambda rs: [dict(rs[0], track="Findings")] + rs[1:], "track 'Findings' not allowed"),
    (lambda rs: [dict(rs[0], abstract="")] + rs[1:], "abstract must be null"),
    (lambda rs: list(reversed(rs)), "not sorted"),
    (lambda rs: rs + [rs[0]], "duplicate id"),
    (lambda rs: [{k: v for k, v in rs[0].items() if k != "doi"}] + rs[1:], "missing ['doi']"),
])
def test_validator_catches_problems(data_root, transform, message):
    _rewrite(data_root / "papers" / "iclr" / "2025.jsonl", transform)
    report = validate(data_root)
    assert not report.ok
    assert any(message in error for error in report.errors), report.errors


def test_stale_manifest_is_reported(data_root):
    path = data_root / "papers" / "acl" / "2024.jsonl"
    path.write_text(path.read_text(encoding="utf-8") + json.dumps(make_record(
        id="acl-2024-long.8", venue="ACL", year=2024, title="Zebra", track="Long", presentation=None,
        topic=None, openreview_id=None)) + "\n", encoding="utf-8", newline="\n")
    report = validate(data_root)
    assert any("manifest is stale" in error for error in report.errors)
    stats.write_manifest(data_root, stats.compute_manifest(data_root, stats.load_manifest(data_root)))
    assert validate(data_root).ok


def test_json_schema_matches_python_rules():
    spec = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    assert spec["required"] == list(FIELDS) and list(spec["properties"]) == list(FIELDS)
    allowed = {track for tracks in schema.TRACKS.values() for track in tracks}
    assert set(spec["properties"]["track"]["enum"]) == allowed
    per_venue = {rule["if"]["properties"]["venue"]["const"]: set(rule["then"]["properties"]["track"]["enum"])
                 for rule in spec["allOf"]}
    assert per_venue == {venue: set(tracks) for venue, tracks in schema.TRACKS.items()}


def test_json_schema_accepts_sample_and_rejects_bad_records():
    jsonschema = pytest.importorskip("jsonschema")
    validator = jsonschema.Draft202012Validator(json.loads(SCHEMA_FILE.read_text(encoding="utf-8")))
    for record in SAMPLE:
        assert not list(validator.iter_errors(record)), record["id"]
    assert list(validator.iter_errors(dict(SAMPLE[2], track="Main")))       # ACL has no "Main" track
    assert list(validator.iter_errors(dict(SAMPLE[0], openreview_id="2025-Oral--7534-a5745671")))


def test_real_data_sample_matches_json_schema():
    """Spot-check the shipped data against the JSON Schema (full validation runs in CI)."""
    jsonschema = pytest.importorskip("jsonschema")
    validator = jsonschema.Draft202012Validator(json.loads(SCHEMA_FILE.read_text(encoding="utf-8")))
    files = sorted((SCHEMA_FILE.parents[1] / "data" / "papers").glob("*/*.jsonl"))
    if not files:
        pytest.skip("no data files")
    for path in files:
        with path.open(encoding="utf-8") as fh:
            for number, line in enumerate(fh):
                if number % 50:
                    continue
                record = json.loads(line)
                errors = [e.message for e in validator.iter_errors(record)]
                assert not errors, (path.name, record["id"], errors)


def test_write_dataset_helper_roundtrip(tmp_path):
    root = write_dataset(tmp_path / "d", SAMPLE[:1])
    manifest = stats.load_manifest(root)
    assert manifest["totals"]["papers"] == 1 and manifest["files"][0]["path"] == "papers/iclr/2025.jsonl"
