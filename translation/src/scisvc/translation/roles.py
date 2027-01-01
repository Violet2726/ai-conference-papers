"""Short semantic cues for masked scientific values, without embedding arbitrary paper text."""

from __future__ import annotations

import ast
import re
from collections import defaultdict
from collections.abc import Iterable

from scisvc.literals import specimen
from scisvc.protection import DIMENSION, MEASUREMENT, METRIC_RUN, named_slot
from scisvc.quality.changes import comparison_phrases
from scisvc.quality.claims import conditional_roles
from scisvc.quality.measurements import timing_phrases
from scisvc.quality.results import result_roles
from scisvc.text_shape import (
    AUTHOR_CITATIONS,
    ENGINE_PLACEHOLDER_PATTERN,
    INTEGER_CALL,
    MARKER_PATTERN,
    NUMBERED_NAME,
    PERCENT_PAIR,
    RICH_TAG_PATTERN,
    UNMAPPED_CID_PATTERN,
    URL_PATTERN,
)
from scisvc.vocabulary import FUNCTION_WORDS, REFERENCE_LABEL_WORDS

_FOUR_DIGIT_YEAR = r"(?:19|20)\d{2}"
_YEAR = re.compile(rf"{_FOUR_DIGIT_YEAR}[a-z]?")
_YEAR_PAIR = re.compile(rf"({_FOUR_DIGIT_YEAR})\s*[-–—]\s*({_FOUR_DIGIT_YEAR})")
_PERCENT = re.compile(r"[+−-]?\d+(?:\.\d+)?[%‰]")
_RATIO = re.compile(r"\d{1,3}/\d{1,3}")


_INLINE = re.compile(
    r"</style>(.+)<style\s+id=['\"]\d+['\"]>",
    re.IGNORECASE,
)


def _format_boundary(value: str) -> bool:
    """A marker can close a run, hold a formula, then open the next run."""
    depth = 0
    for tag in RICH_TAG_PATTERN.findall(value):
        depth += -1 if tag.startswith("</") else 1
        if depth < 0:
            return True
    return depth != 0


_BEFORE_EXPRESSION = re.compile(
    rf"\b([A-Za-z][A-Za-z-]{{1,24}})\s*\(?\s*({MARKER_PATTERN.pattern})"
)
_EXPRESSION = re.compile(
    rf"{ENGINE_PLACEHOLDER_PATTERN.pattern}(?:\s*,\s*{ENGINE_PLACEHOLDER_PATTERN.pattern})*"
)


def _movable(value: str, word: str = "") -> bool:
    # An inline value between runs may be a complete link with its own style.
    # In either order it must close and reopen the surrounding prose exactly once.
    if inline := _INLINE.fullmatch(value):
        value = inline[1]
    if _format_boundary(value):
        return False
    payload = RICH_TAG_PATTERN.sub("", value).strip()
    return bool(_EXPRESSION.fullmatch(payload)) or (
        word.casefold() in REFERENCE_LABEL_WORDS
        and (payload.isdecimal() or re.fullmatch("[A-Z]", payload) is not None)
    )


def bind_measurements(
    text: str, markers: dict[str, str], start: int, formulas: dict[str, str] | None = None
) -> tuple[str, dict[str, str]]:
    """Allocate a single slot for each fully specified list entry.

    Work in source order. Batch slots must stay dense after grouping or
    the next paragraph can receive the same marker as this paragraph.
    """
    if len(markers) < 2 or not any(cue in text for cue in ("per", "/", "by")):
        return text, markers
    spans = list(MARKER_PATTERN.finditer(text))
    if len(spans) != len(markers) or {m[0] for m in spans} != markers.keys():
        return text, markers
    groups = timing_phrases(text, markers) + comparison_phrases(text, markers, formulas or {})
    if not groups:
        return text, markers
    bound = {a: (b, role + "_", value) for a, b, role, value in groups}
    slots = {}
    parts = []
    cursor = 0
    for m in spans:
        if m.start() < cursor:
            continue
        end, role, value = bound.get(m.start(), (m.end(), "", markers[m[0]]))
        token = f"[[{role}V{start + len(slots)}]]"
        slots[token] = value
        parts.extend((text[cursor : m.start()], token))
        cursor = end
    parts.append(text[cursor:])
    return "".join(parts), slots


def label_expressions(text: str, markers: dict[str, str]) -> tuple[str, dict[str, str]]:
    """Bind independent inline expressions to their local source words.

    Only competing expressions need disambiguating. The word travels in
    the protected marker in the user text and is never an instruction.
    """
    labels = {token: f"[[{role}_{token[2:]}" for token, role in result_roles(text, markers).items()}
    for word, token in _BEFORE_EXPRESSION.findall(text):
        if word.casefold() not in FUNCTION_WORDS and (
            _movable(markers[token].strip(), word) or specimen(word, markers[token])
        ):
            labels[token] = f"[[{word}_{token[2:]}"
    # A governing word like "in" cannot tell the two operands apart.
    # Label verified variables by meaning so that the target language
    # can put the context first, even inside a comparison.
    roles = conditional_roles(text)
    if roles and all(_movable(markers.get(token, "").strip()) for token in roles.values()):
        for role, token in roles.items():
            name = "baseline" if role == "comparison_context" else role
            labels[token] = f"[[{name}_{token[2:]}"
    if len(labels) < 2:
        return text, markers
    return (
        MARKER_PATTERN.sub(lambda m: labels.get(m[0], m[0]), text),
        {labels.get(k, k): value for k, value in markers.items()},
    )


def formula_values(row: dict) -> dict[str, str]:
    """BabelDOC encodes glyph readings as a flat Python string dictionary."""
    raw = row.get("formula_placeholders_hint")
    if not raw:
        return {}
    values = ast.literal_eval(raw)
    if not isinstance(values, dict) or not all(
        isinstance(k, str) and ENGINE_PLACEHOLDER_PATTERN.fullmatch(k) and isinstance(v, str)
        for k, v in values.items()
    ):
        raise ValueError("Invalid formula readings")
    return values


def shared_readings(rows: Iterable[dict]) -> dict[str, str]:
    """Placeholder numbering restarts in each layout fragment.

    Only a reading shared by every occurrence is valid for the joined text.
    """
    values: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        hints = formula_values(row)
        for slot in ENGINE_PLACEHOLDER_PATTERN.findall(row["input"]):
            values[slot].add(hints.get(slot, ""))
    return {
        key: next(iter(forms))
        for key, forms in values.items()
        if len(forms) == 1 and "" not in forms
    }


def readings(markers: dict[str, str], formulas: dict[str, str]) -> dict[str, str]:
    """Read-only glyph cues belong to the paper data, never to system instructions."""
    context = {}
    for token, raw in markers.items():
        # A complete, localized comparison can contain an inline glyph.
        # Exposing it as a glyph cue would invite duplicating the whole list.
        if token.startswith("[[Comparator_V") and "（在 " in raw:
            continue
        value = RICH_TAG_PATTERN.sub("", raw).strip()
        if (
            named_slot(value)
            or INTEGER_CALL.fullmatch(value)
            or NUMBERED_NAME.fullmatch(value)
            or METRIC_RUN.fullmatch(value)
            or DIMENSION.fullmatch(value)
            or specimen(token[2:].partition("_")[0], raw)
        ):
            context[token] = value
        if not ENGINE_PLACEHOLDER_PATTERN.search(value):
            continue
        display = ENGINE_PLACEHOLDER_PATTERN.sub(lambda m: formulas.get(m[0], m[0]), value)
        # A font-local character ID is not a printed number. Omit the
        # entire unreliable hint, never part of the original formula.
        if (
            display
            and display != value
            and "\ufffd" not in display
            and not UNMAPPED_CID_PATTERN.search(display)
        ):
            context[token] = display
    return context


def marker_guidance(groups: Iterable[dict[str, str]]) -> str:
    """Only generated marker names and a closed set of categories enter the role prompt."""
    kinds: dict[str, list[str]] = defaultdict(list)
    boundaries: list[str] = []
    pairs: list[str] = []
    named = False
    for markers in groups:
        ordered: list[str] = []
        opening = None
        for token, value in markers.items():
            if not MARKER_PATTERN.fullmatch(token):
                continue
            if token.startswith("[[Comparator_V") and "（在 " in value:
                kinds[
                    "comparison baselines with the corresponding margins in parentheses "
                    "(the object of the comparison, never the winner)"
                ].append(token)
                continue
            if token.startswith("[[Rate_V") and "（每" in value:
                kinds[
                    "method names with complete timings in parentheses "
                    "(use as nouns, without adding names, units or numbers)"
                ].append(token)
                continue
            if "_" in token:
                named = True
                continue
            value = value.strip()
            # The same marker may end a style and hold the following
            # scientific value. Preserve both roles independently.
            plain = RICH_TAG_PATTERN.sub("", value).strip()
            if plain.startswith(("(", "[")) and _EXPRESSION.fullmatch(plain[1:].strip()):
                kinds[
                    "opening brackets with notation (when such a marker ends a fragment, "
                    "end the translation with it so the expression can continue on the next line)"
                ].append(token)
            elif URL_PATTERN.fullmatch(plain):
                kinds[
                    "web addresses only (express the complete predicate outside the link)"
                ].append(token)
            elif _YEAR.fullmatch(plain):
                kinds["year-shaped value (an event year after its name, not a count)"].append(token)
            elif (years := _YEAR_PAIR.fullmatch(plain)) and years[1] < years[2]:
                kinds[
                    "four-digit pairs (both endpoints in one marker; if dates, keep the "
                    "whole time period with the observations it qualifies)"
                ].append(token)
            elif any(pattern.fullmatch(plain) for pattern in AUTHOR_CITATIONS):
                kinds[
                    "author-year citations (preserve attribution, never a count or frequency)"
                ].append(token)
            elif plain.isdecimal():
                kinds[
                    "integers (preserve list numbering, its delimiters and reference numbers. "
                    "Use Chinese classifiers only for actual quantities)"
                ].append(token)
            elif INTEGER_CALL.fullmatch(plain):
                kinds["complete expressions including the argument in parentheses"].append(token)
            elif NUMBERED_NAME.fullmatch(plain):
                kinds["names including the printed number in parentheses"].append(token)
            elif DIMENSION.fullmatch(plain):
                kinds["complete dimensions with units (do not repeat or spell them out)"].append(
                    token
                )
            elif _PERCENT.fullmatch(plain):
                kinds["percentage or rate, including its unit"].append(token)
            elif PERCENT_PAIR.fullmatch(plain):
                kinds[
                    "paired percentages (one marker includes both values, operator and unit; "
                    "preserve the scope of the range or difference)"
                ].append(token)
            elif METRIC_RUN.fullmatch(plain):
                kinds["evaluation metrics with cutoffs, distinct from the measured scores"].append(
                    token
                )
            elif _RATIO.fullmatch(plain):
                kinds["fraction or split ratio"].append(token)
            elif named_slot(plain):
                kinds["abbreviations or names, not counts"].append(token)
            elif MEASUREMENT.fullmatch(plain):
                kinds["measured results with a parenthetical value or uncertainty"].append(token)
            if _movable(value):
                # A complete expression between two styles is movable.
                # Ordering it like a tag can exchange the variables when
                # Chinese reverses the order of two noun phrases.
                kinds[
                    "inline expressions (move each with its referent when reordering clauses)"
                ].append(token)
            elif _format_boundary(value):
                ordered.append(token)
                # A boundary with an embedded scientific value is not an
                # empty formatting tag and must not be described as one.
                if not RICH_TAG_PATTERN.fullmatch(value):
                    opening = None
                elif not value.startswith("</"):
                    opening = token
                elif opening:
                    pairs.append(f"{opening}…{token}")
                    opening = None
        if len(ordered) > 1:
            boundaries.append(" ".join(ordered))
    hints: list[str] = []
    if kinds:
        hints.append(
            "Protected value types. Preserve each marker once. "
            + " ".join(f"{name}: {' '.join(tokens)}." for name, tokens in kinds.items())
        )
    if boundaries:
        hints.append(
            "These markers are linked formatting boundaries, some also containing a value. "
            "Keep them in this exact order within each row. Rephrase the Chinese around them "
            "to keep each variable with its referent. If the last boundary ends the source, "
            "end the translation at that boundary. Sequences: " + " / ".join(boundaries) + "."
        )
    if pairs:
        hints.append(
            "The following are formatting pairs, not values. Enclose the Chinese equivalent "
            "of the original words between each pair. Keep adjacent content outside and "
            "preserve whether the original span contains text. Pairs: " + " / ".join(pairs) + "."
        )
    if named:
        hints.append(
            "A marker may include a source word to identify the expression it stands for. "
            "Keep the whole marker verbatim with its corresponding concept, including when "
            "Chinese reverses their order. Translate the neighbouring prose normally."
        )
    return "".join("\n" + hint for hint in hints)
