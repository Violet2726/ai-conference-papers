"""Protected-content markers: hide values from the model, restore them after.

Formulas, citations, numbers, URLs, identifiers, quoted literal
strings and similar values are replaced by markers before translation
and restored verbatim afterwards, so the model translates prose
around them without ever rewriting the values themselves. This module
owns that mechanism -- which spans are protected, the marker contract
every request carrying markers must state, and restoration -- and
nothing about whether a row should be translated
(``content_classification``) or whether a returned translation is
acceptable (``translation_quality``).
"""

import re

from scisvc.errors import ServiceError
from scisvc.text_shape import (
    CODE_PATTERN,
    DOTTED_LEADERS_PATTERN,
    EMAIL_PATTERN,
    FORMULA_PATTERN,
    FUNCTION_WORDS,
    IDENTIFIER_WITH_DIGIT_PATTERN,
    MARKER_PATTERN,
    NUMBER_PATTERN,
    REFERENCE_LABEL_WORDS,
    RESIDUAL_ENGLISH_WORDS,
    RICH_TAG_PATTERN,
    URL_PATTERN,
    glued_prose_spans,
    is_uppercase_heading,
    uppercase_styled_ranges,
)

# Protected-content markers (see protect()) are invisible to the model
# unless the prompt explains them: without the contract the model
# guesses, writes the value a marker represents literally beside it,
# and restoration doubles every number (2015 becomes 20152015), so
# validation rejects a translation the user already paid for. Every
# request that carries markers must state this contract.
MARKER_CONTRACT = (
    "Tokens of the form ⟪SVC...⟫ are protected-content markers: each one "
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


# A quoted literal string -- a prompt template, an example input, a
# command -- is a value the paper *uses*, not prose it *says*:
# translating it rewrites the artifact under discussion (CLIP's
# "A photo of a {label}, a type of pet." came back as Chinese with
# the slot itself translated). Two document-structure signals mark
# the literal reading, and either one protects the whole quoted span
# as one value:
#
# * Template morphology: the quoted text carries a substitution slot,
#   written with real braces in plain text ("{label}") or with the
#   engine placeholders that hide the brace glyphs in rich text
#   ("{v21}label{v24}"). The same placeholder sandwich outside quotes
#   is ordinarily formula-adjacent prose ("{v16}and{v17}"), so the
#   slot only counts inside quotes.
# * Typeset distinction: every character of the quoted content sits
#   in style runs other than the run carrying the opening quote.
#   Authors set literal strings in a distinct face (monospace for
#   prompts and code, italic for mentioned fragments) while scare
#   quotes and ordinary quotations stay in the prose face, so a run
#   boundary exactly at the quote is the typeset mention mark. The
#   style ids name runs, not fonts, and no font metadata reaches
#   this layer; the boundary itself is the available signal.
#
# Ordinary quoted prose therefore stays translatable: same-face
# content shares the opening quote's run, and a quotation containing
# a citation or number still has prose-face characters. A quoted
# passage spanning several sentences is prose even in a distinct
# face, so the typeset signal alone never protects one; a template
# slot is literal at any sentence count. Nested quotes are judged
# innermost-first by refusing content that itself contains a quote.
# Spacing restoration welds a space onto both sides of an engine
# placeholder ("{v1} label {v2}"), and flattening rich text inserts
# spaces at run boundaries; the slot morphology must survive both, or
# the same template is a protected value in one surface form and
# translatable prose in another.
_TEMPLATE_SLOT = re.compile(
    r"\{[vf]\d+\}\s*[A-Za-z][A-Za-z0-9_-]{1,40}\s*\{[vf]\d+\}"
    r"|\{(?![vf]\d+\})[A-Za-z_][\w ]{0,40}\}",
    re.IGNORECASE,
)
_RICH_TAG_PARTS = re.compile(
    r"<(/?)([a-z]+)\d*(?:\s+id\s*=\s*['\"](\d+)['\"])?\s*>", re.IGNORECASE
)
_QUOTE_OPENERS = frozenset("“‘\"")
_QUOTE_CLOSERS = frozenset("”’\"")
_MAX_LITERAL_CHARS = 480
_MAX_TYPESET_LITERAL_CHARS = 200


def _literal_quoted_spans(
    visible_text: str,
    visible_offsets: list[int],
    run_keys: list[tuple[tuple[str, str], ...]],
    existing_markers: list[tuple[int, int]],
) -> list[tuple[int, int]]:
    def opener_at(index: int) -> bool:
        char = visible_text[index]
        if char not in _QUOTE_OPENERS:
            return False
        if index + 1 >= len(visible_text) or visible_text[index + 1].isspace():
            return False
        if char == "“":
            return True
        before = visible_text[index - 1] if index else " "
        return not (before.isalnum() or before in "_'’")

    def closer_at(index: int) -> bool:
        char = visible_text[index]
        if char not in _QUOTE_CLOSERS or visible_text[index - 1].isspace():
            return False
        if char == "’":
            after = visible_text[index + 1] if index + 1 < len(visible_text) else " "
            # An apostrophe inside a word ("don’t") never closes.
            return not (visible_text[index - 1].isalpha() and after.isalpha())
        return True

    spans: list[tuple[int, int]] = []
    index = 0
    while index < len(visible_text):
        if not opener_at(index):
            index += 1
            continue
        limit = min(len(visible_text), index + 2 + _MAX_LITERAL_CHARS)
        closing = next(
            (candidate for candidate in range(index + 2, limit) if closer_at(candidate)),
            None,
        )
        if closing is None:
            index += 1
            continue
        content = visible_text[index + 1 : closing]
        if not _is_literal_quote(content, run_keys[index], run_keys[index + 1 : closing]):
            index += 1
            continue
        first = index + 1 + (len(content) - len(content.lstrip()))
        last = closing - (len(content) - len(content.rstrip()))
        start = visible_offsets[first]
        end = visible_offsets[last - 1] + 1
        if any(
            start < marker_end and end > marker_start
            for marker_start, marker_end in existing_markers
        ):
            index += 1
            continue
        spans.append((start, end))
        index = closing + 1
    return spans


def _is_literal_quote(
    content: str,
    opener_run: tuple[tuple[str, str], ...],
    content_runs: list[tuple[tuple[str, str], ...]],
) -> bool:
    stripped = content.strip()
    if not stripped or "\n" in content or not any(char.isalpha() for char in stripped):
        return False
    # A quote inside the content means this pair is the outer of a
    # nested pair (or a mismatched extraction); the inner pair is
    # judged on its own when the scan reaches it. An apostrophe
    # between letters is content, not a quote.
    for position, char in enumerate(content):
        if char in "“‘\"”":
            return False
        if char == "’" and not (
            0 < position < len(content) - 1
            and content[position - 1].isalpha()
            and content[position + 1].isalpha()
        ):
            return False
    if _TEMPLATE_SLOT.search(content):
        return True
    if len(stripped) > _MAX_TYPESET_LITERAL_CHARS:
        return False
    if re.search(r"[.!?]\s+[A-Z]", stripped):
        return False
    distinct_runs = {
        run for char, run in zip(content, content_runs, strict=True) if not char.isspace()
    }
    # The opening quote must itself sit in a prose run: an unstyled
    # quote glyph before styled content is as likely a font-fallback
    # extraction artifact around ordinary prose as a mention mark.
    return (
        bool(opener_run)
        and len(distinct_runs) <= 6
        and opener_run not in distinct_runs
        and any(distinct_runs)
    )


def _visible_stream(
    text: str,
) -> tuple[str, list[int], list[tuple[tuple[str, str], ...]]]:
    visible_chars = []
    visible_offsets = []
    # The rich-tag stack around each visible character names the
    # typeset run it sits in; quoted-literal detection reads run
    # boundaries at quote marks from it. Slices can start mid-run,
    # so a closing tag with no matching opener is ignored rather
    # than treated as structure.
    visible_runs: list[tuple[tuple[str, str], ...]] = []
    tag_stack: list[tuple[str, str]] = []

    def append_visible(start: int, end: int) -> None:
        run = tuple(tag_stack)
        for offset in range(start, end):
            visible_chars.append(text[offset])
            visible_offsets.append(offset)
            visible_runs.append(run)

    cursor = 0
    for tag in RICH_TAG_PATTERN.finditer(text):
        append_visible(cursor, tag.start())
        parts = _RICH_TAG_PARTS.fullmatch(tag.group())
        if parts:
            closing = parts.group(1)
            name = parts.group(2).casefold()
            tag_id = parts.group(3) or ""
            if closing:
                for position in range(len(tag_stack) - 1, -1, -1):
                    if tag_stack[position][0] == name:
                        del tag_stack[position:]
                        break
            else:
                tag_stack.append((name, tag_id))
        cursor = tag.end()
    append_visible(cursor, len(text))
    return "".join(visible_chars), visible_offsets, visible_runs


def literal_quoted_values(text: str) -> list[str]:
    """The quoted literal strings protect() would hide in ``text``.

    Validation exempts exactly these values, in the form restoration
    returns them, instead of re-deriving literal-ness from the
    translated surface -- where the quote marks are the model's, the
    style runs around them are gone, and flattening has inserted
    spaces at every run boundary. The judgement stays here, with the
    mechanism that hid the value from the model.
    """
    visible_text, visible_offsets, visible_runs = _visible_stream(text)
    existing_markers = [match.span() for match in MARKER_PATTERN.finditer(text)]
    return [
        text[start:end]
        for start, end in _literal_quoted_spans(
            visible_text, visible_offsets, visible_runs, existing_markers
        )
    ]


def _protected_spans(text: str) -> list[tuple[int, int]]:
    existing_markers = [match.span() for match in MARKER_PATTERN.finditer(text)]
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
    spans = _literal_quoted_spans(
        visible_text, visible_offsets, visible_runs, existing_markers
    )
    spans += [
        match.span()
        for pattern in (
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
        if not any(
            match.start() < marker_end and match.end() > marker_start
            for marker_start, marker_end in existing_markers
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
                if any(
                    start < marker_end and end > marker_start
                    for marker_start, marker_end in existing_markers
                ):
                    continue
                spans.append((start, end))
    spans.sort()
    merged: list[tuple[int, int]] = []
    for index, (start, end) in enumerate(spans):
        # Touching spans merge into one marker: a style tag directly
        # against a URL or acronym is one layout unit, and asking the
        # model to reproduce each back-to-back marker separately is
        # what makes dense paragraphs drop or glue them (26 markers
        # for one BERT paragraph, 22% of all markers in the paper
        # were zero-gap neighbours). Nothing visible is hidden by
        # the merge -- there is no text between the spans.
        # Spans separated only by notation glue merge too. The engine
        # fragments one notation unit across placeholders and plain
        # fragments -- "mAP@[.5, .95]" reaches the callback as
        # "mAP@{v1}.5, .{v2}", the brackets and trailing digits
        # hidden, ".5, ." left visible -- and the model reads the
        # exposed comma as a clause boundary and restructures the
        # sentence through the middle of the interval. One marker
        # for the whole unit moves it intact. Glue is punctuation
        # and operators only, never letters, and a full stop counts
        # only as the last glue character (the leading decimal point
        # of a fragment whose digits sit in the next span), so a
        # sentence boundary between two values never merges them.
        # A comma followed by whitespace is ordinarily that clause
        # boundary, not glue: "(Wang & Manning, 2013), 50% dropout"
        # welded into one marker left the model no position for the
        # prose that belongs between the citation and the quantity,
        # and the 50% ended up modifying the citation. Such a gap
        # merges only inside a notation unit the context proves --
        # an engine-placeholder fragment on either side (the mAP
        # interval above) or a bracket pair enclosing both spans
        # ("[.5, .95]", "N(0.5, 0.052)").
        # The right-hand unit may itself arrive as touching
        # fragments (style tags around each digit run); its extent
        # for the bracket judgement is the end of that touching
        # chain, not the first fragment's end.
        right_end = end
        for next_start, next_end in spans[index + 1 :]:
            if next_start > right_end:
                break
            right_end = max(right_end, next_end)
        if merged and (
            start <= merged[-1][1] or _notation_glue_merges(text, merged[-1], (start, right_end))
        ):
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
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


def protect(text: str, marker_seed: str) -> tuple[str, dict[str, str]]:
    text = separate_model_name(text)
    spans = _protected_spans(text)
    tokens: dict[str, str] = {}
    parts: list[str] = []
    cursor = 0
    for index, (start, end) in enumerate(spans):
        token = f"⟪SVC{marker_seed}-{index:04d}⟫"
        parts.extend((text[cursor:start], token))
        tokens[token] = text[start:end]
        cursor = end
    parts.append(text[cursor:])
    return "".join(parts), tokens


def restore(text: str, tokens: dict[str, str]) -> str:
    # Marker counts only in details: diagnostics must distinguish a
    # dropped marker from a duplicated or invented one without ever
    # carrying the protected values themselves.
    counts = {token: text.count(token) for token in tokens}
    missing = sum(1 for count in counts.values() if count == 0)
    duplicated = sum(count - 1 for count in counts.values() if count > 1)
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
    for token, original in tokens.items():
        text = text.replace(token, original)
    unexpected = MARKER_PATTERN.findall(text)
    if unexpected:
        raise ServiceError(
            "PROTECTED_CONTENT_MISMATCH",
            "The model returned an unexpected protected-content marker.",
            422,
            details={
                "expected_marker_count": len(tokens),
                "unexpected_marker_count": len(unexpected),
            },
        )
    return text
