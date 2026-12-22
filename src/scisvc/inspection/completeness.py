"""Decide whether a rendered paper has a usable majority of translated prose."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from .fidelity import han_sequence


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
    """Count physical rows once. A derived cross-column group never adds verified words."""

    required: Counter[int] = field(default_factory=Counter)
    words: Counter[int] = field(default_factory=Counter)
    translated: Counter[int] = field(default_factory=Counter)
    uncertain: Counter[int] = field(default_factory=Counter)
    suspect_rows: Counter[int] = field(default_factory=Counter)
    locations: dict[str, set[int]] = field(default_factory=lambda: defaultdict(set))
    unlocated: set[str] = field(default_factory=set)
    output_pages: set[int] = field(default_factory=set)
    first_issue: dict | None = None
    _keys: list[str] | None = None
    _fragments: set[str] = field(default_factory=set)
    _extra_words: int = 0

    def record(self, page: int, source: str, output: str) -> None:
        self.required[page] += 1
        weight = _weight(source)
        self.words[page] += weight
        if han_sequence(output):
            self.translated[page] += weight

    def flag(
        self,
        page: int | None,
        source: str,
        output: str,
        pages: list[str] | None,
        issue: dict,
        reason: str,
        required: bool,
    ) -> None:
        if self.first_issue is None:
            self.first_issue = issue
        if page is not None:
            self.locations[reason].add(page)
            if required:
                self.suspect_rows[page] += 1
                if han_sequence(output):
                    self.uncertain[page] += _weight(source)
            else:
                self._extra_words += _weight(source)
            return
        key = _text_key(source)
        if key not in self._fragments:
            self._fragments.add(key)
            self._extra_words += _weight(source)
        if self._keys is None:
            self._keys = [_text_key(p) for p in pages or []]
        located = _pages_for_fragment(source, self._keys)
        if located:
            self.locations[reason].update(located)
        else:
            self.unlocated.add(reason)

    def confirmed_majority(self, measured: list[dict]) -> bool:
        """Weight by source prose, counting only validated rows visible in this artifact."""
        seen = {row["page"]: min(1.0, row["han_bigram_coverage"]) for row in measured}
        visible = sum(
            max(0, weight - self.uncertain[page]) * seen.get(page, 0.0)
            for page, weight in self.translated.items()
        )
        return 2 * visible > self.words.total() + self._extra_words

    @property
    def verified(self) -> int:
        return sum(
            total - self.suspect_rows[page]
            for page, total in self.required.items()
            if page not in self.output_pages
        )
