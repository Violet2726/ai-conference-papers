"""Fit complete UTF-8 responses, including cursor and partial-lookup metadata."""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Callable, Iterator
from typing import Any

from paperdata.codec import CONTRACT, encode
from paperdata.errors import CatalogError

MAX_BYTES = 8 * 1024**2


class Record(dict[str, Any]):
    """A field projection. Missing attributes were not requested, null means unavailable."""

    id: str
    title: str
    venue: str
    year: int
    authors: list[str]
    abstract: str | None
    url: str
    status: str
    evidence: dict

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError:
            raise AttributeError(name) from None


class Page:
    """Read absent search collections as empty. Keep the wire projection sparse."""

    ok: bool
    contract: int
    snapshot: str
    complete: bool
    total: int
    returned: int
    items: list[Record]
    next_cursor: str | None
    warnings: list[str]
    facets: dict[str, dict[str, int]]
    query: dict
    scope: dict
    terms: list[str]
    unmatched: list[str]
    expansions: dict[str, str]
    error: dict | None = None

    def __init__(self, **values: Any) -> None:
        self.__dict__.update(values)

    def __getattr__(self, name: str) -> Any:
        # Defaults must neither leak into the byte budget nor be shared by pages.
        if name in ("terms", "unmatched"):
            return []
        if name in ("expansions", "facets", "query", "scope"):
            return {}
        raise AttributeError(name)

    def as_dict(self) -> dict:
        return self.__dict__.copy()


def _cursor(binding: str, index: int, key: tuple) -> str:
    return base64.urlsafe_b64encode(encode([CONTRACT, binding, index, key])).decode().rstrip("=")


def cursor_offset(cursor: str | None) -> int:
    """Read the requested position. The result is untrusted until page_start."""
    if cursor is None:
        return 0
    if isinstance(cursor, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,512}", cursor):
        try:
            obj = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
            index = obj[2]
            if type(index) is int and 0 < index <= 2_000_000:
                return index
        except (TypeError, KeyError, IndexError, ValueError, RecursionError):
            pass
    raise CatalogError("CURSOR_MISMATCH")


def page_start(cursor: str | None, binding: str, total: int, key: Callable[[int], tuple]) -> int:
    index = cursor_offset(cursor)
    if cursor is not None and (index >= total or cursor != _cursor(binding, index, key(index - 1))):
        raise CatalogError("CURSOR_MISMATCH")
    return index


def fit_page(
    meta: dict,
    items: Iterator[Record],
    *,
    budget: int,
    limit: int,
    start: int,
    key: Callable[[int], tuple],
    binding: str,
    batch: bool = False,
) -> Page:
    if type(budget) is not int or not 1 <= budget <= MAX_BYTES:
        raise CatalogError(field="max_bytes", maximum=MAX_BYTES)
    total = meta["total"]
    if start == total:
        empty = Page(**meta, returned=0, items=[], next_cursor=None)
        size = len(encode(empty.as_dict()))
        if size > budget:
            raise CatalogError("OUTPUT_TOO_SMALL", minimum=size)
        return empty

    # Merge two non-empty compact JSON objects by substituting a comma
    # for their adjoining braces. Each record is measured once, even
    # when a batch contains large abstracts and nested evidence.
    header_size = len(encode(meta)) - 1
    records = []
    record_bytes = 0
    suffix: dict = {}
    best: tuple[dict, int, str | None, dict] | None = None
    minimum = None
    for count, item in enumerate(items, 1):
        records.append(item)
        record_bytes += len(encode(item)) + (count > 1)
        if batch and item.status != "ok" and meta["ok"]:
            meta = dict(meta, ok=False)
            suffix = {"error": CatalogError("PARTIAL_LOOKUP").as_dict()}
            header_size = len(encode(meta | suffix)) - 1

        end = start + count
        following = _cursor(binding, end, key(end - 1)) if end < total else None
        # A final page loses its cursor. Even if the current prefix
        # exceeds the budget, a longer prefix may fit. The size with
        # a null cursor is a monotone lower bound on later prefixes.
        lower = (
            header_size + record_bytes + len(encode(dict(returned=count, items=[], next_cursor=None)))
        )
        size = lower + (len(encode(following)) - len(b"null") if following else 0)
        minimum = size if minimum is None else min(minimum, size)
        if size <= budget:
            best = meta, count, following, suffix
        if count == limit or lower >= (budget if best else minimum):
            break
    if best is None:
        raise CatalogError("OUTPUT_TOO_SMALL", minimum=minimum)
    header, count, following, suffix = best
    return Page(**header, returned=count, items=records[:count], next_cursor=following, **suffix)
