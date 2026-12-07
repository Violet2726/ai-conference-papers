from concurrent.futures import ThreadPoolExecutor

import hashlib
import io
import json
import os
import re
import time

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
    assert "  title = {Tool Use Agents for Question Answering}," in out.getvalue()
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


def test_bibtex_writer_wraps_fields_once_and_keeps_math():
    title = "R&D_50% $x_1$ \\begin{aligned}a&b\\end{aligned}"
    record = make_record(id="sigir-2024-bibtest", venue="SIGIR", year=2024, title=title, authors=["Ada R&D"])
    out = io.StringIO()
    formats.write([record], "bib", out)
    assert "  title = {R\\&D\\_50\\% $x_1$ \\begin{aligned}a&b\\end{aligned}}," in out.getvalue()
    assert "  author = {Ada R\\&D}," in out.getvalue()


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


def test_mutable_remote_refreshes_manifest_after_same_count_correction(tmp_path, monkeypatch):
    from io import BytesIO

    old_shards = {
        "papers/icml/2025.jsonl": (json.dumps({"title": "old ICML record"}) + "\n").encode(),
        "papers/acl/2024.jsonl": (json.dumps({"title": "old ACL record"}) + "\n").encode(),
    }
    new_shards = {
        "papers/icml/2025.jsonl": (json.dumps({"title": "corrected ICML record"}) + "\n").encode(),
        "papers/acl/2024.jsonl": (json.dumps({"title": "corrected ACL record"}) + "\n").encode(),
    }

    def document(shards):
        return json.dumps({"files": [
            {"path": path, "sha256": hashlib.sha256(shard).hexdigest(), "papers": 1}
            for path, shard in shards.items()
        ]}).encode()

    old_manifest, new_manifest = document(old_shards), document(new_shards)
    responses = [old_manifest, new_shards["papers/icml/2025.jsonl"], new_manifest,
                 new_shards["papers/icml/2025.jsonl"], new_shards["papers/acl/2024.jsonl"]]
    urls = []

    def urlopen(request, **_kwargs):
        urls.append(request.full_url)
        return BytesIO(responses.pop(0))

    monkeypatch.setattr(dataset, "local_data_dir", lambda: None)
    monkeypatch.setattr(dataset, "cache_dir", lambda: tmp_path)
    monkeypatch.setattr(dataset, "remote_base", lambda: "https://example.test/data")
    monkeypatch.setattr(dataset.urllib.request, "urlopen", urlopen)
    monkeypatch.setenv("CONFPAPERS_REF", "main")

    records = dataset.load()
    assert [record["title"] for record in records] == ["corrected ICML record", "corrected ACL record"]
    assert len(urls) == 5 and urls[0].endswith("manifest.json") and urls[2].endswith("manifest.json")
    assert not responses


def test_fixed_remote_revision_does_not_follow_mismatching_mutable_bytes(tmp_path, monkeypatch):
    from io import BytesIO

    shard = b'{"id":"acl-2024-old"}\n'
    manifest_bytes = json.dumps({"files": [{
        "path": "papers/acl/2024.jsonl",
        "sha256": hashlib.sha256(b"different bytes").hexdigest(),
        "papers": 1,
    }]}).encode()
    responses = [manifest_bytes, shard]

    def urlopen(_request, **_kwargs):
        return BytesIO(responses.pop(0))

    monkeypatch.setattr(dataset, "local_data_dir", lambda: None)
    monkeypatch.setattr(dataset, "cache_dir", lambda: tmp_path)
    monkeypatch.setattr(dataset, "remote_base", lambda: "https://example.test/data")
    monkeypatch.setattr(dataset.urllib.request, "urlopen", urlopen)
    monkeypatch.setenv("CONFPAPERS_REF", "0123456789abcdef0123456789abcdef01234567")

    with pytest.raises(ValueError, match="upstream data changed"):
        dataset.data_files("ACL", 2024)
    assert not responses


def test_cached_remote_snapshot_is_available_offline(tmp_path, monkeypatch):
    monkeypatch.setattr(dataset, "local_data_dir", lambda: None)
    monkeypatch.setattr(dataset, "cache_dir", lambda: tmp_path)
    monkeypatch.setattr(dataset, "remote_base", lambda: "https://example.test/data")
    monkeypatch.setenv("CONFPAPERS_REF", "main")
    remote = dataset._remote_dir()
    content = b'{"id":"acl-2024-cached","title":"cached"}\n'
    entry_path = "papers/acl/2024.jsonl"
    target = remote / entry_path
    target.parent.mkdir(parents=True)
    target.write_bytes(content)
    manifest_path = remote / "manifest.json"
    manifest_path.write_text(json.dumps({"files": [{
        "path": entry_path, "sha256": hashlib.sha256(content).hexdigest(), "papers": 1,
    }]}), encoding="utf-8")
    old = time.time() - 2 * 86400
    os.utime(manifest_path, (old, old))
    def offline(*_args, **_kwargs):
        raise OSError("offline")

    monkeypatch.setattr(dataset.urllib.request, "urlopen", offline)
    assert dataset.load("ACL", 2024)[0]["title"] == "cached"


def test_slow_reader_stays_on_one_remote_manifest_snapshot(tmp_path, monkeypatch):
    from io import BytesIO

    old_shards = {
        "papers/icml/2025.jsonl": b'{"id":"icml-2025-old","title":"old ICML"}\n',
        "papers/acl/2024.jsonl": b'{"id":"acl-2024-old","title":"old ACL"}\n',
    }
    new_shards = {
        "papers/icml/2025.jsonl": b'{"id":"icml-2025-new","title":"new ICML"}\n',
        "papers/acl/2024.jsonl": b'{"id":"acl-2024-new","title":"new ACL"}\n',
    }

    def document(shards):
        return json.dumps({"files": [
            {"path": path, "sha256": hashlib.sha256(content).hexdigest(), "papers": 1}
            for path, content in shards.items()
        ]}).encode()

    responses = [document(old_shards), *old_shards.values(), document(new_shards), *new_shards.values()]

    def urlopen(_request, **_kwargs):
        return BytesIO(responses.pop(0))

    monkeypatch.setattr(dataset, "local_data_dir", lambda: None)
    monkeypatch.setattr(dataset, "cache_dir", lambda: tmp_path)
    monkeypatch.setattr(dataset, "remote_base", lambda: "https://example.test/data")
    monkeypatch.setattr(dataset.urllib.request, "urlopen", urlopen)
    monkeypatch.setenv("CONFPAPERS_REF", "main")

    slow_reader = dataset.iter_papers()
    assert next(slow_reader)["title"] == "old ICML"
    assert dataset.manifest(refresh=True)["files"]
    assert [paper["title"] for paper in dataset.load()] == ["new ICML", "new ACL"]
    assert [paper["title"] for paper in slow_reader] == ["old ACL"]
    assert not responses


def test_concurrent_remote_reads_publish_complete_shards(tmp_path, monkeypatch):
    from io import BytesIO

    content = b'{"id":"acl-2024-concurrent","title":"complete"}\n'
    manifest_bytes = json.dumps({"files": [{
        "path": "papers/acl/2024.jsonl", "sha256": hashlib.sha256(content).hexdigest(), "papers": 1,
    }]}).encode()
    monkeypatch.setattr(dataset, "local_data_dir", lambda: None)
    monkeypatch.setattr(dataset, "cache_dir", lambda: tmp_path)
    monkeypatch.setattr(dataset, "remote_base", lambda: "https://example.test/data")
    monkeypatch.setenv("CONFPAPERS_REF", "main")

    def urlopen(request, **_kwargs):
        return BytesIO(manifest_bytes if request.full_url.endswith("manifest.json") else content)

    monkeypatch.setattr(dataset.urllib.request, "urlopen", urlopen)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: dataset.data_files("ACL", 2024), range(2)))
    assert results[0] == results[1]
    assert results[0][0].read_bytes() == content
    assert dataset._sha256(results[0][0]) == hashlib.sha256(content).hexdigest()
