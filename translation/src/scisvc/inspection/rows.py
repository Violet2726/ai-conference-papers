"""Restore placeholders and classify tracked source rows independently of the translator."""

import re
import unicodedata
from itertools import pairwise
from typing import NamedTuple

from scisvc.classification.rows import (
    layout_label,
    paragraph_input,
    title_fragment_context,
)
from scisvc.classification.surface import (
    DocumentVocabulary,
    rejoin_line_break_hyphens,
)
from scisvc.literals import literal_source_spans, sequence_tokens, serialized_input
from scisvc.text_normalization import without_engine_apparatus
from scisvc.text_shape import RICH_TAG_PATTERN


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


def _restored_validation_source(value: str, vocabulary: DocumentVocabulary | None) -> str:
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


class SequencePart(NamedTuple):
    source: str
    # Row validation uses the local serialization. Only the first slice
    # contributes the complete, restored value to the physical page check.
    whole: str | None


def visible_literal(row: dict, text: str) -> str:
    return RICH_TAG_PATTERN.sub("", _restore_babeldoc_placeholders(text, row.get("placeholders")))


def split_sequence_values(
    rows: list[dict], vocabulary: DocumentVocabulary | None
) -> dict[int, list[SequencePart]]:
    """Prove the two halves of a quoted model input before inspecting either row.

    A layout cut can split a serialized example across slots with different
    numbering. Require adjacent slices of one unit, an actual quoted sequence
    in the source and the exact visible tokens at *both* output boundaries.
    Nothing about the surrounding prose is inferred from the neighbouring row.
    """

    parts: dict[int, list[SequencePart]] = {}
    for i, (head, tail) in enumerate(pairwise(rows)):
        if not isinstance(head, dict) or not isinstance(tail, dict):
            continue
        position = head.get("multi_paragraph_index")
        unit = head.get("multi_paragraph_id")
        if (
            not isinstance(unit, int)
            or tail.get("multi_paragraph_id") != unit
            or not isinstance(position, int)
            or tail.get("multi_paragraph_index") != position + 1
        ):
            continue
        left, right = head.get("input"), tail.get("input")
        out_left, out_right = head.get("output"), tail.get("output")
        if not (
            isinstance(left, str)
            and isinstance(right, str)
            and isinstance(out_left, str)
            and isinstance(out_right, str)
            and re.search('[“"]', left)
            and re.search('[”"]', right)
        ):
            continue
        left = _restored_validation_source(left, vocabulary)
        right = _restored_validation_source(right, vocabulary)
        for start, end in literal_source_spans(left + " " + right):
            if start >= len(left) or end <= len(left) + 1:
                continue
            first, second = left[start:], right[: end - len(left) - 1]
            a, b = visible_literal(head, first), visible_literal(tail, second)
            if not serialized_input(a + " " + b):
                continue
            x, y = sequence_tokens(a), sequence_tokens(b)
            if (
                x
                and y
                and sequence_tokens(visible_literal(head, out_left))[-len(x) :] == x
                and sequence_tokens(visible_literal(tail, out_right))[: len(y)] == y
            ):
                parts.setdefault(i, []).append(SequencePart(first, a + " " + b))
                parts.setdefault(i + 1, []).append(SequencePart(second, None))
    return parts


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
        _prefix, rows = input_rows
        if position >= len(rows):
            continue
        _contexts, forced_ids = title_fragment_context(rows)
        row = rows[position]
        return layout_label(row), row.get("id") in forced_ids
    return "", False
