import asyncio
import json
import logging
import os
import re
import shutil
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from babeldoc.docvision.doclayout import DocLayoutModel
from babeldoc.format.pdf.high_level import async_translate

from scisvc.babeldoc_adapter import (
    ACADEMIC_TRANSLATION_PROMPT,
    BibliographyProvenance,
    BoundedOpenAITranslator,
    TextBoxLayoutModel,
    TrackingTranslationConfig,
    _bibliography_spans,
    _document_bibliography_rows,
    _document_figure_rows,
    _document_keyword_rows,
    _document_labels,
    _document_punctuation_text,
    _document_vocabulary,
    translation_cache_binding,
)
from scisvc.content_classification import (
    DocumentVocabulary,
    FigureTextProvenance,
    bibliography_selection_state,
    is_sentence_shaped_row,
)
from scisvc.errors import SAFE_ERRORS, ServiceError, classify_engine_error
from scisvc.models import ProviderInput, alignment_record_needs_review
from scisvc.output_inspection import (
    _embedded_cjk_fonts,
    _has_retained_english_annotation,
    _page_text_searchable,
    _split_reference_blocks,
    _token_coverage,
    _unchanged_english_run,
    han_sequence,
    identifier_fidelity_records,
    inspect_translation_tracking,
    rule_collision_pages,
)
from scisvc.providers import CompletionUsage, RequestBudget

_stdout_lock = threading.Lock()


def _pdf_text_block_with_geometry(block) -> tuple[str, float, float, float, float]:
    return (
        str(block[4]),
        float(block[0]),
        float(block[1]),
        float(block[2]),
        float(block[3]),
    )


def _unrotated_page_width(page) -> float:
    """Text-block coordinates use the unrotated crop-box coordinate frame."""
    return float(page.cropbox.width)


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


def _translation_coverage_status(
    parse_only: bool,
    possible_untranslated_pages: list[int],
) -> str:
    # Content completeness only. Alignment-unverified is a checker limit,
    # reported separately in quality_review; it must not make a complete
    # translation read as partial coverage.
    if parse_only:
        return "not_run"
    return "partial" if possible_untranslated_pages else "passed"


def _required_disk_bytes(source_bytes: int, page_count: int) -> int:
    # The engine keeps per-part PDFs, merged outputs, and font-subset
    # intermediates alive at once; a 27-page paper peaked near 150 MB
    # of workspace. Failing here, before any model spend, beats an
    # engine ENOSPC at the final merge after the full translation.
    mib = 1024 * 1024
    return max(256 * mib, source_bytes * 10, page_count * 10 * mib)


class _EngineErrorCapture(logging.Handler):
    """Keep BabelDOC's own error records for the task metrics.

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
            self.records.append(record.getMessage()[:400])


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


def within(parent: Path, child: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _rect_overlap_fraction(
    rect: tuple[float, float, float, float],
    other: tuple[float, float, float, float],
) -> float:
    """Overlap area of two rects as a fraction of the first rect's area."""
    width = min(rect[2], other[2]) - max(rect[0], other[0])
    height = min(rect[3], other[3]) - max(rect[1], other[1])
    if width <= 0 or height <= 0:
        return 0.0
    area = max(1.0, (rect[2] - rect[0]) * (rect[3] - rect[1]))
    return width * height / area


_FULLWIDTH_ANCHOR_PUNCTUATION = str.maketrans(
    {"(": "（", ")": "）", "[": "［", "]": "］", ",": "，", ";": "；", ":": "：", ".": "。"}
)
_HALFWIDTH_ANCHOR_PUNCTUATION = str.maketrans(
    {"（": "(", "）": ")", "［": "[", "］": "]", "，": ",", "；": ";", "：": ":", "。": "."}
)


def _anchor_search_variants(anchor: str) -> tuple[list[str], list[str]]:
    """Search spellings for a source link anchor in the translated PDF.

    The first tier is the anchor itself plus its full/half-width
    punctuation spellings: translated text mixes both (an equation
    reference may render as ``(5)`` in one paragraph and ``（5）`` in
    the next), so every spelling is searched and the occurrences are
    pooled. The second tier strips edge punctuation, for anchors whose
    source link rect covered only part of the marker (``3.2)``,
    ``2,``); it is searched only when the first tier finds nothing,
    because the stripped token is less specific.
    """
    exact = list(
        dict.fromkeys(
            (
                anchor,
                anchor.translate(_FULLWIDTH_ANCHOR_PUNCTUATION),
                anchor.translate(_HALFWIDTH_ANCHOR_PUNCTUATION),
            )
        )
    )
    stripped = re.sub(r"^[\s.,;:)\]}(\[{]+|[\s.,;:)\]}(\[{]+$", "", anchor)
    reduced = [
        variant
        for variant in dict.fromkeys(
            (
                stripped,
                stripped.translate(_FULLWIDTH_ANCHOR_PUNCTUATION),
                stripped.translate(_HALFWIDTH_ANCHOR_PUNCTUATION),
            )
        )
        if variant and variant not in exact
    ]
    return exact, reduced


def _anchor_is_weak(anchor: str, *, reduced: bool) -> bool:
    """Whether an anchor match does not identify its referent by itself.

    A complete numeric marker (``[38]``, ``(5)``, ``3.2``) or a long
    word identifies the same referent wherever it occurs on the page,
    so reflow distance is not evidence against it. A fragment the
    source rect cut out of a larger marker (``4)`` from ``(Section
    4)``, ``48]``), a punctuation-stripped token, or a short generic
    word (``here``) can equally match an unrelated occurrence, so
    those matches are only trusted near the source position.
    """
    if reduced:
        return True
    pairs = {"(": ")", "[": "]", "{": "}", "（": "）", "［": "］"}
    closers = set(pairs.values())
    stack: list[str] = []
    for char in anchor:
        if char in pairs:
            stack.append(pairs[char])
        elif char in closers:
            if not stack or stack[-1] != char:
                return True
            stack.pop()
    if stack:
        return True
    if len(anchor.strip()) < 3:
        # A bare digit or letter (``4``, ``B.``) occurs all over a page;
        # bracketed forms (``[6]``, ``(5)``) are complete markers.
        return True
    return not any(char.isdigit() for char in anchor) and len(anchor.strip()) < 8


def _restore_source_toc(source, translated, *, first_source_page: int) -> int:
    """Write the source outline into an output that has none.

    The engine migrates the table of contents only to the bilingual
    PDF, so the monolingual PDF loses it entirely (and a merged
    recovery output loses it for either kind). Entries are page-mapped
    like internal links; destinations become plain page jumps because
    the source named destinations do not exist in the output. An
    output that already carries an outline is left untouched.
    """
    import pymupdf

    if translated.get_toc():
        return 0
    entries = []
    previous_level = 0
    for level, title, page, *rest in source.get_toc(simple=False):
        destination = rest[0] if rest and isinstance(rest[0], dict) else {}
        destination_page = destination.get("page")
        if not isinstance(destination_page, int) or destination_page < 0:
            destination_page = page - 1
        target_page = destination_page - first_source_page
        if target_page < 0 or target_page >= translated.page_count:
            continue
        level = max(1, min(int(level), previous_level + 1))
        previous_level = level
        point = destination.get("to")
        entries.append(
            [
                level,
                title,
                target_page + 1,
                {
                    "kind": pymupdf.LINK_GOTO,
                    "page": target_page,
                    "to": pymupdf.Point(point) if point is not None else pymupdf.Point(0, 0),
                },
            ]
        )
    if not entries:
        return 0
    translated.set_toc(entries)
    return len(entries)


def restore_source_links(
    source_path: Path,
    artifacts: dict[str, Path],
    *,
    first_source_page: int,
) -> dict[str, dict[str, int]]:
    """Restore source links and outline on each translated PDF.

    The engine preserves no link annotations, so every link is
    rebuilt here. On the bilingual PDF the preserved source half
    keeps the original geometry and internal links are pasted back at
    their source rect. Everywhere else (the monolingual PDF, whose
    text reflowed) internal and external links alike are located by
    searching the anchor text and assigning occurrences one-to-one
    nearest the source position; weak anchors (see
    ``_anchor_is_weak``) additionally require the match within 30% of
    the page diagonal, so a fragment is not pasted onto an unrelated
    occurrence across the page. Anchors that cannot be located are
    counted, never silently dropped.
    """
    import pymupdf

    result = {}
    # Anchor text depends only on the source page and link rect, not on
    # the artifact kind; extract it once instead of once per output.
    anchor_text_cache: dict[tuple[int, tuple[float, float, float, float]], str] = {}

    def anchor_text(source_index: int, source_page, source_link_rect) -> str:
        cache_key = (source_index, tuple(round(value, 2) for value in source_link_rect))
        cached = anchor_text_cache.get(cache_key)
        if cached is None:
            # get_textbox re-extracts every character on the page in
            # Python per link (seconds on link-dense papers) and pulls
            # in same-line text outside the link rect; clip extraction
            # is native and bounded to the rect.
            cached = re.sub(
                r"\s+",
                " ",
                source_page.get_text("text", clip=source_link_rect),
            ).strip()
            anchor_text_cache[cache_key] = cached
        return cached

    with pymupdf.open(source_path) as source:
        for kind, artifact_path in artifacts.items():
            metrics = {
                "source_links": 0,
                "restored_links": 0,
                "internal_links_restored": 0,
                "internal_links_not_restored": 0,
                "unmatched_links": 0,
                "conflicting_links": 0,
                "skipped_links": 0,
                "toc_entries_restored": 0,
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
                    weak_anchor_limit = 0.3 * (target_rect.width**2 + target_rect.height**2) ** 0.5
                    search_cache: dict[str, list] = {}
                    # search_for rebuilds the page text layer on every
                    # call unless handed a textpage; anchor searches on
                    # one page share it (inserting links changes no text).
                    target_textpage: list = [None]
                    entries = []
                    existing_links = target_page.get_links()

                    def search_anchor(
                        anchor: str,
                        _page=target_page,
                        _cache=search_cache,
                        _textpage=target_textpage,
                    ) -> tuple[list, bool]:
                        exact, reduced = _anchor_search_variants(anchor)
                        for variants, is_reduced in ((exact, False), (reduced, True)):
                            matches = []
                            for candidate in variants:
                                if candidate not in _cache:
                                    if _textpage[0] is None:
                                        # Same flags search_for uses by
                                        # default; a plain textpage loses
                                        # dehyphenation/ligature handling
                                        # and anchor matches with it.
                                        _textpage[0] = _page.get_textpage(
                                            flags=(
                                                pymupdf.TEXT_DEHYPHENATE
                                                | pymupdf.TEXT_PRESERVE_WHITESPACE
                                                | pymupdf.TEXT_PRESERVE_LIGATURES
                                                | pymupdf.TEXT_MEDIABOX_CLIP
                                            )
                                        )
                                    _cache[candidate] = _page.search_for(
                                        candidate, textpage=_textpage[0]
                                    )
                                matches.extend(_cache[candidate])
                            if matches:
                                return matches, is_reduced
                        return [], False

                    for link in source_page.get_links():
                        metrics["source_links"] += 1
                        link_kind = link.get("kind")
                        if link_kind in {pymupdf.LINK_GOTO, pymupdf.LINK_NAMED}:
                            source_destination = link.get("page")
                            destination_index = (
                                source_destination - first_source_page
                                if isinstance(source_destination, int)
                                else -1
                            )
                            if (
                                destination_index < 0
                                or destination_index >= translated.page_count
                                or link.get("from") is None
                                or link.get("to") is None
                            ):
                                metrics["internal_links_not_restored"] += 1
                                metrics["skipped_links"] += 1
                                continue

                            source_link_rect = pymupdf.Rect(link["from"])
                            destination_point = pymupdf.Point(link["to"])
                            if (
                                kind == "bilingual"
                                and abs(target_rect.width / 2 - source_rect.width) < 0.5
                                and abs(target_rect.height - source_rect.height) < 0.5
                            ):
                                destination_key = tuple(
                                    round(value, 2) for value in destination_point
                                )
                                link_rect = tuple(source_link_rect)
                                overlapping = [
                                    existing
                                    for existing in existing_links
                                    if existing.get("from") is not None
                                    and _rect_overlap_fraction(link_rect, tuple(existing["from"]))
                                    >= 0.5
                                ]
                                if overlapping:
                                    if any(
                                        existing.get("page") == destination_index
                                        and existing.get("to") is not None
                                        and tuple(round(value, 2) for value in existing["to"])
                                        == destination_key
                                        for existing in overlapping
                                    ):
                                        metrics["internal_links_restored"] += 1
                                    else:
                                        metrics["internal_links_not_restored"] += 1
                                        metrics["conflicting_links"] += 1
                                        metrics["skipped_links"] += 1
                                    continue

                                target_page.insert_link(
                                    {
                                        "kind": pymupdf.LINK_GOTO,
                                        "from": source_link_rect,
                                        "page": destination_index,
                                        "to": destination_point,
                                    }
                                )
                                existing_links.append(
                                    {
                                        "kind": pymupdf.LINK_GOTO,
                                        "from": source_link_rect,
                                        "page": destination_index,
                                        "to": destination_point,
                                    }
                                )
                                metrics["internal_links_restored"] += 1
                                changed = True
                                continue

                            # Reflowed output: locate the anchor in the
                            # translated text, like an external link.
                            destination_key = tuple(
                                round(value, 2) for value in destination_point
                            )
                            matches = [
                                pymupdf.Rect(existing["from"])
                                for existing in existing_links
                                if existing.get("page") == destination_index
                                and existing.get("to") is not None
                                and tuple(round(value, 2) for value in existing["to"])
                                == destination_key
                                and existing.get("from") is not None
                            ]
                            source_visible = anchor_text(
                                source_index, source_page, source_link_rect
                            )
                            reduced = False
                            if source_visible:
                                found, reduced = search_anchor(source_visible)
                                matches.extend(found)
                            unique_matches = {}
                            for match in matches:
                                rect_key = tuple(round(value, 2) for value in match)
                                unique_matches.setdefault(rect_key, pymupdf.Rect(rect_key))
                            matches = list(unique_matches.values())
                            if not matches:
                                metrics["internal_links_not_restored"] += 1
                                continue
                            entries.append(
                                {
                                    "uri": None,
                                    "page": destination_index,
                                    "to": destination_point,
                                    "source_rect": source_link_rect,
                                    "matches": matches,
                                    "weak_anchor": bool(source_visible)
                                    and _anchor_is_weak(source_visible, reduced=reduced),
                                    "anchor_length": len(source_visible),
                                }
                            )
                            continue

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
                            if link_kind == pymupdf.LINK_GOTOR:
                                metrics["internal_links_not_restored"] += 1
                            metrics["skipped_links"] += 1
                            continue
                        try:
                            source_link_rect = pymupdf.Rect(link["from"])
                            source_visible = anchor_text(
                                source_index, source_page, source_link_rect
                            )
                        except (KeyError, TypeError, ValueError):
                            source_link_rect = pymupdf.Rect(0, 0, 0, 0)
                            source_visible = ""
                        matches = [
                            pymupdf.Rect(existing["from"])
                            for existing in existing_links
                            if existing.get("uri") == uri and existing.get("from") is not None
                        ]
                        if source_visible:
                            found, _reduced = search_anchor(source_visible)
                            matches.extend(found)
                        unique_matches = {}
                        for match in matches:
                            rect_key = tuple(round(value, 2) for value in match)
                            unique_matches.setdefault(rect_key, pymupdf.Rect(rect_key))
                        matches = list(unique_matches.values())
                        if not matches:
                            metrics["unmatched_links"] += 1
                            continue
                        entries.append(
                            {
                                "uri": uri,
                                "page": None,
                                "to": None,
                                "source_rect": source_link_rect,
                                "matches": matches,
                                "weak_anchor": False,
                                "anchor_length": len(source_visible),
                            }
                        )

                    # Assign target occurrences one-to-one, specific
                    # anchors before weak ones so a fragment cannot claim
                    # glyphs inside a whole marker (the ``1`` in
                    # ``(13)``) ahead of that marker's own link. Within a
                    # specificity tier this keeps equal anchor text at
                    # separate source positions tied to the closest
                    # corresponding occurrence in the reconstructed
                    # layout, and leaves genuinely ambiguous links unlinked.
                    candidates = []
                    for entry_index, entry in enumerate(entries):
                        rects = {
                            tuple(round(value, 2) for value in match) for match in entry["matches"]
                        }
                        source_anchor = entry["source_rect"]
                        source_x = (source_anchor.x0 + source_anchor.x1) * scale_x / 2
                        source_y = (source_anchor.y0 + source_anchor.y1) * scale_y / 2
                        max_distance = weak_anchor_limit if entry["weak_anchor"] else None
                        for rect_key in rects:
                            match = pymupdf.Rect(rect_key)
                            target_x = (match.x0 + match.x1) / 2
                            target_y = (match.y0 + match.y1) / 2
                            distance = (source_x - target_x) ** 2 + (source_y - target_y) ** 2
                            if max_distance is not None and distance > max_distance**2:
                                continue
                            candidates.append(
                                (
                                    entry["weak_anchor"],
                                    -entry["anchor_length"],
                                    distance,
                                    entry_index,
                                    rect_key,
                                    match,
                                )
                            )
                    assigned_entries: set[int] = set()
                    assigned_rects: list[tuple[float, float, float, float]] = []
                    assignments = []
                    for _weak, _length, _distance, entry_index, rect_key, match in sorted(
                        candidates
                    ):
                        if entry_index in assigned_entries:
                            continue
                        # Two anchors cannot occupy the same glyphs: a
                        # short fragment whose nearest occurrence lies
                        # inside another anchor's rect (the ``4`` in
                        # ``3.4``) is a different referent, so the entry
                        # takes its next occurrence instead of pasting
                        # over the other link.
                        if any(
                            _rect_overlap_fraction(rect_key, assigned) >= 0.5
                            or _rect_overlap_fraction(assigned, rect_key) >= 0.5
                            for assigned in assigned_rects
                        ):
                            continue
                        assigned_entries.add(entry_index)
                        assigned_rects.append(rect_key)
                        assignments.append((entries[entry_index], match))
                    for entry_index, entry in enumerate(entries):
                        if entry_index in assigned_entries:
                            continue
                        if entry["uri"] is not None:
                            metrics["unmatched_links"] += 1
                        else:
                            metrics["internal_links_not_restored"] += 1

                    for entry, match in assignments:
                        match_rect = tuple(match)
                        overlapping = [
                            existing
                            for existing in existing_links
                            if existing.get("from") is not None
                            and _rect_overlap_fraction(match_rect, tuple(existing["from"])) >= 0.5
                        ]
                        if entry["uri"] is not None:
                            same_link = any(
                                existing.get("uri") == entry["uri"] for existing in overlapping
                            )
                        else:
                            destination_key = tuple(round(value, 2) for value in entry["to"])
                            same_link = any(
                                existing.get("page") == entry["page"]
                                and existing.get("to") is not None
                                and tuple(round(value, 2) for value in existing["to"])
                                == destination_key
                                for existing in overlapping
                            )
                        if overlapping:
                            if same_link:
                                if entry["uri"] is not None:
                                    metrics["restored_links"] += 1
                                else:
                                    metrics["internal_links_restored"] += 1
                            else:
                                if entry["uri"] is None:
                                    metrics["internal_links_not_restored"] += 1
                                metrics["conflicting_links"] += 1
                                metrics["skipped_links"] += 1
                            continue
                        if entry["uri"] is not None:
                            inserted = {
                                "kind": pymupdf.LINK_URI,
                                "from": match,
                                "uri": entry["uri"],
                            }
                        else:
                            inserted = {
                                "kind": pymupdf.LINK_GOTO,
                                "from": match,
                                "page": entry["page"],
                                "to": entry["to"],
                            }
                        target_page.insert_link(inserted)
                        existing_links.append(inserted)
                        if entry["uri"] is not None:
                            metrics["restored_links"] += 1
                        else:
                            metrics["internal_links_restored"] += 1
                        changed = True
                metrics["toc_entries_restored"] = _restore_source_toc(
                    source, translated, first_source_page=first_source_page
                )
                if metrics["toc_entries_restored"]:
                    changed = True
                if changed:
                    translated.save(temporary, garbage=0, deflate=False)
            if changed:
                os.replace(temporary, artifact_path)
            result[kind] = metrics
    return result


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
            progress.get("budget"),
            progress.get("started_at"),
            _worker_failure_metrics(progress, exc),
        )


async def _run_task(payload: dict, progress_state: dict) -> int:
    import pymupdf

    started_at = time.monotonic()
    worker_cpu_started = time.process_time()
    budget: RequestBudget | None = None
    phase_metrics: dict[str, object] = {}
    # Shared with run()'s failure wrapper so an unexpected exception
    # anywhere below reports the stage it died in, with the usage and
    # phase evidence accumulated so far, instead of a bare
    # ENGINE_WORKER_FAILED with only the exception class name. Named
    # progress_state because the engine loop rebinds ``progress`` to
    # the percent float.
    progress_state.update(
        stage="preflight", started_at=started_at, phase_metrics=phase_metrics
    )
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
            start, end = payload.get("start_page"), payload.get("end_page")
            if start is not None and (start < 1 or end > page_count):
                return failed("PAGE_RANGE_OUT_OF_BOUNDS")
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
    # A page selection can start inside a bibliography, past its
    # References heading: neither routing nor the coverage gate can
    # derive the region from the selected rows alone, so the spans
    # from the full document carry the region state in.
    bibliography_initial_inside = False
    bibliography_only_selection = False
    if bibliography_spans and payload.get("start_page") is not None:
        start_page = int(payload["start_page"])
        end_page = int(payload.get("end_page") or start_page)
        bibliography_initial_inside, bibliography_only_selection = bibliography_selection_state(
            bibliography_spans, start_page, end_page
        )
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

    provider_values = payload.get("provider") or {}
    lang_in = payload["source_language"]
    lang_out = payload["target_language"]
    parse_only = bool(payload.get("parse_only", False))
    # Page-range previews build the same consolidated glossary as a
    # full task: one bounded request, counted in the same budget.
    # Without it a preview's terminology is unguided and does not
    # represent the full translation the user is deciding on.
    glossary_enabled = not parse_only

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
        progress_state["budget"] = budget
        translator = BoundedOpenAITranslator(provider, lang_in, lang_out, budget)
        cache_root = payload.get("translation_cache_root")
        if cache_root and payload.get("client_id") and payload.get("source_sha256"):
            binding = translation_cache_binding(
                str(payload["client_id"]),
                str(payload["source_sha256"]),
                provider,
                lang_in,
                lang_out,
            )
            translator.attach_translation_cache(
                Path(cache_root) / f"{binding}.jsonl",
                start_page=payload.get("start_page"),
                end_page=payload.get("end_page"),
            )
        translator.document_labels = document_labels
        # The engine splits the selection into 20-page parts (see
        # split_strategy below) and the glossary is built once per
        # part, merged across parts; the translator needs the part
        # count to tell a complete cached glossary from one an
        # interrupted attempt left covering only the first parts.
        selected_pages = (
            int(payload["end_page"]) - int(payload["start_page"]) + 1
            if payload.get("start_page") is not None
            else page_count
        )
        translator.expected_glossary_parts = (selected_pages + 19) // 20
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
                phase_metrics["batch_validation_failures"] = (
                    translator.batch_validation_failures
                )
            # Glossary measurement must survive task failure: a run
            # that spent its budget and then failed coverage is
            # exactly where adherence evidence matters, and the
            # success-path metrics below never execute for it.
            phase_metrics["figure_rows_registered"] = (
                translator.figure_rows.registered_rows
            )
            phase_metrics["glossary_status"] = translator.glossary_status
            phase_metrics["glossary_terms"] = translator.glossary_terms
            phase_metrics["glossary_builds"] = translator.glossary_builds
            phase_metrics["glossary_entries"] = translator.glossary_entries
            phase_metrics["glossary_adherence"] = translator.glossary_adherence()
            phase_metrics["glossary_review"] = translator.glossary_review
            phase_metrics["translation_cache_loaded"] = translator.persistent_cache_loaded
            phase_metrics["translation_cache_hits"] = translator.persistent_cache_hits
            phase_metrics["translation_cache_glossary_reused"] = (
                translator.persistent_glossary_reused
            )
            if translator.persistent_cache_unavailable:
                phase_metrics["translation_cache_unavailable"] = True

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
                    {"engine_error": str(event.get("error", ""))[:400]},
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
                "engine_error": f"{type(exc).__name__}: {exc}"[:400],
                "engine_error_type": type(exc).__name__,
            },
        )
    finally:
        logging.getLogger("babeldoc").removeHandler(engine_errors)
        collect_engine_evidence()
        if translator is not None:
            translator.close_translation_cache()
            translator.client.close()

    if translator and translator.fatal_provider_error is not None:
        return failed(translator.fatal_provider_error.code)
    if result is None and engine_failure is None:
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
            recovered = _merge_part_outputs(
                work_dir, output_dir, kind, source_path.stem, lang_out
            )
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
        first_source_page=(int(payload["start_page"]) - 1 if payload.get("start_page") else 0),
    )
    links_incomplete = any(
        values["unmatched_links"]
        or values["conflicting_links"]
        or values["internal_links_not_restored"]
        for values in hyperlink_metrics.values()
    )
    artifacts: dict[str, str] = {}
    total_output_bytes = 0
    expected_output_pages = (
        int(payload["end_page"]) - int(payload["start_page"]) + 1
        if payload.get("start_page") is not None
        else page_count
    )
    output_text_by_page: list[str] | None = None
    output_text_blocks_by_page: list[list[str]] | None = None
    output_geometry_blocks_by_page: list[list[tuple[str, float, float, float, float]]] | None = None
    bilingual_original_text_by_page: list[str] | None = None
    bilingual_translation_text_by_page: list[str] | None = None
    bilingual_translation_blocks_by_page: list[list[str]] | None = None
    bilingual_translation_geometry_blocks_by_page: (
        list[list[tuple[str, float, float, float, float]]] | None
    ) = None
    bilingual_page_widths: list[float] | None = None
    embedded_cjk_font_names: dict[str, list[str]] = {}
    searchable_pages_by_output: dict[str, int] = {}
    unsearchable_pages_by_output: dict[str, list[int]] = {}
    rule_collision_pages_by_output: dict[str, list[int]] = {}
    progress_state["stage"] = "artifact_validation"
    for kind in payload.get("outputs", []):
        path = resolved_paths[kind]
        if not within(output_dir, path) or not path.is_file() or path.stat().st_size < 8:
            return failed("OUTPUT_INVALID", metrics={"pdf_output": kind})
        try:
            with pymupdf.open(path) as translated:
                if not translated.is_pdf or translated.is_encrypted:
                    return failed("OUTPUT_INVALID")
                if translated.page_count != expected_output_pages:
                    return failed("OUTPUT_COVERAGE_FAILED")
                page_texts = [page.get_text("text") for page in translated]
                if kind == "monolingual":
                    output_text_by_page = page_texts
                    output_pdf_blocks = [page.get_text("blocks") for page in translated]
                    output_text_blocks_by_page = [
                        [str(block[4]) for block in blocks] for blocks in output_pdf_blocks
                    ]
                    output_geometry_blocks_by_page = [
                        [_pdf_text_block_with_geometry(block) for block in blocks]
                        for blocks in output_pdf_blocks
                    ]
                elif kind == "bilingual":
                    bilingual_page_widths = [_unrotated_page_width(page) for page in translated]
                    bilingual_original_text_by_page = []
                    bilingual_translation_text_by_page = []
                    bilingual_translation_blocks_by_page = []
                    bilingual_translation_geometry_blocks_by_page = []
                    for page in translated:
                        midpoint = _unrotated_page_width(page) / 2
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
                        translation_blocks = [
                            block
                            for block in page.get_text("blocks")
                            if (block[0] + block[2]) / 2 >= midpoint
                        ]
                        bilingual_translation_blocks_by_page.append(
                            [str(block[4]) for block in translation_blocks]
                        )
                        bilingual_translation_geometry_blocks_by_page.append(
                            [_pdf_text_block_with_geometry(block) for block in translation_blocks]
                        )
                if not parse_only and any(han_sequence(text) for text in page_texts):
                    embedded_cjk_font_names[kind] = _embedded_cjk_fonts(translated)
                    if not embedded_cjk_font_names[kind]:
                        return failed(
                            "OUTPUT_INVALID",
                            metrics={"pdf_output": kind, "embedded_cjk_fonts": []},
                        )
                if not parse_only:
                    # The searchable check proves the CJK text layer
                    # works; it is a document property, not a
                    # per-page one. A sparse page (a references
                    # page carrying a few translated venue
                    # fragments, eight Han on a real 25-page paper)
                    # whose stray glyphs search cannot find must
                    # not destroy a complete translation -- it is
                    # reported for review instead. Only an output
                    # where no Han page is searchable has a broken
                    # text layer and fails.
                    searchable_pages = 0
                    unsearchable_pages: list[int] = []
                    for page_number, (page_text, page) in enumerate(
                        zip(page_texts, translated, strict=True), start=1
                    ):
                        if han_sequence(page_text):
                            if _page_text_searchable(page, page_text):
                                searchable_pages += 1
                            else:
                                unsearchable_pages.append(page_number)
                    if unsearchable_pages and not searchable_pages:
                        return failed(
                            "OUTPUT_INVALID",
                            metrics={
                                "pdf_output": kind,
                                "pdf_text_searchable": False,
                                "pdf_unsearchable_pages": unsearchable_pages,
                            },
                        )
                    searchable_pages_by_output[kind] = searchable_pages
                    if unsearchable_pages:
                        unsearchable_pages_by_output[kind] = unsearchable_pages
                    # A retained rule striking through reflowed text
                    # is invisible to every text check; report the
                    # pages for review (see rule_collision_pages).
                    collisions = rule_collision_pages(translated)
                    if collisions:
                        rule_collision_pages_by_output[kind] = collisions
        except Exception:
            return failed("OUTPUT_INVALID")
        total_output_bytes += path.stat().st_size
        if total_output_bytes > int(payload["max_output_bytes"]):
            return failed("OUTPUT_TOO_LARGE")
        artifacts[kind] = str(path.relative_to(job_dir))

    if set(artifacts) != set(payload.get("outputs", [])):
        return failed(
            "OUTPUT_MISSING",
            metrics={
                "missing_outputs": sorted(
                    set(payload.get("outputs", [])) - set(artifacts)
                )
            },
        )

    source_text_by_page: list[str] = []
    source_text_blocks_by_page: list[list[str]] = []
    source_geometry_blocks_by_page: list[list[tuple[str, float, float, float, float]]] = []
    reference_blocks_by_page: list[set[int]] = []
    source_page_widths: list[float] = []
    with pymupdf.open(source_path) as original:
        for index in source_page_indexes:
            source_page = original[index]
            source_text_by_page.append(source_page.get_text("text"))
            blocks = source_page.get_text("blocks")
            source_text_blocks_by_page.append([str(block[4]) for block in blocks])
            source_geometry_blocks_by_page.append(
                [_pdf_text_block_with_geometry(block) for block in blocks]
            )
            reference_blocks_by_page.append(
                _split_reference_blocks(blocks, index + 1, bibliography_spans)
            )
            source_page_widths.append(_unrotated_page_width(source_page))

    tracking_metrics: dict[str, object] = {}
    tracking_flags: list[str] = []
    tracking_retained_texts: dict[int, list[tuple[str, ...]]] = {}
    if not parse_only:
        tracking_validation_started = time.perf_counter()
        final_translation_pages = {}
        if output_text_by_page is not None:
            final_translation_pages["monolingual"] = output_text_by_page
        if bilingual_translation_text_by_page is not None:
            final_translation_pages["bilingual"] = bilingual_translation_text_by_page
        progress_state["stage"] = "tracking_inspection"
        tracking_metrics, tracking_flags, tracking_error = inspect_translation_tracking(
            work_dir,
            required=True,
            expected_pages=expected_output_pages,
            final_translation_pages=final_translation_pages,
            document_labels=translator.document_labels,
            keyword_rows=translator.keyword_rows,
            source_pages=source_text_by_page,
            retained_texts=tracking_retained_texts,
            bibliography_initial_inside=bibliography_initial_inside,
            bibliography_provenance=document_bibliography_rows,
            figure_provenance=figure_rows,
            figure_source_page_offset=(source_page_indexes[0] if source_page_indexes else 0),
            document_vocabulary=document_vocabulary,
        )
        phase_metrics["tracking_validation_seconds"] = round(
            time.perf_counter() - tracking_validation_started, 3
        )
        if tracking_error:
            # Metrics persist with the job record and are returned by
            # the API; they carry structure (pages, counts, codes),
            # never paper or translation text.
            tracking_metrics["final_pdf_translation_characters"] = {
                "monolingual": [len(text) for text in (output_text_by_page or [])],
                "bilingual_translation_region": [
                    len(text) for text in (bilingual_translation_text_by_page or [])
                ],
            }
            return failed(tracking_error, metrics=tracking_metrics)

    # Figure lines the engine never extracts (rotated axis labels,
    # ticks) cannot appear in the tracking record, so tracking
    # inspection cannot exempt them; the layout registry's geometry
    # evidence covers them here instead. Sentence-shaped lines stay
    # under the unchanged-English gate, matching the routing bound.
    if not parse_only and figure_rows:
        first_source_page = source_page_indexes[0] if source_page_indexes else 0
        for source_page_number, lines in figure_rows.retained_lines_by_page().items():
            local_page = source_page_number - first_source_page + 1
            if 1 <= local_page <= expected_output_pages:
                tracking_retained_texts.setdefault(local_page, []).extend(
                    (line,) for line in lines if not is_sentence_shaped_row(line)
                )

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
    final_geometry_blocks = {}
    if output_text_blocks_by_page is not None:
        final_text_blocks["monolingual"] = output_text_blocks_by_page
        final_geometry_blocks["monolingual"] = output_geometry_blocks_by_page
    if bilingual_translation_blocks_by_page is not None:
        final_text_blocks["bilingual"] = bilingual_translation_blocks_by_page
        final_geometry_blocks["bilingual"] = bilingual_translation_geometry_blocks_by_page
    # Parse-only runs reconstruct the source without translating it,
    # so unchanged English is the expected output, not a coverage
    # failure; every other coverage check above already skips them.
    progress_state["stage"] = "final_validation"
    untranslated_english_runs = []
    alignment_unverified_pages: set[int] = set()
    alignment_review_pages: set[int] = set()
    alignment_unverified_records = []
    for kind, output_pages in () if parse_only else final_text_blocks.items():
        for local_index, output_blocks in enumerate(output_pages):
            geometry_pages = final_geometry_blocks[kind]
            output_geometry_blocks = (
                geometry_pages[local_index] if geometry_pages else output_blocks
            )
            output_x_offset = (
                -bilingual_page_widths[local_index] / 2 if kind == "bilingual" else 0.0
            )
            alignment_status = {}
            (
                unchanged_words,
                _unchanged_excerpt,
                unchanged_block_index,
                unchanged_word_offset,
            ) = _unchanged_english_run(
                source_geometry_blocks_by_page[local_index],
                output_geometry_blocks,
                retained_texts=tracking_retained_texts.get(local_index + 1, ()),
                reference_blocks=reference_blocks_by_page[local_index],
                output_x_offset=output_x_offset,
                alignment_status=alignment_status,
            )
            if alignment_status.get("alignment_unverified"):
                alignment_unverified_pages.add(local_index + 1)
                # Magnitude travels with the record so the review
                # contract can grade a heading fragment below a page
                # whose correspondence is broadly unproven. Counts and
                # character shares are structural evidence, independent
                # of the classification that routed translation; the
                # record still carries no paper text.
                def block_texts(blocks):
                    return [
                        block[0] if isinstance(block, tuple) else str(block) for block in blocks
                    ]

                source_texts = block_texts(source_geometry_blocks_by_page[local_index])
                output_texts = block_texts(output_geometry_blocks)
                source_indices = alignment_status.get("unverified_source_block_indices", [])
                output_indices = alignment_status.get("unverified_output_block_indices", [])

                def magnitude(texts, indices):
                    page_characters = sum(len(text.strip()) for text in texts)
                    unverified_characters = sum(
                        len(texts[index].strip()) for index in indices if index < len(texts)
                    )
                    share = (
                        unverified_characters / page_characters if page_characters else 0.0
                    )
                    return unverified_characters, page_characters, round(share, 4)

                source_chars, source_page_chars, source_share = magnitude(
                    source_texts, source_indices
                )
                output_chars, output_page_chars, output_share = magnitude(
                    output_texts, output_indices
                )
                record = {
                    "pdf_output": kind,
                    "output_page": local_index + 1,
                    "source_page": source_page_indexes[local_index] + 1,
                    "geometry_anchor_count": alignment_status.get("geometry_anchor_count", 0),
                    "unverified_source_block_indices": source_indices,
                    "unverified_output_block_indices": output_indices,
                    "candidate_scan_truncated": alignment_status.get(
                        "candidate_scan_truncated", False
                    ),
                    "unverified_source_characters": source_chars,
                    "source_page_characters": source_page_chars,
                    "unverified_source_char_share": source_share,
                    "largest_unverified_source_block_words": max(
                        (
                            len(re.findall(r"[A-Za-z]+", source_texts[index]))
                            for index in source_indices
                            if index < len(source_texts)
                        ),
                        default=0,
                    ),
                    "unverified_output_characters": output_chars,
                    "output_page_characters": output_page_chars,
                    "unverified_output_char_share": output_share,
                }
                alignment_unverified_records.append(record)
                if alignment_record_needs_review(record) is not False:
                    alignment_review_pages.add(local_index + 1)
            if unchanged_words:
                untranslated_english_runs.append(
                    {
                        "pdf_output": kind,
                        "output_page": local_index + 1,
                        "source_page": source_page_indexes[local_index] + 1,
                        "unchanged_source_words": unchanged_words,
                        "source_block_index": unchanged_block_index,
                        "window_word_offset": unchanged_word_offset,
                    }
                )
    # A one- or two-word unchanged run is not whole-paper failure
    # evidence: figure axis labels ("average return", SAC pp.6-8,14)
    # live inside the figure region the engine never extracts as a
    # paragraph, and single residual words inside translated prose
    # are legitimately retained terms as often as leaks. The
    # paragraph coverage gate already passed; these pages go to
    # possible_untranslated review instead of withholding the whole
    # translation. Runs of three or more unchanged words remain a
    # hard coverage failure.
    hard_english_runs = [
        run for run in untranslated_english_runs if run["unchanged_source_words"] >= 3
    ]
    if hard_english_runs:
        return failed(
            "TRANSLATION_COVERAGE_FAILED",
            metrics={
                "final_pdf_untranslated_english_runs": untranslated_english_runs,
            },
        )
    residual_english_pages = {
        run["output_page"] for run in untranslated_english_runs
    }

    page_mapping = [
        {"output_page": index + 1, "source_page": source_index + 1}
        for index, source_index in enumerate(source_page_indexes)
    ]
    # possible_untranslated_pages sources: retained natural-language
    # annotation (pseudocode steps, formula brace annotations) still
    # in English in the final PDF, which policy keeps for layout,
    # and one-/two-word unchanged runs (figure labels, residual
    # terms) -- both for reader review, neither withholding the
    # translation.
    # Tracking inspection no longer contributes pages: a zero-Han row
    # that passed validation is one judged to need no Han, and flagging
    # it contradicted the coverage gate.
    untranslated_pages: list[int] = []
    if not parse_only:
        for local_index, source_blocks in enumerate(source_text_blocks_by_page):
            if any(
                _has_retained_english_annotation(source_blocks, output_pages[local_index])
                for output_pages in final_text_blocks.values()
            ):
                untranslated_pages.append(local_index + 1)
    untranslated_pages = sorted(set(untranslated_pages) | residual_english_pages)

    # Identifier fidelity is a review signal, not a gate: a deformed
    # arXiv number inside a retained reference entry is real damage
    # a reader must see, but withholding the whole translation for
    # it would punish the reader twice. Parse-only output is the
    # source reconstructed, so it is not judged.
    identifier_records: list[dict] = []
    if not parse_only:
        identifier_outputs = {}
        if output_text_by_page is not None:
            identifier_outputs["monolingual"] = output_text_by_page
        if bilingual_translation_text_by_page is not None:
            identifier_outputs["bilingual"] = bilingual_translation_text_by_page
        identifier_records = [
            {
                **record,
                "source_page": source_page_indexes[record["output_page"] - 1] + 1,
            }
            for record in identifier_fidelity_records(source_text_by_page, identifier_outputs)
        ]
    identifier_fidelity_pages = sorted({record["output_page"] for record in identifier_records})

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
        "identifier_fidelity_pages": identifier_fidelity_pages,
        "identifier_fidelity": identifier_records,
        "alignment_unverified_pages": sorted(alignment_unverified_pages),
        "final_pdf_alignment_unverified": alignment_unverified_records,
        "page_mapping": page_mapping,
        "bilingual_original_region_token_coverage": bilingual_original_coverage,
        "bilingual_page_width_ratio": bilingual_page_width_ratios,
        "embedded_cjk_fonts": embedded_cjk_font_names,
        "searchable_text_pages": searchable_pages_by_output,
        "pdf_unsearchable_pages": sorted(
            {page for pages in unsearchable_pages_by_output.values() for page in pages}
        ),
        "pdf_rule_collision_pages": sorted(
            {page for pages in rule_collision_pages_by_output.values() for page in pages}
        ),
        "hyperlinks": hyperlink_metrics,
        "quality_flags": sorted(
            set(tracking_flags)
            | ({"pdf_links_not_fully_preserved"} if links_incomplete else set())
            | ({"possible_untranslated_pages"} if untranslated_pages else set())
            | ({"identifier_fidelity"} if identifier_fidelity_pages else set())
            # The flag follows the graded review signal, not every
            # diagnostic record: sub-threshold pages remain visible in
            # alignment_unverified_pages and the detail records.
            | ({"alignment_unverified"} if alignment_review_pages else set())
            | ({"pdf_text_not_fully_searchable"} if unsearchable_pages_by_output else set())
            | ({"pdf_rule_collision"} if rule_collision_pages_by_output else set())
        ),
        "output_pages": expected_output_pages,
        "translation_coverage_status": _translation_coverage_status(
            parse_only,
            untranslated_pages,
        ),
        "glossary_status": translator.glossary_status if translator else "not_run",
        "glossary_terms": translator.glossary_terms if translator else 0,
        "glossary_builds": translator.glossary_builds if translator else 0,
        "glossary_entries": translator.glossary_entries if translator else [],
        "glossary_adherence": translator.glossary_adherence() if translator else None,
        "glossary_review": translator.glossary_review if translator else None,
    }
    phase_metrics["artifact_validation_seconds"] = round(
        time.perf_counter() - artifact_validation_started, 3
    )
    # Tracking adds diagnostics; final coverage also includes retained text
    # found in the rendered PDFs, so those final page results must win.
    metrics = {**tracking_metrics, **phase_metrics, **metrics}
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
