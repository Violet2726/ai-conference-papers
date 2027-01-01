"""Decide whether a rendered paper has a usable majority of translated prose."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from scisvc.text_shape import RICH_TAG_PATTERN

from .fidelity import han_sequence

# A font's unmapped leading glyph appears as a CID in the engine and
# a symbol in the publisher PDF. Never remove CIDs inside the prose.
_LEADER = re.compile(r"^\(cid:\d+\)")


def _compact(text: str) -> str:
    return "".join(unicodedata.normalize("NFKC", text).split())


def _locate_blocks(blocks):
    """Match one complete, contiguous run, including punctuation and digits."""
    pieces = [_compact(text) or "\0" for text in blocks]
    text = "".join(pieces)
    boundaries = {0: 0}
    pos = 0
    for i, part in enumerate(pieces, 1):
        pos += len(part)
        boundaries[pos] = i

    def locate(needle, symbol):
        start = text.find(needle)
        if start < 0 or text.find(needle, start + 1) >= 0:
            return None
        end = start + len(needle)
        glyph = ""
        if symbol:
            if start == 0 or unicodedata.category(text[start - 1]) != "So":
                return None
            start -= 1
            glyph = text[start]
        if start not in boundaries or end not in boundaries:
            return None
        return range(boundaries[start], boundaries[end]), glyph

    return locate


def tracked_spans(pairs, sources, outputs):
    """Locate whole tracked pairs in both printed streams. Evidence stays in memory."""
    left, right = _locate_blocks(sources), _locate_blocks(outputs)
    spans = []
    for source, target in pairs:
        src = _compact(source)
        dst = _compact(RICH_TAG_PATTERN.sub("", target))
        symbol = _LEADER.match(src)
        if symbol:
            if not dst.startswith(symbol[0]):
                continue
            src, dst = src[symbol.end() :], dst[symbol.end() :]
        # A short recurring label, name or number cannot identify the paragraph.
        if len(_text_key(src)) < 18 or len(han_sequence(dst)) < 4:
            continue
        a, b = left(src, symbol), right(dst, symbol)
        if a and b and a[1] == b[1]:
            spans.append((a[0], b[0]))
    # Do not let two different rows claim the same printed block.
    used_src = Counter(i for src, _ in spans for i in src)
    used_dst = Counter(i for _, dst in spans for i in dst)
    for src, dst in spans:
        if all(used_src[i] == 1 for i in src) and all(used_dst[i] == 1 for i in dst):
            yield src, dst


def _text_key(value: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKC", value).casefold() if c.isalnum())


def _pages_for_fragment(fragment: str, pages: list[str]) -> set[int]:
    """Locate cross-column or cross-page text without assuming group numbers are pages."""
    key = _text_key(fragment)
    if not key:
        return set()
    # PDF extraction can differ in spaces, ligatures and the ordering of columns.
    # Only report pages supported by a unique span. Leave unknown locations unnumbered.
    if len(key) < 18:
        exact = {i for i, page in enumerate(pages, 1) if key in page}
        return exact if len(exact) == 1 else set()
    found: set[int] = set()
    step = max(9, len(key) // 18)
    spans = {key[i : i + 18] for i in range(0, len(key) - 17, step)}
    spans.add(key[-18:])
    for span in spans:
        candidates = [i for i, page in enumerate(pages, 1) if span in page]
        if len(candidates) == 1:
            found.add(candidates[0])
    return found


def _weight(source: str) -> int:
    return max(1, len(re.findall(r"[A-Za-z]+", source)))


def review_reason(code: str, details: object, required: bool) -> str | None:
    """Classify local content concerns. Broken structure is never a review item."""
    if required and code in {"MODEL_OUTPUT_INCOMPLETE", "MODEL_LANGUAGE_MISMATCH"}:
        return "possible_untranslated"
    if code != "PROTECTED_CONTENT_MISMATCH" or not isinstance(details, dict):
        return None
    if {
        "missing_identifiers",
        "unexpected_identifiers",
        "missing_identifier_count",
        "unexpected_identifier_count",
        "missing_url_count",
        "unexpected_url_count",
    }.intersection(details):
        return "identifier_fidelity"
    if {
        "missing_numeric_tokens",
        "unexpected_numeric_tokens",
        "missing_numeric_attachments",
        "unexpected_numeric_attachments",
    }.intersection(details) or {"part", "whole"} <= details.keys():
        return "claim_direction"
    return None


@dataclass(slots=True)
class DocumentCoverage:
    """Count each located source row once and verify it in each rendered output."""

    rows: dict[int, list[tuple[str, str]]] = field(default_factory=lambda: defaultdict(list))
    suspect: set[tuple[int, int]] = field(default_factory=set)
    absent: set[tuple[int, int]] = field(default_factory=set)
    locations: dict[str, set[int]] = field(default_factory=lambda: defaultdict(set))
    terminology_rows: set[tuple[str, str]] = field(default_factory=set)
    unlocated: set[str] = field(default_factory=set)
    first_issue: dict | None = None
    _keys: list[str] = field(default_factory=list)
    _tracked: list[str] = field(default_factory=list)
    _fragments: set[str] = field(default_factory=set)
    _extra_words: int = 0

    def index(self, pages: list[str], groups: list[tuple[int, list[dict]]]) -> None:
        self._keys = [_text_key(text) for text in pages]
        self._tracked = [
            _text_key("".join(row.get("pdf_unicode") or "" for row in rows)) for _, rows in groups
        ]

    def locate(self, source: str) -> tuple[int | None, bool]:
        """BabelDOC may assign a physical paragraph exclusively to a cross group.

        Its group number is not a page number. Require a unique complete
        occurrence, and never give a repeated tracking record extra weight.
        """
        key = _text_key(source)
        if glyph := _LEADER.match(source):
            prose = _text_key(source[glyph.end() :])
            if len(prose) >= 18:
                key = prose
        if not key:
            return None, False
        hits = [i for i, text in enumerate(self._keys) if key in text]
        if len(hits) != 1 or self._keys[hits[0]].count(key) != 1:
            return None, False
        i = hits[0]
        if key in self._tracked[i]:
            return i + 1, True
        self._tracked[i] += "\0" + key
        return i + 1, False

    def record(self, page: int, source: str, output: str) -> None:
        self.rows[page].append((source, output))

    def flag(
        self,
        page: int | None,
        source: str,
        issue: dict,
        reason: str,
        required: bool,
    ) -> None:
        if self.first_issue is None:
            self.first_issue = issue
        if page is not None:
            self.locations[reason].add(page)
            if required:
                self.suspect.add((page, len(self.rows[page]) - 1))
            else:
                self._extra_words += _weight(source)
            return
        key = _text_key(source)
        if key not in self._fragments:
            self._fragments.add(key)
            self._extra_words += _weight(source)
        located = _pages_for_fragment(source, self._keys)
        if located:
            self.locations[reason].update(located)
        else:
            self.unlocated.add(reason)

    def measure(self, pages: list[str]) -> tuple[list[dict], set[int], bool]:
        """Reconcile each paragraph with this PDF, spending visible character pairs once."""
        total = self._extra_words
        confirmed = 0.0
        missing = set()
        measured = []
        for page, paragraphs in sorted(self.rows.items()):
            rows = [(_weight(src), han_sequence(dst)) for src, dst in paragraphs]
            actual = han_sequence(pages[page - 1])
            available = Counter(actual[i : i + 2] for i in range(len(actual) - 1))
            if any(len(text) == 1 for _, text in rows):
                available.update(actual)
            expected_count = matched_count = 0
            # Give intact paragraphs their own evidence before checking fragments.
            order = sorted(range(len(rows)), key=lambda i: rows[i][1] not in actual)
            for index in order:
                weight, text = rows[index]
                total += weight
                if not text:
                    continue
                pairs = Counter(text[i : i + 2] for i in range(max(1, len(text) - 1)))
                shared = pairs & available
                available.subtract(shared)
                expected_count += pairs.total()
                matched_count += shared.total()
                fraction = shared.total() / pairs.total()
                if fraction < 0.8:
                    self.absent.add((page, index))
                    missing.add(page)
                elif (page, index) not in self.suspect:
                    confirmed += weight * fraction
            coverage = matched_count / expected_count if expected_count else 1.0
            measured.append({"page": page, "han_bigram_coverage": round(coverage, 4)})
        return measured, missing, 2 * confirmed > total

    @property
    def required(self) -> int:
        return sum(map(len, self.rows.values()))

    @property
    def verified(self) -> int:
        return self.required - len(self.suspect | self.absent)
