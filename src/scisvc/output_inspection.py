"""Post-run inspection of translation output: tracking record and final PDF.

Two checks decide whether a finished translation may be delivered:
the engine's tracking record (every paragraph accounted for, nothing
left untranslated without retention evidence, final-PDF Han coverage)
and the rendered PDF itself (no long unchanged-English run, searchable
text layer, embedded CJK fonts, bilingual original-region coverage).
They consume the same classification and paragraph validation as
translation execution, but they are not engine adaptation: the worker
orchestrates the job and calls these checks, and the adapter only
translates. Keeping inspection separate means a gate cannot quietly
reuse routing internals -- it reads the tracking record and the PDF,
the same artifacts a reviewer would.
"""

import json
import re
import unicodedata
from collections import Counter
from collections.abc import Iterable
from pathlib import Path

from scisvc.babeldoc_adapter import (
    _layout_label,
    _paragraph_input,
    _preserve_document_label,
    _terminal_formula_prose_source,
    _title_fragment_context,
)
from scisvc.content_classification import (
    KEYWORD_LIST_LABEL,
    _is_pseudocode_block,
    _retention_evidence,
    bibliography_region,
    classify_row,
    is_acm_citation,
    is_bibliography_heading,
    is_section_heading_row,
    keyword_row_key,
)
from scisvc.errors import ServiceError
from scisvc.glossary import normalize_term_text
from scisvc.paragraph_validation import validate_paragraph
from scisvc.translation_quality import (
    _FUNCTION_WORDS,
    MARKER_PATTERN,
    _has_han,
    numeric_tokens,
)

_MARKER_PATTERN = MARKER_PATTERN


def _tracker_error_category(message: str) -> str:
    if "protected" in message or "placeholder" in message:
        return "protected_content"
    if "json" in message or "structure" in message:
        return "structured_output"
    if "same as input" in message or "unchanged" in message or "edit distance" in message:
        return "source_echo_or_low_edit_distance"
    if "too long or too short" in message:
        return "output_length_ratio"
    if "truncat" in message or "too long" in message:
        return "incomplete_or_oversized_output"
    if "refus" in message:
        return "model_refusal"
    if "timeout" in message:
        return "provider_timeout"
    return "provider_or_engine_error"


def _restore_babeldoc_placeholders(output: str, placeholders: object) -> str:
    if not isinstance(placeholders, list):
        return output
    for item in placeholders:
        if not isinstance(item, dict):
            continue
        marker = item.get("placeholder")
        original = item.get("formula_chars")
        if not isinstance(marker, str) or not isinstance(original, str):
            continue
        if output.count(marker) != 1:
            raise ServiceError(
                "PROTECTED_CONTENT_MISMATCH",
                "The PDF engine changed a protected formula placeholder.",
                422,
            )
        output = output.replace(marker, original, 1)
    return output


def _translation_source_key(value: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", value)).strip()


def _tracking_layout(paragraph: dict, trackers: list[dict]) -> tuple[str, bool]:
    position = paragraph.get("multi_paragraph_index")
    if type(position) is not int or position < 0:
        return "", False
    for tracker in reversed(trackers):
        prompt = tracker.get("input")
        if not isinstance(prompt, str):
            continue
        input_rows = _paragraph_input(prompt)
        if input_rows is None:
            continue
        _prefix, rows, _space = input_rows
        if position >= len(rows):
            continue
        _contexts, forced_ids = _title_fragment_context(rows)
        row = rows[position]
        return _layout_label(row), row.get("id") in forced_ids
    return "", False


def _final_pdf_preserves_source_numbers(
    source: str,
    source_pages: list[str] | None,
    final_translation_pages: dict[str, list[str]] | None,
) -> bool:
    if not source_pages or not final_translation_pages:
        return False
    source_text = normalize_term_text(source)
    normalized_pages = [normalize_term_text(page) for page in source_pages]
    page_window = next(
        ([index] for index, page in enumerate(normalized_pages) if source_text in page),
        None,
    )
    if page_window is None:
        page_window = next(
            (
                [index, index + 1]
                for index in range(len(normalized_pages) - 1)
                if source_text
                and source_text in normalized_pages[index] + " " + normalized_pages[index + 1]
            ),
            None,
        )
    if page_window is None:
        source_words = Counter(re.findall(r"[^\W_]+", source_text, flags=re.UNICODE))
        word_count = sum(source_words.values())
        best_score = 0.0
        best_window = None
        for width in (1, 2):
            for start in range(len(normalized_pages) - width + 1):
                window = " ".join(normalized_pages[start : start + width])
                page_words = Counter(re.findall(r"[^\W_]+", window, flags=re.UNICODE))
                matched = sum(min(count, page_words[word]) for word, count in source_words.items())
                score = matched / word_count if word_count else 0.0
                if score > best_score:
                    best_score = score
                    best_window = list(range(start, start + width))
        if best_score < 0.7:
            return False
        page_window = best_window
    if not page_window:
        return False

    expected = Counter(numeric_tokens(source))
    if not expected:
        return False
    for output_pages in final_translation_pages.values():
        if len(output_pages) != len(source_pages):
            return False
        actual = Counter(numeric_tokens(" ".join(output_pages[index] for index in page_window)))
        if any(actual[token] < count for token, count in expected.items()):
            return False
    return True


def han_sequence(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text)
    return "".join(re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]", normalized))


def _han_bigram_coverage(expected: str, actual: str) -> float:
    if not expected:
        return 1.0
    if len(expected) == 1:
        return 1.0 if expected in actual else 0.0
    expected_ngrams = Counter(expected[index : index + 2] for index in range(len(expected) - 1))
    actual_ngrams = Counter(actual[index : index + 2] for index in range(len(actual) - 1))
    matched = sum(min(count, actual_ngrams[gram]) for gram, count in expected_ngrams.items())
    return matched / sum(expected_ngrams.values())


def _duplicate_page_translation(
    source: str,
    page_groups: list[tuple[int, list[dict]]],
    final_translation_pages: dict[str, list[str]],
    layout_label: str,
) -> str | None:
    source_key = _translation_source_key(source)
    if not source_key or not final_translation_pages:
        return None

    for page_number, paragraphs in page_groups:
        for start in range(len(paragraphs)):
            source_parts = []
            output_parts = []
            for candidate in paragraphs[start : start + 16]:
                candidate_source = candidate.get("pdf_unicode")
                candidate_output = candidate.get("output")
                if (
                    not isinstance(candidate_source, str)
                    or not isinstance(candidate_output, str)
                    or not candidate_output.strip()
                ):
                    break
                try:
                    restored_output = _restore_babeldoc_placeholders(
                        candidate_output, candidate.get("placeholders")
                    )
                except ServiceError:
                    break
                source_parts.append(candidate_source)
                output_parts.append(restored_output)
                combined_source_key = _translation_source_key(" ".join(source_parts))
                if combined_source_key == source_key:
                    combined_output = "".join(output_parts)
                    try:
                        validate_paragraph(
                            source, combined_output, layout_label=layout_label, required=True
                        )
                    except ServiceError:
                        break
                    translated_han = han_sequence(combined_output)
                    if translated_han and all(
                        page_number <= len(pages)
                        and translated_han in han_sequence(pages[page_number - 1])
                        for pages in final_translation_pages.values()
                    ):
                        return combined_output
                    break
                if len(combined_source_key) > len(source_key) or not source_key.startswith(
                    combined_source_key
                ):
                    break
    return None


def inspect_translation_tracking(
    work_dir: Path,
    *,
    required: bool,
    expected_pages: int | None = None,
    final_translation_pages: dict[str, list[str]] | None = None,
    document_labels: set[str] | None = None,
    source_pages: list[str] | None = None,
    retained_texts: dict[int, list[tuple[str, ...]]] | None = None,
    bibliography_initial_inside: bool = False,
    keyword_rows: set[str] | None = None,
) -> tuple[dict[str, object], list[str], str | None]:
    # ``retained_texts``, when given, collects the source text of
    # retained page rows by one-based output page. Cross-page groups
    # duplicate page rows and cannot grant exemptions. The final-PDF
    # unchanged-English check exempts exactly those rows: tracking
    # inspection is the single authority on retention, so the final
    # check must not depend on which rows the translator happened to
    # register while routing (a bibliography chunk preserved in one
    # pass was missing from that registry in a full-paper run, and
    # its kept-English title failed the final check). The texts are
    # returned in memory only, never persisted in metrics.
    document_labels = document_labels or set()
    keyword_rows = keyword_rows or set()

    def tracking_order(path: Path) -> tuple:
        values = []
        for part in path.relative_to(work_dir).parts:
            match = re.fullmatch(r"part-(\d+)", part)
            if match:
                values.append((0, int(match.group(1))))
            elif part.isdecimal():
                values.append((0, int(part)))
            else:
                values.append((1, part.casefold()))
        return tuple(values)

    translation_files = sorted(work_dir.rglob("translate_tracking.json"), key=tracking_order)
    if not translation_files:
        if required:
            return {}, ["translation_tracking_unavailable"], "TRANSLATION_TRACKING_MISSING"
        return {}, ["translation_tracking_unavailable"], None

    translations = []
    for path in translation_files:
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(value, dict) or not isinstance(value.get("page"), list):
                raise ValueError
            translations.append(value)
        except (OSError, UnicodeError, json.JSONDecodeError, ValueError):
            return {}, ["translation_tracking_invalid"], "TRANSLATION_TRACKING_INVALID"

    tracked_pages = sum(len(translation["page"]) for translation in translations)
    if required and expected_pages is not None and tracked_pages != expected_pages:
        metrics = {"tracked_pages": tracked_pages, "expected_pages": expected_pages}
        return metrics, ["translation_tracking_incomplete"], "TRANSLATION_TRACKING_INCOMPLETE"

    page_translation_groups: list[tuple[int, list[dict]]] = []
    page_number = 0
    for translation in translations:
        for group in translation["page"]:
            page_number += 1
            if not isinstance(group, dict) or not isinstance(group.get("paragraph"), list):
                continue
            paragraphs = [
                paragraph for paragraph in group["paragraph"] if isinstance(paragraph, dict)
            ]
            page_translation_groups.append((page_number, paragraphs))

    # Bibliography membership is document structure, derived once
    # from the page-ordered rows: a region after a References
    # heading until the next section heading. It is retention
    # evidence independent of any row's text shape, so a reference
    # fragment no pattern recognizes is still accounted for, and
    # the retained rows handed to the final-PDF check cover the
    # whole region instead of only pattern-matched rows. Cross-page
    # and cross-column groups duplicate page rows and carry no
    # region of their own.
    page_rows: list[tuple[str, str]] = []
    page_paragraph_ids: list[int] = []
    page_layout: dict[int, tuple[str, bool]] = {}
    for _page_number, paragraphs in page_translation_groups:
        for paragraph in paragraphs:
            trackers = paragraph.get("llm_translate_trackers") or []
            if not isinstance(trackers, list):
                trackers = []
            layout = _tracking_layout(paragraph, trackers)
            source = paragraph.get("input") or paragraph.get("pdf_unicode") or ""
            if keyword_row_key(source) in keyword_rows:
                layout = (KEYWORD_LIST_LABEL, False)
            page_layout[id(paragraph)] = layout
            page_rows.append((paragraph.get("pdf_unicode") or "", layout[0]))
            page_paragraph_ids.append(id(paragraph))
    bibliography_by_paragraph = dict(
        zip(
            page_paragraph_ids,
            bibliography_region(page_rows, initial_inside=bibliography_initial_inside),
            strict=True,
        )
    )
    bibliography_region_rows = sum(bibliography_by_paragraph.values())
    reference_evidence_outside_region = 0

    translator_errors = 0
    error_categories: set[str] = set()
    error_counts: Counter[str] = Counter()
    placeholder_errors = 0
    fallback_count = 0
    preserved_source_fallbacks = 0
    total_fallback_count = 0
    fallback_reason_counts: Counter[str] = Counter()
    warning_count = 0
    untranslated_pages: list[int] = []
    translatable_pages: list[int] = []
    any_row_needs_translation = False
    translated_han_by_page: list[str] = []
    preserved_document_label_count = 0
    retained_source_rows: dict[str, int] = {}
    numeric_checks_deferred_to_final_pdf = 0
    cross_page_duplicate_outputs_reused = 0
    absolute_page = 0

    for translation in translations:
        for section in ("cross_page", "cross_column", "page"):
            groups = translation.get(section, [])
            if not isinstance(groups, list):
                return {}, ["translation_tracking_invalid"], "TRANSLATION_TRACKING_INVALID"
            for group in groups:
                if not isinstance(group, dict) or not isinstance(group.get("paragraph"), list):
                    return {}, ["translation_tracking_invalid"], "TRANSLATION_TRACKING_INVALID"
                if section == "page":
                    absolute_page += 1
                    page_untranslated = False
                    page_requires_translation = False
                    page_translated_han = []
                else:
                    page_untranslated = False
                for paragraph_index, paragraph in enumerate(group["paragraph"]):
                    if not isinstance(paragraph, dict):
                        return {}, ["translation_tracking_invalid"], "TRANSLATION_TRACKING_INVALID"
                    source = paragraph.get("pdf_unicode") or ""
                    output = paragraph.get("output")
                    checked_output = (
                        _restore_babeldoc_placeholders(output, paragraph.get("placeholders"))
                        if isinstance(output, str)
                        else ""
                    )
                    trackers = paragraph.get("llm_translate_trackers") or []
                    if not isinstance(trackers, list) or any(
                        not isinstance(tracker, dict) for tracker in trackers
                    ):
                        return {}, ["translation_tracking_invalid"], "TRANSLATION_TRACKING_INVALID"
                    label, forced_title_fragment = page_layout.get(
                        id(paragraph)
                    ) or _tracking_layout(paragraph, trackers)
                    validation_source = source
                    validation_output = checked_output
                    minimum_han_source = None
                    structured_source = paragraph.get("input")
                    formula_placeholders = [
                        item
                        for item in paragraph.get("placeholders") or []
                        if isinstance(item, dict)
                        and item.get("type") == "formula"
                        and isinstance(item.get("placeholder"), str)
                    ]
                    if isinstance(structured_source, str) and isinstance(output, str):
                        # Validate against the structured row the model was
                        # actually given, not the flattened pdf_unicode.
                        # The two serializations disagree on exactly the
                        # details numeric validation reads: pdf_unicode
                        # can serialize a formula as CID text and join a
                        # subscript digit to following prose (i=1log),
                        # while the structured row fragments values
                        # across style runs ("6</style><style>2.1" in a
                        # table of contents) that the adapter already
                        # validated in that form. Checking the output
                        # against a different source representation than
                        # the adapter used rejects preserved values and
                        # lets the two checks drift apart.
                        validation_source = structured_source
                        validation_output = output
                        if formula_placeholders and all(
                            structured_source.count(item["placeholder"]) == 1
                            and output.count(item["placeholder"]) == 1
                            for item in formula_placeholders
                        ):
                            minimum_han_source = _terminal_formula_prose_source(structured_source)
                    if (
                        section == "cross_page"
                        and not checked_output.strip()
                        and final_translation_pages
                    ):
                        page_translation = _duplicate_page_translation(
                            source,
                            page_translation_groups,
                            final_translation_pages,
                            label,
                        )
                        if page_translation:
                            checked_output = page_translation
                            validation_source = source
                            validation_output = checked_output
                            minimum_han_source = _terminal_formula_prose_source(source)
                            cross_page_duplicate_outputs_reused += 1
                    preserved_document_label = (
                        _preserve_document_label(source, label, document_labels)
                        and checked_output.strip() == source.strip()
                    )
                    classification = classify_row(source, label)
                    evidence = classification.evidence
                    in_bibliography = section == "page" and bibliography_by_paragraph.get(
                        id(paragraph), False
                    )
                    if in_bibliography and evidence is None:
                        evidence = "reference_region"
                    elif (
                        section == "page"
                        and bibliography_region_rows
                        and not in_bibliography
                        and evidence == "reference"
                    ):
                        # Reference-shaped retention outside the
                        # bibliography region is where a misread
                        # prose row would hide; count it so the
                        # classification stays auditable instead of
                        # silently self-certifying.
                        reference_evidence_outside_region += 1
                    unchanged = checked_output.strip() == source.strip()
                    english_retention_allowed = (
                        preserved_document_label
                        or in_bibliography
                        or (evidence is not None and not classification.should_translate)
                    )
                    if (
                        section == "page"
                        and unchanged
                        and english_retention_allowed
                        and retained_texts is not None
                    ):
                        variants = [source]
                        if isinstance(structured_source, str) and structured_source != source:
                            variants.append(structured_source)
                        retained_texts.setdefault(absolute_page, []).append(tuple(variants))
                    preserved_source = english_retention_allowed and unchanged
                    if preserved_document_label:
                        preserved_document_label_count += 1
                    if section == "page" and unchanged and evidence and english_retention_allowed:
                        retained_source_rows[evidence] = retained_source_rows.get(evidence, 0) + 1
                    # The gate does not reuse the routing classifier as its
                    # sole arbiter: a row the model left unchanged needs
                    # positive retention evidence, whatever any classifier
                    # thought of it, or it is checked as untranslated prose.
                    needs_translation = not preserved_document_label and (
                        forced_title_fragment
                        or (
                            not in_bibliography
                            and (
                                classification.should_translate
                                or (
                                    unchanged
                                    and evidence is None
                                    and len(re.findall(r"[A-Za-z]{2,}", source)) >= 3
                                )
                            )
                        )
                    )
                    if needs_translation:
                        any_row_needs_translation = True
                        if section == "page":
                            page_requires_translation = True
                            page_translated_han.append(han_sequence(checked_output))
                        try:
                            validate_paragraph(
                                validation_source,
                                validation_output,
                                layout_label=label,
                                required=True,
                                minimum_han_source=minimum_han_source,
                            )
                        except ServiceError as error:
                            numeric_mismatch = (
                                error.code == "PROTECTED_CONTENT_MISMATCH"
                                and isinstance(error.details, dict)
                                and (
                                    "missing_numeric_tokens" in error.details
                                    or "unexpected_numeric_tokens" in error.details
                                )
                            )
                            if (
                                section == "cross_page"
                                and numeric_mismatch
                                and _final_pdf_preserves_source_numbers(
                                    source, source_pages, final_translation_pages
                                )
                            ):
                                numeric_checks_deferred_to_final_pdf += 1
                            else:
                                warning_count += 1
                                error_categories.add(error.code.casefold())
                                return (
                                    {
                                        "translation_errors": warning_count,
                                        "translation_error_categories": sorted(error_categories),
                                        "failed_section": section,
                                        "failed_page": absolute_page if section == "page" else None,
                                        "failed_paragraph_index": paragraph_index,
                                        "failed_paragraph_group_id": paragraph.get(
                                            "multi_paragraph_id"
                                        ),
                                        "failed_layout_label": label or "unknown",
                                        "failed_error_code": error.code,
                                        "failed_error_detail": str(error),
                                        "failed_details": error.details,
                                        "failed_source_characters": len(source),
                                        "failed_output_characters": len(checked_output),
                                        "cross_page_duplicate_outputs_reused": (
                                            cross_page_duplicate_outputs_reused
                                        ),
                                        "tracked_pages": tracked_pages,
                                        "expected_pages": expected_pages,
                                    },
                                    ["translation_coverage_failed"],
                                    "TRANSLATION_COVERAGE_FAILED",
                                )
                        if not _has_han(checked_output):
                            page_untranslated = True
                    for tracker in trackers:
                        if tracker.get("has_error") or tracker.get("error_message"):
                            message = str(tracker.get("error_message") or "").casefold()
                            category = _tracker_error_category(message)
                            if not (
                                preserved_source and category == "source_echo_or_low_edit_distance"
                            ):
                                translator_errors += 1
                                error_categories.add(category)
                                error_counts[category] += 1
                        if (
                            tracker.get("input")
                            and _MARKER_PATTERN.search(str(tracker.get("input")))
                            and tracker.get("placeholder_full_match") is False
                        ):
                            placeholder_errors += 1
                        if tracker.get("fallback_to_translate"):
                            total_fallback_count += 1
                            if preserved_source:
                                preserved_source_fallbacks += 1
                                continue
                            fallback_count += 1
                            message = str(tracker.get("error_message") or "").casefold()
                            fallback_reason_counts[
                                _tracker_error_category(message) if message else "unspecified"
                            ] += 1
                if section == "page":
                    translated_han_by_page.append("".join(page_translated_han))
                    if page_requires_translation:
                        translatable_pages.append(absolute_page)
                    if page_untranslated:
                        untranslated_pages.append(absolute_page)

    if placeholder_errors:
        return (
            {
                "placeholder_errors": placeholder_errors,
                "translator_errors": translator_errors,
                "tracked_pages": tracked_pages,
            },
            [],
            "PROTECTED_CONTENT_MISMATCH",
        )

    final_pdf_translation_coverage = {}
    if final_translation_pages is not None:
        for kind, pages in final_translation_pages.items():
            if len(pages) != tracked_pages:
                return (
                    {
                        "tracked_pages": tracked_pages,
                        "final_pdf_pages": len(pages),
                        "expected_pages": expected_pages,
                        "final_pdf_kind": kind,
                    },
                    ["translation_final_pdf_page_map_failed"],
                    "OUTPUT_COVERAGE_FAILED",
                )
            page_coverage = []
            for page_number in translatable_pages:
                expected_han = translated_han_by_page[page_number - 1]
                actual_han = han_sequence(pages[page_number - 1])
                coverage = _han_bigram_coverage(expected_han, actual_han)
                page_coverage.append(
                    {"page": page_number, "han_bigram_coverage": round(coverage, 4)}
                )
                if expected_han and coverage < 0.8:
                    return (
                        {
                            "tracked_pages": tracked_pages,
                            "expected_pages": expected_pages,
                            "final_pdf_kind": kind,
                            "failed_page": page_number,
                            "expected_han_characters": len(expected_han),
                            "final_han_characters": len(actual_han),
                            "han_bigram_coverage": round(coverage, 4),
                        },
                        ["translation_final_pdf_content_incomplete"],
                        "OUTPUT_TRANSLATION_MISSING",
                    )
            final_pdf_translation_coverage[kind] = page_coverage

    flags = []
    if untranslated_pages:
        flags.append("possible_untranslated_pages")
    if not any_row_needs_translation:
        # Every row stood on retention evidence (references, code,
        # non-prose): the selection legitimately contains nothing to
        # translate. Report that instead of failing for absent Han.
        flags.append("no_translatable_content")
    if fallback_count:
        flags.append("upstream_fallback_used")
    return (
        {
            "translator_errors": translator_errors,
            "translator_error_categories": sorted(error_categories),
            "translator_error_counts": dict(sorted(error_counts.items())),
            "placeholder_errors": placeholder_errors,
            "upstream_fallbacks": total_fallback_count,
            "preserved_source_fallbacks": preserved_source_fallbacks,
            "preserved_document_label_paragraphs": preserved_document_label_count,
            "retained_source_rows": dict(sorted(retained_source_rows.items())),
            "bibliography_region_rows": bibliography_region_rows,
            "reference_evidence_outside_bibliography_region": (reference_evidence_outside_region),
            "translated_paragraph_fallbacks": fallback_count,
            "upstream_fallback_reason_counts": dict(sorted(fallback_reason_counts.items())),
            "translation_warnings": warning_count,
            "tracking_numeric_checks_deferred_to_final_pdf": numeric_checks_deferred_to_final_pdf,
            "cross_page_duplicate_outputs_reused": cross_page_duplicate_outputs_reused,
            "tracked_pages": tracked_pages,
            "expected_pages": expected_pages,
            "translatable_pages": translatable_pages,
            "possible_untranslated_pages": untranslated_pages,
            "translated_han_characters_by_page": [len(text) for text in translated_han_by_page],
            "final_pdf_translation_coverage": final_pdf_translation_coverage,
        },
        flags,
        None,
    )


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


def _english_words(block: str, *, retained: bool = False) -> list[str]:
    # Only blocks with positive retention evidence (names, references,
    # venue lines) are exempt from the unchanged-English check; a prose
    # block misread by any classifier still counts.
    if not block.strip() or (not retained and _retention_evidence(block)):
        return []
    # Word extraction must agree between a PyMuPDF block fragment and
    # the retained row it came from: NFKC folds ligatures (ﬁ -> fi),
    # hyphen splits rejoin, and no citation/acronym protection hides
    # words on one side only.
    normalized = unicodedata.normalize("NFKC", block)
    normalized = re.sub(r"<[^>]*>", " ", normalized)
    normalized = MARKER_PATTERN.sub(" ", normalized)
    normalized = re.sub(r"\{[vf]\d+\}", " ", normalized)
    normalized = re.sub(r"(?<=[A-Za-z])[-\u00ad]\s+(?=[A-Za-z])", "", normalized)
    return [word.casefold() for word in re.findall(r"[A-Za-z]{3,}", normalized)]


def _label_windows(block: str, minimum_words: int) -> set[tuple[str, ...]]:
    """Title-case/acronym word windows: diagram labels, not prose.

    Figure-internal labels ("Image Encoder ResNet Vision Transformer
    Text Encoder CBOW Text Transformer") never enter a translation
    row, so the final check must not demand their translation; a
    prose window always carries lowercase function words. Table rows
    flatten into the same shape with a few lowercase qualifiers mixed
    in ("Diffusion (original) Gated PixelCNN Sparse Transformer
    PixelIQN EBM NCSNv NCSN"): no function words and at least half
    title-case or acronym words is a label sequence, not prose.
    """
    normalized = unicodedata.normalize("NFKC", block)
    normalized = re.sub(r"<[^>]*>", " ", normalized)
    raw = re.findall(r"[A-Za-z]{3,}", normalized)
    windows = set()
    for index in range(max(0, len(raw) - minimum_words + 1)):
        window = raw[index : index + minimum_words]
        capitalized = sum(1 for word in window if word[0].isupper())
        # An author-name run kept by instruction inside a translated
        # row ("Qiang Wang, Bei Li, ..., and Lidia Chao") is every word
        # capitalized but the connector; sentence prose never is. One
        # short lowercase fragment may stand in for an accented surname
        # the PDF layer split apart ("Rücklé" -> "uckl"): the tracking
        # layer can fragment such an entry so no retained row carries
        # the whole author sequence, and the name run is still not
        # untranslated prose. A lowercase function word is never
        # debris, so title-case prose keeps failing the check.
        connectors = {"and", "et", "al"}
        debris = [
            word for word in window if not word[0].isupper() and word.casefold() not in connectors
        ]
        name_run = capitalized >= len(window) - 2 and (
            not debris
            or (
                len(debris) == 1
                and len(debris[0]) <= 4
                and debris[0].casefold() not in _FUNCTION_WORDS
            )
        )
        if (
            name_run
            or capitalized == len(window)
            or (
                capitalized * 2 >= len(window)
                and not any(word.casefold() in _FUNCTION_WORDS for word in window)
            )
        ):
            windows.add(tuple(word.casefold() for word in window))
    return windows


_NUMBERED_PSEUDOCODE_STEP = re.compile(r"(?m)^\s*\d{1,2}\s*:")
_PSEUDOCODE_STRUCTURE = re.compile(
    r"\b(?:require|input|output|ensure|return)\s*:|"
    r"\b(?:for|while)\b[^\n]{0,80}\bdo\b|"
    r"\bend\s+(?:for|while|if)\b",
    re.IGNORECASE,
)


def _pseudocode_prose_lines(block: str) -> list[str]:
    lines = [line.strip() for line in block.splitlines() if line.strip()]
    pseudocode_block = _is_pseudocode_block(block)
    numbered_algorithm = (
        len(_NUMBERED_PSEUDOCODE_STEP.findall(block)) >= 2
        and _PSEUDOCODE_STRUCTURE.search(block) is not None
    )
    if not pseudocode_block and not numbered_algorithm:
        return []
    prose_lines = [line for line in lines if classify_row(line, "fallback_line").should_translate]
    if prose_lines:
        return prose_lines
    return [block] if pseudocode_block else []


def _has_untranslated_pseudocode(source_blocks: list[str], output_blocks: list[str]) -> bool:
    """Detect exact English prose steps still present in a retained algorithm."""
    candidates = []
    for block in source_blocks:
        for line in _pseudocode_prose_lines(block):
            words = _english_words(line, retained=True)
            # Formula identifiers are filtered above; a three-word phrase
            # can still be a complete natural-language step.
            if len(words) >= 3:
                candidates.append(words)
    if not candidates:
        return False

    output_words = [
        word
        for block in output_blocks
        for line in _pseudocode_prose_lines(block)
        for word in _english_words(line, retained=True)
    ]
    for candidate in candidates:
        width = len(candidate)
        if any(
            output_words[index : index + width] == candidate
            for index in range(len(output_words) - width + 1)
        ):
            return True
    return False


def _split_reference_blocks(
    blocks: list[tuple], page: int, spans: list[tuple[int, int | None]]
) -> set[int]:
    """Mark source blocks inside the bibliography for final-PDF checking."""
    starts_or_closes_here = any(start == page or end == page for start, end in spans)
    closes_here = any(end == page for _start, end in spans)
    continuous = any(start < page and (end is None or page < end) for start, end in spans)
    if continuous and not starts_or_closes_here:
        # A page strictly inside a full-document span has no section boundary;
        # its English reference entries are retained by policy.
        return set(range(len(blocks)))
    if not starts_or_closes_here:
        return set()

    result = set()
    inside = any(start < page and end == page for start, end in spans)
    for i, block in enumerate(blocks):
        lines = block[4].splitlines()
        if any(is_bibliography_heading(line) for line in lines):
            inside = True
            continue
        if closes_here and inside and any(is_section_heading_row(line) for line in lines):
            inside = False
            continue
        if inside:
            result.add(i)
    return result


def _unchanged_english_run(
    source_blocks: list[str],
    output_blocks: list[str],
    *,
    minimum_words: int = 10,
    retained_texts: Iterable[str | tuple[str, ...]] = (),
    reference_blocks: frozenset[int] | set[int] = frozenset(),
) -> tuple[int, str, int, int]:
    # Returns (unchanged_words, excerpt, source_block_index,
    # window_word_offset). The excerpt stays in memory for offline
    # diagnosis; metrics carry only the structural position, never
    # paper text, so a final-check failure remains locatable after
    # the task workspace is cleaned up.
    # Word windows from rows retained in the source language by policy
    # (the bibliography above all) are exempt: PyMuPDF splits each
    # reference entry into author and body blocks, so no single block
    # carries retention evidence, yet the entry legitimately stays
    # English. Prose that no retained row covers still counts.
    # Exemption by 6-word overlap, not exact 10-word equality: block
    # fragments start mid-name ("ning, and Quoc Le...") where the
    # retained row has the whole surname, and accent debris differs
    # between the retained row and the PDF block ("Rücklé" extracts
    # as "ckl" in one and "uckl" in the other), so exact windows
    # differ at the edges and around the debris while the interior
    # is identical reference text. Six consecutive retained words
    # inside a 10-word unchanged window is still reference text,
    # not prose the tracking gate left unaccounted for.
    exempt_span = max(4, minimum_words - 4)
    exempt_windows = set()
    # Retained rows glue words together ("Proceedingsof",
    # "frameworkfor") where the PDF block keeps them apart, so word
    # windows diverge while the character stream stays identical over
    # long runs. A 28-character shared run is reference text, not
    # coincidentally shared prose. Index every 28-character substring
    # of the retained streams once: a shared run of at least 28
    # characters exists exactly when one of the window's own
    # 28-character substrings is in the index. Comparing each window
    # against each retained stream with SequenceMatcher instead made
    # final validation quadratic in retained text (a full-paper
    # bibliography cost tens of seconds per output PDF after the
    # engine had already finished).
    retained_runs: set[str] = set()
    for row in retained_texts:
        variants = row if isinstance(row, tuple) else (str(row),)
        for text in variants:
            words = _english_words(str(text), retained=True)
            stream = "".join(words)
            retained_runs.update(
                stream[index : index + 28] for index in range(max(0, len(stream) - 27))
            )
            exempt_windows.update(
                tuple(words[index : index + exempt_span])
                for index in range(max(0, len(words) - exempt_span + 1))
            )

    retained_cache: dict[tuple[str, ...], bool] = {}

    def _retained(window: tuple[str, ...]) -> bool:
        cached = retained_cache.get(window)
        if cached is not None:
            return cached
        result = any(
            window[offset : offset + exempt_span] in exempt_windows
            for offset in range(minimum_words - exempt_span + 1)
        )
        if not result and retained_runs:
            stream = "".join(window)
            result = any(
                stream[index : index + 28] in retained_runs
                for index in range(max(0, len(stream) - 27))
            )
        retained_cache[window] = result
        return result

    untracked_label_word_counts: dict[int, Counter[str]] = {}
    for block_index, block in enumerate(source_blocks):
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if len(lines) < 5 or any(
            len(line) > 40 or len(_english_words(line)) > 5 or re.search(r"[.!?;]", line)
            for line in lines
        ):
            continue
        row_counts: Counter[str] = Counter()
        for line in lines:
            classification = classify_row(line, "fallback_line")
            if classification.evidence and not classification.should_translate:
                row_counts.update(_english_words(line, retained=True))
        if row_counts:
            untracked_label_word_counts[block_index] = row_counts

    source_windows: dict[tuple[str, ...], tuple[int, int]] = {}
    for block_index, block in enumerate(source_blocks):
        if block_index in reference_blocks or is_acm_citation(block):
            continue
        # Pseudocode/algorithm blocks stay in the source language by
        # policy; their comments are not untranslated prose.
        code_lines = sum(
            1
            for line in block.splitlines()
            if line.lstrip().startswith("#") or re.search(r"[A-Za-z_]\w*\s*=|\w+\([^)]*\)", line)
        )
        if code_lines >= 2:
            continue
        labels = _label_windows(block, minimum_words)
        words = _english_words(block)
        for index in range(max(0, len(words) - minimum_words + 1)):
            window = tuple(words[index : index + minimum_words])
            if window in labels:
                continue
            if (exempt_windows or retained_runs) and _retained(window):
                continue
            local_retained = untracked_label_word_counts.get(block_index, Counter())
            if not (Counter(window) - local_retained):
                continue
            source_windows.setdefault(window, (block_index, index))
    if not source_windows:
        return 0, "", -1, -1
    for block in output_blocks:
        words = _english_words(block)
        for index in range(max(0, len(words) - minimum_words + 1)):
            window = tuple(words[index : index + minimum_words])
            position = source_windows.get(window)
            if position is not None:
                return minimum_words, " ".join(window), position[0], position[1]
    return 0, "", -1, -1


_HAN_RUN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]{3,}")


def _page_text_searchable(page, page_text: str) -> bool:
    """Verify the rendered text layer is searchable across the whole page.

    Sampling only the first few Han trigrams rejected valid pages whose
    first Han characters were figure labels separated by spaces or line
    breaks. Candidates are real contiguous Han runs from the extracted
    text, sampled evenly across the page; coverage itself is checked
    separately against the translation tracking record.
    """
    runs = _HAN_RUN.findall(unicodedata.normalize("NFKC", page_text))
    if runs:
        if len(runs) <= 24:
            candidates = runs
        else:
            step = len(runs) / 24
            candidates = [runs[int(index * step)] for index in range(24)]
        return any(page.search_for(run[:3]) for run in candidates)
    han = han_sequence(page_text)
    if len(han) < 3:
        return bool(han)
    if len(han) > 34:
        positions = sorted({round(index * (len(han) - 3) / 31) for index in range(32)})
    else:
        positions = list(range(len(han) - 2))
    return any(page.search_for(han[position : position + 3]) for position in positions)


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
