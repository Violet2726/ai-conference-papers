"""Study safety checks are independent of model quality."""

import hashlib
import json
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest
from scripts import live_regression
from scripts import public_benchmark as study
from scripts.benchmark_checkpoint import _measure

from scisvc.provider.budget import CompletionUsage


def settings(folder, sample="holdout"):
    return SimpleNamespace(
        sample=sample,
        output=folder / "result",
        model="local",
        port=18847,
        assets=folder,
        bwrap="/usr/bin/bwrap",
    )


def pinned(monkeypatch, name):
    data = b"%PDF-" + name.encode()
    sample = study.PUBLIC_PAPERS[name]
    monkeypatch.setitem(sample, "sha256", hashlib.sha256(data).hexdigest())
    monkeypatch.setitem(sample, "source_bytes", len(data))
    return data


def simulate_publisher(monkeypatch, names):
    inputs = {name: pinned(monkeypatch, name) for name in names}
    prepared = []

    def download(spec, cache):
        prepared.append(spec.digest)
        path = cache / spec.digest
        path.write_bytes(inputs[spec.name])
        return path

    monkeypatch.setattr(study.Download, "fetch", download)
    return prepared


def test_all_source_checks_precede_inference(tmp_path, monkeypatch):
    def changed_document(spec, cache):
        path = cache / spec.digest
        path.write_bytes(b"another PDF")
        return path

    monkeypatch.setattr(study.Download, "fetch", changed_document)
    monkeypatch.setattr(study, "run", lambda _: pytest.fail("unverified source"))
    args = settings(tmp_path)
    with pytest.raises(ValueError, match="authorized edition"):
        study.main(args)
    assert not args.output.exists()


def test_offline_inputs_survive_cache_eviction_and_reject_changed_bytes(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    cache.mkdir()
    names = ["range", "cycles"]
    for name in names:
        data = pinned(monkeypatch, name)
        spec = study.original(name)
        (cache / spec.digest).write_bytes(data)

    def changed(command, **kwargs):
        assert command[1] == "--disable"
        assert command[command.index("--max-time") + 1] == "120"
        assert command[-1] == study.PUBLIC_PAPERS["cycles"]["pdf_url"]
        command[-2].write_bytes(b"x" * len(data))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", lambda *_a, **_kw: pytest.fail("unneeded download"))
    paths = study.sources(names, cache, tmp_path)
    (cache / spec.digest).write_bytes(b"x" * len(data))
    assert paths["cycles"].read_bytes() == data
    monkeypatch.setattr(subprocess, "run", changed)
    with pytest.raises(ValueError, match="digest"):
        study.sources(names, cache, tmp_path)


def test_failed_public_preflight_does_not_load_the_model(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    cache.mkdir(mode=0o700)
    data = pinned(monkeypatch, "article")
    (cache / study.original("article").digest).write_bytes(data)
    monkeypatch.setitem(study.PUBLIC_PAPERS["cycles"], "license", "unverified")
    output = tmp_path / "run"
    monkeypatch.setattr(live_regression, "cache_root", lambda: cache)
    monkeypatch.setattr(os, "umask", lambda _mode: None)
    monkeypatch.setenv("SCISVC_TEST_ASSETS", str(tmp_path))
    monkeypatch.setenv("SCISVC_TEST_BWRAP", sys.executable)
    monkeypatch.setattr(
        sys,
        "argv",
        ["study", str(output), "--engine", "qwen3", "--sample", "article", "cycles"],
    )
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_kw: pytest.fail("unexpected process"))
    monkeypatch.setattr(live_regression, "serve", lambda *_a, **_kw: pytest.fail("model loaded"))
    with pytest.raises(ValueError, match="distribution terms"):
        live_regression.main()
    assert not output.exists()


@pytest.mark.parametrize("failure", [True, False])
def test_group_inference_preserves_attribution_and_never_retries_a_task(
    tmp_path, monkeypatch, failure
):
    args = settings(tmp_path)
    requested = []
    prepared = simulate_publisher(monkeypatch, study.HOLDOUT_PAPERS)

    def record(job):
        assert len(prepared) == len(study.HOLDOUT_PAPERS)
        assert job.only_pdf and job.record_benchmark
        assert job.paper_id is None
        name = job.output.name
        requested.append(name)
        sample = study.HOLDOUT_PAPERS[name]
        source = (job.output / "SOURCES.txt").read_text()
        pages = sample["pages"]
        if pages == "all":
            assert job.pages is None
        else:
            assert job.pages == (pages["first"], pages["last"])
            assert 1 <= pages["first"] <= pages["last"] <= sample["source_pages"]
            assert f"{pages['first']}–{pages['last']}" in source
        if "pdf_url" in sample:
            assert sample["pdf_url"] in source
        if "license_notice" in sample:
            assert sample["license_notice"] in source
        assert all(sample[k] in source for k in ["title", "authors", "url", "license", "copyright"])
        assert not (job.output / "references.json").exists()
        ok = len(requested) > 1 or not failure
        usage = CompletionUsage(116, 40, "complete", 1)
        _measure(sample["sha256"], job.output / "usage-by-purpose.json")(
            "paragraph_batch", 0.7, usage, False
        )
        (job.output / "paper.json").write_text(
            json.dumps(
                {
                    "source_sha256": sample["sha256"],
                    "source_pages": sample["source_pages"],
                    "pages": pages,
                    "quality": {"level": "review", "reasons": []},
                    "status": "succeeded" if ok else "failed",
                    "usage": dict(
                        model_requests=1,
                        unreported_requests=0,
                        prompt_tokens=116,
                        completion_tokens=40,
                    ),
                    "files": {"monolingual": {}, "bilingual": {}} if ok else {},
                }
            )
        )
        return ok

    monkeypatch.setattr(study, "run", record)

    def compare(original, mono, bilingual, first):
        sample = study.PUBLIC_PAPERS[original.stem]
        pages = sample["pages"]
        last = sample["source_pages"] if pages == "all" else pages["last"]
        side = dict(
            blank=False,
            text_equal=True,
            word_boundaries_equal=True,
            navigation=dict(bookmarks_equal=True, missing=0, unexpected=0),
            max_channel_delta=0,
            sum_pixel_delta=0,
        )
        return [
            dict(
                source_page=i,
                original=side,
                translation=side,
                destinations=dict(missing=0, unexpected=0),
            )
            for i in range(first, last + 1)
        ]

    monkeypatch.setattr(study, "compare_editions", compare)
    if failure:
        with pytest.raises(SystemExit, match="Failed public cases"):
            study.main(args)
    else:
        study.main(args)
    assert requested == list(study.HOLDOUT_PAPERS)
    assert len(set(prepared)) == len(requested) >= 2
    assert not set(prepared) & {s["sha256"] for s in study.READER_PAPERS.values()}
    with pytest.raises(ValueError, match="new output"):
        study.main(args)
    assert requested == list(study.HOLDOUT_PAPERS)


@pytest.mark.parametrize("resumed", [True, False])
def test_dispatch_count_includes_summaries_once_and_excludes_checkpoint_hits(
    tmp_path, monkeypatch, resumed
):
    args = settings(tmp_path)
    cases = ["range"] if resumed else ["range", "article"]
    previous = tmp_path / "previous.json" if resumed else None
    summaries = []

    def record(job):
        sample = study.PUBLIC_PAPERS[job.pdf.stem]
        if not job.only_pdf:
            summaries.append(job.pdf.stem)
            for i, _ in enumerate(study.reference_papers(), 1):
                (job.output / f"summary-{i}.json").write_text(
                    json.dumps({"status": "succeeded", "usage": {"model_requests": i}})
                )
        usage = _measure(sample["sha256"], job.output / "usage-by-purpose.json")
        if not resumed:
            usage("paragraph_batch", 0.7, CompletionUsage(116, 40, "complete", 1), False)
        (job.output / "paper.json").write_text(
            json.dumps(
                dict(
                    source_sha256=sample["sha256"],
                    source_pages=sample["source_pages"],
                    pages=sample["pages"],
                    status="succeeded",
                    quality={"level": "review", "reasons": []},
                    usage=dict(
                        model_requests=0 if resumed else 1,
                        unreported_requests=0,
                        prompt_tokens=None if resumed else 116,
                        completion_tokens=None if resumed else 40,
                        reused=7 if resumed else 0,
                    ),
                    files={"monolingual": {}, "bilingual": {}},
                )
            )
        )
        return True

    monkeypatch.setattr(study, "run", record)
    monkeypatch.setattr(study, "compare_editions", lambda *_: [])
    monkeypatch.setattr(study, "editions_match", lambda *_: True)
    count = study.evaluate(
        args, {name: tmp_path / f"{name}.pdf" for name in cases}, previous=previous
    )
    assert summaries == ([] if resumed else ["range"])
    assert count == (
        0 if resumed else 2 + sum(i for i, _ in enumerate(study.reference_papers(), 1))
    )


def test_public_reader_keeps_range_and_rejects_a_missing_edition(tmp_path, monkeypatch):
    args = settings(tmp_path, "range")
    sample = study.READER_PAPERS["range"]

    def record(job):
        assert job.paper_id == sample["paper"]
        assert job.pages == (sample["pages"]["first"], sample["pages"]["last"])
        assert not job.only_pdf and (job.output / "references.json").is_file()
        assert sample["authors"] in (job.output / "SOURCES.txt").read_text()
        (job.output / "paper.json").write_text(
            json.dumps(
                {
                    "source_sha256": sample["sha256"],
                    "source_pages": sample["source_pages"],
                    "pages": sample["pages"],
                    "status": "succeeded",
                    "files": {"monolingual": {}},
                }
            )
        )
        return True

    simulate_publisher(monkeypatch, ["range"])
    monkeypatch.setattr(study, "run", record)
    with pytest.raises(ValueError, match="Unexpected output"):
        study.main(args)
