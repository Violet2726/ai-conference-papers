"""Compare numeric evidence in corresponding PDF regions, including split display math."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter

from scisvc.classification.rows import normalize_text
from scisvc.quality.numbers import numeric_tokens


def _window(source: str, pages: list[str]) -> list[int]:
    text = normalize_text(source)
    if not text:
        return []
    normalized = [normalize_text(page) for page in pages]
    words = Counter(re.findall(r"[^\W_]+", text))
    if not words:
        return []
    best = 0
    chosen = []
    for width in (1, 2):
        for start in range(len(pages) - width + 1):
            indices = list(range(start, start + width))
            chunk = " ".join(normalized[i] for i in indices)
            if text in chunk:
                return indices
            count = (words & Counter(re.findall(r"[^\W_]+", chunk))).total()
            if count > best:
                best, chosen = count, indices
    return chosen if best >= 0.7 * words.total() else []


def _visible(value: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value))


def _continuation(source: str, page: str, following: str) -> str:
    """A formula can break after the relation sign when the translation reflows.

    Require the matching left-hand side at the bottom of this page and the
    identical right-hand side at the start of the next, after any running
    header. An incidental repetition of a number elsewhere is not evidence.
    """
    relation = re.search(
        r"(?<!\w)([^\W\d_]\w{0,31})\s*([=∈≤≥])\s*$", unicodedata.normalize("NFKC", page)
    )
    if not relation:
        return ""
    lhs, sign = relation.groups()
    pattern = rf"(?<!\w){re.escape(lhs)}\s*{re.escape(sign)}\s*([^=∈≤≥\n]+)$"
    match = re.search(pattern, unicodedata.normalize("NFKC", source).rstrip())
    if not match:
        return ""
    value = _visible(match[1])
    value = value.rstrip(",;:.")
    if not value or not numeric_tokens(value):
        return ""
    for line in following[:400].splitlines()[:5]:
        if _visible(line).startswith(value):
            tail = _visible(line)[len(value) :]
            if not tail or tail[0] not in ".0123456789%‰":
                return value
    return ""


def final_pdf_preserves_numbers(
    source: str,
    source_pages: list[str] | None,
    final_translation_pages: dict[str, list[str]] | None,
) -> bool:
    if not source_pages or not final_translation_pages:
        return False
    indices = _window(source, source_pages)
    expected = Counter(numeric_tokens(source))
    if not indices or not expected:
        return False
    for pages in final_translation_pages.values():
        if len(pages) != len(source_pages):
            return False
        actual = Counter(numeric_tokens(" ".join(pages[i] for i in indices)))
        last = indices[-1]
        if expected - actual and last + 1 < len(pages):
            actual.update(numeric_tokens(_continuation(source, pages[last], pages[last + 1])))
        if expected - actual:
            return False
    return True
