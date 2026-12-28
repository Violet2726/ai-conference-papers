"""Shared inspection inputs and aggregate counters across physical and merged rows."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from scisvc.classification.figures import FigureTextProvenance
from scisvc.classification.provenance import BibliographyProvenance
from scisvc.classification.surface import DocumentVocabulary
from scisvc.inspection.completeness import DocumentCoverage
from scisvc.inspection.rows import _tracker_error_category
from scisvc.inspection.tracking_index import RegionEvidence, UnitEvidence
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
    literal_texts: dict[int, list[str]] | None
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
    fallback_pages: set[int] = field(default_factory=set)
    preserved_source_fallbacks: int = 0
    total_fallback_count: int = 0
    fallback_reason_counts: Counter[str] = field(default_factory=Counter)
    warning_count: int = 0
    translatable_pages: list[int] = field(default_factory=list)
    any_row_needs_translation: bool = False
    coverage: DocumentCoverage = field(default_factory=DocumentCoverage)
    claim_direction_pages: set[int] = field(default_factory=set)
    translated_han_by_page: list[str] = field(default_factory=list)
    preserved_document_label_count: int = 0
    retained_source_rows: dict[str, int] = field(default_factory=dict)
    numeric_checks_deferred_to_final_pdf: int = 0
    fragment_integrity_deferred_to_unit: int = 0
    completeness_deferred_to_unit: int = 0
    cross_page_duplicate_outputs_reused: int = 0
    absolute_page: int = 0

    @property
    def required_rows(self) -> int:
        return self.coverage.required.total()

    def record_trackers(
        self, trackers: list[dict], preserved_source: bool, page: int | None
    ) -> None:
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
                if page is not None:
                    self.fallback_pages.add(page)
                message = str(tracker.get("error_message") or "").casefold()
                self.fallback_reason_counts[
                    _tracker_error_category(message) if message else "unspecified"
                ] += 1
