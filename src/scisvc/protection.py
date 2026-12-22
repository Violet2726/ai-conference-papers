"""Protect and restore formulas, quantities, citations, identifiers and literals."""

import re
from collections import Counter

from scisvc.errors import ServiceError
from scisvc.literals import _literal_quoted_spans, _visible_stream
from scisvc.text_shape import (
    CODE_PATTERN,
    DOTTED_LEADERS_PATTERN,
    EMAIL_PATTERN,
    FORMULA_PATTERN,
    IDENTIFIER_WITH_DIGIT_PATTERN,
    MARKER_PATTERN,
    NUMBER_PATTERN,
    RICH_TAG_PATTERN,
    URL_PATTERN,
    glued_prose_spans,
    is_uppercase_heading,
    uppercase_styled_ranges,
)
from scisvc.vocabulary import FUNCTION_WORDS, REFERENCE_LABEL_WORDS, RESIDUAL_ENGLISH_WORDS

# Protected-content markers (see protect()) are invisible to the model
# unless the prompt explains them: without the contract the model
# guesses, writes the value a marker represents literally beside it,
# and restoration doubles every number (2015 becomes 20152015), so
# validation rejects a translation the user already paid for. Every
# request that carries markers must state this contract.
MARKER_CONTRACT = (
    "Tokens of the form [[V1]] are protected-content markers: each one "
    "stands for a value (a number, citation, formula, identifier, or a "
    "quoted literal string such as a prompt template) that "
    "is restored automatically after translation. Copy every marker into "
    "the output exactly once, unchanged, at the position where its value "
    "belongs. Never write the value a marker represents and never add "
    "digits or other characters inside a marker. Keep a space between a "
    "marker and an adjacent word or marker when they are separate in "
    "the source; do not glue them together. Never invent, drop, "
    "duplicate, or reorder markers. This holds even when a glossary, "
    "another row, or surrounding context shows the value a marker "
    "represents: in this output the marker is its only representation."
)


_LATEX_REF = re.compile(
    r"\\(?:cite[a-zA-Z*]*|ref|eqref|autoref|label)\*?(?:\[[^\]]*\]){0,2}\{[^{}]*\}"
)


_AUTHOR = r"[A-Z][\w'’.-]+(?:\s+(?:et al\.|(?:&|and)\s+[A-Z][\w'’.-]+))*(?:\s+[A-Z][\w'’.-]+)?"


_YEAR = r"(?:19|20)\d{2}[a-z]?"


_AUTHOR_YEAR_ENTRY = rf"{_AUTHOR}\s*,\s*{_YEAR}"


_AUTHOR_YEAR_CITATION = re.compile(rf"\({_AUTHOR_YEAR_ENTRY}(?:\s*;\s*{_AUTHOR_YEAR_ENTRY})*\)")


_NARRATIVE_AUTHOR_YEAR_CITATION = re.compile(
    rf"\b{_AUTHOR}\s+\({_YEAR}(?:\s*;\s*(?:[a-z]|{_YEAR}))*\)"
)


_NUMERIC_CITATION = re.compile(r"\[(?:\d+)(?:\s*[,;–-]\s*\d+)*\]")


# BabelDOC hides formula/citation runs behind {vN}/{fN} placeholders.
# The placeholder is one protected value, never its inner "v1" alone:
# protecting only the identifier inside the braces left the braces and
# the notation fragments around them as visible prose punctuation.
_ENGINE_PLACEHOLDER = re.compile(r"\{[vf]\d+\}", re.IGNORECASE)


# Dimensions ("256x256", "3×3") are one notation unit; the number
# pattern alone protects only the first side, leaving "x256" visible
# for the model to drop or re-space ("256x256" beside "256 × 256").
_DIMENSION = re.compile(
    r"(?<![A-Za-z0-9_])\d+(?:\.\d+)?(?:\s*[x×]\s*\d+(?:\.\d+)?)+(?![A-Za-z0-9_])"
)


_ACRONYM = re.compile(r"(?<![A-Za-z])[A-Z]{2,}(?:-[A-Z0-9]+)*(?:-)?(?![A-Za-z])")


# A line break can split a numbered identifier at its hyphen
# ("ViT- L/16", "Kinet- ics700", "JFT- 300M"). Protecting only the
# digit-bearing tail leaves the head visible prose: the model drops
# or translates it, the marker restores just the tail, and the
# identifier gate -- which joins hyphen breaks -- then rejects every
# candidate, repair included. The whole split identifier is one
# protected value. A hyphen-broken ordinary word ("informa- tion",
# "pre- trained") has no digit in its tail and stays translatable.
_SPLIT_IDENTIFIER = re.compile(
    r"(?<![A-Za-z0-9_])\d+x[A-Z][A-Za-z]+-\s+[a-z]+|"
    r"(?<![A-Za-z0-9_])[A-Za-z][A-Za-z0-9]*-\s+"
    r"[A-Za-z0-9][A-Za-z0-9_./:+-]*\d[A-Za-z0-9_./:+-]*(?![A-Za-z0-9_])"
)


# Fractions and their named approximation guarantees (for example,
# `1/3-MMS`) are single protected values, not separate number and acronym
# markers. Splitting them made real abstracts more fragile to translate.
_FRACTION = re.compile(
    r"(?<![A-Za-z0-9_])[-+−]?\d+(?:\.\d+)?/\d+(?:\.\d+)?"
    r"(?:-[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)*)?(?![A-Za-z0-9_])"
)


_UNIT = re.compile(
    r"(?<![A-Za-z_])(?:°[CF]|μs|ns|ms|s|min|h|Hz|kHz|MHz|GHz|Pa|kPa|MPa|eV|keV|MeV|GeV|"
    r"mW|kW|W|mJ|kJ|J|mm|cm|km|m|kg|mg|μg|g|mL|L|MB|GB|KB|dB)(?![A-Za-z_])",
    re.IGNORECASE,
)


# A labelled cross-reference styled separately from its number is prose.
# Preserve the number without freezing the label or the next word as an ID.
_REFERENCE_LABEL = re.compile(
    r"\b(?:" + "|".join(sorted(REFERENCE_LABEL_WORDS, key=len, reverse=True)) + r")$",
    re.IGNORECASE,
)


def precedes_quantity(text: str) -> bool:
    # A number in a new style run after a preposition is a quantity.
    # Keep case significant: a capitalized scientific symbol can be an ID.
    return bool(_REFERENCE_LABEL.search(text)) or text.rsplit(maxsplit=1)[-1] in FUNCTION_WORDS


def _protected_spans(text: str) -> list[tuple[int, int]]:
    # Single-letter units can also be prose or variables in a markerized formula.
    formula_spans = [match.span() for match in FORMULA_PATTERN.finditer(text)]
    visible_text, visible_offsets, visible_runs = _visible_stream(text)
    styled_visible = uppercase_styled_ranges(visible_text)
    uppercase_prose = is_uppercase_heading(text)
    styled_raw = [
        (visible_offsets[start], visible_offsets[end - 1] + 1) for start, end in styled_visible
    ]
    # Quoted literal strings are whole values: the span covers the
    # quoted content (style tags and engine placeholders inside it
    # merge in below), while the quote marks stay prose punctuation
    # the model may render as Chinese quotes around the marker.
    spans = _literal_quoted_spans(visible_text, visible_offsets, visible_runs)
    spans += [
        match.span()
        for pattern in (
            MARKER_PATTERN,
            _ENGINE_PLACEHOLDER,
            _DIMENSION,
            FORMULA_PATTERN,
            _LATEX_REF,
            _AUTHOR_YEAR_CITATION,
            _NARRATIVE_AUTHOR_YEAR_CITATION,
            _NUMERIC_CITATION,
            _ACRONYM,
            RICH_TAG_PATTERN,
            CODE_PATTERN,
            URL_PATTERN,
            EMAIL_PATTERN,
            _SPLIT_IDENTIFIER,
            IDENTIFIER_WITH_DIGIT_PATTERN,
            _FRACTION,
            NUMBER_PATTERN,
            _UNIT,
            DOTTED_LEADERS_PATTERN,
        )
        for match in pattern.finditer(text)
        if not (
            pattern is _UNIT
            and len(match.group()) == 1
            and not (
                re.search(r"\d\s*$", text[: match.start()])
                or any(
                    formula_start <= match.start() and match.end() <= formula_end
                    for formula_start, formula_end in formula_spans
                )
            )
        )
        if not (
            pattern is _ACRONYM
            and (
                uppercase_prose
                or any(
                    match.start() < styled_end and match.end() > styled_start
                    for styled_start, styled_end in styled_raw
                )
            )
        )
    ]
    if visible_offsets:
        # A style boundary can glue "and" to 29.7 in the visible stream.
        # Keep the decimal point inside the marker even in that case.
        for decimal in re.finditer(r"\d+\.\d+", visible_text):
            start, end = decimal.span()
            if visible_offsets[end - 1] - visible_offsets[start] > end - start - 1:
                spans.append((visible_offsets[start], visible_offsets[end - 1] + 1))
        visible_formula_spans = [match.span() for match in FORMULA_PATTERN.finditer(visible_text)]
        for pattern in (
            _ENGINE_PLACEHOLDER,
            _DIMENSION,
            FORMULA_PATTERN,
            _LATEX_REF,
            _AUTHOR_YEAR_CITATION,
            _NARRATIVE_AUTHOR_YEAR_CITATION,
            _NUMERIC_CITATION,
            _ACRONYM,
            URL_PATTERN,
            EMAIL_PATTERN,
            _SPLIT_IDENTIFIER,
            IDENTIFIER_WITH_DIGIT_PATTERN,
            NUMBER_PATTERN,
            _UNIT,
        ):
            for match in pattern.finditer(visible_text):
                if pattern is IDENTIFIER_WITH_DIGIT_PATTERN:
                    # A style boundary can hide the glue from
                    # separate_model_name ("The<style>10,000</style>",
                    # "L2-<style>regularized</style>"): the visible
                    # stream still proves a prose word is welded to
                    # the value, so the identifier span must not
                    # swallow it. The number/unit spans below still
                    # protect the value itself.
                    if glued_prose_spans(match.group()):
                        continue
                    number = re.search(r"\d", match.group())
                    boundary = match.start() + number.start()
                    split_run = visible_offsets[boundary] > visible_offsets[boundary - 1] + 1
                    if split_run and precedes_quantity(visible_text[:boundary]):
                        continue
                if pattern is _ACRONYM and (
                    uppercase_prose
                    or any(
                        match.start() < styled_end and match.end() > styled_start
                        for styled_start, styled_end in styled_visible
                    )
                ):
                    continue
                if (
                    pattern is _UNIT
                    and len(match.group()) == 1
                    and not (
                        re.search(r"\d\s*$", visible_text[: match.start()])
                        or any(
                            formula_start <= match.start() and match.end() <= formula_end
                            for formula_start, formula_end in visible_formula_spans
                        )
                    )
                ):
                    continue
                start = visible_offsets[match.start()]
                end = visible_offsets[match.end() - 1] + 1
                spans.append((start, end))
    # Keep an enclosing formula, quotation or URL intact even when its
    # contents look like a slot. Coalesce overlaps and touching style runs
    # before inspecting gaps, so both operands have their full extent.
    units: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if units and start <= units[-1][1]:
            units[-1] = (units[-1][0], max(end, units[-1][1]))
        else:
            units.append((start, end))

    # Join fragments of notation such as mAP@{v1}.5, .{v2}. A comma
    # separating a citation and a new quantity still exposes the prose
    # boundary, so the model can place the translation between them.
    merged: list[tuple[int, int]] = []
    for unit in units:
        if merged and _notation_glue_merges(text, merged[-1], unit):
            merged[-1] = (merged[-1][0], unit[1])
        else:
            merged.append(unit)
    return merged


_NOTATION_GLUE_CHARS = frozenset(",;:×·/@^_+-–—=<>)]}%° ")


def _is_notation_glue(gap: str) -> bool:
    if not gap or len(gap) > 5 or not gap.strip():
        return False
    if gap.endswith("."):
        gap = gap[:-1]
    return bool(gap.strip()) and all(char in _NOTATION_GLUE_CHARS for char in gap)


_BRACKET_PAIRS = {"(": ")", "[": "]", "{": "}"}


def _notation_glue_merges(text: str, left: tuple[int, int], right: tuple[int, int]) -> bool:
    gap = text[left[1] : right[0]]
    if not _is_notation_glue(gap):
        return False
    if not re.search(r",\s", gap):
        return True
    if _ENGINE_PLACEHOLDER.search(text[left[0] : left[1]]) or _ENGINE_PLACEHOLDER.search(
        text[right[0] : right[1]]
    ):
        return True
    # Bracket enclosure is judged by the characters immediately
    # outside the merged unit, allowing the whitespace extraction
    # leaves inside brackets ("[ .5, .95 ]").
    before = left[0] - 1
    while before >= 0 and text[before].isspace():
        before -= 1
    after = right[1]
    while after < len(text) and text[after].isspace():
        after += 1
    return before >= 0 and after < len(text) and _BRACKET_PAIRS.get(text[before]) == text[after]


def separate_model_name(text: str) -> str:
    # Keep the dataset identifier intact, but expose its English modifier.
    text = re.sub(r"\b([A-Za-z][A-Za-z0-9]*)-\s*(\d+[A-Z]?)-trained\b", r"\1-\2 trained", text)
    # PDF extraction can join a clause ending in "by" to a digit-led
    # model name. Split only at this boundary, retaining the multiplier.
    text = re.sub(r"\b([a-z]{8,}by)(?=\d+x[A-Z][a-z])", r"\1 ", text)
    # A prose word glued to a numeric identifier ("corresponding2D") is
    # not one indivisible identifier. Keep its readable prefix visible to
    # translation and protect only the numeric part.
    text = separate_residual_prose_prefixes(text)
    # The same weld in its general shapes: a closed-class word glued
    # to a quantity ("to1", "The10,000", "Figure3") and a modifier
    # suffix hyphenated to an identifier core ("L2-regularized").
    # Morphology proves the word is prose (see text_shape); split it
    # out so the model translates it and only the value is marked.
    for start, end in reversed(glued_prose_spans(text)):
        if start > 0 and text[start - 1] == "-":
            text = f"{text[: start - 1]} {text[start:]}"
        else:
            text = f"{text[:end]} {text[end:]}"
    return text


def separate_residual_prose_prefixes(text: str) -> str:
    residual_prefix = "|".join(
        re.escape(word) for word in sorted(RESIDUAL_ENGLISH_WORDS, key=len, reverse=True)
    )
    text = re.sub(
        rf"(?<![A-Za-z])({residual_prefix})(?=\d+[A-Za-z]?(?![A-Za-z]))",
        r"\1 ",
        text,
        flags=re.IGNORECASE,
    )
    # PDF style runs can touch the URL directly; keep the prose word out of
    # the digit-bearing identifier span that URL would otherwise create.
    rich_tags = rf"(?:{RICH_TAG_PATTERN.pattern}\s*)*"
    return re.sub(
        rf"(?<![A-Za-z])({residual_prefix})(?={rich_tags}(?:https?://|doi:\s*10\.))",
        r"\1 ",
        text,
        flags=re.IGNORECASE,
    )


def protect(text: str, *, start: int = 1) -> tuple[str, dict[str, str]]:
    """Assign a compact slot to each span, including any literal slot in the original.

    A caller packing several rows passes the next free number for each row.
    No global counter, cross-job table or opaque model-facing nonce is needed.
    """
    text = separate_model_name(text)
    spans = _protected_spans(text)
    tokens: dict[str, str] = {}
    parts = []
    cursor = 0
    for index, (left, right) in enumerate(spans, start):
        token = f"[[V{index}]]"
        parts.extend((text[cursor:left], token))
        tokens[token] = text[left:right]
        cursor = right
    parts.append(text[cursor:])
    return "".join(parts), tokens


def restore(text: str, tokens: dict[str, str]) -> str:
    """Validate the whole marker multiset and replace exactly once, never recursively."""
    counts = Counter(MARKER_PATTERN.findall(text))
    missing = sum(not counts[token] for token in tokens)
    duplicated = sum(max(0, counts[token] - 1) for token in tokens)
    if missing or duplicated:
        raise ServiceError(
            "PROTECTED_CONTENT_MISMATCH",
            "The model changed a protected formula, number, or citation marker.",
            422,
            details={
                "expected_marker_count": len(tokens),
                "missing_marker_count": missing,
                "duplicated_marker_count": duplicated,
            },
        )
    unexpected = sum(count for key, count in counts.items() if key not in tokens)
    if unexpected:
        raise ServiceError(
            "PROTECTED_CONTENT_MISMATCH",
            "The model returned an unexpected protected-content marker.",
            422,
            details={"expected_marker_count": len(tokens), "unexpected_marker_count": unexpected},
        )
    return MARKER_PATTERN.sub(lambda m: tokens[m.group()], text)
