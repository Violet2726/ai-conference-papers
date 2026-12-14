"""Shared deterministic checks for protected scientific content and translation output."""

import re
import secrets
import unicodedata
from collections import Counter
from math import ceil

from scisvc.errors import ServiceError

# Protected-content markers (see protect()) are invisible to the model
# unless the prompt explains them: without the contract the model
# guesses, writes the value a marker represents literally beside it,
# and restoration doubles every number (2015 becomes 20152015), so
# validation rejects a translation the user already paid for. Every
# request that carries markers must state this contract.
MARKER_CONTRACT = (
    "Tokens of the form ⟪SVC...⟫ are protected-content markers: each one "
    "stands for a value (a number, citation, formula, or identifier) that "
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

_FORMULA = re.compile(
    r"\$\$[\s\S]*?\$\$|\\\[[\s\S]*?\\\]|\\\([\s\S]*?\\\)|"
    r"\\begin\{(?:equation|align|gather|multline|split|cases|array)\*?\}[\s\S]*?"
    r"\\end\{(?:equation|align|gather|multline|split|cases|array)\*?\}|"
    r"(?<!\\)\$(?!\s)[^$\n]+?\$"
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
_ACRONYM = re.compile(r"(?<![A-Za-z])[A-Z]{2,}(?:-[A-Z0-9]+)*(?:-)?(?![A-Za-z])")


_RICH_TAG = re.compile(
    r"</?(?:b|i|u|em|strong|span|a|sup|sub|style)\d*(?:\s+id\s*=\s*['\"]\s*\d+\s*['\"])?\s*>",
    re.IGNORECASE,
)
_PAIRED_TAG = re.compile(r"</?(b|i|u|em|strong|span|a|sup|sub|style)\d*\b[^>]*>", re.IGNORECASE)
_CODE = re.compile(r"`[^`\n]+`|<code\b[^>]*>[\s\S]*?</code\s*>", re.IGNORECASE)
# Braces terminate a URL: PDF extraction glues the next layout
# placeholder and word onto it ("...attention.html{v3}In all cases"),
# and swallowing them into the protected URL hides prose from the model.
# Extraction also splits a URL with a space ("gluebenchmark.com/
# leaderboard", "blog. openai.com/language-unsupervised",
# "github.com/ google-research/bert"): protecting only the first
# fragment leaves the rest visible, and the model "repairs" the URL
# by rewriting it, dropping the marker. When the fragment ends in
# "/" or "." the span therefore extends across one space to a
# continuation that itself looks like a path/domain segment, or that
# ends the styled run -- never to a following prose word
# (".../2015/ and the" stays split). A slug broken at a hyphen
# (".../Cloud- TPU-now-offers-...-global- availability.html") extends
# the same way, repeatedly, while each continuation still carries a
# slug separator; otherwise the visible slug words make the row
# impossible: echoing them fails the language gate and translating
# them breaks the identifier gate.
_URL = re.compile(
    r"(?:https?://|doi:\s*10\.)[^\s<>\]\[(){}]+"
    r"(?:(?<=[/.-])\s(?:[a-z0-9][\w.-]*[-./][\w./?=&%-]*"
    r"|[a-z0-9][\w.-]*(?=<|$|[).,;:])))*",
    re.IGNORECASE,
)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def strip_urls(text: str) -> str:
    """Remove URLs whole, including space-split slug continuations."""
    return _URL.sub(" ", text)


_IDENTIFIER_WITH_DIGIT = re.compile(
    r"(?<![A-Za-z0-9_])(?:[A-Za-z][A-Za-z0-9_./:+-]*\d[A-Za-z0-9_./:+-]*)(?![A-Za-z0-9_])"
)
# A line break can split a numbered identifier at its hyphen
# ("ViT- L/16", "Kinet- ics700", "JFT- 300M"). Protecting only the
# digit-bearing tail leaves the head visible prose: the model drops
# or translates it, the marker restores just the tail, and the
# identifier gate -- which joins hyphen breaks -- then rejects every
# candidate, repair included. The whole split identifier is one
# protected value. A hyphen-broken ordinary word ("informa- tion",
# "pre- trained") has no digit in its tail and stays translatable.
_SPLIT_IDENTIFIER = re.compile(
    r"(?<![A-Za-z0-9_])[A-Za-z][A-Za-z0-9]*-\s+"
    r"[A-Za-z0-9][A-Za-z0-9_./:+-]*\d[A-Za-z0-9_./:+-]*(?![A-Za-z0-9_])"
)
# PDF text extraction routinely glues a value to the following word
# ("(5.1point absolute improvement)"), so a number may be followed
# directly by letters; the whole value still counts, never just its
# integer part. The (?<!\d\.) guard keeps the fractional tail of an
# identifier such as v1.1 from counting as a standalone value. A
# leading-dot fraction may not follow a run of dots: dotted leaders
# in a table of contents ("Tasks ...... 10") carry the page value
# 10, not the decimal .10, on both the source and translation sides.
# A single stray dot before a fraction ("..05" after marker restore)
# still reads as the fraction.
_NUMBER = re.compile(
    r"(?<![A-Za-z0-9_])(?<!\d\.)[-+−]?"
    r"(?:\d+(?:\.\d+){2,}|\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+\.\d+|(?<!\.\.)\.\d+|\d+)"
    r"(?:[eE][-+−]?\d+)?(?:%|‰)?(?![0-9_])"
)
_UNIT = re.compile(
    r"(?<![A-Za-z_])(?:°[CF]|μs|ns|ms|s|min|h|Hz|kHz|MHz|GHz|Pa|kPa|MPa|eV|keV|MeV|GeV|"
    r"mW|kW|W|mJ|kJ|J|mm|cm|km|m|kg|mg|μg|g|mL|L|MB|GB|KB|dB)(?![A-Za-z_])",
    re.IGNORECASE,
)
_SOURCE_REFUSAL = re.compile(
    r"\b(?:i\s+(?:cannot|can't|am unable to)|as an ai|unable to help|"
    r"cannot translate|can't translate)\b|(?:无法|不能)(?:帮助|协助|翻译|满足|处理)|违反使用政策",
    re.IGNORECASE,
)
_RESPONSE_REFUSAL = re.compile(
    r"^\s*(?:sorry[,，.!]?\s*)?(?:i\s+(?:cannot|can't|am unable to)|"
    r"as an ai|unable to help|cannot translate|can't translate)\b|"
    r"^\s*(?:抱歉[,，。！]?\s*)?(?:我)?(?:无法|不能)(?:帮助|协助|翻译|满足|处理)|"
    r"^\s*违反使用政策",
    re.IGNORECASE,
)
_UNWANTED_TRANSLATION_PREFIX = re.compile(
    r"^\s*(?:简体中文译文|中文翻译|翻译结果|以下是(?:翻译|译文)|译文)\s*[:：]",
    re.IGNORECASE,
)
MARKER_PATTERN = re.compile(r"⟪SVC(?:[0-9a-f]+-\d{4}|[a-z]{12})⟫")
COMMON_HEADINGS = frozenset(
    {
        "abstract",
        "introduction",
        "background",
        "related work",
        "method",
        "methods",
        "approach",
        "experiments",
        "results",
        "discussion",
        "conclusion",
        "limitations",
        "acknowledgements",
        "references",
        "appendix",
    }
)
HEADING_WORDS = frozenset(
    {
        "ablation",
        "abstract",
        "acknowledgements",
        "algorithm",
        "analysis",
        "appendix",
        "approach",
        "architecture",
        "background",
        "conclusion",
        "conclusions",
        "dataset",
        "datasets",
        "details",
        "discussion",
        "encoder",
        "decoder",
        "evaluation",
        "experiment",
        "experimental",
        "experiments",
        "framework",
        "generation",
        "implementation",
        "inference",
        "introduction",
        "limitations",
        "method",
        "methodology",
        "methods",
        "model",
        "optimization",
        "overview",
        "preliminaries",
        "pretraining",
        "references",
        "related",
        "results",
        "setup",
        "stack",
        "stacks",
        "studies",
        "study",
        "training",
        "work",
    }
)
# Function words are never acronyms; their presence inside a run of
# uppercase words proves the run is typeset prose (a title or heading
# set in capitals), not a list of acronyms.
_FUNCTION_WORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "and",
        "or",
        "of",
        "for",
        "to",
        "in",
        "on",
        "at",
        "by",
        "with",
        "from",
        "as",
        "is",
        "are",
        "be",
        "via",
        "into",
        "over",
        "under",
        "between",
        "through",
        "without",
        "within",
        "upon",
        "per",
        "not",
    }
)


def _uppercase_styled_ranges(visible_text: str) -> list[tuple[int, int]]:
    """Ranges of visible text typeset in capitals as ordinary prose.

    Acronym protection must not hide such prose from the model: a
    title like "AN IMAGE IS WORTH ..." would otherwise reach the
    model as a row of markers, come back unchanged, and pass every
    completeness check because the protected source has no letters
    left to demand a translation of. A run of uppercase words is
    styled prose when it contains a function word, a long ordinary
    word, or only heading vocabulary; a bare acronym list such as
    "CNN RNN LSTM" matches none of these and stays protected.
    """
    masked = MARKER_PATTERN.sub(lambda match: " " * len(match.group()), visible_text)
    words = [(match.group(), match.span()) for match in re.finditer(r"[A-Za-z]+", masked)]
    ranges: list[tuple[int, int]] = []
    run: list[tuple[str, tuple[int, int]]] = []

    def flush() -> None:
        if not run:
            return
        folded = [word.casefold() for word, _span in run]
        styled = (
            " ".join(folded) in COMMON_HEADINGS
            or all(word in HEADING_WORDS or word in _FUNCTION_WORDS for word in folded)
            or (len(run) >= 3 and any(word in _FUNCTION_WORDS for word in folded))
            or (len(run) >= 2 and any(len(word) >= 8 for word in folded))
            or (
                len(run) == 2
                and sum(len(word) for word in folded) >= 10
                and min(len(word) for word in folded) >= 4
            )
            or (len(run) >= 3 and sum(len(word) for word in folded) >= 5 * len(run))
        )
        if styled:
            ranges.append((run[0][1][0], run[-1][1][1]))
        run.clear()

    for word, span in words:
        if word.isupper():
            run.append((word, span))
        else:
            flush()
    flush()
    return ranges


# Dotted leaders ("Tasks . . . . 10", "任务......10") are layout
# punctuation filling the gap to a page number. When the last leader
# dot glues to the number it must not turn the page value into a
# decimal (.10). An ellipsis is three unspaced dots and stays content;
# leaders are spaced dots or a longer unspaced run. Leaders are also
# protected markers: left as plain text the model drops them and the
# contents entry collapses onto its page number.
_DOTTED_LEADERS = re.compile(r"(?:\.\s+){2,}\.\s*|\.{4,}")


def _protected_spans(text: str) -> list[tuple[int, int]]:
    existing_markers = [match.span() for match in MARKER_PATTERN.finditer(text)]
    # Single-letter units can also be prose or variables in a markerized formula.
    formula_spans = [match.span() for match in _FORMULA.finditer(text)]
    visible_chars = []
    visible_offsets = []
    cursor = 0
    for tag in _RICH_TAG.finditer(text):
        for offset in range(cursor, tag.start()):
            visible_chars.append(text[offset])
            visible_offsets.append(offset)
        cursor = tag.end()
    for offset in range(cursor, len(text)):
        visible_chars.append(text[offset])
        visible_offsets.append(offset)
    visible_text = "".join(visible_chars)
    styled_visible = _uppercase_styled_ranges(visible_text)
    styled_raw = [
        (visible_offsets[start], visible_offsets[end - 1] + 1) for start, end in styled_visible
    ]
    spans = [
        match.span()
        for pattern in (
            _FORMULA,
            _LATEX_REF,
            _AUTHOR_YEAR_CITATION,
            _NARRATIVE_AUTHOR_YEAR_CITATION,
            _NUMERIC_CITATION,
            _ACRONYM,
            _RICH_TAG,
            _CODE,
            _URL,
            _EMAIL,
            _SPLIT_IDENTIFIER,
            _IDENTIFIER_WITH_DIGIT,
            _NUMBER,
            _UNIT,
            _DOTTED_LEADERS,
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
            and any(
                match.start() < styled_end and match.end() > styled_start
                for styled_start, styled_end in styled_raw
            )
        )
    ]
    if visible_offsets:
        visible_formula_spans = [match.span() for match in _FORMULA.finditer(visible_text)]
        for pattern in (
            _FORMULA,
            _LATEX_REF,
            _AUTHOR_YEAR_CITATION,
            _NARRATIVE_AUTHOR_YEAR_CITATION,
            _NUMERIC_CITATION,
            _ACRONYM,
            _URL,
            _EMAIL,
            _SPLIT_IDENTIFIER,
            _IDENTIFIER_WITH_DIGIT,
            _NUMBER,
            _UNIT,
        ):
            for match in pattern.finditer(visible_text):
                if pattern is _ACRONYM and any(
                    match.start() < styled_end and match.end() > styled_start
                    for styled_start, styled_end in styled_visible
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
    for start, end in spans:
        # Touching spans merge into one marker: a style tag directly
        # against a URL or acronym is one layout unit, and asking the
        # model to reproduce each back-to-back marker separately is
        # what makes dense paragraphs drop or glue them (26 markers
        # for one BERT paragraph, 22% of all markers in the paper
        # were zero-gap neighbours). Nothing visible is hidden by
        # the merge -- there is no text between the spans.
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged


def protect(text: str, marker_seed: str) -> tuple[str, dict[str, str]]:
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
    for token, original in tokens.items():
        if text.count(token) != 1:
            raise ServiceError(
                "PROTECTED_CONTENT_MISMATCH",
                "The model changed a protected formula, number, or citation marker.",
                422,
            )
        text = text.replace(token, original)
    if MARKER_PATTERN.search(text):
        raise ServiceError(
            "PROTECTED_CONTENT_MISMATCH",
            "The model returned an unexpected protected-content marker.",
            422,
        )
    return text


def flatten_rich_text(text: str) -> str:
    """Visible text of rich-tagged content, respecting run boundaries.

    A style-run boundary is a layout boundary, not always a character
    boundary. Fragments of one token join directly ("88<style>.</style>55%",
    "ELBO<style>3</style>", a word split across fonts), but two values
    that merely sit in adjacent runs -- a table-of-contents page number
    followed by the next section number, "6</style><style>2.1" -- are
    separate values in the rendered page and must not flatten into the
    invented value 62.1. Joining every fragment unconditionally made
    numeric validation read layout glue as content on the source side
    while the translation, whose leaders or spacing differ, read as
    different values again; both sides now flatten by the same
    boundary rules.
    """
    segments = _RICH_TAG.split(text)
    flattened = segments[0]
    for segment in segments[1:]:
        if not flattened or not segment or flattened[-1].isspace() or segment[0].isspace():
            flattened += segment
            continue
        flattened += segment if _boundary_joins(flattened, segment) else f" {segment}"
    return flattened


def _boundary_joins(visible_before: str, segment: str) -> bool:
    """Whether two style runs are fragments of one token.

    Latin word and identifier fragments join; a Han character next to
    a digit across runs is a title next to its section or page number,
    which the rendered page separates.
    """
    left, right = visible_before[-1], segment[0]
    return (
        (left.isascii() and left.isalpha() and right.isascii() and right.isalpha())
        or (left.isascii() and left.isalpha() and right.isdigit())
        or (left.isdigit() and right in ".," and (len(segment) == 1 or segment[1].isdigit()))
        or (
            left in ".,"
            and right.isdigit()
            and len(visible_before) > 1
            and visible_before[-2].isdigit()
        )
        or (left.isdigit() and right in "%‰")
        or (left in "+-−" and right.isdigit())
        or (left in "-/" and right.isalnum())
        or right in "，。；：、,.!?;:%)]}」』"
        or left in "([{「『"
    )


def space_rich_boundaries(text: str) -> str:
    """Restore the separation a style-run boundary renders as.

    BabelDOC reflows a paragraph as continuous text, so adjacent runs
    that were separate lines or columns (a contents page number and
    the next section number) render glued together ("62.1") unless
    the boundary carries the space the layout implied. The space
    goes before the tag, between runs: a space inside the next run
    is stripped by its typesetting. Token fragments keep joining
    directly.
    """
    parts = _RICH_TAG.split(text)
    tags = _RICH_TAG.findall(text)
    rebuilt = parts[0]
    visible = parts[0]
    for tag, segment in zip(tags, parts[1:], strict=True):
        if (
            visible
            and segment
            and not visible[-1].isspace()
            and not segment[0].isspace()
            and not _boundary_joins(visible, segment)
        ):
            rebuilt += f" {tag}{segment}"
            visible += f" {segment}"
        else:
            rebuilt += f"{tag}{segment}"
            visible += segment
    return rebuilt


_MONTH_NUMBERS = {
    "january": 1,
    "jan": 1,
    "february": 2,
    "feb": 2,
    "march": 3,
    "mar": 3,
    "april": 4,
    "apr": 4,
    "may": 5,
    "june": 6,
    "jun": 6,
    "july": 7,
    "jul": 7,
    "august": 8,
    "aug": 8,
    "september": 9,
    "sep": 9,
    "sept": 9,
    "october": 10,
    "oct": 10,
    "november": 11,
    "nov": 11,
    "december": 12,
    "dec": 12,
}


def numeric_tokens(text: str) -> list[str]:
    """Numeric values in rich-tagged text, by rendered value."""
    return _NUMBER.findall(_DOTTED_LEADERS.sub(" ", flatten_rich_text(text)))


def _validate_preserved_numbers(source: str, translated: str) -> None:
    source_text = _DOTTED_LEADERS.sub(" ", flatten_rich_text(source))
    translated_text = _DOTTED_LEADERS.sub(" ", flatten_rich_text(translated))
    # A footnote marker glued to the first word ("3Analogously") is
    # layout, not a value: exclude it from both sides symmetrically.
    # A glued quantity ("3tasks") stays a value that must be preserved.
    # A multiplier at line start ("4X efficiency gain") is a value,
    # not a footnote marker: the glued word must be a real word.
    leading_footnote = re.match(r"^(\s*)(\d{1,3})(?=[A-Z][a-z])", source_text)
    if leading_footnote:
        marker = leading_footnote.group(2)
        start, end = leading_footnote.span(2)
        source_text = source_text[:start] + source_text[end:]
        translated_marker = re.match(
            rf"^(\s*)({re.escape(marker)})(?=\s+|[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff])",
            translated_text,
        )
        if translated_marker:
            start, end = translated_marker.span(2)
            translated_text = translated_text[:start] + translated_text[end:]

    for identifier in set(_IDENTIFIER_WITH_DIGIT.findall(source_text)):
        identifier = identifier.rstrip(".")
        digit_suffix = re.search(r"\d+$", identifier)
        if digit_suffix is None or digit_suffix.start() == 0:
            continue
        prefix = identifier[: digit_suffix.start()]
        suffix = identifier[digit_suffix.start() :]
        spaced_suffix = re.compile(
            rf"(?<![A-Za-z0-9_]){re.escape(prefix)}\s+{re.escape(suffix)}"
            rf"(?![A-Za-z0-9_])"
        )
        translated_text = spaced_suffix.sub(identifier, translated_text)

    source_numbers = Counter(_NUMBER.findall(source_text))
    translated_numbers = Counter(_NUMBER.findall(translated_text))
    # A month name localized as a number ("Dec 10th" -> "12月10日") is
    # faithful translation, not an invented value. Only the explicit
    # "<number>月" form is excused, and only beyond the source count.
    for month, number in _MONTH_NUMBERS.items():
        if (
            re.search(rf"\b{month}\b", source_text, re.IGNORECASE)
            and translated_numbers[str(number)] > source_numbers[str(number)]
            and re.search(rf"(?<!\d){number}\s*月", translated_text)
        ):
            translated_numbers[str(number)] -= 1
            if not translated_numbers[str(number)]:
                del translated_numbers[str(number)]
    if source_numbers != translated_numbers:
        error = ServiceError(
            "PROTECTED_CONTENT_MISMATCH",
            "The translation changed or added a numeric value.",
            422,
        )
        error.details = {
            "missing_numeric_tokens": dict(sorted((source_numbers - translated_numbers).items())),
            "unexpected_numeric_tokens": dict(
                sorted((translated_numbers - source_numbers).items())
            ),
        }
        raise error

    # A final period after a numbered section such as J.4. is sentence
    # punctuation, not part of the identifier itself. PDF line breaks
    # also split identifiers ("Kinet- ics700" in the source, faithfully
    # rendered "Kinet-ics700"), so hyphenation is typography, not
    # identity: join hyphen-space splits and compare hyphen-free.
    def identifiers(text: str) -> Counter:
        joined = re.sub(r"(?<=[A-Za-z])-\s+(?=[A-Za-z0-9])", "", text)
        return Counter(
            identifier.rstrip(".").replace("-", "")
            for identifier in _IDENTIFIER_WITH_DIGIT.findall(joined)
        )

    source_identifiers = identifiers(source_text)
    translated_identifiers = identifiers(translated_text)
    if source_identifiers != translated_identifiers:
        error = ServiceError(
            "PROTECTED_CONTENT_MISMATCH",
            "The translation changed or added a numbered scientific identifier.",
            422,
        )
        error.details = {
            "missing_identifiers": dict(
                sorted((source_identifiers - translated_identifiers).items())
            ),
            "unexpected_identifiers": dict(
                sorted((translated_identifiers - source_identifiers).items())
            ),
        }
        raise error
    if Counter(_URL.findall(source)) != Counter(_URL.findall(translated)):
        raise ServiceError(
            "PROTECTED_CONTENT_MISMATCH",
            "The translation changed or added a URL or DOI.",
            422,
        )


def _rich_tags_balanced(text: str) -> bool:
    stack: list[str] = []
    for match in _PAIRED_TAG.finditer(text):
        token = match.group(0)
        name = match.group(1).casefold()
        if token.startswith("</"):
            if not stack or stack.pop() != name:
                return False
        elif not token.endswith("/>"):
            stack.append(name)
    return not stack


def _validate_rich_tags(source: str, translated: str) -> None:
    if _RICH_TAG.search(source) and (
        not _rich_tags_balanced(source) or not _rich_tags_balanced(translated)
    ):
        raise ServiceError(
            "PROTECTED_CONTENT_MISMATCH",
            "The translation damaged paired rich-text tags.",
            422,
        )


def _han_count(text: str) -> int:
    return sum("CJK UNIFIED IDEOGRAPH" in unicodedata.name(char, "") for char in text)


def _has_han(text: str) -> bool:
    return _han_count(text) > 0


def is_author_line(text: str, *, allow_single: bool = False) -> bool:
    if re.search(
        r"\bcorrespondence\s+to\s*:\s*[^@\r\n]{2,96}?"
        r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b",
        text,
        re.IGNORECASE,
    ):
        return True
    plain = re.sub(r"<[^>]*>", " ", text)
    plain = MARKER_PATTERN.sub(" ", plain)
    # BabelDOC placeholders ({v1} for a superscript affiliation marker,
    # {f1} for a formula) are not name words; a {vN} placeholder counts
    # as the affiliation marker it stands for.
    placeholder_markers = len(re.findall(r"\{v\d+\}", plain))
    plain = re.sub(r"\{[vf]\d+\}", " ", plain)
    if any(char in plain for char in "!?"):
        return False
    plain = re.sub(r"(?:\{[^}]*\}|[\w.+-]+(?:\s*,\s*[\w.+-]+)+)\s*@[\w.-]+", " ", plain)
    plain = re.sub(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b", " ", plain)
    plain = _URL.sub(" ", plain)
    plain = plain.replace("\ufffd", " ")
    # A leading section number ("3 Model Architecture") is not an
    # affiliation marker attached to a personal name.
    plain = re.sub(r"^\s*(?:[A-Z]\.)?\d+(?:\.\d+)*[.)]?\s+", " ", plain)
    plain = re.sub(r"\b([A-Z])\.", r"\1", plain)
    groups = [
        group.strip()
        for group in re.split(r"\d+|[,;|∗*†‡§¶]|\band\b|&", plain, flags=re.IGNORECASE)
        if group.strip()
    ]
    name_groups = []
    for group in groups:
        words = re.findall(r"[^\W\d_]+", group, flags=re.UNICODE)
        if words:
            name_groups.append(words)
    valid_groups = [
        words
        for words in name_groups
        if 2 <= len(words) <= 4 and all(word.istitle() or word.isupper() for word in words)
    ]
    if len(valid_groups) >= 2 and len(valid_groups) == len(name_groups):
        return True
    words = [word for group in name_groups for word in group]
    if (
        len(name_groups) >= 3
        and all(2 <= len(group) <= 4 for group in name_groups)
        and sum(word.istitle() or word.isupper() for word in words) >= len(words) - 1
    ):
        return True
    affiliation_markers = placeholder_markers + sum(
        char.isdigit() or char in "¹²³⁴⁵⁶⁷⁸⁹∗*†‡§¶" for char in plain
    )
    if (
        len(name_groups) == 1
        and 2 <= len(words) <= 4
        and affiliation_markers >= 1
        and all(word.istitle() or word.isupper() for word in words)
    ):
        return True
    if (
        allow_single
        and len(name_groups) == 1
        and 2 <= len(words) <= 4
        and all(word.istitle() or word.isupper() for word in words)
    ):
        return True
    # A capital-typeset title ("AN IMAGE IS WORTH ...: TRANSFORMERS
    # FOR ...") is a sequence of uppercase words just like an author
    # row, but function words and a subtitle colon never occur in a
    # list of personal names.
    title_like = ":" in plain or any(word.casefold() in _FUNCTION_WORDS for word in words)
    if (
        len(words) >= 6
        and affiliation_markers >= 2
        and not title_like
        and all(word.istitle() or word.isupper() for word in words)
    ):
        return True
    # A bare sequence of personal names (no affiliation markers, commas, or
    # prose connectors) is an author line even when the layout label is only
    # "plain text". Headings and prose contain lowercase connectors or common
    # heading vocabulary, which a name sequence does not. The sequence must
    # be mostly title-case: an all-capitals sequence with no markers or
    # commas is a typeset title far more often than an author row.
    heading_words = {
        "abstract",
        "analysis",
        "approach",
        "architecture",
        "background",
        "conclusion",
        "discussion",
        "evaluation",
        "experiment",
        "experiments",
        "framework",
        "introduction",
        "method",
        "methods",
        "model",
        "overview",
        "references",
        "related",
        "results",
        "setup",
        "training",
        "work",
    }
    return (
        len(words) >= 6
        and not title_like
        and sum(word.istitle() for word in words) * 2 >= len(words)
        and all(
            word.istitle() or word.isupper() or (word[:1].isupper() and word.isalpha())
            for word in words
        )
        and not any(word.casefold() in heading_words for word in words)
    )


def is_affiliation_line(text: str) -> bool:
    plain = MARKER_PATTERN.sub(" ", re.sub(r"<[^>]*>", " ", text))
    # Author blocks combine name, affiliation, and email in one row, with
    # BabelDOC placeholders for superscript markers. Emails and
    # placeholders are not prose and must not disqualify the row.
    plain = re.sub(r"(?:\{[^}]*\}|[\w.+-]+(?:\s*,\s*[\w.+-]+)+)\s*@[\w.-]+", " ", plain)
    plain = re.sub(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b", " ", plain)
    plain = re.sub(r"\{[vf]\d+\}", " ", plain)
    plain = re.sub(r"\b([A-Z])\.", r"\1", plain)
    if re.search(r"[.!?;:]|@|https?://", plain):
        return False
    words = re.findall(r"[^\W\d_]+", plain, flags=re.UNICODE)
    organizations = {
        "university",
        "institute",
        "department",
        "school",
        "laboratory",
        "laboratories",
        "lab",
        "research",
        "center",
        "centre",
        "college",
        "faculty",
    }
    connectors = {"of", "the", "and", "for", "at", "in", "de", "von"}
    return bool(
        2 <= len(words) <= 18
        and any(word.casefold() in organizations for word in words)
        and all(word.istitle() or word.isupper() or word.casefold() in connectors for word in words)
    )


def has_readable_prose(text: str) -> bool:
    protected, _ = protect(text, secrets.token_hex(8))
    plain = MARKER_PATTERN.sub(" ", protected)
    plain = _CODE.sub(" ", plain)
    plain = re.sub(r"<[^>]*>|\{\s*v\s*\d+\s*\}", " ", plain)
    return bool(re.search(r"[A-Za-z]{2,}|[\u3400-\u9fff]{2,}", plain))


def is_code_fragment(text: str) -> bool:
    source = MARKER_PATTERN.sub(" ", text).strip()
    has_inline_code = bool(_CODE.search(source))
    plain = _CODE.sub(" ", source).strip()
    if has_inline_code and not plain:
        return True
    if not plain or re.search(r"[!?。！？](?:\s|$)|\.(?:\s|$)", plain):
        return False
    return bool(
        re.match(
            r"^\s*(?:import\s+[\w.]+(?:\s+as\s+\w+)?|"
            r"from\s+[\w.]+\s+import\s+[\w.*]+(?:\s+as\s+\w+)?|"
            r"def\s+[A-Za-z_$][\w$]*(?:\([^)]*\))?\s*:.*|"
            r"class\s+[A-Za-z_$][\w$]*(?:\([^)]*\))?\s*[:{].*|"
            r"function\s+[A-Za-z_$][\w$]*\s*\([^)]*\)\s*\{?.*|"
            r"(?:const|let|var)\s+[A-Za-z_$][\w$]*\s*=|"
            r"(?:if|for|while)\s*\([^)]*\)\s*\{?.*|"
            r"(?:for\s+\w+\s+in\s+[^:]+|(?:if|elif|while)\s+[^:]+)\s*:|"
            r"[A-Za-z_$][\w.$]*\s*\([^()\n]*\)\s*;?|"
            r"[A-Za-z_$][\w$]*\s*(?:=|:=|<-)\s*.+)$",
            plain,
        )
    )


def is_uppercase_heading(text: str) -> bool:
    plain = re.sub(r"<[^>]*>", " ", text)
    plain = re.sub(r"^\s*(?:[A-Z]\.)?\d+(?:\.\d+)*[.)]?\s*", "", plain).strip()
    words = re.findall(r"[A-Za-z]{2,}", plain)
    return bool(
        len(words) >= 2
        and all(word.isupper() for word in words)
        and any(len(word) >= 4 for word in words)
        and not re.search(r"\d", plain)
    )


def source_was_echoed(source: str, translated: str) -> bool:
    protected, _ = protect(source, secrets.token_hex(8))
    plain_source = MARKER_PATTERN.sub(" ", protected)
    plain_source = re.sub(r"<code\b[^>]*>[\s\S]*?</code\s*>", " ", plain_source, flags=re.I)
    plain_source = re.sub(r"<[^>]*>|\{\s*v\s*\d+\s*\}", " ", plain_source)
    # Acronyms are already hidden behind markers, so uppercase words
    # still visible here are capital-typeset prose and count toward
    # an echo just like lowercase prose.
    source_words = [
        word.casefold()
        for word in re.findall(r"[A-Za-z]{3,}", plain_source)
        if word.islower() or word.isupper()
    ]
    if len(source_words) < 3:
        return False
    plain_translated = re.sub(r"<code\b[^>]*>[\s\S]*?</code\s*>", " ", translated, flags=re.I)
    plain_translated = re.sub(r"<[^>]*>|\{\s*v\s*\d+\s*\}", " ", plain_translated)
    output_words = re.findall(r"[A-Za-z]{3,}", plain_translated.casefold())
    overlap = sum((Counter(source_words) & Counter(output_words)).values())
    return overlap / len(source_words) >= 0.7


def _repeated_segments(text: str) -> tuple[int, set[str]]:
    clean = MARKER_PATTERN.sub(" ", text)
    clean = re.sub(r"<[^>]*>|\{\s*v\s*\d+\s*\}", " ", clean)
    segments = [
        re.sub(r"[^\w\u3400-\u9fff]+", "", part).casefold()
        for part in re.split(r"[。！？!?;；\n]+", clean)
    ]
    segments = [part for part in segments if len(part) >= 6]
    counts = Counter(segments)
    repeated = {part for part, count in counts.items() if count >= 2}
    return sum(len(part) * count for part, count in counts.items() if part in repeated), repeated


def _looks_like_repeated_placeholder(source: str, translated: str) -> bool:
    repeated_chars, repeated = _repeated_segments(translated)
    if not repeated:
        return False
    _source_repeated_chars, source_repeated = _repeated_segments(source)
    visible_chars = max(1, len(MARKER_PATTERN.sub("", translated)))
    return repeated_chars / visible_chars >= 0.35 and not repeated.issubset(source_repeated)


_SHORT_FUNCTION_WORDS = frozenset(
    {"the", "and", "for", "with", "from", "that", "this", "are", "was", "were", "not", "but"}
)


def _is_identifier_word(word: str) -> bool:
    if len(word) == 1 or word.isupper():
        return True
    if word.islower():
        # Short lowercase abbreviations (ppl, dev) only; ordinary prose
        # words and function words keep the row translatable.
        return len(word) <= 3 and word not in _SHORT_FUNCTION_WORDS
    # Mixed case with an internal capital (SQuAD, McCann, LeCun) is a
    # name or identifier; plain title case is prose.
    return any(char.isupper() for char in word[1:])


def required_han_count(source: str, *, field: str = "paragraph", layout_label: str = "") -> int:
    plain, _ = protect(source, secrets.token_hex(8))
    plain = MARKER_PATTERN.sub(" ", plain)
    plain = re.sub(r"<[^>]*>|\{\s*v\s*\d+\s*\}", " ", plain)
    plain = _CODE.sub(" ", plain)
    heading = re.sub(r"^[\s\d.()]+|[\s\d.()]+$", "", plain).casefold()
    if heading in COMMON_HEADINGS:
        return 1
    words = re.findall(r"[A-Za-z]+", plain)
    # Capital-typeset prose ("AN IMAGE IS WORTH ...", "ABSTRACT") is
    # all-uppercase too, but its styled ranges contain long ordinary
    # words; a table header's ranges are short acronyms only.
    styled_prose = any(
        len(word) >= 5
        for start, end in _uppercase_styled_ranges(plain)
        for word in re.findall(r"[A-Za-z]+", plain[start:end])
    )
    if words and all(_is_identifier_word(word) for word in words) and not styled_prose:
        # Identifier-only rows ("4.2 SQuAD v1.1", a table header such as
        # "#H #A LM (ppl) MNLI-m MRPC SST-2") have no prose to render
        # into Han characters; demanding any makes a faithful unchanged
        # result fail completeness deterministically. Title-case prose
        # words ("Related Work", "Model Architecture") are not
        # identifiers and keep their requirement.
        return 0
    if field in {"paragraph", "abstract"} and layout_label not in {
        "title",
        "figure_caption",
        "fallback_line",
    }:
        # Footnote and availability rows mix a few prose words with
        # emails, URL paths, affiliations, and names that stay in
        # English; counting every letter demands more Han characters
        # than a faithful translation of the prose can contain.
        plain = re.sub(r"(?:[\w.+-]+,\s*)*[\w.+-]+(?:\{\s*\})?\s*@[\w.-]+", " ", plain)
        plain = re.sub(r"\S*/\S*", " ", plain)
        letters = sum(
            len(word.replace("-", ""))
            for word in re.findall(r"[A-Za-z][A-Za-z-]*", plain)
            if word.islower()
        )
        if letters == 0 and _uppercase_styled_ranges(plain):
            # Capital-typeset prose has no lowercase letters to count;
            # acronyms are already hidden behind markers, so the
            # remaining uppercase letters are translatable prose.
            letters = sum(char.isascii() and char.isalpha() for char in plain)
    else:
        letters = sum(char.isascii() and char.isalpha() for char in plain)
    if letters == 0:
        return 0
    if field == "title":
        if letters <= 2 and plain.strip().isupper():
            return 0
        return max(5, ceil(letters * 0.15))
    if layout_label in {"figure_caption", "fallback_line"}:
        return 2 if letters <= 50 else max(4, ceil(letters * 0.2))
    if layout_label == "title":
        return 2 if letters <= 20 else max(2, ceil(letters * 0.15))
    if letters < 20:
        return 1
    return max(4, ceil(letters * 0.2))


def retained_name_credit(source: str, translated: str, minimum_han: int) -> int:
    """Han-equivalent credit for proper names kept in the translation.

    The prompt instructs the model to keep names and identifiers
    unchanged, but the Han-volume floor is derived from source
    letters, so a short heading whose faithful rendering retains a
    model name ("4.5 INSPECTING VISION TRANSFORMER" ->
    "4.5 审视视觉 Transformer", 4 Han against a floor of 6) failed
    completeness deterministically, in batch and repair alike.
    A source word reappearing in the candidate in proper-name form
    (titlecase or internal capital) is rendered content, not
    untranslated prose; the same word left in capital-typeset or
    lowercase prose form earns nothing, and the echo gate still
    rejects wholesale retention. Credit is capped so retained
    names can never substitute for translating the prose itself.
    """
    if minimum_han <= 0:
        return 0
    plain, _ = protect(source, secrets.token_hex(8))
    plain = MARKER_PATTERN.sub(" ", plain)
    plain = re.sub(r"<[^>]*>", " ", plain)
    source_words = Counter(
        word.casefold()
        for word in re.findall(r"[A-Za-z][A-Za-z-]*", plain)
        if len(word) >= 4 and word.casefold() not in _FUNCTION_WORDS
    )
    if not source_words:
        return 0
    retained = Counter(
        word.casefold()
        for word in re.findall(r"[A-Za-z][A-Za-z-]*", translated)
        if (word.istitle() or any(char.isupper() for char in word[1:]))
        and word.casefold() in source_words
    )
    matched = sum(min(count, source_words[word]) for word, count in retained.items())
    return min(2 * matched, 6, minimum_han // 2)


def _is_refusal(text: str, source: str = "") -> bool:
    """Reject standalone refusals while allowing papers to discuss refusal language."""
    return not _SOURCE_REFUSAL.search(source) and bool(_RESPONSE_REFUSAL.search(text))


def has_unwanted_translation_prefix(text: str, source: str = "") -> bool:
    """Reject chat-style prefaces without rejecting a paper that quotes one."""
    return not _UNWANTED_TRANSLATION_PREFIX.search(source) and bool(
        _UNWANTED_TRANSLATION_PREFIX.search(text)
    )


def _check_translation_content(text: str) -> bool:
    folded = text.casefold()
    negated_causal_claim = bool(
        re.search(
            r"(?:不|未|无|没|非|不能|无法|尚未).{0,8}因果|因果.{0,8}(?:不|未|无|没|非)",
            folded,
        )
    )
    uncertainty = any(
        term in folded
        for term in (
            "不确定",
            "不明确",
            "不清楚",
            "尚未确定",
            "未能确定",
            "证据不足",
            "尚无定论",
        )
    )
    return _has_han(text) and negated_causal_claim and uncertainty


_PROSE_SENTENCE_BOUNDARY = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"“'(])")
_PROSE_SENTENCE_ABBREVIATIONS = frozenset(
    {"al", "approx", "cf", "dr", "eq", "fig", "figs", "i.e", "e.g", "no", "sec", "tab", "vs"}
)


def _source_prose_sentence_count(source: str) -> int:
    """Count prose sentences in the source, ignoring protected values.

    Protection runs first so decimals, citations, and formulas cannot
    create false boundaries. A piece counts only when it carries at
    least three lowercase words, which keeps headings, table labels,
    and identifier fragments out of the count; abbreviation-final
    pieces rejoin their neighbour instead of counting twice.
    """
    plain, _ = protect(source, secrets.token_hex(8))
    plain = MARKER_PATTERN.sub(" ", plain)
    plain = re.sub(r"<[^>]*>|\{\s*v\s*\d+\s*\}", " ", plain)
    plain = _CODE.sub(" ", plain)
    pieces = [piece.strip() for piece in _PROSE_SENTENCE_BOUNDARY.split(plain.strip())]
    merged: list[str] = []
    for piece in pieces:
        if not piece:
            continue
        previous_word = ""
        if merged:
            words = re.findall(r"[A-Za-z]+(?:\.[A-Za-z]+)?", merged[-1])
            previous_word = words[-1].casefold() if words else ""
        if merged and previous_word in _PROSE_SENTENCE_ABBREVIATIONS:
            merged[-1] = f"{merged[-1]} {piece}"
        else:
            merged.append(piece)
    return sum(
        1
        for piece in merged
        if sum(1 for word in re.findall(r"[A-Za-z][A-Za-z-]*", piece) if word.islower()) >= 3
    )


def _translated_sentence_count(translated: str) -> int:
    """Count sentence units in a Chinese translation.

    Full stops, question and exclamation marks, and semicolons all
    close a unit: merging two source sentences with a semicolon is
    faithful rendering, not omission. A trailing Han fragment with
    no terminator (a caption ending) counts as one final unit.
    """
    units = len(re.findall(r"[。！？；]", translated))
    tail = re.split(r"[。！？；]", translated)[-1]
    if _han_count(tail) >= 4:
        units += 1
    return units


def _validate_sentence_completeness(source: str, translated: str, field: str) -> None:
    """Reject a translation that drops whole source sentences.

    The Han-volume gate cannot see one dropped sentence inside a
    long paragraph, and a dropped sentence without numbers or
    citations leaves no structural trace. Sentence-unit parity is
    the remaining signal, applied only to egregious deficits: at
    least three source prose sentences and fewer than half as many
    translated units. Legitimate merging stays well above that
    line, and a false positive costs one bounded repair that
    retranslates the whole paragraph rather than failing the task.
    """
    source_sentences = _source_prose_sentence_count(source)
    if source_sentences < 3:
        return
    translated_sentences = _translated_sentence_count(translated)
    if translated_sentences * 2 < source_sentences:
        raise ServiceError(
            "MODEL_OUTPUT_INCOMPLETE",
            f"The translated {field} appears to omit whole sentences.",
            422,
            details={
                "source_sentences": source_sentences,
                "translated_sentences": translated_sentences,
            },
        )


def _validate_translation_field(source: str, translated: str, field: str) -> None:
    if not source:
        if translated:
            raise ServiceError(
                "MODEL_OUTPUT_INVALID", f"The model added content to the empty {field} field.", 422
            )
        return
    if has_unwanted_translation_prefix(translated, source):
        raise ServiceError(
            "MODEL_OUTPUT_INVALID", f"The model added a translation label to the {field}.", 422
        )
    if not translated or _is_refusal(translated, source):
        raise ServiceError("MODEL_REFUSED", f"The model did not translate the {field} field.", 422)
    _validate_preserved_numbers(source, translated)
    _validate_rich_tags(source, translated)
    if _looks_like_repeated_placeholder(source, translated):
        raise ServiceError(
            "MODEL_OUTPUT_INCOMPLETE",
            f"The model repeated a short phrase instead of translating the {field}.",
            422,
        )
    if len(translated) > max(80000, len(source) * 8):
        raise ServiceError("MODEL_OUTPUT_TOO_LARGE", f"The translated {field} is too long.", 422)
    if len(source) >= 80 and len(translated) < len(source) * 0.2:
        raise ServiceError(
            "MODEL_OUTPUT_INCOMPLETE", f"The translated {field} appears incomplete.", 422
        )
    if source_was_echoed(source, translated):
        raise ServiceError(
            "MODEL_LANGUAGE_MISMATCH", f"The model returned the {field} mostly unchanged.", 422
        )
    minimum_han = required_han_count(source, field=field)
    unprotected, _ = protect(source, secrets.token_hex(6))
    source_words = re.findall(r"[A-Za-z]{2,}", MARKER_PATTERN.sub(" ", unprotected))
    if minimum_han and source_words and not _has_han(translated):
        raise ServiceError(
            "MODEL_LANGUAGE_MISMATCH", f"The {field} is not in Simplified Chinese.", 422
        )
    han_count = _han_count(translated)
    credit = retained_name_credit(source, translated, minimum_han)
    if han_count + credit < minimum_han:
        raise ServiceError(
            "MODEL_OUTPUT_INCOMPLETE",
            f"The translated {field} appears incomplete.",
            422,
            details={
                "han_characters": han_count,
                "required_han_characters": minimum_han,
                "retained_name_credit": credit,
            },
        )
    if field in {"paragraph", "abstract"}:
        _validate_sentence_completeness(source, translated, field)
