"""Own the pinned BabelDOC execution and recover complete split outputs for validation."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from pathlib import Path

import cv2
from babeldoc.format.pdf.high_level import async_translate

from scisvc.classification.figures import FigureTextProvenance
from scisvc.errors import classify_engine_error
from scisvc.inspection.pages import invalid
from scisvc.translation.detector import CpuLayoutModel
from scisvc.translation.layout import TextBoxLayoutModel
from scisvc.translation.prompts import ACADEMIC_TRANSLATION_PROMPT
from scisvc.translation.tracking import TrackingTranslationConfig
from scisvc.translation.translator import BoundedOpenAITranslator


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


def _outputs(
    root: Path, outputs: list[str], result, failure: str | None, metrics: dict
) -> dict[str, Path]:
    fields = {"bilingual": "dual_pdf_path", "monolingual": "mono_pdf_path"}
    paths = {}
    for kind in outputs:
        raw = getattr(result, fields[kind], None)
        if raw is None:
            raw = _merge_part_outputs(root / "work", root / "output", kind, "source", "zh-CN")
            if raw is None:
                metrics["pdf_output"] = kind
                raise invalid(failure or "OUTPUT_MISSING")
            metrics.setdefault("output_recovered_from_parts", []).append(kind)
        paths[kind] = Path(raw).resolve()
    if failure:
        metrics["recovered_after_engine_failure"] = failure
    return paths


def _engine_config(root: Path, outputs: list[str], translator, figures, metrics: dict):
    # Both the ONNX session and OpenCV have explicit CPU budgets. The
    # service broker alone owns provider rate and completion limits.
    cv2.setNumThreads(2)
    started = time.perf_counter()
    layout_model = CpuLayoutModel()
    metrics["layout_model_init_seconds"] = round(time.perf_counter() - started, 3)
    return TrackingTranslationConfig(
        translator=translator,
        term_extraction_translator=translator,
        input_file=root / "source.pdf",
        lang_in="en",
        lang_out="zh-CN",
        doc_layout_model=TextBoxLayoutModel(
            layout_model,
            figure_rows=figures,
            display_breaks=translator.display_breaks if translator is not None else None,
            bibliography=translator.document_bibliography_rows if translator is not None else None,
        ),
        output_dir=root / "output",
        working_dir=root / "work",
        no_dual=("bilingual" not in outputs),
        no_mono=("monolingual" not in outputs),
        use_rich_pbar=False,
        save_auto_extracted_glossary=False,
        pool_max_workers=1,
        term_pool_max_workers=1,
        auto_extract_glossary=translator is not None,
        add_formula_placehold_hint=True,
        report_interval=0.5,
        ocr_mode="auto",
        # Admit short prose labels; the row classifier and completeness
        # gate still preserve identifiers and reject untranslated words.
        min_text_length=3,
        split_strategy=TrackingTranslationConfig.create_max_pages_per_part_split_strategy(20),
        only_parse_generate_pdf=translator is None,
        custom_system_prompt=ACADEMIC_TRANSLATION_PROMPT,
    )


async def run_engine(
    root: Path,
    outputs: list[str],
    translator: BoundedOpenAITranslator | None,
    figures: FigureTextProvenance,
    metrics: dict,
    emit: Callable[[dict], None],
) -> dict[str, Path]:
    """Every returned path goes through the same coverage and file checks, including recovery."""
    capture = _EngineErrorCapture()
    logger = logging.getLogger("babeldoc")
    logger.addHandler(capture)
    result = None
    failure = None
    started = time.perf_counter()
    try:
        config = _engine_config(root, outputs, translator, figures, metrics)
        async for event in async_translate(config):
            event_type = event.get("type")
            if event_type in {"progress_start", "progress_update", "progress_end"}:
                try:
                    progress = float(event.get("overall_progress", event.get("stage_progress", 0)))
                except (TypeError, ValueError):
                    progress = 0.0
                name = event.get("stage", "")
                if name in ("Translate Paragraphs", "Automatic Term Extraction"):
                    stage = "translate"
                elif name == "DetectScannedFile" or str(name).startswith("Parse"):
                    stage = "parse"
                else:
                    stage = "render"
                emit({"type": "progress", "stage": stage, "percent": min(99.9, max(0, progress))})
            elif event_type == "error":
                # The split merger can report an error after writing every part.
                failure = classify_engine_error(str(event.get("error", "")))
                metrics["engine_error_type"] = "engine_event"
                break
            elif event_type == "finish":
                result = event.get("translate_result")
                break
    except Exception as exc:
        failure = classify_engine_error(exc)
        metrics["engine_error_type"] = type(exc).__name__
    finally:
        logger.removeHandler(capture)
        if capture.records:
            metrics["engine_error_log"] = capture.records
        metrics["babeldoc_engine_seconds"] = round(time.perf_counter() - started, 3)

    if translator and translator.fatal_provider_error is not None:
        raise translator.fatal_provider_error
    if result is None and not failure:
        raise invalid("TRANSLATION_FAILED")
    return _outputs(root, outputs, result, failure, metrics)
