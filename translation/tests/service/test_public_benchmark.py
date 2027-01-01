"""Study safety checks are independent of model quality."""

import json
from types import SimpleNamespace

import pytest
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


def test_all_source_checks_precede_inference(tmp_path, monkeypatch):
    def changed_document(cmd, **kwargs):
        cmd[cmd.index("--output") + 1].write_bytes(b"another PDF")

    monkeypatch.setattr(study.subprocess, "run", changed_document)
    monkeypatch.setattr(study, "run", lambda _: pytest.fail("unverified source"))
    args = settings(tmp_path)
    with pytest.raises(ValueError, match="authorized edition"):
        study.evaluate(args)
    assert not args.output.exists()


@pytest.mark.parametrize("failure", [True, False])
def test_group_inference_preserves_attribution_and_never_retries_a_task(
    tmp_path, monkeypatch, failure
):
    args = settings(tmp_path)
    requested, prepared = [], []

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

    monkeypatch.setattr(study, "download", lambda sample, dest: prepared.append(sample["sha256"]))
    monkeypatch.setattr(study, "run", record)

    def compare(original, mono, bilingual, first):
        sample = study.PUBLIC_PAPERS[original.stem]
        pages = sample["pages"]
        last = sample["source_pages"] if pages == "all" else pages["last"]
        side = dict(
            blank=False,
            text_equal=True,
            word_boundaries_equal=True,
            max_channel_delta=0,
            sum_pixel_delta=0,
        )
        return [
            dict(source_page=i, original=side, translation=side) for i in range(first, last + 1)
        ]

    monkeypatch.setattr(study, "compare_editions", compare)
    if failure:
        with pytest.raises(SystemExit, match="Failed public cases"):
            study.evaluate(args)
    else:
        study.evaluate(args)
    assert requested == list(study.HOLDOUT_PAPERS)
    assert len(set(prepared)) == len(requested) >= 2
    assert not set(prepared) & {s["sha256"] for s in study.READER_PAPERS.values()}
    with pytest.raises(ValueError, match="new output"):
        study.evaluate(args)
    assert requested == list(study.HOLDOUT_PAPERS)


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

    monkeypatch.setattr(study, "download", lambda *_: None)
    monkeypatch.setattr(study, "run", record)
    with pytest.raises(ValueError, match="Unexpected output"):
        study.evaluate(args)
