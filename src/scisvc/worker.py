import asyncio
import json
import logging
import sys
import threading
import time
from pathlib import Path

from babeldoc.docvision.doclayout import DocLayoutModel
from babeldoc.format.pdf.high_level import async_translate

from scisvc.babeldoc_adapter import (
    ACADEMIC_TRANSLATION_PROMPT,
    BoundedOpenAITranslator,
    TrackingTranslationConfig,
    inspect_translation_tracking,
)
from scisvc.errors import classify_engine_error
from scisvc.models import ProviderInput
from scisvc.providers import CompletionUsage, RequestBudget
from scisvc.translation_quality import _has_han

_stdout_lock = threading.Lock()


def emit(event: dict) -> None:
    with _stdout_lock:
        sys.stdout.write(json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n")
        sys.stdout.flush()


def fail(
    code: str,
    error_type: str | None = None,
    budget: RequestBudget | None = None,
    started_at: float | None = None,
    metrics: dict | None = None,
) -> int:
    event = {"type": "failed", "code": code}
    if error_type and error_type.isascii() and error_type.replace("_", "").isalnum():
        event["error_type"] = error_type[:80]
    if budget is not None:
        usage = budget.usage()
        event["usage"] = {
            "prompt_tokens": usage.prompt_tokens,
            "completion_tokens": usage.completion_tokens,
            "status": usage.status,
            "model_requests": usage.model_requests,
            "unreported_requests": usage.unreported_requests,
        }
        event["metrics"] = {
            "model_requests": usage.model_requests,
            "unreported_model_requests": usage.unreported_requests,
            "processing_seconds": round(time.monotonic() - started_at, 3)
            if started_at is not None
            else 0,
        }
    if metrics:
        event.setdefault("metrics", {}).update(metrics)
    emit(event)
    return 2


def within(parent: Path, child: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


async def run(payload: dict) -> int:
    import pymupdf

    started_at = time.monotonic()
    budget: RequestBudget | None = None

    def failed(code: str, error_type: str | None = None) -> int:
        return fail(code, error_type, budget, started_at)

    job_dir = Path(payload["job_dir"]).resolve()
    source_path = Path(payload["source_path"]).resolve()
    output_dir = Path(payload["output_dir"]).resolve()
    work_dir = Path(payload["work_dir"]).resolve()
    if not all(within(job_dir, p) for p in (source_path, output_dir, work_dir)):
        return failed("INVALID_JOB_PATH")
    if not source_path.is_file() or source_path.stat().st_size > int(payload["max_pdf_bytes"]):
        return failed("INVALID_PDF")

    try:
        with pymupdf.open(source_path) as document:
            if not document.is_pdf or document.is_encrypted or document.page_count < 1:
                return failed("INVALID_PDF")
            page_count = document.page_count
            if page_count > int(payload["max_pdf_pages"]):
                return failed("PDF_PAGE_LIMIT_EXCEEDED")
            start, end = payload.get("start_page"), payload.get("end_page")
            if start is not None and (start < 1 or end > page_count):
                return failed("PAGE_RANGE_OUT_OF_BOUNDS")
    except Exception:
        return failed("INVALID_PDF")

    emit({"type": "preflight", "source_pages": page_count})
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    provider_values = payload.get("provider") or {}
    lang_in = payload["source_language"]
    lang_out = payload["target_language"]
    parse_only = bool(payload.get("parse_only", False))
    term_extraction_enabled = not parse_only and payload.get("start_page") is None

    translator = None
    if not parse_only:
        try:
            provider = ProviderInput.model_validate(provider_values)
        except Exception:
            return failed("WORKER_INPUT_INVALID")

        def report_usage(usage: CompletionUsage) -> None:
            emit(
                {
                    "type": "usage",
                    "usage": {
                        "prompt_tokens": usage.prompt_tokens,
                        "completion_tokens": usage.completion_tokens,
                        "status": usage.status,
                        "model_requests": usage.model_requests,
                        "unreported_requests": usage.unreported_requests,
                    },
                }
            )

        budget = RequestBudget(provider, on_update=report_usage)
        translator = BoundedOpenAITranslator(provider, lang_in, lang_out, budget)

    try:
        config = TrackingTranslationConfig(
            translator=translator,
            term_extraction_translator=translator,
            input_file=source_path,
            lang_in=lang_in,
            lang_out=lang_out,
            doc_layout_model=DocLayoutModel.load_onnx(),
            pages=(
                f"{payload['start_page']}-{payload['end_page']}"
                if payload.get("start_page") is not None
                else None
            ),
            output_dir=output_dir,
            working_dir=work_dir,
            no_dual=("bilingual" not in payload.get("outputs", [])),
            no_mono=("monolingual" not in payload.get("outputs", [])),
            qps=1,
            use_rich_pbar=False,
            save_auto_extracted_glossary=False,
            pool_max_workers=1,
            term_pool_max_workers=1,
            only_include_translated_page=payload.get("start_page") is not None,
            auto_extract_glossary=term_extraction_enabled,
            report_interval=0.5,
            ocr_mode="auto",
            split_strategy=TrackingTranslationConfig.create_max_pages_per_part_split_strategy(20),
            only_parse_generate_pdf=parse_only,
            disable_same_text_fallback=True,
            custom_system_prompt=ACADEMIC_TRANSLATION_PROMPT,
        )
        result = None
        async for event in async_translate(config):
            event_type = event.get("type")
            if event_type in {"progress_start", "progress_update", "progress_end"}:
                stage = str(event.get("stage") or "Processing")[:100]
                progress = event.get("overall_progress", event.get("stage_progress", 0))
                try:
                    progress = float(progress)
                except (TypeError, ValueError):
                    progress = 0.0
                emit({"type": "progress", "stage": stage, "percent": min(99.9, max(0, progress))})
            elif event_type == "error":
                return failed(classify_engine_error(str(event.get("error", ""))))
            elif event_type == "finish":
                result = event.get("translate_result")
                break
    except Exception as exc:
        return failed(classify_engine_error(exc), type(exc).__name__)
    finally:
        if translator is not None:
            translator.client.close()

    if result is None:
        return failed("TRANSLATION_FAILED")

    path_fields = {
        "bilingual": "dual_pdf_path",
        "monolingual": "mono_pdf_path",
    }
    artifacts: dict[str, str] = {}
    total_output_bytes = 0
    expected_output_pages = (
        int(payload["end_page"]) - int(payload["start_page"]) + 1
        if payload.get("start_page") is not None
        else page_count
    )
    output_text_by_page: list[str] | None = None
    for kind in payload.get("outputs", []):
        raw_path = getattr(result, path_fields[kind], None)
        if raw_path is None:
            return failed("OUTPUT_MISSING")
        path = Path(raw_path).resolve()
        if not within(output_dir, path) or not path.is_file() or path.stat().st_size < 8:
            return failed("OUTPUT_INVALID")
        try:
            with pymupdf.open(path) as translated:
                if not translated.is_pdf or translated.is_encrypted:
                    return failed("OUTPUT_INVALID")
                if translated.page_count != expected_output_pages:
                    return failed("OUTPUT_COVERAGE_FAILED")
                if kind == "monolingual":
                    output_text_by_page = [page.get_text("text") for page in translated]
        except Exception:
            return failed("OUTPUT_INVALID")
        total_output_bytes += path.stat().st_size
        if total_output_bytes > int(payload["max_output_bytes"]):
            return failed("OUTPUT_TOO_LARGE")
        artifacts[kind] = str(path.relative_to(job_dir))

    if set(artifacts) != set(payload.get("outputs", [])):
        return failed("OUTPUT_MISSING")

    tracking_metrics: dict[str, object] = {}
    tracking_flags: list[str] = []
    if not parse_only:
        tracking_metrics, tracking_flags, tracking_error = inspect_translation_tracking(
            work_dir,
            required=True,
            expected_pages=expected_output_pages,
            term_required=term_extraction_enabled,
        )
        if tracking_error:
            return fail(
                tracking_error,
                budget=budget,
                started_at=started_at,
                metrics=tracking_metrics,
            )

    source_text_by_page: list[str] = []
    with pymupdf.open(source_path) as original:
        indexes = (
            range(int(payload["start_page"]) - 1, int(payload["end_page"]))
            if payload.get("start_page") is not None
            else range(page_count)
        )
        source_text_by_page = [original[index].get_text("text") for index in indexes]
    untranslated_pages: list[int] = []
    if not parse_only and output_text_by_page is not None:
        for index, (source_text, translated_text) in enumerate(
            zip(source_text_by_page, output_text_by_page, strict=True), start=1
        ):
            latin_chars = sum(char.isascii() and char.isalpha() for char in source_text)
            if latin_chars >= 40 and not _has_han(translated_text):
                untranslated_pages.append(index)
        if sum(
            sum(char.isascii() and char.isalpha() for char in text) for text in source_text_by_page
        ) >= 40 and not any(_has_han(text) for text in output_text_by_page):
            return fail(
                "OUTPUT_TRANSLATION_MISSING",
                budget=budget,
                started_at=started_at,
                metrics={
                    "source_text_characters": sum(len(text) for text in source_text_by_page),
                    "mono_text_characters": sum(len(text) for text in output_text_by_page),
                    "mono_contains_han": any(_has_han(text) for text in output_text_by_page),
                },
            )

    usage_snapshot = budget.usage() if budget is not None else CompletionUsage(None, None)
    usage = {
        "prompt_tokens": usage_snapshot.prompt_tokens,
        "completion_tokens": usage_snapshot.completion_tokens,
        "status": usage_snapshot.status,
        "model_requests": usage_snapshot.model_requests,
        "unreported_requests": usage_snapshot.unreported_requests,
    }

    metrics = {
        "processing_seconds": round(time.monotonic() - started_at, 3),
        "peak_memory_bytes": int(float(getattr(result, "peak_memory_usage", 0) or 0) * 1024 * 1024),
        "model_requests": usage_snapshot.model_requests,
        "unreported_model_requests": usage_snapshot.unreported_requests,
        "source_text_characters": sum(len(text) for text in source_text_by_page),
        "mono_text_characters": sum(len(text) for text in (output_text_by_page or [])),
        "possible_untranslated_pages": untranslated_pages,
        "quality_flags": sorted(
            set(tracking_flags) | ({"possible_untranslated_pages"} if untranslated_pages else set())
        ),
        "output_pages": expected_output_pages,
        "translation_coverage_status": "not_run" if parse_only else "passed",
        "term_extraction_status": "not_run" if parse_only else "unknown",
    }
    metrics.update(tracking_metrics)
    emit(
        {
            "type": "complete",
            "source_pages": page_count,
            "expected_output_pages": expected_output_pages,
            "artifacts": artifacts,
            "usage": usage,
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
        return fail("ENGINE_WORKER_FAILED", type(exc).__name__)


if __name__ == "__main__":
    raise SystemExit(main())
