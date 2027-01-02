"""Lexical and identity bindings used by index compilation and verification."""

from __future__ import annotations

import re
from collections.abc import Iterator

from . import _core
from ._core import paper_key as paper_key
from .errors import InvalidQuery
from .native import scalar

RULES = scalar("rules")
STOP = frozenset(RULES["stop"])
FORMS = RULES["forms"]


def normalize(value: str) -> str:
    return _core.normalize(value)


def words(value: str) -> tuple[str, ...]:
    return tuple(_core.words(value))


def word_count(value: str) -> int:
    return _core.word_count(value)


def spans(value: str) -> Iterator[tuple[str, int, int]]:
    return iter(_core.spans(value))


def identifier(text: str) -> tuple[str, bool] | None:
    try:
        return _core.identify(text)
    except ValueError as error:
        raise InvalidQuery(reason=str(error)) from None


def title_postings(titles: list[str]) -> dict[str, list[int]]:
    """Map each full spelling to all titles containing its token sequence.

    A single ordinal proves that a phrase is unique. Count longer titles as
    well, even if they differ in punctuation, plurals or capitalization.
    """
    spellings: dict[tuple[str, ...], set[str]] = {}
    lengths: dict[str, set[int]] = {}
    sequences = []
    for title in titles:
        key, terms = _core.title_entry(title)
        seq = tuple(terms)
        sequences.append(seq)
        if seq:
            spellings.setdefault(seq, set()).add(key)
            lengths.setdefault(seq[0], set()).add(len(seq))
    result: dict[str, list[int]] = {}
    for n, tokens in enumerate(sequences):
        for start, word in enumerate(tokens):
            # Probe only phrase lengths actually observed for this first word.
            for size in lengths.get(word, ()):
                if start + size > len(tokens):
                    continue
                if matches := spellings.get(tokens[start : start + size]):
                    for key in sorted(matches):
                        hits = result.setdefault(key, [])
                        if not hits or hits[-1] != n:
                            hits.append(n)
    return result


def record_keys(row: dict) -> set[str]:
    """Only an attested preprint version and its unversioned record are aliases."""
    keys = set()
    for field in ("id", "url", "pdf_url", "doi"):
        if value := row[field]:
            route = identifier(value)
            if route is None:
                raise ValueError(f"unsupported {field}")
            keys.add(route[0])
    if row["openreview_id"]:
        keys.add("or:" + row["openreview_id"])
    credit = row["evidence"]["abstract"]
    preprint = row["evidence"].get("preprint")
    if credit and credit["provider"] == "arxiv":
        preprint = credit["locator"]
    if preprint:
        route = identifier(preprint)
        if not route or not route[0].startswith("arxiv:"):
            raise ValueError("invalid preprint locator")
        keys.add(route[0])
        keys.add(re.sub(r"v[0-9]+$", "", route[0]))
    return keys
