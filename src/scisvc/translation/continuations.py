"""Rejoin and redistribute title and continuation translations across layout fragments."""

import re
from collections import Counter
from math import ceil

from scisvc.classification.decision import classify_row
from scisvc.classification.surface import (
    plain_text,
)
from scisvc.errors import ServiceError
from scisvc.text_shape import MARKER_PATTERN
from scisvc.translation.pieces import _SENTENCE_ABBREVIATIONS


def _title_fragment_cache_key(text: str) -> str:
    value = re.sub(r"(?<=\w)-\s*\n\s*(?=\w)", "", text)
    return re.sub(r"\s+", " ", value).strip()


def _split_title_translation(
    translated: str,
    ids: list[int],
    source_rows_by_id: dict[int, dict],
    marker_maps: dict[int, dict[str, str]],
) -> list[str]:
    if len(ids) == 1:
        return [translated]
    weights = [
        max(1, len(MARKER_PATTERN.sub("", source_rows_by_id[row_id]["input"]))) for row_id in ids
    ]
    total_weight = sum(weights)
    spans = {match.group(): match.span() for match in MARKER_PATTERN.finditer(translated)}
    cuts: list[int] = []
    previous = 0
    cumulative_weight = 0
    for index, weight in enumerate(weights[:-1]):
        cumulative_weight += weight
        left_markers = [marker for row_id in ids[: index + 1] for marker in marker_maps[row_id]]
        right_markers = [marker for row_id in ids[index + 1 :] for marker in marker_maps[row_id]]
        if any(marker not in spans for marker in left_markers + right_markers):
            raise ServiceError(
                "PROTECTED_CONTENT_MISMATCH", "The title translator lost a protected marker.", 422
            )
        lower = max([previous + 1] + [spans[marker][1] for marker in left_markers])
        upper = min(
            [len(translated) - (len(ids) - index - 1)]
            + [spans[marker][0] for marker in right_markers]
        )
        if lower > upper:
            raise ServiceError(
                "PROTECTED_CONTENT_MISMATCH",
                "The title translator moved a protected marker between visual fragments.",
                422,
            )
        target = ceil(len(translated) * cumulative_weight / total_weight)
        cut = _weighted_cut(translated, target, lower, upper, list(spans.values()))
        if cut is None:
            raise ServiceError(
                "MODEL_OUTPUT_INVALID", "The translated title cannot be split across its layout."
            )
        cuts.append(cut)
        previous = cut
    return [
        translated[start:end]
        for start, end in zip([0, *cuts], [*cuts, len(translated)], strict=True)
    ]


def _weighted_cut(
    translated: str,
    target: int,
    lower: int,
    upper: int,
    atomic_spans: list[tuple[int, int]],
    extra_valid=None,
) -> int | None:
    """Boundary nearest the weighted target that splits nothing atomic.

    A cut may not fall inside a protected value or rich tag (the
    atomic spans), inside an ASCII word, or between a digit and the
    punctuation that binds it ("50|%", "3|.5"). Whitespace-adjacent
    cuts are penalized rather than forbidden: a part that begins or
    ends with a space wastes its layout box, but forbidding them
    outright can leave no candidate in ASCII-heavy text.
    ``extra_valid`` adds a caller's ownership constraint on the
    boundary (see _split_continuation_translation).
    """

    def valid(boundary: int) -> bool:
        if extra_valid is not None and not extra_valid(boundary):
            return False
        if any(start < boundary < end for start, end in atomic_spans):
            return False
        left, right = translated[boundary - 1], translated[boundary]
        if left.isascii() and right.isascii() and not left.isspace() and not right.isspace():
            if left.isalnum() and right.isalnum():
                return False
            if left.isdigit() or right.isdigit():
                return False
        return True

    candidates = [
        boundary
        for boundary in range(max(lower, 1), min(upper, len(translated) - 1) + 1)
        if valid(boundary)
    ]
    if not candidates:
        return None
    return min(
        candidates,
        key=lambda boundary: (
            abs(boundary - target)
            + (4 if translated[boundary - 1].isspace() or translated[boundary].isspace() else 0)
        ),
    )


def _continuation_shape(previous_source: str, source: str) -> bool:
    """Whether ``source`` opens mid-sentence after ``previous_source``.

    The shape half of the continuation standard, without judging
    either slice's classification: the preceding slice does not
    end a sentence, and this slice opens mid-sentence -- its
    first letter is lowercase, whatever closing punctuation,
    quantity, or placeholder fragment precedes that letter. The
    batch router judges a merged group by its joined
    classification, so a middle slice that alone reads as layout
    residue (a footnote's value list, ", and for , , and") can
    still continue the group its neighbours prove is prose.
    """
    previous_text = plain_text(previous_source)
    source_text = plain_text(source)
    if not previous_text or not source_text:
        return False
    first_letter = next(
        (index for index, character in enumerate(source_text) if character.isalpha()), None
    )
    if first_letter is None or not source_text[first_letter].islower():
        return False
    # Sentence punctuation before the first letter means a new
    # sentence already started inside this slice; a decimal point
    # between digits ("7, 6.0 and 9.5 TFLOPS for ...") is not one.
    opening = re.sub(r"(?<=\d)\.(?=\d)", "", source_text[:first_letter])
    if any(character in ".!?。！？" for character in opening):
        return False
    ending = previous_text.rstrip("\"'”’)]）】》")
    if ending.endswith(("...", "…")):
        pass  # An ellipsis trails off; the sentence is still open.
    elif ending and ending[-1] in ".!?。！？":
        # A slice opening with closing punctuation or a digit
        # cannot start a sentence, so the full stop before it is
        # not sentence-final: it is the decimal point of a number
        # the layout cut in two ("values of 2.8, 3." / "{v1}, {v2}
        # and ..." hiding "7, 6.0 and ..."), or an abbreviation.
        if source_text[0] in ",;:，。；：" or source_text[0].isdigit():
            return True
        # An abbreviation or initial ("et al.", "Fig.", "J.") ends a
        # word, not the sentence the next slice continues.
        words = re.findall(r"[A-Za-z]+(?:\.[A-Za-z]+)?", ending)
        last_word = words[-1].casefold() if words else ""
        if (
            last_word not in _SENTENCE_ABBREVIATIONS
            and len(last_word) != 1
            and not re.search(r"(?:[A-Z]\.)+$", ending)
        ):
            return False
    return True


def _is_continuation_slice(previous_source: str, previous_label: str, source: str) -> bool:
    """Whether ``source`` continues the sentence ``previous_source`` left open.

    The one shape standard for a layout-sliced paragraph: the
    preceding slice is translatable prose that does not end a
    sentence, and this slice opens mid-sentence. Both consumers
    share it: the batch router merges a qualifying adjacent group
    into one semantic paragraph unit, and the single-row fallback
    recovers the preceding slice as context when merging was not
    possible.
    """
    return (
        _continuation_shape(previous_source, source)
        and classify_row(previous_source, previous_label).should_translate
    )


def _continuation_separator(
    first_source: str, second_source: str, first_label: str, second_label: str
) -> str:
    """The word boundary layout removed between two paragraph slices.

    Typeset slices break at word boundaries, so the join restores a
    space; closing punctuation, an opening bracket or hyphen, and a
    single-letter fallback fragment (a word clipped mid-letter by a
    column edge) join without one.
    """
    first_text = plain_text(first_source)
    second_text = plain_text(second_source)
    if not first_text or not second_text:
        return ""
    if second_text[0] in ",.;:!?%)]}，。；：！？、":
        return ""
    if first_text[-1] in "([{“‘/-":
        return ""
    # A decimal cut in two rejoins without a space, or protection
    # sees "3. 7" as two values instead of the one number 3.7.
    if re.search(r"\d\.$", first_text) and second_text[0].isdigit():
        return ""
    first_word = re.match(r"[A-Za-z]+", second_text)
    if (
        first_word
        and len(first_word.group()) == 1
        and first_text[-1].isalpha()
        and "fallback_line" in {first_label, second_label}
    ):
        return ""
    return " "


def _atomic_value_spans(translated: str, markers: dict[str, str]) -> list[tuple[int, int]]:
    """Spans of restored protected values and rich tags in a translation.

    The merged-unit split works on restored text, so a marker's
    atomicity becomes its value's: every occurrence of each value
    (verbatim, and with rich tags stripped, since surface processing
    may respace around tags) is a span the cut must not enter.
    """
    spans = [match.span() for match in re.finditer(r"<[^>]+>", translated)]
    # A styled run is atomic as a whole: cutting between its tags
    # would hand each layout slice an unbalanced pair.
    spans.extend(
        match.span()
        for match in re.finditer(
            r"<(b|i|u|em|strong|span|a|sup|sub|style)\d*\b[^>]*>.*?</\1\d*\s*>",
            translated,
            re.IGNORECASE | re.DOTALL,
        )
    )
    for original in markers.values():
        for form in {original, re.sub(r"<[^>]*>", "", original)}:
            if not form:
                continue
            start = translated.find(form)
            while start >= 0:
                spans.append((start, start + len(form)))
                start = translated.find(form, start + 1)
    return spans


_ENGINE_PLACEHOLDER_IDENTITY = re.compile(r"\{[vf]\d+\}", re.IGNORECASE)


def _split_continuation_translation(
    translated: str,
    weights: list[int],
    atomic_spans: list[tuple[int, int]],
    placeholder_counts: list[Counter] | None = None,
) -> list[str]:
    """Distribute a merged paragraph translation back over its slices.

    Unlike the title split, a protected value may land in any
    slice -- constituents reorder across the layout boundary, which
    is the point of merging. An engine placeholder may not: {vN}
    names a glyph cluster owned by one paragraph, and every slice
    numbers theirs from {v1}, so a placeholder handed to the wrong
    slice resolves against that paragraph's clusters -- the bound
    it stood for duplicates in one slice and vanishes from the
    other (Adam Theorem 4.1, gen-0100). Each cut must therefore
    leave the parts before it holding exactly the placeholders of
    the slices before it; when no cut can (protection welded two
    slices' placeholders into one marker value across the seam,
    as in the theorem pair), the group fails, leaving BabelDOC's
    per-row fallback to translate each slice alone.
    The parts concatenate to the merged translation exactly;
    nothing is stripped or rewritten.
    """
    occurrences = [
        (match.start(), match.end(), match.group())
        for match in _ENGINE_PLACEHOLDER_IDENTITY.finditer(translated)
    ]
    cuts: list[int] = []
    total_weight = sum(weights)
    for index in range(len(weights) - 1):
        target = ceil(len(translated) * sum(weights[: index + 1]) / total_weight)
        extra_valid = None
        if placeholder_counts is not None:
            expected_before = sum(placeholder_counts[: index + 1], Counter())
            expected_after = sum(placeholder_counts[index + 1 :], Counter())

            def extra_valid(
                boundary: int,
                expected_before=expected_before,
                expected_after=expected_after,
            ) -> bool:
                if any(start < boundary < end for start, end, _ in occurrences):
                    return False
                before = Counter(name for start, _, name in occurrences if start < boundary)
                after = Counter(name for start, _, name in occurrences if start >= boundary)
                return before == expected_before and after == expected_after

        lower = (cuts[-1] + 1) if cuts else 1
        cut = _weighted_cut(
            translated,
            target,
            lower,
            len(translated) - (len(weights) - index - 1),
            atomic_spans,
            extra_valid,
        )
        if cut is None:
            raise ServiceError(
                "MODEL_OUTPUT_INVALID",
                "The translated paragraph cannot be split across its layout slices.",
                422,
            )
        cuts.append(cut)
    bounds = [0, *cuts, len(translated)]
    parts = [translated[bounds[i] : bounds[i + 1]] for i in range(len(weights))]
    if any(not part.strip() for part in parts):
        raise ServiceError(
            "MODEL_OUTPUT_INCOMPLETE",
            "The merged paragraph translation left a layout slice empty.",
            422,
        )
    return parts


_STYLE_TAG = re.compile(r"<style\s+id=['\"]?(\d+)['\"]?[^>]*>|</style\s*>", re.IGNORECASE)


_STYLE_ID = re.compile(r"<style\s+id=['\"]?(\d+)['\"]?", re.IGNORECASE)


def _strip_foreign_style_tags(part: str, own_ids: set[str]) -> str:
    """Drop style pairs the receiving slice does not own, keep the text.

    A style id names a font run of one paragraph; both slices
    number theirs independently, so a pair the proportional cut
    hands to the sibling slice references a run that paragraph
    does not have. Unlike an engine placeholder -- a glyph
    cluster whose misplacement duplicates or loses content -- a
    style pair is only a font run: in the wrong paragraph it
    carries no valid styling, and when that paragraph has no
    placeholders of its own BabelDOC typesets the tag literally
    (CLIP gen-0423 printed "<style id='7'>2011</style>" on four
    pages). Constraining the cut to keep every pair with its
    owner would force the boundary to the text end exactly in
    that case and abandon the merge, so the pair is stripped
    after the cut instead; its inner text is validated
    translation content and stays. A pair whose id the slice
    also owns is indistinguishable from its own run and stays:
    the id is defined there, so it cannot leak.
    """
    pieces: list[str] = []
    open_own: list[bool] = []
    cursor = 0
    for match in _STYLE_TAG.finditer(part):
        pieces.append(part[cursor : match.start()])
        cursor = match.end()
        if match.group(1) is not None:
            keep = match.group(1) in own_ids
            open_own.append(keep)
        else:
            # A closing tag with no opening in this part is the
            # remnant of a pair the cut divided; it names no run
            # here either, so it goes with the foreign pairs.
            keep = open_own.pop() if open_own else False
        if keep:
            pieces.append(match.group(0))
    pieces.append(part[cursor:])
    return "".join(pieces)
