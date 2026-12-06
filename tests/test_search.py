import io
import json
import re

import pytest

import confpapers
from confpapers import dataset, formats, index
from confpapers.cli import main

from conftest import make_record, write_dataset


def titles(results):
    return [r["title"] for r in results]


def test_load_and_get(data_root):
    assert len(confpapers.load()) == 4
    assert titles(confpapers.load("ICLR", 2025)) == ["Diffusion Models for Protein Design", "Language Agents with Long-Term Memory"]
    assert confpapers.load(["acl", "AAAI"], "2023-2024")[0]["venue"] == "ACL"
    assert confpapers.get("acl-2024-long.7")["authors"] == ["Grace Hopper"]
    assert confpapers.get("acl-2024-long.999") is None


def test_ranking_prefers_title_matches(data_root):
    results = confpapers.search("agents")
    # Porter stemming: "agents" also matches "agent"; title hits rank above the abstract-only hit.
    assert titles(results)[-1] == "Diffusion Models for Protein Design"
    assert len(results) == 3
    assert results[0]["score"] >= results[1]["score"] >= results[2]["score"]


def test_filters_and_operators(data_root):
    assert titles(confpapers.search("agents", venue="ACL")) == ["Tool Use Agents for Question Answering"]
    assert titles(confpapers.search(["tool", "memory"])) == []
    assert len(confpapers.search(["tool", "memory"], any_term=True)) == 2
    assert titles(confpapers.search("long-term memory")) == ["Language Agents with Long-Term Memory"]
    assert titles(confpapers.search("protei*")) == ["Diffusion Models for Protein Design"]
    assert titles(confpapers.search(presentation="oral")) == ["Diffusion Models for Protein Design"]
    assert titles(confpapers.search(topic="uncertainty")) == ["Planning Under Uncertainty"]
    assert titles(confpapers.search(author="hopper")) == ["Tool Use Agents for Question Answering"]
    assert titles(confpapers.search("agents NOT tools", raw=True, venue="ICLR")) == [
        "Language Agents with Long-Term Memory", "Diffusion Models for Protein Design"]
    with pytest.raises(ValueError):
        confpapers.search('"unbalanced', raw=True)


def test_like_fallback_without_fts5(data_root, monkeypatch, tmp_path):
    monkeypatch.setattr(index, "fts5_available", lambda: False)
    results = index.search("agents", index=tmp_path / "plain.sqlite")
    assert titles(results)[0] in {"Language Agents with Long-Term Memory", "Tool Use Agents for Question Answering"}
    assert len(results) == 3


def test_index_rebuilds_when_data_changes(data_root):
    path = index.ensure_index()
    stamp = path.stat().st_mtime_ns
    assert index.ensure_index() == path and path.stat().st_mtime_ns == stamp
    target = data_root / "papers" / "acl" / "2024.jsonl"
    target.write_text(target.read_text(encoding="utf-8").replace("Tool Use", "Tool-Use"), encoding="utf-8", newline="\n")
    index.ensure_index()
    assert titles(confpapers.search("tool-use")) == ["Tool-Use Agents for Question Answering"]


def test_output_formats(data_root):
    records = confpapers.search("agents", venue="ACL")
    out = io.StringIO()
    formats.write(records, "bib", out)
    assert f"@inproceedings{{{formats.bibtex_key(records[0])}," in out.getvalue()
    assert formats.bibtex_key(records[0]) == "p" + records[0]["id"].encode("utf-8").hex()
    assert "doi = {10.18653/v1/2024.acl-long.7}" in out.getvalue()
    out = io.StringIO()
    formats.write(records, "csv", out)
    header, row = out.getvalue().splitlines()[:2]
    assert header.startswith("id,venue,year,title,authors") and "Grace Hopper" in row
    out = io.StringIO()
    formats.write(records, "md", out)
    assert out.getvalue().startswith("- [Tool Use Agents for Question Answering](https://aclanthology.org/")


def test_bibtex_keys_are_stable_across_subsets_and_order():
    first = make_record(id="neurips-2026-FEc497vZlM", venue="NeurIPS", year=2026,
                        title="Same title", authors=["Liu, Ada"])
    second = make_record(id="neurips-2026-wkb5E1ietO", venue="NeurIPS", year=2026,
                         title="Same title", authors=["Liu, Ada"])
    def keys(records):
        output = io.StringIO()
        formats.write(records, "bib", output)
        return re.findall(r"@inproceedings\{([^,]+),", output.getvalue())
    first_keys = dict(zip([first["id"], second["id"]], keys([first, second])))
    reverse_keys = dict(zip([second["id"], first["id"]], keys([second, first])))
    assert first_keys == reverse_keys
    assert first_keys == {record["id"]: "p" + record["id"].encode("utf-8").hex() for record in [first, second]}


def test_bibtex_escapes_prose_but_preserves_latex_math():
    assert formats._bib_escape(r"R&D_50% #1 $x_1$ \(y_2\) \begin{aligned}a&b\end{aligned}") == \
        r"R\&D\_50\% \#1 $x_1$ \(y_2\) \begin{aligned}a&b\end{aligned}"


def test_cli_search_jsonl(data_root, capsys):
    assert main(["search", "memory", "-f", "jsonl"]) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert [json.loads(line)["id"] for line in lines] == ["iclr-2025-AbCdEfGhIj"]


def test_cli_rejects_unknown_venue(data_root):
    with pytest.raises(SystemExit):
        main(["search", "x", "-v", "ECCV"])


def test_new_venue_filters_and_ids(data_root, capsys):
    records = [
        make_record(id="acmmm-2025-1", venue="ACM MM", title="Multimedia Retrieval", openreview_id=None),
        make_record(id="cvpr-2025-1", venue="CVPR", title="Image Retrieval", openreview_id=None),
    ]
    write_dataset(data_root, records)
    assert confpapers.load("acm mm,cvpr", 2025) == records[::-1]
    assert confpapers.get("acmmm-2025-1") == records[0]
    assert confpapers.load("ICCV", "2024,2026") == []
    assert confpapers.facets("track", venue=["ACM MM", "CVPR"]) == [("Main", 2)]
    assert main(["search", "retrieval", "-v", "ACM MM", "-f", "bib"]) == 0
    assert "Proceedings of the ACM International Conference on Multimedia" in capsys.readouterr().out


def test_remote_shard_must_match_manifest_checksum(tmp_path, monkeypatch):
    from io import BytesIO

    monkeypatch.setattr(dataset.urllib.request, "urlopen", lambda *_args, **_kwargs: BytesIO(b"incomplete"))
    target = tmp_path / "acmmm" / "2025.jsonl"
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        dataset._download("https://example.org/acmmm/2025.jsonl", target, "0" * 64)
    assert not target.exists()
    assert not list(target.parent.iterdir())
