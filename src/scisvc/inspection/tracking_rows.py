"""Validate a tracked row, retaining only justified evidence and bounded failure details."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from scisvc.classification.decision import classify_row
from scisvc.classification.figures import FigureTextProvenance, figure_retention_applies
from scisvc.classification.provenance import (
    BibliographyProvenance,
    bibliography_row_key,
)
from scisvc.classification.rows import (
    preserve_document_label,
    terminal_formula_prose_source,
)
from scisvc.classification.surface import (
    KEYWORD_LIST_LABEL,
    TITLE_LABELS,
    DocumentVocabulary,
)
from scisvc.errors import ServiceError
from scisvc.inspection.fidelity import (
    _duplicate_page_translation,
    han_sequence,
)
from scisvc.inspection.rows import (
    _final_pdf_preserves_source_numbers,
    _restore_babeldoc_placeholders,
    _restored_validation_source,
    _tracker_error_category,
    _tracking_layout,
)
from scisvc.inspection.tracking_index import RegionEvidence, UnitEvidence
from scisvc.literals import literal_quoted_values
from scisvc.paragraph_validation import validate_paragraph
from scisvc.quality.claims import needs_claim_review
from scisvc.text_normalization import without_engine_apparatus
from scisvc.text_shape import MARKER_PATTERN

type Verdict = tuple[dict[str, object], list[str], str | None]


@dataclass(slots=True)
class InspectionContext:
    regions: RegionEvidence
    units: UnitEvidence
    page_translation_groups: list[tuple[int, list[dict]]]
    document_labels: set[str]
    document_vocabulary: DocumentVocabulary | None
    bibliography_provenance: BibliographyProvenance | None
    figure_provenance: FigureTextProvenance | None
    figure_source_page_offset: int
    source_pages: list[str] | None
    final_translation_pages: dict[str, list[str]] | None
    retained_texts: dict[int, list[tuple[str, ...]]] | None
    tracked_pages: int
    expected_pages: int | None


@dataclass(slots=True)
class RowCounts:
    reference_evidence_outside_region: int = 0
    translator_errors: int = 0
    error_categories: set[str] = field(default_factory=set)
    error_counts: Counter[str] = field(default_factory=Counter)
    placeholder_errors: int = 0
    placeholder_fragment_rows: int = 0
    fallback_count: int = 0
    preserved_source_fallbacks: int = 0
    total_fallback_count: int = 0
    fallback_reason_counts: Counter[str] = field(default_factory=Counter)
    warning_count: int = 0
    translatable_pages: list[int] = field(default_factory=list)
    any_row_needs_translation: bool = False
    required_rows: int = 0
    claim_direction_pages: set[int] = field(default_factory=set)
    translated_han_by_page: list[str] = field(default_factory=list)
    preserved_document_label_count: int = 0
    retained_source_rows: dict[str, int] = field(default_factory=dict)
    numeric_checks_deferred_to_final_pdf: int = 0
    fragment_integrity_deferred_to_unit: int = 0
    completeness_deferred_to_unit: int = 0
    cross_page_duplicate_outputs_reused: int = 0
    absolute_page: int = 0

    def record_trackers(self, trackers: list[dict], preserved_source: bool) -> None:
        for tracker in trackers:
            if tracker.get("has_error") or tracker.get("error_message"):
                message = str(tracker.get("error_message") or "").casefold()
                category = _tracker_error_category(message)
                if not (preserved_source and category == "source_echo_or_low_edit_distance"):
                    self.translator_errors += 1
                    self.error_categories.add(category)
                    self.error_counts[category] += 1
            if (
                tracker.get("input")
                and MARKER_PATTERN.search(str(tracker.get("input")))
                and tracker.get("placeholder_full_match") is False
            ):
                self.placeholder_errors += 1
            if tracker.get("fallback_to_translate"):
                self.total_fallback_count += 1
                if preserved_source:
                    self.preserved_source_fallbacks += 1
                    continue
                self.fallback_count += 1
                message = str(tracker.get("error_message") or "").casefold()
                self.fallback_reason_counts[
                    _tracker_error_category(message) if message else "unspecified"
                ] += 1


def inspect_row(
    ctx: InspectionContext,
    counts: RowCounts,
    translation_index: int,
    section: str,
    paragraph_index: int,
    paragraph: dict,
    page_translated_han: list[str],
) -> Verdict | None:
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
            counts.placeholder_fragment_rows += 1
    trackers = paragraph.get("llm_translate_trackers") or []
    if not isinstance(trackers, list) or any(not isinstance(tracker, dict) for tracker in trackers):
        return {}, ["translation_tracking_invalid"], "TRANSLATION_TRACKING_INVALID"
    label, forced_title_fragment = ctx.regions.layout.get(id(paragraph)) or _tracking_layout(
        paragraph, trackers
    )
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
    if section == "cross_page" and not checked_output.strip() and ctx.final_translation_pages:
        page_translation = _duplicate_page_translation(
            source,
            ctx.page_translation_groups,
            ctx.final_translation_pages,
            label,
            ctx.document_vocabulary,
        )
        if page_translation:
            checked_output = page_translation
            validation_source = source
            validation_output = checked_output
            minimum_han_source = terminal_formula_prose_source(source)
            counts.cross_page_duplicate_outputs_reused += 1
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
    unrestored_validation_source = without_engine_apparatus(validation_source)
    restored_validation_source = _restored_validation_source(
        validation_source, ctx.document_vocabulary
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
    literal_values = literal_quoted_values(restored_validation_source)
    validation_source = without_engine_apparatus(restored_validation_source)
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
        preserve_document_label(source, label, ctx.document_labels) and unchanged
    )
    classification = classify_row(source, label)
    evidence = classification.evidence
    in_bibliography = (
        ctx.regions.inside.get(id(paragraph), False)
        if section == "page"
        else ctx.regions.contains(source)
    )
    if (
        not in_bibliography
        and ctx.bibliography_provenance
        and label != KEYWORD_LIST_LABEL
        and label not in TITLE_LABELS
        and not label.endswith("_caption")
        and bibliography_row_key(source) in ctx.bibliography_provenance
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
        ctx.figure_source_page_offset + counts.absolute_page - 1 if section == "page" else None
    )
    in_figure = figure_retention_applies(source, label, ctx.figure_provenance, figure_page) or (
        isinstance(structured_source, str)
        and structured_source != source
        and figure_retention_applies(
            structured_source,
            label,
            ctx.figure_provenance,
            figure_page,
        )
    )
    if in_figure and not in_bibliography:
        evidence = "figure_region"
    elif in_bibliography and evidence is None:
        evidence = "reference_region"
    elif (
        section == "page" and ctx.regions.count and not in_bibliography and evidence == "reference"
    ):
        # Reference-shaped retention outside the
        # bibliography region is where a misread
        # prose row would hide; count it so the
        # classification stays auditable instead of
        # silently self-certifying.
        counts.reference_evidence_outside_region += 1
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
        and ctx.retained_texts is not None
    ):
        variants = [source]
        if isinstance(structured_source, str) and structured_source != source:
            variants.append(structured_source)
        ctx.retained_texts.setdefault(counts.absolute_page, []).append(tuple(variants))
    preserved_source = english_retention_allowed and unchanged
    if preserved_document_label:
        counts.preserved_document_label_count += 1
    if section == "page" and unchanged and evidence and english_retention_allowed:
        counts.retained_source_rows[evidence] = counts.retained_source_rows.get(evidence, 0) + 1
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
                    unchanged and evidence is None and len(re.findall(r"[A-Za-z]{2,}", source)) >= 3
                )
            )
        )
    )
    integrity_check = needs_translation or (bool(checked_output.strip()) and not unchanged)
    if needs_translation:
        counts.any_row_needs_translation = True
        if section == "page":
            counts.required_rows += 1
            if needs_claim_review(validation_source, validation_output):
                counts.claim_direction_pages.add(counts.absolute_page)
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
                and unrestored_validation_source != validation_source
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
                and ctx.units.integrity((translation_index, section, unit_id))
            ):
                counts.fragment_integrity_deferred_to_unit += 1
            elif (
                han_shortfall
                and isinstance(unit_id, int)
                and ctx.units.complete((translation_index, section, unit_id), label)
            ):
                counts.completeness_deferred_to_unit += 1
            elif (
                section == "cross_page"
                and numeric_mismatch
                and _final_pdf_preserves_source_numbers(
                    source, ctx.source_pages, ctx.final_translation_pages
                )
            ):
                counts.numeric_checks_deferred_to_final_pdf += 1
            else:
                counts.warning_count += 1
                counts.error_categories.add(error.code.casefold())
                return (
                    {
                        "translation_errors": counts.warning_count,
                        "translation_error_categories": sorted(counts.error_categories),
                        "failed_section": section,
                        "failed_page": counts.absolute_page if section == "page" else None,
                        "failed_paragraph_index": paragraph_index,
                        "failed_paragraph_group_id": paragraph.get("multi_paragraph_id"),
                        "failed_layout_label": label or "unknown",
                        "failed_error_code": error.code,
                        "failed_details": error.details,
                        "failed_source_characters": len(source),
                        "failed_output_characters": len(checked_output),
                        "cross_page_duplicate_outputs_reused": (
                            counts.cross_page_duplicate_outputs_reused
                        ),
                        "tracked_pages": ctx.tracked_pages,
                        "expected_pages": ctx.expected_pages,
                    },
                    ["translation_coverage_failed"],
                    "TRANSLATION_COVERAGE_FAILED",
                )

    counts.record_trackers(trackers, preserved_source)
    return None
