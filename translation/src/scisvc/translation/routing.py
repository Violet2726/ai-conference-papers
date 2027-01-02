"""Plan bibliography retention, cached rows, duplicate work and continuation groups."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from scisvc.classification.annotations import inline_annotation_parts
from scisvc.classification.decision import classify_row
from scisvc.classification.rows import (
    layout_label,
    normalize_text,
    preserve_document_label,
    title_fragment_context,
)
from scisvc.classification.surface import (
    KEYWORD_LIST_LABEL,
    plain_text,
)
from scisvc.text_shape import ENGINE_PLACEHOLDER_PATTERN, MARKER_PATTERN
from scisvc.translation.continuations import (
    _continuation_shape,
    joined_source,
)
from scisvc.translation.headings import literal_heading
from scisvc.translation.markers import Prose, model_prose
from scisvc.translation.references import is_reference_row, reference_ids
from scisvc.translation.reuse import RowKey, row_key
from scisvc.translation.roles import formula_values

if TYPE_CHECKING:
    from scisvc.translation.translator import BoundedOpenAITranslator


@dataclass(slots=True)
class RowContext:
    """Metadata the layout engine omits on individual callbacks."""

    label: str
    pages: frozenset[int] | None = None
    preceding: str | None = None
    annotation: tuple[str, str, str, str] | None = None
    formulas: dict[str, str] | None = None
    fixed_prefix: str = ""

    def combined(self, source: str, other: RowContext) -> RowContext:
        """A callback without an ID may be any occurrence of this text."""

        def priority(label: str):
            role = classify_row(source, label)
            # Never let an optional cell license an untranslated heading.
            # Break ties between equally strict labels independently of arrival.
            return (
                role.should_translate,
                label == KEYWORD_LIST_LABEL,
                label == "title",
                label.endswith("_caption"),
                not role.preserve,
                label,
            )

        label = self.label
        if label != other.label:
            label = max(label, other.label, key=priority)
        return RowContext(
            label,
            pages=self.pages | other.pages if self.pages and other.pages else None,
            preceding=self.preceding if self.preceding == other.preceding else None,
            formulas=self.formulas if self.formulas == other.formulas else None,
            annotation=self.annotation if self.annotation == other.annotation else None,
            fixed_prefix=(
                self.fixed_prefix
                if self.formulas == other.formulas and self.fixed_prefix == other.fixed_prefix
                else literal_heading(source, label)
            ),
        )


@dataclass(slots=True)
class BatchPlan:
    """Each source ID has one route. Only model_rows will be sent in the paragraph request."""

    title_contexts: list[dict]
    marker_maps: dict[int, dict[str, str]]
    protected_inputs: dict[int, str]
    exact_preserved_rows: set[int]
    cached_translations: dict[int, str]
    duplicate_of: dict[int, int]
    contexts: dict[int, RowContext]
    continuation_groups: list[list[dict]]
    model_rows: list[dict]
    prose: dict[int, Prose]


def group_continuations(
    session: BoundedOpenAITranslator,
    source_rows: list[dict],
    model_rows: list[dict],
    duplicate_of: dict[int, int],
    contexts: dict[int, RowContext],
) -> list[list[dict]]:
    # Adjacent continuation slices merge into one semantic
    # paragraph unit (see _translate_continuation_group).
    # Every slice must be an ordinary model row -- plain,
    # fallback, or abandon labelled, none preserved,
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

    def _group_slice(row, *, anchor=False) -> bool:
        context = contexts[row["id"]]
        # A margin can start a paragraph that wraps, never continue one.
        if context.fixed_prefix and (
            not anchor or not ENGINE_PLACEHOLDER_PATTERN.fullmatch(context.fixed_prefix)
        ):
            return False
        return (
            row["id"] in model_row_ids
            and row["id"] not in representative_ids
            and not context.annotation
            and context.label in {"plain text", "fallback_line", "abandon"}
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
            _group_slice(first, anchor=True)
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
            if session.document_vocabulary.matrix_between(
                plain_text(group[-1]["input"]), plain_text(following["input"])
            ):
                break
            # A formula wrapping exactly at a box edge must keep its
            # physical split. Joining the operands can weld them into
            # one unsplittable marker. Send both rows in the same
            # contextual batch instead of buying a doomed continuation.
            if ENGINE_PLACEHOLDER_PATTERN.match(following["input"].lstrip()) and re.search(
                rf"{ENGINE_PLACEHOLDER_PATTERN.pattern}\s*$", group[-1]["input"], re.I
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
            joined = joined_source(candidate, session.document_vocabulary)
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
    prose: dict[int, Prose] = {}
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
    representative_by_source: dict[RowKey, int] = {}
    contexts = {}
    title_row_ids = {
        row_id for context in title_contexts for row_id in context["ids_in_reading_order"]
    }

    in_references = reference_ids(session, source_rows)
    batch_pages = (
        session.figure_rows.identify_pages([row["input"] for row in source_rows])
        if session.figure_rows
        else frozenset()
    )
    for row_index, source_row in enumerate(source_rows):
        row_id = source_row["id"]
        source = source_row["input"]
        label = layout_label(source_row)
        if session._is_keyword_row(source):
            label = KEYWORD_LIST_LABEL
            source_row["layout_label"] = label
        formulas = formula_values(source_row)
        context = RowContext(
            label,
            batch_pages or None,
            session._preceding_fragment_context(source_rows, row_index),
            formulas=formulas or None,
        )
        contexts[row_id] = context
        fixed_label = session.terminology.label(source, label, reference=row_id in in_references)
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
            protected_inputs[row_id], marker_maps[row_id] = protect_row(source, formulas)
            continue
        if classify_row(source, label).preserve:
            exact_preserved_rows.add(row_id)
            continue
        if (
            session.repeated_titles
            and not formulas
            and "<" not in source
            and normalize_text(source) in session.repeated_titles
        ):
            cached_translations[row_id] = session.repeated_title(source)
            continue
        key = row_key(source, formulas)
        if key in representative_by_source:
            duplicate_of[row_id] = representative_by_source[key]
            context.annotation = contexts[duplicate_of[row_id]].annotation
            continue
        parts = inline_annotation_parts(
            source, step_formulas=formulas if label == "list_item" else None
        )
        if parts:
            context.annotation = parts
            source = parts[2]
        else:
            context.fixed_prefix = literal_heading(
                source, label
            ) or session.document_vocabulary.layout_prefix(source, label, formulas)
            if context.fixed_prefix:
                context.preceding = None
            source = source.removeprefix(context.fixed_prefix)
        protected, markers = protect_row(source, formulas)
        if not parts and markers and not MARKER_PATTERN.sub("", protected).strip():
            # This row contains only protected values. An individual
            # callback may no longer carry the glyph readings proving it.
            session.translations.remember(source_row["input"], label, source_row["input"], formulas)
            exact_preserved_rows.add(row_id)
            continue
        representative_by_source[key] = row_id
        protected_inputs[row_id] = protected
        marker_maps[row_id] = markers
        span = prose[row_id] = model_prose(protected, markers, layout_label=label)
        row = {
            "id": row_id,
            "input": span.text,
            "layout_label": label,
            **session.terminology.context(span.text, span.markers, formulas),
        }
        model_rows.append(row)

    # Publish all roles before dispatch. A second worker may be retrying
    # another occurrence while this batch is being prepared.
    with session._batch_rows_lock:
        for row in source_rows:
            source = row["input"]
            context = contexts[row["id"]]
            if prior := session._batch_rows.get(source):
                session._batch_rows[source] = prior.combined(source, context)
            elif len(session._batch_rows) < 20_000:
                session._batch_rows[source] = context

    continuation_groups = group_continuations(
        session,
        source_rows,
        model_rows,
        duplicate_of,
        contexts,
    )
    if continuation_groups:
        paired_ids = {row["id"] for group in continuation_groups for row in group}
        model_rows = [row for row in model_rows if row["id"] not in paired_ids]

    # The prompt is a checkpoint key. Skipping an individual cached row
    # changes the context and renumbers every later marker depending on
    # which sibling batch finished first. Reuse a complete set together.
    # Per-row recovery still reads each validated result independently.
    if model_rows:
        originals = {row["id"]: row["input"] for row in source_rows}
        hits = {}
        for row in model_rows:
            i = row["id"]
            value = session.translations.lookup(
                originals[i], contexts[i].label, contexts[i].formulas
            )
            if value is None:
                break
            hits[i] = value
        else:
            cached_translations.update(hits)
            model_rows.clear()

    return BatchPlan(
        title_contexts,
        marker_maps,
        protected_inputs,
        exact_preserved_rows,
        cached_translations,
        duplicate_of,
        contexts,
        continuation_groups,
        model_rows,
        prose,
    )
