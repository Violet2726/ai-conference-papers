"""Fold diacritics, extraction artifacts and engine marks for comparisons only."""

import re
import unicodedata

from scisvc.text_shape import ENGINE_PLACEHOLDER_PATTERN, MARKER_PATTERN, RICH_TAG_PATTERN

# A diacritic is typography on a letter, never a word boundary, but
# PDF extraction routinely makes it one: the glyph ä in a surname
# reaches the checks precomposed ("Kärkkäinen"), as a combining mark
# ("Ka\u0308rkka\u0308inen"), detached from its base letter with
# the layout space on either side ("K \u0308arkk \u0308ainen" in the
# tracking record, "K¨ arkk¨ ainen" in the rendered PDF), or hidden
# outright behind an engine placeholder between style runs
# ("<style>K</style>{v13}<style>arkk</style>{v16}<style>ainen" in
# the CLIP tracking record, where {v13}/{v16} hold the diaeresis).
# Word extraction over [A-Za-z] then sees the lowercase fragments
# "arkk" and "ainen" with the capital K isolated, and a faithfully
# retained name reads as untranslated English prose. Every
# comparison between extracted surfaces therefore reads the one
# comparison surface below: token fragments split only by apparatus
# (rich tags, engine placeholders, protection markers) or by a
# detached mark rejoin, combining marks and spacing clones drop,
# and letters that carry their diacritic without decomposing fold
# to their base form. The surface is only for comparison -- never
# for text shown to the model or the reader -- and it cannot hide
# untranslated prose: a leaked English sentence keeps every word,
# diacritic-bearing or not ("café" folds to "cafe", still
# source-backed residue), and apparatus a layout space separates
# from the next word ("the {v1} model") stays a word boundary.
_DIACRITIC_LETTER = r"[A-Za-z\u00c0-\u024f\u0370-\u03ff\u0400-\u04ff]"


_DIACRITIC_MARK = (
    r"(?:[\u0300-\u036f\u0483-\u0489\u1ab0-\u1aff\u1dc0-\u1dff"
    r"\u20d0-\u20ff\u2de0-\u2dff\ufe20-\ufe2f]"
    r"|[\u00a8\u00af\u00b4\u00b8\u02c6\u02c7\u02c9\u02ca\u02cb\u02cd"
    r"\u02d8-\u02dd\u0384\u0385\u1fbd\u1fbf\u1fc0\u1fc1\u1fcd-\u1fcf"
    r"\u1fdd-\u1fdf\u1fed-\u1fef\u1ffd\u1ffe])"
)


# Apparatus that can sit inside one typeset token: a style-run
# boundary, a placeholder hiding a glyph, a protection marker
# hiding a fragment. It is layout, not content, so a comparison
# surface may cross it; a layout space may not be crossed the same
# way, because spaces are how the serialization spells word
# boundaries ("word <style>word</style>" is two words).
_APPARATUS = (
    rf"(?i:{RICH_TAG_PATTERN.pattern}|{ENGINE_PLACEHOLDER_PATTERN.pattern}"
    rf"|{MARKER_PATTERN.pattern})"
)


# A detached mark still touches part of its word on one side
# (apparatus aside); the whitespace on the other side is the layout
# artifact that split the glyph, not a word boundary. A mark spaced
# on both sides is standalone apparatus and only drops, never glues
# two words.
# A figure can separate neighboring labels with a long run of layout
# spaces. Consume the first space once instead of repartitioning the run
# for each possible combination of intervening style tags.
_LAYOUT_GAP = rf"(?:{_APPARATUS})*\s(?:\s|{_APPARATUS})*"
_DETACHED_MARK_AFTER = re.compile(
    rf"(?<={_DIACRITIC_LETTER})(?:{_APPARATUS})*(?:{_DIACRITIC_MARK})+"
    rf"{_LAYOUT_GAP}(?={_DIACRITIC_LETTER})"
)


_DETACHED_MARK_BEFORE = re.compile(
    rf"(?<={_DIACRITIC_LETTER}){_LAYOUT_GAP}"
    rf"(?:{_DIACRITIC_MARK})+(?:{_APPARATUS})*(?={_DIACRITIC_LETTER})"
)


# No mark visible at all: the accented glyph itself is behind a
# placeholder or marker, or a style run simply ends mid-word.
# Apparatus directly between two letters, with no layout space, is
# intra-token in the serialization that produced it. A placeholder
# or marker hides content, so it only joins onto a lowercase
# continuation -- the shape of a word continuing past a hidden
# glyph ("K{v13}arkk"); before a capital it may hide a formula
# between two words. Tags hide nothing and join either way, as
# flattening rich text already judges.
_APPARATUS_SPLIT = re.compile(
    rf"(?<={_DIACRITIC_LETTER})(?:{_APPARATUS})+"
    rf"(?=[a-z\u00e0-\u00f6\u00f8-\u00ff\u03b1-\u03c9\u0430-\u044f])"
    rf"|(?<={_DIACRITIC_LETTER})(?i:{RICH_TAG_PATTERN.pattern})+(?={_DIACRITIC_LETTER})"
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


def comparison_surface(text: str) -> str:
    """The one surface extracted-text comparisons read.

    Diacritics fold to base letters and token fragments split only
    by apparatus or a detached mark rejoin, so a retained name is
    one word however extraction serialized it. Everything else --
    word boundaries, tags around whole words, placeholders between
    words -- is preserved for the checks that read it.
    """
    if text.isascii() and "<" not in text and "{" not in text and "[[" not in text:
        return text
    rejoined = text
    while True:
        folded = _APPARATUS_SPLIT.sub(
            "",
            _DETACHED_MARK_AFTER.sub("", _DETACHED_MARK_BEFORE.sub("", rejoined)),
        )
        if folded == rejoined:
            break
        rejoined = folded
    if rejoined.isascii() or not _DIACRITIC_PRESENT.search(rejoined):
        return rejoined
    decomposed = unicodedata.normalize("NFD", rejoined)
    return _DIACRITIC_MARK_ANYWHERE.sub("", decomposed).translate(_FOLDED_LETTERS)


_QUANTITY_END = re.compile(r"(?<![A-Za-z0-9_])\d+(?:[.,]\d+)*\s?[kKMB]\Z")


def ends_with_quantity(text: str) -> bool:
    """A rendered magnitude suffix ends the quantity even if the next run is prose."""
    return bool(_QUANTITY_END.search(text))


def without_engine_apparatus(text: str) -> str:
    """Remove engine placeholders while preserving styled runs.

    A placeholder the gate strips must not manufacture a word
    boundary the serialization never had: one sitting directly
    between letter fragments, apparatus aside, hid part of that
    token ("K</style>{v13}<style>arkk") and drops without a space,
    so the comparison surface can still rejoin the fragments. Any
    other placeholder -- spaced from its neighbours, beside digits
    or punctuation -- separates values and becomes a space. The
    candidate's own spacing around apparatus is not evidence either
    way; residue judgement is source-backed, and the source
    serialization is where contiguity is typeset fact.
    """

    def intra_token(start: int, end: int) -> bool:
        # Neighbours are read across the whole apparatus sequence:
        # in "K</style>{v13}<style>arkk" every piece sits between
        # the same two fragments, so each drops without a space.
        left = text[:start]
        while True:
            apparatus = re.search(rf"{_APPARATUS}$", left)
            if apparatus is None:
                break
            left = left[: apparatus.start()]
        if not left or not re.search(rf"{_DIACRITIC_LETTER}$", left):
            return False
        if ends_with_quantity(left):
            return False
        right = text[end:]
        while True:
            apparatus = re.match(rf"{_APPARATUS}", right)
            if apparatus is None:
                break
            right = right[apparatus.end() :]
        return bool(right) and bool(
            re.match(r"[a-z\u00e0-\u00f6\u00f8-\u00ff\u03b1-\u03c9\u0430-\u044f]", right)
        )

    pieces: list[str] = []
    cursor = 0
    for match in ENGINE_PLACEHOLDER_PATTERN.finditer(text):
        pieces.append(text[cursor : match.start()])
        pieces.append("" if intra_token(match.start(), match.end()) else " ")
        cursor = match.end()
    pieces.append(text[cursor:])
    return "".join(pieces)


_PERCENT_OF = re.compile(r"百分之\s*([-+−]?\d[\d,]*(?:\.\d+)?)")
_PERMILLE_OF = re.compile(r"千分之\s*([-+−]?\d[\d,]*(?:\.\d+)?)")


def normalize_rate_units(text: str) -> str:
    """Read 59.2 %, 百分之59.2 and 59.2% as the same quantity."""
    # Publisher spacing and a line break in the PDF text layer may detach
    # the unit. Count it with the value on both sides. Do not change the
    # text sent to the model or the spelling rendered in the document.
    text = re.sub(r"(?<=\d)\s+([%‰])", r"\1", text.replace("％", "%"))
    return _PERMILLE_OF.sub(r"\1‰", _PERCENT_OF.sub(r"\1%", text))
