"""Lexical and identity bindings used by index compilation and verification."""

from __future__ import annotations

import re
from collections.abc import Iterator

from . import _core
from .native import scalar

RULES = scalar("rules")
STOP = frozenset(RULES["stop"])
FORMS = RULES["forms"]


def normalize(value: str) -> str:
    return _core.normalize(value)


def words(value: str) -> tuple[str, ...]:
    return tuple(_core.words(value))


def spans(value: str) -> Iterator[tuple[str, int, int]]:
    return iter(_core.spans(value))


def identifier(text: str) -> tuple[str, bool] | None:
    route = scalar("identify", text=text)
    return (route["key"], route["optional"]) if route else None


def title_lookup_key(value: str) -> str:
    return "title:" + " ".join(normalize(value).split())


def title_postings(titles: list[str]) -> dict[str, list[int]]:
    """Map each full spelling to all titles containing its token sequence.

    A single ordinal proves that a phrase is unique. Count longer titles as
    well, even if they differ in punctuation, plurals or capitalization.
    """
    spellings: dict[tuple[str, ...], set[str]] = {}
    for title in titles:
        if tokens := words(title):
            spellings.setdefault(tokens, set()).add(title_lookup_key(title))
    result: dict[str, list[int]] = {}
    for n, title in enumerate(titles):
        tokens = words(title)
        for start in range(len(tokens)):
            for end in range(start + 1, len(tokens) + 1):
                if keys := spellings.get(tokens[start:end]):
                    for key in sorted(keys):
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
