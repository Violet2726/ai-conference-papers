"""Match normalized source spans and attribute fragments to the reference region."""

import unicodedata

from scisvc.classification.surface import plain_text
from scisvc.text_shape import ENGINE_PLACEHOLDER_PATTERN, MARKER_PATTERN


def _seam_span_matches(key: str, text: str, max_gap: int) -> dict[int, tuple[int, int]]:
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
            piece for segment in segments for piece in ENGINE_PLACEHOLDER_PATTERN.split(segment)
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
        return bool(_seam_span_matches(key, joined, self._SEAM_GAP_MAXIMUM))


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
    return "".join(character for character in normalized.casefold() if character.isalnum())
