"""Validate a tracked row, retaining only justified evidence and bounded failure details."""

from __future__ import annotations

import re

from scisvc.classification.decision import classify_row
from scisvc.classification.figures import figure_retention_applies
from scisvc.classification.provenance import (
    bibliography_row_key,
)
from scisvc.classification.rows import (
    preserve_document_label,
    terminal_formula_prose_source,
)
from scisvc.classification.surface import (
    KEYWORD_LIST_LABEL,
    TITLE_LABELS,
)
from scisvc.errors import ServiceError
from scisvc.inspection.completeness import review_reason
from scisvc.inspection.fidelity import (
    _duplicate_page_translation,
)
from scisvc.inspection.quantities import final_pdf_preserves_numbers
from scisvc.inspection.rows import (
    SequencePart,
    _restore_babeldoc_placeholders,
    _restored_validation_source,
    _tracking_layout,
    visible_literal,
)
from scisvc.inspection.tracking_state import InspectionContext, RowCounts, Verdict
from scisvc.literals import literal_source_values, serialized_input
from scisvc.paragraph_validation import validate_paragraph
from scisvc.quality.claims import claim_findings, reversed_condition
from scisvc.quality.language import incomplete_clause
from scisvc.quality.measurements import added_interval
from scisvc.text_normalization import without_engine_apparatus


def inspect_row(
    ctx: InspectionContext,
    counts: RowCounts,
    translation_index: int,
    section: str,
    paragraph_index: int,
    paragraph: dict,
    page: int | None,
    sequence_parts: list[SequencePart],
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
    formula_interval = False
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
            readings = {
                item["placeholder"]: item["formula_chars"]
                for item in formula_placeholders
                if isinstance(item.get("formula_chars"), str)
            }
            if len(readings) == len(formula_placeholders):
                formula_interval = added_interval(structured_source, output, readings)
    duplicate = False
    if page is None:
        page, duplicate = counts.coverage.locate(source)
    if (
        page is not None
        and duplicate
        and not checked_output.strip()
        and ctx.final_translation_pages
    ):
        page_translation = _duplicate_page_translation(
            source,
            ctx.page_translation_groups[page - 1],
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
    if duplicate:
        page = None
    # Merged units renumber formula slots. Compare the prose on each side
    # without slots, preserving both the extracted and vocabulary-restored
    # form of a retained row. Marker integrity is checked at unit scope.
    unrestored_validation_source = without_engine_apparatus(validation_source)
    restored_validation_source = _restored_validation_source(
        validation_source, ctx.document_vocabulary
    )
    # Literal templates require the original style and slot boundaries.
    literal_values = literal_source_values(restored_validation_source)
    if page is not None and ctx.literal_texts is not None and (literal_values or sequence_parts):
        printed = ctx.literal_texts.setdefault(page, [])
        for value in literal_values:
            visible = visible_literal(paragraph, value)
            printed.append(visible if serialized_input(visible) else value)
        printed.extend(part.whole for part in sequence_parts if part.whole is not None)
    literal_values.extend(part.source for part in sequence_parts)
    validation_source = without_engine_apparatus(restored_validation_source)
    validation_output = without_engine_apparatus(validation_output)
    # Retained rows may match the extraction or the structured engine input.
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
        # A merged reference may have no physical row to inherit this region from.
        in_bibliography = True
    # Figure-interior retention rests on detector
    # geometry registered during layout, not on the
    # text shape classification routing also reads:
    # the gate exempts exactly the rows whose every
    # occurrence on their page is a figure line --
    # the same page-scoped proof routing used, with
    # the tracking record supplying the page -- and
    # counts them under their own evidence so the
    # retained volume stays auditable.
    figure_page = ctx.figure_source_page_offset + page - 1 if page is not None else None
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
    elif page is not None and ctx.regions.count and not in_bibliography and evidence == "reference":
        # Reference-shaped retention outside the
        # bibliography region is where a misread
        # prose row would hide; count it so the
        # classification stays auditable instead of
        # silently self-certifying.
        counts.reference_evidence_outside_region += 1
    english_retention_allowed = (
        preserved_document_label or in_bibliography or in_figure or classification.allows_unchanged
    )
    if (
        page is not None
        and unchanged
        and english_retention_allowed
        and ctx.retained_texts is not None
    ):
        variants = [source]
        if isinstance(structured_source, str) and structured_source != source:
            variants.append(structured_source)
        ctx.retained_texts.setdefault(page, []).append(tuple(variants))
    preserved_source = english_retention_allowed and unchanged
    if preserved_document_label:
        counts.preserved_document_label_count += 1
    if page is not None and unchanged and evidence and english_retention_allowed:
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
        # These findings concern meaning. They do not remove a covered
        # row or consume part of the allowance for missing source material.
        for code in claim_findings(validation_source, validation_output):
            if page is None:
                counts.coverage.unlocated.add(code)
            else:
                counts.coverage.locations[code].add(page)
        if page is not None:
            counts.coverage.record(page, source, checked_output)
            if (
                isinstance(structured_source, str)
                and isinstance(output, str)
                and (structured_source, output) in counts.coverage.terminology_rows
            ):
                counts.coverage.locations["terminology"].add(page)
            # Slots are still addressable in the engine row. Flattening it
            # before comparing conditional roles would erase both variables.
            if formula_interval or (
                isinstance(structured_source, str)
                and isinstance(output, str)
                and reversed_condition(structured_source, output)
            ):
                counts.coverage.locations["claim_direction"].add(page)
    if (
        page is not None
        and not unchanged
        and incomplete_clause(validation_source, validation_output)
    ):
        counts.incomplete_clause_pages.add(page)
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
            # A short slice can belong to a complete merged translation.
            han_shortfall = (
                error.code == "MODEL_OUTPUT_INCOMPLETE"
                and isinstance(error.details, dict)
                and "required_han_characters" in error.details
            )
            # Only untouched rows may match the unreconstructed input.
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
                and final_pdf_preserves_numbers(
                    source, ctx.source_pages, ctx.final_translation_pages
                )
            ):
                counts.numeric_checks_deferred_to_final_pdf += 1
            else:
                counts.warning_count += 1
                counts.error_categories.add(error.code.casefold())
                issue = {
                    "translation_errors": counts.warning_count,
                    "translation_error_categories": sorted(counts.error_categories),
                    "failed_section": section,
                    "failed_page": page,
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
                }
                reason = review_reason(error.code, error.details, needs_translation)
                if reason is None:
                    return issue, ["translation_coverage_failed"], "TRANSLATION_COVERAGE_FAILED"
                counts.coverage.flag(
                    page,
                    source,
                    issue,
                    reason,
                    needs_translation,
                )

    counts.record_trackers(trackers, preserved_source, page)
    return None
