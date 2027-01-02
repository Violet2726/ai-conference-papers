"""Recognize URLs, citations, structured notation and joined prose in extracted text."""

import re
from itertools import pairwise

from scisvc.vocabulary import (
    COMMON_HEADINGS,
    FUNCTION_WORDS,
    HEADING_WORDS,
    NAME_PARTICLES,
    REFERENCE_ABBREVIATIONS,
    REFERENCE_LABEL_WORDS,
)

LIST_GLYPHS = frozenset("•◦▪‣●")

# Count and repair the same source sentences. Equations often define
# several symbols inside one sentence using parenthetical abbreviations.
_ABBREVIATIONS = REFERENCE_ABBREVIATIONS | {
    "a.k.a",
    "al",
    "approx",
    "cf",
    "dr",
    "i.e",
    "e.g",
    "eqs",
    "no",
    "resp",
    "vs",
    "w.r.t",
}
# Title case distinguishes prefixes from units and acronyms (ms, MR).
_ABBREVIATION_END = re.compile(
    r"(?<![A-Za-z])(?:(?-i:Mr|Mrs|Ms|Prof)|"
    + "|".join(map(re.escape, sorted(_ABBREVIATIONS)))
    + r")\.$",
    re.I,
)
_SENTENCE_GAP = re.compile(r"(?<=[.!?])\s+(?=[A-Z\[\"“'(])")


def abbreviation_end(value: str) -> bool:
    return bool(_ABBREVIATION_END.search(value))


def source_sentences(text: str):
    """Split protected prose only at a plausible new sentence."""
    start = 0
    for gap in _SENTENCE_GAP.finditer(text):
        if not _ABBREVIATION_END.search(text, max(0, gap.start() - 24), gap.start()):
            if piece := text[start : gap.start()].strip():
                yield piece
            start = gap.end()
    if tail := text[start:].strip():
        yield tail


# Parenthetical author lists have two common styles, with and without
# a comma before the year. A PDF font may encode an accent as a separate
# inline formula between two letters in a surname.
_PARTICLE = "(?:" + "|".join(sorted(NAME_PARTICLES)) + ")"
_NAME = r"[A-ZÀ-ÖØ-Þ](?:[\w'’.-]|\{[vf]\d+\}(?=[^\W\d_]))+"
_PERSON = rf"(?:{_PARTICLE}\s+){{0,2}}{_NAME}(?:\s+{_NAME})?"
_AUTHORS = rf"{_PERSON}(?:(?:,\s*(?:and\s+)?|\s+(?:&|and)\s+){_PERSON})*(?:\s+et al\.)?"
# TeX Symbol private-use code points and their Unicode equivalents.
BRACKET_PIECES = str.maketrans("\uf8ee\uf8ef\uf8f0\uf8f9\uf8fa\uf8fb", "⎡⎢⎣⎤⎥⎦")

# Numeric coordinates and enumerated symbols can be plain roman text.
# A pair of numbers already merges in _notation_glue_merges. With
# three or more values neither adjacent pair sees both outer brackets.
_SCALAR = r"[+−-]?(?:\d+(?:\.\d+)?|\.\d+)"
_LABEL = r"(?:[A-Z]+|[a-z])\d*"
_CODES = r"[A-Za-z]\s*=\s*[A-Za-z]{1,2}(?:\s*[,;]\s*[A-Za-z]{1,2})+"
_VECTOR = rf"(?:{_SCALAR}(?:\s*[,;]\s*{_SCALAR}){{2,}}|{_LABEL}(?:\s*[,;]\s*{_LABEL})+|{_CODES})"
SIMPLE_TUPLE = re.compile(rf"\(\s*{_VECTOR}\s*\)|\[\s*{_VECTOR}\s*\]")
_SERIES = re.compile(rf"(?<![\w.,/]){_SCALAR}(?:,\s+{_SCALAR})+(?![\w%‰/]|[.,]\d)")


def paired_series(text: str):
    """Keep each of two coordinated numeric sequences in its printed order.

    Missing parentheses are common in prose. Both sides must contain
    comma-separated measurements. A single list with a final conjunction
    and independent quantities in different clauses stay editable.
    """
    if "," not in text:
        return
    for a, b in pairwise(_SERIES.finditer(text)):
        if re.fullmatch(r",?\s+(?:and|or|versus|vs\.?)\s+", text[a.end() : b.start()], re.I):
            yield a.span()
            yield b.span()


NUMERIC_CITATION = re.compile(
    r"\[(?P<ids>\d+(?:\s*[,;–-]\s*\d+)*)(?:\s*[,;]\s*§\s*\d+(?:\.\d+)*)?\]"
)
CITATION_YEAR = r"(?:1\d{3}|20\d{2})[a-z]?"
AUTHOR_YEAR_CELL = re.compile(rf"{_AUTHORS}\s+\({CITATION_YEAR}\)")
_AUTHOR_YEAR = rf"{_AUTHORS}(?:\s*,\s*|\s+){CITATION_YEAR}"
# Without a comma, an isolated capitalized word and a year may
# be a date. A list, conjunction or "et al." supplies the evidence.
AUTHOR_YEAR_CITATION = re.compile(
    rf"\((?=[^()]*?(?:[,;&]|\band\b|\bet al\.)){_AUTHOR_YEAR}(?:\s*;\s*{_AUTHOR_YEAR})*\)"
)
# In running prose a two-word name before "et al." can swallow a
# sentence opener ("Following Smith et al.") or a preceding sentence.
# A linked year can touch "et al." directly, unlike a function call.
_NARRATIVE_AUTHOR = (
    r"[A-Z][\w'’.-]+(?:\s+(?:et al\.|(?:&|and)\s+[A-Z][\w'’.-]+))*(?:\s+[A-Z][\w'’.-]+)?"
)
NARRATIVE_CITATION = re.compile(
    rf"\b{_NARRATIVE_AUTHOR}(?:\s+|(?<=et al\.))\({CITATION_YEAR}"
    rf"(?:\s*;\s*(?:[a-z]|{CITATION_YEAR}))*\)"
)
AUTHOR_CITATIONS = (AUTHOR_YEAR_CITATION, NARRATIVE_CITATION)


CAPTION_LAYOUTS = frozenset({"figure_caption", "table_caption", "table_footnote", "fallback_line"})
CAPTION_PREFIX = re.compile(r"^(?:table|figure|fig\.)\s+(?:[A-Z]?\d+[A-Za-z]?|[IVX]+)\s*[:.]", re.I)
ENUMERATED_ROW = re.compile(r"^\(?(\d{1,3})\s*[.):](?=\s|$)")


_MARKER_STEM = r"\[\[(?:[A-Za-z][A-Za-z-]{1,24}_)?V[1-9][0-9]*\]"
MARKER_PATTERN = re.compile(_MARKER_STEM + r"\]")
UNCLOSED_MARKER = re.compile(r"(?<!\[)" + _MARKER_STEM + r"(?![\[\]])")


RICH_TAG_PATTERN = re.compile(
    r"</?(?:b|i|u|em|strong|span|a|sup|sub|style)\d*(?:\s+id\s*=\s*['\"]\s*\d+\s*['\"])?\s*>",
    re.IGNORECASE,
)


def following_citation(match: re.Match[str]) -> re.Match[str] | None:
    """Match an adjacent reference across link styles and localized punctuation."""
    tail = RICH_TAG_PATTERN.sub("", match.string[match.end() : match.end() + 1024]).lstrip()
    tail = tail.translate(str.maketrans("（），；", "(),;"))
    return AUTHOR_YEAR_CITATION.match(tail) or NUMERIC_CITATION.match(tail)


PAIRED_TAG_PATTERN = re.compile(
    r"</?(b|i|u|em|strong|span|a|sup|sub|style)\d*\b(?:[^>\"']|\"[^\"]*\"|'[^']*')*>",
    re.IGNORECASE,
)


# Engine placeholders hide a formula -- or, routinely, a single
# accented glyph the layout engine could not typeset as text.
ENGINE_PLACEHOLDER_PATTERN = re.compile(r"\{[vf]\d+\}", re.IGNORECASE)

# A shared percent sign may follow both operands, or each can have
# its own sign. Keep the printed operator without assuming that the
# expression denotes a range rather than a difference.
_DECIMAL = r"\d{1,6}(?:\.\d{1,6})?"
PERCENT_PAIR = re.compile(
    rf"(?<![A-Za-z0-9_])(?<!\d\.)[+−-]?{_DECIMAL}(?:[^\S\r\n]*[%％])?[^\S\r\n]*[-–—−]"
    rf"[^\S\r\n]*[+−-]?{_DECIMAL}[^\S\r\n]*[%％]"
)
PERCENT_AMOUNT = re.compile(
    rf"{PERCENT_PAIR.pattern}|(?:{_DECIMAL}|{ENGINE_PLACEHOLDER_PATTERN.pattern})\s*[%％]"
)
# PDFMiner's textual stand-in for a glyph with no Unicode mapping.
UNMAPPED_CID_PATTERN = re.compile(r"\(\s*cid:\s*\d+\s*\)", re.IGNORECASE)
# Only recognised layout tokens separate prose. In particular, two
# comparisons can enclose a sentence, or even many pages of a paper.
LAYOUT_TOKEN_PATTERN = re.compile(
    rf"{RICH_TAG_PATTERN.pattern}|{ENGINE_PLACEHOLDER_PATTERN.pattern}", re.IGNORECASE
)
# Named fields and special tokens are literal parts of prompts and datasets.
_FIELD_NAME = r"[A-Za-z_][A-Za-z0-9_-]{0,127}"
TEMPLATE_FIELD_PATTERN = re.compile(rf"\{{(?![vf]\d+\}}){_FIELD_NAME}\}}|</?{_FIELD_NAME}>", re.I)
OPTIMIZER_PATTERN = re.compile(r"(?<![A-Za-z])arg\s*(?:min|max)(?![A-Za-z])", re.I)


# Compact group names, orders of growth and indexed methods are single
# expressions. A space before the number may instead start an enumerated
# claim, and four digits may be a citation year.
INTEGER_CALL = re.compile(r"(?<![A-Za-z0-9_])[A-Z]+\([0-9]{1,3}\)(?![A-Za-z0-9_])")
NUMBERED_NAME = re.compile(
    r"(?<![A-Za-z0-9_/-])[A-Z]{2,}(?:-[A-Z0-9]+)*(?P<gap>[ \t]*)"
    r"(?:\([0-9]{1,3}\)|（[0-9]{1,3}）)(?![A-Za-z0-9_])"
)
_CLAUSE_END = re.compile(r"(?:$|[.!?]|[,;](?!\s*\())")


def numbered_names(text: str):
    """Keep a short parenthetical locator with its printed name.

    A number at the start of an enumerated proposition has no such
    attachment. Require the end of a source clause after the pair.
    """
    for item in NUMBERED_NAME.finditer(text):
        if item["gap"] and _CLAUSE_END.match(text, item.end()):
            yield item


_ARG = rf"(?:{ENGINE_PLACEHOLDER_PATTERN.pattern}|[·⋅])"
_APPLICATION = re.compile(
    rf"({ENGINE_PLACEHOLDER_PATTERN.pattern}|(?<![a-z0-9_])[a-z][a-z0-9_]*)"
    rf"\(\s*({_ARG}(?:\s*,\s*{_ARG})*)\s*\)",
    re.I,
)


def formula_calls(text: str, formulas: dict[str, str] | None = None):
    """Keep inline calls and operator-bound parenthesized expressions intact."""
    if "(" not in text:
        return
    for match in INTEGER_CALL.finditer(text):
        yield match.span()
    readings = formulas or {}
    for match in _APPLICATION.finditer(text):
        name, args = match.groups()
        if name.startswith("{"):
            # A single opaque parenthetical might be a citation. Only
            # bind it into an equation when the glyphs on *both* edges
            # provide the operators and the operand is known.
            if "," not in args:
                tail = ENGINE_PLACEHOLDER_PATTERN.match(text, match.end())
                if (
                    tail
                    and readings.get(name, "").rstrip().endswith(("=", "≈", "≡", "≤", "≥"))
                    and readings.get(args, "").strip()
                    and readings.get(tail[0], "")
                    .lstrip()
                    .startswith(("/", "÷", "×", "∗", "⋅", "^"))
                ):
                    yield match.start(), tail.end()
                continue
        else:
            # The parentheses of an ordinary word can enclose a year or
            # reference. Only a variable or an argument hole attests a call.
            glyphs = (readings.get(k, "").strip() for k in ENGINE_PLACEHOLDER_PATTERN.findall(args))
            if not all(len(g) == 1 and (g.isalpha() or g in "·⋅") for g in glyphs):
                continue
        yield match.span()


# Extraction glue can weld an English prose word onto a digit-bearing
# value, and the welded token then matches the identifier pattern
# whole: "close to1", "The10,000 dimension", "L2-regularized". The
# word is hidden from the model inside the protected marker and
# restored verbatim, so the translation keeps English the model
# never saw. Two shapes prove the word is prose rather than part of
# an identifier, by morphology alone:
#
# * a closed-class word (a function word or a cross-reference
#   label, neither of which can be an identifier component) glued
#   directly to a quantity -- "to1", "The10,000", "Figure3". The
#   quantity must read as a quantity: a plain number (thousands
#   separators, a decimal, a fraction) with at most a percent sign,
#   an ordinal suffix, or a single scale/dimension letter after it.
#   A letter-digit continuation ("As2O3") is identifier shape and
#   never splits, and neither does an all-caps word (acronym or
#   capital-typeset heading shape).
# * a digit-bearing identifier core hyphenated to a lowercase word
#   with derivational adjective/participle morphology --
#   "L2-regularized", "ImageNet-1K-trained", "COVID-19-positive".
#   The suffix is a modifier describing the core, not part of its
#   name. Suffixes without that morphology ("GPT-4o-mini",
#   "llama-3.1-instruct", "ViT-L/16", "1/3-MMS") stay whole.
#
# This is a surface fact, stated once here: protection uses it to
# split the word out before marking, and the residual-English check
# scans raw source and output with it independently, so a word
# protection swallowed is still visible to the check.
_CLOSED_CLASS_WORDS = frozenset(
    word for word in FUNCTION_WORDS | REFERENCE_LABEL_WORDS if len(word) >= 2
)


_CLOSED_CLASS_GLUE = re.compile(
    r"(?<![A-Za-z])(" + "|".join(sorted(_CLOSED_CLASS_WORDS, key=len, reverse=True)) + r")(?=\d)",
    re.IGNORECASE,
)


_QUANTITY_AFTER_GLUE = re.compile(
    r"(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?:/\d+(?:\.\d+)?)?"
)


_PROSE_SUFFIX_ENDINGS = (
    "able",
    "ible",
    "tion",
    "ness",
    "less",
    "like",
    "wise",
    "ful",
    "ous",
    "ive",
    "ary",
    "ory",
    "ent",
    "ant",
    "ing",
    "ed",
    "al",
    "ic",
)


_IDENTIFIER_HYPHEN_SUFFIX = re.compile(
    r"(?<![A-Za-z0-9_])"
    r"([A-Za-z][A-Za-z0-9]*(?:[-./][A-Za-z0-9]+)*)"
    r"-([a-z]{4,})(?![A-Za-z])"
)


def glued_prose_spans(text: str) -> list[tuple[int, int]]:
    """Spans of English prose words extraction glued to a value.

    Covers the two shapes above. A span either ends where its
    quantity begins (closed-class glue) or starts right after the
    hyphen joining it to an identifier core (modifier suffix).
    """
    spans: list[tuple[int, int]] = []
    for match in _CLOSED_CLASS_GLUE.finditer(text):
        word = match.group(1)
        if not (word.islower() or word.istitle()):
            continue
        quantity = _QUANTITY_AFTER_GLUE.match(text, match.end())
        if quantity is None:
            continue
        end = quantity.end()
        if text[end : end + 1] in {"%", "‰"}:
            end += 1
        elif (
            text[end : end + 2].casefold() in {"st", "nd", "rd", "th"}
            and not text[end + 2 : end + 3].isalpha()
        ):
            end += 2
        elif text[end : end + 1].isalpha() and not text[end + 1 : end + 2].isalnum():
            # One scale/dimension letter ("2D", "10K", "2x") may close
            # the quantity; a letter followed by more identifier
            # characters ("As2O3", "to1a") may not.
            if not (text[end].isupper() or text[end] == "x"):
                continue
            end += 1
        if text[end : end + 1].isalnum() or text[end : end + 1] == "+":
            continue
        if text[end : end + 1] == "-":
            # A hyphenated modifier after the quantity ("to1D-based")
            # still leaves a quantity; a hyphenated range or name
            # continuation ("in2020-21") does not prove one.
            modifier = re.match(r"-([a-z]{4,})(?![A-Za-z])", text[end:])
            if modifier is None or not modifier.group(1).endswith(_PROSE_SUFFIX_ENDINGS):
                continue
        spans.append(match.span(1))
    for match in _IDENTIFIER_HYPHEN_SUFFIX.finditer(text):
        core, suffix = match.group(1), match.group(2)
        if not any(char.isdigit() for char in core):
            continue
        if not suffix.endswith(_PROSE_SUFFIX_ENDINGS):
            continue
        spans.append(match.span(2))
    spans.sort()
    return spans


# In a PDF a glyph run can stand for some or all digits of a price.
_PRICE_VALUE = rf"[+\-−]?(?:\d|\.\d|{ENGINE_PLACEHOLDER_PATTERN.pattern})"
_PRICE_START = rf"[ \t]*{_PRICE_VALUE}"
CURRENCY_PREFIX = re.compile(rf"\\?\$[ \t]*(?={_PRICE_VALUE})", re.I)
# A formatted name or quantity can contain its own dollar delimiters. Consume
# a complete group (including a nested command) before considering a close.
# Keep these alternatives disjoint and never backtrack into a closed group.
_TEX_GROUP = r"\{(?:\\.|\{(?:\\.|[^{}\\\n])*+\}|[^{}\\\n])*+\}"
_PROSE_RUN = r"\b[A-Za-z]{2,}(?:[ \t]+[a-z]{2,}){2}\b"
FORMULA_PATTERN = re.compile(
    r"\$\$[\s\S]*?\$\$|\\\[[\s\S]*?\\\]|\\\([\s\S]*?\\\)|"
    r"\\begin\{(?:equation|align|gather|multline|split|cases|array)\*?\}[\s\S]*?"
    r"\\end\{(?:equation|align|gather|multline|split|cases|array)\*?\}|"
    # A price and the next price are not delimiters. Keep mathematical
    # notation such as $2 / \text{step size}$ and $\le$5 intact.
    r"(?<!\\)\$(?![ \t]*\$)"
    rf"(?!{_PRICE_START}(?:[^$\n\\^_{{}}]|{ENGINE_PLACEHOLDER_PATTERN.pattern})*"
    rf"(?:\${_PRICE_START}|\s[A-Za-z]{{2,}}\b|\\\s*n(?![a-z])))"
    # Spaces are legitimate inside math. Don't pair the end of one expression
    # with the start of the next across prose or before another TeX command.
    rf"(?:{_TEX_GROUP}|\\{{1,2}}\$|\\.|(?!{_PROSE_RUN})[^$\\\n])++"
    r"(?:(?<!\s)\$|\$(?!\\[A-Za-z]))"
)


CODE_PATTERN = re.compile(r"`[^`\n]+`|<code\b[^>]*>[\s\S]*?</code\s*>", re.IGNORECASE)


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
# them breaks the identifier gate. CJK sentence punctuation terminates a
# URL too; otherwise a restored link followed by `。` looks like a changed URL.
# The same holds for the brackets and quotes Chinese typesetting puts
# around a link -- "（https://www.tensorflow.org/datasets）提供" extracted
# the URL as ".../datasets）提供", so every faithful translation of that
# DDPM paragraph failed as a changed URL, repair and sentence pieces
# included, because the marker restored correctly and only the
# extraction boundary was wrong. CJK ideographs, kana and hangul
# terminate a URL for the same reason: they are translated prose glued
# to the restored value, never part of a paper's URL or DOI.
# A final prose delimiter belongs to the sentence. Keep internal dots,
# colons and separators, including those in paths, DOIs and versions.
URL_PATTERN = re.compile(
    r"(?:https?://|doi:\s*10\.)[^\s<>\]\[(){}"
    r"\u3001\u3002\uff0c\uff0e\uff1b\uff1a\uff01\uff1f\u2026"
    r"\uff08\uff09\uff3b\uff3d\uff5b\uff5d\u3010\u3011\u300c\u300d\u300e\u300f"
    r"\u300a\u300b\u3008\u3009\u3014\u3015\u3016\u3017\u201c\u201d\u2018\u2019\u00ab\u00bb"
    r"\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3040-\u30ff\uac00-\ud7af]+"
    # After a dot require a continuation with an internal separator.
    # A bare word after a period can start the next sentence.
    r"(?:(?<=[/._-])\s[a-z0-9][\w.-]*[-./][\w][\w./?=&%-]*"
    # The renderer can add padding just before closing a styled URL run.
    r"|(?<=[/_-])\s[a-z0-9][\w.-]*(?=\s+</style>|<|$|[).,;:\uff09\u3011\u300d\u300f\u300b\u3009]))*"
    r"(?<![.,;:])",
    re.IGNORECASE,
)


EMAIL_PATTERN = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def strip_urls(text: str) -> str:
    """Remove URLs whole, including space-split slug continuations."""
    return URL_PATTERN.sub(" ", text)


# A line break can split a numbered identifier at its hyphen
# ("ViT- L/16", "Kinet- ics700", "JFT- 300M"). Protecting only the
# digit-bearing tail leaves the head visible prose: the model drops
# or translates it, the marker restores just the tail, and the
# identifier gate -- which joins hyphen breaks -- then rejects every
# candidate, repair included. The whole split identifier is one
# protected value. A hyphen-broken ordinary word ("informa- tion",
# "pre- trained") has no digit in its tail and stays translatable.
SPLIT_IDENTIFIER = re.compile(
    r"(?<![A-Za-z0-9_])\d+x[A-Z][A-Za-z]+-\s+[a-z]+|"
    r"(?<![A-Za-z0-9_])[A-Za-z][A-Za-z0-9]*-\s+"
    r"[A-Za-z0-9][A-Za-z0-9_./:+-]*\d[A-Za-z0-9_./:+-]*(?<![.:])(?![A-Za-z0-9_])"
)


# Dotted implementation and file names without digits are otherwise
# invisible to the identifier check. Require a complete stem and qualifier
# so "A.B.", sentence boundaries and decimal points stay independent.
DOTTED_NAME = re.compile(
    r"(?<![A-Za-z0-9_.])[A-Z][A-Za-z_]+(?:\.[a-z][a-z_]+)+(?![A-Za-z0-9_]|\.[A-Za-z0-9_])"
)


# A ranking measure and its cutoff are one quantity. Do not read the
# numeric part as a score or the slash between cutoffs as a fraction.
_CUTOFF = r"\d{1,6}(?:\.\d{1,5})?"
METRIC_AT = re.compile(
    r"(?<![A-Za-z0-9_.+/@-])[A-Za-z][A-Za-z0-9_-]{0,23}@"
    rf"(?:[kKnN]|{_CUTOFF}(?:[/:]{_CUTOFF}){{0,5}})"
    r"(?![A-Za-z0-9_@]|\.[A-Za-z0-9]|[/:]\d)"
)


# A digit-led name needs evidence beyond a number glued to prose:
# a capitalized component with a numeric suffix, or a named multiplier.
# Protecting only the leading number leaves the suffix out of both checks.
IDENTIFIER_WITH_DIGIT_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_])(?:\d+(?:[A-Z][A-Za-z]*\d|x\d*[A-Z])[A-Za-z0-9_]*"
    r"|[A-Za-z][A-Za-z0-9_./:+-]*\d[A-Za-z0-9_./:+-]*(?<![.:]))(?![A-Za-z0-9_])"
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
NUMBER_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_])(?<!\d\.)[-+−]?"
    r"(?:\d+(?:\.\d+){2,}|\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+\.\d+|(?<!\.\.)\.\d+|\d+)"
    r"(?:[eE][-+−]?\d+)?(?:%|‰)?(?![0-9_])"
)


# Some publishers print a space after a grouping comma. The same surface
# can be a pair of values. Preserve the punctuation without interpreting
# the digits as either a single larger number or a list.
PRINTED_DIGITS = re.compile(
    r"(?<![A-Za-z0-9_@./-])\d{1,3}(?:,[^\S\r\n]*\d{3})+(?:\.\d+)?(?![0-9_])"
)


def spaced_digit_groups(text: str):
    if "," not in text:
        return
    for group in PRINTED_DIGITS.finditer(text):
        if not any(c.isspace() for c in group[0]):
            continue
        lead = text[max(0, group.start() - 24) : group.start()]
        tail = text[group.end() : group.end() + 24]
        # Leave explicit lists, reference ranges and adjacent dimensions
        # to their own notation rules. Never bind part of a longer list.
        if (
            re.search(r"(?:\d\s*,|\[)\s*$", lead)
            or re.match(r"\s*(?:,\s*\d|,?\s*(?:and|or)\b|\])", tail, re.I)
            or (re.search(r"\d\s*[x×]\s*$", lead) and re.match(r"\s*[x×]\s*\d", tail))
        ):
            continue
        yield group


# Dotted leaders ("Tasks . . . . 10", "任务......10") are layout
# punctuation filling the gap to a page number. When the last leader
# dot glues to the number it must not turn the page value into a
# decimal (.10). An ellipsis is three unspaced dots and stays content;
# leaders are spaced dots or a longer unspaced run. Leaders are also
# protected markers: left as plain text the model drops them and the
# contents entry collapses onto its page number.
DOTTED_LEADERS_PATTERN = re.compile(r"(?:\.\s+){2,}\.\s*|\.{4,}")


def uppercase_styled_ranges(visible_text: str) -> list[tuple[int, int]]:
    """Ranges of visible text typeset in capitals as ordinary prose.

    Acronym protection must not hide such prose from the model: a
    title like "AN IMAGE IS WORTH ..." would otherwise reach the
    model as a row of markers, come back unchanged, and pass every
    completeness check because the protected source has no letters
    left to demand a translation of. A run of uppercase words is
    styled prose when it contains a function word, a long ordinary
    word, or only heading vocabulary; a bare acronym list such as
    "CNN RNN LSTM" matches none of these and stays protected.
    Word length is the general evidence, not a heading vocabulary:
    small-caps headings extract as capitals whatever their words
    ("EXTENSIONS", "ACKNOWLEDGMENTS", "ADAM'S UPDATE RULE"), and a
    single word of eight or more letters, a possessive, or a run
    whose words average ordinary-word length is typeset prose, not
    an acronym -- acronyms are short. A single short capital word
    ("ADAMAX", "BERT") carries no such evidence and stays a name.
    """
    masked = MARKER_PATTERN.sub(lambda match: " " * len(match.group()), visible_text)
    words = [(match.group(), match.span()) for match in re.finditer(r"[A-Za-z]+", masked)]
    ranges: list[tuple[int, int]] = []
    run: list[tuple[str, tuple[int, int]]] = []
    possessive = False

    def flush() -> None:
        nonlocal possessive
        if not run:
            possessive = False
            return
        folded = [word.casefold() for word, _span in run]
        styled = (
            " ".join(folded) in COMMON_HEADINGS
            or all(word in HEADING_WORDS or word in FUNCTION_WORDS for word in folded)
            or (len(run) >= 3 and any(word in FUNCTION_WORDS for word in folded))
            or any(len(word) >= 8 for word in folded)
            or (possessive and any(len(word) >= 4 for word in folded))
            or (
                len(run) >= 2
                and min(len(word) for word in folded) >= 4
                and 2 * sum(len(word) for word in folded) >= 9 * len(run)
            )
            or (len(run) >= 3 and sum(len(word) for word in folded) >= 5 * len(run))
        )
        if styled:
            ranges.append((run[0][1][0], run[-1][1][1]))
        run.clear()
        possessive = False

    for word, span in words:
        if word == "S" and span[0] > 0 and masked[span[0] - 1] in "'’" and run:
            # A possessive suffix ("ADAM'S UPDATE RULE") is prose
            # apparatus, not a one-letter acronym in the run.
            possessive = True
        elif word.isupper():
            run.append((word, span))
        else:
            flush()
    flush()
    return ranges


def is_uppercase_heading(text: str) -> bool:
    plain = RICH_TAG_PATTERN.sub(" ", text)
    numbered = re.match(r"^\s*(?:[A-Z]\.)?\d+(?:\.\d+)*[.)]?\s+", plain)
    if numbered:
        plain = plain[numbered.end() :].strip()
    words = re.findall(r"[A-Za-z]{2,}", plain)
    if not words or not all(word.isupper() for word in words):
        return False
    if re.search(r"\d", plain) or not any(len(word) >= 4 for word in words):
        return False
    # Styled prose is a heading at any word count, including the
    # single long word of a small-caps section title. A section
    # number before capital words is heading shape even when the
    # words themselves are a name or acronym ("7.1 ADAMAX"): the row
    # reaches the model, and the Han floor -- which reads the same
    # styled evidence -- decides whether anything must change.
    return bool(
        uppercase_styled_ranges(plain)
        or numbered
        or (len(words) >= 2 and re.search(r"[.!?;:]\s*$", plain))
    )
