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
    title_candidate,
    title_lookup_key,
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
    unmatched: tuple[str, ...]

    def key(self, n: int, year: int) -> tuple[int, int, int]:
        sort = self.query.sort
        if sort == "title" and self.titles is not None:
            return (self.titles[n], 0, n)
        score = self.scores[n] if self.scores is not None and sort == "relevance" else 0
        # A full title precedes all lexical scores, including on resumed pages.
        if n in self.whole_titles:
            score = 2**31 - 1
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
        # Retain the encoded columns. A query rarely needs all five facets,
        # and the labels are shared by many thousands of records.
        data = self.index.facets
        values, cols = data["values"], data["columns"]
        if any(len(col) != self.store.size for col in cols.values()) or values["edition"] != [
            e["key"] for e in self.editions
        ]:
            raise IntegrityError("facets")
        inactive_codes = {i for i, status in enumerate(values["status"]) if status in INACTIVE}
        inactive = (
            {n for n, code in enumerate(cols["status"]) if code in inactive_codes}
            if inactive_codes
            else set()
        )
        return {
            "edition": cols["edition"],
            "abstract_words": cols["abstract_words"],
            "title_words": cols["title_words"],
            "inactive": inactive,
            "facets": {
                "years": (cols["edition"], self.years),
                "venues": (cols["edition"], self.venues),
                **{
                    name + "s": (cols[name], [value or UNKNOWN for value in values[name]])
                    for name in ("track", "topic", "presentation")
                },
            },
        }

    def execute(self, query: Query, facets: tuple[str, ...] = ()) -> Results:
        if self._last and self._last[:2] == (query, facets):
            return self._last[2]
        if any(name not in FACETS for name in facets):
            raise CatalogError(field="facets")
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
        literal = title_candidate(query)
        titles = self.store.find(title_lookup_key(literal)) if literal else []
        ids = None
        if not titles and (routed := identifier(query.q)):
            key, maybe = routed
            ids = self.store.find(key)
            if not ids:
                if not maybe:
                    raise CatalogError("NOT_FOUND")
                ids = None
            elif len(ids) > 1:
                raise CatalogError("AMBIGUOUS_ID", candidates=[self.store.record(n)["id"] for n in ids])
        expr = parse_expression(
            query,
            identifier=ids is not None,
            literal=literal if titles else None,
            lexicon=self.index.lexicon if (query.explore or query.expand) and not ids else None,
        )
        cols = self.columns
        dimensions = cols["facets"]
        filters = {}
        for name in FACETS:
            if selected_values := getattr(query, name):
                codes, labels = dimensions[name]
                chosen = set(selected_values)
                if chosen.difference(labels):
                    raise InvalidQuery("unknown_filter", field=name)
                filters[name] = (codes, {i for i, v in enumerate(labels) if v in chosen})
        scope = {
            "editions": len(allowed),
            "records": sum(self.editions[i]["records"] for i in allowed),
            "abstracts": sum(self.editions[i]["coverage"]["abstract"] for i in allowed),
        }
        # Only bypass positional scoring when there is exactly one title
        # phrase hit in the entire catalog. It still passes every filter.
        unique_title = len(titles) == 1
        scores = None if unique_title else self.index.lexical(expr)
        excluded: set[int] = set()
        for atom in expr.excluded:
            excluded.update(self.index.atom(atom).ids)
        authors = self.index.author(expr.author) if expr.author else None
        candidates: Iterable[int]
        if ids is not None:
            candidates = ids
        elif unique_title:
            candidates = titles
        elif scores is not None:
            candidates = scores.ids
        elif authors is not None:
            candidates = authors.ids
        else:
            candidates = range(self.store.size)
        counters: dict[str, Counter] = {name: Counter() for name in facets}
        order = []
        inactive = cols["inactive"]
        for n in candidates:
            if (
                n in excluded
                or (query.with_abstract and not cols["abstract_words"][n])
                or (authors is not None and not authors.scores[n])
                or cols["edition"][n] not in frozen
            ):
                continue
            if ids is None and not query.include_inactive and n in inactive:
                continue
            if not filters and not counters:
                order.append(n)
                continue
            failed = None
            for name, (codes, values) in filters.items():
                if codes[n] not in values:
                    if failed is not None:
                        failed = "multiple"
                        break
                    failed = name
            if failed is None:
                order.append(n)
                for name, counter in counters.items():
                    codes, labels = dimensions[name]
                    counter[labels[codes[n]]] += 1
            elif failed in counters:
                codes, labels = dimensions[failed]
                counters[failed][labels[codes[n]]] += 1
        warnings = []
        if ids and not order:
            warnings.append("OUTSIDE_SCOPE")
        if ids and ids[0] in inactive:
            warnings.append("INACTIVE")
        if scope["abstracts"] < scope["records"]:
            warnings.append("LIMITED_ABSTRACT_COVERAGE")
        if any(atom.alias for group in expr.groups for atom in group):
            warnings.append("EXPANDED")
        title_ranks = self.store.read(self.store.files["titles"]) if query.sort == "title" else None
        whole_titles: set[int] = set()
        if query.sort == "relevance" and len(order) > 1:
            whole_titles = (
                set(order)
                if unique_title
                else self.index.whole_titles(expr, order, cols["title_words"])
            )
        result = Results(
            query,
            order,
            scores.scores if scores is not None else authors.scores if authors is not None else None,
            scope,
            {k: dict(v) for k, v in counters.items()},
            warnings,
            expr,
            ids is not None,
            title_ranks,
            whole_titles,
            scores.unmatched if scores is not None else (),
        )
        editions = cols["edition"]
        years = self.years
        order.sort(key=lambda n: result.key(n, years[editions[n]]))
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
            for atom in dict.fromkeys(group):
                matches = []
                support = result.expression.support.get(atom, ())
                for terms, original in self.index.variants(atom, support):
                    for i, sources in enumerate(fields):
                        if not atom.fields & (1 << i):
                            continue
                        for author, tokens, value in sources:
                            offset = first(tokens, terms)
                            if offset is not None:
                                matches.append(
                                    evidence(i, terms, original, author, tokens, value, offset)
                                )
                                break
                if not matches and not result.expression.exploration:
                    break
                current.extend(matches)
            else:
                output.extend(m for m in current if m not in output)
        if requested := result.expression.author:
            best = -1
            selected = []
            for a, ts, name in fields[-1]:
                quality = 3
                matched = []
                for word in requested:
                    for spelling in self.index.spellings(word):
                        offset = first(ts, (spelling,))
                        if offset is not None:
                            quality &= (2 if spelling == word else 0) | int(offset < len(requested))
                            matched.append(
                                evidence(3, (spelling,), word == spelling, a, ts, name, offset)
                            )
                            break
                    else:
                        break
                else:
                    if quality > best:
                        best = quality
                        selected = matched
            output.extend(m for m in selected if m not in output)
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
