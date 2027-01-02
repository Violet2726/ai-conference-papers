"""Protect and restore formulas, quantities, citations, identifiers and literals."""

import re
from bisect import bisect_left
from collections import Counter
from collections.abc import Iterable
from decimal import Decimal

from scisvc.errors import ServiceError
from scisvc.literals import _literal_spans, _visible_stream
from scisvc.quality.results import score_bindings
from scisvc.text_shape import (
    AUTHOR_CITATIONS,
    CODE_PATTERN,
    CURRENCY_PREFIX,
    DOTTED_LEADERS_PATTERN,
    DOTTED_NAME,
    EMAIL_PATTERN,
    ENGINE_PLACEHOLDER_PATTERN,
    ENUMERATED_ROW,
    FORMULA_PATTERN,
    IDENTIFIER_WITH_DIGIT_PATTERN,
    MARKER_PATTERN,
    METRIC_AT,
    NUMBER_PATTERN,
    NUMERIC_CITATION,
    OPTIMIZER_PATTERN,
    PERCENT_PAIR,
    RICH_TAG_PATTERN,
    SIMPLE_TUPLE,
    SPLIT_IDENTIFIER,
    TEMPLATE_FIELD_PATTERN,
    UNCLOSED_MARKER,
    URL_PATTERN,
    abbreviation_end,
    following_citation,
    formula_calls,
    glued_prose_spans,
    is_uppercase_heading,
    numbered_names,
    paired_series,
    spaced_digit_groups,
    uppercase_styled_ranges,
)
from scisvc.vocabulary import (
    FUNCTION_WORDS,
    REFERENCE_LABEL_WORDS,
    REFERENCE_NAMES,
    RESIDUAL_ENGLISH_WORDS,
)

# Protected-content markers (see protect()) are invisible to the model
# unless the prompt explains them: without the contract the model
# guesses, writes the value a marker represents literally beside it,
# and restoration doubles every number (2015 becomes 20152015), so
# validation rejects a translation the user already paid for. Every
# request that carries markers must state this contract.
MARKER_CONTRACT = (
    "Tokens like [[V1]] are protected-content markers. Each restores a number, citation, "
    "formula, identifier or quoted literal. Copy every marker exactly once, unchanged. "
    "Never invent or edit markers. Never write the value a marker represents, even if "
    "revealed by notation, context or a glossary. Keep separating spaces where present. "
    "When reordering prose, move complete expressions with their referents, preserving "
    "variable roles, comparison direction, units, attached citations and balanced formatting."
)


_LATEX_REF = re.compile(
    r"\\(?:cite[a-zA-Z*]*|ref|eqref|autoref|label)\*?(?:\[[^\]]*\]){0,2}\{[^{}]*\}"
)


# BabelDOC hides formula/citation runs behind {vN}/{fN} placeholders.
# The placeholder is one protected value, never its inner "v1" alone:
# protecting only the identifier inside the braces left the braces and
# the notation fragments around them as visible prose punctuation.


# Dimensions ("2D", "256x256", "3×3") are one notation unit; the number
# pattern alone protects only the first side, leaving "x256" visible
# for the model to drop or re-space ("256x256" beside "256 × 256").
DIMENSION = re.compile(
    r"(?<![A-Za-z0-9_])\d+(?:D|(?:\.\d+)?(?:\s*[xX×]\s*\d+(?:\.\d+)?)+)(?![A-Za-z0-9_])"
)


# A capitalized stem followed by a run of capitals is often a single
# technical abbreviation. Protect it as a whole so the glossary and
# renderer cannot transliterate just the stem. Ordinary title case and
# CamelCase words alone do not establish this shape.
ACRONYM = re.compile(r"(?<![A-Za-z])(?:[A-Z][a-z]+)?[A-Z]{2,}(?:-[A-Z0-9]+)*-?(?![A-Za-z])")
# The prefix alone may identify an entire family. Require a reference
# directly after the complete name before freezing a mixed-case suffix.
_COMPOUND_ID = re.compile(
    r"(?<![A-Za-z0-9_-])[A-Z]{2,}(?:-\s*[A-Z][A-Za-z0-9]{1,40}){1,12}(?![A-Za-z0-9_-])"
)


def named_slot(value: str) -> bool:
    """Classify an already protected name without freezing ordinary modifiers."""
    return bool(
        ACRONYM.fullmatch(value) or _COMPOUND_ID.fullmatch(value) or DOTTED_NAME.fullmatch(value)
    )


# Fractions and their named approximation guarantees (for example,
# `1/3-MMS`) are single protected values, not separate number and acronym
# markers. Splitting them made real abstracts more fragile to translate.
_FRACTION = re.compile(
    r"(?<![A-Za-z0-9_])[-+−]?\d+(?:\.\d+)?/\d+(?:\.\d+)?"
    r"(?:-[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)*)?(?![A-Za-z0-9_])"
)


_UNIT = re.compile(
    r"(?<![^\W\d])(?:°[CF]|μs|ns|ms|s|min|h|Hz|kHz|MHz|GHz|Pa|kPa|MPa|eV|keV|MeV|GeV|"
    r"mW|kW|W|mJ|kJ|J|mm|cm|km|m|kg|mg|μg|g|mL|L|MB|GB|KB|dB)(?![^\W\d]|[\u0300-\u036f])",
    re.IGNORECASE,
)


# A labelled cross-reference styled separately from its number is prose.
# Preserve the number without freezing the label or the next word as an ID.
_REFERENCE_LABEL = re.compile(
    r"\b(?:" + "|".join(sorted(REFERENCE_LABEL_WORDS, key=len, reverse=True)) + r")\.?$",
    re.IGNORECASE,
)


def precedes_quantity(text: str) -> bool:
    # A number in a new style run after a preposition is a quantity.
    # Keep case significant: a capitalized scientific symbol can be an ID.
    return bool(_REFERENCE_LABEL.search(text)) or text.rsplit(maxsplit=1)[-1] in FUNCTION_WORDS


# A reported result and the change or uncertainty attached to it are one
# measurement. The PDF engine may hide a sign and leading digits inside a
# formula token. Match visible text so style boundaries stay inside the value.
_OPERAND = (
    rf"(?:{NUMBER_PATTERN.pattern}|[+−-]?{ENGINE_PLACEHOLDER_PATTERN.pattern}(?:\.\d+[%‰]?|[%‰]))"
)
MEASUREMENT = re.compile(rf"{_OPERAND}\s*(?:±\s*{_OPERAND}|\(\s*(?:±\s*)?{_OPERAND}\s*\))")


# Keep a formula token and its argument list together even
# when commas have their own PDF style runs. A prose argument is visible.
_SLOT = ENGINE_PLACEHOLDER_PATTERN.pattern
_SECTION = re.compile(rf"§\s*(?:\d+(?:\.\d+)*|{_SLOT})")


def _split_delimiters(text: str):
    """Keep the exposed half of a bracket pair attached to its engine token.

    A formula may end one glyph before its closing bracket. Moving the
    formula in Chinese must move that bracket with it. A visible pair
    enclosing prose is ordinary punctuation and stays editable.
    """
    if not ENGINE_PLACEHOLDER_PATTERN.search(text):
        return
    pending = []
    unmatched = set()
    for i, char in enumerate(text):
        if char in "([":
            pending.append(i)
        elif char in ")]":
            if pending and _BRACKET_PAIRS[text[pending[-1]]] == char:
                pending.pop()
            else:
                unmatched.add(i)
    unmatched.update(pending)
    if unmatched:
        for match in ENGINE_PLACEHOLDER_PATTERN.finditer(text):
            start, end = match.span()
            while start - 1 in unmatched and text[start - 1] in "([":
                start -= 1
            while end in unmatched and text[end] in ")]":
                end += 1
            if (start, end) != match.span():
                yield start, end


def _typeset_references(text: str, formulas: dict[str, str]):
    """A numbered citation may start and end in different printed slots.

    Only a complete list of numbers and ranges is atomic. Formula operands,
    separate citations and the surrounding caption must remain independent.
    """
    start = None
    for match in ENGINE_PLACEHOLDER_PATTERN.finditer(text):
        glyph = formulas.get(match[0], "").strip()
        if "[" in glyph:
            start = match.start() if glyph.startswith("[") else None
        if "]" not in glyph or start is None:
            continue
        if start < match.start():
            group = ENGINE_PLACEHOLDER_PATTERN.sub(
                lambda m: formulas.get(m[0], m[0]), text[start : match.end()]
            )
            # Intervals whose two brackets are drawn inside separate
            # slots have the same requirement: the comma is notation.
            if NUMERIC_CITATION.fullmatch(group.rstrip(" .,;:")) or re.fullmatch(
                r"\[\s*[+−-]?(?:\d+(?:\.\d+)?|\.\d+)\s*,\s*[+−-]?(?:\d+(?:\.\d+)?|\.\d+)\s*\]",
                group,
            ):
                yield start, match.end()
        start = None


def _typeset_literals(text: str, formulas: dict[str, str] | None):
    """Match literal fields, tuples and addresses across typeset punctuation."""
    if not formulas:
        return
    pieces, offsets = [], []
    last = 0
    address = "://" in text
    for slot in ENGINE_PLACEHOLDER_PATTERN.finditer(text):
        glyph = formulas.get(slot[0], "").strip()
        # One cluster can also include a delimiter or number on the
        # outside of a field. Only the edge facing the name matters.
        if glyph.endswith("<"):
            glyph = "<"
        elif glyph.startswith(">"):
            glyph = ">"
        elif not (
            len(glyph) == 1
            and (
                address
                and glyph in "_-./%~?#&="
                or glyph in "_-"
                and "{" in text
                or glyph == "="
                and "," in text
            )
        ):
            continue
        # Ignore spaces inserted around placeholders by text normalization.
        before = text[last : slot.start()].rstrip(" ")
        pieces.append(before + glyph)
        offsets.extend(range(last, last + len(before)))
        offsets.append(slot.start())
        last = slot.end() + text.startswith(" ", slot.end())
    if last:
        pieces.append(text[last:])
        offsets.extend(range(last, len(text) + 1))
        surface = "".join(pieces)
        for pattern in (TEMPLATE_FIELD_PATTERN, URL_PATTERN, SIMPLE_TUPLE):
            for token in pattern.finditer(surface):
                start, end = offsets[token.start()], offsets[token.end()]
                yield start, end - text[end - 1].isspace()


_CODE_NAME = re.compile(r"\b[A-Za-z][a-zA-Z0-9]*(?:_[A-Za-z0-9]+)+\b")

# Protect comma-separated metric lists together. After two explicit
# cutoffs a trailing abbreviation is part of the same list. A conjunction,
# prose or the next measurement still separates independent claims.
METRIC_RUN = re.compile(
    rf"{METRIC_AT.pattern}(?:,\s*{METRIC_AT.pattern}"
    rf"(?:,\s*(?:{METRIC_AT.pattern}|[a-z]?[A-Z]{{2,10}}(?![A-Za-z0-9_@-]))){{0,6}})?"
)

_VALUES = (
    ENGINE_PLACEHOLDER_PATTERN,
    TEMPLATE_FIELD_PATTERN,
    OPTIMIZER_PATTERN,
    DIMENSION,
    _LATEX_REF,
    *AUTHOR_CITATIONS,
    NUMERIC_CITATION,
    ACRONYM,
    _COMPOUND_ID,
    DOTTED_NAME,
    URL_PATTERN,
    EMAIL_PATTERN,
    SPLIT_IDENTIFIER,
    IDENTIFIER_WITH_DIGIT_PATTERN,
    PERCENT_PAIR,
    NUMBER_PATTERN,
    _UNIT,
)


_NAME_SHAPE = r"[A-Z][a-zA-Z]{1,32}(?: [A-Z][a-zA-Z]{1,32}){1,3}"
_PROJECT_PREFIX = re.compile(r"^([A-Za-z][A-Za-z0-9]*(?:[._-][A-Za-z0-9]+)+)(?=\s*[:(–—]|\s+-\s|$)")


def section_model_name(text: str) -> str:
    """A selected page may identify the named method without the title page.

    Require the *same* name as a numbered heading and as the authors' model
    in running text. A heading in title case alone is not a proper name.
    """
    headings = set(re.findall(rf"(?m)^\d+(?:\.\d+)*\.? +({_NAME_SHAPE}) *$", text))
    if not headings:
        return ""
    subjects = set(
        re.findall(
            rf"\b[Oo]ur ({_NAME_SHAPE}) "
            r"(?:(?:is|was) (?:pre-?trained|trained|fine-?tuned)\b|outperforms\b|achieves\b)",
            " ".join(text.split()),
        )
    )
    names = headings & subjects
    return names.pop() if len(names) == 1 else ""


def _project_name(heading: str, body: str, monospace: Iterable[str]) -> str:
    # A hyphenated English term is not sufficient. The same spelling
    # must also be printed as a literal, or be the project path itself.
    prefix = _PROJECT_PREFIX.match(heading)
    if not prefix or len(prefix[1]) > 64:
        return ""
    name = prefix[1]
    if name not in body or (heading == body.strip() and body.count(name) == 1):
        return ""
    if name in monospace:
        return name
    for code in CODE_PATTERN.finditer(body):
        value = code[0]
        value = value[1:-1] if value.startswith("`") else value.partition(">")[2].rpartition("<")[0]
        if value.strip() == name:
            return name
    for link in URL_PATTERN.finditer(body):
        if link[0].lower().startswith(("https://", "http://")):
            path = link[0].partition("#")[0].partition("?")[0].rstrip("/")
            path = path.partition("://")[2].partition("/")[2]
            if path.rpartition("/")[2].removesuffix(".git") == name:
                return name
    return ""


def introduced_name(title: str, body: str, *, monospace: Iterable[str] = ()) -> str:
    """Require evidence outside the title before treating a prefix as a name."""
    heading = title.strip()
    if project := _project_name(heading, body, monospace):
        return project
    match = re.match(rf"^({_NAME_SHAPE}):\s", heading)
    if not match:
        return ""
    name = match[1]
    introduction = re.search(
        r"(?i:\b(?:we (?:introduce|present|propose|release)|"
        r"this (?:paper|work) (?:introduces|presents|proposes))) "
        + re.escape(name)
        + r"(?:[0-9*†‡]+)?(?:, (?:an?|the) |[.])",
        " ".join(body.split()),
    )
    return name if introduction else ""


_REF_NOUN = "|".join(sorted(REFERENCE_NAMES, key=len, reverse=True))
_LOCATOR = r"(?:\d+(?:\.\d+)*|\(\d+(?:\.\d+)*\))"
_REFERENCE_LIST = re.compile(
    rf"""(?<![/"“'])\b(?i:{_REF_NOUN})(?P<plural>[sS]?)\.?\s*"""
    rf"(?P<series>{_LOCATOR}(?:,\s*{_LOCATOR}){{1,7}}"
    rf"(?P<join>,?\s+(?P<word>and|or)\s+){_LOCATOR})(?![\w%‰/-]|[.,]\d)"
)


def _bind_locators(text, visible, offsets, runs, spans, bindings):
    """A shared reference noun governs the entire list, across PDF link runs.

    Coalesce only complete slots. Keep any enclosing quotation, code or
    formula opaque, and keep the individual clickable runs in the result.
    """
    if "," not in visible or not (" and " in visible or " or " in visible):
        return
    for match in _REFERENCE_LIST.finditer(visible):
        if re.search(r",\d{3}\b", match["series"]):
            continue  # A grouping comma can be part of a count.
        a, b = match.span("series")
        if not match["plural"]:
            # "In Figure 2, 4 and 5 samples ..." can report two counts.
            # Without a plural noun require a distinct printed run for
            # each locator, as produced by separately linked references.
            labels = [runs[a + m.start()] for m in re.finditer(_LOCATOR, match["series"])]
            if not all(labels) or len(set(labels)) != len(labels):
                continue
        start, end = offsets[a], offsets[b - 1] + 1
        if visible[a - 1].isalpha() and start == offsets[a - 1] + 1:
            continue  # A fused identifier with no style break.
        i = bisect_left(spans, (start,))
        if i and spans[i - 1][1] > start:
            i -= 1
        j = bisect_left(spans, (end,))
        if i == j:
            continue
        left, right = min(start, spans[i][0]), max(end, spans[j - 1][1])
        if RICH_TAG_PATTERN.sub("", text[left:start] + text[end:right]).strip():
            continue
        raw = text[left:right]
        join = match["join"]
        if join not in raw:
            continue
        value = raw.replace(join, " 和 " if match["word"] == "and" else " 或 ", 1)
        bindings[left, right] = re.sub(r",\s*", "、", value)
        spans[i:j] = [(left, right)]


def _protected_spans(
    text: str,
    formulas: dict[str, str] | None,
    name: str,
    bindings: dict[tuple[int, int], str] | None,
) -> list[tuple[int, int]]:
    # The title delimiter separates the attested name from prose, even
    # when no space was printed. Scan with a boundary at the same offset.
    # protect() still slices the untouched input, including its colon.
    if name and text.startswith(name + ":"):
        text = text.replace(":", " ", 1)
    # Single-letter units can also be prose or variables in a markerized formula.
    visible_text, visible_offsets, visible_runs = _visible_stream(text)
    # Read delimiters once without PDF styles between an amount and its sign.
    visible_formula_spans = [match.span() for match in FORMULA_PATTERN.finditer(visible_text)]
    formula_spans = [
        (visible_offsets[a], visible_offsets[b - 1] + 1) for a, b in visible_formula_spans
    ]
    styled_visible = uppercase_styled_ranges(visible_text)
    uppercase_prose = is_uppercase_heading(text)
    styled_raw = [
        (visible_offsets[start], visible_offsets[end - 1] + 1) for start, end in styled_visible
    ]
    # Quoted literal strings are whole values: the span covers the
    # quoted content (style tags and engine placeholders inside it
    # merge in below), while the quote marks stay prose punctuation
    # the model may render as Chinese quotes around the marker.
    spans = _literal_spans(visible_text, visible_offsets, visible_runs)
    spans.extend(formula_spans)
    if name and " " not in name:
        token = rf"(?<![A-Za-z0-9./_+-]){re.escape(name)}(?![A-Za-z0-9/_+-]|\.[A-Za-z0-9])"
        for m in re.finditer(token, visible_text):
            spans.append((visible_offsets[m.start()], visible_offsets[m.end() - 1] + 1))
    elif name:
        for m in re.finditer(rf"(?<![a-zA-Z]){re.escape(name)}(?![a-zA-Z])", visible_text):
            spans.append((visible_offsets[m.start()], visible_offsets[m.end() - 1] + 1))
        # Footnote markers may absorb the final word of an italicized name.
        # Preserve its prefix only when the glyph reading proves that seam.
        prefix, _, tail = name.rpartition(" ")
        for m in ENGINE_PLACEHOLDER_PATTERN.finditer(visible_text):
            glyphs = (formulas or {}).get(m[0], "")
            if not re.fullmatch(re.escape(tail) + r"[0-9*†‡]*", glyphs):
                continue
            if head := re.search(rf"(?<!\w){re.escape(prefix)}\s*$", visible_text[: m.start()]):
                spans.append((visible_offsets[head.start()], visible_offsets[m.end() - 1] + 1))
    for start, end in _typeset_literals(visible_text, formulas):
        spans.append((visible_offsets[start], visible_offsets[end - 1] + 1))
    if formulas:
        for start, end in _typeset_references(visible_text, formulas):
            spans.append((visible_offsets[start], visible_offsets[end - 1] + 1))
        # A glyph cluster can span two adjacent references. The only
        # editable characters in a list of dotted identifiers may be
        # its decimal points. Bind each point to the digits on both
        # sides, including pairs of opaque clusters across style runs.
        previous_digit = None
        for slot in ENGINE_PLACEHOLDER_PATTERN.finditer(visible_text):
            glyph = formulas.get(slot[0], "").strip()
            # The integer can be an opaque signed glyph while the
            # fraction starts the following prose style. A style
            # boundary must not separate the two halves of the value.
            if re.fullmatch(r"[+−-]?\d+", glyph) and (
                fraction := re.match(r"\.\d+", visible_text[slot.end() :])
            ):
                last = slot.end() + fraction.end() - 1
                spans.append((visible_offsets[slot.start()], visible_offsets[last] + 1))
            i = slot.start()
            if (
                i >= 2
                and visible_text[i - 1] == "."
                and (visible_text[i - 2].isdecimal() or previous_digit == i - 1)
                and glyph[:1].isdecimal()
            ):
                spans.append((visible_offsets[i - 1], visible_offsets[slot.end() - 1] + 1))
            previous_digit = slot.end() if glyph[-1:].isdecimal() else None
    if marker := ENUMERATED_ROW.match(visible_text):
        spans.append((visible_offsets[0], visible_offsets[marker.end() - 1] + 1))
    spans.extend(_split_delimiters(text))
    if bindings:
        spans.extend(bindings)
    # Literal markup and syntax are read from the original. Measurements
    # and split operators depend on the visible order across style boundaries.
    for pattern in (
        MARKER_PATTERN,
        UNCLOSED_MARKER,
        CODE_PATTERN,
        _FRACTION,
        DOTTED_LEADERS_PATTERN,
        _LABEL_LIST,
    ):
        spans.extend(match.span() for match in pattern.finditer(text))
    spans.extend(
        (visible_offsets[a], visible_offsets[b - 1] + 1)
        for a, b in formula_calls(visible_text, formulas)
    )
    spans.extend(
        (visible_offsets[item.start()], visible_offsets[item.end() - 1] + 1)
        for item in numbered_names(visible_text)
    )
    spans.extend(
        (visible_offsets[a], visible_offsets[b - 1] + 1) for a, b in paired_series(visible_text)
    )
    spans.extend(
        (visible_offsets[m.start()], visible_offsets[m.end() - 1] + 1)
        for m in spaced_digit_groups(visible_text)
    )
    for pattern in (CURRENCY_PREFIX, MEASUREMENT, _SECTION, SIMPLE_TUPLE, _CODE_NAME, METRIC_RUN):
        spans.extend(
            (visible_offsets[m.start()], visible_offsets[m.end() - 1] + 1)
            for m in pattern.finditer(visible_text)
        )

    def collect(surface: str, *, joined: bool = False) -> None:
        for pattern in _VALUES:
            for match in pattern.finditer(surface):
                start, end = match.span()
                if joined:
                    # Joining styles can turn a label and a value into a
                    # fictitious identifier. The original runs disambiguate it.
                    if pattern is IDENTIFIER_WITH_DIGIT_PATTERN:
                        number = re.search(r"\d", match[0])
                        # A caption can end a styled label with a colon
                        # immediately before a separate dataset identifier.
                        # Joining the runs would hide the label's last word
                        # inside a synthetic identifier (e.g. "two:SA-1B").
                        label, sep, identifier = match[0].partition(":")
                        boundary = start + len(label) + 1
                        if (
                            sep
                            and re.fullmatch("[a-z]{2,}", label)
                            and re.search(r"[A-Za-z]\s+$", surface[max(0, start - 16) : start])
                            and identifier[:1].isalpha()
                            and IDENTIFIER_WITH_DIGIT_PATTERN.fullmatch(identifier)
                            and visible_offsets[boundary] > visible_offsets[boundary - 1] + 1
                        ):
                            continue
                        if glued_prose_spans(match[0]) or any(
                            visible_offsets[i] > visible_offsets[i - 1] + 1
                            and precedes_quantity(surface[:i])
                            for i in range(start + 1, start + number.start() + 1)
                        ):
                            continue
                    start, end = visible_offsets[start], visible_offsets[end - 1] + 1
                if pattern in (ACRONYM, _COMPOUND_ID) and (
                    uppercase_prose
                    or any(start < b and end > a for a, b in styled_raw)
                    or (pattern is _COMPOUND_ID and not following_citation(match))
                ):
                    continue
                # A compound such as min-max or min-sum is not a duration.
                # Freezing only one half hides the glossary phrase from the model.
                if (
                    pattern is _UNIT
                    and match[0].casefold() == "min"
                    and not re.search(r"\d\s*$", surface[: match.start()])
                    and (
                        re.match(r"\s*[-‐‑–−/]\s*[A-Za-z]", surface[match.end() :])
                        or re.search(r"[A-Za-z]\s*[-‐‑–−/]\s*$", surface[: match.start()])
                    )
                ):
                    continue
                # Do not turn a name prefix such as “Ms.” into a unit
                # marker and leave the period as a sentence break.
                if (
                    pattern is _UNIT
                    and (
                        len(match[0]) == 1
                        or abbreviation_end(surface[match.start() : match.end() + 1])
                    )
                    and not (
                        re.search(r"\d\s*$", surface[: match.start()])
                        or any(a <= start and end <= b for a, b in formula_spans)
                    )
                ):
                    continue
                spans.append((start, end))

    collect(text)
    if visible_text != text:
        collect(visible_text, joined=True)
        for decimal in re.finditer(r"\d+\.\d+", visible_text):
            start, end = decimal.span()
            if visible_offsets[end - 1] - visible_offsets[start] > end - start - 1:
                spans.append((visible_offsets[start], visible_offsets[end - 1] + 1))
    # When a single protected value fills a run, include any padding
    # inside its tags. Otherwise the model can place prose inside a link.
    boundaries = set()
    if "<" in text:
        # Find the furthest extent of each value touching a style boundary.
        values = sorted(spans)
        starts = dict(values)
        ends = {b: a for a, b in reversed(values)}
        opening = None
        for tag in RICH_TAG_PATTERN.finditer(text):
            spans.append(tag.span())
            if tag[0].startswith("</"):
                if opening is not None:
                    opened = opening.end()
                    value = text[opened : tag.start()]
                    left = tag.start() - len(value.lstrip())
                    right = opened + len(value.rstrip())
                    # Bind a styled separator only between protected values.
                    # Final sentence punctuation must stay movable, as must
                    # a linked section letter independent of its label.
                    if (
                        starts.get(left) == right
                        or (
                            opening.start() in ends
                            and tag.end() in starts
                            and _is_notation_glue(value)
                        )
                        or (
                            re.fullmatch("[A-Z]", value.strip())
                            and _REFERENCE_LABEL.search(
                                visible_text[: bisect_left(visible_offsets, left)].rstrip()
                            )
                        )
                    ):
                        spans.append((opened, tag.start()))
                    elif (
                        opened in starts
                        and tag.start() in ends
                        and re.search(r"[A-Za-z]{2}", text[starts[opened] : ends[tag.start()]])
                    ):
                        # Independent values at opposite ends of styled prose
                        # may trade places. Keep the brackets in reading order.
                        boundaries.update((opened, tag.start()))
                opening = None
            else:
                opening = tag

    # Keep an enclosing formula, quotation or URL intact even when its
    # contents look like a slot. Coalesce overlaps and touching style runs
    # before inspecting gaps, so both operands have their full extent.
    units: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if units and (start < units[-1][1] or start == units[-1][1] and start not in boundaries):
            units[-1] = (units[-1][0], max(end, units[-1][1]))
        else:
            units.append((start, end))

    # Join fragments of notation such as mAP@{v1}.5, .{v2}. A comma
    # separating a citation and a new quantity still exposes the prose
    # boundary, so the model can place the translation between them.
    merged: list[tuple[int, int]] = []
    for unit in units:
        if merged and _notation_glue_merges(text, merged[-1], unit, formulas):
            merged[-1] = (merged[-1][0], unit[1])
        else:
            merged.append(unit)
    if bindings is not None:
        _bind_locators(text, visible_text, visible_offsets, visible_runs, merged, bindings)
    return merged


# Brackets belong to their own pairs. Joining a closing parenthesis to a
# following value can hide just half a pair, e.g. "(ID) (Author, 2025)".
# _split_delimiters already handles a fence owned by an opaque token.
_NOTATION_GLUE_CHARS = frozenset(",;:×·/@^_+-–—=<>%° ")


def _is_notation_glue(gap: str) -> bool:
    if not gap or len(gap) > 5 or not gap.strip():
        return False
    if gap.endswith("."):
        gap = gap[:-1]
    return bool(gap.strip()) and all(char in _NOTATION_GLUE_CHARS for char in gap)


_BRACKET_PAIRS = {"(": ")", "[": "]", "{": "}"}


def _notation_glue_merges(
    text: str, left: tuple[int, int], right: tuple[int, int], formulas: dict[str, str] | None = None
) -> bool:
    gap = text[left[1] : right[0]]
    if not _is_notation_glue(gap):
        return False
    # A reference followed immediately by an equation ends at its
    # locator. A dropped space must not turn both into a numeric tuple.
    if (
        gap.strip() == ","
        and text[left[0] : left[1]].isdecimal()
        and ENGINE_PLACEHOLDER_PATTERN.match(text, right[0])
        and _REFERENCE_LABEL.search(text[: left[0]].rstrip())
    ):
        return False
    # A comma followed by a separately styled signed result can lose
    # its space in extraction. Do not weld that result to the preceding
    # model identifier. Bracketed tuples and citations stay atomic.
    if formulas and gap == "," and text.startswith("</style>", right[0]):
        name = RICH_TAG_PATTERN.sub("", text[left[0] : left[1]]).strip()
        slot = ENGINE_PLACEHOLDER_PATTERN.match(text, right[0] + len("</style>"))
        if (
            slot
            and re.fullmatch(r"[A-Za-z][\w./-]*\d[\w./-]*", name)
            and re.match(r"[+−-]\d", formulas.get(slot[0], ""))
        ):
            return False
    # A colon introducing a caption is not a ratio. Keep a leading
    # technical name separate from the caption number, even across styles.
    if (
        gap.rstrip() == ":"
        and gap[-1].isspace()
        and re.match(r"[A-Za-z]", RICH_TAG_PATTERN.sub("", text[right[0] : right[1]]).strip())
    ):
        return False
    # Notation must have content on both sides of the punctuation.
    # Merging a style boundary by itself hides sentence punctuation.
    if any(not RICH_TAG_PATTERN.sub("", text[a:b]).strip() for a, b in (left, right)):
        return False
    if not re.search(r",\s", gap):
        return True
    # An engine token can stand for part of a decimal interval. Its
    # presence elsewhere in the value says nothing about this comma.
    if gap.rstrip().endswith(".") and ENGINE_PLACEHOLDER_PATTERN.match(text, right[0]):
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
    """Repair extraction seams in prose without editing literal spellings."""
    if not re.search(r"\d|://", text):
        return text
    # Most rows contain no joined words. Only build a second view of a row
    # when a proposed change could touch a literal or a URL touches prose.
    proposed = _separate_prose(text)
    if proposed == text and not re.search(r"\S(?:https?://|doi:)", text, re.IGNORECASE):
        return text
    visible, offsets, runs = _visible_stream(text)
    fixed = [(a, b, False) for a, b in _literal_spans(visible, offsets, runs)]
    for pattern in (FORMULA_PATTERN, CODE_PATTERN, URL_PATTERN, EMAIL_PATTERN):
        if pattern is EMAIL_PATTERN and "@" not in visible:
            continue
        for match in pattern.finditer(visible):
            fixed.append(
                (offsets[match.start()], offsets[match.end() - 1] + 1, pattern is URL_PATTERN)
            )
    if not fixed:
        return proposed
    cursor = 0
    parts = []
    for start, end, address in sorted(fixed):
        if start > cursor:
            parts.append(_separate_prose(text[cursor:start], before_url=address))
        if end > cursor:
            parts.append(text[max(start, cursor) : end])
            cursor = end
    parts.append(_separate_prose(text[cursor:]))
    return "".join(parts)


_PROSE_PREFIX = "|".join(
    re.escape(word) for word in sorted(RESIDUAL_ENGLISH_WORDS, key=len, reverse=True)
)


def _separate_prose(text: str, *, before_url: bool = False) -> str:
    # Keep the dataset identifier intact, but expose its English modifier.
    text = re.sub(r"\b([A-Za-z][A-Za-z0-9]*)-\s*(\d+[A-Z]?)-trained\b", r"\1-\2 trained", text)
    # PDF extraction can join a clause ending in "by" to a digit-led
    # model name. Split only at this boundary, retaining the multiplier.
    text = re.sub(r"\b([a-z]{8,}by)(?=\d+x[A-Z][a-z])", r"\1 ", text)
    # A prose word glued to a numeric identifier ("corresponding2D") is
    # not one indivisible identifier. Keep its readable prefix visible to
    # translation and protect only the numeric part.
    text = re.sub(
        rf"(?<![A-Za-z])({_PROSE_PREFIX})(?=\d+[A-Za-z]?(?![A-Za-z]))",
        r"\1 ",
        text,
        flags=re.IGNORECASE,
    )
    if before_url:
        # The address can touch a prose word through opening style tags.
        text = re.sub(
            rf"(?<![A-Za-z])({_PROSE_PREFIX})(?=(?:{RICH_TAG_PATTERN.pattern}\s*)*\Z)",
            r"\1 ",
            text,
            flags=re.IGNORECASE,
        )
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


_COUNT = re.compile(
    r"(?<![\w.,/+−–-])([0-9]{1,9}(?:\.[0-9]{1,9})?)\s+(thousand|million|billion)\b(?![-/])",
    re.IGNORECASE,
)
_SHARED_SCALE = re.compile(r"\d\s*(?:[,–−-]|to|or|and)\s*$", re.IGNORECASE)


def _render_count(match: re.Match[str]) -> str:
    # If endpoints share one multiplier ("3 to 5 million"), changing
    # only the second coefficient would silently change the interval.
    if _SHARED_SCALE.search(match.string[: match.start()]):
        return match[0]
    number = Decimal(match[1])
    power = {"thousand": 3, "million": 6, "billion": 9}[match[2].casefold()]
    if number.scaleb(power) < 10_000:
        return match[0]
    scale = 8 if number.scaleb(power) >= 100_000_000 else 4
    value = format(number.scaleb(power - scale), "f")
    if "." in value:
        value = value.rstrip("0").rstrip(".")
    return value + (" 亿" if scale == 8 else " 万")


def localized_counts(text: str) -> str:
    """Expected Chinese numerical surface for explicitly scaled prose counts."""
    if not _COUNT.search(text):
        return text
    return restore(*protect(text, translate_counts=True))


# A number elsewhere in the sentence can quantify the entire series.
# Only parallel labels with the same stem form a single referent.
_LABEL_LIST = re.compile(
    r"(?<![\w/-])(?P<stem>[A-Za-z]+)\d+(?:,\s*(?P=stem)\d+)+,?\s+(and|or)\s+(?P=stem)\d+(?![\w/-]|\.\d)"
)


def protect(
    text: str,
    *,
    start: int = 1,
    translate_counts: bool = False,
    formulas: dict[str, str] | None = None,
    name: str = "",
) -> tuple[str, dict[str, str]]:
    """Assign a compact slot to each span, including any literal slot in the original.

    A caller packing several rows passes the next free number for each row.
    No global counter, cross-job table or opaque model-facing nonce is needed.
    """
    text = separate_model_name(text)
    bindings = score_bindings(text) if translate_counts else {}
    spans = _protected_spans(text, formulas, name, bindings if translate_counts else None)
    tokens: dict[str, str] = {}
    parts = []
    cursor = 0
    for i, (left, right) in enumerate(spans):
        token = f"[[V{start + i}]]"
        parts.extend((text[cursor:left], token))
        value = bindings.get((left, right), text[left:right])
        # Only an isolated numeric slot can consume the following
        # magnitude. Formulas, literal templates and URLs stay opaque.
        if (
            translate_counts
            and (count := _COUNT.match(text, left))
            and count.end(1) == right
            and (i + 1 == len(spans) or count.end() <= spans[i + 1][0])
        ):
            rendered = _render_count(count)
            if rendered != count[0]:
                value, right = rendered, count.end()
        if translate_counts and (group := _LABEL_LIST.fullmatch(value)):
            join = " 和 " if group[2] == "and" else " 或 "
            labels = re.findall(re.escape(group[1]) + r"\d+", value)
            value = "、".join(labels[:-1]) + join + labels[-1]
        tokens[token] = value
        cursor = right
    parts.append(text[cursor:])
    return "".join(parts), tokens


def restore(text: str, tokens: dict[str, str]) -> str:
    """Validate the whole marker multiset and replace exactly once, never recursively."""
    if UNCLOSED_MARKER.search(text):
        raise ServiceError(
            "PROTECTED_CONTENT_MISMATCH",
            "The model returned an incomplete protected-content marker.",
            422,
        )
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
    # Look for a second, literal expression next to the original glyphs.
    # Never pair delimiters across a slot: masking part of a malformed or
    # nested expression can make the surrounding text look like new math.
    if ("$" in text or "\\" in text) and any(
        FORMULA_PATTERN.search(part) for part in MARKER_PATTERN.split(text)
    ):
        raise ServiceError(
            "PROTECTED_CONTENT_MISMATCH",
            "The model introduced an unprotected formula.",
            422,
            details={"unexpected_formula": True},
        )
    # The model sees a single numerical marker. A space it inserts
    # after that number would separate the restored Han scale from
    # its following Chinese measure word.
    if any(value.endswith((" 万", " 亿")) for value in tokens.values()):
        text = re.sub(
            rf"({MARKER_PATTERN.pattern})[ \t]+(?=[\u3400-\u9fff])",
            lambda m: m[1] if tokens[m[1]].endswith((" 万", " 亿")) else m[0],
            text,
        )
    return MARKER_PATTERN.sub(lambda m: tokens[m.group()], text)
