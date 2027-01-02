"""Agent-facing query options and limits."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, fields, replace
from typing import Any

from paperdata.errors import InvalidQuery
from paperdata.native import scalar

FACETS = ("venues", "years", "tracks", "topics", "presentations")
MULTI = ("editions", *FACETS)
SORTS = ("relevance", "year", "oldest", "title")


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

    def topic_alternative(self) -> Query | None:
        """Offer partial matching for plain questions, preserving all filters."""
        if not scalar("can_explore", query=self.json()):
            return None
        return replace(self, explore=True)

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
