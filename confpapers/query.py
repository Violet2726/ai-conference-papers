"""Typed Python requests and compiler helpers for the shared search contract."""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, fields
from typing import Any

from .errors import InvalidQuery
from .native import scalar

FACETS = ("venues", "years", "tracks", "topics", "presentations")
MULTI = ("editions", *FACETS)
SORTS = ("relevance", "year", "oldest", "title")
RULES = scalar("rules")
STOP = frozenset(RULES["stop"])
FORMS = RULES["forms"]


def _string(value: Any, name: str, limit: int) -> str:
    if not isinstance(value, str) or len(value) > limit or re.search(r"[\ud800-\udfff]", value):
        raise InvalidQuery("invalid_text", field=name, limit=limit)
    return value


@dataclass(frozen=True, slots=True)
class Query:
    q: str = ""
    editions: Iterable[str] = ()
    venues: Iterable[str] = ()
    years: Iterable[int] = ()
    tracks: Iterable[str] = ()
    topics: Iterable[str] = ()
    presentations: Iterable[str] = ()
    author: str = ""
    sort: str = "relevance"
    expand: bool = False
    explore: bool = False
    include_inactive: bool = False
    with_abstract: bool = False

    def __post_init__(self) -> None:
        # Check Python types before the wire boundary. In particular bool
        # subclasses int and unpaired surrogates cannot be encoded as UTF-8.
        output: dict[str, Any] = dict(
            q=_string(self.q, "q", 512), author=_string(self.author, "author", 160)
        )
        for name in MULTI:
            values = getattr(self, name)
            if (
                not isinstance(values, (tuple, list, set, frozenset))
                or len(values) > 128
                or any(
                    type(value) is not int
                    if name == "years"
                    else (
                        not isinstance(value, str)
                        or len(value) > 512
                        or re.search(r"[\ud800-\udfff]", value)
                    )
                    for value in values
                )
            ):
                raise InvalidQuery("invalid_filter", field=name)
            output[name] = list(values)
        if self.sort not in SORTS or any(
            type(flag) is not bool
            for flag in (self.expand, self.explore, self.include_inactive, self.with_abstract)
        ):
            raise InvalidQuery("invalid_option")
        for key, value in scalar("query", query=output).items():
            if key in output:
                object.__setattr__(self, key, tuple(value) if key in MULTI else value)

    @classmethod
    def for_title(cls, title: str, **options: Any) -> Query:
        """Find a sequence of title words without interpreting query operators."""
        if "q" in options or options.get("explore"):
            raise InvalidQuery("exclusive", field="title")
        q = scalar("title", text=_string(title, "title", 504))
        return cls.parse({"q": q, **options})

    @classmethod
    def parse(cls, value: Any) -> Query:
        if isinstance(value, Query):
            return value
        if not isinstance(value, dict) or set(value) - {f.name for f in fields(cls)}:
            raise InvalidQuery("unknown_field")
        return cls(**value)

    def json(self) -> dict[str, Any]:
        result = {}
        for f in fields(self):
            v = getattr(self, f.name)
            if f.name in ("q", "editions", "sort", "expand") or v != f.default:
                result[f.name] = list(v) if f.name in MULTI else v
        return result


def normalize(value: str) -> str:
    return scalar("normalize", text=value)


def words(value: str) -> tuple[str, ...]:
    return tuple(scalar("words", text=value))


def spans(value: str) -> Iterator[tuple[str, int, int]]:
    return map(tuple, scalar("spans", text=value))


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
