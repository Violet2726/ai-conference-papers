"""Render one translation, recover complete split parts and assemble requested editions."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from pathlib import Path

import cv2
import pymupdf
from babeldoc.format.pdf.high_level import async_translate

from scisvc.channel import PART_PAGES
from scisvc.classification.figures import FigureTextProvenance
from scisvc.errors import classify_engine_error
from scisvc.inspection.pages import invalid, within
from scisvc.printing import place_page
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


def _merge_part_outputs(root: Path) -> Path | None:
    """Rebuild a merged output from the engine's per-part PDFs.

    Documents over the split threshold are translated in parts and
    merged by BabelDOC; when that merge fails it logs the error and
    returns None for the output even though every part PDF is complete
    on disk under ``part_<i>_output``. Concatenating the parts is the
    whole merge (the upstream step only adds font subsetting), and the
    caller's page-count and coverage gates still verify the result.
    Returns None when the parts are not all present.
    """
    work_dir, output_dir = root / "work", root / "output"
    part_dirs = list(work_dir.glob("**/part_*_output"))
    if len(part_dirs) < 2:
        return None
    parts: list[Path] = []
    # A hole or a duplicate part number must not shift the rest of a document.
    parent = part_dirs[0].parent
    for index in range(len(part_dirs)):
        part_dir = parent / f"part_{index}_output"
        candidates = [
            path
            for path in part_dir.glob("*.mono.pdf")
            if within(work_dir, path) and path.is_file() and path.stat().st_size >= 8
        ]
        if len(candidates) != 1:
            return None
        parts.append(candidates[0])
    output_dir.mkdir(parents=True, exist_ok=True)
    merged_path = output_dir / "source.zh-CN.mono.pdf"
    if merged_path.is_symlink():
        raise invalid("OUTPUT_INVALID")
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


def _translation_path(root: Path, result, failure: str | None, metrics: dict) -> Path:
    raw = getattr(result, "mono_pdf_path", None)
    if raw is None:
        raw = _merge_part_outputs(root)
        if raw is None:
            metrics["pdf_output"] = "monolingual"
            raise invalid(failure or "OUTPUT_MISSING")
        metrics["output_recovered_from_parts"] = ["monolingual"]
    path = Path(raw)
    if not within(root / "output", path) or path.is_symlink() or not path.is_file():
        raise invalid("OUTPUT_INVALID")
    if failure:
        metrics["recovered_after_engine_failure"] = failure
    return path.resolve()


def assemble_editions(source: Path, translation: Path, outputs: list[str]) -> dict[str, Path]:
    """Place the corrected translation as a vector page with its original coordinates.

    Page resources are shared within a document. Annotations, outlines and the
    document colour profile are reapplied separately to the final page frames.
    """
    paths = {}
    if "monolingual" in outputs:
        paths["monolingual"] = translation
    if "bilingual" not in outputs:
        return paths
    paired = translation.with_name("paired.pdf")
    if paired.exists() or paired.is_symlink():
        raise invalid("OUTPUT_INVALID")
    with pymupdf.open(source) as original, pymupdf.open(translation) as mono, pymupdf.open() as doc:
        if not mono.is_pdf or mono.is_encrypted or mono.is_repaired:
            raise invalid("OUTPUT_INVALID")
        if mono.page_count != original.page_count:
            raise invalid("OUTPUT_COVERAGE_FAILED")
        for left, right in zip(original, mono, strict=True):
            if left.rect != right.rect:
                raise invalid("OUTPUT_COVERAGE_FAILED", failed_output_page=left.number + 1)
            frame = left.rect
            page = doc.new_page(width=2 * frame.width, height=frame.height)
            place_page(page, left, 0)
            place_page(page, right, frame.width)
        doc.save(paired, garbage=1, deflate=True)
    paths["bilingual"] = paired
    if "monolingual" not in paths:
        translation.unlink()
    return paths


def _engine_config(root: Path, source: Path, translator, figures, metrics: dict):
    # Both the ONNX session and OpenCV have explicit CPU budgets. The
    # service broker alone owns provider rate and completion limits.
    cv2.setNumThreads(2)
    started = time.perf_counter()
    layout_model = CpuLayoutModel()
    metrics["layout_model_init_seconds"] = round(time.perf_counter() - started, 3)
    return TrackingTranslationConfig(
        translator=translator,
        term_extraction_translator=translator,
        input_file=source,
        lang_in="en",
        lang_out="zh-CN",
        doc_layout_model=TextBoxLayoutModel(
            layout_model,
            figure_rows=figures,
            fixed_layout=translator.document_vocabulary.fixed_layout
            if translator is not None
            else (),
            table_labels=translator.terminology.collect_labels if translator is not None else None,
            display_breaks=translator.display_breaks if translator is not None else None,
            bibliography=translator.document_bibliography_rows if translator is not None else None,
            running_labels=translator.document_labels if translator is not None else None,
            repeated_titles=translator.repeated_titles if translator is not None else None,
        ),
        output_dir=root / "output",
        working_dir=root / "work",
        no_dual=True,
        no_mono=False,
        use_rich_pbar=False,
        save_auto_extracted_glossary=False,
        pool_max_workers=getattr(translator, "parallelism", 1),
        term_pool_max_workers=1,
        auto_extract_glossary=translator is not None,
        add_formula_placehold_hint=True,
        report_interval=0.5,
        ocr_mode="auto",
        # Even one half of a binary table column can be two characters.
        # Unresolved short identifiers stay with the printed source.
        min_text_length=2,
        split_strategy=TrackingTranslationConfig.create_max_pages_per_part_split_strategy(
            PART_PAGES
        ),
        only_parse_generate_pdf=translator is None,
        custom_system_prompt=ACADEMIC_TRANSLATION_PROMPT,
    )


# Per-part weights. BabelDOC assigns substantial weight to automatic
# terminology extraction. Here that stage only collects local excerpts.
_STAGES = {
    "Parse PDF and Create Intermediate Representation": ("parse", 0.0, 0.012),
    "DetectScannedFile": ("parse", 0.012, 0.015),
    "Parse Page Layout": ("parse", 0.015, 0.07),
    "Parse Table": ("parse", 0.07, 0.074),
    "Parse Paragraphs": ("parse", 0.074, 0.085),
    "Parse Formulas and Styles": ("parse", 0.085, 0.095),
    "Automatic Term Extraction": ("parse", 0.095, 0.10),
    "Translate Paragraphs": ("translate", 0.10, 0.92),
    "Typesetting": ("render", 0.92, 0.96),
    "Generate drawing instructions": ("render", 0.96, 0.98),
}


def stage_progress(event: dict) -> dict:
    name = event.get("stage")
    stage, lo, hi = _STAGES.get(name, ("render", 0.98, 1.0))
    current, total = event.get("stage_current"), event.get("stage_total")
    part = event.get("part_index")
    result = {
        "type": "progress",
        "stage": stage,
        "part": part if type(part) is int and part > 0 else 1,
    }
    try:
        share = min(1.0, max(0.0, float(event.get("stage_progress", 0)) / 100))
    except (ValueError, TypeError):
        share = 0.0
    if type(current) is int and type(total) is int and total > 0 and 0 <= current <= total:
        share = current / total
        if stage == "translate":
            result.update(blocks_done=current, blocks_total=total)
    result["percent"] = 100 * (lo + (hi - lo) * share)
    return result


async def run_engine(
    root: Path,
    source: Path,
    translator: BoundedOpenAITranslator | None,
    figures: FigureTextProvenance,
    metrics: dict,
    emit: Callable[[dict], None],
) -> Path:
    """Render one working copy regardless of which editions will be published."""
    capture = _EngineErrorCapture()
    logger = logging.getLogger("babeldoc")
    logger.addHandler(capture)
    result = None
    failure = None
    started = time.perf_counter()
    try:
        config = _engine_config(root, source, translator, figures, metrics)
        async for event in async_translate(config):
            event_type = event.get("type")
            if event_type in {"progress_start", "progress_update", "progress_end"}:
                emit(stage_progress(event))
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
    return _translation_path(root, result, failure, metrics)
