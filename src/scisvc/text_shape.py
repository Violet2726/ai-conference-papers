"""Surface primitives of extracted paper text, shared by every layer.

English shape vocabulary (heading words, function words, confirmed
prose residues) and the token patterns that appear in extracted rows
(formulas, code, URLs, rich-text tags, protection markers, dotted
leaders, digit-bearing identifiers, numbers) live here, below both
content classification and translation-quality validation. Neither
judgment layer owns the other's evidence: classification decides what
a row is, quality decides whether a translation is acceptable, and
both read the same surface facts from this module instead of
importing each other's private names.
"""

import re
import unicodedata

# Confirmed short prose residues from real PDF and summary translations.
RESIDUAL_ENGLISH_WORDS = frozenset(
    {
        "at",
        "below",
        "call",
        "corresponding",
        "existing",
        "from",
        "keep",
        "new",
        "observe",
        "rankcutoff",
        "returned",
        "samples",
        "track",
        "uses",
        "versus",
    }
)

MARKER_PATTERN = re.compile(r"⟪SVC[0-9a-z]+-\d{4}⟫")

# A diacritic is typography on a letter, never a word boundary, but
# PDF extraction routinely makes it one: the glyph ä in a surname
# reaches the checks precomposed ("Kärkkäinen"), as a combining mark
# ("Ka\u0308rkka\u0308inen"), or detached from its base letter with
# the layout space on either side ("K \u0308arkk \u0308ainen" in the
# tracking record, "K¨ arkk¨ ainen" in the rendered PDF). Word
# extraction over [A-Za-z] then sees the lowercase fragments "arkk"
# and "ainen" with the capital K isolated, and a faithfully retained
# name reads as untranslated English prose. Every comparison between
# extracted surfaces therefore folds diacritics first, through this
# one function: detached marks rejoin the fragments they split,
# combining marks and spacing clones drop, and letters that carry
# their diacritic without decomposing fold to their base form. The
# fold is only for comparison surfaces -- never for text shown to
# the model or the reader -- and it cannot hide untranslated prose:
# a leaked English sentence keeps every word, diacritic-bearing or
# not ("café" folds to "cafe", still source-backed residue).
_DIACRITIC_LETTER = r"[A-Za-z\u00c0-\u024f\u0370-\u03ff\u0400-\u04ff]"
_DIACRITIC_MARK = (
    r"(?:[\u0300-\u036f\u0483-\u0489\u1ab0-\u1aff\u1dc0-\u1dff"
    r"\u20d0-\u20ff\u2de0-\u2dff\ufe20-\ufe2f]"
    r"|[\u00a8\u00af\u00b4\u00b8\u02c6\u02c7\u02c9\u02ca\u02cb\u02cd"
    r"\u02d8-\u02dd\u0384\u0385\u1fbd\u1fbf\u1fc0\u1fc1\u1fcd-\u1fcf"
    r"\u1fdd-\u1fdf\u1fed-\u1fef\u1ffd\u1ffe])"
)
# A detached mark still touches part of its word on one side; the
# whitespace on the other side is the layout artifact that split
# the glyph, not a word boundary. A mark spaced on both sides is
# standalone apparatus and only drops, never glues two words.
_DETACHED_MARK_AFTER = re.compile(
    rf"(?<={_DIACRITIC_LETTER})(?:{_DIACRITIC_MARK})+\s+(?={_DIACRITIC_LETTER})"
)
_DETACHED_MARK_BEFORE = re.compile(
    rf"(?<={_DIACRITIC_LETTER})\s+(?:{_DIACRITIC_MARK})+(?={_DIACRITIC_LETTER})"
)
_DIACRITIC_MARK_ANYWHERE = re.compile(rf"(?:{_DIACRITIC_MARK})+")
_DIACRITIC_PRESENT = re.compile(
    rf"[\u00c0-\u024f\u0386-\u03ce\u0400-\u04ff\u1e00-\u1fff"
    rf"\u2c60-\u2c7f\ua720-\ua7ff]|{_DIACRITIC_MARK}"
)
# Letters whose diacritic has no canonical decomposition.
_FOLDED_LETTERS = str.maketrans(
    {
        "æ": "ae",
        "Æ": "Ae",
        "œ": "oe",
        "Œ": "Oe",
        "ß": "ss",
        "ẞ": "Ss",
        "ø": "o",
        "Ø": "O",
        "đ": "d",
        "Đ": "D",
        "ð": "d",
        "Ð": "D",
        "þ": "th",
        "Þ": "Th",
        "ł": "l",
        "Ł": "L",
        "ħ": "h",
        "Ħ": "H",
        "ŋ": "n",
        "Ŋ": "N",
        "ŧ": "t",
        "Ŧ": "T",
        "ı": "i",
        "ſ": "s",
        "ĸ": "k",
    }
)


def fold_diacritics(text: str) -> str:
    """Comparison surface with diacritics folded to base letters."""
    if text.isascii() or not _DIACRITIC_PRESENT.search(text):
        return text
    rejoined = text
    while True:
        folded = _DETACHED_MARK_AFTER.sub("", _DETACHED_MARK_BEFORE.sub("", rejoined))
        if folded == rejoined:
            break
        rejoined = folded
    decomposed = unicodedata.normalize("NFD", rejoined)
    return _DIACRITIC_MARK_ANYWHERE.sub("", decomposed).translate(_FOLDED_LETTERS)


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
FUNCTION_WORDS = frozenset(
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

# Cross-reference labels are prose styled separately from their
# number ("Figure 3", "Theorem 4.1"); the label translates, the
# number is the protected value.
REFERENCE_LABEL_WORDS = frozenset(
    {
        "algorithm",
        "algorithms",
        "appendix",
        "equation",
        "equations",
        "figure",
        "figures",
        "lemma",
        "lemmas",
        "section",
        "sections",
        "table",
        "tables",
        "theorem",
        "theorems",
    }
)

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


FORMULA_PATTERN = re.compile(
    r"\$\$[\s\S]*?\$\$|\\\[[\s\S]*?\\\]|\\\([\s\S]*?\\\)|"
    r"\\begin\{(?:equation|align|gather|multline|split|cases|array)\*?\}[\s\S]*?"
    r"\\end\{(?:equation|align|gather|multline|split|cases|array)\*?\}|"
    r"(?<!\\)\$(?!\s)[^$\n]+?\$"
)

RICH_TAG_PATTERN = re.compile(
    r"</?(?:b|i|u|em|strong|span|a|sup|sub|style)\d*(?:\s+id\s*=\s*['\"]\s*\d+\s*['\"])?\s*>",
    re.IGNORECASE,
)
PAIRED_TAG_PATTERN = re.compile(
    r"</?(b|i|u|em|strong|span|a|sup|sub|style)\d*\b(?:[^>\"']+|\"[^\"]*\"|'[^']*')*>",
    re.IGNORECASE,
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
URL_PATTERN = re.compile(
    r"(?:https?://|doi:\s*10\.)[^\s<>\]\[(){}"
    r"\u3001\u3002\uff0c\uff0e\uff1b\uff1a\uff01\uff1f\u2026"
    r"\uff08\uff09\uff3b\uff3d\uff5b\uff5d\u3010\u3011\u300c\u300d\u300e\u300f"
    r"\u300a\u300b\u3008\u3009\u3014\u3015\u3016\u3017\u201c\u201d\u2018\u2019\u00ab\u00bb"
    r"\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3040-\u30ff\uac00-\ud7af]+"
    r"(?:(?<=[/.-])\s(?:[a-z0-9][\w.-]*[-./][\w./?=&%-]*"
    r"|[a-z0-9][\w.-]*(?=<|$|[).,;:\uff09\u3011\u300d\u300f\u300b\u3009])))*",
    re.IGNORECASE,
)
EMAIL_PATTERN = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def strip_urls(text: str) -> str:
    """Remove URLs whole, including space-split slug continuations."""
    return URL_PATTERN.sub(" ", text)

IDENTIFIER_WITH_DIGIT_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_])\d+x[A-Z][A-Za-z0-9]*|"
    r"(?<![A-Za-z0-9_])(?:[A-Za-z][A-Za-z0-9_./:+-]*\d[A-Za-z0-9_./:+-]*)(?![A-Za-z0-9_])"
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
    plain = re.sub(r"<[^>]*>", " ", text)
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
