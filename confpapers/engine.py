"""Integer-ranked positional query executor. Internal ordinals never cross the public API."""

from __future__ import annotations

from array import array
from collections import Counter, OrderedDict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from functools import cached_property
from typing import Any

from .codec import AUTHOR_STRIDE
from .errors import CatalogError, IntegrityError, InvalidQuery
from .query import (
    SEARCH_FIELDS,
    WEIGHTS,
    Atom,
    Expression,
    Query,
    identifier,
    parse_expression,
    spans,
)
from .snapshot import Store
from .verify import positions

FACETS = ("venues", "years", "tracks", "topics", "presentations")
UNKNOWN = "__unknown__"
INACTIVE = ("withdrawn", "retracted")
SCORES = tuple(
    100 * sum(w for i, w in enumerate(WEIGHTS) if x & 2**i) + 5 * (x // 16) for x in range(32)
)


@dataclass(slots=True)
class Results:
    query: Query
    order: list[int]
    scores: dict[int, int]
    scope: dict
    facets: dict
    warnings: list[str]
    expression: Expression
    exact: bool
    titles: list[int] | None

    def key(self, n: int, year: int) -> tuple[int, int, int]:
        sort = self.query.sort
        if sort == "title" and self.titles is not None:
            return (self.titles[n], 0, n)
        score = self.scores.get(n, 0) if sort == "relevance" else 0
        return (-score, year if sort == "oldest" else -year, n)


class Engine:
    def __init__(self, store: Store):
        self.store = store
        self.editions = store.manifest["editions"]
        self.venues = [e["key"].split("/")[0] for e in self.editions]
        self.years = [e["year"] for e in self.editions]
        self._terms: OrderedDict[str, array] = OrderedDict()
        self._term_bytes = 0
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
            "status": [values["status"][i] for i in cols["status"]],
            **{
                name + "s": [values[name][i] or UNKNOWN for i in cols[name]]
                for name in ("track", "topic", "presentation")
            },
        }

    def blocks(self, word: str, prefix: bool = False) -> Iterator[dict]:
        for entry in self.store.directory("postings"):
            if entry["last"] < word:
                continue
            if entry["first"] > word and not (prefix and entry["first"].startswith(word)):
                break
            yield self.store.read(entry)

    def term(self, word: str) -> array:
        if word in self._terms:
            self._terms.move_to_end(word)
            return self._terms[word]
        postings = array("Q")
        for block in self.blocks(word):
            if word in block:
                for p in positions(block[word], self.store.size):
                    if postings and p <= postings[-1]:
                        raise IntegrityError("postings")
                    postings.append(p)
        amount = postings.itemsize * len(postings)
        if amount <= 16 * 1024 * 1024:
            while self._terms and (
                self._term_bytes + amount > 16 * 1024 * 1024 or len(self._terms) >= 512
            ):
                removed = self._terms.popitem(last=False)[1]
                self._term_bytes -= removed.itemsize * len(removed)
            self._terms[word] = postings
            self._term_bytes += amount
        return postings

    def variants(self, atom: Atom) -> Iterator[tuple[tuple[str, ...], bool]]:
        if atom.prefix:
            prefix = atom.terms[0]
            seen = set()
            for block in self.blocks(prefix, True):
                for k in block:
                    if k.startswith(prefix) and k not in seen:
                        seen.add(k)
                        if len(seen) > 32:
                            raise InvalidQuery("too_many_prefix_terms", limit=32)
                        yield (k,), True
        else:
            yield atom.terms, True
            if atom.alias:
                yield atom.alias, False

    def phrase(self, terms: tuple[str, ...], field: int | None) -> dict[int, int]:
        seq = [self.term(t) for t in terms]
        anchor = min(range(len(seq)), key=lambda i: len(seq[i]))
        if not seq[anchor]:
            return {}
        checks = sorted(
            ((i, set(post)) for i, post in enumerate(seq) if i != anchor), key=lambda v: len(v[1])
        )
        masks: dict[int, int] = {}
        for p in seq[anchor]:
            start = p - anchor
            n, local = divmod(start, 65536)
            f, pos = divmod(local, 16384)
            if (field is not None and field != f) or pos + len(seq) > 16384:
                continue
            if f == 3 and pos % AUTHOR_STRIDE + len(seq) > AUTHOR_STRIDE:
                continue
            if checks and not all(start + i in other for i, other in checks):
                continue
            masks[n] = masks.get(n, 0) | (1 << f) | (16 if local == 0 else 0)
        return masks

    def atom(self, atom: Atom) -> dict[int, int]:
        result: dict[int, int] = {}
        for variant, original in self.variants(atom):
            for doc, mask in self.phrase(variant, atom.field).items():
                result[doc] = max(SCORES[mask] + 10 * original, result.get(doc, 0))
        return result

    def _author(self, terms: tuple[str, ...]) -> set[int]:
        authors: set[int] | None = None
        for term in terms:
            matches = {p // AUTHOR_STRIDE for p in self.term(term) if p % 65536 >= 49152}
            authors = matches if authors is None else authors & matches
        return {k // (65536 // AUTHOR_STRIDE) for k in authors or ()}

    def _lexical(self, expr: Expression) -> dict[int, int] | None:
        if not expr.groups[0]:
            return None
        all_scores: dict[int, int] = {}
        for group in expr.groups:
            matches = sorted((self.atom(atom) for atom in group), key=len)
            for n, value in matches[0].items():
                for others in matches[1:]:
                    if n not in others:
                        break
                    value += others[n]
                else:
                    all_scores[n] = max(all_scores.get(n, 0), value)
        return all_scores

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
            if values - set(cols[name]):
                raise InvalidQuery("unknown_filter", field=name)
        scope = {
            "editions": len(allowed),
            "records": sum(self.editions[i]["records"] for i in allowed),
            "abstracts": sum(self.editions[i]["coverage"]["abstract"] for i in allowed),
        }
        scores = self._lexical(expr)
        excluded: set[int] = set()
        for atom in expr.excluded:
            excluded.update(self.atom(atom))
        authors = self._author(expr.author) if expr.author else None
        candidates: Iterable[int] = (
            ids if ids is not None else scores if scores is not None else range(self.store.size)
        )
        counters: dict[str, Counter] = {name: Counter() for name in facets}
        order = []
        for n in candidates:
            if (
                n in excluded
                or (authors is not None and n not in authors)
                or cols["edition"][n] not in frozen
            ):
                continue
            if ids is None and not query.include_inactive and cols["status"][n] in INACTIVE:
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
            scores or {},
            scope,
            {k: dict(v) for k, v in counters.items()},
            warnings,
            expr,
            ids is not None,
            title_ranks,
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
                for terms, original in self.variants(atom):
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
