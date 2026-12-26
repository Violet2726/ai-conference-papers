"""Integer-ranked positional query executor. Internal ordinals never cross the public API."""

from __future__ import annotations

from array import array
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from functools import cached_property
from typing import Any

from .errors import CatalogError, IntegrityError, InvalidQuery
from .postings import PositionalIndex
from .query import (
    SEARCH_FIELDS,
    Expression,
    Query,
    identifier,
    parse_expression,
    spans,
)
from .snapshot import Store

FACETS = ("venues", "years", "tracks", "topics", "presentations")
UNKNOWN = "__unknown__"
INACTIVE = ("withdrawn", "retracted")


@dataclass(slots=True)
class Results:
    query: Query
    order: list[int]
    scores: array | None
    scope: dict
    facets: dict
    warnings: list[str]
    expression: Expression
    exact: bool
    titles: list[int] | None
    whole_titles: set[int]

    def key(self, n: int, year: int) -> tuple[int, int, int]:
        sort = self.query.sort
        if sort == "title" and self.titles is not None:
            return (self.titles[n], 0, n)
        score = self.scores[n] if self.scores is not None and sort == "relevance" else 0
        # The highest ordinary score is 24 × 1115. Keep cursor ordering
        # identical to the first page, without changing cached word scores.
        if n in self.whole_titles:
            score = 32768
        return (-score, year if sort == "oldest" else -year, n)


class Engine:
    def __init__(self, store: Store):
        self.store = store
        self.editions = store.manifest["editions"]
        self.venues = [e["key"].split("/")[0] for e in self.editions]
        self.years = [e["year"] for e in self.editions]
        self.index = PositionalIndex(store)
        self._last: tuple[Query, tuple[str, ...], Results] | None = None

    @cached_property
    def columns(self) -> dict:
        data = self.store.read(self.store.files["facets"])
        values, cols = data["values"], data["columns"]
        if any(len(col) != self.store.size for col in cols.values()) or values["edition"] != [
            e["key"] for e in self.editions
        ]:
            raise IntegrityError("facets")
        return {
            "years": [self.years[e] for e in cols["edition"]],
            "venues": [self.venues[e] for e in cols["edition"]],
            "edition": cols["edition"],
            "abstract": cols["abstract"],
            "title_words": cols["title_words"],
            "status": [values["status"][i] for i in cols["status"]],
            **{
                name + "s": [values[name][i] or UNKNOWN for i in cols[name]]
                for name in ("track", "topic", "presentation")
            },
        }

    @cached_property
    def options(self) -> dict[str, frozenset]:
        return {name: frozenset(self.columns[name]) for name in FACETS}

    def execute(self, query: Query, facets: tuple[str, ...] = ()) -> Results:
        if self._last and self._last[:2] == (query, facets):
            return self._last[2]
        if any(name not in FACETS for name in facets):
            raise CatalogError(field="facets")
        ids = None
        if routed := identifier(query.q):
            key, maybe = routed
            ids = self.store.find(key)
            if not ids:
                if not maybe:
                    raise CatalogError("NOT_FOUND")
                ids = None
            elif len(ids) > 1:
                raise CatalogError("AMBIGUOUS_ID", candidates=[self.store.record(n)["id"] for n in ids])
        expr = parse_expression(query, identifier=ids is not None)
        cols = self.columns
        selected = set(query.editions)
        if selected - {e["key"] for e in self.editions}:
            raise InvalidQuery("unknown_edition", field="editions")
        frozen = {i for i, e in enumerate(self.editions) if not selected or e["key"] in selected}
        allowed = [
            i
            for i in sorted(frozen)
            if (not query.venues or self.venues[i] in query.venues)
            and (not query.years or self.years[i] in query.years)
        ]
        if not allowed:
            raise InvalidQuery("empty_scope")
        filters = {name: set(getattr(query, name)) for name in FACETS if getattr(query, name)}
        for name, values in filters.items():
            if values - self.options[name]:
                raise InvalidQuery("unknown_filter", field=name)
        scope = {
            "editions": len(allowed),
            "records": sum(self.editions[i]["records"] for i in allowed),
            "abstracts": sum(self.editions[i]["coverage"]["abstract"] for i in allowed),
        }
        scores = self.index.lexical(expr)
        excluded: set[int] = set()
        for atom in expr.excluded:
            excluded.update(self.index.atom(atom).ids)
        authors = self.index.author(expr.author) if expr.author else None
        candidates: Iterable[int]
        if ids is not None:
            candidates = ids
        elif scores is not None:
            candidates = scores.ids
        elif authors is not None:
            candidates = authors
        else:
            candidates = range(self.store.size)
        counters: dict[str, Counter] = {name: Counter() for name in facets}
        order = []
        for n in candidates:
            if (
                n in excluded
                or (query.with_abstract and not cols["abstract"][n])
                or (authors is not None and n not in authors)
                or cols["edition"][n] not in frozen
            ):
                continue
            if ids is None and not query.include_inactive and cols["status"][n] in INACTIVE:
                continue
            if not filters and not counters:
                order.append(n)
                continue
            failed = None
            for name, values in filters.items():
                if cols[name][n] not in values:
                    if failed is not None:
                        failed = "multiple"
                        break
                    failed = name
            if failed is None:
                order.append(n)
                for name, counter in counters.items():
                    counter[cols[name][n]] += 1
            elif failed in counters:
                counters[failed][cols[failed][n]] += 1
        warnings = []
        if ids and not order:
            warnings.append("OUTSIDE_SCOPE")
        if ids and cols["status"][ids[0]] in INACTIVE:
            warnings.append("INACTIVE")
        if scope["abstracts"] < scope["records"]:
            warnings.append("LIMITED_ABSTRACT_COVERAGE")
        if any(atom.alias for group in expr.groups for atom in group):
            warnings.append("EXPANDED")
        title_ranks = self.store.read(self.store.files["titles"]) if query.sort == "title" else None
        result = Results(
            query,
            order,
            scores.scores if scores is not None else None,
            scope,
            {k: dict(v) for k, v in counters.items()},
            warnings,
            expr,
            ids is not None,
            title_ranks,
            self.index.whole_titles(expr, order, cols["title_words"])
            if query.sort == "relevance"
            else set(),
        )
        years = cols["years"]
        order.sort(key=lambda n: result.key(n, years[n]))
        self._last = (query, facets, result)
        return result

    def explain(self, result: Results, row: dict) -> list[dict]:
        """Find true matches in display strings. Offsets count Unicode code points."""
        if result.exact:
            return [{"field": "identifier", "term": row["id"]}]
        output: list[dict] = []
        groups = result.expression.groups
        if not groups[0] and not result.expression.author:
            return output
        fields: list[list[tuple[int | None, list[tuple[str, int, int]], str]]] = [
            [(None, list(spans(row[k] or "")), row[k])] for k in SEARCH_FIELDS[:3]
        ]
        fields.append([(a, list(spans(name)), name) for a, name in enumerate(row["authors"])])
        for group in groups:
            current = []
            for atom in group:
                matches = []
                for terms, original in self.index.variants(atom):
                    for i, sources in enumerate(fields):
                        if atom.field is not None and atom.field != i:
                            continue
                        for author, tokens, value in sources:
                            offset = first(tokens, terms)
                            if offset is not None:
                                matches.append(
                                    evidence(i, terms, original, author, tokens, value, offset)
                                )
                                break
                if not matches:
                    break
                current.extend(matches)
            else:
                output.extend(m for m in current if m not in output)
        if result.expression.author:
            for a, ts, name in fields[-1]:
                if set(result.expression.author) <= {t[0] for t in ts}:
                    for word in result.expression.author:
                        offset = first(ts, (word,))
                        if offset is not None:
                            output.append(evidence(3, (word,), True, a, ts, name, offset))
                    break
        return output


def first(tokens: list, terms: tuple[str, ...]) -> int | None:
    for i, (word, *_) in enumerate(tokens):
        if word == terms[0] and tuple(t[0] for t in tokens[i : i + len(terms)]) == terms:
            return i
    return None


def evidence(
    field: int,
    terms: tuple[str, ...],
    original: bool,
    author: int | None,
    tokens: list,
    value: str,
    offset: int,
) -> dict[str, Any]:
    start = tokens[offset][1]
    end = tokens[offset + len(terms) - 1][2]
    entry = dict(
        field=SEARCH_FIELDS[field],
        term=" ".join(terms),
        expanded=not original,
        start=start,
        end=end,
        text=value[start:end],
    )
    if author is not None:
        entry["author_index"] = author
    return entry
