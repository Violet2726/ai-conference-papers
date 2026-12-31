import json
from pathlib import Path

import pytest
from conftest import SAMPLE, make_record, write_dataset

from paperdata.pipeline import schema, stats
from paperdata.pipeline.dataset import EDITIONS, FIELDS, VENUES
from paperdata.pipeline.validate import validate

SCHEMA_FILE = Path(__file__).resolve().parents[1] / "paperdata/schema" / "paper.schema.json"


def test_sample_dataset_is_valid(data_root):
    report = validate(data_root)
    assert report.ok, report.errors
    assert report.papers == len(SAMPLE) and report.files == 3


def _rewrite(path: Path, transform):
    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    path.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in transform(lines)),
        encoding="utf-8",
        newline="\n",
    )


@pytest.mark.parametrize(
    "transform, message",
    [
        (lambda rs: [dict(rs[0], track="Findings")] + rs[1:], "track 'Findings' not allowed"),
        (lambda rs: [dict(rs[0], abstract="")] + rs[1:], "abstract must be null"),
        (lambda rs: list(reversed(rs)), "not sorted"),
        (lambda rs: rs + [rs[0]], "duplicate id"),
        (lambda rs: [{k: v for k, v in rs[0].items() if k != "doi"}] + rs[1:], "missing ['doi']"),
    ],
)
def test_validator_catches_problems(data_root, transform, message):
    _rewrite(data_root / "papers" / "iclr" / "2025.jsonl", transform)
    report = validate(data_root)
    assert not report.ok
    assert any(message in error for error in report.errors), report.errors


def test_stale_manifest_is_reported(data_root):
    path = data_root / "papers" / "acl" / "2024.jsonl"
    path.write_text(
        path.read_text(encoding="utf-8")
        + json.dumps(
            make_record(
                id="acl-2024-long.8",
                venue="ACL",
                year=2024,
                title="Zebra",
                track="Long",
                presentation=None,
                topic=None,
                openreview_id=None,
                url="https://aclanthology.org/2024.acl-long.8/",
            )
        )
        + "\n",
        encoding="utf-8",
        newline="\n",
    )
    report = validate(data_root)
    assert any("manifest is stale" in error for error in report.errors)
    stats.write_manifest(data_root, stats.compute_manifest(data_root, stats.load_manifest(data_root)))
    assert validate(data_root).ok


def test_json_schema_matches_python_rules():
    spec = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    assert spec["required"] == list(FIELDS) and list(spec["properties"]) == list(FIELDS)
    assert spec["properties"]["venue"]["enum"] == list(VENUES.values())
    allowed = {track for tracks in schema.TRACKS.values() for track in tracks}
    assert set(spec["properties"]["track"]["enum"]) == allowed
    per_venue = {
        rule["if"]["properties"]["venue"]["const"]: set(rule["then"]["properties"]["track"]["enum"])
        for rule in spec["allOf"]
    }
    assert per_venue == {venue: set(tracks) for venue, tracks in schema.TRACKS.items()}


def test_complete_snapshot_requires_scheduled_editions(data_root):
    report = validate(data_root, complete=True)
    assert "missing scheduled edition: ICCV 2025" in report.errors
    assert "missing scheduled edition: ACM MM 2026" in report.errors
    assert not any("ICCV 2024" in error or "ICCV 2026" in error for error in report.errors)


def test_validator_rejects_off_cycle_files_and_invalid_utf8(tmp_path):
    root = write_dataset(tmp_path / "data", [make_record(id="iccv-2024-1", venue="ICCV", year=2024)])
    path = root / "papers" / "iccv" / "2024.jsonl"
    path.write_bytes(b"\xff\n")
    errors = validate(root).errors
    assert any("has no 2024 edition" in error for error in errors)
    assert any("utf-8" in error for error in errors)


def test_validator_checks_doi_duplicates(data_root):
    path = data_root / "papers" / "iclr" / "2025.jsonl"
    _rewrite(
        path,
        lambda records: [
            dict(r, doi="10.1111/" + suffix) for r, suffix in zip(records, ("AbC", "abc"), strict=True)
        ],
    )
    assert any("duplicate doi" in error for error in validate(data_root).errors)


def test_json_schema_accepts_sample_and_rejects_bad_records():
    jsonschema = pytest.importorskip("jsonschema")
    validator = jsonschema.Draft202012Validator(json.loads(SCHEMA_FILE.read_text(encoding="utf-8")))
    for record in SAMPLE:
        assert not list(validator.iter_errors(record)), record["id"]
    assert list(validator.iter_errors(dict(SAMPLE[2], track="Main")))  # ACL has no "Main" track
    assert list(validator.iter_errors(dict(SAMPLE[0], openreview_id="2025-Oral--7534-a5745671")))


def test_bundled_release_matches_schemas(monkeypatch):
    import jsonschema

    from confpapers import Catalog
    from confpapers.schema import MANIFEST, PAPER

    monkeypatch.delenv("CONFPAPERS_HOME", raising=False)
    from paperdata.snapshot import PIN

    with Catalog.open(PIN["snapshot"]) as db:
        jsonschema.validate(db._store.manifest, MANIFEST)
        validator = jsonschema.Draft202012Validator(PAPER)
        assert db._store.size == sum(entry["records"] for entry in EDITIONS.values())
        for i in range(0, db._store.size, 53):
            validator.validate(db._store.record(i, True))


def test_write_dataset_helper_roundtrip(tmp_path):
    root = write_dataset(tmp_path / "d", SAMPLE[:1])
    manifest = stats.load_manifest(root)
    assert (
        manifest["totals"]["papers"] == 1 and manifest["files"][0]["path"] == "papers/iclr/2025.jsonl"
    )
