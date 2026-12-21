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

from scisvc.content_classification import (
    KEYWORD_LIST_LABEL,
    TITLE_LABELS,
    BibliographyProvenance,
    DocumentVocabulary,
    FigureTextProvenance,
    _is_pseudocode_block,
    _is_section_heading,
    _retention_evidence,
    _seam_span_matches,
    bibliography_region,
    bibliography_row_key,
    classify_row,
    figure_retention_applies,
    is_acm_citation,
    is_bibliography_heading,
    is_section_heading_row,
    keyword_row_key,
    layout_label,
    normalize_text,
    paragraph_input,
    plain_text,
    preserve_document_label,
    rejoin_line_break_hyphens,
    terminal_formula_prose_source,
    title_fragment_context,
)
from scisvc.errors import ServiceError
from scisvc.paragraph_validation import validate_paragraph
from scisvc.protection import literal_quoted_values
from scisvc.text_shape import (
    FUNCTION_WORDS,
    MARKER_PATTERN,
    RESIDUAL_ENGLISH_WORDS,
    comparison_surface,
    strip_urls,
    without_engine_apparatus,
)
from scisvc.translation_quality import (
    _han_count,
    _has_han,
    _is_natural_title_case_prose,
    _untranslated_english_fragments,
    numeric_tokens,
)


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
    """Reconstruct readable output from a tracking row for validation.

    A tracking row is not a translation unit: for merged
    multi-paragraph and cross-page units BabelDOC renumbers formula
    placeholders per row, while each row's ``output`` is a slice of
    the merged translation. A slice therefore legitimately lacks
    markers its row lists (they render in a sibling slice) and
    carries markers renumbered in a sibling row (Adam theorem rows:
    one slice holds ``{v1}``/``{v2}`` twice plus a sibling ``{v3}``,
    the next starts at ``{v4}``). Exact-once per row is not an
    invariant the engine provides, so reconstruction must not gate
    on it -- placeholder integrity is gated where the unit is whole:
    the adapter's marker validation and the tracker
    ``placeholder_full_match`` check. Here the first occurrence of
    each known marker is restored to its formula text and any
    remaining marker tokens (duplicates and sibling markers, whose
    formula text this row does not own) are dropped rather than
    inventing numbers for them; a formula truly missing from every
    slice still surfaces through numeric validation against the
    source and the final-PDF checks.
    """
    if not isinstance(placeholders, list):
        placeholders = []
    for item in placeholders:
        if not isinstance(item, dict):
            continue
        marker = item.get("placeholder")
        original = item.get("formula_chars")
        if not isinstance(marker, str) or not isinstance(original, str):
            continue
        output = output.replace(marker, original, 1)
    return without_engine_apparatus(output)


def _restored_validation_source(
    value: str, vocabulary: DocumentVocabulary | None
) -> str:
    """The serialization the adapter protected, translated, validated.

    Tracking rows carry the raw extraction form, where line joins
    glue words together ("theImageNet-1k"). The adapter restored
    those spaces from the document vocabulary before protection,
    so its validation extracted "ImageNet1k"; re-validating the
    output against the raw row extracts "theImageNet1k" and fails
    a correct translation at the coverage gate. Inspection gets
    the same vocabulary and restores the same form; without one
    it still rejoins line-break hyphens, as the adapter does.
    """
    restored = rejoin_line_break_hyphens(value, vocabulary)
    if vocabulary is not None:
        restored = vocabulary.restore_glued_spaces(restored)
    return restored


def _literal_style_tag_count(text: str) -> int:
    """Engine style apparatus typeset as visible text.

    Whitespace is squashed before counting because extraction may
    space the tag's glyphs; the same squash applies to the source
    page the count is compared against, so a paper that itself
    prints the literal tag (an HTML/CSS listing) offsets its own
    occurrences and only apparatus beyond the source's counts.
    """
    squashed = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).casefold()
    return squashed.count("<styleid=") + squashed.count("</style>")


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
        input_rows = paragraph_input(prompt)
        if input_rows is None:
            continue
        _prefix, rows, _space = input_rows
        if position >= len(rows):
            continue
        _contexts, forced_ids = title_fragment_context(rows)
        row = rows[position]
        return layout_label(row), row.get("id") in forced_ids
    return "", False


def _final_pdf_preserves_source_numbers(
    source: str,
    source_pages: list[str] | None,
    final_translation_pages: dict[str, list[str]] | None,
) -> bool:
    if not source_pages or not final_translation_pages:
        return False
    source_text = normalize_text(source)
    normalized_pages = [normalize_text(page) for page in source_pages]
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


# High-confidence identifier shapes only: arXiv numbers (new style
# is the long dotted number, old style needs its label), DOIs, and
# URLs. Ordinary numbers, decimals, years, section numbers and
# digit-bearing names are deliberately excluded -- figure tick
# labels, headers and reflowed tables make their absence in the
# output text layer weak evidence, and a safety net that cries wolf
# on every page protects nothing. These shapes, by contrast, are
# protected or retained verbatim by construction, so a missing or
# deformed one in the final PDF is upstream damage made visible
# (Adam gen-1925: layout glyph assignment dropped the dot from
# arXiv:1207.0580 inside a retained reference entry, and no check
# compared the identifier against the source).
_IDENTIFIER_FIDELITY_PATTERN = re.compile(
    r"https?://[^\s<>\[\](){}，。；：、）】》」』]+"
    r"|(?:doi:\s*)?10\.\d{4,9}/[^\s<>\[\](){}，。；：、）】》」』]+"
    r"|arxiv:\s*[a-z][a-z-]*(?:\.[a-z]{2})?/\d{7}"
    r"|(?<![\d.])\d{4,}\.\d{4,}(?!\d)",
    re.IGNORECASE,
)
_IDENTIFIER_TRAILING_PUNCTUATION = ".,;:!?)]}>'\"-"


def _identifier_tokens(text: str) -> Counter:
    tokens: Counter = Counter()
    for match in _IDENTIFIER_FIDELITY_PATTERN.finditer(unicodedata.normalize("NFKC", text)):
        token = match.group().rstrip(_IDENTIFIER_TRAILING_PUNCTUATION)
        # A DOI or URL truncated by extraction at a line break still
        # prefixes the intact identifier, so the trimmed token is
        # what the output must contain; a token with no alphanumeric
        # suffix after trimming was punctuation, not an identifier.
        if not re.search(r"[A-Za-z0-9]", token.split(":", 1)[-1]):
            continue
        tokens[_squash_identifier_text(token)] += 1
    return tokens


def _squash_identifier_text(text: str) -> str:
    # Extraction whitespace is layout, not content: an identifier
    # wrapped across lines ("1308\n.0850") is present, while one
    # whose dot became a space ("1206 1106") or vanished
    # ("12070580") is not, and squashing keeps exactly that
    # distinction. Case folds because DOI and arXiv labels are
    # case-insensitive in practice and extraction case is not
    # fidelity evidence worth flagging.
    normalized = unicodedata.normalize("NFKC", comparison_surface(text)).casefold()
    return re.sub(r"[\s\u00ad]+", "", normalized).replace("\u2212", "-")


def identifier_fidelity_records(
    source_pages: list[str],
    output_pages_by_kind: dict[str, list[str]],
) -> list[dict]:
    """Pages whose output lost or deformed a source identifier.

    Detection only, reported for review: the damage happens upstream
    (layout glyph assignment, retention reflow), and flagging it
    must not become a substitute for fixing that, nor a hard failure
    that withholds an otherwise complete translation. Records carry
    counts and pages, never identifier text. The bilingual kind is
    judged on its translation region alone -- the preserved original
    region would mask exactly the damage this check exists to show.
    """
    records = []
    for kind, output_pages in output_pages_by_kind.items():
        for index, (source_text, output_text) in enumerate(
            zip(source_pages, output_pages, strict=False)
        ):
            expected = _identifier_tokens(source_text)
            if not expected:
                continue
            squashed = _squash_identifier_text(output_text)
            # A hyphen at a source line break may be typesetting, not
            # part of a DOI/URL, so those two shapes also match with
            # hyphens removed on both sides; dotted numbers get no
            # such allowance -- their punctuation is the identifier.
            squashed_unhyphenated = squashed.replace("-", "")
            missing = 0
            for token, count in expected.items():
                present = squashed.count(token)
                if present < count and ("/" in token or "://" in token):
                    present = max(
                        present,
                        squashed_unhyphenated.count(token.replace("-", "")),
                    )
                missing += max(0, count - present)
            if missing:
                records.append(
                    {
                        "pdf_output": kind,
                        "output_page": index + 1,
                        "source_identifier_count": sum(expected.values()),
                        "missing_identifier_count": missing,
                    }
                )
    return records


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
    document_vocabulary: DocumentVocabulary | None = None,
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
                            _restored_validation_source(source, document_vocabulary),
                            combined_output,
                            layout_label=layout_label,
                            required=True,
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
    bibliography_provenance: BibliographyProvenance | None = None,
    figure_provenance: FigureTextProvenance | None = None,
    figure_source_page_offset: int = 0,
    document_vocabulary: DocumentVocabulary | None = None,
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
    # and cross-column groups duplicate consecutive page rows and
    # inherit the region of the rows they duplicate (below).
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

    # Cross-page and cross-column groups duplicate page content, so
    # they inherit the bibliography region of the page rows they
    # duplicate: a reference entry split across a page boundary is
    # retained by routing, and judging its cross-page copy as body
    # prose fails the whole paper at this gate. The copy is not
    # always whole rows -- extraction also cuts it at line grain, so
    # it can be a fragment of one entry (an author list line) or a
    # join of consecutive rows. Inheritance therefore asks whether
    # the copy appears verbatim in the region's consecutive-row text
    # and nowhere in the text outside it: a genuine prose copy
    # always matches its own page row outside the region, so it
    # gains nothing, while a reference fragment matches only inside.
    def region_text(want_inside: bool) -> str:
        runs: list[str] = []
        run: list[str] = []
        for _page_number, paragraphs in page_translation_groups:
            for paragraph in paragraphs:
                inside = bibliography_by_paragraph.get(id(paragraph), False)
                key = _translation_source_key(paragraph.get("pdf_unicode") or "")
                if inside == want_inside and key:
                    run.append(key)
                elif run:
                    runs.append(" ".join(run))
                    run = []
        if run:
            runs.append(" ".join(run))
        return "\n".join(runs)

    bibliography_text = region_text(True)
    outside_text = region_text(False)

    def cross_group_in_bibliography(source: str) -> bool:
        source_key = _translation_source_key(source)
        if not source_key or source_key in outside_text:
            return False
        if source_key in bibliography_text:
            return True
        # The page rows splicing the page number (or running
        # head) between the two halves of a cross-page copy is
        # the same seam the provenance proof tolerates; the
        # copy itself carries no furniture. Full coverage modulo
        # that one short gap, and the outside veto above, keep
        # a prose copy from inheriting the region this way.
        return len(source_key) >= 24 and bool(
            _seam_span_matches(source_key, bibliography_text, 80)
        )
    reference_evidence_outside_region = 0

    translator_errors = 0
    error_categories: set[str] = set()
    error_counts: Counter[str] = Counter()
    placeholder_errors = 0
    placeholder_fragment_rows = 0
    fallback_count = 0
    preserved_source_fallbacks = 0
    total_fallback_count = 0
    fallback_reason_counts: Counter[str] = Counter()
    warning_count = 0
    translatable_pages: list[int] = []
    any_row_needs_translation = False
    translated_han_by_page: list[str] = []
    preserved_document_label_count = 0
    retained_source_rows: dict[str, int] = {}
    numeric_checks_deferred_to_final_pdf = 0
    fragment_integrity_deferred_to_unit = 0
    completeness_deferred_to_unit = 0
    cross_page_duplicate_outputs_reused = 0
    absolute_page = 0

    # Merged multi-paragraph units are sliced into tracking rows whose
    # boundaries need not match the translation's: numbers, identifiers
    # and rich tags belonging to one slice's source can render in a
    # sibling slice's output (Adam cross-page rows split "(2010)"
    # across slices). Integrity is a property of the unit the model
    # translated, so a row-grain integrity failure is deferred when
    # the joined unit preserves it; a value missing from every slice
    # still fails. Han volume is the same kind of property: the split
    # point is chosen by length proportion, so an identifier-dense
    # head slice rendered concisely ("LM RN50 ..." -> 12 Han against
    # a 17-Han floor derived from its own source letters) leaves the
    # rest of its Han in the sibling slice even though the merged
    # translation is complete (CLIP cross-column unit, gen-0110).
    # Only the volume judgment moves to unit grain, under the same
    # full paragraph validation and the same floor: a slice can still
    # prove echo, residual English prose, and emptiness on its own,
    # and those failures are never deferred.
    #
    # The join strips engine apparatus -- {vN} placeholders and
    # <style> pairs alike. Both are numbered per paragraph, so the
    # concatenated tracking rows are not the serialization the
    # adapter translated: slice ids collide, the seam close/open
    # pair the adapter folded reappears, and a pair the cut handed
    # to the sibling slice unbalances the count (CLIP gen-0423
    # unit 22: joined source 14 tags vs output 12, slice grain
    # 2 vs 4, for a complete merged translation). Tag fidelity was
    # already validated at merged grain against the true joined
    # source; re-checking it here in the wrong serialization only
    # manufactures failures. Numbers, identifiers, and Han volume
    # -- the content the deferral exists to judge -- are untouched.
    unit_texts: dict[
        tuple[int, str, int], list[tuple[str, str, str, list[str]]]
    ] = {}
    for translation_index, translation in enumerate(translations):
        for section in ("cross_page", "cross_column", "page"):
            groups = translation.get(section, [])
            if not isinstance(groups, list):
                continue
            for group in groups:
                if not isinstance(group, dict) or not isinstance(group.get("paragraph"), list):
                    continue
                for paragraph in group["paragraph"]:
                    if not isinstance(paragraph, dict):
                        continue
                    unit_id = paragraph.get("multi_paragraph_id")
                    if not isinstance(unit_id, int):
                        continue
                    unit_source = paragraph.get("input")
                    if not isinstance(unit_source, str):
                        unit_source = paragraph.get("pdf_unicode") or ""
                    unit_output = paragraph.get("output")
                    restored_unit_source = _restored_validation_source(
                        unit_source, document_vocabulary
                    )
                    unit_texts.setdefault((translation_index, section, unit_id), []).append(
                        (
                            without_engine_apparatus(
                                restored_unit_source, style_tags=True
                            ),
                            without_engine_apparatus(unit_source, style_tags=True),
                            without_engine_apparatus(
                                unit_output if isinstance(unit_output, str) else "",
                                style_tags=True,
                            ),
                            # Judged before the apparatus strip above
                            # deletes the slot/style evidence, exactly
                            # as the row gate below judges its row.
                            literal_quoted_values(restored_unit_source),
                        )
                    )
    unit_integrity_cache: dict[tuple[int, str, int], bool] = {}

    def unit_integrity_preserved(key: tuple[int, str, int]) -> bool:
        if key not in unit_integrity_cache:
            parts = unit_texts.get(key, [])
            preserved = False
            if len(parts) > 1:
                # Same two serializations as the row gate below: the
                # restored form the model saw, and the raw engine
                # input a retained unit returns byte-identical (its
                # glued identifiers exist only in that form).
                for source_index in (0, 1):
                    try:
                        validate_paragraph(
                            "\n".join(part[source_index] for part in parts),
                            "\n".join(part[2] for part in parts),
                            integrity_only=True,
                        )
                        preserved = True
                        break
                    except ServiceError:
                        continue
            unit_integrity_cache[key] = preserved
        return unit_integrity_cache[key]

    unit_completeness_cache: dict[tuple[tuple[int, str, int], str], bool] = {}

    def unit_completeness_preserved(key: tuple[int, str, int], layout_label: str) -> bool:
        cache_key = (key, layout_label)
        if cache_key not in unit_completeness_cache:
            parts = unit_texts.get(key, [])
            preserved = False
            if len(parts) > 1:
                try:
                    validate_paragraph(
                        "\n".join(part[0] for part in parts),
                        "\n".join(part[2] for part in parts),
                        layout_label=layout_label,
                        required=True,
                        literal_values=[
                            value for part in parts for value in part[3]
                        ],
                    )
                    preserved = True
                except ServiceError:
                    preserved = False
            unit_completeness_cache[cache_key] = preserved
        return unit_completeness_cache[cache_key]

    for translation_index, translation in enumerate(translations):
        for section in ("cross_page", "cross_column", "page"):
            groups = translation.get(section, [])
            if not isinstance(groups, list):
                return {}, ["translation_tracking_invalid"], "TRANSLATION_TRACKING_INVALID"
            for group in groups:
                if not isinstance(group, dict) or not isinstance(group.get("paragraph"), list):
                    return {}, ["translation_tracking_invalid"], "TRANSLATION_TRACKING_INVALID"
                if section == "page":
                    absolute_page += 1
                    page_requires_translation = False
                    page_translated_han = []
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
                    if isinstance(output, str):
                        # Audit trail for the fragment distribution
                        # _restore_babeldoc_placeholders tolerates: how
                        # many rows carried markers across slice
                        # boundaries. Structural count only, not a gate.
                        owned_markers = [
                            item["placeholder"]
                            for item in paragraph.get("placeholders") or []
                            if isinstance(item, dict) and isinstance(item.get("placeholder"), str)
                        ]
                        if any(output.count(marker) != 1 for marker in owned_markers) or set(
                            re.findall(r"\{[vf]\d+\}", output)
                        ) - set(owned_markers):
                            placeholder_fragment_rows += 1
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
                            minimum_han_source = terminal_formula_prose_source(structured_source)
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
                            document_vocabulary,
                        )
                        if page_translation:
                            checked_output = page_translation
                            validation_source = source
                            validation_output = checked_output
                            minimum_han_source = terminal_formula_prose_source(source)
                            cross_page_duplicate_outputs_reused += 1
                    # Engine placeholder markers ({v7}) are not paper
                    # identifiers: BabelDOC renumbers them per tracking
                    # row and distributes them across the slices of a
                    # merged unit, so row-grain identifier validation
                    # reads a sibling slice's markers as missing or
                    # invented identifiers (Adam cross-page and theorem
                    # rows). Marker integrity is gated at unit grain by
                    # the adapter and placeholder_full_match; paper
                    # numbers and identifiers in the prose still
                    # validate here. The strip preserves intra-token
                    # contiguity: a placeholder hiding an accented
                    # glyph between name fragments
                    # ("K</style>{v13}<style>arkk", CLIP p21) drops
                    # without a space, or the fragments read as a
                    # lowercase prose pair the source never had.
                    # The row exists in two serializations: the raw
                    # engine input, which retained rows return
                    # byte-identical and optional rows return with
                    # only line-break hyphens rejoined, and the
                    # vocabulary-restored form protection and the
                    # model saw. Extraction glue ("arXivpreprint"
                    # "arXiv:1904.10509" in one style run) is an
                    # identifier only in the restored form, so an
                    # integrity check that reads the restored source
                    # against a raw-form output manufactures a
                    # missing/invented pair for a row nothing
                    # touched (DDPM gen-0845). Keep both; the
                    # integrity branch below accepts either exact
                    # preservation and nothing looser.
                    unrestored_validation_source = without_engine_apparatus(
                        validation_source
                    )
                    restored_validation_source = _restored_validation_source(
                        validation_source, document_vocabulary
                    )
                    # The quoted-literal judgement is made here, on
                    # the unstripped serialization protection read:
                    # the placeholder strip below deletes the slot
                    # morphology ("{v1}label{v2}") that is a plain
                    # row's only literal evidence, and re-deriving
                    # it from the stripped source counted CLIP p7's
                    # retained prompt template as untranslated
                    # prose. The styled cross-page row survived on
                    # its typeset signal; the plain row had none.
                    literal_values = literal_quoted_values(
                        restored_validation_source
                    )
                    validation_source = without_engine_apparatus(
                        restored_validation_source
                    )
                    validation_output = without_engine_apparatus(validation_output)
                    # Unchanged is judged within one serialization:
                    # against pdf_unicode, or byte-identical to the
                    # structured engine input the row was given.
                    # Comparing a byte-identical retained return
                    # (style tags, markers, extraction glue) only
                    # against pdf_unicode read it as changed, which
                    # both manufactured an integrity check against
                    # the restored source and kept the row out of
                    # the retained-text exemption the final-PDF
                    # check relies on.
                    unchanged = checked_output.strip() == source.strip() or (
                        isinstance(output, str)
                        and isinstance(structured_source, str)
                        and bool(structured_source.strip())
                        and output.strip() == structured_source.strip()
                    )
                    preserved_document_label = (
                        preserve_document_label(source, label, document_labels)
                        and unchanged
                    )
                    classification = classify_row(source, label)
                    evidence = classification.evidence
                    in_bibliography = (
                        bibliography_by_paragraph.get(id(paragraph), False)
                        if section == "page"
                        else cross_group_in_bibliography(source)
                    )
                    if (
                        not in_bibliography
                        and bibliography_provenance
                        and label != KEYWORD_LIST_LABEL
                        and label not in TITLE_LABELS
                        and not label.endswith("_caption")
                        and bibliography_row_key(source) in bibliography_provenance
                    ):
                        # The entry can exist only as a cross-page
                        # paragraph, with no page-row copy for the
                        # region text above to inherit from (a real
                        # 457-character entry failed a whole paper
                        # that way). Provenance is the same document
                        # structure -- between the References heading
                        # and its close in the original PDF, nowhere
                        # outside it -- read from the source lines
                        # rather than the tracking rows, so routing
                        # and the gate judge one evidence base instead
                        # of two serializations of it.
                        in_bibliography = True
                    # Figure-interior retention rests on detector
                    # geometry registered during layout, not on the
                    # text shape classification routing also reads:
                    # the gate exempts exactly the rows whose every
                    # occurrence on their page is a figure line --
                    # the same page-scoped proof routing used, with
                    # the tracking record supplying the page -- and
                    # counts them under their own evidence so the
                    # retained volume stays auditable. Cross-page
                    # and cross-column groups carry no single page
                    # and fall back to document scope.
                    figure_page = (
                        figure_source_page_offset + absolute_page - 1 if section == "page" else None
                    )
                    in_figure = figure_retention_applies(
                        source, label, figure_provenance, figure_page
                    ) or (
                        isinstance(structured_source, str)
                        and structured_source != source
                        and figure_retention_applies(
                            structured_source,
                            label,
                            figure_provenance,
                            figure_page,
                        )
                    )
                    if in_figure and not in_bibliography:
                        evidence = "figure_region"
                    elif in_bibliography and evidence is None:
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
                    english_retention_allowed = (
                        preserved_document_label
                        or in_bibliography
                        or in_figure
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
                            and not in_figure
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
                    integrity_check = needs_translation or (
                        bool(checked_output.strip()) and not unchanged
                    )
                    if needs_translation:
                        any_row_needs_translation = True
                        if section == "page":
                            page_requires_translation = True
                            page_translated_han.append(han_sequence(checked_output))
                    if integrity_check:
                        try:
                            validate_paragraph(
                                validation_source,
                                validation_output,
                                layout_label=label,
                                required=needs_translation,
                                minimum_han_source=minimum_han_source,
                                integrity_only=not needs_translation,
                                literal_values=literal_values,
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
                            unit_id = paragraph.get("multi_paragraph_id")
                            # Only the Han-volume shortfall defers to
                            # the merged unit (see unit_texts above);
                            # every other completeness failure --
                            # echo, residual English, repeated or
                            # missing content -- is provable from the
                            # slice alone and stands.
                            han_shortfall = (
                                error.code == "MODEL_OUTPUT_INCOMPLETE"
                                and isinstance(error.details, dict)
                                and "required_han_characters" in error.details
                            )
                            # Integrity-only rows may legitimately
                            # carry either serialization (see
                            # unrestored_validation_source): a
                            # retained or hyphen-rejoined return
                            # preserves the raw input's protected
                            # content exactly, a model-touched row
                            # the restored form's. The gate does not
                            # know which path the row took -- asking
                            # routing would make classification its
                            # own witness -- so it accepts exact
                            # preservation against either. A changed
                            # digit, a dropped or invented identifier
                            # matches neither and still fails; rows
                            # that must translate never get this
                            # branch, their output is judged against
                            # the restored form the model saw.
                            raw_serialization_preserved = False
                            if (
                                not needs_translation
                                and error.code == "PROTECTED_CONTENT_MISMATCH"
                                and unrestored_validation_source
                                != validation_source
                            ):
                                try:
                                    validate_paragraph(
                                        unrestored_validation_source,
                                        validation_output,
                                        layout_label=label,
                                        integrity_only=True,
                                    )
                                    raw_serialization_preserved = True
                                except ServiceError:
                                    raw_serialization_preserved = False
                            if raw_serialization_preserved:
                                pass
                            elif (
                                error.code == "PROTECTED_CONTENT_MISMATCH"
                                and isinstance(unit_id, int)
                                and unit_integrity_preserved(
                                    (translation_index, section, unit_id)
                                )
                            ):
                                fragment_integrity_deferred_to_unit += 1
                            elif (
                                han_shortfall
                                and isinstance(unit_id, int)
                                and unit_completeness_preserved(
                                    (translation_index, section, unit_id), label
                                )
                            ):
                                completeness_deferred_to_unit += 1
                            elif (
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
                                        # Short sample only: failed-task
                                        # artifacts are deleted, and a
                                        # 5-character fragment failure is
                                        # undiagnosable from lengths alone.
                                        "failed_source_sample": source[:48],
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
                            and MARKER_PATTERN.search(str(tracker.get("input")))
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

    if placeholder_errors:
        return (
            {
                "placeholder_errors": placeholder_errors,
                "placeholder_fragment_rows": placeholder_fragment_rows,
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
            # Defence in depth against apparatus reaching the
            # rendered page as literal markup (CLIP gen-0423
            # printed "<style id='7'>2011</style>" on four pages
            # when a continuation cut handed a style pair to a
            # paragraph with no placeholders). The adapter strips
            # foreign pairs at the cut; this gate catches any
            # other path -- duplicate reuse, a future split -- that
            # delivers one, instead of shipping visible markup.
            leak_pages = []
            leak_count = 0
            for page_index, page_text in enumerate(pages):
                source_count = (
                    _literal_style_tag_count(source_pages[page_index])
                    if source_pages is not None and page_index < len(source_pages)
                    else 0
                )
                excess = _literal_style_tag_count(page_text) - source_count
                if excess > 0:
                    leak_pages.append(page_index + 1)
                    leak_count += excess
            if leak_pages:
                return (
                    {
                        "tracked_pages": tracked_pages,
                        "expected_pages": expected_pages,
                        "final_pdf_kind": kind,
                        "style_tag_leak_pages": leak_pages,
                        "style_tag_leak_count": leak_count,
                    },
                    ["style_tag_leak"],
                    "OUTPUT_INVALID",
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

    # No possible_untranslated flag here: a row that passed
    # validate_paragraph with zero Han is one the validator judged to
    # need no Han (identifier, numeric, or retained row), so flagging
    # its page contradicted the gate and buried real signals. The one
    # retained-English case a reader should review -- natural-language
    # pseudocode steps kept for layout -- is detected from the final
    # PDF in the worker, which owns possible_untranslated_pages.
    flags = []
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
            "placeholder_fragment_rows": placeholder_fragment_rows,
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
            "tracking_fragment_integrity_deferred_to_unit": (
                fragment_integrity_deferred_to_unit
            ),
            "tracking_completeness_deferred_to_unit": completeness_deferred_to_unit,
            "cross_page_duplicate_outputs_reused": cross_page_duplicate_outputs_reused,
            "tracked_pages": tracked_pages,
            "expected_pages": expected_pages,
            "translatable_pages": translatable_pages,
            "translated_han_characters_by_page": [len(text) for text in translated_han_by_page],
            "final_pdf_translation_coverage": final_pdf_translation_coverage,
        },
        flags,
        None,
    )


def _pdf_word_tokens(text: str) -> list[str]:
    return [
        unicodedata.normalize("NFKC", token).casefold()
        for token in re.findall(r"[^\W_]+", comparison_surface(text), flags=re.UNICODE)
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
    # diacritics fold to base letters before NFKC spaces a spacing
    # clone away from its word (a detached accent must not split a
    # retained name into lowercase fragments), hyphen splits
    # rejoin, and no citation/acronym protection hides words on one
    # side only.
    normalized = unicodedata.normalize("NFKC", comparison_surface(block))
    normalized = re.sub(r"<[^>]*>", " ", normalized)
    normalized = MARKER_PATTERN.sub(" ", normalized)
    normalized = without_engine_apparatus(normalized)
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
    normalized = unicodedata.normalize("NFKC", comparison_surface(block))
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
                and debris[0].casefold() not in FUNCTION_WORDS
            )
        )
        if (
            name_run
            or capitalized == len(window)
            or (
                capitalized * 2 >= len(window)
                and not any(word.casefold() in FUNCTION_WORDS for word in window)
            )
        ):
            windows.add(tuple(word.casefold() for word in window))
    return windows


def _retained_title_matches(
    text: str,
    title_patterns: tuple[tuple[int, re.Pattern[str]], ...],
) -> tuple[tuple[int, int, int], ...]:
    return tuple(
        (source_index, match.start(), match.end())
        for source_index, pattern in title_patterns
        for match in pattern.finditer(text)
    )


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


# A display formula's under/overbrace annotation ("higher weight when
# reward estimate is wrong" under a braced term, DPO p.5) is typeset
# inside the formula region: the layout engine never extracts it as a
# paragraph, so no translation row ever carries it and the rendered
# PDF necessarily keeps the English. Extraction leaves the brace as
# its own glyph lines ("|", "{z", "}" from CMEX; a single U+23DF /
# U+FE38-style glyph from other engines) beside the math line and the
# short annotation line. That structure -- brace glyph lines, math,
# and only a short non-sentence prose line -- is the retention
# evidence; a real paragraph merged with a formula carries sentence
# punctuation and long lines and does not match.
_BRACE_GLYPH_LINE = re.compile(r"^[|{}z⏟⏞︸︷\s]+$")
_BRACE_GLYPH = re.compile(r"[⏟⏞︸︷]|\{z")


def _formula_annotation_lines(block: str) -> list[str]:
    lines = [line.strip() for line in block.splitlines() if line.strip()]
    if not 3 <= len(lines) <= 10:
        return []
    brace_lines = [line for line in lines if _BRACE_GLYPH_LINE.match(line)]
    if len(brace_lines) < 2 and not any(_BRACE_GLYPH.search(line) for line in brace_lines):
        return []
    if not any(_BRACE_GLYPH.search(line) for line in lines):
        return []
    prose_lines = []
    has_math_line = False
    for line in lines:
        if _BRACE_GLYPH_LINE.match(line):
            continue
        if classify_row(line).should_translate:
            prose_lines.append(line)
        else:
            has_math_line = True
    if not prose_lines or not has_math_line and len(brace_lines) < 3:
        return []
    # The annotation is a short label, never a sentence: a prose line
    # with sentence punctuation or paragraph length means this block
    # is body text that happens to contain a brace, and it must stay
    # under the unchanged-English gate.
    if any(len(line) > 100 or re.search(r"[.!?;]", line) for line in prose_lines):
        return []
    if sum(len(_english_words(line, retained=True)) for line in prose_lines) > 16:
        return []
    return prose_lines


def _retained_annotation_lines(block: str) -> list[str]:
    """Natural-language lines retained by policy inside a block.

    Pseudocode steps and formula brace annotations stay in the source
    language because the engine cannot reflow them; both are reported
    for human review instead of failing the translation.
    """
    return _pseudocode_prose_lines(block) or _formula_annotation_lines(block)


def _has_retained_english_annotation(
    source_blocks: list[str], output_blocks: list[str]
) -> bool:
    """Detect exact English annotation prose still present in the output."""
    candidates = []
    for block in source_blocks:
        for line in _retained_annotation_lines(block):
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
        for line in _retained_annotation_lines(block)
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


def _dp_align_interval(
    source_indices: list[int],
    output_indices: list[int],
    source_blocks: list[str],
    output_blocks: list[str],
    source_geometries: list[tuple[float, float, float, float] | None],
    output_geometries: list[tuple[float, float, float, float] | None],
) -> tuple[dict[int, list[int]], set[int], set[int]] | None:
    """Monotonic many-to-many alignment of one page of blocks.

    Extraction fragments a translated paragraph into per-line blocks
    and merges neighbouring rows into one block, so interval block
    counts rarely match and a one-to-one zip cannot establish which
    output belongs to which source. This dynamic program partitions
    both sequences (extraction order is reading order on a page) into
    groups of consecutive source/output blocks, allowing splits
    (one source, many outputs), merges (many sources, one output),
    skipped sources (missing output) and skipped outputs (extra
    layout fragments). Group evidence is independent of the routing
    classification: geometry overlap between the source and output
    boxes, shared numeric/word tokens, Han presence, and exact word
    identity for retained text.

    Returns (mapping, unverified_sources, unverified_outputs), or
    None when the interval is too large to align within a bounded
    budget. A group is verified only when every block in it is
    geometrically covered by the other side (or the retained word
    sequence is identical); weak groups still provide the mapping
    for residue checks but stay unverified, as do skipped blocks.
    """

    def units(indices, blocks, geometries):
        # Consecutive inert fragments (single glyphs from figures,
        # empty blocks) compress into one unit: they carry no prose
        # evidence and would otherwise blow up the DP table on
        # glyph-dense pages.
        result = []
        for index in indices:
            text = blocks[index]
            inert = not _has_han(text) and len(text.strip()) <= 3
            if inert and result and result[-1]["inert"]:
                result[-1]["indices"].append(index)
                continue
            result.append({"indices": [index], "inert": inert})
        for unit in result:
            texts = [blocks[index] for index in unit["indices"]]
            unit["words"] = [
                word for text in texts for word in _english_words(text, retained=True)
            ]
            unit["word_set"] = set(unit["words"])
            unit["numbers"] = {
                token for text in texts for token in numeric_tokens(text)
            }
            unit["han"] = sum(_han_count(text) for text in texts)
            boxes = [geometries[index] for index in unit["indices"]]
            unit["boxes"] = boxes
            unit["area"] = sum(
                max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])
                for box in boxes
                if box is not None
            )
            unit["has_geometry"] = all(box is not None for box in boxes) and unit["area"] > 0
        return result

    source_units = units(source_indices, source_blocks, source_geometries)
    output_units = units(output_indices, output_blocks, output_geometries)
    source_count, output_count = len(source_units), len(output_units)
    if (source_count + 1) * (output_count + 1) > 120_000:
        return None

    def intersection(source_unit, output_unit):
        total = 0.0
        for sx0, sy0, sx1, sy1 in (box for box in source_unit["boxes"] if box):
            for ox0, oy0, ox1, oy1 in (box for box in output_unit["boxes"] if box):
                width = min(sx1, ox1) - max(sx0, ox0)
                height = min(sy1, oy1) - max(sy0, oy0)
                if width > 0 and height > 0:
                    total += width * height
        return total

    # Pairwise evidence matrices with prefix sums so every candidate
    # group scores in time proportional to its unit count.
    inter = [
        [intersection(source_unit, output_unit) for output_unit in output_units]
        for source_unit in source_units
    ]
    shared_words = [
        [
            len(source_unit["word_set"] & output_unit["word_set"])
            for output_unit in output_units
        ]
        for source_unit in source_units
    ]
    shared_numbers = [
        [
            len(source_unit["numbers"] & output_unit["numbers"])
            for output_unit in output_units
        ]
        for source_unit in source_units
    ]

    def row_prefix(matrix):
        prefix = []
        for row in matrix:
            running = [0.0]
            for value in row:
                running.append(running[-1] + value)
            prefix.append(running)
        return prefix

    def column_prefix(matrix):
        prefix = []
        for column in range(output_count):
            running = [0.0]
            for row in range(source_count):
                running.append(running[-1] + matrix[row][column])
            prefix.append(running)
        return prefix

    inter_rows = row_prefix(inter)
    inter_columns = column_prefix(inter)

    def grid_prefix(matrix):
        # 2D prefix sums: rectangle total in O(1).
        prefix = [[0.0] * (output_count + 1)]
        for row in matrix:
            previous = prefix[-1]
            running = [0.0]
            total = 0.0
            for column, value in enumerate(row):
                total += value
                running.append(previous[column + 1] + total)
            prefix.append(running)
        return prefix

    inter_grid = grid_prefix(inter)
    shared_word_grid = grid_prefix(shared_words)
    shared_number_grid = grid_prefix(shared_numbers)

    def prefix_sums(values):
        running = [0.0]
        for value in values:
            running.append(running[-1] + value)
        return running

    source_areas = [unit["area"] for unit in source_units]
    output_areas = [unit["area"] for unit in output_units]
    source_word_prefix = prefix_sums([len(unit["words"]) for unit in source_units])
    output_word_prefix = prefix_sums([len(unit["words"]) for unit in output_units])
    output_han_prefix = prefix_sums([unit["han"] for unit in output_units])
    source_solid_prefix = prefix_sums([not unit["inert"] for unit in source_units])
    output_solid_prefix = prefix_sums([not unit["inert"] for unit in output_units])
    source_geometry_prefix = prefix_sums(
        [unit["has_geometry"] for unit in source_units]
    )
    output_geometry_prefix = prefix_sums(
        [unit["has_geometry"] for unit in output_units]
    )

    def rectangle(grid, i, j, a, b):
        return (
            grid[i + a][j + b] - grid[i][j + b] - grid[i + a][j] + grid[i][j]
        )

    def group_score(i, j, a, b):
        """Evidence score for source units [i, i+a) with outputs [j, j+b)."""
        solid = (source_solid_prefix[i + a] - source_solid_prefix[i]) + (
            output_solid_prefix[j + b] - output_solid_prefix[j]
        )
        score = 0.2 - 0.08 * (solid - 2 if solid > 2 else 0.0)
        if (
            source_geometry_prefix[i + a] - source_geometry_prefix[i] == a
            and output_geometry_prefix[j + b] - output_geometry_prefix[j] == b
        ):
            if rectangle(inter_grid, i, j, a, b) > 0:
                # Per-unit coverage, saturating at half coverage,
                # with a baseline cost per unit: every block in the
                # group must be accounted for by the other side, so
                # absorbing a missing or extra block into a group
                # scores worse than skipping it explicitly.
                coverage = 0.0
                for k in range(i, i + a):
                    covered = (inter_rows[k][j + b] - inter_rows[k][j]) / (
                        source_areas[k] * 0.5
                    )
                    coverage += (covered if covered < 1.0 else 1.0) - 1.0
                for k in range(j, j + b):
                    covered = (inter_columns[k][i + a] - inter_columns[k][i]) / (
                        output_areas[k] * 0.5
                    )
                    coverage += (covered if covered < 1.0 else 1.0) - 1.0
                score += 2.0 * coverage
                # A group boundary that cuts through a block's
                # overlap with the other side is not identifiable:
                # the block's content belongs to both sides of the
                # boundary (a merged caption whose translation flows
                # into the following paragraph's first output block),
                # so the group can never verify under the dominance
                # criterion below. Without this cost the per-group
                # evidence bonuses (base, Han presence, shared-token
                # ratios) multiply when such a paragraph is split at
                # the extraction boundary, and the unverifiable split
                # outscores the verifiable merged group. The penalty
                # exceeds the bonus a split can multiply, so the DP
                # prefers the coarsest partition the geometry can
                # actually prove. Only prose-scale blocks carry a
                # partition identity worth proving: short figure and
                # table labels stack densely enough that neighbours
                # overlap by design, and their identity comes from
                # exact words and geometry anchors, not the
                # partition.
                # Total overlap is capped at the block's own area:
                # pairwise intersections double-count where the other
                # side's boxes overlap each other (formula fragments
                # nested inside a prose box), inflating the total
                # beyond the area any group could capture and making
                # every partition pay the boundary penalty, so the DP
                # skipped translated blocks instead of grouping them.
                for k in range(i, i + a):
                    if source_units[k]["inert"] or len(source_units[k]["words"]) < 8:
                        continue
                    captured = inter_rows[k][j + b] - inter_rows[k][j]
                    total = min(source_areas[k], inter_rows[k][-1])
                    if 0 < captured < 0.8 * total:
                        score -= 2.5
                for k in range(j, j + b):
                    if (
                        output_units[k]["inert"]
                        or (output_units[k]["han"] < 8 and len(output_units[k]["words"]) < 8)
                    ):
                        continue
                    captured = inter_columns[k][i + a] - inter_columns[k][i]
                    total = min(output_areas[k], inter_columns[k][-1])
                    if 0 < captured < 0.8 * total:
                        score -= 2.5
            else:
                # Disjoint boxes are positive evidence against the
                # grouping, not merely absent evidence: grouping a
                # missing source with an unrelated output must score
                # worse than skipping both explicitly.
                score -= 3.0
        shared = rectangle(shared_word_grid, i, j, a, b)
        source_words = source_word_prefix[i + a] - source_word_prefix[i]
        if shared:
            output_words = output_word_prefix[j + b] - output_word_prefix[j]
            ratio = shared / (source_words if source_words < output_words else output_words)
            score += ratio if ratio < 1.0 else 1.0
        numbers = rectangle(shared_number_grid, i, j, a, b)
        if numbers:
            score += 0.3 * numbers if numbers < 3 else 0.9
        output_han = output_han_prefix[j + b] - output_han_prefix[j]
        if source_words >= 3 and output_han:
            score += 0.4
        elif source_words >= 8 and not output_han and shared < source_words / 2:
            score -= 0.4
        return score

    def skip_source_penalty(unit):
        if unit["inert"]:
            return -0.05
        return -(0.3 + min(1.2, len(unit["words"]) * 0.05))

    def skip_output_penalty(unit):
        if unit["inert"]:
            return -0.05
        if unit["han"] or len(unit["words"]) >= 3:
            return -(0.3 + min(1.2, (len(unit["words"]) + unit["han"] / 4) * 0.05))
        return -0.1

    negative = float("-inf")
    dp = [[negative] * (output_count + 1) for _ in range(source_count + 1)]
    choice: list[list[tuple[int, int] | None]] = [
        [None] * (output_count + 1) for _ in range(source_count + 1)
    ]
    dp[0][0] = 0.0
    for i in range(source_count + 1):
        for j in range(output_count + 1):
            current = dp[i][j]
            if current == negative:
                continue
            if i < source_count:
                value = current + skip_source_penalty(source_units[i])
                if value > dp[i + 1][j]:
                    dp[i + 1][j] = value
                    choice[i + 1][j] = (1, 0)
            if j < output_count:
                value = current + skip_output_penalty(output_units[j])
                if value > dp[i][j + 1]:
                    dp[i][j + 1] = value
                    choice[i][j + 1] = (0, 1)
            for a, max_b in ((1, 24), (2, 10), (3, 6)):
                if i + a > source_count:
                    break
                for b in range(1, min(max_b, output_count - j) + 1):
                    value = current + group_score(i, j, a, b)
                    if value > dp[i + a][j + b]:
                        dp[i + a][j + b] = value
                        choice[i + a][j + b] = (a, b)

    mapping: dict[int, list[int]] = {}
    unverified_sources: set[int] = set()
    unverified_outputs: set[int] = set()
    i, j = source_count, output_count
    while (i, j) != (0, 0):
        step = choice[i][j]
        if step is None:  # unreachable in a complete DP table
            return None
        a, b = step
        group_sources = source_units[i - a : i] if a else []
        group_outputs = output_units[j - b : j] if b else []
        if a and b:
            source_word_sequence = [
                word for unit in group_sources for word in unit["words"]
            ]
            output_word_sequence = [
                word for unit in group_outputs for word in unit["words"]
            ]
            exact_identity = (
                len(source_word_sequence) >= 3
                and source_word_sequence == output_word_sequence
            )
            verified = exact_identity
            if not verified and all(
                unit["has_geometry"] for unit in (*group_sources, *group_outputs)
            ):
                # Each block must be substantially covered by the
                # group, and the group must capture nearly all of
                # the block's overlap with the other side: a
                # translation expanding into empty space is still
                # identified, one expanding over a neighbouring
                # block is ambiguous.
                source_coverage = [
                    (inter_rows[k][j] - inter_rows[k][j - b]) for k in range(i - a, i)
                ]
                output_coverage = [
                    (inter_columns[k][i] - inter_columns[k][i - a])
                    for k in range(j - b, j)
                ]
                covered_by_group = all(
                    covered / source_units[k]["area"] >= 0.3
                    for k, covered in zip(range(i - a, i), source_coverage, strict=True)
                ) and all(
                    covered / output_units[k]["area"] >= 0.45
                    for k, covered in zip(range(j - b, j), output_coverage, strict=True)
                )
                # A translation expanding into empty space has low
                # output coverage but the group still captures nearly
                # all overlap either side has with the other.
                # Totals cap at block area for the same double-count
                # reason as the boundary penalty above.
                dominates_overlap = all(
                    covered / source_units[k]["area"] >= 0.3
                    and covered >= 0.8 * min(source_units[k]["area"], inter_rows[k][-1])
                    for k, covered in zip(range(i - a, i), source_coverage, strict=True)
                ) and all(
                    covered / output_units[k]["area"] >= 0.15
                    and covered
                    >= 0.8 * min(output_units[k]["area"], inter_columns[k][-1])
                    for k, covered in zip(range(j - b, j), output_coverage, strict=True)
                )
                verified = covered_by_group or dominates_overlap
            output_block_indices = [
                index for unit in group_outputs for index in unit["indices"]
            ]
            for unit in group_sources:
                for index in unit["indices"]:
                    mapping[index] = list(output_block_indices)
                    if not verified:
                        unverified_sources.add(index)
            if not verified:
                unverified_outputs.update(output_block_indices)
        elif a:
            for unit in group_sources:
                unverified_sources.update(unit["indices"])
        else:
            for unit in group_outputs:
                unverified_outputs.update(unit["indices"])
        i -= a
        j -= b
    return mapping, unverified_sources, unverified_outputs


def _unchanged_english_run(
    source_blocks: list[str | tuple[str, float, float, float, float]],
    output_blocks: list[str | tuple[str, float, float, float, float]],
    *,
    minimum_words: int = 10,
    retained_texts: Iterable[str | tuple[str, ...]] = (),
    reference_blocks: frozenset[int] | set[int] = frozenset(),
    output_x_offset: float = 0.0,
    alignment_status: dict[str, object] | None = None,
) -> tuple[int, str, int, int]:
    if alignment_status is not None:
        alignment_status.clear()
        alignment_status.update(
            alignment_unverified=False,
            geometry_anchor_count=0,
            unverified_source_block_indices=[],
            unverified_output_block_indices=[],
            candidate_scan_truncated=False,
        )

    def unpack_block(
        block: str | tuple[str, float, float, float, float],
    ) -> tuple[str, tuple[float, float, float, float] | None]:
        if isinstance(block, str):
            return block, None
        if len(block) >= 5 and isinstance(block[0], str):
            try:
                return block[0], tuple(float(value) for value in block[1:5])
            except (TypeError, ValueError):
                return block[0], None
        return str(block), None

    source_records = [unpack_block(block) for block in source_blocks]
    output_records = [unpack_block(block) for block in output_blocks]
    source_geometries = [geometry for _text, geometry in source_records]
    output_geometries = [geometry for _text, geometry in output_records]
    source_blocks = [text for text, _geometry in source_records]
    output_blocks = [text for text, _geometry in output_records]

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
    retained_word_signatures: set[tuple[str, ...]] = set()
    for row in retained_texts:
        variants = row if isinstance(row, tuple) else (str(row),)
        for text in variants:
            words = _english_words(str(text), retained=True)
            if words:
                retained_word_signatures.add(tuple(words))
            stream = "".join(words)
            retained_runs.update(
                stream[index : index + 28] for index in range(max(0, len(stream) - 27))
            )
            exempt_windows.update(
                tuple(words[index : index + exempt_span])
                for index in range(max(0, len(words) - exempt_span + 1))
            )

    retained_cache: dict[tuple[str, ...], bool] = {}

    def folded_word_stream(text: str) -> str:
        normalized = unicodedata.normalize("NFKC", comparison_surface(text))
        return "".join(
            word.casefold() for word in re.findall(r"[A-Za-z0-9]+", normalized)
        )

    def residual_words(text: str) -> list[str]:
        normalized = unicodedata.normalize("NFKC", comparison_surface(text))
        normalized = re.sub(r"<code\b[^>]*>[\s\S]*?</code\s*>|`[^`\n]+`", " ", normalized)
        normalized = strip_urls(normalized)
        normalized = re.sub(r"<[^>]*>|\{\s*v\s*\d+\s*\}", " ", normalized)
        normalized = MARKER_PATTERN.sub(" ", normalized)
        return [
            match.group().casefold()
            for match in re.finditer(r"[A-Za-z]+", normalized)
            if not match.group().isupper()
        ]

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

    source_windows_by_block: dict[int, dict[tuple[str, ...], int]] = {}
    short_source_runs: dict[str, tuple[int, int, int, str]] = {}
    residual_source_words_by_block: dict[int, dict[str, int]] = {}
    short_translatable_blocks: list[tuple[int, str, int]] = []
    phrase_source_blocks: list[tuple[int, str, int]] = []
    section_heading_blocks: list[tuple[int, str, int]] = []
    titlecase_prose_blocks: list[tuple[int, str, int]] = []
    translatable_source_blocks: set[int] = set()
    for block_index, block in enumerate(source_blocks):
        if block_index in reference_blocks or is_acm_citation(block):
            continue
        # Pseudocode/algorithm blocks stay in the source language by
        # policy; their comments are not untranslated prose. A code
        # listing split by extraction into a block whose every line
        # carries retention evidence (DPO p.20: a wrapped assignment
        # whose continuation line starts with "=") is the same policy
        # case, judged by the same per-line classification that routes
        # translation rows -- not by counting assignment-shaped lines,
        # which the wrap defeats. Formula brace annotations are
        # retained for the same structural reason and reported through
        # possible_untranslated_pages instead of failing here.
        code_lines = sum(
            1
            for line in block.splitlines()
            if line.lstrip().startswith("#") or re.search(r"[A-Za-z_]\w*\s*=|\w+\([^)]*\)", line)
        )
        block_lines = [line.strip() for line in block.splitlines() if line.strip()]
        line_classes = [classify_row(line) for line in block_lines]
        if (
            code_lines >= 2
            or _formula_annotation_lines(block)
            or (
                # Positive retention evidence on every line, anchored
                # by at least one line classified as code: a wrapped
                # listing, not a stack of short fragments that merely
                # lack prose evidence individually.
                line_classes
                and all(item.preserve for item in line_classes)
                and any(item.evidence == "code" for item in line_classes)
            )
        ):
            continue
        # A block built only from retained rows (a figure axis
        # label, legend lines merged into one block) is retained
        # text, not untranslated prose: the retained-row exemption
        # must reach the short/phrase block paths below, not only
        # the long-window check, or a four-word axis label fails
        # the whole paper for staying English by policy.
        if retained_word_signatures and block_lines:
            line_signatures = [
                tuple(_english_words(line, retained=True)) for line in block_lines
            ]
            if any(line_signatures) and all(
                not signature or signature in retained_word_signatures
                for signature in line_signatures
            ):
                continue
        labels = _label_windows(block, minimum_words)
        words = _english_words(block)
        translatable = classify_row(block).should_translate
        titlecase_prose = translatable and _is_natural_title_case_prose(block)
        if translatable:
            translatable_source_blocks.add(block_index)
            lowercase_source_words = sum(
                word.islower()
                for word in re.findall(r"[A-Za-z]+", plain_text(comparison_surface(block)))
            )
            if lowercase_source_words >= 2 or titlecase_prose:
                phrase_source_blocks.append((block_index, block, len(words)))
            if words and len(words) < minimum_words:
                short_translatable_blocks.append((block_index, block, len(words)))
            if _is_section_heading(plain_text(block)):
                section_heading_blocks.append((block_index, block, len(words)))
            if titlecase_prose:
                titlecase_prose_blocks.append((block_index, block, len(words)))
            for word_offset, word in enumerate(residual_words(block)):
                if word in RESIDUAL_ENGLISH_WORDS:
                    residual_source_words_by_block.setdefault(block_index, {}).setdefault(
                        word, word_offset
                    )
        if words and len(words) < minimum_words and translatable:
            normalized = unicodedata.normalize("NFKC", comparison_surface(block))
            normalized = re.sub(r"<code\b[^>]*>[\s\S]*?</code\s*>|`[^`\n]+`", " ", normalized)
            normalized = strip_urls(normalized)
            normalized = re.sub(r"<[^>]*>|\{\s*v\s*\d+\s*\}", " ", normalized)
            normalized = MARKER_PATTERN.sub(" ", normalized)
            normalized = re.sub(
                r"\b[A-Z]\s*\[[^\]]*[\d=±−+*/^_∑∏∫<>][^\]]*\]",
                " ",
                normalized,
            )
            short_words = [word.casefold() for word in re.findall(r"[A-Za-z]+", normalized)]
            for start in range(len(short_words)):
                for end in range(start + 4, min(len(short_words), start + 12) + 1):
                    window = tuple(short_words[start:end])
                    joined = "".join(window)
                    content_words = [
                        word for word in window if len(word) >= 4 and word not in FUNCTION_WORDS
                    ]
                    if (
                        len(joined) < 8
                        or not any(word in FUNCTION_WORDS for word in window)
                        or len(content_words) < 2
                    ):
                        continue
                    label_words = tuple(word for word in window if len(word) >= 3)
                    if len(label_words) >= 4 and label_words in _label_windows(
                        block, len(label_words)
                    ):
                        continue
                    short_source_runs.setdefault(
                        joined,
                        (
                            block_index,
                            sum(len(word) >= 3 for word in short_words[:start]),
                            len(window),
                            " ".join(window),
                        ),
                    )
        for index in range(max(0, len(words) - minimum_words + 1)):
            window = tuple(words[index : index + minimum_words])
            if window in labels and not titlecase_prose:
                continue
            if (exempt_windows or retained_runs) and _retained(window):
                continue
            local_retained = untracked_label_word_counts.get(block_index, Counter())
            if not (Counter(window) - local_retained):
                continue
            source_windows_by_block.setdefault(block_index, {}).setdefault(window, index)
    if not source_windows_by_block and not short_source_runs and not residual_source_words_by_block:
        if (
            not short_translatable_blocks
            and not section_heading_blocks
            and not titlecase_prose_blocks
        ):
            return 0, "", -1, -1

    # PyMuPDF can split one source row into many blocks or merge several
    # rows into one. Exact text signatures provide identity anchors and
    # a monotonic DP partition aligns the rest on geometry/text
    # evidence. String-only inputs cannot prove identity for every
    # translated block, so structural ambiguity is surfaced as partial
    # coverage unless a source-backed residue provides evidence for a
    # translation failure.
    output_text_by_mapping: dict[tuple[int, ...], str] = {}
    output_words_by_mapping: dict[tuple[int, ...], list[str]] = {}
    output_windows_by_mapping: dict[tuple[int, ...], set[tuple[str, ...]]] = {}
    output_indices_by_source: list[list[int]] = [[] for _ in source_blocks]
    alignment_unverified_sources: set[int] = set()
    geometry_anchor_count = 0

    def output_mapping(block_index: int) -> tuple[int, ...]:
        return tuple(output_indices_by_source[block_index])

    def output_for_source(block_index: int) -> str:
        if not source_blocks or not output_blocks:
            return ""
        mapping = output_mapping(block_index)
        if mapping not in output_text_by_mapping:
            output_text_by_mapping[mapping] = "\n".join(output_blocks[index] for index in mapping)
        return output_text_by_mapping[mapping]

    def output_words_for_source(block_index: int) -> list[str]:
        mapping = output_mapping(block_index)
        if mapping not in output_words_by_mapping:
            output_words_by_mapping[mapping] = _english_words(output_for_source(block_index))
        return output_words_by_mapping[mapping]

    source_alignment_words = [_english_words(block, retained=True) for block in source_blocks]
    output_alignment_words = [_english_words(block, retained=True) for block in output_blocks]

    source_classes = [classify_row(block).should_translate for block in source_blocks]
    output_classes = [classify_row(block).should_translate for block in output_blocks]
    source_signature_counts = Counter(
        (source_classes[index], tuple(source_alignment_words[index]))
        for index in range(len(source_blocks))
        if len(source_alignment_words[index]) >= 3
    )
    output_indices_by_signature: dict[tuple[bool, tuple[str, ...]], list[int]] = {}
    for output_index, words in enumerate(output_alignment_words):
        signature = (output_classes[output_index], tuple(words))
        if len(words) >= 3:
            output_indices_by_signature.setdefault(signature, []).append(output_index)

    anchor_pairs: dict[int, int] = {}
    for source_index, words in enumerate(source_alignment_words):
        signature = (source_classes[source_index], tuple(words))
        output_matches = output_indices_by_signature.get(signature, [])
        if len(words) >= 3 and source_signature_counts[signature] == 1 and len(output_matches) == 1:
            anchor_pairs[source_index] = output_matches[0]
            output_indices_by_source[source_index] = [output_matches[0]]

    # Geometry is only a partial anchor: require a unique output with at
    # least 80% source-box coverage and no competing source box. It does not
    # establish a complete page mapping when some boxes lack candidates.
    geometry_candidates_by_source: dict[int, list[int]] = {}
    geometry_candidates_by_output: dict[int, list[int]] = {}
    short_source_indices = {
        source_index
        for source_index, block in enumerate(source_blocks)
        if source_classes[source_index]
        and 0 < len(re.findall(r"[A-Za-z]+", plain_text(comparison_surface(block)))) < minimum_words
    }
    for source_index, source_box in enumerate(source_geometries):
        if source_box is None or not source_blocks[source_index].strip():
            continue
        sx0, sy0, sx1, sy1 = source_box
        source_area = max(0.0, sx1 - sx0) * max(0.0, sy1 - sy0)
        if source_area <= 0:
            continue
        for output_index, output_box in enumerate(output_geometries):
            if output_box is None or not output_blocks[output_index].strip():
                continue
            ox0, oy0, ox1, oy1 = output_box
            ox0 += output_x_offset
            ox1 += output_x_offset
            overlap_width = max(0.0, min(sx1, ox1) - max(sx0, ox0))
            overlap_height = max(0.0, min(sy1, oy1) - max(sy0, oy0))
            translated_row = _has_han(output_blocks[output_index])
            minimum_coverage = (
                0.35
                if translated_row and source_index in short_source_indices
                else 0.5
                if translated_row
                else 0.8
            )
            if overlap_width * overlap_height / source_area >= minimum_coverage:
                geometry_candidates_by_source.setdefault(source_index, []).append(output_index)
                geometry_candidates_by_output.setdefault(output_index, []).append(source_index)
    anchored_output_indices = set(anchor_pairs.values())
    for source_index, candidates in geometry_candidates_by_source.items():
        if source_index in anchor_pairs or len(candidates) != 1:
            continue
        output_index = candidates[0]
        if output_index not in anchored_output_indices and geometry_candidates_by_output[
            output_index
        ] == [source_index]:
            anchor_pairs[source_index] = output_index
            output_indices_by_source[source_index] = [output_index]
            anchored_output_indices.add(output_index)
            geometry_anchor_count += 1

    def numbered_heading(text: str) -> str | None:
        if not _is_section_heading(plain_text(text)):
            return None
        match = re.match(r"^\s*((?:[A-Z]\.)?\d+(?:\.\d+)*[.)]?)\s+", plain_text(text))
        return match.group(1) if match else None

    source_heading_numbers = Counter(numbered_heading(block) for block in source_blocks)
    output_heading_numbers: dict[str, list[int]] = {}
    for output_index, block in enumerate(output_blocks):
        number_match = re.match(
            r"^\s*((?:[A-Z]\.)?\d+(?:\.\d+)*[.)]?)\s+",
            plain_text(block),
        )
        if number_match and _has_han(block):
            output_heading_numbers.setdefault(number_match.group(1), []).append(output_index)
    for source_index, block in enumerate(source_blocks):
        number = numbered_heading(block)
        output_matches = output_heading_numbers.get(number, []) if number else []
        if (
            source_index not in anchor_pairs
            and number
            and source_heading_numbers[number] == 1
            and len(output_matches) == 1
            and output_matches[0] not in anchor_pairs.values()
        ):
            anchor_pairs[source_index] = output_matches[0]
            output_indices_by_source[source_index] = [output_matches[0]]

    # A PDF text span can merge a retained title with a translated
    # neighboring row. If the exact retained-title anchor shares a block
    # with Han text, reuse that block for its sole adjacent translatable
    # source row; the title masker below removes only the retained phrase.
    shared_anchor_blocks: list[tuple[int, int]] = []
    for source_index, output_index in tuple(anchor_pairs.items()):
        if source_classes[source_index] or not _has_han(output_blocks[output_index]):
            continue
        adjacent_sources = [
            neighbor
            for neighbor in (source_index - 1, source_index + 1)
            if neighbor in translatable_source_blocks
        ]
        if len(adjacent_sources) == 1:
            shared_anchor_blocks.append((adjacent_sources[0], output_index))
            output_indices_by_source[adjacent_sources[0]] = [output_index]

    unmatched_sources = [index for index in range(len(source_blocks)) if index not in anchor_pairs]
    unmatched_sources = [
        index for index in unmatched_sources if not output_indices_by_source[index]
    ]
    anchored_outputs = set(anchor_pairs.values())
    # Unanchored English-only non-translatable blocks are not candidates
    # for a body mapping (notably, a later bibliography entry).
    unmatched_outputs = [
        index
        for index, block in enumerate(output_blocks)
        if index not in anchored_outputs and (output_classes[index] or _has_han(block))
    ]

    # Exact text and unique geometry signatures are identity anchors.
    # When anchors respect extraction order, a monotonic DP partition
    # aligns the whole page: an anchor is one fragment of a possibly
    # fragmented paragraph, so treating anchors as hard interval
    # boundaries would cut groups apart and abandon the remainder.
    # The DP scores groups on the same geometry/text evidence, so
    # anchors re-emerge inside their groups. Crossing prose anchors
    # mean extraction order is not reading order on this page; there
    # the anchor mapping stands and the rest stays unverified.
    # Only anchors carrying prose identity testify about reading
    # order: a formula glyph or figure fragment that happens to sit
    # uniquely inside an output box extracts in arbitrary order, and
    # letting two such fragments cross vetoed the whole page's
    # alignment, reporting every unanchored paragraph as unverified
    # at full magnitude. Prose identity uses the same scale exact
    # anchors require.
    ordered_anchors = sorted(
        (source_index, output_index)
        for source_index, output_index in anchor_pairs.items()
        if len(source_alignment_words[source_index]) >= 3
        or _has_han(source_blocks[source_index])
    )
    anchors_are_ordered = all(
        earlier_output < later_output
        for (_earlier_source, earlier_output), (_later_source, later_output) in zip(
            ordered_anchors,
            ordered_anchors[1:],
            strict=False,
        )
    )
    weak_output_indices: set[int] = set()
    aligned = None
    if anchors_are_ordered:
        adjusted_output_geometries = [
            None
            if geometry is None
            else (
                geometry[0] + output_x_offset,
                geometry[1],
                geometry[2] + output_x_offset,
                geometry[3],
            )
            for geometry in output_geometries
        ]
        aligned = _dp_align_interval(
            list(range(len(source_blocks))),
            list(range(len(output_blocks))),
            source_blocks,
            output_blocks,
            source_geometries,
            adjusted_output_geometries,
        )
    if aligned is not None:
        mapping, unverified_sources, unverified_outputs = aligned
        output_indices_by_source = [
            list(mapping.get(index, [])) for index in range(len(source_blocks))
        ]
        alignment_unverified_sources.update(
            index for index in unverified_sources if index in translatable_source_blocks
        )
        weak_output_indices.update(unverified_outputs)
    else:
        for source_index in unmatched_sources:
            output_indices_by_source[source_index] = []
            if source_index in translatable_source_blocks:
                alignment_unverified_sources.add(source_index)
    for neighbor, output_index in shared_anchor_blocks:
        if output_index not in output_indices_by_source[neighbor]:
            output_indices_by_source[neighbor] = sorted(
                {*output_indices_by_source[neighbor], output_index}
            )
        # The exact retained title inside the shared Han block
        # identifies the merged block as this row's translation.
        alignment_unverified_sources.discard(neighbor)

    assigned_output_indices = {
        output_index for mapping in output_indices_by_source for output_index in mapping
    }
    unverified_output_indices = (set(unmatched_outputs) - assigned_output_indices) | (
        weak_output_indices & set(unmatched_outputs)
    )
    if alignment_status is not None:
        alignment_status.update(
            alignment_unverified=bool(alignment_unverified_sources or unverified_output_indices),
            geometry_anchor_count=geometry_anchor_count,
            unverified_source_block_indices=sorted(alignment_unverified_sources),
            unverified_output_block_indices=sorted(unverified_output_indices),
        )

    def output_windows_for_source(block_index: int) -> set[tuple[str, ...]]:
        mapping = output_mapping(block_index)
        if mapping not in output_windows_by_mapping:
            words = output_words_for_source(block_index)
            output_windows_by_mapping[mapping] = {
                tuple(words[index : index + minimum_words])
                for index in range(max(0, len(words) - minimum_words + 1))
            }
        return output_windows_by_mapping[mapping]

    # Index title patterns only under overlapping output blocks, then reuse
    # their matches for every source row sharing the same mapped stream.
    retained_title_patterns_by_output: dict[int, list[tuple[int, re.Pattern[str]]]] = {}
    for source_index, source in enumerate(source_blocks):
        words = re.findall(r"[A-Za-z]+", plain_text(comparison_surface(source)))
        if len(words) < 2 or not all(
            word.isupper() or (word[0].isupper() and word[1:].islower()) for word in words
        ):
            continue
        pattern = re.compile(
            r"(?<![A-Za-z])" + r"\s+".join(re.escape(word) for word in words) + r"(?![A-Za-z])"
        )
        for output_index in output_indices_by_source[source_index]:
            retained_title_patterns_by_output.setdefault(output_index, []).append(
                (source_index, pattern)
            )

    retained_title_matches_by_stream: dict[
        tuple[tuple[int, ...], str], tuple[tuple[int, int, int], ...]
    ] = {}
    retained_title_matches_by_text: dict[str, tuple[tuple[int, int, int], ...]] = {}

    def without_other_retained_titles(block_index: int, text: str) -> str:
        # PyMuPDF can merge a running title/name with an adjacent translated
        # prose block. If that title belongs to a different source block,
        # don't attribute its shared words (e.g. "new") to this paragraph.
        # Keep the same phrase visible when checking its own source block.
        # Title patterns are built from folded words, so the text they
        # mask folds the same way; downstream checks fold again.
        text = comparison_surface(text)
        mapping = output_mapping(block_index)
        cache_key = (mapping, text)
        if cache_key not in retained_title_matches_by_stream:
            relevant_patterns = {
                (source_index, pattern.pattern): (source_index, pattern)
                for output_index in mapping
                for source_index, pattern in retained_title_patterns_by_output.get(output_index, ())
            }
            if not relevant_patterns:
                retained_title_matches_by_stream[cache_key] = ()
            elif text in retained_title_matches_by_text:
                retained_title_matches_by_stream[cache_key] = retained_title_matches_by_text[text]
            else:
                retained_title_matches_by_stream[cache_key] = _retained_title_matches(
                    text,
                    tuple(relevant_patterns.values()),
                )
        matches = [
            (start, end)
            for source_index, start, end in retained_title_matches_by_stream[cache_key]
            if source_index != block_index
        ]
        if not matches:
            return text
        matches.sort()
        merged_matches: list[tuple[int, int]] = []
        for start, end in matches:
            if merged_matches and start <= merged_matches[-1][1]:
                merged_matches[-1] = (merged_matches[-1][0], max(end, merged_matches[-1][1]))
            else:
                merged_matches.append((start, end))
        parts = []
        cursor = 0
        for start, end in merged_matches:
            parts.extend((text[cursor:start], " "))
            cursor = end
        parts.append(text[cursor:])
        return "".join(parts)

    def prose_output_for_source(block_index: int) -> str:
        if block_index in prose_output_cache:
            return prose_output_cache[block_index]
        output = "\n".join(
            re.sub(r"\b[A-Z]{2,}\b", " ", block)
            for block in output_for_source(block_index).splitlines()
        )
        output = without_other_retained_titles(block_index, output)
        prose_output_cache[block_index] = output
        return output

    prose_output_cache: dict[int, str] = {}

    anchor_source_by_output = {
        output_index: source_index for source_index, output_index in anchor_pairs.items()
    }
    reference_output_indices = {
        output_index
        for source_index, output_index in anchor_pairs.items()
        if source_index in reference_blocks or is_acm_citation(source_blocks[source_index])
    }
    candidate_retained_title_patterns: dict[str, tuple[int, re.Pattern[str]]] = {}
    for source_index, source in enumerate(source_blocks):
        words = re.findall(r"[A-Za-z]+", plain_text(comparison_surface(source)))
        if (
            source_classes[source_index]
            or len(words) < 2
            or not all(
                word.isupper() or (word[0].isupper() and word[1:].islower()) for word in words
            )
        ):
            continue
        pattern = re.compile(
            r"(?<![A-Za-z])" + r"\s+".join(re.escape(word) for word in words) + r"(?![A-Za-z])"
        )
        candidate_retained_title_patterns.setdefault(pattern.pattern, (source_index, pattern))
    retained_title_patterns = tuple(candidate_retained_title_patterns.values())

    def without_retained_candidate_titles(text: str) -> str:
        text = comparison_surface(text)
        if not retained_title_patterns:
            return text
        if text not in retained_title_matches_by_text:
            retained_title_matches_by_text[text] = _retained_title_matches(
                text, retained_title_patterns
            )
        matches = retained_title_matches_by_text[text]
        if not matches:
            return text
        spans = sorted((start, end) for _source_index, start, end in matches)
        merged_spans: list[tuple[int, int]] = []
        for start, end in spans:
            if merged_spans and start <= merged_spans[-1][1]:
                merged_spans[-1] = (merged_spans[-1][0], max(end, merged_spans[-1][1]))
            else:
                merged_spans.append((start, end))
        parts = []
        cursor = 0
        for start, end in merged_spans:
            parts.extend((text[cursor:start], " "))
            cursor = end
        parts.append(text[cursor:])
        return "".join(parts)

    output_indices_by_word: dict[str, set[int]] = {}
    output_residual_word_sets: list[set[str]] = []
    output_candidate_blocks: list[str] = []
    for output_index, block in enumerate(output_blocks):
        candidate_block = without_retained_candidate_titles(block)
        output_candidate_blocks.append(candidate_block)
        words = set(residual_words(candidate_block))
        output_residual_word_sets.append(words)
        if (
            output_index in reference_output_indices
            or is_acm_citation(output_blocks[output_index])
            # Mixed-language blocks are candidates wherever they sit;
            # an English-only block is a candidate only when alignment
            # left it unassigned (assigned retained text is already
            # checked through its mapping, and an unassigned English
            # fragment sharing source prose is residue evidence).
            or (not _has_han(candidate_block) and output_index in assigned_output_indices)
            or not words
            or tuple(_english_words(candidate_block, retained=True)) in retained_word_signatures
            or _is_pseudocode_block(candidate_block)
        ):
            continue
        for word in words:
            output_indices_by_word.setdefault(word, set()).add(output_index)

    # Order and geometry are partial evidence. Search a bounded set of
    # source/output candidates for source-backed mixed-language residue,
    # including long prose and short function words absent from _english_words.
    maximum_candidate_outputs = 32
    candidate_scan_conflict = False
    for block_index in sorted(alignment_unverified_sources):
        block = source_blocks[block_index]
        source_token_counts = Counter(residual_words(block))
        source_token_counts.subtract(untracked_label_word_counts.get(block_index, Counter()))
        source_tokens = {word for word, count in source_token_counts.items() if count > 0}
        if not source_tokens:
            continue
        candidates = set().union(
            *(output_indices_by_word.get(word, set()) for word in source_tokens)
        )
        ranked_candidates = sorted(
            candidates,
            key=lambda output_index: (
                -len(source_tokens & output_residual_word_sets[output_index]),
                output_index,
            ),
        )
        if len(ranked_candidates) > maximum_candidate_outputs:
            ranked_candidates = ranked_candidates[:maximum_candidate_outputs]
            if alignment_status is not None:
                alignment_status["candidate_scan_truncated"] = True
        for output_index in ranked_candidates:
            anchor_owner = anchor_source_by_output.get(output_index)
            if anchor_owner == block_index:
                continue
            residuals = _untranslated_english_fragments(
                block, output_candidate_blocks[output_index]
            )
            if not residuals:
                continue
            if anchor_owner is not None:
                candidate_scan_conflict = True
                alignment_unverified_sources.update((block_index, anchor_owner))
                if alignment_status is not None:
                    alignment_status.update(
                        alignment_unverified=True,
                        unverified_source_block_indices=sorted(alignment_unverified_sources),
                        unverified_output_block_indices=sorted(
                            set(alignment_status.get("unverified_output_block_indices", []))
                            | {output_index}
                        ),
                    )
                continue
            excerpt = max(residuals, key=lambda item: (len(item.split()), len(item)))
            source_words = residual_words(block)
            first_word = excerpt.split()[0].casefold()
            word_offset = next(
                (index for index, word in enumerate(source_words) if word == first_word),
                0,
            )
            return max(len(excerpt.split()), 1), excerpt, block_index, word_offset

    for block_index, block, word_count in section_heading_blocks:
        local_output = without_other_retained_titles(block_index, output_for_source(block_index))
        heading_stream = folded_word_stream(block)
        output_stream = folded_word_stream(local_output)
        if heading_stream and heading_stream in output_stream:
            return max(word_count, 1), plain_text(block).strip(), block_index, 0
    for block_index, block, word_count in titlecase_prose_blocks:
        local_output = without_other_retained_titles(block_index, output_for_source(block_index))
        source_stream = folded_word_stream(block)
        output_stream = folded_word_stream(local_output)
        if source_stream and source_stream in output_stream:
            return max(word_count, 1), plain_text(block).strip(), block_index, 0
    for block_index, block, _word_count in short_translatable_blocks:
        residuals = _untranslated_english_fragments(block, prose_output_for_source(block_index))
        if residuals:
            excerpt = max(residuals, key=lambda item: (len(item.split()), len(item)))
            source_words = residual_words(block)
            first_word = excerpt.split()[0].casefold()
            word_offset = next(
                (index for index, word in enumerate(source_words) if word == first_word),
                0,
            )
            return max(len(excerpt.split()), 1), excerpt, block_index, word_offset

    for joined, position in short_source_runs.items():
        block_index = position[0]
        normalized = unicodedata.normalize(
            "NFKC", comparison_surface(output_for_source(block_index))
        )
        normalized = re.sub(r"<code\b[^>]*>[\s\S]*?</code\s*>|`[^`\n]+`", " ", normalized)
        normalized = strip_urls(normalized)
        output_stream = "".join(word.casefold() for word in re.findall(r"[A-Za-z]+", normalized))
        if joined not in output_stream:
            continue
        # This older glued-word fallback is useful when extraction collapses
        # a short source sentence into one token. Keep the source-backed phrase
        # local so an unrelated title elsewhere on the page cannot trigger it.
        residuals = _untranslated_english_fragments(
            source_blocks[block_index], prose_output_for_source(block_index)
        )
        if residuals:
            excerpt = max(residuals, key=lambda item: (len(item.split()), len(item)))
            first_word = excerpt.split()[0].casefold()
            source_words = residual_words(source_blocks[block_index])
            word_offset = next(
                (index for index, word in enumerate(source_words) if word == first_word),
                position[1],
            )
            return max(len(excerpt.split()), 1), excerpt, block_index, word_offset

    for source_index, source_block in enumerate(source_blocks):
        source_windows = source_windows_by_block.get(source_index, {})
        source_residuals = residual_source_words_by_block.get(source_index, {})
        if not source_windows and not source_residuals:
            continue
        if source_residuals:
            residuals = set(
                _untranslated_english_fragments(source_block, prose_output_for_source(source_index))
            )
            for word, word_offset in source_residuals.items():
                if word in residuals:
                    return 1, word, source_index, word_offset
        output_windows = output_windows_for_source(source_index)
        for window, word_offset in source_windows.items():
            if window in output_windows:
                return minimum_words, " ".join(window), source_index, word_offset
    for block_index, block, word_count in phrase_source_blocks:
        if word_count < minimum_words:
            continue
        residuals = _untranslated_english_fragments(block, prose_output_for_source(block_index))
        if residuals:
            excerpt = max(residuals, key=lambda item: (len(item.split()), len(item)))
            source_words = residual_words(block)
            first_word = excerpt.split()[0].casefold()
            word_offset = next(
                (index for index, word in enumerate(source_words) if word == first_word),
                0,
            )
            return max(len(excerpt.split()), 1), excerpt, block_index, word_offset
    if candidate_scan_conflict:
        return 0, "", -1, -1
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
    # Probe the extracted text as-is and NFKC-normalized: a
    # compatibility ideograph in the text layer normalizes to a
    # different codepoint than the one search can find.
    runs = _HAN_RUN.findall(page_text) + _HAN_RUN.findall(
        unicodedata.normalize("NFKC", page_text)
    )
    if runs:
        if len(runs) <= 24:
            candidates = runs
        else:
            step = len(runs) / 24
            candidates = [runs[int(index * step)] for index in range(24)]
        # Extraction joins Han glyphs that layout keeps apart
        # (justified spacing, line breaks, figure labels), so a
        # trigram can be unsearchable on a page whose text layer
        # is fine -- a real 25-page paper failed whole-task
        # validation this way. Shorter probes still prove the
        # layer: a broken ToUnicode map finds no Han at all.
        return any(
            page.search_for(run[:length])
            for length in (3, 2, 1)
            for run in candidates
        )
    han = han_sequence(page_text)
    if len(han) < 3:
        return bool(han)
    if len(han) > 34:
        positions = sorted({round(index * (len(han) - 3) / 31) for index in range(32)})
    else:
        positions = list(range(len(han) - 2))
    return any(page.search_for(han[position : position + 3]) for position in positions)


def rule_collision_pages(document) -> list[int]:
    """Pages where a retained horizontal rule strikes through text.

    Rules (algorithm-box borders, table rules) keep their source
    geometry while translated paragraphs reflow inside their boxes;
    a paragraph whose first line carries a tall inline fraction can
    render a full line higher than its box top, and the box border
    then crosses the translated line (DDPM p4: the algorithm box's
    bottom rule at y=175.8 through a body line whose source top was
    y=187.2). No text or coverage check sees this -- every glyph is
    present and searchable -- so it is reported for review, never a
    gate: the translation is usable, one line is struck through.

    Precision over recall, calibrated on five real papers' outputs
    (DDPM, Adam, ResNet, DPO, SAC): a rule counts only when it is
    long (>= 80pt, so fraction bars never qualify), passes through
    the upper body of at least three spans totalling >= 60pt of
    width on the same rule, and sits at least 0.3 font sizes below
    each span's top and 0.35 sizes above its baseline. Table rules
    resting just under cell text, title rules just above a heading,
    and single tight table cells all stay below those margins; the
    one true collision in the sample crossed five spans over
    ~340pt. A short struck line can be missed; that is the price of
    not flagging every ruled table.
    """
    pages: list[int] = []
    for page_number, page in enumerate(document, start=1):
        rules = [
            drawing["rect"]
            for drawing in page.get_drawings()
            if drawing["rect"].width >= 80.0 and drawing["rect"].height <= 1.5
        ]
        if not rules:
            continue
        crossed: dict[int, list[float]] = {}
        for block in page.get_text("dict")["blocks"]:
            if block.get("type") != 0:
                continue
            for line in block["lines"]:
                for span in line["spans"]:
                    if not span["text"].strip():
                        continue
                    x0, y0, x1, _y1 = (float(value) for value in span["bbox"])
                    baseline = float(span["origin"][1])
                    size = float(span["size"])
                    for index, rule in enumerate(rules):
                        overlap = min(x1, rule.x1) - max(x0, rule.x0)
                        if overlap < 0.6 * (x1 - x0):
                            continue
                        if y0 + 0.3 * size < rule.y0 < baseline - 0.35 * size:
                            crossed.setdefault(index, []).append(x1 - x0)
        if any(len(widths) >= 3 and sum(widths) >= 60.0 for widths in crossed.values()):
            pages.append(page_number)
    return pages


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
