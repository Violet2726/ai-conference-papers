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
