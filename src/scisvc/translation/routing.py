"""Plan bibliography retention, cached rows, duplicate work and continuation groups."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from scisvc.classification.annotations import (
    _has_inline_annotation,
    inline_annotation_parts,
)
from scisvc.classification.bibliography import (
    bibliography_region,
)
from scisvc.classification.decision import classify_row
from scisvc.classification.provenance import bibliography_row_key
from scisvc.classification.rows import (
    layout_label,
    preserve_document_label,
    title_fragment_context,
)
from scisvc.classification.surface import (
    KEYWORD_LIST_LABEL,
    TITLE_LABELS,
    join_continuation_slices,
    plain_text,
)
from scisvc.translation.contents import _translated_fixed_label
from scisvc.translation.continuations import (
    _continuation_separator,
    _continuation_shape,
)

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


def reference_ids(session: BoundedOpenAITranslator, source_rows: list[dict]) -> set[int]:
    # Bibliography membership is document structure, and a
    # batch's rows arrive in reading order (the title
    # fragment logic above relies on the same adjacency):
    # rows after a References heading inside this batch are
    # reference rows and are retained, not sent to the
    # model as required prose. Cross-batch region state is
    # deliberately not kept -- batches run concurrently and
    # out of order, so a remembered flag would preserve
    # appendix rows by race; the coverage gate derives the
    # full region from the ordered tracking record, and a
    # selection lying entirely inside the bibliography
    # carries initial_inside from the worker instead.
    batch_region = bibliography_region(
        [(row["input"], layout_label(row)) for row in source_rows],
        initial_inside=session.bibliography_only_selection,
    )
    region_row_ids = {
        row["id"] for row, member in zip(source_rows, batch_region, strict=True) if member
    }
    # Fallback fragments of one reference line arrive as a
    # small batch of adjacent mid-word slices. Some slices
    # ("rev", "rea") also occur in the body, so the
    # fragment proof vetoes them one by one, yet their
    # neighbours in the same batch prove the batch is a
    # reference line: batches are reading-order slices of
    # one paragraph, so one proven reference row retains
    # the batch's fallback fragments unless a row proves
    # the batch is body content instead. Translating the
    # unproven slices alone is what interleaved Chinese
    # characters inside retained English entries.
    batch_proves_reference = bool(region_row_ids) or any(
        session._is_document_bibliography_row(row["input"], layout_label(row))
        for row in source_rows
    )
    batch_proves_body = any(
        session.document_bibliography_rows.proves_body_row(bibliography_row_key(row["input"]))
        for row in source_rows
    )
    if not batch_proves_reference and not batch_proves_body:
        # A batch of nothing but short slices, none
        # requiring translation and every slice occurring in
        # the bibliography region, is a reference line even
        # when each slice also occurs inside body words
        # ("vances"/"eura"/"ormat" out of a venue name, each
        # vetoed alone and no neighbour long enough to prove
        # the batch). Translating those slices interleaved
        # Han fragments inside the retained English entry.
        # Some slices of the same line carry a plain label
        # (". I", "l I" between the fallback slices), so the
        # label does not decide; the slice shape does --
        # lowercase or punctuation first, or too short to
        # be a word. A body table batch carries its caption
        # or a row requiring translation, and its headers
        # are standalone Titlecase words, so it never reads
        # this way.
        fragment_keys = [bibliography_row_key(row["input"]) for row in source_rows]

        def _is_line_slice(row, key) -> bool:
            label = layout_label(row)
            if (
                label in TITLE_LABELS
                or label.endswith("_caption")
                or label == KEYWORD_LIST_LABEL
                or len(key) >= 12
                or classify_row(row["input"], label).should_translate
                or not (len(key) < 3 or session.document_bibliography_rows.occurs_in_region(key))
            ):
                return False
            plain = plain_text(row["input"])
            first_letter = next((c for c in plain if c.isalpha()), "")
            return (
                len(key) < 3 or first_letter.islower() or (bool(plain) and not plain[0].isalnum())
            )

        batch_proves_reference = (
            bool(source_rows)
            and all(
                _is_line_slice(row, key)
                for row, key in zip(source_rows, fragment_keys, strict=True)
            )
            and any(len(key) >= 3 for key in fragment_keys)
        )
    reference_fragment_ids: set[int] = set()
    if batch_proves_reference and not batch_proves_body:
        for row in source_rows:
            label = layout_label(row)
            # Some slices of the same line carry a plain
            # label instead ("Ni L", "Eli"); a short row in
            # a proven reference batch is a slice of that
            # line, while headings and captions are prose
            # wherever they sit. A row classification
            # requires translated is never retained on a
            # neighbour's proof alone: one proven neighbour
            # in a body table batch retained its "Model"
            # header and failed coverage, and the neighbour
            # proof cannot tell that batch from a reference
            # line.
            if not classify_row(row["input"], label).should_translate and (
                label == "fallback_line"
                or (
                    label not in TITLE_LABELS
                    and not label.endswith("_caption")
                    and label != KEYWORD_LIST_LABEL
                    and len(bibliography_row_key(row["input"])) < 12
                )
            ):
                reference_fragment_ids.add(row["id"])
                if len(session._retained_reference_fragments) < 20000:
                    session._retained_reference_fragments.add((row["input"], label))

    return region_row_ids | reference_fragment_ids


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
                group[-1]["input"], following["input"]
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

    def protect_row(text: str) -> tuple[str, dict[str, str]]:
        nonlocal next_slot
        protected, tokens = session._protect_engine_input(text, start=next_slot)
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
        fixed_label = _translated_fixed_label(source)
        if fixed_label is not None:
            cached_translations[row_id] = fixed_label
            continue
        if session._is_document_bibliography_row(source, label):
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
            protected_inputs[row_id], marker_maps[row_id] = protect_row(source)
            continue
        if classify_row(source, label).preserve:
            exact_preserved_rows.add(row_id)
            continue
        cached = session._cached_row_translation(source, label)
        if cached is not None:
            cached_translations[row_id] = cached
            continue
        if source in representative_by_source:
            duplicate_of[row_id] = representative_by_source[source]
            continue
        representative_by_source[source] = row_id
        if _has_inline_annotation(source):
            inline_annotation_row_ids.add(row_id)
            annotation = inline_annotation_parts(source)[2]
            row = dict(source_row)
            row["input"], marker_maps[row_id] = protect_row(annotation)
            protected_inputs[row_id] = row["input"]
            model_rows.append(row)
            continue
        row = dict(source_row)
        row["input"], marker_maps[row_id] = protect_row(source)
        protected_inputs[row_id] = row["input"]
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
