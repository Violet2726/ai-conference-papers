"""Acceptance for the local evaluation protocol, independent of the model."""

import json
from pathlib import Path

import pymupdf
import pytest
from scripts import review_study as study
from scripts.benchmark_checkpoint import file_digest
from scripts.test_support import PUBLIC_PAPERS


def test_questions_never_request_unavailable_source_pages():
    plan = Path(__file__).parents[2] / "docs/review-questions.json"
    questions = json.loads(plan.read_bytes())
    for name, items in questions.items():
        sample = PUBLIC_PAPERS[name]
        pages = sample["pages"]
        start, end = (
            (1, sample["source_pages"]) if pages == "all" else (pages["first"], pages["last"])
        )
        assert items
        for item in items:
            assert item["dimension"] in study.DIMENSIONS and item["question"].strip()
            assert item["pages"] and all(start <= p <= end for p in item["pages"])


def pdf(path, lines):
    with pymupdf.open() as doc:
        for line in lines:
            doc.new_page(width=220, height=150).insert_text((25, 30), line)
        doc.save(path)
    return file_digest(path)


def test_blind_review_checks_receipts_mapping_and_the_complete_reading(tmp_path, monkeypatch):
    source = tmp_path / "publisher.pdf"
    digest = pdf(source, ["first", "second", "third"])
    sample = {
        **PUBLIC_PAPERS["range"],
        "sha256": digest,
        "source_bytes": source.stat().st_size,
        "source_pages": 3,
        "pages": {"first": 2, "last": 3},
    }
    monkeypatch.setitem(PUBLIC_PAPERS, "range", sample)
    inputs = [tmp_path / "private-run-one", tmp_path / "private-run-two"]
    for run, word in zip(inputs, ["earlier", "later"], strict=True):
        run.mkdir()
        hashes = {
            k: pdf(run / f"replay-{k}.pdf", [word + " 2", word + " 3"])
            for k in ("monolingual", "bilingual")
        }
        study._save(
            run / "replay.json",
            dict(
                mode="offline-replay",
                paper=sample["paper"],
                source_sha256=digest,
                reused=2,
                checkpoint_sha256="e" * 64,
                pdf_sha256=hashes,
                quality=dict(
                    page_mapping=[
                        dict(source_page=2, output_page=1),
                        dict(source_page=3, output_page=2),
                    ],
                    coverage=dict(required=1, verified=0),
                    level="review",
                    semantic_review="not_performed",
                    reasons=[dict(code="possible_untranslated", source_pages=[3])],
                ),
            ),
        )
    q = [dict(dimension="omission", pages=[3], question="Is the qualification present?")]
    root = tmp_path / "result"
    with pytest.raises(ValueError, match="outside"):
        study.prepare("range", source, inputs, [dict(q[0], pages=[1])], root)
    study.prepare("range", source, inputs, q, root)
    folder = root / "packet"
    assert (folder / "p3-source.txt").read_text().strip() == "third"
    assert {(folder / f"p3-{s}.txt").read_text().strip() for s in study.SIDES} == {
        "earlier 3",
        "later 3",
    }
    assert "private-run" not in (folder / "SOURCES.txt").read_text()
    answers = study._load(root / "answers.json")
    assert "possible_untranslated" not in json.dumps(answers)
    answers.update(reviewer="ai", previously_seen=True)
    with pytest.raises(ValueError, match="original"):
        study.report(root, answers)
    row = answers["findings"][0]
    row.update(source="A qualified result.", A=dict(verdict="major", evidence="Qualifier missing."))
    with pytest.raises(ValueError, match="Both"):
        study.report(root, answers)
    row["B"] = dict(verdict="uncertain", evidence="Scope unclear.")
    report = study.report(root, answers)
    assert report["counts"]["B"]["omission"] == {"uncertain": 1}
    assert report["studies"]["A"]["usage"] == dict(model_requests=0, total_tokens=0, reused=2)
    assert report["studies"]["B"]["semantic_review"] == "not_performed"
    assert report["studies"]["B"]["warnings"][0]["pages"] == [3]
    with pytest.raises(ValueError):
        study.report(root, dict(answers, findings=[]))
    (folder / "p3-B.txt").write_text("different translation")
    with pytest.raises(ValueError, match="changed"):
        study.report(root, answers)
    (inputs[0] / "replay-bilingual.pdf").write_bytes(b"changed")
    with pytest.raises(ValueError, match="receipt"):
        study.prepare("range", source, inputs, q, tmp_path / "bad")
