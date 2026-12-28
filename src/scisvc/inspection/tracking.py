"""Reconcile engine tracking files with the text visible in each requested PDF."""

from __future__ import annotations

import json
import re
from pathlib import Path

from scisvc.classification.figures import FigureTextProvenance
from scisvc.classification.provenance import (
    BibliographyProvenance,
)
from scisvc.classification.surface import (
    DocumentVocabulary,
)
from scisvc.inspection.fidelity import (
    _han_bigram_coverage,
    han_sequence,
)
from scisvc.inspection.rows import (
    _literal_style_tag_count,
)
from scisvc.inspection.tracking_index import UnitEvidence, index_regions
from scisvc.inspection.tracking_rows import inspect_row
from scisvc.inspection.tracking_state import InspectionContext, RowCounts, Verdict


def inspect_translation_tracking(
    work_dir: Path,
    *,
    required: bool,
    expected_pages: int | None = None,
    final_translation_pages: dict[str, list[str]] | None = None,
    document_labels: set[str] | None = None,
    source_pages: list[str] | None = None,
    retained_texts: dict[int, list[tuple[str, ...]]] | None = None,
    literal_texts: dict[int, list[str]] | None = None,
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
                return {}, ["translation_tracking_invalid"], "TRANSLATION_TRACKING_INVALID"
            paragraphs = [
                paragraph for paragraph in group["paragraph"] if isinstance(paragraph, dict)
            ]
            page_translation_groups.append((page_number, paragraphs))

    regions = index_regions(
        page_translation_groups, keyword_rows, bibliography_initial_inside, bibliography_provenance
    )
    units = UnitEvidence(translations, document_vocabulary)
    ctx = InspectionContext(
        regions,
        units,
        page_translation_groups,
        document_labels,
        document_vocabulary,
        bibliography_provenance,
        figure_provenance,
        figure_source_page_offset,
        source_pages,
        final_translation_pages,
        retained_texts,
        literal_texts,
        tracked_pages,
        expected_pages,
    )
    counts = RowCounts()
    for translation_index, translation in enumerate(translations):
        for section in ("cross_page", "cross_column", "page"):
            groups = translation.get(section, [])
            if not isinstance(groups, list):
                return {}, ["translation_tracking_invalid"], "TRANSLATION_TRACKING_INVALID"
            for group in groups:
                if not isinstance(group, dict) or not isinstance(group.get("paragraph"), list):
                    return {}, ["translation_tracking_invalid"], "TRANSLATION_TRACKING_INVALID"
                if section == "page":
                    counts.absolute_page += 1

                required_before = counts.required_rows
                page_translated_han = []
                for paragraph_index, paragraph in enumerate(group["paragraph"]):
                    verdict = inspect_row(
                        ctx,
                        counts,
                        translation_index,
                        section,
                        paragraph_index,
                        paragraph,
                        page_translated_han,
                    )
                    if verdict is not None:
                        return verdict
                if section == "page":
                    counts.translated_han_by_page.append("".join(page_translated_han))
                    if counts.required_rows > required_before:
                        counts.translatable_pages.append(counts.absolute_page)
    return reconcile_pages(ctx, counts)


def reconcile_pages(ctx: InspectionContext, counts: RowCounts) -> Verdict:
    if counts.placeholder_errors:
        return (
            {
                "placeholder_errors": counts.placeholder_errors,
                "placeholder_fragment_rows": counts.placeholder_fragment_rows,
                "translator_errors": counts.translator_errors,
                "tracked_pages": ctx.tracked_pages,
            },
            [],
            "PROTECTED_CONTENT_MISMATCH",
        )

    evidence = counts.coverage
    if evidence.first_issue and not ctx.final_translation_pages:
        return evidence.first_issue, ["translation_coverage_failed"], "TRANSLATION_COVERAGE_FAILED"

    final_pdf_translation_coverage = {}
    if ctx.final_translation_pages is not None:
        for kind, pages in ctx.final_translation_pages.items():
            if len(pages) != ctx.tracked_pages:
                return (
                    {
                        "tracked_pages": ctx.tracked_pages,
                        "final_pdf_pages": len(pages),
                        "expected_pages": ctx.expected_pages,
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
                    _literal_style_tag_count(ctx.source_pages[page_index])
                    if ctx.source_pages is not None and page_index < len(ctx.source_pages)
                    else 0
                )
                excess = _literal_style_tag_count(page_text) - source_count
                if excess > 0:
                    leak_pages.append(page_index + 1)
                    leak_count += excess
            if leak_pages:
                return (
                    {
                        "tracked_pages": ctx.tracked_pages,
                        "expected_pages": ctx.expected_pages,
                        "final_pdf_kind": kind,
                        "style_tag_leak_pages": leak_pages,
                        "style_tag_leak_count": leak_count,
                    },
                    ["style_tag_leak"],
                    "OUTPUT_INVALID",
                )
            page_coverage = []
            missing = set()
            for page_number in counts.translatable_pages:
                expected_han = counts.translated_han_by_page[page_number - 1]
                actual_han = han_sequence(pages[page_number - 1])
                coverage = _han_bigram_coverage(expected_han, actual_han)
                page_coverage.append(
                    {"page": page_number, "han_bigram_coverage": round(coverage, 4)}
                )
                if expected_han and coverage < 0.8:
                    missing.add(page_number)
            evidence.output_pages.update(missing)
            final_pdf_translation_coverage[kind] = page_coverage
            if evidence.first_issue or missing:
                if not evidence.confirmed_majority(page_coverage):
                    if evidence.first_issue:
                        return (
                            evidence.first_issue,
                            ["translation_coverage_failed"],
                            "TRANSLATION_COVERAGE_FAILED",
                        )
                    return (
                        {
                            "tracked_pages": ctx.tracked_pages,
                            "final_pdf_kind": kind,
                            "failed_page": min(missing),
                        },
                        ["translation_final_pdf_content_incomplete"],
                        "OUTPUT_TRANSLATION_MISSING",
                    )

    flags = []
    if not counts.any_row_needs_translation:
        # Every row stood on retention evidence (references, code,
        # non-prose): the selection legitimately contains nothing to
        # translate. Report that instead of failing for absent Han.
        flags.append("no_translatable_content")
    if counts.fallback_count:
        flags.append("upstream_fallback_used")
    return (
        {
            "translator_errors": counts.translator_errors,
            "translator_error_categories": sorted(counts.error_categories),
            "translator_error_counts": dict(sorted(counts.error_counts.items())),
            "placeholder_errors": counts.placeholder_errors,
            "placeholder_fragment_rows": counts.placeholder_fragment_rows,
            "upstream_fallbacks": counts.total_fallback_count,
            "preserved_source_fallbacks": counts.preserved_source_fallbacks,
            "preserved_document_label_paragraphs": counts.preserved_document_label_count,
            "retained_source_rows": dict(sorted(counts.retained_source_rows.items())),
            "required_rows": counts.required_rows,
            "verified_rows": evidence.verified,
            "uncertain_pages": sorted(
                evidence.locations["possible_untranslated"] | evidence.output_pages
            ),
            "unlocated_warning": "possible_untranslated" in evidence.unlocated,
            "unlocated_reasons": sorted(evidence.unlocated),
            "identifier_fidelity_pages": sorted(evidence.locations["identifier_fidelity"]),
            "claim_direction_pages": sorted(
                counts.claim_direction_pages | evidence.locations["claim_direction"]
            ),
            "bibliography_region_rows": ctx.regions.count,
            "reference_evidence_outside_bibliography_region": (
                counts.reference_evidence_outside_region
            ),
            "translated_paragraph_fallbacks": counts.fallback_count,
            "translated_fallback_pages": sorted(counts.fallback_pages),
            "upstream_fallback_reason_counts": dict(sorted(counts.fallback_reason_counts.items())),
            "translation_warnings": counts.warning_count,
            "tracking_numeric_checks_deferred_to_final_pdf": (
                counts.numeric_checks_deferred_to_final_pdf
            ),
            "tracking_fragment_integrity_deferred_to_unit": (
                counts.fragment_integrity_deferred_to_unit
            ),
            "tracking_completeness_deferred_to_unit": counts.completeness_deferred_to_unit,
            "cross_page_duplicate_outputs_reused": counts.cross_page_duplicate_outputs_reused,
            "tracked_pages": ctx.tracked_pages,
            "expected_pages": ctx.expected_pages,
            "translatable_pages": counts.translatable_pages,
            "translated_han_characters_by_page": [
                len(text) for text in counts.translated_han_by_page
            ],
            "final_pdf_translation_coverage": final_pdf_translation_coverage,
        },
        flags,
        None,
    )
