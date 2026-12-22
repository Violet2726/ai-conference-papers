import pymupdf

from scisvc.errors import ServiceError
from scisvc.worker import (
    _EngineErrorCapture,
    _merge_part_outputs,
)


def test_failed_split_merge_recovers_from_part_outputs(tmp_path):
    # Real DPO run: BabelDOC's split merger logged its exception and
    # returned None for one output after a complete 27-page
    # translation, and the task failed OUTPUT_MISSING with no
    # evidence. The part PDFs are complete on disk; concatenating
    # them rebuilds the merged output.
    work = tmp_path / "work" / "source"
    for index, pages in ((0, 20), (1, 7)):
        part_dir = work / f"part_{index}_output"
        part_dir.mkdir(parents=True)
        name = (
            f"input.part{index}.zh-CN.mono.pdf"
            if index == 0
            else f"input.part{index}.no_watermark.zh-CN.mono.pdf"
        )
        with pymupdf.open() as document:
            for page_number in range(pages):
                page = document.new_page()
                page.insert_text((60, 100), f"part {index} page {page_number}")
            document.save(part_dir / name)
    merged = _merge_part_outputs(
        tmp_path / "work", tmp_path / "output", "monolingual", "source", "zh-CN"
    )
    assert merged is not None and merged.name == "source.zh-CN.mono.pdf"
    with pymupdf.open(merged) as document:
        assert document.page_count == 27
        assert "part 0 page 0" in document[0].get_text()
        assert "part 1 page 6" in document[26].get_text()
    # A kind with no part files, and a single-part layout, do not
    # fabricate an output.
    assert (
        _merge_part_outputs(tmp_path / "work", tmp_path / "output", "bilingual", "source", "zh-CN")
        is None
    )


def test_engine_error_capture_keeps_babeldoc_error_records():
    import logging

    capture = _EngineErrorCapture()
    logger = logging.getLogger("babeldoc.test_capture")
    logger.addHandler(capture)
    try:
        logger.error("Error merging monolingual PDFs: boom")
        logger.warning("not an error")
    finally:
        logger.removeHandler(capture)
    assert capture.records == ["TRANSLATION_FAILED"]


def _run_worker_with_engine_error(tmp_path, monkeypatch, capsys, *, with_parts):
    # Controlled engine: yields the merge-stage error event the real
    # DPO run produced at Save PDF 99.1%, after logging through the
    # babeldoc logger. parse_only keeps provider/translator out; the
    # recovery and evidence paths under test are shared.
    import asyncio
    import json
    import logging

    import scisvc.worker as worker

    job = tmp_path / "job"
    (job / "output").mkdir(parents=True)
    (job / "work").mkdir()
    with pymupdf.open() as document:
        for _ in range(3):
            page = document.new_page()
            page.insert_text((60, 100), "Source page text for the worker test.")
        document.save(job / "source.pdf")
    if with_parts:
        for index, pages in ((0, 2), (1, 1)):
            part_dir = job / "work" / "source" / f"part_{index}_output"
            part_dir.mkdir(parents=True)
            with pymupdf.open() as document:
                for _ in range(pages):
                    page = document.new_page()
                    page.insert_text((60, 100), "Translated part page.")
                document.save(part_dir / f"input.part{index}.zh-CN.mono.pdf")

    class FakeConfig:
        def __init__(self, **kwargs):
            pass

        @staticmethod
        def create_max_pages_per_part_split_strategy(pages):
            return None

    async def fake_translate(config):
        logging.getLogger("babeldoc").error("Error merging monolingual PDFs: boom")
        yield {"type": "error", "error": "merge failed"}

    monkeypatch.setattr(worker, "TrackingTranslationConfig", FakeConfig)
    monkeypatch.setattr(worker.DocLayoutModel, "load_onnx", staticmethod(lambda: object()))
    monkeypatch.setattr(worker, "async_translate", fake_translate)
    payload = {
        "job_dir": str(job),
        "source_path": str(job / "source.pdf"),
        "output_dir": str(job / "output"),
        "work_dir": str(job / "work"),
        "max_pdf_bytes": 10_000_000,
        "max_pdf_pages": 100,
        "max_output_bytes": 10_000_000,
        "source_language": "en",
        "target_language": "zh-CN",
        "outputs": ["monolingual"],
        "parse_only": True,
    }
    exit_code = asyncio.run(worker.run(payload))
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    return exit_code, events[-1]


def test_engine_error_recovers_from_complete_part_outputs(tmp_path, monkeypatch, capsys):
    exit_code, event = _run_worker_with_engine_error(tmp_path, monkeypatch, capsys, with_parts=True)
    assert exit_code == 0
    assert event["type"] == "complete"
    metrics = event["metrics"]
    assert metrics["output_recovered_from_parts"] == ["monolingual"]
    assert metrics["recovered_after_engine_failure"] == "TRANSLATION_FAILED"
    assert metrics["engine_error_type"] == "engine_event"
    assert metrics["engine_error_log"] == ["TRANSLATION_FAILED"]


def test_engine_error_without_parts_keeps_error_evidence(tmp_path, monkeypatch, capsys):
    exit_code, event = _run_worker_with_engine_error(
        tmp_path, monkeypatch, capsys, with_parts=False
    )
    assert exit_code == 2
    assert event["type"] == "failed"
    assert event["code"] == "TRANSLATION_FAILED"
    # Evidence collected inside the engine try must reach the failure
    # event; collecting only in finally lost it to the snapshot order.
    assert event["metrics"]["engine_error_type"] == "engine_event"
    assert event["metrics"]["engine_error_log"] == ["TRANSLATION_FAILED"]


def _run_worker_with_post_engine_failure(tmp_path, monkeypatch, capsys, failure):
    # Controlled engine that finishes, then a post-engine step raises:
    # the Adam shape, where tracking inspection threw after Save PDF
    # and the task read as an opaque ENGINE_WORKER_FAILED.
    import asyncio
    import json

    import scisvc.worker as worker

    job = tmp_path / "job"
    (job / "output").mkdir(parents=True)
    (job / "work").mkdir()
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((60, 100), "Source page text for the worker test.")
        document.save(job / "source.pdf")
        document.save(job / "output" / "source.zh-CN.mono.pdf")

    class FakeConfig:
        def __init__(self, **kwargs):
            pass

        @staticmethod
        def create_max_pages_per_part_split_strategy(pages):
            return None

    class FakeResult:
        mono_pdf_path = str(job / "output" / "source.zh-CN.mono.pdf")
        dual_pdf_path = None
        peak_memory_usage = 0

    async def fake_translate(config):
        yield {"type": "finish", "translate_result": FakeResult()}

    def failing_restore(*args, **kwargs):
        raise failure

    monkeypatch.setattr(worker, "TrackingTranslationConfig", FakeConfig)
    monkeypatch.setattr(worker.DocLayoutModel, "load_onnx", staticmethod(lambda: object()))
    monkeypatch.setattr(worker, "async_translate", fake_translate)
    monkeypatch.setattr(worker, "restore_source_links", failing_restore)
    payload = {
        "job_dir": str(job),
        "source_path": str(job / "source.pdf"),
        "output_dir": str(job / "output"),
        "work_dir": str(job / "work"),
        "max_pdf_bytes": 10_000_000,
        "max_pdf_pages": 100,
        "max_output_bytes": 10_000_000,
        "source_language": "en",
        "target_language": "zh-CN",
        "outputs": ["monolingual"],
        "parse_only": True,
    }
    exit_code = asyncio.run(worker.run(payload))
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    return exit_code, events[-1]


def test_post_engine_service_error_reports_code_stage_and_safe_details(
    tmp_path, monkeypatch, capsys
):
    import json

    failure = ServiceError(
        "PROTECTED_CONTENT_MISMATCH",
        "The PDF engine changed a protected formula placeholder.",
        422,
        details={
            "missing_numeric_tokens": {"2010": 1},
            "failed_source_sample": "paper text that must not persist",
        },
    )
    exit_code, event = _run_worker_with_post_engine_failure(tmp_path, monkeypatch, capsys, failure)
    assert exit_code == 2
    assert event["type"] == "failed"
    # The defined terminal code survives instead of collapsing into
    # ENGINE_WORKER_FAILED, with stage and numeric-only details.
    assert event["code"] == "PROTECTED_CONTENT_MISMATCH"
    assert event["error_type"] == "ServiceError"
    worker_failure = event["metrics"]["worker_failure"]
    assert worker_failure["stage"] == "link_restore"
    assert worker_failure["exception_type"] == "ServiceError"
    assert worker_failure["error_code"] == "PROTECTED_CONTENT_MISMATCH"
    assert worker_failure["error_details"] == {"missing_numeric_tokens": {"2010": 1}}
    assert "paper text that must not persist" not in json.dumps(event)


def test_post_engine_unexpected_error_reports_stage(tmp_path, monkeypatch, capsys):
    exit_code, event = _run_worker_with_post_engine_failure(
        tmp_path, monkeypatch, capsys, RuntimeError("boom with paper text")
    )
    assert exit_code == 2
    assert event["code"] == "ENGINE_WORKER_FAILED"
    assert event["error_type"] == "RuntimeError"
    worker_failure = event["metrics"]["worker_failure"]
    assert worker_failure["stage"] == "link_restore"
    assert worker_failure["exception_type"] == "RuntimeError"
    assert "boom" not in str(event)
