"""Restore placeholders and classify tracked source rows independently of the translator."""

import re
import unicodedata

from scisvc.classification.rows import (
    layout_label,
    paragraph_input,
    title_fragment_context,
)
from scisvc.classification.surface import (
    DocumentVocabulary,
    rejoin_line_break_hyphens,
)
from scisvc.text_normalization import without_engine_apparatus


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
