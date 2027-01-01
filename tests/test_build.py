import gzip
import json

import pytest
from conftest import make_record

from paperdata.pipeline.acquire import BuildError, build, pipeline
from paperdata.pipeline.dataset import catalog_definitions
from paperdata.pipeline.validate import validate
from tools.schemas import check_embedded


def test_pinned_contract_drift(tmp_path):
    definitions = catalog_definitions()
    bundle = tmp_path / "definitions.json.gz"
    bundle.write_bytes(gzip.compress(json.dumps(definitions).encode()))
    check_embedded(bundle)
    definitions.pop("vectors.json")
    definitions["commands.json"] = {}
    definitions["obsolete.json"] = {}
    bundle.write_bytes(gzip.compress(json.dumps(definitions).encode()))
    with pytest.raises(SystemExit, match=r"commands\.json, obsolete\.json, vectors\.json"):
        check_embedded(bundle)


def test_build_skips_off_cycle_editions_and_reports_missing_results(tmp_path, monkeypatch):
    source = "https://openaccess.thecvf.com/ICCV2023?day=all"
    raw = tmp_path / "source.html"
    raw.write_text("<html></html>", encoding="utf-8")
    calls = []

    def collect(slug, years, fetcher, log):
        calls.append((slug, years))
        if years == [2023]:
            fetcher.used[source] = raw
            record = make_record(
                id="iccv-2023-Sample",
                venue="ICCV",
                year=2023,
                openreview_id=None,
                url="https://openaccess.thecvf.com/content/ICCV2023/html/Sample.html",
            )
            return {2023: ([record], [source])}
        return {}

    monkeypatch.setattr(pipeline, "_collect", collect)
    root = tmp_path / "data"
    with pytest.raises(BuildError, match="ICCV 2025: no records"):
        build("ICCV", "2023-2026", data_root=root, log=lambda _: None)
    assert calls == [("iccv", [2023]), ("iccv", [2025])]
    assert sorted(p.name for p in (root / "papers" / "iccv").iterdir()) == ["2023.jsonl"]
    assert validate(root).ok
    assert build("ICCV", 2024, data_root=root, log=lambda _: None)["totals"]["papers"] == 1
