import asyncio
import json
import logging
import os
import re
import sys
import threading
import time
import unicodedata
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

from babeldoc.docvision.doclayout import DocLayoutModel
from babeldoc.format.pdf.high_level import async_translate

from scisvc.babeldoc_adapter import (
    ACADEMIC_TRANSLATION_PROMPT,
    BoundedOpenAITranslator,
    TrackingTranslationConfig,
    _han_sequence,
    _preserve_source_content,
    _repeated_running_headers,
    inspect_translation_tracking,
)
from scisvc.errors import classify_engine_error
from scisvc.models import ProviderInput
from scisvc.providers import CompletionUsage, RequestBudget
from scisvc.translation_quality import MARKER_PATTERN, _has_han, _protected_spans, protect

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
            "model_request_profile": budget.request_profile(),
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


def _pdf_word_tokens(text: str) -> list[str]:
    return [
        unicodedata.normalize("NFKC", token).casefold()
        for token in re.findall(r"[^\W_]+", text, flags=re.UNICODE)
    ]


def _token_coverage(expected: str, actual: str) -> float:
    expected_tokens = Counter(_pdf_word_tokens(expected))
    total = sum(expected_tokens.values())
    if total == 0:
        return 1.0
    actual_tokens = Counter(_pdf_word_tokens(actual))
    matched = sum(min(count, actual_tokens[token]) for token, count in expected_tokens.items())
    return matched / total


def _english_words(block: str) -> list[str]:
    if not block.strip() or _preserve_source_content(block):
        return []
    normalized = re.sub(r"(?<=[A-Za-z])[-\u00ad]\s+(?=[A-Za-z])", "", block)
    protected, _markers = protect(normalized, "a1b2c3")
    plain = MARKER_PATTERN.sub(" ", protected)
    return [word.casefold() for word in re.findall(r"[A-Za-z]{3,}", plain)]


def _unchanged_english_run(
    source_blocks: list[str], output_blocks: list[str], *, minimum_words: int = 10
) -> int:
    source_windows = set()
    for block in source_blocks:
        words = _english_words(block)
        source_windows.update(
            tuple(words[index : index + minimum_words])
            for index in range(max(0, len(words) - minimum_words + 1))
        )
    if not source_windows:
        return 0
    for block in output_blocks:
        words = _english_words(block)
        for index in range(max(0, len(words) - minimum_words + 1)):
            if tuple(words[index : index + minimum_words]) in source_windows:
                return minimum_words
    return 0


def _single_latin_counts(blocks: list[str]) -> Counter:
    result = Counter()
    for block in blocks:
        if not block.strip() or _preserve_source_content(block):
            continue
        protected, markers = protect(block, "a1b2c3")
        cursor = 0
        for marker, original in markers.items():
            if original not in {"g", "s"}:
                continue
            position = block.find(original, cursor)
            if position < 0:
                continue
            cursor = position + len(original)
            if not re.search(r"\d(?:[\d,]*(?:\.\d+)?)\s*$", block[:position]):
                protected = protected.replace(marker, original, 1)
        plain = MARKER_PATTERN.sub(" ", protected)
        result.update(
            char.casefold()
            for char in re.findall(r"(?<![A-Za-z0-9_])[A-Za-z](?![A-Za-z0-9_])", plain)
        )
    return result


def _unmatched_english_letters(
    source_blocks: list[str], output_blocks: list[str]
) -> dict[str, int]:
    return dict(
        sorted((_single_latin_counts(output_blocks) - _single_latin_counts(source_blocks)).items())
    )


def _remove_unmatched_latin_letters(
    source_path: Path,
    artifact_path: Path,
    *,
    output_kind: str,
    source_page_indexes: list[int],
) -> list[dict[str, object]]:
    import pymupdf

    removed_pages = []
    temporary = artifact_path.with_name(f".{artifact_path.name}.latin-cleanup.partial.pdf")
    try:
        with pymupdf.open(source_path) as source, pymupdf.open(artifact_path) as output:
            for output_index, source_index in enumerate(source_page_indexes):
                if output_index >= output.page_count or source_index >= source.page_count:
                    continue
                source_page = source[source_index]
                output_page = output[output_index]
                source_blocks = [str(block[4]) for block in source_page.get_text("blocks")]
                remaining = _single_latin_counts(source_blocks)
                source_prose = " ".join(
                    block for block in source_blocks if not _preserve_source_content(block)
                )
                output_blocks = [str(block[4]) for block in output_page.get_text("blocks")]
                output_prose = " ".join(
                    block for block in output_blocks if not _preserve_source_content(block)
                )
                source_normalized = re.sub(r"\s+", " ", source_prose)
                output_normalized = re.sub(r"\s+", " ", output_prose)
                missing_abbreviation_tails = Counter()
                for abbreviation, letters in (("e.g.", "eg"), ("i.e.", "ie")):
                    pattern = re.compile(rf"(?<![\w]){re.escape(abbreviation)}(?![\w])", re.I)
                    source_occurrences = len(pattern.findall(source_normalized))
                    output_occurrences = len(pattern.findall(output_normalized))
                    missing = max(0, source_occurrences - output_occurrences)
                    for _ in range(missing):
                        for letter in letters:
                            remaining[letter] = max(0, remaining[letter] - 1)
                            missing_abbreviation_tails[letter] += 1
                for match in re.finditer(r"(?<![\w])([A-Za-z]{2,})['’]s\b", source_normalized):
                    possessive = match.group(0)
                    if re.search(re.escape(possessive), output_normalized, re.I):
                        continue
                    remaining["s"] = max(0, remaining["s"] - 1)
                right_region = output_page.rect.width / 2 if output_kind == "bilingual" else 0
                removed = Counter()
                for block in output_page.get_text("rawdict")["blocks"]:
                    lines = block.get("lines")
                    if not lines:
                        continue
                    block_text = "\n".join(
                        "".join(
                            char.get("c", "")
                            for span in line.get("spans", [])
                            for char in span.get("chars", [])
                        )
                        for line in lines
                    )
                    if _preserve_source_content(block_text):
                        continue
                    for line in lines:
                        chars = [
                            char for span in line.get("spans", []) for char in span.get("chars", [])
                        ]
                        line_text = "".join(str(char.get("c", "")) for char in chars)
                        protected_positions = set()
                        for start, end in _protected_spans(line_text):
                            value = line_text[start:end].casefold()
                            if value in {"g", "s"} and not re.search(
                                r"\d(?:[\d,]*(?:\.\d+)?)\s*$", line_text[:start]
                            ):
                                continue
                            protected_positions.update(range(start, end))
                        for index, char in enumerate(chars):
                            token = str(char.get("c", ""))
                            if index in protected_positions or not re.fullmatch(r"[A-Za-z]", token):
                                continue
                            previous = str(chars[index - 1].get("c", "")) if index else ""
                            following = (
                                str(chars[index + 1].get("c", "")) if index + 1 < len(chars) else ""
                            )
                            next_letters = ""
                            for next_char in chars[index + 1 :]:
                                value = str(next_char.get("c", ""))
                                if not re.fullmatch(r"[A-Za-z]", value):
                                    break
                                next_letters += value
                            abbreviation_tail = bool(
                                missing_abbreviation_tails[token.casefold()]
                                and not re.fullmatch(r"[A-Za-z0-9_]", previous)
                                and len(next_letters) >= 2
                                and next_letters.isupper()
                            )
                            if (
                                re.fullmatch(r"[A-Za-z0-9_]", previous)
                                or re.fullmatch(r"[A-Za-z0-9_]", following)
                            ) and not abbreviation_tail:
                                continue
                            bbox = char.get("bbox")
                            if not bbox or (bbox[0] + bbox[2]) / 2 < right_region:
                                continue
                            letter = token.casefold()
                            if remaining[letter]:
                                remaining[letter] -= 1
                                continue
                            if abbreviation_tail:
                                missing_abbreviation_tails[letter] -= 1
                            output_page.add_redact_annot(
                                pymupdf.Rect(bbox), fill=False, cross_out=False
                            )
                            removed[letter] += 1
                if removed:
                    output_page.apply_redactions(images=0, graphics=0, text=0)
                    removed_pages.append(
                        {
                            "source_page": source_index + 1,
                            "output_page": output_index + 1,
                            "letters": dict(sorted(removed.items())),
                        }
                    )
            if removed_pages:
                output.save(temporary, garbage=0, deflate=False)
        if removed_pages:
            os.replace(temporary, artifact_path)
        return removed_pages
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _embedded_cjk_fonts(document) -> list[str]:
    names = set()
    inspected: set[int] = set()
    cjk_font = re.compile(r"source.?han|noto.*(?:cjk|sc)|cjk|chinese|simsun|simhei|ming", re.I)
    for page in document:
        for font in page.get_fonts(full=True):
            xref, extension, _kind, basefont = font[:4]
            if xref in inspected or not cjk_font.search(str(basefont)):
                continue
            inspected.add(xref)
            try:
                _name, embedded_extension, _font_type, data = document.extract_font(xref)
            except Exception:
                continue
            if data and embedded_extension.lower() in {"ttf", "otf", "cff"}:
                names.add(str(basefont))
    return sorted(names)


def restore_source_links(
    source_path: Path,
    artifacts: dict[str, Path],
    *,
    first_source_page: int,
) -> dict[str, dict[str, int]]:
    """Restore external links only when a source anchor has one unambiguous target."""
    import pymupdf

    result = {}
    with pymupdf.open(source_path) as source:
        for kind, artifact_path in artifacts.items():
            metrics = {
                "source_links": 0,
                "restored_links": 0,
                "internal_links_not_restored": 0,
                "unmatched_links": 0,
                "conflicting_links": 0,
                "skipped_links": 0,
            }
            temporary = artifact_path.with_name(f".{artifact_path.name}.links.partial.pdf")
            changed = False
            with pymupdf.open(artifact_path) as translated:
                for source_index, source_page in enumerate(source):
                    target_index = source_index - first_source_page
                    if target_index < 0 or target_index >= translated.page_count:
                        continue
                    target_page = translated[target_index]
                    target_rect = target_page.rect
                    source_rect = source_page.rect
                    scale_x = target_rect.width / max(1.0, source_rect.width)
                    scale_y = target_rect.height / max(1.0, source_rect.height)
                    search_cache: dict[str, list] = {}
                    entries = []
                    existing_links = target_page.get_links()
                    for link in source_page.get_links():
                        metrics["source_links"] += 1
                        uri = link.get("uri")
                        parsed = urlsplit(uri or "")
                        if (
                            link.get("kind") != pymupdf.LINK_URI
                            or parsed.scheme not in {"http", "https"}
                            or not parsed.hostname
                            or parsed.username
                            or parsed.password
                            or len(uri or "") > 4096
                        ):
                            if link.get("kind") in {
                                pymupdf.LINK_GOTO,
                                pymupdf.LINK_NAMED,
                                pymupdf.LINK_GOTOR,
                            }:
                                metrics["internal_links_not_restored"] += 1
                            metrics["skipped_links"] += 1
                            continue
                        try:
                            source_link_rect = pymupdf.Rect(link["from"])
                            source_visible = re.sub(
                                r"\s+", " ", source_page.get_textbox(source_link_rect)
                            ).strip()
                        except (KeyError, TypeError, ValueError):
                            source_link_rect = pymupdf.Rect(0, 0, 0, 0)
                            source_visible = ""
                        matches = [
                            pymupdf.Rect(existing["from"])
                            for existing in existing_links
                            if existing.get("uri") == uri and existing.get("from") is not None
                        ]
                        if source_visible:
                            for candidate in dict.fromkeys(
                                (source_visible, source_visible.rstrip(".,;:)]}"))
                            ):
                                if not candidate:
                                    continue
                                if candidate not in search_cache:
                                    search_cache[candidate] = target_page.search_for(candidate)
                                matches.extend(search_cache[candidate])
                                if matches:
                                    break
                        unique_matches = {}
                        for match in matches:
                            rect_key = tuple(round(value, 2) for value in match)
                            unique_matches.setdefault(rect_key, pymupdf.Rect(rect_key))
                        matches = list(unique_matches.values())
                        if not matches:
                            metrics["unmatched_links"] += 1
                            continue
                        entries.append(
                            {"uri": uri, "source_rect": source_link_rect, "matches": matches}
                        )

                    # Assign target occurrences one-to-one. This keeps equal
                    # anchor text at separate source positions tied to the
                    # closest corresponding occurrence in the reconstructed
                    # layout, and leaves genuinely ambiguous links unlinked.
                    candidates = []
                    for entry_index, entry in enumerate(entries):
                        rects = {
                            tuple(round(value, 2) for value in match) for match in entry["matches"]
                        }
                        source_anchor = entry["source_rect"]
                        source_x = (source_anchor.x0 + source_anchor.x1) * scale_x / 2
                        source_y = (source_anchor.y0 + source_anchor.y1) * scale_y / 2
                        for rect_key in rects:
                            match = pymupdf.Rect(rect_key)
                            target_x = (match.x0 + match.x1) / 2
                            target_y = (match.y0 + match.y1) / 2
                            distance = (source_x - target_x) ** 2 + (source_y - target_y) ** 2
                            candidates.append((distance, entry_index, rect_key, match))
                    assigned_entries: set[int] = set()
                    assigned_rects: set[tuple[float, float, float, float]] = set()
                    assignments = []
                    for _distance, entry_index, rect_key, match in sorted(candidates):
                        if entry_index in assigned_entries or rect_key in assigned_rects:
                            continue
                        assigned_entries.add(entry_index)
                        assigned_rects.add(rect_key)
                        assignments.append((entries[entry_index], match))
                    metrics["unmatched_links"] += len(entries) - len(assigned_entries)

                    for entry, match in assignments:
                        match_area = max(1.0, match.width * match.height)
                        overlapping = []
                        for existing in existing_links:
                            try:
                                existing_rect = pymupdf.Rect(existing["from"])
                                overlap = existing_rect & match
                                overlap_area = max(0.0, overlap.width) * max(0.0, overlap.height)
                                if overlap_area / match_area >= 0.5:
                                    overlapping.append(existing)
                            except (KeyError, TypeError, ValueError):
                                continue
                        if overlapping:
                            if any(existing.get("uri") == entry["uri"] for existing in overlapping):
                                metrics["restored_links"] += 1
                            else:
                                metrics["conflicting_links"] += 1
                                metrics["skipped_links"] += 1
                            continue
                        target_page.insert_link(
                            {"kind": pymupdf.LINK_URI, "from": match, "uri": entry["uri"]}
                        )
                        existing_links.append(
                            {"kind": pymupdf.LINK_URI, "from": match, "uri": entry["uri"]}
                        )
                        metrics["restored_links"] += 1
                        changed = True
                if changed:
                    translated.save(temporary, garbage=0, deflate=False)
            if changed:
                os.replace(temporary, artifact_path)
            result[kind] = metrics
    return result


async def run(payload: dict) -> int:
    import pymupdf

    started_at = time.monotonic()
    worker_cpu_started = time.process_time()
    budget: RequestBudget | None = None
    phase_metrics: dict[str, object] = {}

    def failed(code: str, error_type: str | None = None, metrics: dict | None = None) -> int:
        phase_metrics["worker_cpu_seconds"] = round(time.process_time() - worker_cpu_started, 3)
        return fail(code, error_type, budget, started_at, {**phase_metrics, **(metrics or {})})

    job_dir = Path(payload["job_dir"]).resolve()
    source_path = Path(payload["source_path"]).resolve()
    output_dir = Path(payload["output_dir"]).resolve()
    work_dir = Path(payload["work_dir"]).resolve()
    if not all(within(job_dir, p) for p in (source_path, output_dir, work_dir)):
        return failed("INVALID_JOB_PATH")
    if not source_path.is_file() or source_path.stat().st_size > int(payload["max_pdf_bytes"]):
        return failed("INVALID_PDF")

    preflight_started = time.perf_counter()
    running_headers: set[str] = set()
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
            running_headers = _repeated_running_headers(document)
    except Exception:
        return failed("INVALID_PDF")
    phase_metrics["pdf_preflight_seconds"] = round(time.perf_counter() - preflight_started, 3)

    emit({"type": "preflight", "source_pages": page_count})
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    provider_values = payload.get("provider") or {}
    lang_in = payload["source_language"]
    lang_out = payload["target_language"]
    parse_only = bool(payload.get("parse_only", False))
    term_extraction_enabled = not parse_only and payload.get("start_page") is None

    provider = None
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

        budget = RequestBudget(
            provider,
            on_update=report_usage,
            rate_limit_database=payload.get("rate_limit_database"),
            rate_limit_owner=payload.get("rate_limit_owner"),
        )
        translator = BoundedOpenAITranslator(provider, lang_in, lang_out, budget)
        translator.repeated_running_headers = running_headers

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
    try:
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
            doc_layout_model=layout_model,
            pages=(
                f"{payload['start_page']}-{payload['end_page']}"
                if payload.get("start_page") is not None
                else None
            ),
            output_dir=output_dir,
            working_dir=work_dir,
            no_dual=("bilingual" not in payload.get("outputs", [])),
            no_mono=("monolingual" not in payload.get("outputs", [])),
            use_rich_pbar=False,
            save_auto_extracted_glossary=False,
            pool_max_workers=provider.max_parallel_requests if provider else 1,
            term_pool_max_workers=provider.max_parallel_requests if provider else 1,
            only_include_translated_page=payload.get("start_page") is not None,
            auto_extract_glossary=term_extraction_enabled,
            report_interval=0.5,
            ocr_mode="auto",
            split_strategy=TrackingTranslationConfig.create_max_pages_per_part_split_strategy(20),
            only_parse_generate_pdf=parse_only,
            custom_system_prompt=ACADEMIC_TRANSLATION_PROMPT,
        )
        result = None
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
                return failed(classify_engine_error(str(event.get("error", ""))))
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
        return failed(classify_engine_error(exc), type(exc).__name__)
    finally:
        if translator is not None:
            translator.client.close()

    if result is None:
        return failed("TRANSLATION_FAILED")

    source_page_indexes = (
        list(range(int(payload["start_page"]) - 1, int(payload["end_page"])))
        if payload.get("start_page") is not None
        else list(range(page_count))
    )
    artifact_validation_started = time.perf_counter()
    path_fields = {
        "bilingual": "dual_pdf_path",
        "monolingual": "mono_pdf_path",
    }
    link_candidates = {}
    for kind in payload.get("outputs", []):
        raw_path = getattr(result, path_fields[kind], None)
        if raw_path is None:
            continue
        candidate = Path(raw_path).resolve()
        if within(output_dir, candidate) and candidate.is_file():
            link_candidates[kind] = candidate
    hyperlink_metrics = restore_source_links(
        source_path,
        link_candidates,
        first_source_page=(int(payload["start_page"]) - 1 if payload.get("start_page") else 0),
    )
    links_incomplete = any(
        values["unmatched_links"]
        or values["conflicting_links"]
        or values["internal_links_not_restored"]
        for values in hyperlink_metrics.values()
    )
    stray_latin_letters_removed = {}
    for kind, artifact_path in link_candidates.items():
        removed = _remove_unmatched_latin_letters(
            source_path,
            artifact_path,
            output_kind=kind,
            source_page_indexes=source_page_indexes,
        )
        if removed:
            stray_latin_letters_removed[kind] = removed
    artifacts: dict[str, str] = {}
    total_output_bytes = 0
    expected_output_pages = (
        int(payload["end_page"]) - int(payload["start_page"]) + 1
        if payload.get("start_page") is not None
        else page_count
    )
    output_text_by_page: list[str] | None = None
    output_text_blocks_by_page: list[list[str]] | None = None
    bilingual_original_text_by_page: list[str] | None = None
    bilingual_translation_text_by_page: list[str] | None = None
    bilingual_translation_blocks_by_page: list[list[str]] | None = None
    bilingual_page_widths: list[float] | None = None
    embedded_cjk_font_names: dict[str, list[str]] = {}
    searchable_pages_by_output: dict[str, int] = {}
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
                    output_text_blocks_by_page = [
                        [str(block[4]) for block in page.get_text("blocks")] for page in translated
                    ]
                elif kind == "bilingual":
                    bilingual_page_widths = [page.rect.width for page in translated]
                    bilingual_original_text_by_page = []
                    bilingual_translation_text_by_page = []
                    bilingual_translation_blocks_by_page = []
                    for page in translated:
                        midpoint = page.rect.width / 2
                        words = page.get_text("words")
                        bilingual_original_text_by_page.append(
                            " ".join(
                                word[4] for word in words if (word[0] + word[2]) / 2 < midpoint
                            )
                        )
                        bilingual_translation_text_by_page.append(
                            " ".join(
                                word[4] for word in words if (word[0] + word[2]) / 2 >= midpoint
                            )
                        )
                        bilingual_translation_blocks_by_page.append(
                            [
                                str(block[4])
                                for block in page.get_text("blocks")
                                if (block[0] + block[2]) / 2 >= midpoint
                            ]
                        )
                page_texts = [page.get_text("text") for page in translated]
                if not parse_only and any(_han_sequence(text) for text in page_texts):
                    embedded_cjk_font_names[kind] = _embedded_cjk_fonts(translated)
                    if not embedded_cjk_font_names[kind]:
                        return failed(
                            "OUTPUT_INVALID",
                            metrics={"pdf_output": kind, "embedded_cjk_fonts": []},
                        )
                if not parse_only:
                    searchable_pages = 0
                    for page_text, page in zip(page_texts, translated, strict=True):
                        han = _han_sequence(page_text)
                        if han:
                            searchable = any(
                                page.search_for(han[index : index + 3])
                                for index in range(max(1, min(8, len(han) - 2)))
                            )
                            if not searchable:
                                return failed(
                                    "OUTPUT_INVALID",
                                    metrics={"pdf_output": kind, "pdf_text_searchable": False},
                                )
                            searchable_pages += 1
                    searchable_pages_by_output[kind] = searchable_pages
        except Exception:
            return failed("OUTPUT_INVALID")
        total_output_bytes += path.stat().st_size
        if total_output_bytes > int(payload["max_output_bytes"]):
            return failed("OUTPUT_TOO_LARGE")
        artifacts[kind] = str(path.relative_to(job_dir))

    if set(artifacts) != set(payload.get("outputs", [])):
        return failed("OUTPUT_MISSING")

    source_text_by_page: list[str] = []
    source_text_blocks_by_page: list[list[str]] = []
    source_page_widths: list[float] = []
    with pymupdf.open(source_path) as original:
        for index in source_page_indexes:
            source_page = original[index]
            source_text_by_page.append(source_page.get_text("text"))
            source_text_blocks_by_page.append(
                [str(block[4]) for block in source_page.get_text("blocks")]
            )
            source_page_widths.append(source_page.rect.width)

    tracking_metrics: dict[str, object] = {}
    tracking_flags: list[str] = []
    if not parse_only:
        tracking_validation_started = time.perf_counter()
        final_translation_pages = {}
        if output_text_by_page is not None:
            final_translation_pages["monolingual"] = output_text_by_page
        if bilingual_translation_text_by_page is not None:
            final_translation_pages["bilingual"] = bilingual_translation_text_by_page
        tracking_metrics, tracking_flags, tracking_error = inspect_translation_tracking(
            work_dir,
            required=True,
            expected_pages=expected_output_pages,
            term_required=term_extraction_enabled,
            final_translation_pages=final_translation_pages,
            repeated_running_headers=translator.repeated_running_headers,
            source_pages=source_text_by_page,
        )
        phase_metrics["tracking_validation_seconds"] = round(
            time.perf_counter() - tracking_validation_started, 3
        )
        if tracking_error:
            tracking_metrics["final_pdf_translation_text_excerpts"] = {
                "monolingual": [text[:4000] for text in (output_text_by_page or [])],
                "bilingual_translation_region": [
                    text[:4000] for text in (bilingual_translation_text_by_page or [])
                ],
            }
            return failed(tracking_error, metrics=tracking_metrics)

    bilingual_original_coverage: list[float] = []
    bilingual_page_width_ratios: list[float] = []
    if bilingual_original_text_by_page is not None:
        for local_index, (source_text, original_region) in enumerate(
            zip(source_text_by_page, bilingual_original_text_by_page, strict=True), start=1
        ):
            width_ratio = bilingual_page_widths[local_index - 1] / max(
                1.0, source_page_widths[local_index - 1]
            )
            bilingual_page_width_ratios.append(round(width_ratio, 4))
            coverage = _token_coverage(source_text, original_region)
            bilingual_original_coverage.append(round(coverage, 4))
            if not 1.8 <= width_ratio <= 2.2:
                return fail(
                    "OUTPUT_COVERAGE_FAILED",
                    budget=budget,
                    started_at=started_at,
                    metrics={
                        "pdf_output": "bilingual",
                        "failed_output_page": local_index,
                        "source_page": source_page_indexes[local_index - 1] + 1,
                        "dual_to_source_page_width_ratio": round(width_ratio, 4),
                    },
                )
            if coverage < 0.9:
                return fail(
                    "OUTPUT_COVERAGE_FAILED",
                    budget=budget,
                    started_at=started_at,
                    metrics={
                        "pdf_output": "bilingual",
                        "failed_output_page": local_index,
                        "source_page": source_page_indexes[local_index - 1] + 1,
                        "original_region_token_coverage": round(coverage, 4),
                    },
                )

    final_text_blocks = {}
    if output_text_blocks_by_page is not None:
        final_text_blocks["monolingual"] = output_text_blocks_by_page
    if bilingual_translation_blocks_by_page is not None:
        final_text_blocks["bilingual"] = bilingual_translation_blocks_by_page
    untranslated_english_runs = []
    unmatched_english_letters = []
    for kind, output_pages in final_text_blocks.items():
        for local_index, output_blocks in enumerate(output_pages):
            extras = _unmatched_english_letters(
                source_text_blocks_by_page[local_index], output_blocks
            )
            if extras:
                unmatched_english_letters.append(
                    {
                        "pdf_output": kind,
                        "output_page": local_index + 1,
                        "source_page": source_page_indexes[local_index] + 1,
                        "unmatched_source_letters": extras,
                    }
                )
            unchanged_words = _unchanged_english_run(
                source_text_blocks_by_page[local_index], output_blocks
            )
            if unchanged_words:
                untranslated_english_runs.append(
                    {
                        "pdf_output": kind,
                        "output_page": local_index + 1,
                        "source_page": source_page_indexes[local_index] + 1,
                        "unchanged_source_words": unchanged_words,
                    }
                )
    if untranslated_english_runs or unmatched_english_letters:
        return failed(
            "TRANSLATION_COVERAGE_FAILED",
            metrics={
                "final_pdf_untranslated_english_runs": untranslated_english_runs,
                "final_pdf_unmatched_english_letters": unmatched_english_letters,
            },
        )

    page_mapping = [
        {"output_page": index + 1, "source_page": source_index + 1}
        for index, source_index in enumerate(source_page_indexes)
    ]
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
        "model_request_profile": budget.request_profile() if budget is not None else {},
        "model_rate_limits": (
            {
                "requests_per_minute": provider.max_requests_per_minute,
                "tokens_per_minute": provider.max_tokens_per_minute,
                "parallel_requests": provider.max_parallel_requests,
            }
            if provider is not None
            else {}
        ),
        "source_text_characters": sum(len(text) for text in source_text_by_page),
        "mono_text_characters": sum(len(text) for text in (output_text_by_page or [])),
        "possible_untranslated_pages": untranslated_pages,
        "page_mapping": page_mapping,
        "bilingual_original_region_token_coverage": bilingual_original_coverage,
        "bilingual_page_width_ratio": bilingual_page_width_ratios,
        "embedded_cjk_fonts": embedded_cjk_font_names,
        "searchable_text_pages": searchable_pages_by_output,
        "hyperlinks": hyperlink_metrics,
        "final_pdf_stray_latin_letters_removed": stray_latin_letters_removed,
        "quality_flags": sorted(
            set(tracking_flags)
            | ({"possible_untranslated_pages"} if untranslated_pages else set())
            | ({"pdf_links_not_fully_preserved"} if links_incomplete else set())
        ),
        "output_pages": expected_output_pages,
        "translation_coverage_status": "not_run" if parse_only else "passed",
        "term_extraction_status": "not_run" if parse_only else "unknown",
    }
    phase_metrics["artifact_validation_seconds"] = round(
        time.perf_counter() - artifact_validation_started, 3
    )
    metrics.update(phase_metrics)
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
