"""Paper-content classification: what a row is, decided once.

This module owns the single answer to three questions about an
extracted row: may it legitimately stay in the source language
(retention evidence), must it be withheld from the model entirely
(preserve), and must it be translated (should_translate). Engine
adaptation (``babeldoc_adapter``), paragraph validation, tracking
inspection, and the worker's final-PDF check all consume this one
classification instead of re-deriving it with local heuristics, so
routing and the coverage gate cannot drift into different answers
for the same row.

Per-row text shapes are only half of the evidence. Bibliography
membership is a document-structure fact -- a contiguous region after
a References heading, ending at the next section heading -- and
``bibliography_region`` derives it from ordered rows: one batch's
rows for routing, the tracking record's rows for the coverage gate,
with ``initial_inside`` carrying the state into a page selection
that starts inside the bibliography (``bibliography_spans`` finds
those spans in the full document before translation). Region
membership is independent retention evidence: a reference fragment
whose text shape no pattern recognizes is still accounted for, and
retained rows fed to the final-PDF check cover the whole region
rather than only the rows a pattern happened to match.

The engine row protocol itself -- reading BabelDOC's paragraph
array out of its prompt, layout labels, split-title fragments,
document-label retention -- also lives here, so output inspection
reads the same rows without importing the engine adapter.
"""

import json
import re
import secrets
import threading
import unicodedata
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from scisvc.protection import protect
from scisvc.text_shape import (
    CODE_PATTERN,
    COMMON_HEADINGS,
    FUNCTION_WORDS,
    HEADING_WORDS,
    MARKER_PATTERN,
    RESIDUAL_ENGLISH_WORDS,
    is_uppercase_heading,
    strip_urls,
)

TITLE_LABELS = {"title"}
KEYWORD_LIST_LABEL = "keyword_list"
_ENGINE_PLACEHOLDER = re.compile(r"\{[vf]\d+\}", re.IGNORECASE)
_CITED_METHOD_TABLE_LABEL = re.compile(
    r"\+\s*(?:"
    r"[A-Z][a-z0-9]+(?:[A-Z][A-Za-z0-9]*|[-+][A-Za-z0-9]+)+"
    r"|[A-Z]{2,}[A-Za-z0-9]*(?:[-+][A-Za-z0-9]+)*"
    r"|[A-Z][A-Z0-9]{1,}"
    r")\s*\(\s*[A-Z][A-Za-z'’.-]*"
    r"(?:\s+(?:et\s+al\.?|and\s+[A-Z][A-Za-z'’.-]*))?"
    r",\s*(?:19|20)\d{2}[a-z]?\s*\)\s*"
)
_HYPHENATED_ACRONYM_LABEL = re.compile(r"[A-Z][A-Z0-9]*(?:-[A-Z][A-Z0-9]*){1,3}")
_PROCEEDINGS_MASTHEAD = re.compile(
    r"^Proceedings of the\s*(?:\d{1,3}(?:st|nd|rd|th)?\s+)?"
    r"(?:[\w&'’.-]+\s+){0,10}(?:Annual\s+Meeting|Conference|Workshop|Symposium)\b"
    r"(?=.*\bvolume\s+\d+\b)"
    r"(?=.*\bpages?\s+\d+\s*[–-]\s*\d+\b)"
    r"(?=.*\b(?:19|20)\d{2}\b)"
    r".*$",
    re.IGNORECASE | re.DOTALL,
)


def _hyphen_attested(vocabulary, left: str, right: str) -> bool:
    """Whether a break hyphen is a compound's own, by document proof.

    The left side may itself be a hyphenated chain broken at its
    last hyphen ("state-of-the-art- based"): any suffix of the
    chain joined to the right word attesting intact ("art-based",
    "the-art-based", the full chain) proves this hyphen belongs to
    a compound rather than to the layout.
    """
    if vocabulary is None:
        return False
    parts = left.split("-")
    return any(
        vocabulary.attests_hyphenated("-".join(parts[index:]) + f"-{right}")
        for index in range(len(parts))
    )


_PLAIN_WORD = re.compile(r"[a-z]+|[A-Z][a-z]+")
_BREAK_LEFT = r"[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)*"


def _break_hyphen(vocabulary, left: str, right: str) -> str:
    """Whether a layout break's hyphen belongs to the word: "-" or "".

    The one evidence rule for every break shape -- inside a row and
    at a slice seam alike. The document's own writing decides first:
    a compound attested hyphenated intact ("pre-training",
    "Fei-Fei", "ResNet-50") keeps its hyphen, and a word attested
    joined intact ("ConVIRT", hyphenated by the layout at its case
    boundary as "Con- VIRT") drops it. Unattested, only a plain
    word split into a lowercase fragment ("ev- idence",
    "Promo- tion") is a syllable split whose hyphen is layout;
    every other shape -- a capital or digit continuation
    ("HIDDEN- BENCH", "COVID- 19"), an identifier-shaped left side
    ("BERT- based"), a hyphenated chain broken at its last hyphen
    ("state-of-the-art- based") -- reads as a compound broken at
    its own hyphen, so the hyphen stays and only the break
    whitespace goes. Either way no break space survives.
    """
    if _hyphen_attested(vocabulary, left, right):
        return "-"
    if vocabulary is not None and vocabulary.attests_joined(left + right):
        return ""
    if right[0].islower() and "-" not in left and _PLAIN_WORD.fullmatch(left):
        return ""
    return "-"


def rejoin_line_break_hyphens(text: str, vocabulary=None) -> str:
    """Rejoin words split at line breaks by PDF extraction.

    "Promo- tion", "Salakhut- dinov", "Technical re- port": the
    hyphen-space is layout apparatus, and the lowercase fragment it
    leaves ("tion") otherwise reads as prose content -- on a real
    first page that single fragment disqualified a multi-affiliation
    footnote from retention and failed the whole task's coverage.
    The same break splits names and identifiers at their own
    boundaries ("Con- VIRT", "Fei- Fei", "ResNet- 50"); _break_hyphen
    decides each from the document's own writing, so no shape
    keeps the break space.

    The same rejoined form is what the model receives: asking the
    model to rejoin in the prompt still left a real "ev" fragment in
    a finished translation, so the split is undone deterministically
    before protection instead. Style tags may sit inside the break
    ("ev-</style> idence"); they are layout, preserved in place
    while the hyphen (when it is layout) and the break whitespace go.
    """

    def rejoin(match: re.Match) -> str:
        left, first_tags, second_tags, right = match.groups()
        hyphen = _break_hyphen(vocabulary, left, right)
        return f"{left}{hyphen}{first_tags}{second_tags}{right}"

    return re.sub(
        rf"({_BREAK_LEFT})[-\u00ad]((?:<[^>]*>)*)\s+"
        r"((?:<[^>]*>)*)([A-Za-z0-9]+)",
        rejoin,
        text,
    )


_SEAM_LEFT = re.compile(rf"({_BREAK_LEFT})[-\u00ad]((?:<[^>]*>)*)$")
_SEAM_RIGHT = re.compile(r"((?:<[^>]*>)*)([A-Za-z0-9]+)")
_TAG_NAME = re.compile(r"<(/?)([A-Za-z][\w:-]*)\b[^>]*>")


def _seam_tags_fold(first_tags: str, second_tags: str) -> bool:
    """Whether seam tags are one style run closed and reopened.

    A slice ending "</style>" whose continuation opens "<style ...>"
    is the same run interrupted by the layout break, not two runs:
    folding the pair out of the joined word leaves the outer run
    continuous and balanced. Any other tag shape stays in place.
    """
    first = _TAG_NAME.findall(first_tags)
    second = _TAG_NAME.findall(second_tags)
    return (
        len(first) == 1
        and len(second) == 1
        and first[0][0] == "/"
        and second[0][0] == ""
        and first[0][1].casefold() == second[0][1].casefold()
    )


def join_continuation_slices(
    first: str, second: str, separator: str, vocabulary=None
) -> str:
    """Join two layout slices of one paragraph at their seam.

    The seam is the same line break rejoin_line_break_hyphens undoes
    inside a row, one level up: a column or page break hyphenates a
    word across slices ("more of-" / "ten than not", "compro-" /
    "mises"), and joining the slices verbatim hands the model the
    layout hyphen inside the word -- with each slice's seam style
    tags markerised separately, the marker lands inside the word
    too ("super-<marker><marker>vision"). The slices therefore join
    as raw source first, the seam word is restored under the same
    evidence rule as a line break (_break_hyphen: the document's
    own hyphenated or joined writing decides, as CLIP attests
    "pre-training" and "ConVIRT"), a close-and-reopen style pair
    at the seam folds away, and only then is the joined paragraph
    protected once. Non-hyphen seams join with the caller's
    separator unchanged.
    """
    first = first.rstrip()
    second = second.lstrip()
    left = _SEAM_LEFT.search(first)
    right = _SEAM_RIGHT.match(second)
    if separator or left is None or right is None:
        return first + separator + second
    left_word, first_tags = left.groups()
    second_tags, right_word = right.groups()
    hyphen = _break_hyphen(vocabulary, left_word, right_word)
    tags = "" if _seam_tags_fold(first_tags, second_tags) else first_tags + second_tags
    return (
        first[: left.start()]
        + left_word
        + hyphen
        + tags
        + right_word
        + second[right.end() :]
    )


_GLUED_TOKEN = re.compile(r"[A-Za-z]{5,}")
_GLUED_SUFFIXES = (
    "ingly",
    "ing",
    "ed",
    "es",
    "s",
    "er",
    "ers",
    "ly",
    "tion",
    "ness",
    "ment",
    "ity",
    "ies",
)
# Layout apparatus inside a row: style tags, engine placeholders, and
# protection markers are never split or spaced by glue repair.
_ROW_APPARATUS = re.compile(r"<[^>]*>|\{[vf]\d+\}|⟪SVC[0-9a-z]+-\d{4}⟫")


class DocumentVocabulary:
    """The source document's own words, as glue-repair evidence.

    BabelDOC's paragraph builder sometimes joins visual lines without
    the space between them, so a whole cluster reaches the model
    glued: "Inaddition tostudyingthe average performance ofzero-shot
    CLIP" (CLIP p9, every line join in the paragraph). The PDF text
    layer itself carries the spaces, so the document is the evidence
    for restoring them -- the same proof pattern as the
    placeholder-absorbed comma. A token is split only when it is not
    itself a document word (nor a regular inflection of one), exactly
    one segmentation into document words has its spaced phrase
    actually occurring in the document text, and every part is a
    document word. Anything unproven stays glued: a legitimate
    compound the document uses once ("inside", "readable") is a
    document word and kept, and one the document never uses has no
    spaced phrase to prove a split. Retained rows never pass through
    here, so their byte-identical return is untouched.

    The same lost word boundary glues prose onto engine
    placeholders ("tricks{v4}and", "{v1}We used values"): the
    placeholder hides a citation or formula that stood between
    words, so a letter directly against it is a dropped space,
    restored deterministically. Style tags are not spaced this
    way -- a tag boundary can sit inside a number ("2<style>.</
    style>0"), where the protection layer, not spacing, owns the
    repair.
    """

    def __init__(self, spaced_text: str = "", words: frozenset[str] = frozenset()):
        self._spaced_text = spaced_text
        self._words = words
        self._cache: dict[str, str] = {}

    @classmethod
    def from_document_text(cls, raw_text: str) -> "DocumentVocabulary":
        # Line-break hyphenation is layout: rejoin before reading
        # words, or "percep- tion" hides "perception" from the
        # vocabulary and the intact word looks splittable.
        text = re.sub(r"([A-Za-z])-\s*\n\s*([a-z])", r"\1\2", raw_text)
        spaced = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text)).lower()
        spaced = re.sub(r"[\u2010\u2011]", "-", spaced)
        # Single letters the document writes as words ("a", "I")
        # are vocabulary too: a glued cluster containing one
        # ("Inallbutafewcases") could never segment while every
        # part had to be two letters, so it reached the model
        # whole. The spaced-phrase proof still guards the split.
        words = frozenset(re.findall(r"[a-z]{2,}|\b[a-z]\b", spaced))
        return cls(spaced, words)

    def attests_hyphenated(self, compound: str) -> bool:
        """Whether the document writes this compound hyphenated intact.

        The proof a layout hyphen is the compound's own: the
        hyphenated form occurs as a whole word in the document
        text. A hyphenated line break cannot attest itself --
        from_document_text rejoins those before reading -- so only
        intact occurrences count.
        """
        if not self._spaced_text:
            return False
        return (
            re.search(rf"\b{re.escape(compound.lower())}\b", self._spaced_text)
            is not None
        )

    def attests_joined(self, word: str) -> bool:
        """Whether the document writes this word joined, no hyphen.

        The mirror proof: a name hyphenated by the layout at its
        case boundary ("Con- VIRT") is restored joined when the
        document writes "ConVIRT" intact elsewhere. Consulted only
        after attests_hyphenated fails, so a compound the document
        writes both ways keeps its hyphen; and a capital or digit
        continuation cannot attest itself, because from_document_text
        rejoins only lowercase breaks before reading.
        """
        if not self._spaced_text:
            return False
        return (
            re.search(rf"\b{re.escape(word.lower())}\b", self._spaced_text)
            is not None
        )

    def restore_glued_spaces(self, text: str) -> str:
        pieces: list[str] = []
        cursor = 0
        for apparatus in _ROW_APPARATUS.finditer(text):
            pieces.append(self._restore_segment(text[cursor : apparatus.start()]))
            pieces.append(apparatus.group(0))
            cursor = apparatus.end()
        pieces.append(self._restore_segment(text[cursor:]))
        restored = "".join(pieces)
        # A letter welded to an engine placeholder is the same
        # dropped word boundary (see the class docstring); the
        # placeholder's value stood between words in the source.
        restored = re.sub(r"(?<=[A-Za-z])(\{[vf]\d+\})", r" \1", restored)
        restored = re.sub(r"(\{[vf]\d+\})(?=[A-Za-z])", r"\1 ", restored)
        # A style run welded to a following capital is the same
        # boundary one layer down: the section number or footnote
        # marker's run ends where the next word begins
        # ("<style>3.1</style>Encoder:", "Vaswani<style>*</style>
        # Google"). A lowercase continuation can be a word split
        # by the style boundary itself ("super</style>vision")
        # and stays welded.
        return re.sub(
            r"(</(?:style|b|i|u|em|strong|span|a|sup|sub)\d*\s*>)(?=[A-Z])",
            r"\1 ",
            restored,
        )

    def _restore_segment(self, segment: str) -> str:
        return _GLUED_TOKEN.sub(lambda match: self._restore_token(match.group(0)), segment)

    def _is_document_word(self, lowered: str) -> bool:
        if lowered in self._words:
            return True
        for suffix in _GLUED_SUFFIXES:
            if lowered.endswith(suffix) and len(lowered) - len(suffix) >= 3:
                stem = lowered[: -len(suffix)]
                if (
                    stem in self._words
                    or stem + "e" in self._words
                    or (suffix == "ies" and stem + "y" in self._words)
                ):
                    return True
        return False

    def _restore_token(self, token: str) -> str:
        cached = self._cache.get(token)
        if cached is not None:
            return cached
        restored = self._split_token(token)
        self._cache[token] = restored
        return restored

    def _split_token(self, token: str) -> str:
        if len(token) > 40 or self._is_document_word(token.lower()):
            return token
        proven: list[tuple[str, ...]] = []

        def walk(start: int, parts: tuple[str, ...]) -> None:
            if len(proven) > 1:
                return
            if start == len(token):
                if len(parts) >= 2:
                    phrase = " ".join(part.lower() for part in parts)
                    if re.search(rf"\b{re.escape(phrase)}\b", self._spaced_text):
                        proven.append(parts)
                return
            for end in range(start + 1, len(token) + 1):
                part = token[start:end]
                if part.lower() not in self._words:
                    continue
                # A proven phrase contains every prefix phrase, so
                # a partial segmentation whose spaced form never
                # occurs cannot complete; pruning on it keeps
                # single-letter parts from exploding the search.
                if parts and (
                    " ".join(p.lower() for p in (*parts, part))
                    not in self._spaced_text
                ):
                    continue
                walk(end, (*parts, part))

        walk(0, ())
        if len(proven) != 1:
            return token
        return " ".join(proven[0])


def plain_text(text: str) -> str:
    """Row text with engine markup removed, whitespace collapsed.

    Style tags, formula placeholders, and protection markers are
    layout apparatus, not content; every classifier below reads the
    same plain form so a row cannot be a reference in one check and
    prose in another because the two stripped markup differently.
    """
    # A marker inside a word ("Schl⟪SVC…⟫uter", where the hidden
    # fragment is an accented letter) split one name into two
    # tokens; rejoin letter-flanked markers before stripping the
    # rest, which hide whole values and keep their word boundary.
    # Markers stack when style and formula placeholders coincide
    # ("D⟪SVC…⟫⟪SVC…⟫epartement"), so a whole run rejoins.
    plain = re.sub(
        r"(?<=[^\W\d_])(?:⟪SVC[0-9a-z]+-\d{4}⟫)+(?=[a-zà-ÿ])",
        "",
        text,
    )
    plain = MARKER_PATTERN.sub(" ", plain)
    plain = re.sub(r"<[^>]*>", " ", plain)
    plain = _ENGINE_PLACEHOLDER.sub(" ", plain)
    return rejoin_line_break_hyphens(re.sub(r"\s+", " ", plain).strip())


def _seam_span_matches(
    key: str, text: str, max_gap: int
) -> dict[int, tuple[int, int]]:
    """Occurrences of ``key`` in ``text`` modulo one short gap.

    A callback row merged across a page boundary carries no page
    furniture, but the extracted region text it is proved against
    has the page number (and any running head) spliced between
    the two halves, so the joined key is never a contiguous span
    and the proof failed open -- on a real paper the last entry
    of one page joined to the first of the next reached the
    model, which glued a space inside its arXiv identifier and
    failed the whole paper at the coverage gate. The seam form
    keeps the proof at full coverage: every character of the key
    must occur in ``text``, in order, contiguous except for one
    skipped run of at most ``max_gap`` characters (the
    furniture). Partial coverage, a prose continuation, or two
    fragments stitched across a whole skipped entry therefore
    still do not match. Returns {start: (split, gap)}; exact
    occurrences are not seam matches and are counted by callers
    separately. An anchor occurring implausibly often (a
    repetitive key) proves nothing and returns no matches.
    """
    if not key or len(key) > len(text):
        return {}
    anchor = min(24, len(key) // 2)
    if anchor < 4:
        return {}
    matches: dict[int, tuple[int, int]] = {}

    def walk(needle: str, haystack: str) -> list[tuple[int, int, int]]:
        # (start, split, gap) in needle/haystack coordinates. The
        # prefix anchor is intact unless the seam falls inside it;
        # callers also walk the reversed strings, whose prefix
        # anchor is the key's suffix, and at least one of the two
        # anchors is seam-free because anchor <= len(key) / 2.
        found: list[tuple[int, int, int]] = []
        occurrences = 0
        start = haystack.find(needle[:anchor])
        while start >= 0:
            occurrences += 1
            if occurrences > 512:
                return []
            split = anchor
            while (
                split < len(needle)
                and start + split < len(haystack)
                and haystack[start + split] == needle[split]
            ):
                split += 1
            if split < len(needle):
                rest = needle[split:]
                for gap in range(1, max_gap + 1):
                    if haystack[start + split + gap : start + split + gap + len(rest)] == rest:
                        found.append((start, split, gap))
                        break
            start = haystack.find(needle[:anchor], start + 1)
        return found

    for start, split, gap in walk(key, text):
        matches.setdefault(start, (split, gap))
    for reversed_start, reversed_split, gap in walk(key[::-1], text[::-1]):
        start = len(text) - (reversed_start + len(key) + gap)
        matches.setdefault(start, (len(key) - reversed_split, gap))
    return matches


class BibliographyProvenance:
    """Which callback rows the full document proves are references.

    Callback rows carry no page/line coordinates, and BabelDOC
    merges and splits extracted lines freely: a 457-character
    author-list row spanning four extracted lines matched no
    single line, reached the model, and its empty reply failed a
    whole real paper at the coverage gate. Provenance is therefore
    two-tier: an exact extracted line, or -- for rows long enough
    to be unique -- a contiguous span of the bibliography region
    text, modulo the one page-furniture seam a cross-page merge
    splices into that text (see _seam_span_matches). Either way,
    any occurrence outside a bibliography vetoes retention:
    content that also appears in the body cannot prove which
    copy a callback row is, and fails open to translation.
    """

    # Alphanumeric characters of page furniture (page number,
    # running head) the seam proof may skip between the halves
    # of a cross-page row. Well below a skipped entry's length,
    # so stitching non-adjacent entries still fails.
    _SEAM_GAP_MAXIMUM = 64

    # Alphanumeric characters (the key form). The proof is
    # uniqueness, not length for its own sake: a contiguous span
    # occurring in the bibliography and nowhere outside it can
    # only be that reference content, unless body extraction
    # missed the same text entirely. That miss is real for short
    # generic rows (a table header "Model", 5 characters, whose
    # extracted body copy disagreed), so the floor stays well
    # above generic-label scale; but venue and title slices of
    # 25-44 characters ("Advances in Neural Information
    # Processing Systems", "Efficient neural audio synthesis")
    # are already unique content, and at 48 they reached the
    # model and rendered half-translated inside retained entries
    # on a real paper.
    _SPAN_MINIMUM = 24

    def __init__(
        self,
        lines: frozenset[str],
        region_text: str,
        outside_text: tuple[str, ...],
    ) -> None:
        self._lines = lines
        self._region_text = region_text
        self._outside_text = outside_text

    def __bool__(self) -> bool:
        return bool(self._lines or self._region_text)

    def __contains__(self, key: str) -> bool:
        if not key:
            return False
        if key in self._lines:
            return True
        if len(key) < self._SPAN_MINIMUM:
            return False
        if any(key in page_text for page_text in self._outside_text):
            return False
        if key in self._region_text:
            return True
        # Cross-page merge: the whole key must still cover region
        # text in order, skipping only the page furniture at the
        # seam. Each half long enough to be unique carries the
        # same outside veto as a whole-row span -- a body page
        # quoting either entry makes the copy ambiguous and
        # fails open, exactly as for a single entry.
        for split, _gap in _seam_span_matches(
            key, self._region_text, self._SEAM_GAP_MAXIMUM
        ).values():
            halves = (key[:split], key[split:])
            if not any(
                len(half) >= self._SPAN_MINIMUM
                and any(half in page_text for page_text in self._outside_text)
                for half in halves
            ):
                return True
        return False

    def proves_reference_row(self, source: str) -> bool:
        """Span proof for a row whose protected spans hide text.

        Protection replaces venue names, years, and identifiers
        with markers before routing, so the row key has gaps
        where the region text has words and the whole-row span
        proof can never match -- on a two-column CVPR paper
        nearly every merged reference row reached the model this
        way and rendered half-translated. The marker-free
        segments are still contiguous region text (modulo a page
        seam inside a segment). Every segment long enough to be
        unique must prove, and at least one must: a single proven
        segment beside a long unproven one is a reference entry
        joined to prose, not a reference row, and retaining it
        would leave that prose untranslated. Short segments
        between markers ("pages 863871") carry no uniqueness
        either way. A body paragraph quoting that much reference
        text carries the segment outside the region too, so the
        veto still fails it open to translation.
        """
        if bibliography_row_key(source) in self:
            return True
        segments = MARKER_PATTERN.split(source)
        segments = [
            piece
            for segment in segments
            for piece in _ENGINE_PLACEHOLDER.split(segment)
        ]
        long_keys = [
            key
            for key in (bibliography_row_key(segment) for segment in segments)
            if len(key) >= self._SPAN_MINIMUM
        ]
        return bool(long_keys) and all(key in self for key in long_keys)

    # A fallback_line fragment is a mid-word slice of one typeset
    # line ("actoo" out of "Factool:", "u, et a" out of "Liu, et
    # al."): the engine splits some reference lines into a main row
    # plus such fragments, and translating a fragment on its own
    # renders Chinese characters interleaved inside the retained
    # English entry. A fragment cannot carry the span proof, but
    # a slice that occurs in the bibliography region and
    # nowhere outside it is still proven reference content -- the
    # same outside veto, at fragment scale. Three alphanumeric
    # characters is the floor: shorter slices occur everywhere and
    # the veto already rejects them, but they also prove nothing
    # when the body extraction happens to miss them.
    _FRAGMENT_MINIMUM = 3

    def proves_reference_fragment(self, key: str) -> bool:
        return (
            len(key) >= self._FRAGMENT_MINIMUM
            and key in self._region_text
            and not any(key in page_text for page_text in self._outside_text)
        )

    def occurs_in_region(self, key: str) -> bool:
        return len(key) >= self._FRAGMENT_MINIMUM and key in self._region_text

    def proves_body_row(self, key: str) -> bool:
        # The mirror image, for batch voting: a row long enough to
        # be unique that occurs outside the bibliography and not
        # inside it proves its batch is body content, so reference
        # fragments must not retain their neighbours there. The
        # outside text is per page, so a body paragraph merged
        # across a page boundary is a span of no single page; the
        # seam form over the pages joined in order (the gap is
        # the trailing/leading page furniture) is its mirror.
        if len(key) < 12 or key in self._region_text:
            return False
        if any(key in page_text for page_text in self._outside_text):
            return True
        if len(key) < self._SPAN_MINIMUM:
            return False
        joined = getattr(self, "_outside_joined", None)
        if joined is None:
            joined = self._outside_joined = "".join(self._outside_text)
        return bool(
            _seam_span_matches(key, joined, self._SEAM_GAP_MAXIMUM)
        )


def bibliography_row_key(text: str) -> str:
    # The alphanumeric sequence only. The same reference row extracted
    # by PyMuPDF (provenance side) and merged by BabelDOC (callback
    # side) disagrees on spacing and punctuation -- "M.Suzgun" vs
    # "M. Suzgun", "urlhttps" vs "url https", "paper files" vs
    # "paper-files", a trailing period present on one side only --
    # and exact-span matching on the punctuated form missed most
    # long reference rows of a real paper. Letters and digits are
    # what both extractions agree on; the outside-bibliography veto
    # uses the same key, so content that also appears in the body
    # still fails open to translation. NFKC first: PyMuPDF keeps
    # typeset ligatures as single codepoints ("ﬂow-based",
    # "Efﬁcient") while the callback row carries the expanded
    # letters, and without expansion neither the span proof nor
    # the fragment proof matched those reference slices at all.
    normalized = unicodedata.normalize("NFKC", plain_text(text))
    return "".join(
        character for character in normalized.casefold() if character.isalnum()
    )



def is_sentence_shaped_row(text: str) -> bool:
    """Prose-sentence shape: the safety bound on figure retention.

    Figure interiors hold labels -- titles, legends, axis names --
    not sentences. A long row carrying function words reads as
    prose wherever it sits: an annotation paragraph inside a
    figure, or body text a misdetected figure box swallowed.
    Such rows translate even when geometry places them inside a
    figure, so a detector error cannot silently retain a passage.
    The bound only ever fails open to translation; attribution
    itself comes from layout geometry, never from this shape.
    """
    words = re.findall(r"[A-Za-z]+", plain_text(text))
    if len(words) < 8:
        return False
    function_words = sum(word.casefold() in FUNCTION_WORDS for word in words)
    return function_words >= 2


_PANEL_CAPTION = re.compile(
    r"^\s*(?:\([A-Za-z0-9]{1,3}\)|[A-Za-z0-9]{1,3}\))\s+(.+)$"
)


def is_panel_caption_row(text: str) -> bool:
    """An enumerated panel heading: caption prose inside a figure.

    "(1) Contrastive pre-training", "(a) Training loss" name a
    panel the way the figure caption names the figure, so they
    translate with the caption. Whether the layout detector also
    draws a caption box over one panel heading is detector
    variance (CLIP Figure 1: a low-confidence caption box over
    "(1)" only, "(2)"/"(3)" left as figure interior); routing
    must not depend on it, so the enumeration shape -- not the
    box -- decides, for every panel alike. A marker with fewer
    than two prose words ("(a) Accuracy", "(1) x + y") is a label
    or notation and stays figure text.
    """
    match = _PANEL_CAPTION.match(plain_text(text))
    if not match:
        return False
    return len(re.findall(r"[A-Za-z]{2,}", match.group(1))) >= 2


class FigureTextProvenance:
    """Which callback rows layout geometry proves are figure text.

    The layout detector finds figure boxes, but the engine extracts
    horizontal figure-interior lines (titles, legends, axis labels)
    as ownerless fallback rows while rotated axis labels and tick
    numbers never become rows at all. Sending the extracted lines
    to the model half-translates the figure: each legend line is
    translated alone, inconsistently, and re-rendered at an
    estimated size that overprints its neighbours, while the
    unextracted axis stays English. Figure text therefore stays
    in the source language whole -- the caption and enumerated
    panel headings, which carry the figure's meaning, translate
    as ordinary prose -- and
    this registry is the attribution evidence for that policy.

    The worker seeds it with the full document's line inventory,
    per page, before translation; the layout model registers, per
    page, the source lines whose centre falls inside a detected
    figure box and inside no text box. Layout for a part completes
    before that part's translation callbacks (verified against the
    engine), and the seeded inventory covers pages layout has not
    reached yet. Registration resolves the absolute source page by
    matching the layout page's line inventory against the seeded
    one, never by the engine's page number: the engine splits a
    long paper into part PDFs whose pages renumber from zero, so
    a later part's page 1 registered over the first part's page 1
    and the coverage gate then judged the first part's figure
    labels against another part's lines (CLIP, 48 pages: the
    Figure 1 "Encoder" labels routed as figure text, then failed
    the gate after parts 2 and 3 overwrote their registration).

    Proof is page-scoped when the row's page is known: a row is
    proven figure text when every occurrence of its text on that
    page is a registered figure line. Figure labels are exactly
    the strings a paper repeats everywhere -- dataset and method
    names occur in the body, tables, and appendix of a real paper
    (CLIP: "HatefulMemes" ten whole-line occurrences, one of them
    the figure label), so the earlier document-scoped occurrence
    proof failed for nearly every real label and left retention
    to the model's per-row whim: one label translated and
    overprinted its neighbours while its 27 siblings stayed
    English. A same-page body copy still vetoes, because a text
    box claims it and it never registers, so the page counts
    disagree; other pages' copies no longer contaminate. When
    the page is unknown the document-scoped proof remains as the
    conservative fallback. Either way the evidence is detector
    geometry, never a text-shape classification, so routing and
    the coverage gate do not certify each other.
    """

    # Alphanumeric characters for the span proof: protection hides
    # parts of a row behind markers ("MNIST" in a figure title), so
    # the whole-row key cannot match the source line, but a visible
    # segment long enough to be unique, occurring exactly as often
    # inside figures as in scope, proves the same way.
    _SPAN_MINIMUM = 16
    # Shorter exact lines ("0", "(a)") are labels classification
    # already retains; the registry only needs to prove rows that
    # would otherwise be sent as prose.
    _LINE_MINIMUM = 3

    def __init__(
        self,
        document_line_keys: Sequence[str] = (),
        document_text: str = "",
        document_page_line_keys: Sequence[Sequence[str]] = (),
    ) -> None:
        # Per-page inventory is the seeded form; the flat inventory
        # remains for callers without page structure, where proof
        # falls back to document scope.
        self._document_page_line_keys: list[list[str]] = [
            [key for key in page_keys if key]
            for page_keys in document_page_line_keys
        ]
        if self._document_page_line_keys:
            document_line_keys = [
                key
                for page_keys in self._document_page_line_keys
                for key in page_keys
            ]
            document_text = "\n".join(document_line_keys)
        self._document_line_counts = Counter(
            key for key in document_line_keys if key
        )
        self._document_text = document_text
        self._document_page_line_counts = [
            Counter(page_keys) for page_keys in self._document_page_line_keys
        ]
        self._key_pages: dict[str, set[int]] = {}
        for page_number, page_keys in enumerate(self._document_page_line_keys):
            for key in set(page_keys):
                if len(key) >= self._LINE_MINIMUM:
                    self._key_pages.setdefault(key, set()).add(page_number)
        self._figure_line_counts: Counter[str] = Counter()
        self._figure_text = ""
        self._lines_by_page: dict[int, list[str]] = {}
        self._lock = threading.Lock()

    def __bool__(self) -> bool:
        with self._lock:
            return bool(self._figure_line_counts)

    @property
    def registered_rows(self) -> int:
        with self._lock:
            return sum(self._figure_line_counts.values())

    def register_page(self, page_number: int, lines: Sequence[str]) -> None:
        """Record one page's figure-interior source lines.

        Registration replaces the page's previous record: layout
        may run over a page more than once (parts, retries), and
        counting the same lines twice would break the occurrence
        equality the proof rests on.
        """
        with self._lock:
            for line in self._lines_by_page.pop(page_number, []):
                key = bibliography_row_key(line)
                if key:
                    self._figure_line_counts[key] -= 1
                    if self._figure_line_counts[key] <= 0:
                        del self._figure_line_counts[key]
            kept = [line for line in lines if bibliography_row_key(line)]
            if kept:
                self._lines_by_page[page_number] = kept
                for line in kept:
                    self._figure_line_counts[bibliography_row_key(line)] += 1
            self._figure_text = "\n".join(
                bibliography_row_key(line)
                for page in sorted(self._lines_by_page)
                for line in self._lines_by_page[page]
            )

    def register_layout_page(
        self,
        page_number: int,
        page_line_keys: Sequence[str],
        lines: Sequence[str],
    ) -> tuple[int, ...]:
        """Register one layout page under its absolute source page.

        ``page_number`` is the engine's number for the page inside
        the document it was handed, which for a split part is
        part-relative; ``page_line_keys`` is that page's full
        source-line inventory, matched against the seeded
        full-document inventory to recover the absolute page.
        Exact inventory matches register (several, when pages are
        textually identical -- the same lines are figure lines on
        each); otherwise a unique page sharing at least 85% of
        the line multiset registers, tolerating extraction drift
        between the seeded document and the engine's part copy.
        No confident match registers nothing: a missing
        registration fails open to translation, while registering
        under a wrong page would both unprove that page's labels
        at the gate and exempt another page's text. Without a
        seeded inventory there is nothing to match against and
        the engine's number is the only identity available.
        """
        if not self._document_page_line_counts:
            if page_number < 0:
                return ()
            self.register_page(page_number, lines)
            return (page_number,)
        target = Counter(key for key in page_line_keys if key)
        if not target:
            return ()
        exact = [
            page
            for page, counts in enumerate(self._document_page_line_counts)
            if counts == target
        ]
        if not exact:
            target_total = sum(target.values())
            scored = sorted(
                (
                    sum((target & counts).values())
                    / max(target_total, sum(counts.values())),
                    page,
                )
                for page, counts in enumerate(self._document_page_line_counts)
                if counts
            )
            if (
                not scored
                or scored[-1][0] < 0.85
                or (len(scored) > 1 and scored[-2][0] == scored[-1][0])
            ):
                return ()
            exact = [scored[-1][1]]
        for page in exact:
            self.register_page(page, lines)
        return tuple(exact)

    def retained_lines_by_page(self) -> dict[int, list[str]]:
        """Registered lines by zero-based source page.

        Includes lines the engine never extracts (rotated axis
        labels, ticks): the final-PDF unchanged-English check
        exempts them on the same geometry evidence.
        """
        with self._lock:
            return {page: list(lines) for page, lines in self._lines_by_page.items()}

    def identify_pages(self, row_texts: Sequence[str]) -> frozenset[int]:
        """Candidate pages a callback batch belongs to.

        Engine rows carry no page identity, but a batch is a
        reading-order run of one page's paragraphs. Rows whose key
        is a whole source line somewhere vote for the pages that
        line occurs on; the candidates are the intersection, and
        at least two rows must vote. Slice rows vote for nothing
        and a batch spanning pages intersects to nothing. The set
        is often a singleton, but repeated figure label sets
        (CLIP's dataset labels recur on eight pages) leave several
        candidates: proof then requires the row to prove on every
        candidate, so whichever page the batch is really on, the
        row is figure text there -- and the coverage gate, which
        knows the true page, reaches the same verdict. Candidates
        are first narrowed to the pages where the most voting rows
        are registered figure lines: the batch arrived as
        ownerless fallback rows, which a page where those lines
        are claimed by text or table boxes does not explain, while
        a figure interior does. An empty set means unidentified;
        proof falls back to document scope, failing open exactly
        as before page scope existed.
        """
        candidates: set[int] | None = None
        matched_keys: list[str] = []
        seen: set[str] = set()
        for text in row_texts:
            key = bibliography_row_key(text)
            if key in seen or len(key) < self._LINE_MINIMUM:
                continue
            seen.add(key)
            pages = self._key_pages.get(key)
            if not pages:
                continue
            matched_keys.append(key)
            candidates = set(pages) if candidates is None else candidates & pages
            if not candidates:
                return frozenset()
        if len(matched_keys) < 2 or not candidates:
            return frozenset()
        if len(candidates) > 1:
            with self._lock:
                registered = {
                    page: {
                        bibliography_row_key(line)
                        for line in self._lines_by_page.get(page, [])
                    }
                    for page in candidates
                }
            scores = {
                page: sum(key in registered[page] for key in matched_keys)
                for page in candidates
            }
            best = max(scores.values())
            if best:
                candidates = {page for page in candidates if scores[page] == best}
        return frozenset(candidates)

    @staticmethod
    def _occurrence_starts(key: str, text: str) -> set[int]:
        # Exact occurrences plus seam occurrences: a row merging
        # two figure lines is contiguous in neither text -- both
        # join lines with separators, and the document text may
        # splice non-figure lines between the pair -- the same
        # page/line seam the bibliography proof tolerates. The
        # counts must still agree over the union, so an exact
        # body copy beside a seam figure copy vetoes as before.
        starts = set(_seam_span_matches(key, text, 64))
        start = text.find(key)
        while start >= 0:
            starts.add(start)
            start = text.find(key, start + 1)
        return starts

    def _proves_key(self, key: str) -> bool:
        # Caller holds the lock. Document scope: the fallback when
        # the row's page is unknown.
        figure_lines = self._figure_line_counts.get(key, 0)
        if figure_lines and figure_lines == self._document_line_counts.get(key, 0):
            return True
        if len(key) < self._SPAN_MINIMUM:
            return False
        figure_occurrences = len(self._occurrence_starts(key, self._figure_text))
        return bool(figure_occurrences) and figure_occurrences == len(
            self._occurrence_starts(key, self._document_text)
        )

    def _proves_key_on_page(self, key: str, page_number: int) -> bool:
        # Caller holds the lock.
        if not 0 <= page_number < len(self._document_page_line_counts):
            return False
        document_counts = self._document_page_line_counts[page_number]
        figure_lines = self._lines_by_page.get(page_number, [])
        figure_counts = Counter(bibliography_row_key(line) for line in figure_lines)
        if figure_counts.get(key) and figure_counts[key] == document_counts.get(key):
            return True
        # A whole-line copy on this page that no figure box claimed
        # is a body copy: it vetoes every weaker form below, so a
        # same-page body heading sharing a figure label's text
        # still translates.
        if document_counts.get(key, 0) != figure_counts.get(key, 0):
            return False
        if len(key) >= self._SPAN_MINIMUM:
            figure_text = "\n".join(bibliography_row_key(line) for line in figure_lines)
            page_text = "\n".join(self._document_page_line_keys[page_number])
            figure_occurrences = len(self._occurrence_starts(key, figure_text))
            if figure_occurrences and figure_occurrences == len(
                self._occurrence_starts(key, page_text)
            ):
                return True
        # The engine merges and splits figure lines the source
        # extraction keeps apart or together: DDPM's column labels
        # arrive as "Source Rec.", the head of the registered line
        # "Source Rec. λ=0.1 … λ=0.9", while a merged row joins
        # whole registered lines. Both forms prove against the
        # registered sequence of this page alone -- boundaries
        # come from the registry, never from word-shape guessing,
        # and a sentence-shaped registered line (annotation prose
        # a figure box swallowed) lends no segment.
        usable = [line for line in figure_lines if not is_sentence_shaped_row(line)]
        usable_keys = [bibliography_row_key(line) for line in usable]
        for start in range(len(usable_keys)):
            joined = ""
            for end in range(start, len(usable_keys)):
                joined += usable_keys[end]
                if len(joined) > len(key):
                    break
                if end > start and joined == key:
                    return True
        for line in usable:
            tokens = [
                token_key
                for token_key in (
                    bibliography_row_key(token)
                    for token in re.split(r"[^\w]+", plain_text(line), flags=re.UNICODE)
                )
                if token_key
            ]
            # A two-token registered line is a label pair the
            # source extraction merged ("Image Encoder") while
            # the engine split it into stacked rows; either token
            # proves. The whole-line veto above already requires
            # the token to have no unclaimed whole-line copy on
            # the page, so a same-page body heading of that text
            # still translates. Longer registered lines keep the
            # two-token segment floor: one word sliced from a
            # longer line is not specific enough to attribute.
            if len(tokens) < 2:
                continue
            cuts = (1,) if len(tokens) == 2 else range(2, len(tokens))
            for cut in cuts:
                if "".join(tokens[:cut]) == key or "".join(tokens[-cut:]) == key:
                    return True
        return False

    def proves_figure_row(self, source: str, page_number: int | None = None) -> bool:
        if is_sentence_shaped_row(source) or is_panel_caption_row(source):
            return False
        key = bibliography_row_key(source)
        if len(key) < self._LINE_MINIMUM:
            return False
        with self._lock:
            if page_number is not None and self._proves_key_on_page(key, page_number):
                return True
            if self._proves_key(key):
                return True
            segments = MARKER_PATTERN.split(source)
            segments = [
                piece
                for segment in segments
                for piece in _ENGINE_PLACEHOLDER.split(segment)
            ]
            # Every long segment must prove, as in the
            # bibliography segment proof: one proven segment
            # beside a long unproven one is figure text joined
            # to prose, and the prose must still translate.
            long_keys = [
                segment_key
                for segment_key in (
                    bibliography_row_key(segment) for segment in segments
                )
                if len(segment_key) >= self._SPAN_MINIMUM
            ]
            if not long_keys:
                return False
            if page_number is not None and all(
                self._proves_key_on_page(segment_key, page_number)
                for segment_key in long_keys
            ):
                return True
            return all(self._proves_key(segment_key) for segment_key in long_keys)


def figure_retention_applies(
    source: str,
    layout_label: str,
    provenance: FigureTextProvenance | None,
    page_number: int | Iterable[int] | None = None,
) -> bool:
    """The one figure-retention verdict routing and the gate share.

    Captions and titles are prose wherever they sit and always
    translate; only geometry-proven figure-interior rows retain.
    ``page_number`` is the row's zero-based source page when the
    caller knows it (the tracking record for the gate), or the
    candidate page set batch identification narrowed routing to,
    in which case the row must prove on every candidate. Without
    a page the proof falls back to document scope.
    """
    if not (
        provenance
        and layout_label not in TITLE_LABELS
        and not layout_label.endswith("_caption")
        and layout_label != KEYWORD_LIST_LABEL
    ):
        return False
    if page_number is None or isinstance(page_number, int):
        return provenance.proves_figure_row(source, page_number)
    pages = tuple(page_number)
    if not pages:
        return provenance.proves_figure_row(source)
    return all(provenance.proves_figure_row(source, page) for page in pages)


def keyword_row_key(text: str) -> str:
    return re.sub(r"\W+", "", plain_text(text).casefold())


def _is_split_residual_fragment(text: str) -> bool:
    words = re.findall(r"[A-Za-z]+", plain_text(text))
    return len(words) == 2 and "".join(words).casefold() in RESIDUAL_ENGLISH_WORDS


def _has_residual_word_joined_to_identifier(text: str) -> bool:
    plain = strip_urls(CODE_PATTERN.sub(" ", plain_text(text)))
    return any(
        re.search(
            rf"(?<![A-Za-z]){re.escape(word)}\s*\d+[A-Za-z]?(?![A-Za-z])",
            plain,
            re.IGNORECASE,
        )
        for word in RESIDUAL_ENGLISH_WORDS
    )


_PSEUDOCODE_INSTRUCTION = re.compile(
    r"^\s*(?:\d{1,2}\s*[:.)]\s*)?"
    r"(?:(?:require|input|output|ensure)\s*:"
    r"|(?:while|for)\b[^.!?]{0,80}\bdo\s*$"
    r"|(?:else\s+)?if\b[^.!?]{0,80}\bthen\s*$"
    r"|end\s+(?:while|for|if)\s*$"
    r"|repeat\s*$"
    r"|until\b[^.!?]{0,80}$)",
    re.IGNORECASE,
)


def _is_pseudocode_instruction_line(text: str) -> bool:
    """One natural-language pseudocode instruction, extracted alone.

    "Require: α: Stepsize", "while θt not converged do", "end while"
    are prose instructions, not code: the algorithm box is split
    into line bands before translation, and each instruction line
    translates like the caption does. Actual code keeps its own
    shapes (``while (x) {``, ``while x:``) and stays code.
    """
    return bool(_PSEUDOCODE_INSTRUCTION.match(plain_text(text)))


def inline_annotation_parts(text: str) -> tuple[str, str, str, str] | None:
    """Split a math/code line from its natural-language annotation.

    Returns ``(prefix, opening, annotation, closing)`` reassembling
    to the source, or ``None``. Two annotation shapes share one
    ownership rule -- the expression is notation and stays verbatim,
    the annotation is prose and translates: a ``//`` comment after
    code, and a trailing parenthetical after an assignment or
    formula ("m0 ← 0 (Initialize 1st moment vector)"). Sending the
    whole line lets the model rewrite the expression; retaining the
    whole line leaves the annotation in English. Instruction lines
    ("return θt (Resulting parameters)") are prose throughout and
    translate whole instead, as do citations in parentheses.
    """
    plain = CODE_PATTERN.sub(" ", plain_text(text))
    comments = re.findall(r"(?m)(?:^|\s)//\s*([^\n/]+)", plain)
    if any(
        word.casefold() in RESIDUAL_ENGLISH_WORDS
        for comment in comments
        for word in re.findall(r"[A-Za-z]+", comment)
    ):
        code, delimiter, suffix = text.rpartition("//")
        if delimiter and suffix.strip():
            leading = suffix[: len(suffix) - len(suffix.lstrip())]
            trailing = suffix[len(suffix.rstrip()) :]
            return code + delimiter, leading, suffix.strip(), trailing
        return None
    match = re.search(r"\(([^()]*)\)((?:\s|</?[a-z]+[^>]*>)*)$", text)
    if not match:
        return None
    prefix, annotation, closing = text[: match.start()], match.group(1), match.group(2)
    if _is_pseudocode_instruction_line(text) or re.match(
        r"\s*(?:\d{1,2}\s*[:.)]\s*)?return\b", plain_text(text), re.IGNORECASE
    ):
        return None
    prefix_plain = plain_text(prefix)
    # Each evidence reads the surface that carries it. Operators are
    # content, so they are judged on the plain surface: scanning the
    # raw prefix let the ``id=`` of a style tag pose as an assignment
    # and misclassify any styled prose row ending in a parenthetical
    # (a table caption) as formula plus annotation, demanding the
    # translation keep the English prefix byte-identical. Formula
    # placeholders are apparatus plain_text erases, so they are judged
    # on the tag-stripped surface, where no tag attribute can pose as
    # one either.
    if not (
        re.search(r"[←=<>≤≥∈∑∏∫±×÷+*/^_]", prefix_plain)
        or _ENGINE_PLACEHOLDER.search(re.sub(r"<[^>]*>", " ", prefix))
    ):
        return None
    annotation_plain = plain_text(annotation)
    if re.search(r"\b(?:19|20)\d{2}\b|et al", annotation_plain):
        return None
    words = re.findall(r"[A-Za-z]{2,}", annotation_plain)
    ordinary = [word for word in words if not word.isupper()]
    if len(ordinary) < 2 or not prefix_plain.strip():
        return None
    return prefix, "(", annotation, ")" + closing


def _has_inline_annotation(text: str) -> bool:
    return inline_annotation_parts(text) is not None


def _is_legal_notice(text: str) -> bool:
    plain = plain_text(text)
    if re.search(r"\bCopyright\b.{0,32}\bby\b|\bAll rights reserved\b", plain, re.I):
        return True
    return bool(
        re.search(r"\bCC\s*[- ]?\s*BY(?:\s*[- ]?\s*\d(?:\.\d)?)?\b", plain, re.I)
        and re.search(r"\b(?:license|licensed|licensor|permission|rights)\b", plain, re.I)
    )


def _is_venue_line(text: str) -> bool:
    """Publication venue footer, e.g. a conference name with year and city.

    These rows are bibliographic metadata like author and affiliation
    rows; models routinely return them empty or unchanged, which must
    not fail coverage for the whole document.
    """
    plain = plain_text(text)
    if len(plain) > 160 or re.search(r"[.!?;:]", plain.rstrip(".")):
        return False
    return bool(
        re.search(
            r"\b(?:conference|proceedings|workshop|symposium|journal)\b",
            plain,
            re.IGNORECASE,
        )
        and re.search(r"\b(?:19|20)\d{2}\b", plain)
    )


def _is_proceedings_masthead(text: str) -> bool:
    """A long formal proceedings header, not body prose to translate."""
    return bool(_PROCEEDINGS_MASTHEAD.fullmatch(plain_text(text)))


def _is_figure_annotation(text: str) -> bool:
    """LaTeXit figure-annotation metadata extracted as a text row.

    Figures typeset with LaTeXit embed their equation source as an
    annotation payload, ``<latexit sha1_base64="<hash>"><base64>
    </latexit>``; PDF text extraction surfaces it as a fallback row,
    with or without the angle brackets depending on the surface
    (engine input, protected input, finished-PDF extraction). It is
    annotation metadata, not readable prose: there is nothing to
    translate, a model can only echo the payload, and demanding Han
    characters fails coverage for the whole document. The match is
    anchored to the whole row and the payload must be spaceless
    base64, so a paragraph that merely discusses LaTeXit still
    translates. All surfaces are normalized to one form first:
    stripping tags wholesale ate the ``<latexit ...>`` opener and
    left bare base64, while the bracketless ``sha1_base64=`` form
    matched no branch at all, so the row reached the model and
    burned a batch plus per-row fallback on an echo (DDPM fig. 2).
    """
    plain = text.replace("</latexit>", "/latexit").replace("<latexit", "latexit")
    plain = re.sub(r"<[^>]*>|\{\s*v\s*\d+\s*\}", "", plain)
    plain = MARKER_PATTERN.sub("", plain).strip()
    if re.fullmatch(
        r'latexit\s+sha1_base(?:64)?\s*=?\s*"[^"\s]+">?.*/latexit',
        plain,
        flags=re.DOTALL,
    ):
        return " " not in plain.split('"', 2)[-1]
    # The same row after protected values were replaced by markers (or
    # extracted back from a finished PDF) keeps only glyph fragments
    # between the delimiters.
    if plain.startswith("latexit") and plain.endswith("/latexit"):
        remainder = plain[len("latexit") : -len("/latexit")]
        lowercase = [word for word in re.findall(r"[A-Za-z]+", remainder) if word.islower()]
        return all(len(word) <= 3 for word in lowercase)
    return False


_ORGANIZATION_WORDS = frozenset(
    {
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
        "hospital",
        "academy",
        # Affiliations keep their source language; accented letters
        # arrive hidden in markers, so these are the stripped forms
        # ("Université" -> "Universite", "Département" ->
        # "Departement") alongside the unaccented spellings.
        "universite",
        "departement",
        "institut",
        "ecole",
        "laboratoire",
        "faculte",
        "universidad",
        "departamento",
        "instituto",
        "universitat",
    }
)


def _fold_word(word: str) -> str:
    """Casefold with diacritics stripped, for vocabulary matching.

    The same affiliation row reaches classification in two forms:
    the structured model row, where accented letters hide in markers
    ("Departement", "Universite"), and the flattened PDF text the
    output inspection reads, where they are present ("Département",
    "Université"). Vocabulary checks must answer the same for both.
    """
    decomposed = unicodedata.normalize("NFKD", word.casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


_EMAIL_LIKE = re.compile(r"(?:\{[^}]*\}|[\w.+-]+(?:\s*,\s*[\w.+-]+)+)\s*@[\w.-]+")
_SINGLE_EMAIL = re.compile(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b")


# English sentence apparatus: a row carrying any of these is prose,
# however bibliographic its other words look. Affiliation noun phrases
# ("Department of Computer Science", "Departement d'informatique et
# de recherche operationnelle, Universite de Montreal") contain none.
_PROSE_MARKERS = frozenset(
    {
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "being",
        "has",
        "have",
        "had",
        "can",
        "could",
        "will",
        "would",
        "we",
        "our",
        "temperature",
        "temperatures",
        "this",
        "that",
        "these",
        "those",
        "with",
        "from",
        "using",
        "based",
        "show",
        "shows",
        "shown",
        "propose",
        "proposes",
        "present",
        "presents",
        "improve",
        "improves",
        "achieve",
        "achieves",
        "compute",
        "use",
        "uses",
    }
)

_MATH_PROSE_WORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "any",
        "are",
        "as",
        "because",
        "be",
        "by",
        "compute",
        "each",
        "all",
        "every",
        "for",
        "from",
        "given",
        "if",
        "in",
        "is",
        "it",
        "let",
        "not",
        "of",
        "on",
        "or",
        "since",
        "such",
        "that",
        "the",
        "then",
        "these",
        "this",
        "those",
        "therefore",
        "to",
        "thus",
        "hence",
        "truncation",
        "normalization",
        "when",
        "where",
        "which",
        "while",
        "use",
        "uses",
        "with",
    }
)
_FORMULA_PROSE_CONNECTORS = re.compile(
    r"\b(?:if|for|where|when|while|given|suppose|assume|let|every|each|any|all|compute|use|uses)\b",
    re.IGNORECASE,
)


# Row-shape predicates shared by routing, the coverage gate, and
# glossary filtering. They live with the rest of classification so
# "is this an author/affiliation/code row" has one answer; the
# glossary filter previously used copies in translation_quality whose
# organization vocabulary had already drifted from the routing one
# (accented and academy/hospital affiliations were recognized for
# retention but accepted as glossary terms).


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
    plain = strip_urls(plain)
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
    title_like = ":" in plain or any(word.casefold() in FUNCTION_WORDS for word in words)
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
    return (
        len(words) >= 6
        and not title_like
        and sum(word.istitle() for word in words) * 2 >= len(words)
        and all(
            word.istitle() or word.isupper() or (word[:1].isupper() and word.isalpha())
            for word in words
        )
        and not any(word.casefold() in HEADING_WORDS for word in words)
    )


def is_affiliation_line(text: str) -> bool:
    plain = MARKER_PATTERN.sub(" ", re.sub(r"<[^>]*>", " ", text))
    # Author blocks combine name, affiliation, and email in one row, with
    # BabelDOC placeholders for superscript markers. Emails and
    # placeholders are not prose and must not disqualify the row.
    plain = re.sub(r"(?:\{[^}]*\}|[\w.+-]+(?:\s*,\s*[\w.+-]+)+)\s*@[\w.-]+", " ", plain)
    plain = re.sub(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b", " ", plain)
    plain = re.sub(r"\{[vf]\d+\}", " ", plain)
    plain = plain.strip().removesuffix(".").rstrip()
    plain = re.sub(r"\b([A-Z])\.", r"\1", plain)
    if re.search(r"[.!?;:]|@|https?://", plain):
        return False
    words = re.findall(r"[^\W\d_]+", plain, flags=re.UNICODE)
    connectors = {"of", "the", "and", "for", "at", "in", "de", "von"}
    return bool(
        2 <= len(words) <= 18
        and any(_fold_word(word) in _ORGANIZATION_WORDS for word in words)
        and all(word.istitle() or word.isupper() or word.casefold() in connectors for word in words)
    )


def has_readable_prose(text: str) -> bool:
    protected, _ = protect(text, secrets.token_hex(8))
    plain = MARKER_PATTERN.sub(" ", protected)
    plain = CODE_PATTERN.sub(" ", plain)
    plain = re.sub(r"<[^>]*>|\{\s*v\s*\d+\s*\}", " ", plain)
    return bool(re.search(r"[A-Za-z]{2,}|[\u3400-\u9fff]{2,}", plain))


_CODE_SHAPE = re.compile(
    r"^\s*(?:import\s+[\w.]+(?:\s+as\s+\w+)?|"
    r"from\s+[\w.]+\s+import\s+[\w.*]+(?:\s+as\s+\w+)?|"
    r"def\s+[A-Za-z_$][\w$]*(?:\([^)]*\))?\s*:.*|"
    r"class\s+[A-Za-z_$][\w$]*(?:\([^)]*\))?\s*[:{].*|"
    r"function\s+[A-Za-z_$][\w$]*\s*\([^)]*\)\s*\{?.*|"
    r"(?:const|let|var)\s+[A-Za-z_$][\w$]*\s*=\s*.*|"
    r"(?:if|for|while)\s*\([^)]*\)\s*\{?.*|"
    r"(?:for\s+\w+\s+in\s+[^:]+|(?:if|elif|while)\s+[^:]+)\s*:|"
    r"[A-Za-z_$][\w.$]*\([^()\n]*\)\s*;?|"
    r"[A-Za-z_$][\w$]*\s*(?:=|:=|<-)\s*.+)$"
)


def is_code_fragment(text: str) -> bool:
    source = MARKER_PATTERN.sub(" ", text).strip()
    has_inline_code = bool(CODE_PATTERN.search(source))
    plain = CODE_PATTERN.sub(" ", source).strip()
    if has_inline_code and not plain:
        return True
    if not plain:
        return False
    if re.fullmatch(r"(?:else|break|continue)", plain, re.IGNORECASE):
        return True
    # Natural-language pseudocode control lines ("for each iteration
    # do", "end while") are instruction prose, classified by
    # _is_pseudocode_instruction_line and translated; only code
    # shapes (parenthesized or colon-terminated control) are code.
    if re.search(r"[!?。！？](?:\s|$)|\.(?:\s|$)", plain):
        return False
    if _CODE_SHAPE.match(plain):
        return True
    # A bare return of an identifier list is the closing line of a
    # listing, extracted as its own row ("return losses, rewards",
    # DPO appendix): sent as prose it came back translated, breaking
    # the listing the surrounding rows were preserved for. A prose
    # fragment opening with "return" carries a sentence terminator
    # (rejected above) or function words among the returned names.
    returned = re.fullmatch(
        r"return\s+([A-Za-z_$][\w$.]*(?:\([^)]*\))?"
        r"(?:\s*,\s*[A-Za-z_$][\w$.]*(?:\([^)]*\))?)+)\s*;?",
        plain,
    )
    if returned and not any(
        word.casefold() in FUNCTION_WORDS
        for word in re.findall(r"[A-Za-z]+", returned.group(1))
    ):
        return True
    # BabelDOC hides styled runs behind {vN} placeholders, and in a
    # code listing those runs are exactly the identifier glue and
    # operators the shape above reads: "def dpo{v1}loss(pi{v2}logps,
    # ...)" and "pi{v1}logratios {v2}pi{v3}yw{v4}logps - ..." match
    # no code shape as written, so the rows were sent as required
    # prose, the model correctly echoed the code, and validation
    # rejected the echo through the whole repair chain (DPO
    # appendix listing). Read the placeholders in the two roles
    # they play in code -- identifier glue between word characters,
    # an operator elsewhere -- and match the same shape. The
    # operator reading is only trusted for placeholder-dense rows
    # with no lowercase function words: a formula-dense prose
    # sentence ("Each pair of (yw{v1}idxs...) represents the")
    # carries the sentence apparatus code never has.
    if len(re.findall(r"\{[vf]\d+\}", plain)) < 3:
        return False
    glued = re.sub(r"(?<=\w)\{[vf]\d+\}(?=\w)", "_", plain)
    if _CODE_SHAPE.match(glued):
        return True
    # The parameter docstring inside a listing ("pi{v1}logps: policy
    # logprobs, shape (B,) ref{v2}logps: ... yw{v3}idxs: ...") is
    # prose-shaped, so it was translated -- and the model rendered
    # the glued identifiers themselves (pi_yw_对数概率), corrupting
    # the listing it documents. Several placeholder-glued identifier
    # entries in one row are a parameter list, not prose: prose does
    # not accumulate styled-run-glued names each followed by a colon.
    # The docstring is retained with the listing it belongs to, the
    # same policy as pseudocode and the code rows around it.
    if len(re.findall(r"[A-Za-z]\w*(?:\{[vf]\d+\}\w+)+\s*:", plain)) >= 3:
        return True
    words = re.findall(r"[A-Za-z]+", glued)
    if any(word.islower() and word.casefold() in FUNCTION_WORDS for word in words):
        return False
    return bool(_CODE_SHAPE.match(re.sub(r"\{[vf]\d+\}", " = ", glued)))


_PSEUDOCODE_LABEL = re.compile(r"(?<![A-Za-z])(?:Require|Input|Output|Ensure|Return):")
_PSEUDOCODE_CONTROL = (
    re.compile(r"\bwhile\b[^.]{0,60}\bdo\b"),
    re.compile(r"\bfor\b[^.]{0,60}\bdo\b"),
    re.compile(r"\bend (?:while|for|if)\b"),
    re.compile(r"\breturn\b"),
)


def _is_pseudocode_block(text: str) -> bool:
    """A whole algorithm body extracted as one glued paragraph row.

    The layout model splits an algorithm box into per-line bands so
    each instruction and annotation translates in place; this glued
    form is what remains when that split could not run, and sending
    it to the model would reflow every line together ("Require: …
    Require: … while … do … end while" becomes one run-on block,
    Adam real111). It is retained and reported through
    possible_untranslated review -- the same verdict the final-PDF
    check derives -- rather than silently passed. Recognition needs
    several independent anchors -- block labels (Require:/Input:/Output:)
    and control lines (while/for … do, end while/for/if) -- which
    prose discussing an algorithm does not accumulate: across 3,572
    captured real rows only the three true algorithm bodies matched.
    """
    plain = re.sub(r"<[^>]*>", " ", MARKER_PATTERN.sub(" ", text))
    lines = [line.strip() for line in plain.splitlines() if line.strip()]
    numbered_lines = sum(bool(re.match(r"\d{1,2}\s*:", line)) for line in lines)
    repeated_terminators = sum(
        len(re.findall(r"\bend\s+(?:while|for|if)\b", line, re.IGNORECASE)) for line in lines
    )
    if numbered_lines >= 3 and repeated_terminators >= 2:
        # PDF extraction can split one algorithm across adjacent blocks
        # at equations. A numbered continuation with repeated control
        # terminators is still pseudocode without its opening labels.
        return True
    labels = len(_PSEUDOCODE_LABEL.findall(plain))
    controls = [len(pattern.findall(plain)) for pattern in _PSEUDOCODE_CONTROL]
    anchors = labels + sum(controls)
    return anchors >= 3 and (labels > 0 or controls[2] > 0)


def _is_author_affiliation_row(plain: str) -> bool:
    """Author list glued to its affiliation in one extracted row.

    First pages often extract as a single row: comma-joined names,
    then the affiliation noun phrase with no separator. When the
    affiliation is not English, its lowercase words trip the prose
    gate below and the row is forced through translation, which
    renders the institution in Chinese with accent fragments while
    keeping the names -- the opposite of the retention policy for
    author and affiliation rows. The conjunction is what carries
    the evidence: name-shaped segments before the first organization
    word, no sentence punctuation, and no English sentence apparatus
    anywhere in the row. A contribution footnote ("X is visiting
    Universite de Montreal from Ecole Polytechnique.") carries the
    apparatus and stays translatable, as does a concept list
    ("Precision, Recall, and Accuracy, Department of ..."), whose
    segments are single tokens rather than names.
    """
    if len(plain) > 400:
        return False
    # The flattened PDF text spells accents as combining marks after
    # a space ("D ́epartement", "Universit ́e") and glues affiliation
    # symbols to names ("Pouget-Abadie∗"); strip both so this form
    # and the marker form reach the same words.
    plain = unicodedata.normalize("NFKD", plain)
    plain = "".join(char for char in plain if not unicodedata.combining(char))
    plain = re.sub(r"[∗*†‡§¶]", " ", plain)
    plain = re.sub(r"\s+", " ", plain).strip()
    # Accented letters hidden in markers split affiliation words
    # into a single-letter fragment and the rest ("D epartement",
    # "Universit e de Montr eal"); squash those fragments back for
    # this check only, so prose word counts elsewhere are untouched.
    plain = re.sub(r"\b([A-ZÀ-Þ]) (?=[a-zà-ÿ]{2,})", r"\1", plain)
    plain = re.sub(r"(?<=[^\W\d_]{2}) ([a-zà-ÿ])(?=[\s,]|$)", r"\1", plain)
    if re.search(r"[.!?;:]", re.sub(r"\b[A-Z]\.", "", plain)):
        return False
    words = list(re.finditer(r"[^\W\d_]+", plain, flags=re.UNICODE))
    folded = [_fold_word(match.group()) for match in words]
    if any(word in _PROSE_MARKERS for word in folded):
        return False
    org_index = next(
        (index for index, word in enumerate(folded) if word in _ORGANIZATION_WORDS),
        None,
    )
    if org_index is None or len(words) - org_index > 25:
        return False
    prefix = plain[: words[org_index].start()]
    segments = []
    for segment in prefix.split(","):
        segment = re.sub(r"^\s*and\s+", "", segment)
        # Affiliation superscripts extract as standalone digits or
        # symbols between names; they are apparatus, not name tokens.
        segment = " ".join(
            token for token in segment.split() if not re.fullmatch(r"[\d∗*†‡§¶]+", token)
        )
        if segment:
            segments.append(segment)
    if not segments or not all(_author_segment_ok(segment) for segment in segments):
        return False
    if any(word.casefold() in HEADING_WORDS for segment in segments for word in segment.split()):
        return False
    multi_token = sum(len(segment.split()) >= 2 for segment in segments)
    if len(segments) >= 2:
        return multi_token >= 2
    # One author, then the affiliation: the name is two to four
    # tokens and the tail is a noun phrase in its own language,
    # which is exactly the shape the lowercase gate misreads.
    return multi_token == 1 and len(segments[0].split()) <= 4


def _has_math_prose_word(text: str) -> bool:
    for match in re.finditer(r"[A-Za-z]{2,}", text):
        word = match.group()
        if word.casefold() not in _MATH_PROSE_WORDS:
            continue
        if word.islower():
            return True
        before = text[match.start() - 1] if match.start() else " "
        after = text[match.end() :]
        prose_boundary = (
            not after
            or after[0].isspace()
            or (after[0] in ",.:;" and len(after) > 1 and after[1].isspace())
        )
        if before.isspace() and prose_boundary:
            return True
    return False


def _quoted_span_containing(text: str, start: int, end: int) -> tuple[int, int] | None:
    for quote in ("'", '"', "`"):
        positions = [match.start() for match in re.finditer(rf"(?<!\\){re.escape(quote)}", text)]
        if span := next(
            (
                (opening, closing)
                for opening, closing in zip(positions[::2], positions[1::2], strict=False)
                if opening < start < end < closing
            ),
            None,
        ):
            return span
    return None


def _quoted_negative_code_assignment(text: str) -> bool:
    negative = re.search(r"[-−]\s*\d+(?:\.\d+)?", text)
    if not negative:
        return False
    quoted = _quoted_span_containing(text, negative.start(), negative.end())
    if not quoted:
        return False
    opening, closing = quoted
    if not re.fullmatch(r"\s*[-−]\s*\d+(?:\.\d+)?\s*°\s*[CF]\s*", text[opening + 1 : closing]):
        return False
    return bool(
        re.fullmatch(
            r"\s*(?:(?:const|let|var)\s+)?[A-Za-z_$][\w$]*\s*(?:=|:=|<-)\s*",
            text[:opening],
        )
        and re.fullmatch(r"\s*;?\s*", text[closing + 1 :])
    )


def _has_prose_context_around_negative_value(text: str) -> bool:
    negative = re.search(r"[-−]\s*\d+(?:\.\d+)?", text)
    if not negative:
        return False
    if negative.start() and (
        text[negative.start() - 1].isalnum() or text[negative.start() - 1] in "_-"
    ):
        # A hyphen inside identifiers such as CIFAR-100 is not a signed
        # numeric value, nor is x-3 an English prose quantity.
        return False
    quoted = _quoted_span_containing(text, negative.start(), negative.end())
    if quoted and _quoted_negative_code_assignment(text):
        return False
    if quoted:
        opening, closing = quoted
        prose_text = text[:opening] + " " + text[closing + 1 :]
        context = prose_text
    else:
        prose_text = text
        context = text[: negative.start()] + " " + text[negative.end() :]
    words = re.findall(r"[A-Za-zΑ-ωϐ-ϖ]+", context)
    prose_words = re.findall(r"[A-Za-zΑ-ωϐ-ϖ]+", prose_text)
    code_declaration = bool(re.match(r"\s*(?:const|let|var)\s+", text, re.IGNORECASE))
    auxiliary_markers = {
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "being",
        "has",
        "have",
        "had",
        "can",
        "could",
        "will",
        "would",
    }
    has_prose_marker = (
        any(
            word.casefold() in _PROSE_MARKERS and word.casefold() not in auxiliary_markers
            for word in prose_words
        )
        and not code_declaration
    )
    has_article_before_value = bool(
        re.search(r"\b(?:a|an|the)\s*$", text[: negative.start()], re.IGNORECASE)
    )
    named_assignment = bool(re.search(r"\b[A-Za-z][A-Za-z-]{3,}\s*=\s*$", text[: negative.start()]))
    code_terminator = bool(re.search(r";\s*$", text))
    unit = re.search(r"°\s*[CF]\b", text)
    has_prose_after_unit = bool(unit and re.search(r"[A-Za-zΑ-ωϐ-ϖ]{2,}", text[unit.end() :]))
    has_unit_context = bool(unit) and (
        has_prose_marker
        or has_article_before_value
        and has_prose_after_unit
        or named_assignment
        and not code_declaration
        and not code_terminator
    )
    if re.search(r"[←=<>≤≥∈∑∏∫±×÷/^_ˆ]", text):
        return has_unit_context
    return (
        has_prose_marker or len([word for word in words if len(word) > 1]) > 1 or has_unit_context
    )


def _matching_parenthesis(text: str, index: int, direction: int) -> int | None:
    opening, closing = (")", "(") if direction < 0 else ("(", ")")
    depth = 0
    for position in range(index, -1, -1) if direction < 0 else range(index, len(text)):
        char = text[position]
        if char == opening:
            depth += 1
        elif char == closing:
            depth -= 1
            if depth == 0:
                return position
    return None


def _read_math_atom_left(text: str, end: int) -> tuple[int, int] | None:
    while end > 0 and text[end - 1].isspace():
        end -= 1
    if not end:
        return None
    if text[end - 1] == ")":
        opening = _matching_parenthesis(text, end - 1, -1)
        if opening is None:
            return None
        start = opening
        identifier_end = opening
        while identifier_end > 0 and text[identifier_end - 1].isspace():
            identifier_end -= 1
        identifier_start = identifier_end
        while identifier_start > 0 and (
            text[identifier_start - 1].isalnum() or text[identifier_start - 1] == "_"
        ):
            identifier_start -= 1
        # Only an identifier immediately adjacent to "(" belongs to the
        # function atom; a separated label like "Difference (x+y)" remains
        # prose context outside the equation.
        if identifier_start < identifier_end and identifier_end == opening:
            start = identifier_start
        return start, end
    if not (text[end - 1].isalnum() or text[end - 1] == "_"):
        return None
    start = end
    while start > 0 and (text[start - 1].isalnum() or text[start - 1] == "_"):
        start -= 1
    sign = start - 1
    while sign >= 0 and text[sign].isspace():
        sign -= 1
    if (
        sign >= 0
        and text[sign] in "−-"
        and (sign == 0 or not (text[sign - 1].isalnum() or text[sign - 1] == "_"))
    ):
        start = sign
    return start, end


def _read_math_atom_right(text: str, start: int) -> tuple[int, int] | None:
    while start < len(text) and text[start].isspace():
        start += 1
    if start == len(text):
        return None
    operand_start = start
    atom_start = start
    if text[atom_start] in "−-":
        atom_start += 1
        while atom_start < len(text) and text[atom_start].isspace():
            atom_start += 1
        if atom_start == len(text):
            return None
    if text[atom_start] == "(":
        closing = _matching_parenthesis(text, atom_start, 1)
        if closing is None:
            return None
        end = closing + 1
    else:
        if not (text[atom_start].isalnum() or text[atom_start] == "_"):
            return None
        end = atom_start
        while end < len(text) and (text[end].isalnum() or text[end] == "_"):
            end += 1
        call_opening = end
        while call_opening < len(text) and text[call_opening].isspace():
            call_opening += 1
        if call_opening < len(text) and text[call_opening] == "(":
            closing = _matching_parenthesis(text, call_opening, 1)
            if closing is None:
                return None
            end = closing + 1
    # Comma-separated indices are one operand: max_{j,k} v_{ijk}.
    while True:
        comma = end
        while comma < len(text) and text[comma].isspace():
            comma += 1
        if comma == len(text) or text[comma] != ",":
            break
        next_start = comma + 1
        while next_start < len(text) and text[next_start].isspace():
            next_start += 1
        next_atom = _read_math_atom_right(text, next_start)
        if next_atom is None or len(text[next_atom[0] : next_atom[1]]) != 1:
            break
        end = next_atom[1]
    return operand_start, end


def _unicode_minus_operands(text: str) -> tuple[tuple[int, int], int, tuple[int, int]] | None:
    for minus in (index for index, char in enumerate(text) if char == "−"):
        left = _read_math_atom_left(text, minus)
        right = _read_math_atom_right(text, minus + 1)
        if left and right:
            return left, minus, right
    return None


def _binary_math_context(text: str) -> str:
    spans = []
    for match in re.finditer(r"[+−]", text):
        if match.group() == "−" and re.match(
            r"\s*\d+(?:\.\d+)?\s*°\s*[CF]\b",
            text[match.end() :],
            re.IGNORECASE,
        ):
            continue
        left = _read_math_atom_left(text, match.start())
        right = _read_math_atom_right(text, match.end())
        if left and right:
            spans.append((left[0], right[1]))
    if not spans:
        return text
    merged = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    masked = list(text)
    for start, end in merged:
        masked[start:end] = " " * (end - start)
    return "".join(masked)


def _preceding_identifier(text: str, position: int) -> tuple[str, int] | None:
    while position > 0 and text[position - 1].isspace():
        position -= 1
    end = position
    while position > 0 and (text[position - 1].isalnum() or text[position - 1] == "_"):
        position -= 1
    if position == end:
        return None
    return text[position:end], position


def _repeated_function_difference(
    text: str,
    left: tuple[int, int],
    minus: int,
    right: tuple[int, int],
) -> tuple[int, int] | None:
    left_text = text[left[0] : left[1]].strip()
    right_text = text[right[0] : right[1]].strip()
    call_name = re.compile(r"^([A-Za-z][A-Za-z0-9_]*)\s*\(")
    left_call = call_name.match(left_text)
    right_call = call_name.match(right_text)
    if left_call and right_call and left_call.group(1).casefold() == right_call.group(1).casefold():
        return left[0], right[1]

    function = _preceding_identifier(text, left[0])
    if not function or right_text.casefold() != function[0].casefold():
        return None
    right_argument = _read_math_atom_right(text, right[1])
    if not right_argument:
        return None
    return function[1], right_argument[1]


def _contains_prose_marker(text: str) -> bool:
    for match in re.finditer(r"[A-Za-zΑ-ωϐ-ϖ]+", text):
        word = match.group().casefold()
        if word not in _PROSE_MARKERS:
            continue
        if (
            word == "is"
            and match.end() + 1 < len(text)
            and text[match.end()] in ",;"
            and not text[match.end() + 1].isspace()
        ):
            # Corrupt math extraction can expose an identifier as `Is,ag`;
            # a copula is followed by a separate word, not an identifier suffix.
            continue
        return True
    return False


def _has_prose_context_around_unicode_minus(text: str) -> bool:
    expression = _unicode_minus_operands(text)
    if not expression:
        return False
    left, minus, right = expression
    context = _binary_math_context(text)
    has_prose_marker = _contains_prose_marker(context)
    if has_prose_marker:
        return True
    context_words = re.findall(r"[A-Za-zΑ-ωϐ-ϖ]{2,}", context)
    if len(context_words) == 1 and context_words[0].istitle():
        return True
    prefix = text[: left[0]]
    if re.search(r"[A-Za-zΑ-ωϐ-ϖ]{2,}[A-Za-zΑ-ωϐ-ϖ'-]*:\s*\(*\s*$", prefix):
        return True
    if re.match(r"\s*[A-Za-zΑ-ωϐ-ϖ]\s*:", prefix):
        return False
    if _FORMULA_PROSE_CONNECTORS.search(text) or _has_math_prose_word(text):
        return True
    if re.search(r"[←=<>≤≥∈∑∏∫±×÷+*/^_ˆ]", text):
        return False
    if len(re.findall(r"[A-Za-zΑ-ωϐ-ϖ]+", context)) <= 1:
        return False

    # A repeated function application is a single formula, not surrounding
    # prose: e.g. log p(f(x)) − log q(f(x)). The balanced-atom reader keeps
    # nested arguments intact instead of inferring prose from inner operands.
    function_difference = _repeated_function_difference(text, left, minus, right)
    if function_difference:
        surrounding = text[: function_difference[0]] + " " + text[function_difference[1] :]
        return bool(re.search(r"[A-Za-zΑ-ωϐ-ϖ]", surrounding))
    return True


def _is_math_only_fragment(text: str) -> bool:
    plain = re.sub(r"\(\s*cid:\s*\d+\s*\)", " ", text, flags=re.IGNORECASE)
    plain = re.sub(r"<[^>]*>|\{\s*[vf]\s*\d+\s*\}", " ", plain).strip()
    if plain.endswith("."):
        plain = plain[:-1].rstrip()
    binary_unicode_minus = _unicode_minus_operands(plain)
    # A slash joining English words is a unit or label phrase
    # ("bits/dim", "nats/token", "encoder/decoder"), not division
    # between variables: table headers extracted as fallback lines
    # were preserved whole and never reached the model on that
    # evidence alone. Only math syntax beyond such a slash can make
    # the row math-only; "x/y" and "p(x)/q(x)" keep theirs.
    syntax_text = re.sub(r"(?<=[A-Za-z]{2})\s*/\s*(?=[A-Za-z]{2})", " ", plain)
    other_math_syntax = re.search(r"[←=<>≤≥∈∑∏∫±×÷+*/^_ˆ]", syntax_text)
    if binary_unicode_minus and _has_prose_context_around_unicode_minus(plain):
        return False
    has_math_syntax = other_math_syntax or binary_unicode_minus
    expression_context = _binary_math_context(plain)
    if (
        not has_math_syntax
        or re.search(r"[!?;]|(?<!\d)\.(?!\d)", plain)
        or _contains_prose_marker(expression_context)
    ):
        return False
    words = re.findall(r"[A-Za-z]{2,}", plain)
    return (
        len(words) <= 8
        and not _FORMULA_PROSE_CONNECTORS.search(plain)
        and not _has_math_prose_word(plain)
    )


def _is_prompt_schema_example(text: str) -> bool:
    try:
        value = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return False
    if not isinstance(value, dict) or set(value) != {
        "Search Query",
        "Intent Inference",
        "User Tag",
    }:
        return False
    return (
        isinstance(value["Search Query"], list)
        and all(isinstance(item, str) and item == "xxx" for item in value["Search Query"])
        and value["Intent Inference"] == "xxx"
        and isinstance(value["User Tag"], str)
        and re.fullmatch(r"x{3,}", value["User Tag"]) is not None
    )


def _is_author_name_fragment(plain: str) -> bool:
    """A wrapped author list: comma-joined name segments, trailing comma.

    Several segments of one or two name tokens, at least two of them
    carrying an initial ("F. Milo", "D. King"), and no function
    words or digits anywhere. A concept list ("Precision, Recall,
    and Accuracy,") has no initials and carries the conjunction, so
    it stays translatable prose.
    """
    # Surname-initial author list cut before its title ("Schulman,
    # J., Wolski, F., Dhariwal, P., Radford, A., and", SAC
    # references as a plain-text row): the whole row is author
    # segments, so it is retained like the reference it came from.
    if re.fullmatch(
        r"(?:[A-Z][A-Za-z'’-]+,\s*(?:[A-Z]\.\s*){1,3},\s*){2,}"
        r"(?:and\s*)?(?:[A-Z][A-Za-z'’-]+,\s*(?:[A-Z]\.\s*){1,3},?\s*)?(?:and)?",
        plain.strip(),
    ):
        return True
    if not plain.rstrip().endswith(","):
        return False
    segments = [segment.strip() for segment in plain.rstrip().rstrip(",").split(",")]
    if len(segments) < 5:
        return False
    initials = 0
    for segment in segments:
        tokens = segment.split()
        if not 1 <= len(tokens) <= 2:
            return False
        for token in tokens:
            if re.fullmatch(r"[A-Z]\.", token):
                initials += 1
            elif not re.fullmatch(r"[A-Za-z][A-Za-z'’-]*", token):
                return False
            elif token.casefold() in FUNCTION_WORDS:
                return False
    return initials >= 2


def _is_parenthetical_unit_label(text: str) -> bool:
    """A short label whose parenthetical carries its unit or metric.

    Table and axis headers extract as fallback lines shaped as a
    name plus a parenthesised unit ("Rate (bits/dim)",
    "Distortion (RMSE {v1})", "Accuracy (%)"). Word shape alone
    misread the second as a marked author name -- the formula
    placeholder inside the parentheses is not an affiliation
    superscript -- and the third as an untranslatable short
    fragment, so one table's column headers were translated or
    retained by spelling accident. The parenthetical is the
    structural evidence: a unit, symbol, slash-unit, lowercase
    unit phrase, or formula placeholder there makes the label
    translatable prose whose echo must not stand.

    The ambiguous forms -- a bare acronym or short unit symbol,
    which an author row can also carry as an institution
    ("John Smith (MIT)", "Peak Memory (GB)") -- additionally
    require the label itself to not be name-shaped: a single word
    ("Distortion (RMSE)", "Memory (GB)") or a label with a
    lowercase content word ("mean accuracy (AUC)"). Organization
    words never qualify, whatever the parenthetical holds.
    """
    plain = re.sub(r"<[^>]*>", " ", text)
    plain = MARKER_PATTERN.sub(" ", plain)
    plain = re.sub(r"\s+", " ", plain).strip()
    match = re.fullmatch(
        r"([A-Za-z][A-Za-z'’-]*(?: [A-Za-z][A-Za-z'’-]*)*) \(([^()]*)\)\.?",
        plain,
    )
    if match is None:
        return False
    label, unit = match.group(1), match.group(2).strip()
    words = label.split()
    if len(words) > 5 or not unit:
        return False
    if any(_fold_word(word) in _ORGANIZATION_WORDS for word in words):
        return False
    if is_affiliation_line(plain):
        return False
    # Distinctive unit forms an author or institution row does not
    # carry: a formula placeholder alone, a percent/degree symbol,
    # a slash unit of lowercase or single-letter parts ("bits/dim",
    # "m/s", "tokens/s", "%/year" -- not "MIT/Stanford"), a
    # lowercase unit phrase ("seconds", "bits per dimension"), or
    # a mixed-case frequency/decibel symbol.
    if re.fullmatch(r"\{[vf]\d+\}", unit, flags=re.IGNORECASE):
        return True
    if re.fullmatch(r"[%‰°][A-Za-z]?", unit):
        return True
    if "/" in unit:
        return all(re.fullmatch(r"[a-z]+(?:\^\d)?|%", part.strip()) for part in unit.split("/"))
    if re.fullmatch(r"[a-z]+(?: [a-z]+)*", unit):
        return True
    if re.fullmatch(r"[kMG]Hz|dB", unit):
        return True
    # Ambiguous forms: a bare acronym or short symbol, optionally
    # with the formula placeholder the metric was extracted with
    # ("RMSE {v1}"). Name-shaped labels stay retainable.
    if re.fullmatch(r"(?:[A-Z][A-Z0-9]{0,9}|[A-Za-z]{1,3})(?: \{[vf]\d+\})?", unit):
        name_shaped = (
            len(words) >= 2
            and all(word[:1].isupper() for word in words)
            and not any(word.islower() and word.casefold() not in FUNCTION_WORDS for word in words)
        )
        return not name_shaped
    return False


def _retention_evidence(text: str, layout_label: str = "") -> str | None:
    """Positive evidence that a row may legitimately stay in the source language.

    Classification decides how a row is translated, never whether prose
    is accountable: author, affiliation, and venue rows are sent to the
    model like any other row, and an unchanged or empty result is
    accepted only when this evidence is present. A heading or prose row
    misread as an author row (a table-of-contents entry, say) has no
    such evidence, so its echo is repaired or fails coverage visibly
    instead of being silently retained and excluded from the gate by
    the same classifier that skipped it.
    """
    if layout_label == KEYWORD_LIST_LABEL:
        return None
    if _is_bibliographic_reference(text, layout_label):
        return "reference"
    if _quoted_negative_code_assignment(plain_text(text)):
        return "code"
    # A prose assignment such as "temperature = −3 °C" also matches the
    # generic identifier-assignment code pattern. Resolve the explicit
    # natural-language negative-value context before that broader rule.
    if _has_prose_context_around_negative_value(plain_text(text)):
        return None
    if is_code_fragment(text) or _is_pseudocode_block(text):
        return "code"
    if layout_label not in TITLE_LABELS and not layout_label.endswith(
        "_caption"
    ) and _is_author_name_fragment(plain_text(text)):
        # A wrapped bibliography author list extracted as a fallback
        # line ("iyarov, aaronrmm, F. Milo, Daniel, D. King, ... ,",
        # DPO; the same shape in SAC's references): name segments
        # with initials, trailing comma, no sentence apparatus. It
        # was sent as required prose, the model echoed the names,
        # and the repair chain burned requests on a row that is
        # retained by the same policy as the reference it came from.
        return "author_fragment"
    if _is_figure_annotation(text):
        return "annotation"
    if layout_label == "fallback_line" and _HYPHENATED_ACRONYM_LABEL.fullmatch(plain_text(text)):
        return "no_prose"
    # Plot legends contain labels, not sentence fragments.
    if _is_prompt_schema_example(plain_text(text)):
        return "no_prose"
    if layout_label == "fallback_line" and re.fullmatch(
        r"\[[A-Z][A-Z0-9]+(?:,\s*[A-Z][A-Z0-9]+)+\]"
        r"|\([a-z]\)\s+[A-Z][A-Za-z0-9]+(?:-[a-z0-9]+)+\s*&\s*[A-Z][A-Z0-9]+"
        r"|(?:\([a-z]\)\s*)?(?:ogbn-(?:arxiv|products|papers)|reddit|"
        r"amazon-ratings|roman-empire|minesweeper|tolokers|questions|flickr|yelp)"
        r"(?:\s*&(?:\s*[A-Z][A-Z0-9]*)?)?",
        plain_text(text),
        re.IGNORECASE,
    ):
        return "no_prose"
    if layout_label == "fallback_line" and _CITED_METHOD_TABLE_LABEL.fullmatch(plain_text(text)):
        # Results-table method labels such as `+ Freq-Exponential
        # (Gu et al., 2020)` have no translatable sentence. BabelDOC
        # extracts these cells as fallback lines; sending them to the
        # model produced empty output and failed whole-paper coverage.
        return "no_prose"
    if _has_inline_annotation(text) or _is_pseudocode_instruction_line(text):
        # The annotation/instruction is prose attached to notation;
        # it must not be screened as a math-only fragment. Evidence
        # stays short_fragment so an unchanged result is judged by
        # the annotation validation, not retained silently.
        return "short_fragment"
    if layout_label not in {
        "abandon",
        "author",
        "authors",
    } and _is_parenthetical_unit_label(text):
        # A unit/metric parenthetical is structural evidence the
        # row is a translatable label, decided before the
        # math-only, marked-name, and short-fragment shapes below
        # can retain it by spelling. Layout-abandon and author
        # rows keep their structural verdict instead.
        return None
    if _is_math_only_fragment(text):
        return "no_prose"
    if _has_residual_word_joined_to_identifier(text):
        return "short_fragment"
    if (
        not has_readable_prose(text)
        and not is_uppercase_heading(text)
        and not _is_split_residual_fragment(text)
    ):
        return "no_prose"
    if _is_venue_line(text):
        return "venue"
    if _is_proceedings_masthead(text):
        return "proceedings_masthead"
    if re.match(r"^[A-Z][a-z]+(?:[- ][A-Z][a-z]+){1,2}\s+CSIRO[’']s?\s+Data61\b", plain_text(text)):
        return "affiliation"
    if _is_legal_notice(text):
        # Copyright and license blocks are publication metadata, like
        # references; they may stay in the source language.
        return "legal"
    plain = re.sub(r"<[^>]*>", " ", text)
    plain = MARKER_PATTERN.sub(" ", plain)
    affiliation_markers = len(re.findall(r"\{v\d+\}", plain)) + sum(
        char in "∗*†‡§¶" for char in plain
    )
    # An accented letter hidden in a placeholder splits its word into a
    # single capital and a lowercase fragment ("ETH Z</style>{v3}
    # <style>urich" for
    # Zurich); squash it back so the word-shape checks below judge the
    # name/affiliation row that is actually there. The fragment alone
    # reads as lowercase prose and disqualified the row from every
    # retention shape, sending an author block to translation, where
    # the model's correct echo failed coverage for the whole paper.
    plain = re.sub(r"\b([A-ZÀ-Þ])\s*\{[vf]\d+\}\s*(?=[a-zà-ÿ])", r"\1", plain)
    # The flattened pdf_unicode form spells the same accent as a
    # combining mark after a space ("ETH Z \u0308urich"); normalize it
    # away and squash the split word, so routing (structured row)
    # and the coverage gate (pdf_unicode) judge the same row. The
    # two serializations disagreeing is what failed this paper at
    # the gate after routing had already retained the row.
    plain = unicodedata.normalize("NFKD", plain)
    plain = "".join(char for char in plain if not unicodedata.combining(char))
    plain = re.sub(r"\b([A-ZÀ-Þ]) (?=[a-zà-ÿ]{2,})", r"\1", plain)
    if affiliation_markers:
        # BabelDOC uses the same {vN} spelling for formula placeholders
        # and affiliation superscripts in every layout, so a marker is
        # neither evidence for nor against retention by itself: the
        # shared checks below judge the words, exactly as for a row
        # without markers. Protected formulas with prose (for example,
        # "Therefore, H{v1}H{v2}with probability one.") fail the
        # lowercase-prose gate there, while a multi-affiliation
        # footnote whose superscripts and correspondence email arrive
        # as markers reaches the organization check instead of being
        # disqualified for not being an author line.
        if layout_label in TITLE_LABELS and re.match(r"^(?:[A-Z]\.)?\d+(?:\.\d+)*\.?\s+", plain):
            return None
        marker_free_source = re.sub(r"\{[vf]\d+\}", " ", plain)
        if is_affiliation_line(marker_free_source):
            return "affiliation"
    plain = re.sub(r"\{[vf]\d+\}", " ", plain)
    has_email = "@" in plain
    plain = _EMAIL_LIKE.sub(" ", plain)
    plain = _SINGLE_EMAIL.sub(" ", plain)
    plain = rejoin_line_break_hyphens(strip_urls(plain))
    words = re.findall(r"[^\W\d_]+", plain, flags=re.UNICODE)
    if not words:
        return "no_prose"
    if _is_author_affiliation_row(plain):
        return "affiliation"
    lowercase = [word for word in words if word.islower()]
    lowercase_content = [word for word in lowercase if word.casefold() not in FUNCTION_WORDS]
    # Sentence prose must be translated even when it shares a row with
    # an email or affiliation (contribution and availability footnotes).
    # Contact rows whose only lowercase words are connectors ("Department
    # of Statistics ... Correspondence to:") remain retainable. The
    # screen does not apply to non-sentence abandon/author rows: the
    # layout engine's structural verdict is decided below, and
    # returning None here for lowercase-shaped abandon text (a
    # footnote URL fragment split across lines) made that verdict
    # unreachable, so an empty model result failed the whole paper.
    # Sentence prose in an abandon row (lowercase function words:
    # "is visiting ... from ...") stays accountable, and specific
    # evidence below (contact, affiliation, marked name) still wins
    # over the generic abandon verdict.
    sentence_like = any(
        word.islower() and word.casefold() in FUNCTION_WORDS for word in words
    )
    if not (
        layout_label in {"abandon", "author", "authors"} and not sentence_like
    ) and (
        len(lowercase_content) >= 3
        or (len(lowercase) - len(lowercase_content) >= 2 and lowercase_content)
    ):
        return None
    if has_email:
        return "contact"
    if any(_fold_word(word) in _ORGANIZATION_WORDS for word in words):
        return "affiliation"
    if (
        affiliation_markers
        and all(word[:1].isupper() or word.casefold() in _NAME_PARTICLES for word in words)
        and not any(
            word.casefold() in HEADING_WORDS or word.casefold() in FUNCTION_WORDS
            for word in words
        )
    ):
        # A superscript marker on a name-shaped row is an affiliation
        # marker; the same marker on prose or a heading (a formula
        # placeholder, "Related Work{v1}") is not.
        return "marked_name"
    if (
        MARKER_PATTERN.search(text)
        and 2 <= len(words) <= 4
        and not re.search(r"\d", plain)
        and all(word[:1].isupper() for word in words)
        and not any(
            word.casefold() in HEADING_WORDS or word.casefold() in FUNCTION_WORDS
            for word in words
        )
    ):
        # An author name whose affiliation superscript arrives as an
        # engine placeholder marker, mislabelled as a title by layout
        # ("Llion Jones⟪SVC…⟫"): the marker hides the superscript the
        # affiliation-marker check above looks for, so the model's
        # correct echo of the name was rejected as untranslated prose.
        # Heading-shaped rows stay accountable: heading and function
        # words disqualify, as do digits (section/page numbers).
        return "marked_name"
    # An affiliation number can be attached to one surname and
    # separated from the next. Only accept a repeated final marker.
    if layout_label in TITLE_LABELS:
        plain = re.sub(
            r"([A-Za-z])(\d{1,2})\s+([A-Z][a-z]+\s+[A-Z][a-z]+)\s+\2$",
            r"\1\2 \3\2",
            plain,
        )
    if (
        layout_label in TITLE_LABELS
        and is_author_line(text)
        and re.search(r"[^\W\d_]\d{1,2}(?=$|[\s,;])", plain)
        and not re.search(r"(?:^|\s)\d", plain)
        and ":" not in plain
        and not any(
            word.casefold() in HEADING_WORDS or word.casefold() in FUNCTION_WORDS
            for word in words
        )
    ):
        # The affiliation superscript flattened into the text itself
        # ("Anonymous Authors1", "John Smith1, Jane Doe2") is the same
        # marker as the {vN}/symbol/SVC serializations above, and the
        # author-line reading is the evidence: layout engines label
        # such first-page author rows "title", and requiring
        # translation there rejected the model's correct echo as
        # untranslated prose. Standalone digits disqualify -- a
        # table-of-contents heading ("7 Related Work 39") carries
        # section and page numbers as separate tokens, never glued
        # to a name -- as do heading and function words.
        return "marked_name"
    if layout_label in TITLE_LABELS:
        # A title-labelled row without contact, organization, or marker
        # evidence is a heading ("7 Related Work 39"), not an author row.
        return None
    if layout_label in {"abandon", "author", "authors"}:
        return "layout_abandon"
    if not affiliation_markers and len(words) <= 4 and len(lowercase_content) <= 1:
        # Figure labels and single names ("identity", "Sam McCandlish").
        # A short sentence ("The rate is 3 ms.") has more lowercase
        # content words and stays required prose, as does a short
        # formula fragment whose markers hide the mathematics
        # ("{v1} for every", "where {v1}and {v2}.").
        return "short_fragment"
    digit_tokens = re.findall(r"\d+(?:\.\d+)*", plain)
    if (
        len(words) >= 6
        # Affiliation superscripts are short standalone integers between
        # names; table-of-contents rows carry section numbers, page
        # numbers, or dotted leaders instead.
        and all(len(token) <= 2 and token.isdigit() for token in digit_tokens)
        and not plain.lstrip()[:1].isdigit()
        and ". ." not in plain
        and all(word[:1].isupper() for word in words)
        and not any(word.casefold() in FUNCTION_WORDS for word in words)
    ):
        # An author glued to two affiliations ("Shehzaad Dhuliawala
        # Meta AI & ETH Zurich") is name-shaped like a concept list,
        # but the ampersand joining acronym-bearing organizations
        # after several capitalized name tokens is affiliation
        # evidence, not a heading: requiring translation rejected
        # the model's correct echo and failed the whole paper. A
        # title ("Attention & Transformers in NLP") has too few
        # capitalized tokens before the ampersand to qualify.
        before_ampersand = plain.split("&", 1)[0] if "&" in plain else ""
        if (
            len(re.findall(r"[^\W\d_]+", before_ampersand, flags=re.UNICODE)) >= 3
            and any(word.isupper() and len(word) >= 2 for word in words)
            and not any(word.casefold() in HEADING_WORDS for word in words)
        ):
            return "affiliation"
        return "name_sequence"
    return None


_PRESERVE_EVIDENCE = frozenset(
    {
        "reference",
        "code",
        "no_prose",
        "annotation",
        "proceedings_masthead",
        "author_fragment",
    }
)
_UNSET = object()  # evidence=None is a real classification, not "not computed"


def _preserve_source_content(text: str, layout_label: str = "", evidence=_UNSET) -> bool:
    """Rows withheld from the model entirely, by policy or by content.

    Only objective non-prose, code, and bibliographic references are
    withheld. Everything else reaches the model; whether an unchanged
    result is acceptable is decided afterwards by retention evidence,
    so a classification error can no longer skip prose silently.
    """
    if evidence is _UNSET:
        evidence = _retention_evidence(text, layout_label)
    return evidence in _PRESERVE_EVIDENCE


_NAME_PARTICLES = frozenset(
    {"van", "von", "de", "der", "den", "ter", "le", "di", "du", "la", "bin", "ibn"}
)

# Volume(issue):pages apparatus, shared by every bibliography
# shape that reads it instead of three drifting copies. The issue
# may be a range ("13(5-6):69-117") or a word ("(suppl)"), and
# when every number hides behind a protection marker only the
# punctuation skeleton remains -- with the issue-range dash still
# visible ("( - ): –"). Those are the same evidence in the
# structured row and in pdf_unicode; separate copies drifted
# until an entry whose issue was a range matched neither. The
# parenthesised issue is required where the conjunction is only
# author segment + title, because a bare "12:30" is a time or a
# ratio in body prose; shapes that also require a year may read
# the bare volume:pages form.
_VOLUME_ISSUE_PAGES = re.compile(
    r"\b\d{1,3}\s*"
    r"\(\s*(?:\d{1,3}(?:\s*[-–]\s*\d{1,3})?|\w+)\s*\)"
    r"\s*:\s*\d+(?:\s*[-–]\s*\d+)?"
)
_VOLUME_PAGES = re.compile(
    r"\b\d{1,3}\s*"
    r"(?:\(\s*(?:\d{1,3}(?:\s*[-–]\s*\d{1,3})?|\w+)\s*\))?"
    r"\s*:\s*\d+(?:\s*[-–]\s*\d+)?"
)
_VOLUME_ISSUE_PAGES_SKELETON = re.compile(
    r"\(\s*[-–]?\s*\)\s*:\s*[–-]"
    # Without an issue, the hidden volume:pages leaves only the
    # comma-colon-dash skeleton ("J. Mach. Learn. Res., : – ,July .").
    r"|,\s*:\s*[–-]\s*,"
)


def _is_author_list_year_reference(plain: str) -> bool:
    """Recognize ``First Last, First Last, and First Last. Year. Title. Venue``.

    This is the dominant ACL/NAACL/NeurIPS bibliography shape. It carries
    no ``Surname, I.`` initials, so the surname-initial pattern below
    misses it entirely: in a full-paper run 33 of 34 reference entries
    reached the model, were correctly kept in English, then failed the
    Han completeness gate, paragraph repair, and sentence decomposition
    in turn -- the author list itself is the echoed first piece. A row
    is a reference only when the segment before the year is exclusively
    name-shaped tokens and the tail carries publication evidence, so
    body prose that merely mentions authors and a year still translates.
    """
    match = re.match(r"^(.{3,700}?)\.\s+((?:18|19|20)\d{2}[a-z]?)\.\s+(.+)$", plain)
    if match is None:
        return False
    authors, tail = match.group(1), match.group(3)
    if not _is_author_list(authors):
        return False
    publication = re.search(
        r"proceedings|journal|conference|workshop|symposium|transactions|"
        r"arxiv|technical report|preprint|thesis|press|association|"
        r"advances in|lecture notes|springer|\bpages?\b|\bvolume\b|"
        r"\bvol\.|\bpp\.|\bacm\b|\bieee\b|\bnist\b",
        tail,
        re.IGNORECASE,
    )
    venue_acronym = re.search(r"\bIn\s+(?:the\s+)?[A-Z][\w-]{1,30}\b", tail)
    numbered = _VOLUME_PAGES.search(tail)
    return bool(publication or venue_acronym or numbered)


def _is_author_title_venue_reference(plain: str) -> bool:
    """Recognize ``Authors. Title. In VENUE, YEAR.`` (ICLR bibliography).

    The year closes the entry instead of following the authors, so the
    author-year shape above misses it: in a full-paper run four such
    entries on one bibliography page reached the model while their
    neighbours were retained, their titles were translated and author
    names kept, and the final unchanged-English check then rejected
    the author-name run. Venue and year often arrive hidden behind
    protection markers, leaving ``In , .`` / ``arXiv preprint , b.``
    after marker stripping; both forms are publication evidence only
    behind an exclusively name-shaped author segment.
    """
    match = re.match(r"^(.{3,700}?)\.\s+(.+)$", plain)
    if match is None:
        return False
    authors, tail = match.group(1), match.group(2)
    if "," not in authors and " and " not in authors:
        return False
    if not _is_author_list(authors):
        return False
    return bool(
        re.search(
            # Question-mark titles ("... Going Beyond Kernels? In
            # NeurIPS, 2019.") end the title segment just as a
            # period does.
            r"[.?!]\s+In\s*(?:[A-Z][\w&'’.-]*(?:\s+[\w&'’.-]+){0,8})?\s*,\s*"
            r"(?:(?:18|19|20)\d{2}[a-z]?)?"
            r"(?:\s*\.\s+Full\s*version\s*available\s*at\b.*|\s*\.?)$",
            tail,
        )
        or re.search(
            r"\.\s+arXiv\s+(?:preprint\s+)?(?:arXiv:\s*[\d.]+)?\s*,\s*"
            r"(?:(?:18|19|20)\d{2})?[a-z]?\s*\.?$",
            tail,
            re.IGNORECASE,
        )
    )


def _author_segment_ok(segment: str, *, leading_fragment: bool = False) -> bool:
    """One comma/and-joined segment of exclusively name-shaped tokens.

    Shared by whole author lists and bibliography fragments cut
    mid-name; the two differ only in which lowercase debris is
    tolerated. A name split by a style/formula placeholder
    ("Lo{v3}ıc Barrault") leaves a short lowercase tail fragment
    after a short token; a fragment row additionally may *start*
    with surname debris ("eet Singh"). Any other lowercase prose
    token disqualifies the segment.
    """
    tokens = segment.split()
    if not 1 <= len(tokens) <= 5:
        return False
    for index, token in enumerate(tokens):
        base = token.strip(".'’")
        if not base:
            return False
        if base.islower() and (
            (leading_fragment and (index == 0 or len(base) <= 4))
            or (
                index
                and (
                    (len(tokens[index - 1].strip(".'’")) <= 3 and len(base) <= 4)
                    or len(base) <= 3
                    or re.fullmatch(r"[A-Z]", tokens[index - 1].strip(".'’"))
                )
            )
        ):
            continue
        if base.casefold() in _NAME_PARTICLES or base.casefold() in {"et", "al"}:
            continue
        if re.fullmatch(r"[A-Z](?:\.-[A-Z])?", base):
            continue
        if re.fullmatch(r"(?:[A-Z]\.)+(?:-[A-Z]\.)*", token):
            continue
        # Capitalized, hyphenated-capitalized, or glued/mixed-case
        # names (McCann, LeCun, DokookChoe, Loıc).
        if re.fullmatch(r"[^\W\d_][\w'’`]*(?:-[^\W\d_][\w'’`]*)*-?", base) and base[:1].isupper():
            continue
        return False
    return True


def _is_author_list(authors: str) -> bool:
    """Exclusively name-shaped tokens: an author segment, not prose."""
    if re.search(r"[.!?;:]", re.sub(r"\b[A-Z]\.", "", authors)):
        return False
    names = re.split(r",\s*(?:and\s+)?|\s+and\s+", authors)
    if not names or len(names) > 30:
        return False

    # Extraction can cut an entry mid-surname, leaving short debris
    # as the first segment ("ta, and Kaiming He. Non-local neural
    # networks. In CVPR, 2018."). The marker-hidden form of the same
    # entry was retained as a title fragment while the visible
    # venue/year form reached the model and was translated over the
    # retained neighbours, so both serializations must agree: a
    # leading segment that starts with a short lowercase fragment
    # gets the same tolerance _is_author_list_fragment already
    # applies. Every caller still requires publication apparatus or
    # a title stump after the segment.
    def segment_ok(index: int, name: str) -> bool:
        first = name.split()[:1]
        leading = bool(
            index == 0 and first and first[0].islower() and len(first[0].strip(".'’")) <= 4
        )
        return _author_segment_ok(name, leading_fragment=leading)

    if not all(segment_ok(index, name) for index, name in enumerate(names)):
        return False
    # A glued name ("ZeyuanAllen-Zhu", "YuanzhiLi") is several name
    # words with their spaces lost to extraction; its internal
    # capital transitions are the multi-token evidence.
    if any(len(name.split()) >= 2 or re.search(r"[a-z][A-Z]", name) for name in names):
        return True
    # Inverted bibliography names ("Povey, Daniel, Zhang, Xiaohui,
    # and Khudanpur, Sanjeev") split into single-token surname/given
    # pairs, so no segment is multi-token; the even pairing behind
    # commas is the evidence. An odd single-word list ("Precision,
    # Recall, and Accuracy") is a concept list, not authors. Every
    # caller still requires publication apparatus or a title stump
    # after the segment, so a paired concept list in body prose
    # does not become a reference on this evidence alone.
    return "," in authors and len(names) >= 2 and len(names) % 2 == 0


def _is_author_list_fragment(plain: str) -> bool:
    """Author-shaped list fragment cut from a row by extraction.

    BabelDOC can split a reference entry across rows at arbitrary
    points, leaving a row that is only author names, truncated at an
    edge ("Jacob Devlin, Ming-Wei Chang, Kenton Lee, and K", "eet
    Singh, Julian Michael, Felix Hill, Ome"). This shape is not
    bibliography evidence: a capitalized concept list can have the
    same form. Callers use it to require translation unless a separate
    document-structure check proves the row belongs to References.
    """
    if re.search(r"\d", plain):
        return False
    if re.search(r"[.!?;:]", re.sub(r"\b[A-Z]\.", "", plain)):
        return False
    segments = re.split(r",\s*(?:and\s+)?|\s+and\s+", plain.strip().rstrip(","))
    if len(segments) < 3:
        return False
    if not all(
        _author_segment_ok(segment, leading_fragment=index == 0)
        for index, segment in enumerate(segments)
    ):
        return False
    return sum(len(segment.split()) >= 2 for segment in segments) >= 2


def _is_capitalized_phrase_list(plain: str) -> bool:
    """A comma/and-separated title-case list is prose absent provenance.

    Personal names and descriptive phrases share this surface form;
    neither reading is safe as retention evidence. When structural
    bibliography membership is unavailable, send the list for
    translation instead of guessing from its vocabulary.
    """
    cleaned = re.sub(r"\b[A-Z]\.", " ", plain)
    if re.search(r"[.!?;:]", cleaned):
        return False
    segments = re.split(r",\s*(?:and\s+)?|\s+and\s+", plain.strip().rstrip(","))
    if len(segments) < 2:
        return False
    for segment in segments:
        words = re.findall(r"[^\W\d_]+", segment, flags=re.UNICODE)
        if not words or not all(word.istitle() or word.isupper() for word in words):
            return False
    return True


def _is_author_title_year_reference(plain: str) -> bool:
    """Recognize ``Authors. Title, YEAR.`` (plain natbib bibliography).

    Neither the author-year shape (year after the authors) nor the
    author-title-venue shape (``In VENUE, YEAR``) matches an entry
    that ends with a bare comma-year. Unrecognized, the model
    translates the title, keeps the author names, and may complete
    the entry from memory with an identifier the source never
    contained, which the identifier gate then rightly rejects. The
    year may hide behind a protection marker, leaving ``Title, .``
    or ``Title, a.`` after marker stripping; both tails count only
    behind an exclusively name-shaped author segment, and a tail
    that opens like a body sentence ("We study ...") is prose.
    """
    # Author initials contain periods, so every ". " boundary is a
    # candidate author/title split, not just the first.
    for boundary in re.finditer(r"\.\s+", plain):
        authors = plain[: boundary.start()]
        if not 3 <= len(authors) <= 700:
            continue
        if "," not in authors and " and " not in authors:
            continue
        if not _is_author_list(authors):
            continue
        tail = re.match(
            r"^(.+?),\s*(?:(?:18|19|20)\d{2}[a-z]?|[a-z])?\.?$",
            plain[boundary.end() :],
        )
        if tail is None:
            continue
        title = tail.group(1)
        title_words = re.findall(r"[^\W\d_]+", title, flags=re.UNICODE)
        if len(title_words) < 2:
            continue
        if title_words[0].casefold() in {"we", "our", "this", "these", "it", "they"}:
            continue
        # A second sentence boundary makes the tail body prose, not a
        # title; a colon is ordinary title punctuation.
        if re.search(r"[.!?]\s", re.sub(r"\b[A-Z]\.", "", title)):
            continue
        return True
    return False


def _is_author_title_publication_reference(plain: str) -> bool:
    """Recognize ``Authors. Title. <publication tail>`` entries.

    The venue shape above requires the entry to end ``In VENUE,
    YEAR.``; entries that continue with pages, a DOI, a URL, or an
    arXiv identifier (``... Networks. arXiv:2011.14522 [cond-mat]
    May 2021. URL ...``, ``... need. In Proceedings of ..., pp.
    6000-6010, 2017.``, ``... learning. CoRR, abs/1709.00103,
    2017.``) reached the model, which translated the title, kept the
    names, and could write a protected identifier literally beside
    its marker, failing the identifier gate. The evidence is the
    conjunction: an exclusively name-shaped author segment, a title
    segment that does not open like a body sentence, and a tail
    that opens with or contains publication apparatus (proceedings,
    pages, DOI, URL, arXiv). Body prose after an author mention
    ("... Lee. Translation quality improves. In this paper ...")
    has no such apparatus and stays translatable.
    """
    for boundary in re.finditer(r"\.\s+", plain):
        authors = plain[: boundary.start()]
        if not 3 <= len(authors) <= 700:
            continue
        if "," not in authors and " and " not in authors:
            continue
        if not _is_author_list(authors):
            continue
        rest = plain[boundary.end() :]
        title_end = re.search(r"\.\s+", rest)
        if title_end is None:
            continue
        title, tail = rest[: title_end.start()], rest[title_end.end() :]
        title_words = re.findall(r"[^\W\d_]+", title, flags=re.UNICODE)
        if len(title_words) < 2:
            continue
        if title_words[0].casefold() in {"we", "our", "this", "these", "it", "they"}:
            continue
        if re.search(r"[.!?]\s", re.sub(r"\b[A-Z]\.", "", title)):
            continue
        if re.match(
            r"(?:arXiv\b|CoRR\b|pp\.|URL\b|doi:|Full\s*version\s*available\s*at\b)",
            tail,
        ):
            return True
        if (
            _VOLUME_ISSUE_PAGES.search(tail)
            or _VOLUME_ISSUE_PAGES_SKELETON.search(tail)
            or re.search(
                r"\bpp\.|\bdoi:\s*10\.|https?://|\barXiv:|\bproceedings of\b|"
                r"\bconference on\b|\bjournal (?:of|on)\b|\bvolume\b",
                tail,
                re.IGNORECASE,
            )
        ):
            return True
        if re.match(r"In\s+(?:the\s+)?(?:\d{4}\s+)?[A-Z]", tail) and re.search(
            r"proceedings|conference|journal|workshop|symposium|association|"
            r"lecture notes|\bpp\.|\bvolume\b|\bieee\b|\bacm\b|"
            r"\b(?:18|19|20)\d{2}\b",
            tail,
            re.IGNORECASE,
        ):
            return True
    return False


_REFERENCE_APPARATUS = re.compile(
    r"\bpp\.\s*[–,-]"
    r"|\bpp\.\s*\d"
    r"|\bIn Proceedings of\b"
    r"|\barXiv preprint\s*,"
    # An arXiv identifier, a DOI, or a URL tail is publication
    # apparatus body prose does not carry as a row tail; entries
    # split before their author segment leave exactly this behind
    # ("insic Dimensionality ... arXiv:2012.13255 [cs], December
    # 2020. URL http://arxiv.org/abs/2012.13255.").
    r"|\barXiv:\s*\d{4}\.\d{4,5}\b"
    r"|\bURL\s+https?://"
    r"|\bdoi:\s*10\.\d+/"
    r"|\b(?:cs|stat|math|cond-mat)\s+"
    r"(?:January|February|March|April|May|June|July|August|"
    r"September|October|November|December)\b"
    r"|\bJournal (?:on|of)\b[^.]*,\s*\(\s*[-–]?\s*\)\s*:\s*[–-]"
    # Hidden volume:pages skeleton ("Res., : – ,July .").
    r"|,\s*:\s*[–-]\s*,"
    r"|\bIn [A-Z][A-Za-z&' ]{2,40},\s*[–-]\s*,"
)
_BODY_SEGMENT_OPENERS = {
    "we",
    "our",
    "this",
    "these",
    "it",
    "they",
    "however",
    "therefore",
    "finally",
    "first",
    "second",
}


def _is_reference_continuation_fragment(plain: str, layout_label: str = "") -> bool:
    """Bibliography entry cut across rows, leaving its publication tail.

    Extraction splits reference entries at arbitrary points, so a row
    can begin mid-surname or mid-title (``achini. The webnlg
    challenge: ...``, ``aining of Deep Bidirectional Transformers
    ... cs May b. : .``, ``cond-mat May . : .``) with no author
    segment for the whole-entry shapes above to recognize. Sent to
    the model, such a fragment invites completion from memory -- an
    arXiv identifier the source never contained -- which the
    identifier gate then rightly rejects, and repair and sentence
    decomposition fail the same way, failing coverage for the whole
    document. The evidence is a conjunction, not any single cue:
    publication apparatus that body prose does not carry as a row
    tail (hidden page ranges ``pp. –``, ``In Proceedings of``,
    ``arXiv preprint ,``, an arXiv category-and-month tail, a journal
    volume/pages shell, ``In <Venue> , – ,``), a row that starts as a
    continuation (lowercase fragment) or with an author segment, no
    body-prose segment opener, and entry-fragment length. A body row
    that merely cites a proceedings volume opens like prose and
    stays translatable, as do headings and captions.
    """
    if layout_label in TITLE_LABELS or layout_label.endswith("_caption"):
        return False
    if not 15 <= len(plain) <= 480 or "?" in plain:
        return False
    if _REFERENCE_APPARATUS.search(plain) is None:
        return False
    if re.search(r"\b(?:we|our)\b", plain, re.IGNORECASE):
        return False
    segments = [segment.strip() for segment in re.split(r"\.\s+", plain) if segment.strip()]
    for segment in segments:
        first = re.match(r"[^A-Za-z]*([A-Za-z]+)", segment)
        if first and first.group(1).casefold() in _BODY_SEGMENT_OPENERS:
            return False
        if re.match(r"In (?:this|the following|Section)\b", segment):
            return False
    if plain[:1].islower():
        return True
    boundary = plain.find(". ")
    return boundary > 0 and _is_author_list(plain[:boundary])


def _is_reference_title_fragment(text: str, layout_label: str = "") -> bool:
    """Bibliography row truncated inside the title, before any tail.

    The continuation-fragment shapes above need publication
    apparatus; a row cut earlier (``Zeyuan Allen-Zhu and Yuanzhi
    Li. Backwa``, ``Adina Williams, Nikita Nangia, and Samuel
    Bowman. A b``, ``-efficient fine-tuning for transformer-based
    masked language-models, .``) carries only an author segment and
    a title stump, or a title stump ending in the hidden-year
    ``, .`` / ``, a.`` shell. The model echoes such stumps as names,
    repair echoes again, and one stump fails coverage for the whole
    document. Evidence stays conjunctive: entry-fragment length, no
    body-prose opener, and either an exclusively name-shaped author
    segment followed by a short title stump that does not open like
    a body sentence, or a lowercase/hyphen continuation ending in
    the hidden-year shell. A complete body sentence after an author
    mention is longer, opens like prose, or ends in real punctuation
    and stays translatable.
    """
    if layout_label in TITLE_LABELS or layout_label.endswith("_caption"):
        return False
    # Same numbered-entry label the caller strips: pdf_unicode keeps
    # "[1]" literal where the structured input hides it behind a
    # placeholder, and the author segment must read identically.
    plain = re.sub(r"^\[\d{1,4}\]\s+", "", plain_text(text))
    if not 20 <= len(plain) <= 110 or "?" in plain:
        return False
    if re.search(r"\b(?:we|our)\b", plain, re.IGNORECASE):
        return False
    first_word = re.match(r"[^A-Za-z]*([A-Za-z]+)", plain)
    if first_word and first_word.group(1).casefold() in _BODY_SEGMENT_OPENERS | {"where", "see"}:
        return False
    # Title stump with the year hidden behind a marker: ", ." / ", a."
    if (plain[:1].islower() or plain.startswith("-")) and re.search(r",\s*(?:[a-z]\s*)?\.$", plain):
        # Stripping engine placeholders can create the same `, .` shell
        # as a hidden bibliography year. Trust that shell only when the
        # source contains no placeholders, or exactly one trailing value;
        # interior formula placeholders make this weak reference cue
        # ambiguous and the row must remain accountable as prose.
        source_without_style = re.sub(r"<[^>]*>", " ", text)
        placeholders = list(_ENGINE_PLACEHOLDER.finditer(source_without_style))
        if not placeholders:
            return True
        if len(placeholders) == 1 and re.search(
            r",\s*\{[vf]\d+\}\s*\.$", source_without_style, re.IGNORECASE
        ):
            return True
    for boundary in re.finditer(r"\.\s+", plain):
        authors = plain[: boundary.start()]
        title = plain[boundary.end() :]
        if not 3 <= len(authors) <= 120 or len(title) > 80:
            continue
        # A longer stump must be visibly truncated (no terminal
        # punctuation, lowercase tail word: "... online learning
        # and stochastic"); a complete short body sentence after an
        # author mention ends properly and stays translatable.
        if len(title) > 60 and (
            title.rstrip()[-1:] in ".!?" or not re.search(r"[a-zà-ÿ]$", title.rstrip())
        ):
            continue
        if "," not in authors and " and " not in authors:
            # A single-author stump ("William B. Dolan and Ch" cut
            # at the initial) needs the title itself visibly
            # truncated, or a body sentence after one name would
            # qualify.
            stump_words = re.findall(r"[A-Za-z]+", title)
            if not (
                1 <= len(stump_words) <= 3
                and (
                    title.rstrip().endswith("-")
                    or (len(stump_words[-1]) <= 3 and stump_words[-1][:1].isupper())
                )
            ):
                continue
        # A surname stump before "and <Name>" is extraction debris,
        # as in the author-list fragment shape.
        author_candidate = re.sub(r"^[a-z]{1,3}\s+and\s+", "", authors)
        if not _is_author_list(author_candidate):
            continue
        title_words = re.findall(r"[^\W\d_]+", title, flags=re.UNICODE)
        if not 1 <= len(title_words) <= 8:
            continue
        if title_words[0].casefold() in _BODY_SEGMENT_OPENERS:
            continue
        # A title stump is truncated or title-cased; a lowercase
        # verb phrase after the names is body prose.
        if title[:1].isupper() or title_words[0].casefold() in {"a", "an", "the"}:
            return True
    return False


def is_acm_citation(text: str) -> bool:
    """ACM may set the citation heading separately and wrap the DOI."""
    return bool(
        re.fullmatch(
            r"(?:ACM Reference Format: .+?|[A-Z][\w.-]+ [\w∗*.-]+, .+?, and [^:]+?)"
            r"\b(?:19|20)\d{2}\. .+?\bIn Proceedings of .+?"
            r"\d+ pages\. https?:\s*//doi\.org/10\.1145/\d+\.\s*\d+",
            " ".join(text.split()),
        )
    )


def _is_bibliographic_reference(text: str, layout_label: str = "") -> bool:
    plain = plain_text(text)
    if is_acm_citation(plain):
        return True
    # Extraction glues the author conjunction to its neighbours
    # ("ZhuandYuanzhi", ", andNandodeFreitas"); restore it so the
    # author-segment shapes below see the same entry in the batch
    # input and in the flattened pdf_unicode, whose spacing differs.
    plain = re.sub(r"([a-z])and([A-Z])", r"\1 and \2", plain)
    plain = re.sub(r"(?<=[,\s])and([A-Z])", r"and \1", plain)
    # A numbered entry's "[12]" label is bibliography apparatus, and
    # the two serializations disagree on it: the structured input
    # hides it behind a formula placeholder (stripped above) while
    # pdf_unicode keeps it literal. Without stripping, the same
    # author-list line is a reference in routing and prose at the
    # coverage gate, which then fails the whole paper for the echo
    # routing itself produced. The shapes below still require an
    # exclusively name-shaped segment plus publication evidence, so
    # a bracketed citation opening body prose stays translatable.
    plain = re.sub(r"^\[\d{1,4}\]\s+", "", plain)
    if _is_reference_continuation_fragment(plain, layout_label):
        return True
    if _is_reference_title_fragment(text, layout_label):
        return True
    if len(plain) < 50:
        return False
    # plain_text already rejoined line-break hyphenation.
    dehyphenated = plain
    if _is_author_list_year_reference(dehyphenated):
        return True
    if _is_author_title_venue_reference(dehyphenated):
        return True
    if _is_author_title_year_reference(dehyphenated):
        return True
    if _is_author_title_publication_reference(dehyphenated):
        return True
    # A whole bibliography column can arrive as one row: many entries,
    # each with its own author list, year, and venue. No single-entry
    # pattern matches, so the column reached the model, stayed English
    # (correctly), and then failed the final unchanged-English check
    # because no retained row covered it. Density is the evidence:
    # body prose does not carry four years, four venue mentions, and
    # three ", and <Author>" joins in one paragraph.
    if (
        len(re.findall(r"\b(?:18|19|20)\d{2}[a-z]?\b", dehyphenated)) >= 4
        and len(
            re.findall(
                r"\b(?:proceedings|conference|journal|arxiv|preprint|pages|advances in"
                r"|(?-i:In [A-Z]{2,10}, (?:19|20)\d{2}))\b",
                dehyphenated,
                re.IGNORECASE,
            )
        )
        >= 4
        and len(re.findall(r", and [A-Z]", dehyphenated)) >= 3
    ):
        return True

    surname = r"(?:[A-Za-z][A-Za-z'’.-]*\s+){0,2}[A-Z][A-Za-z'’.-]+"
    author = rf"{surname},\s*(?:[A-Z](?:\.-[A-Z]|-[A-Z])?\.\s*){{1,3}}"
    author_pattern = re.compile(rf"(?<![A-Za-z0-9]){author}")
    authors = author_pattern.match(plain)
    if authors is None:
        for authors in author_pattern.finditer(plain):
            prefix = plain[: authors.start()]
            has_reference_tail = re.search(
                r"\b(?:volume|vol\.?|pp\.?|proceedings|journal|review|pmlr)\b",
                prefix,
                re.IGNORECASE,
            )
            has_year = re.search(r"\b(?:18|19|20)\d{2}[a-z]?\b", prefix)
            if has_reference_tail and has_year:
                return True
        return False
    tail = plain[authors.end() :]
    has_year = bool(re.search(r"\b(?:18|19|20)\d{2}[a-z]?\b", tail))
    if not has_year:
        return bool(
            re.search(
                r"\b(?:in\s+)?proceedings of\b|\bjournal of\b|"
                r"\btransactions on\b|\bconference on\b",
                tail,
                re.IGNORECASE,
            )
        )
    named_publication = re.search(
        r"\b(?:journal|review|proceedings|conference|transactions|press|arxiv|preprint|"
        r"thesis|vol(?:ume)?|science|pp\.)\b",
        tail,
        re.IGNORECASE,
    )
    numbered_publication = _VOLUME_PAGES.search(tail)
    doi_or_url = re.search(r"\bdoi:\s*10\.|https?://", tail, re.IGNORECASE)
    return bool(named_publication or numbered_publication or doi_or_url)


_HEADING_CONNECTORS = frozenset({"and", "of", "the", "for", "in", "on", "with", "via", "to"})


def _is_section_heading(plain: str) -> bool:
    """Recognize numbered or vocabulary-based section headings.

    Title-case headings such as "3 Model Architecture" contain no lowercase
    prose word, so a prose-only rule classified them as untranslatable and
    accepted the model echoing them unchanged.
    """
    text = re.sub(r"\s+", " ", plain).strip()
    numbered = re.match(r"^(?:[A-Z]\.)?\d+(?:\.\d+)*[.)]?\s+(.+)$", text)
    candidate = numbered.group(1) if numbered else text
    words = re.findall(r"[A-Za-z][A-Za-z-]*", candidate)
    if not 1 <= len(words) <= 8 or len(candidate) > 80:
        return False
    if re.search(r"[.!?;:]", candidate):
        return False
    content_words = [word for word in words if word.casefold() not in _HEADING_CONNECTORS]
    if not content_words:
        return False
    if numbered:
        return all(
            word.istitle() or word.isupper() or word.casefold() in _HEADING_CONNECTORS
            for word in words
        )
    return all(word.casefold() in HEADING_WORDS for word in content_words)


def _should_translate(source: str, layout_label: str = "", evidence=_UNSET) -> bool:
    if layout_label == KEYWORD_LIST_LABEL:
        return True
    if evidence is _UNSET:
        evidence = _retention_evidence(source, layout_label)
    if evidence in _PRESERVE_EVIDENCE:
        return False
    if evidence in {"marked_name", "contact", "affiliation", "venue", "legal"}:
        # Strong bibliographic evidence (author name, affiliation,
        # contact, venue, legal notice) outranks the layout label:
        # BabelDOC labels single author names "title" on some first
        # pages, and requiring translation there rejected the model's
        # correct echo of the name as untranslated prose (real96/97
        # Attention). The row still reaches the model in the batch;
        # evidence only decides that an unchanged result may stand.
        # Weaker shape evidence (short_fragment, name_sequence) does
        # not outrank a heading reading: "3 Model Architecture" and
        # all-caps section headings remain required below.
        return False
    if evidence == "layout_abandon":
        # The layout engine already discarded this region (figure
        # interior, running head): its rows are legends and labels,
        # not prose the paper stands on. A capitalized legend
        # ("TL;DR Summarization Win Rate vs Reference") must not
        # outrank that structural evidence via the phrase-list
        # heuristic below and fail the whole paper when the model
        # returns it empty. The row still reaches the model; a valid
        # translation is used, an empty or echoed one retains source.
        return False
    if layout_label not in {
        "abandon",
        "author",
        "authors",
    } and _is_parenthetical_unit_label(source):
        # The unit/metric parenthetical makes the label required
        # prose: an echoed header ("Distortion (RMSE {v1})") is
        # repaired or fails coverage visibly, like any other
        # untranslated row, instead of standing as a name.
        return True
    plain = plain_text(source)
    if _is_author_list_fragment(plain) or _is_capitalized_phrase_list(plain):
        return True
    if layout_label in {"abstract", "summary"}:
        return True
    if _has_prose_context_around_negative_value(plain_text(source)):
        return True
    if any(
        word.casefold() in _PROSE_MARKERS
        for word in re.findall(r"[A-Za-zΑ-ωϐ-ϖ]+", plain_text(source))
    ):
        return True
    if evidence == "short_fragment":
        if _has_inline_annotation(source) or _is_pseudocode_instruction_line(source):
            return True
        if _is_split_residual_fragment(source):
            return True
        if _has_residual_word_joined_to_identifier(source):
            return True
        words = re.findall(r"[A-Za-z]{2,}", plain_text(source))
        if len(words) == 1 and words[0].casefold() in RESIDUAL_ENGLISH_WORDS:
            return True
    if (
        evidence is None
        and re.search(r"\{\s*v\s*\d+\s*\}", source)
        and _FORMULA_PROSE_CONNECTORS.search(plain_text(source))
    ):
        # Formula-only rows were already screened as no_prose. An
        # ambiguous placeholder beside a prose connector stays required
        # even when that formula leaves only one visible English word.
        return True
    if layout_label in TITLE_LABELS:
        return True
    if is_uppercase_heading(source):
        return True
    heading = re.sub(r"^[\s\d.()]+|[\s\d.()]+$", "", plain).casefold()
    if heading in COMMON_HEADINGS:
        return True
    if _is_section_heading(plain):
        return True
    if evidence:
        return False
    if _has_prose_context_around_unicode_minus(plain):
        return True
    words = re.findall(r"[A-Za-z]{2,}", plain)
    return len(words) >= 2 and (
        any(word.islower() for word in words) or bool(re.search(r"[.!?;:]", plain))
    )


@dataclass(frozen=True, slots=True)
class RowClassification:
    """The one classification of a row, computed a single time.

    Routing, validation, and the coverage gate each used to call the
    evidence, preserve, and should-translate checks separately --
    each re-running the full pattern suite, and each free to disagree
    when handed a different label or text form. Consumers now share
    this value.
    """

    evidence: str | None
    preserve: bool
    should_translate: bool


def classify_row(text: str, layout_label: str = "") -> RowClassification:
    evidence = _retention_evidence(text, layout_label)
    should_translate = _should_translate(text, layout_label, evidence=evidence)
    if evidence == "name_sequence":
        # This weak shape can describe either author names or a
        # title-cased concept list. Keep it translatable unless a
        # caller has separately established structural bibliography
        # membership (those rows are routed before classification).
        should_translate = True
    return RowClassification(
        evidence=evidence,
        preserve=evidence in _PRESERVE_EVIDENCE,
        should_translate=should_translate,
    )


_BIBLIOGRAPHY_HEADING = re.compile(
    r"(?:\d+(?:\.\d+)*\s+)?(?:references|bibliography)", re.IGNORECASE
)
# Small-caps headings extract with the initial letter split off
# ("R EFERENCES"); the squashed form is the same heading.
_BIBLIOGRAPHY_HEADING_SQUASHED = re.compile(
    r"(?:\d+(?:\.\d+)*)?(?:references|bibliography)", re.IGNORECASE
)
_SECTION_HEADING_WORDS = re.compile(
    r"^(?:appendix|acknowledg|ethics|limitations|broader impact|supplement)",
    re.IGNORECASE,
)
_SECTION_HEADING_NUMBERED = re.compile(
    r"^(?:[A-Z](?:\.\d+)+\.?|\d+(?:\.\d+)*\.?|[A-Z]\.?)\s+[A-Z][A-Za-z]"
)


def is_bibliography_heading(text: str) -> bool:
    plain = plain_text(text)
    return bool(
        _BIBLIOGRAPHY_HEADING.fullmatch(plain)
        or _BIBLIOGRAPHY_HEADING_SQUASHED.fullmatch(re.sub(r"\s+", "", plain))
    )


def is_section_heading_row(text: str, layout_label: str = "") -> bool:
    """A section heading by text shape, whatever its layout label.

    The layout engine does not always label an appendix or ethics
    heading as a title; when it does not, a bibliography region
    that closes only on title labels swallows the appendix and
    the coverage gate excuses its untranslated prose. Heading
    shape is the independent evidence: short, no sentence-final
    period, opening with a section word or a lettered/numbered
    section prefix. Reference fragments are excluded by the
    year, author-comma, and retention-evidence guards -- an
    author initial ("J. Smith") or a numbered entry must never
    close the region. A wrong close is fail-closed (later
    reference rows lose region evidence and face the gate);
    a missed close is the silent failure this exists to prevent.
    """
    plain = plain_text(text)
    words = plain.split()
    if not words or len(plain) > 90 or len(words) > 12 or plain.endswith("."):
        return False
    squashed = re.sub(r"\s+", "", plain)
    if _SECTION_HEADING_WORDS.match(plain) or _SECTION_HEADING_WORDS.match(squashed):
        return True
    # Back-matter headings that are whole phrases, not prefixes: a
    # reference title merely starting with the word must not close.
    if plain.casefold() in {"author contributions", "contributions", "funding"}:
        return True
    if not _SECTION_HEADING_NUMBERED.match(plain):
        return False
    # A bare letter prefix needs a real heading behind it: at
    # least three words, or a subsection number ("A.1. Datasets").
    if len(words) < 3 and not re.match(r"^(?:[A-Z]|\d+)(?:\.\d+)+", plain):
        return False
    if re.search(r"\b(?:19|20)\d{2}\b", plain) or plain.count(",") >= 2:
        return False
    # A citation bracket marks a table row or reference fragment,
    # never a heading ("37.52 StyleGAN [28]" is an appendix table
    # row on a real paper, read as a numbered heading).
    if re.search(r"\[\d+\]", plain):
        return False
    # Section numbers are small ordinals. A dotted prefix whose
    # components run large is a decimal table value that happens
    # to precede a capitalized cell, not a subsection number.
    prefix = words[0].rstrip(".")
    if re.fullmatch(r"\d+(?:\.\d+)+", prefix) and any(
        int(part) > 20 for part in prefix.split(".")
    ):
        return False
    return classify_row(text, layout_label).evidence != "reference"


_BARE_SECTION_PREFIX = re.compile(r"(?:[A-Z]|\d+(?:\.\d+)*)\.?")


def bibliography_close_at(
    lines: Sequence[tuple[int, str, float]], index: int
) -> int:
    """Lines consumed by a section heading at ``index``, else 0.

    Extraction can split a lettered appendix heading into a bare
    prefix line and a title line at the same font size ("A" /
    "Mathematical Derivations", both 12pt on a real paper whose
    References heading is also 12pt); neither line alone is
    heading-shaped, so the region never closed and swallowed the
    appendix. The pair, read as one heading, is.
    """
    _page, text, size = lines[index]
    if is_section_heading_row(text):
        return 1
    if not _BARE_SECTION_PREFIX.fullmatch(plain_text(text)):
        return 0
    if index + 1 >= len(lines):
        return 0
    next_page, next_text, next_size = lines[index + 1]
    if next_page != _page or abs(next_size - size) > 1.0:
        return 0
    combined = f"{plain_text(text)} {plain_text(next_text)}"
    return 2 if is_section_heading_row(combined) else 0


def bibliography_region(
    rows: Sequence[tuple[str, str]], *, initial_inside: bool = False
) -> list[bool]:
    """Mark rows inside a bibliography region, in document order.

    ``rows`` are (text, layout_label) pairs in reading order. A
    region opens after a References/Bibliography heading row and
    closes at the next section heading -- title-labelled, or
    heading-shaped when the layout engine mislabels it (appendix,
    ethics statement, acknowledgements); a second bibliography
    reopens it. The heading row itself, title rows, and captions
    are never members: headings and captions are prose wherever
    they sit.

    Membership is structural evidence independent of any row's text
    shape. It exists because extraction cuts reference entries at
    arbitrary points, and no per-row pattern can recognize every
    fragment without also matching body prose; the region can.
    ``initial_inside`` carries the region state into a row
    sequence that starts inside the bibliography -- a page
    selection whose heading sits on an earlier, unselected page,
    established by the worker from the full document -- so the
    selection is not judged as if its reference rows were body
    prose. Without it, rows before any heading are unmarked and
    per-row evidence remains their only authority.
    """
    region: list[bool] = []
    inside = initial_inside
    for text, layout_label in rows:
        if is_bibliography_heading(text):
            inside = True
            region.append(False)
            continue
        if inside and (layout_label in TITLE_LABELS or is_section_heading_row(text, layout_label)):
            inside = False
        region.append(
            inside and layout_label not in TITLE_LABELS and not layout_label.endswith("_caption")
        )
    return region


def bibliography_line_regions(
    lines: Sequence[tuple[int, str, float]],
) -> list[bool]:
    """Per-line bibliography membership from full-document lines.

    The one line-level region judgment: page spans and reference
    provenance both derive from it, so their evidence cannot
    diverge. A region opens after a References/Bibliography
    heading and closes at the next section heading sitting at a
    font size comparable to that heading -- the size guard is
    what keeps reference-entry fragments that merely look
    heading-shaped ("P. Benchmarking deep reinforcement
    learning..." at entry size on a real paper) and appendix
    table values from closing the region early. Heading lines
    themselves are never members.
    """
    regions: list[bool] = []
    opened_size: float | None = None
    index = 0
    while index < len(lines):
        _page, text, size = lines[index]
        if is_bibliography_heading(text):
            opened_size = size
            regions.append(False)
            index += 1
            continue
        if opened_size is not None:
            # A short heading-shaped line set at the References
            # heading's own size is a peer section heading
            # whatever its words ("Extra information" opening a
            # supplement before the lettered appendix, at the
            # same 12pt as References on a real NeurIPS paper):
            # word-shape rules alone never closed the region
            # there, and the supplement's first paragraph was
            # retained untranslated by provenance. Entry lines
            # sit below heading size; the year, comma, and
            # citation-bracket guards keep a numbered entry that
            # extraction set large from closing the region.
            if size >= opened_size - 0.5 and _is_peer_heading_line(text):
                opened_size = None
                regions.append(False)
                index += 1
                continue
            consumed = bibliography_close_at(lines, index)
            # A strong heading shape (section word, dotted
            # subsection number) closes at any size -- some
            # venues set appendix headings below the References
            # heading. A weak shape (single letter or integer
            # prefix, indistinguishable from an author initial
            # or a numbered entry) and a split heading pair need
            # heading size as corroboration.
            if consumed and (
                size >= opened_size - 1.0
                or (consumed == 1 and _is_strong_section_heading(text))
            ):
                opened_size = None
                regions.extend([False] * consumed)
                index += consumed
                continue
        regions.append(opened_size is not None)
        index += 1
    return regions


def _is_peer_heading_line(text: str) -> bool:
    plain = plain_text(text)
    words = plain.split()
    if not 2 <= len(words) <= 12 or len(plain) > 90 or plain.endswith("."):
        return False
    if not plain[0].isupper():
        return False
    if re.search(r"\[\d+\]|\b(?:19|20)\d{2}\b", plain) or "," in plain:
        return False
    return classify_row(text).evidence != "reference"


def _is_strong_section_heading(text: str) -> bool:
    plain = plain_text(text)
    squashed = re.sub(r"\s+", "", plain)
    if _SECTION_HEADING_WORDS.match(plain) or _SECTION_HEADING_WORDS.match(squashed):
        return True
    return bool(re.match(r"^(?:[A-Z]\.\d|\d+\.\d)", plain))


def bibliography_spans(
    lines: Sequence[tuple[int, str, float]],
) -> list[tuple[int, int | None]]:
    """Bibliography page spans from full-document text lines.

    ``lines`` are (page, text, font_size) in document order, as
    extracted before translation. Returns one (heading_page,
    closing_page) per bibliography -- a merged supplement often
    carries its own References after the appendix, and
    ``bibliography_region`` already reopens there, so the span
    evidence must too. closing_page is None when no later section
    heading closes the span. This is the worker's evidence for a
    page selection that starts inside a bibliography: the heading
    itself is outside the selection, so neither routing nor the
    coverage gate can derive the region from the selected rows
    alone. A second References heading closes the previous span
    at its own page and opens the next.
    """
    regions = bibliography_line_regions(lines)
    spans: list[tuple[int, int | None]] = []
    opened_page: int | None = None
    inside = False
    for (page, text, _size), member in zip(lines, regions, strict=True):
        if is_bibliography_heading(text):
            if opened_page is not None:
                spans.append((opened_page, page))
            opened_page = page
            inside = True
            continue
        if inside and not member and opened_page is not None:
            spans.append((opened_page, page))
            opened_page = None
            inside = False
    if opened_page is not None:
        spans.append((opened_page, None))
    return spans


def bibliography_selection_state(
    spans: Sequence[tuple[int, int | None]], start_page: int, end_page: int
) -> tuple[bool, bool]:
    """(initial_inside, only_selection) for a page selection.

    ``initial_inside`` carries the region state into a selection
    starting past a References heading; starting on the heading
    page itself needs no carry -- the heading row is in the
    selection and opens the region there. ``only_selection`` is
    the stronger routing fact: the whole selection lies inside
    one span, before any closing section heading page, so every
    non-heading row is a reference row. A selection crossing a
    closing heading keeps the carry but not the routing fact.
    """
    for heading_page, closing_page in spans:
        if start_page > heading_page and (closing_page is None or start_page < closing_page):
            return True, closing_page is None or end_page < closing_page
    return False, False


# --- Engine row protocol -------------------------------------------------
# Rows arrive from BabelDOC as JSON inside its prompt; the adapter and
# the output inspection must read the same rows the same way, so the
# parsing and the row-level judgments live with classification rather
# than in the engine adapter (inspection must not import the adapter).

_INPUT_ROWS_DELIMITER = "## Here is the input:"
_FORMULA_PLACEHOLDER = re.compile(r"\{\s*v\s*\d+\s*\}", re.IGNORECASE)
_ENGINE_LAYOUT_PLACEHOLDER = re.compile(
    r"\{\s*v\s*\d+\s*\}|<style\s+id\s*=\s*['\"]\s*\d+\s*['\"]\s*>|</style\s*>",
    re.IGNORECASE,
)


def normalize_text(value: str) -> str:
    """Canonical form for comparing row/term text across modules."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", value)).strip().casefold()


def paragraph_input(prompt: str) -> tuple[str, list[dict], str] | None:
    """Read BabelDOC's trailing paragraph array by schema, not its prose instructions."""
    positions = []
    cursor = 0
    while (position := prompt.find(_INPUT_ROWS_DELIMITER, cursor)) >= 0:
        positions.append(position)
        cursor = position + len(_INPUT_ROWS_DELIMITER)
    for position in reversed(positions):
        suffix = prompt[position + len(_INPUT_ROWS_DELIMITER) :]
        candidate = suffix.lstrip()
        leading = len(suffix) - len(candidate)
        try:
            rows, consumed = json.JSONDecoder().raw_decode(candidate)
        except json.JSONDecodeError:
            continue
        if candidate[consumed:].strip() or not isinstance(rows, list) or not rows:
            continue
        ids = []
        for row in rows:
            if (
                not isinstance(row, dict)
                or type(row.get("id")) is not int
                or row["id"] < 0
                or not isinstance(row.get("input"), str)
            ):
                break
            ids.append(row["id"])
        else:
            if len(ids) == len(set(ids)):
                return prompt[:position], rows, suffix[:leading]
    return None


def layout_label(row: dict) -> str:
    value = row.get("layout_label")
    return value.strip().casefold() if isinstance(value, str) else ""


def terminal_formula_prose_source(source: str) -> str | None:
    """Return prose before BabelDOC's terminal formula block, if it has one."""
    markers = list(_FORMULA_PLACEHOLDER.finditer(source))
    if not markers:
        return None
    suffix = source[markers[-1].end() :]
    suffix = re.sub(r"<[^>]*>", " ", _FORMULA_PLACEHOLDER.sub(" ", suffix))
    if re.search(r"[A-Za-z]{2,}", suffix):
        return None
    prefix = source[: markers[0].start()]
    prefix = re.sub(r"<[^>]*>", " ", _FORMULA_PLACEHOLDER.sub(" ", prefix))
    return prefix if re.search(r"[A-Za-z]{2,}", prefix) else None


def preserve_document_label(text: str, label: str, labels: set[str]) -> bool:
    plain = plain_text(text)
    normalized = normalize_text(plain)
    if label == "title":
        author_name = re.sub(r"[0-9¹²³⁴⁵⁶⁷⁸⁹∗*†‡§¶]+$", "", normalized).strip()
        return author_name in labels and is_author_line(text, allow_single=True)
    return normalized in labels


def title_fragment_context(rows: list[dict]) -> tuple[list[dict], set[int]]:
    """Contexts for titles BabelDOC split across two visual rows.

    Only a split title needs unit translation: its fragments must be
    translated together and the result distributed back across the
    layout. A single title-labelled row (the paper title, a section
    heading) is an ordinary batch row -- it shares the paragraph
    request with its neighbouring prose, which also gives it the
    context and glossary terms the isolated request lacked. Sending
    every heading as its own title/abstract-shaped request cost 31 of
    146 requests on the BERT full-paper run, and its field-level Han
    heuristic rejected faithful concise headings ("5 Ablation Studies"
    -> "5 消融研究") that the title-label paragraph rule accepts, so
    failures fell back to the paragraph path anyway. The coverage gate
    is unchanged: ``_should_translate`` requires title-labelled rows
    independently of this routing.
    """
    contexts = []
    required_ids: set[int] = set()
    for prefix_row, title_row in zip(rows, rows[1:], strict=False):
        if layout_label(prefix_row) != "fallback_line" or layout_label(title_row) != "title":
            continue
        prefix = prefix_row["input"]
        continuation = title_row["input"]
        if _ENGINE_LAYOUT_PLACEHOLDER.search(prefix) or _ENGINE_LAYOUT_PLACEHOLDER.search(
            continuation
        ):
            continue
        if re.search(r"\s$", prefix) or not re.match(r"[a-z]", continuation):
            continue
        if not re.search(r"[A-Za-z]{2,}$", prefix):
            continue
        _, markers = protect(prefix + continuation, secrets.token_hex(8))
        if markers:
            continue
        contexts.append(
            {
                "ids_in_reading_order": [prefix_row["id"], title_row["id"]],
                "source_title": prefix + continuation,
            }
        )
        required_ids.update((prefix_row["id"], title_row["id"]))
    return contexts, required_ids
