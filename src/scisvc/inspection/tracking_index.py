"""Index bibliography boundaries and multi-row translation units before inspecting outputs."""

from __future__ import annotations

from dataclasses import dataclass

from scisvc.classification.annotations import keyword_row_key
from scisvc.classification.bibliography import (
    bibliography_region,
)
from scisvc.classification.provenance import (
    BibliographyProvenance,
    _seam_span_matches,
    bibliography_row_key,
)
from scisvc.classification.surface import (
    KEYWORD_LIST_LABEL,
    DocumentVocabulary,
)
from scisvc.errors import ServiceError
from scisvc.inspection.rows import (
    _restored_validation_source,
    _tracking_layout,
    _translation_source_key,
)
from scisvc.literals import literal_source_values
from scisvc.paragraph_validation import validate_paragraph
from scisvc.quality.rich_text import visible_prose


@dataclass(slots=True)
class RegionEvidence:
    layout: dict[int, tuple[str, bool]]
    inside: dict[int, bool]
    count: int
    bibliography: str
    outside: str

    def contains(self, source: str) -> bool:
        source_key = _translation_source_key(source)
        if not source_key or source_key in self.outside:
            return False
        if source_key in self.bibliography:
            return True
        # The page rows splicing the page number (or running
        # head) between the two halves of a cross-page copy is
        # the same seam the provenance proof tolerates; the
        # copy itself carries no furniture. Full coverage modulo
        # that one short gap, and the outside veto above, keep
        # a prose copy from inheriting the region this way.
        return len(source_key) >= 24 and bool(_seam_span_matches(source_key, self.bibliography, 80))


def index_regions(
    page_translation_groups: list[tuple[int, list[dict]]],
    keyword_rows: set[str],
    bibliography_initial_inside: bool,
    provenance: BibliographyProvenance | None,
) -> RegionEvidence:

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
    # The engine can omit a heading or report it in a cross-page group
    # only. A tracked row proven to occur exclusively in the body cannot
    # inherit a preceding reference section through that gap.
    membership = bibliography_region(page_rows, initial_inside=bibliography_initial_inside)
    bibliography_by_paragraph = {
        pid: inside
        and not (provenance and provenance.proves_body_row(bibliography_row_key(source)))
        for pid, (source, _), inside in zip(page_paragraph_ids, page_rows, membership, strict=True)
    }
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

    return RegionEvidence(
        page_layout,
        bibliography_by_paragraph,
        bibliography_region_rows,
        bibliography_text,
        outside_text,
    )


class UnitEvidence:
    """Check split rows as a single translation only with a shared engine unit ID."""

    def __init__(self, translations: list[dict], document_vocabulary: DocumentVocabulary | None):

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
        unit_texts: dict[tuple[int, str, int], list[tuple[str, str, str, list[str]]]] = {}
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
                                visible_prose(restored_unit_source),
                                visible_prose(unit_source),
                                visible_prose(
                                    unit_output if isinstance(unit_output, str) else "",
                                ),
                                # Judged before the apparatus strip above
                                # deletes the slot/style evidence, exactly
                                # as the row gate below judges its row.
                                literal_source_values(restored_unit_source),
                            )
                        )

        self._parts = unit_texts
        self._integrity: dict[tuple[int, str, int], bool] = {}
        self._completeness: dict[tuple[tuple[int, str, int], str], bool] = {}

    def integrity(self, key: tuple[int, str, int]) -> bool:
        if key not in self._integrity:
            parts = self._parts.get(key, [])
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
            self._integrity[key] = preserved
        return self._integrity[key]

    def complete(self, key: tuple[int, str, int], layout_label: str) -> bool:
        cache_key = (key, layout_label)
        if cache_key not in self._completeness:
            parts = self._parts.get(key, [])
            preserved = False
            if len(parts) > 1:
                try:
                    validate_paragraph(
                        "\n".join(part[0] for part in parts),
                        "\n".join(part[2] for part in parts),
                        layout_label=layout_label,
                        required=True,
                        literal_values=[value for part in parts for value in part[3]],
                    )
                    preserved = True
                except ServiceError:
                    preserved = False
            self._completeness[cache_key] = preserved
        return self._completeness[cache_key]
