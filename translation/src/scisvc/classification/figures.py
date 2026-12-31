"""Attribute text to figures using page geometry and document occurrences."""

import re
import threading
from collections import Counter
from collections.abc import Iterable, Sequence

from scisvc.classification.provenance import _seam_span_matches, bibliography_row_key
from scisvc.classification.surface import (
    KEYWORD_LIST_LABEL,
    TITLE_LABELS,
    plain_text,
)
from scisvc.text_shape import ENGINE_PLACEHOLDER_PATTERN, MARKER_PATTERN
from scisvc.vocabulary import FUNCTION_WORDS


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
    value = plain_text(text).strip()
    words = re.findall(r"[A-Za-z]+", value)
    # A short instruction can fill just one line. Require sentence
    # punctuation as well as grammatical words before claiming it.
    minimum = 6 if value.endswith((".", "!", "?")) else 8
    if len(words) < minimum:
        return False
    function_words = sum(word.casefold() in FUNCTION_WORDS for word in words)
    return function_words >= 2


PANEL_DESIGNATOR = re.compile(r"^\s*\(?[A-Za-z0-9]{1,3}\)(?=\s|$)")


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
    value = plain_text(text)
    match = PANEL_DESIGNATOR.match(value)
    if not match:
        return False
    return len(re.findall(r"[A-Za-z]{2,}", value[match.end() :])) >= 2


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
            [key for key in page_keys if key] for page_keys in document_page_line_keys
        ]
        if self._document_page_line_keys:
            document_line_keys = [
                key for page_keys in self._document_page_line_keys for key in page_keys
            ]
            document_text = "\n".join(document_line_keys)
        self._document_line_counts = Counter(key for key in document_line_keys if key)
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
        self.fixed_artwork: dict[int, set[tuple[float, ...]]] = {}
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
            page for page, counts in enumerate(self._document_page_line_counts) if counts == target
        ]
        if not exact:
            target_total = sum(target.values())
            scored = sorted(
                (
                    sum((target & counts).values()) / max(target_total, sum(counts.values())),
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
                    page: {bibliography_row_key(line) for line in self._lines_by_page.get(page, [])}
                    for page in candidates
                }
            scores = {
                page: sum(key in registered[page] for key in matched_keys) for page in candidates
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
                piece for segment in segments for piece in ENGINE_PLACEHOLDER_PATTERN.split(segment)
            ]
            # Every long segment must prove, as in the
            # bibliography segment proof: one proven segment
            # beside a long unproven one is figure text joined
            # to prose, and the prose must still translate.
            long_keys = [
                segment_key
                for segment_key in (bibliography_row_key(segment) for segment in segments)
                if len(segment_key) >= self._SPAN_MINIMUM
            ]
            if not long_keys:
                return False
            if page_number is not None and all(
                self._proves_key_on_page(segment_key, page_number) for segment_key in long_keys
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

    Captions, titles and explicit steps are prose wherever they sit and always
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
        and layout_label not in {KEYWORD_LIST_LABEL, "list_item", "table_cell"}
    ):
        return False
    if page_number is None or isinstance(page_number, int):
        return provenance.proves_figure_row(source, page_number)
    pages = tuple(page_number)
    if not pages:
        return provenance.proves_figure_row(source)
    return all(provenance.proves_figure_row(source, page) for page in pages)
