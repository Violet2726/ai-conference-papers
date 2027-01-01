"""Run one isolated PDF translation job and report bounded evidence over a private pipe."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import sys
import threading
import time
from pathlib import Path

from scisvc.channel import WorkerChannel, protocol_output
from scisvc.errors import SAFE_ERRORS, ServiceError
from scisvc.inspection.coverage import evaluate_coverage
from scisvc.inspection.pages import invalid, read_outputs, within
from scisvc.links import restore_source_links
from scisvc.protection import introduced_name, section_model_name
from scisvc.translation.document import DocumentContext
from scisvc.translation.engine import run_engine
from scisvc.translation.font_maps import prepare_font_maps, restore_font_files
from scisvc.translation.headings import heading_contexts
from scisvc.translation.rules import repair_reflow
from scisvc.translation.translator import BoundedOpenAITranslator

_stdout_lock = threading.Lock()
_pipe = None


def emit(event: dict) -> None:
    with _stdout_lock:
        stream = _pipe or sys.stdout
        stream.write(json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n")
        stream.flush()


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


def _safe_error_details(details: object) -> dict | None:
    """Numeric-only slice of a ServiceError's details for failure events.

    Only aggregate numbers cross the worker pipe on failure. The
    broker publishes a safe error code. Numeric-token maps (``{"2010": 1}``)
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
            and re.fullmatch(r"[-+0-9.,%]+", item_key)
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
    progress_state.update(stage="preflight", started_at=started_at, phase_metrics=phase_metrics)
    job_dir = Path(payload["job_dir"]).resolve()
    source_path = job_dir / "source.pdf"
    output_dir = job_dir / "output"
    work_dir = job_dir / "work"
    if any(path.is_symlink() for path in (source_path, output_dir, work_dir)):
        raise invalid("INVALID_JOB_PATH")
    if not source_path.is_file() or source_path.stat().st_size > payload["max_pdf_bytes"]:
        raise invalid("INVALID_PDF")

    preflight_started = time.perf_counter()
    reference_prefix = payload.get("reference_prefix", 0)
    try:
        with pymupdf.open(source_path) as document:
            if not document.is_pdf or document.is_encrypted or document.page_count < 1:
                raise invalid("INVALID_PDF") from None
            page_count = document.page_count
            if page_count > int(payload["max_pdf_pages"]):
                raise invalid("PDF_PAGE_LIMIT_EXCEEDED")
            context = DocumentContext.read(document, reference_prefix)
    except (ValueError, RuntimeError, OSError):
        raise invalid("INVALID_PDF") from None

    phase_metrics["pdf_preflight_seconds"] = round(time.perf_counter() - preflight_started, 3)

    disk_required = _required_disk_bytes(source_path.stat().st_size, page_count)
    disk_free = shutil.disk_usage(job_dir).free
    phase_metrics["disk_free_bytes"] = disk_free
    phase_metrics["disk_required_bytes"] = disk_required
    if disk_free < disk_required:
        raise invalid("INSUFFICIENT_DISK_SPACE")

    emit({"type": "preflight", "source_pages": page_count})
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    parse_only = bool(payload.get("parse_only", False))
    translator = None
    projection = work_dir / "source.pdf"
    maps = {}
    if not parse_only:
        maps = prepare_font_maps(
            source_path, projection, context.source.comma_faces, context.source.symbol_faces
        )
        translator = BoundedOpenAITranslator("broker", "en", "zh-CN", WorkerChannel(emit))
        translator.parallelism = payload.get("parallelism", 1)
        if not context.starts_in_references:
            translator.heading_contexts = heading_contexts(context.source)
        translator.document_labels = context.labels
        translator.repeated_titles = context.repeated_titles
        translator.keyword_rows = context.keywords
        translator.document_text = context.punctuation
        front = context.source.texts[0]
        translator.introduced_name = introduced_name(front, front) or section_model_name(front)
        translator.document_vocabulary = context.vocabulary
        translator.document_bibliography_rows = context.bibliography
        translator.bibliography_only_selection = context.references_only
        # The detector and the coverage check share this exact registry.
        translator.figure_rows = context.figures

    progress_state["stage"] = "engine"
    resolved_paths = await run_engine(
        job_dir,
        projection if maps else source_path,
        payload["outputs"],
        translator,
        context.figures,
        phase_metrics,
        emit,
    )
    emit({"type": "progress", "stage": "render", "percent": 100})
    artifact_validation_started = time.perf_counter()
    link_candidates = {
        kind: path
        for kind, path in resolved_paths.items()
        if within(output_dir, path) and path.is_file()
    }
    if not parse_only:
        restore_font_files(link_candidates.values(), maps)
        phase_metrics["reflow_corrections"] = repair_reflow(
            source_path, link_candidates, context.source
        )
    progress_state["stage"] = "link_restore"
    hyperlink_metrics = restore_source_links(
        source_path,
        link_candidates,
        first_source_page=0,
    )
    # Both extraction and reflow use one-based pages within the selection.
    # The renderer applies the original page offset once for the whole report.
    incomplete_link_pages = set(payload["incomplete_link_pages"])
    for artifact in hyperlink_metrics.values():
        incomplete_link_pages.update(artifact["incomplete_pages"])

    emit({"type": "progress", "stage": "verify", "percent": 100})
    progress_state["stage"] = "artifact_validation"
    source = context.source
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
        context.starts_in_references,
        sorted(incomplete_link_pages),
        progress_state,
    )
    if translator:
        phase_metrics["glossary_status"] = translator.terminology.status
        phase_metrics["glossary_adherence"] = translator.terminology.adherence()
    artifacts = {kind: str(path.relative_to(job_dir)) for kind, path in resolved_paths.items()}
    metrics = {
        **phase_metrics,
        **coverage,
        "processing_seconds": round(time.monotonic() - started_at, 3),
        "worker_cpu_seconds": round(time.process_time() - worker_cpu_started, 3),
        "artifact_validation_seconds": round(time.perf_counter() - artifact_validation_started, 3),
        "hyperlinks": hyperlink_metrics,
    }
    emit(
        {
            "type": "complete",
            "source_pages": page_count,
            "artifacts": artifacts,
            "metrics": metrics,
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
    with protocol_output() as _pipe:
        raise SystemExit(main())
