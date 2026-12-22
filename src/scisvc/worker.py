"""Run one isolated PDF translation job and report bounded evidence over a private pipe."""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import sys
import threading
import time
from pathlib import Path

from babeldoc.docvision.doclayout import DocLayoutModel
from babeldoc.format.pdf.high_level import async_translate

from scisvc.channel import WorkerChannel
from scisvc.classification.figures import FigureTextProvenance
from scisvc.classification.provenance import BibliographyProvenance
from scisvc.classification.surface import DocumentVocabulary
from scisvc.errors import SAFE_ERRORS, ServiceError, classify_engine_error
from scisvc.inspection.coverage import evaluate_coverage
from scisvc.inspection.pages import SourcePages, read_outputs, within
from scisvc.links import restore_source_links
from scisvc.translation.document import (
    _bibliography_spans,
    _document_bibliography_rows,
    _document_figure_rows,
    _document_keyword_rows,
    _document_labels,
)
from scisvc.translation.layout import TextBoxLayoutModel
from scisvc.translation.prompts import ACADEMIC_TRANSLATION_PROMPT
from scisvc.translation.source import _document_punctuation_text, _document_vocabulary
from scisvc.translation.tracking import TrackingTranslationConfig
from scisvc.translation.translator import BoundedOpenAITranslator

_stdout_lock = threading.Lock()


def emit(event: dict) -> None:
    with _stdout_lock:
        sys.stdout.write(json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n")
        sys.stdout.flush()


def fail(
    code: str,
    error_type: str | None = None,
    started_at: float | None = None,
    metrics: dict | None = None,
) -> int:
    event = {"type": "failed", "code": code}
    if error_type and error_type.isascii() and error_type.replace("_", "").isalnum():
        event["error_type"] = error_type[:80]
    if started_at is not None:
        event["metrics"] = {"processing_seconds": round(time.monotonic() - started_at, 3)}
    if metrics:
        event.setdefault("metrics", {}).update(metrics)
    emit(event)
    return 2


def _required_disk_bytes(source_bytes: int, page_count: int) -> int:
    # The engine keeps per-part PDFs, merged outputs, and font-subset
    # intermediates alive at once; a 27-page paper peaked near 150 MB
    # of workspace. Failing here, before any model spend, beats an
    # engine ENOSPC at the final merge after the full translation.
    mib = 1024 * 1024
    return max(256 * mib, source_bytes * 10, page_count * 10 * mib)


class _EngineErrorCapture(logging.Handler):
    """Classify BabelDOC errors without copying source text into diagnostics.

    The engine reports some failures only through its logger and then
    returns a result with a missing output path (the split-result
    merger logs the merge exception and substitutes None). The worker
    runs the root logger at CRITICAL so the stdout protocol stays
    clean, which would otherwise destroy that evidence entirely.
    """

    def __init__(self) -> None:
        super().__init__(level=logging.ERROR)
        self.records: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        if len(self.records) < 8:
            self.records.append(classify_engine_error(record.getMessage()))


def _merge_part_outputs(
    work_dir: Path, output_dir: Path, kind: str, stem: str, lang_out: str
) -> Path | None:
    """Rebuild a merged output from the engine's per-part PDFs.

    Documents over the split threshold are translated in parts and
    merged by BabelDOC; when that merge fails it logs the error and
    returns None for the output even though every part PDF is complete
    on disk under ``part_<i>_output``. Concatenating the parts is the
    whole merge (the upstream step only adds font subsetting), and the
    caller's page-count and coverage gates still verify the result.
    Returns None when the parts are not all present.
    """
    import pymupdf

    suffix = ".mono.pdf" if kind == "monolingual" else ".dual.pdf"
    part_dirs = sorted(
        work_dir.glob("**/part_*_output"),
        key=lambda path: int(path.name.removeprefix("part_").removesuffix("_output")),
    )
    if len(part_dirs) < 2:
        return None
    parts: list[Path] = []
    for part_dir in part_dirs:
        candidates = [
            path
            for path in part_dir.glob(f"*{suffix}")
            if path.is_file() and path.stat().st_size >= 8
        ]
        if len(candidates) != 1:
            return None
        parts.append(candidates[0])
    output_dir.mkdir(parents=True, exist_ok=True)
    merged_path = output_dir / f"{stem}.{lang_out}{suffix}"
    merged = pymupdf.open()
    try:
        for part in parts:
            with pymupdf.open(part) as document:
                merged.insert_pdf(document)
        merged.save(merged_path, garbage=1, deflate=True)
    except Exception:
        merged_path.unlink(missing_ok=True)
        return None
    finally:
        merged.close()
    return merged_path


def _safe_error_details(details: object) -> dict | None:
    """Numeric-only slice of a ServiceError's details for failure events.

    Failure metrics persist with the job record and are returned by
    the API, so they carry structure only -- counts and token tallies,
    never paper text, provider payloads, or credentials. String
    values are dropped wholesale; numeric-token maps (``{"2010": 1}``)
    survive because their keys are the values being tallied.
    """
    if not isinstance(details, dict):
        return None
    safe: dict[str, object] = {}
    for key, value in details.items():
        if not isinstance(key, str):
            continue
        if isinstance(value, bool) or isinstance(value, (int, float)):
            safe[key] = value
        elif isinstance(value, dict) and all(
            isinstance(item_key, str)
            and isinstance(item_value, (int, float))
            and not isinstance(item_value, bool)
            for item_key, item_value in value.items()
        ):
            safe[key] = value
        elif isinstance(value, list) and all(
            isinstance(item, (int, float)) and not isinstance(item, bool) for item in value
        ):
            safe[key] = value
    return safe or None


def _worker_failure_metrics(progress: dict, exc: BaseException) -> dict:
    failure: dict[str, object] = {
        "stage": progress.get("stage", "worker_input"),
        "exception_type": type(exc).__name__,
    }
    if isinstance(exc, ServiceError):
        failure["error_code"] = exc.code
        details = _safe_error_details(exc.details)
        if details:
            failure["error_details"] = details
    return {**progress.get("phase_metrics", {}), "worker_failure": failure}


async def run(payload: dict) -> int:
    progress: dict = {"stage": "worker_input"}
    try:
        return await _run_task(payload, progress)
    except Exception as exc:
        # A ServiceError escaping the task already carries a defined,
        # safe terminal code; reporting it as ENGINE_WORKER_FAILED
        # destroyed exactly the evidence needed to diagnose the run
        # (Adam: PROTECTED_CONTENT_MISMATCH from tracking inspection
        # after Save PDF read as an opaque worker crash). Unknown
        # exceptions stay ENGINE_WORKER_FAILED, now with the stage.
        code = (
            exc.code
            if isinstance(exc, ServiceError) and exc.code in SAFE_ERRORS
            else "ENGINE_WORKER_FAILED"
        )
        logging.critical(
            "worker task failed stage=%s exception=%s code=%s",
            progress.get("stage", "worker_input"),
            type(exc).__name__,
            code,
        )
        return fail(
            code,
            type(exc).__name__,
            progress.get("started_at"),
            _worker_failure_metrics(progress, exc),
        )


async def _run_task(payload: dict, progress_state: dict) -> int:
    import pymupdf

    started_at = time.monotonic()
    worker_cpu_started = time.process_time()
    phase_metrics: dict[str, object] = {}
    # Shared with run()'s failure wrapper so an unexpected exception
    # anywhere below reports the stage it died in, with the usage and
    # phase evidence accumulated so far, instead of a bare
    # ENGINE_WORKER_FAILED with only the exception class name. Named
    # progress_state because the engine loop rebinds ``progress`` to
    # the percent float.
    progress_state.update(stage="preflight", started_at=started_at, phase_metrics=phase_metrics)
    # Evidence that only exists once the engine/translator are running
    # (engine error log, repair diagnostics, glossary adherence) is
    # collected through this holder, registered when those objects
    # exist. failed() must collect before snapshotting phase_metrics:
    # collecting in the engine try's finally is too late for failures
    # raised inside the try, because the return value (and its metrics
    # snapshot) is built before finally runs.
    collect_evidence: list = []

    def failed(code: str, error_type: str | None = None, metrics: dict | None = None) -> int:
        for collect in collect_evidence:
            collect()
        phase_metrics["worker_cpu_seconds"] = round(time.process_time() - worker_cpu_started, 3)
        return fail(code, error_type, started_at, {**phase_metrics, **(metrics or {})})

    job_dir = Path(payload["job_dir"]).resolve()
    source_path = Path(payload["source_path"]).resolve()
    output_dir = Path(payload["output_dir"]).resolve()
    work_dir = Path(payload["work_dir"]).resolve()
    if not all(within(job_dir, p) for p in (source_path, output_dir, work_dir)):
        return failed("INVALID_JOB_PATH")
    if not source_path.is_file() or source_path.stat().st_size > int(payload["max_pdf_bytes"]):
        return failed("INVALID_PDF")

    preflight_started = time.perf_counter()
    document_labels: set[str] = set()
    document_keyword_rows: set[str] = set()
    document_text = ""
    document_vocabulary = DocumentVocabulary()
    document_bibliography_rows = BibliographyProvenance(frozenset(), "", ())
    figure_rows = FigureTextProvenance()
    bibliography_spans: list[tuple[int, int | None]] = []
    try:
        with pymupdf.open(source_path) as document:
            if not document.is_pdf or document.is_encrypted or document.page_count < 1:
                return failed("INVALID_PDF")
            page_count = document.page_count
            if page_count > int(payload["max_pdf_pages"]):
                return failed("PDF_PAGE_LIMIT_EXCEEDED")
            document_labels = _document_labels(document)
            document_keyword_rows = _document_keyword_rows(document)
            try:
                document_text = _document_punctuation_text(document)
            except Exception:
                # Auxiliary punctuation evidence: losing it only means
                # placeholder-absorbed commas rely on the prompt rule.
                document_text = ""
            try:
                document_vocabulary = _document_vocabulary(document)
            except Exception:
                # Auxiliary spacing evidence: losing it only means
                # glued line joins reach the model as extracted.
                document_vocabulary = DocumentVocabulary()
            try:
                document_bibliography_rows = _document_bibliography_rows(document)
            except Exception:
                # Auxiliary routing evidence: losing it falls back to
                # per-row and same-batch classification, never to a
                # failed task.
                document_bibliography_rows = BibliographyProvenance(frozenset(), "", ())
            try:
                figure_rows = _document_figure_rows(document)
            except Exception:
                # Auxiliary attribution evidence: losing it falls
                # back to per-row classification of figure lines,
                # never to a failed task.
                figure_rows = FigureTextProvenance()
            try:
                bibliography_spans = _bibliography_spans(document)
            except Exception:
                # Auxiliary structure evidence: losing it falls back
                # to per-row classification, never to a failed task.
                bibliography_spans = []
    except Exception:
        return failed("INVALID_PDF")

    # The broker has already sliced the PDF. Only these two booleans may convey
    # reference-section context from the preflight process across the selection boundary.
    bibliography_initial_inside = payload.get("starts_in_references") is True
    bibliography_only_selection = payload.get("references_only") is True
    if bibliography_spans:
        phase_metrics["bibliography_spans"] = [
            [heading_page, closing_page] for heading_page, closing_page in bibliography_spans
        ]
        phase_metrics["bibliography_initial_inside"] = bibliography_initial_inside
        phase_metrics["bibliography_only_selection"] = bibliography_only_selection
    phase_metrics["pdf_preflight_seconds"] = round(time.perf_counter() - preflight_started, 3)

    disk_required = _required_disk_bytes(source_path.stat().st_size, page_count)
    disk_free = shutil.disk_usage(job_dir).free
    phase_metrics["disk_free_bytes"] = disk_free
    phase_metrics["disk_required_bytes"] = disk_required
    if disk_free < disk_required:
        return failed("INSUFFICIENT_DISK_SPACE")

    emit({"type": "preflight", "source_pages": page_count})
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    lang_in = payload["source_language"]
    lang_out = payload["target_language"]
    parse_only = bool(payload.get("parse_only", False))
    glossary_enabled = not parse_only
    translator = None
    if not parse_only:
        translator = BoundedOpenAITranslator("broker", lang_in, lang_out, WorkerChannel(emit))
        translator.document_labels = document_labels
        translator.keyword_rows = document_keyword_rows
        translator.document_text = document_text
        translator.document_vocabulary = document_vocabulary
        # Seeded here, from the full document, like labels and keyword
        # rows. Seeding from the layout model never worked: BabelDOC
        # hands it a ModelConfig wrapper with no translator attribute,
        # so provenance stayed empty and merged reference rows reached
        # the model on every real paper.
        translator.document_bibliography_rows = document_bibliography_rows
        translator.bibliography_only_selection = bibliography_only_selection
        # Seeded here and filled by the layout model below: the
        # same registry object reaches translator, layout, and the
        # coverage gate, so all three judge figure attribution on
        # one geometry evidence base.
        translator.figure_rows = figure_rows

    import cv2

    requested_cv_threads = payload.get("opencv_threads")
    if requested_cv_threads is not None:
        try:
            requested_cv_threads = int(requested_cv_threads)
        except (TypeError, ValueError):
            return failed("WORKER_INPUT_INVALID")
        if not 1 <= requested_cv_threads <= 32:
            return failed("WORKER_INPUT_INVALID")
        cv2.setNumThreads(requested_cv_threads)
    phase_metrics["opencv_threads"] = int(cv2.getNumThreads())

    layout_init_started = time.perf_counter()
    engine_errors = _EngineErrorCapture()
    logging.getLogger("babeldoc").addHandler(engine_errors)
    evidence_collected = False

    def collect_engine_evidence() -> None:
        nonlocal evidence_collected
        if evidence_collected:
            return
        evidence_collected = True
        if engine_errors.records:
            phase_metrics["engine_error_log"] = engine_errors.records
        if translator is not None:
            if translator.repair_diagnostics:
                phase_metrics["paragraph_repair_diagnostics"] = translator.repair_diagnostics
            if translator.batch_validation_failures:
                phase_metrics["batch_validation_failures"] = translator.batch_validation_failures
            # Glossary measurement must survive task failure: a run
            # that spent its budget and then failed coverage is
            # exactly where adherence evidence matters, and the
            # success-path metrics below never execute for it.
            phase_metrics["figure_rows_registered"] = translator.figure_rows.registered_rows
            phase_metrics["glossary_status"] = translator.terminology.status
            phase_metrics["glossary_terms"] = translator.terminology.count
            phase_metrics["glossary_builds"] = translator.terminology.builds
            phase_metrics["glossary_entries"] = translator.terminology.entries
            phase_metrics["glossary_adherence"] = translator.terminology.adherence()
            phase_metrics["glossary_review"] = translator.terminology.review

    collect_evidence.append(collect_engine_evidence)
    result = None
    engine_failure: tuple[str, dict] | None = None
    try:
        progress_state["stage"] = "engine"
        layout_model = DocLayoutModel.load_onnx()
        phase_metrics["layout_model_init_seconds"] = round(
            time.perf_counter() - layout_init_started, 3
        )
        # BabelDOC 0.8.1 sets global QPS from the CLI only; ModelGateway is authoritative here.
        config = TrackingTranslationConfig(
            translator=translator,
            term_extraction_translator=translator,
            input_file=source_path,
            lang_in=lang_in,
            lang_out=lang_out,
            doc_layout_model=TextBoxLayoutModel(layout_model, figure_rows=figure_rows),
            output_dir=output_dir,
            working_dir=work_dir,
            no_dual=("bilingual" not in payload.get("outputs", [])),
            no_mono=("monolingual" not in payload.get("outputs", [])),
            use_rich_pbar=False,
            save_auto_extracted_glossary=False,
            pool_max_workers=1,
            term_pool_max_workers=1,
            auto_extract_glossary=glossary_enabled,
            report_interval=0.5,
            ocr_mode="auto",
            # Admit short prose labels; the row classifier and completeness
            # gate still preserve identifiers and reject untranslated words.
            min_text_length=3,
            split_strategy=TrackingTranslationConfig.create_max_pages_per_part_split_strategy(20),
            only_parse_generate_pdf=parse_only,
            custom_system_prompt=ACADEMIC_TRANSLATION_PROMPT,
        )
        engine_started = time.perf_counter()
        stage_started: dict[str, float] = {}
        stage_seconds: dict[str, float] = {}
        async for event in async_translate(config):
            event_type = event.get("type")
            if event_type in {"progress_start", "progress_update", "progress_end"}:
                stage = str(event.get("stage") or "Processing")[:100]
                now = time.perf_counter()
                if event_type == "progress_start":
                    stage_started.setdefault(stage, now)
                elif event_type == "progress_end" and stage in stage_started:
                    stage_seconds[stage] = stage_seconds.get(stage, 0.0) + (
                        now - stage_started.pop(stage)
                    )
                progress = event.get("overall_progress", event.get("stage_progress", 0))
                try:
                    progress = float(progress)
                except (TypeError, ValueError):
                    progress = 0.0
                emit({"type": "progress", "stage": stage, "percent": min(99.9, max(0, progress))})
            elif event_type == "error":
                if translator and translator.fatal_provider_error is not None:
                    return failed(translator.fatal_provider_error.code)
                # Do not fail yet: the split merge can fail after every
                # part PDF is complete, surfacing either as a None
                # output path on a normal result or as this error
                # event. Both forms get the same part-output recovery
                # below, verified by the page-count and coverage gates.
                engine_failure = (
                    classify_engine_error(str(event.get("error", ""))),
                    {"engine_error_type": "engine_event"},
                )
                break
            elif event_type == "finish":
                result = event.get("translate_result")
                break
        engine_finished = time.perf_counter()
        for stage, stage_start in stage_started.items():
            stage_seconds[stage] = stage_seconds.get(stage, 0.0) + (engine_finished - stage_start)
        phase_metrics["babeldoc_engine_seconds"] = round(engine_finished - engine_started, 3)
        phase_metrics["babeldoc_stage_seconds"] = {
            stage: round(seconds, 3) for stage, seconds in stage_seconds.items()
        }
        phase_metrics["worker_cpu_seconds"] = round(time.process_time() - worker_cpu_started, 3)
    except Exception as exc:
        if translator and translator.fatal_provider_error is not None:
            return failed(translator.fatal_provider_error.code, type(exc).__name__)
        engine_failure = (
            classify_engine_error(exc),
            {
                "engine_error_type": type(exc).__name__,
            },
        )
    finally:
        logging.getLogger("babeldoc").removeHandler(engine_errors)
        collect_engine_evidence()

    if translator and translator.fatal_provider_error is not None:
        return failed(translator.fatal_provider_error.code)
    if result is None and engine_failure is None:
        return failed("TRANSLATION_FAILED")

    artifact_validation_started = time.perf_counter()
    path_fields = {
        "bilingual": "dual_pdf_path",
        "monolingual": "mono_pdf_path",
    }
    resolved_paths: dict[str, Path] = {}
    for kind in payload.get("outputs", []):
        raw_path = getattr(result, path_fields[kind], None) if result is not None else None
        if raw_path is None:
            # A failed split merge leaves no merged output although
            # every part PDF is complete; rebuild it from the parts
            # instead of discarding the whole translation. The
            # page-count and coverage gates below still verify the
            # recovered output, so an engine failure that left parts
            # incomplete cannot pass as success.
            recovered = _merge_part_outputs(work_dir, output_dir, kind, source_path.stem, lang_out)
            if recovered is None:
                if engine_failure is not None:
                    code, detail = engine_failure
                    return failed(code, metrics={"pdf_output": kind, **detail})
                return failed("OUTPUT_MISSING", metrics={"pdf_output": kind})
            phase_metrics.setdefault("output_recovered_from_parts", []).append(kind)
            raw_path = recovered
        resolved_paths[kind] = Path(raw_path).resolve()
    if engine_failure is not None:
        # Recovered despite the engine error; keep the failure on the
        # record so the success does not read as a clean engine run.
        phase_metrics["recovered_after_engine_failure"] = engine_failure[0]
        phase_metrics.update(engine_failure[1])
    link_candidates = {
        kind: path
        for kind, path in resolved_paths.items()
        if within(output_dir, path) and path.is_file()
    }
    progress_state["stage"] = "link_restore"
    hyperlink_metrics = restore_source_links(
        source_path,
        link_candidates,
        first_source_page=0,
    )
    links_incomplete = payload.get("links_incomplete") is True or any(
        values["unmatched_links"]
        or values["conflicting_links"]
        or values["internal_links_not_restored"]
        for values in hyperlink_metrics.values()
    )

    progress_state["stage"] = "artifact_validation"
    source = SourcePages.read(source_path, bibliography_spans)
    rendered = read_outputs(
        source,
        payload["outputs"],
        resolved_paths,
        output_dir,
        int(payload["max_output_bytes"]),
        parse_only,
    )
    coverage = evaluate_coverage(
        source,
        rendered,
        translator,
        work_dir,
        bibliography_initial_inside,
        links_incomplete,
        progress_state,
    )
    artifacts = {kind: str(path.relative_to(job_dir)) for kind, path in resolved_paths.items()}
    metrics = {
        **phase_metrics,
        **coverage,
        "processing_seconds": round(time.monotonic() - started_at, 3),
        "peak_memory_bytes": int(float(getattr(result, "peak_memory_usage", 0) or 0) * 1024 * 1024),
        "artifact_validation_seconds": round(time.perf_counter() - artifact_validation_started, 3),
        "hyperlinks": hyperlink_metrics,
    }
    emit(
        {
            "type": "complete",
            "source_pages": page_count,
            "artifacts": artifacts,
            "metrics": metrics,
            "quality_flags": metrics["quality_flags"],
        }
    )
    return 0


def main() -> int:
    logging.basicConfig(level=logging.CRITICAL, handlers=[logging.StreamHandler(sys.stderr)])
    try:
        raw = sys.stdin.readline(1024 * 1024)
        if not raw:
            return fail("WORKER_INPUT_INVALID")
        payload = json.loads(raw)
        return asyncio.run(run(payload))
    except BaseException as exc:
        # run() already converts task exceptions; reaching here means
        # input parsing or interpreter-level failure. Same diagnostic
        # shape, stage worker_input, no exception message (it can
        # carry payload or paper text).
        logging.critical("worker failed stage=worker_input exception=%s", type(exc).__name__)
        return fail(
            "ENGINE_WORKER_FAILED",
            type(exc).__name__,
            metrics=_worker_failure_metrics({"stage": "worker_input"}, exc),
        )


if __name__ == "__main__":
    raise SystemExit(main())
