"""Plan bibliography retention, cached rows, duplicate work and continuation groups."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from scisvc.classification.annotations import (
    _has_inline_annotation,
    inline_annotation_parts,
)
from scisvc.classification.decision import classify_row
from scisvc.classification.rows import (
    layout_label,
    preserve_document_label,
    title_fragment_context,
)
from scisvc.classification.surface import (
    KEYWORD_LIST_LABEL,
    join_continuation_slices,
    plain_text,
)
from scisvc.text_shape import MARKER_PATTERN
from scisvc.translation.contents import _translated_fixed_label
from scisvc.translation.continuations import (
    _continuation_separator,
    _continuation_shape,
)
from scisvc.translation.references import is_reference_row, reference_ids
from scisvc.translation.roles import formula_values, readings

if TYPE_CHECKING:
    from scisvc.translation.translator import BoundedOpenAITranslator
from dataclasses import dataclass


@dataclass(slots=True)
class BatchPlan:
    """Each source ID has one route. Only model_rows will be sent in the paragraph request."""

    title_contexts: list[dict]
    marker_maps: dict[int, dict[str, str]]
    protected_inputs: dict[int, str]
    exact_preserved_rows: set[int]
    cached_translations: dict[int, str]
    duplicate_of: dict[int, int]
    inline_annotation_row_ids: set[int]
    continuation_groups: list[list[dict]]
    model_rows: list[dict]


def group_continuations(
    session: BoundedOpenAITranslator,
    source_rows: list[dict],
    model_rows: list[dict],
    duplicate_of: dict[int, int],
    inline_annotation_row_ids: set[int],
) -> list[list[dict]]:
    # Adjacent continuation slices merge into one semantic
    # paragraph unit (see _translate_continuation_group).
    # Every slice must be an ordinary model row -- plain,
    # fallback, or abandon labelled, none preserved, cached,
    # deduplicated, an inline annotation, or a title
    # fragment, all of which routing above already decided.
    # The first slice anchors the group as required prose;
    # later slices may alone read as layout residue (a
    # footnote's value list, its ", respectively." tail)
    # when each seam continues the sentence and the join
    # itself reads as required prose, so the merged
    # validation can never take the optional-row path and
    # retain the group untranslated. Ordinary neighbours
    # (the first ends a sentence, the second opens a new
    # one) never merge.
    continuation_groups: list[list[dict]] = []
    model_row_ids = {row["id"] for row in model_rows}
    representative_ids = set(duplicate_of.values())

    def _group_slice(row) -> bool:
        return (
            row["id"] in model_row_ids
            and row["id"] not in representative_ids
            and row["id"] not in inline_annotation_row_ids
            and layout_label(row) in {"plain text", "fallback_line", "abandon"}
        )

    def _word_count(row) -> int:
        return len(re.findall(r"[A-Za-z]{2,}", plain_text(row["input"])))

    row_index = 0
    while row_index + 1 < len(source_rows):
        first = source_rows[row_index]
        # Paragraph slices are line-scale chunks; short
        # adjacent labels ("Rule-based questions" /
        # "general questions") share the shape but are
        # separate entities, not one sentence. The anchor
        # carries at least four words and the group at
        # least seven, the old pair floor, however many
        # slices the layout cut the paragraph into.
        if not (
            _group_slice(first)
            and classify_row(first["input"], layout_label(first)).should_translate
            and _word_count(first) >= 4
        ):
            row_index += 1
            continue
        group = [first]
        while row_index + len(group) < len(source_rows):
            following = source_rows[row_index + len(group)]
            if not _group_slice(following) or not _continuation_shape(
                group[-1]["input"], following["input"], session.display_breaks
            ):
                break
            group.append(following)
        # The longest qualifying prefix wins; a tail slice
        # that breaks the joined reading must not cost the
        # slices before it their merge.
        merged = False
        for end in range(len(group), 1, -1):
            candidate = group[:end]
            if sum(_word_count(row) for row in candidate) < 7:
                continue
            joined = candidate[0]["input"]
            for previous, row in zip(candidate, candidate[1:], strict=False):
                joined = join_continuation_slices(
                    joined,
                    row["input"],
                    _continuation_separator(
                        previous["input"],
                        row["input"],
                        layout_label(previous),
                        layout_label(row),
                    ),
                    getattr(session, "document_vocabulary", None),
                )
            joined_classification = classify_row(joined, "plain text")
            if joined_classification.should_translate and not joined_classification.preserve:
                continuation_groups.append(candidate)
                row_index += end
                merged = True
                break
        if not merged:
            row_index += 1

    return continuation_groups


def plan_batch(session: BoundedOpenAITranslator, source_rows: list[dict]) -> BatchPlan:
    title_contexts, _ = title_fragment_context(source_rows)
    model_rows: list[dict] = []
    marker_maps: dict[int, dict[str, str]] = {}
    next_slot = 1

    def protect_row(text: str, formulas: dict[str, str]) -> tuple[str, dict[str, str]]:
        nonlocal next_slot
        protected, tokens = session._protect_engine_input(text, start=next_slot, formulas=formulas)
        next_slot += len(tokens)
        return protected, tokens

    protected_inputs: dict[int, str] = {}
    exact_preserved_rows: set[int] = set()
    cached_translations: dict[int, str] = {}
    # Duplicate rows within one batch (repeated table cells,
    # a running header the detector labelled two ways) are
    # sent once; every duplicate id reuses the validated
    # translation of its representative, revalidated under
    # the duplicate's own label when the labels differ.
    duplicate_of: dict[int, int] = {}
    representative_by_source: dict[str, int] = {}
    inline_annotation_row_ids: set[int] = set()
    title_row_ids = {
        row_id for context in title_contexts for row_id in context["ids_in_reading_order"]
    }

    in_references = reference_ids(session, source_rows)
    batch_pages = (
        session.figure_rows.identify_pages([row["input"] for row in source_rows])
        if getattr(session, "figure_rows", None)
        else frozenset()
    )
    for row_index, source_row in enumerate(source_rows):
        row_id = source_row["id"]
        source = source_row["input"]
        label = layout_label(source_row)
        if session._is_keyword_row(source):
            label = KEYWORD_LIST_LABEL
            source_row["layout_label"] = label
        if label and len(session._batch_row_labels) < 20000:
            session._batch_row_labels[source] = label
        if batch_pages and len(session._batch_row_pages) < 20000:
            session._batch_row_pages[source] = batch_pages
        context = session._preceding_fragment_context(source_rows, row_index)
        if context and len(session._batch_row_preceding_context) < 20000:
            session._batch_row_preceding_context.setdefault((source, label), context)
        fixed_label = _translated_fixed_label(source, label)
        if fixed_label is not None:
            cached_translations[row_id] = fixed_label
            continue
        if is_reference_row(session, source, label):
            exact_preserved_rows.add(row_id)
            continue
        if session._is_figure_row(source, label, batch_pages):
            exact_preserved_rows.add(row_id)
            continue
        if preserve_document_label(source, label, session.document_labels):
            exact_preserved_rows.add(row_id)
            continue
        if row_id in in_references:
            exact_preserved_rows.add(row_id)
            continue
        if row_id in title_row_ids:
            protected_inputs[row_id], marker_maps[row_id] = protect_row(
                source, formula_values(source_row)
            )
            continue
        if classify_row(source, label).preserve:
            exact_preserved_rows.add(row_id)
            continue
        cached = session.translations.lookup(source, label)
        if cached is not None:
            cached_translations[row_id] = cached
            continue
        if source in representative_by_source:
            duplicate_of[row_id] = representative_by_source[source]
            continue
        if _has_inline_annotation(source):
            inline_annotation_row_ids.add(row_id)
            source = inline_annotation_parts(source)[2]
        formulas = formula_values(source_row)
        protected, markers = protect_row(source, formulas)
        if (
            row_id not in inline_annotation_row_ids
            and "://" in source
            and not MARKER_PATTERN.sub("", protected).strip()
        ):
            # An unchanged row can be requested again without its glyph
            # readings. Keep the exact address under the same layout label.
            session.translations.remember(source, label, source)
            exact_preserved_rows.add(row_id)
            continue
        representative_by_source[source_row["input"]] = row_id
        protected_inputs[row_id] = protected
        marker_maps[row_id] = markers
        row = dict(source_row)
        row["input"] = protected
        row.pop("formula_placeholders_hint", None)
        if formulas and (context := readings(markers, formulas)):
            row["notation"] = context
        model_rows.append(row)

    continuation_groups = group_continuations(
        session, source_rows, model_rows, duplicate_of, inline_annotation_row_ids
    )
    if continuation_groups:
        paired_ids = {row["id"] for group in continuation_groups for row in group}
        model_rows = [row for row in model_rows if row["id"] not in paired_ids]

    return BatchPlan(
        title_contexts,
        marker_maps,
        protected_inputs,
        exact_preserved_rows,
        cached_translations,
        duplicate_of,
        inline_annotation_row_ids,
        continuation_groups,
        model_rows,
    )
