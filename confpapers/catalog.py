"""The SDK and CLI share projection, pagination, evidence and output limits."""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Sequence
from copy import deepcopy
from pathlib import Path
from typing import Self
from urllib.parse import urlencode

from .codec import CARD_FIELDS, CONTRACT, PAPER_FIELDS, digest, encode
from .engine import Engine, Results
from .errors import CatalogError, NotFound
from .pagination import Page, Record, fit_page, page_start
from .query import PAPER_ID, Query, identifier
from .snapshot import Store, locate
from .verify import verify

DEFAULT = ("id", "title", "venue", "year")


def _names(
    names: Iterable[str] | None, default: tuple[str, ...], *, search: bool = False
) -> tuple[str, ...]:
    if names is None:
        return default
    if not isinstance(names, (list, tuple)) or not all(
        isinstance(k, str) and (k in PAPER_FIELDS or search and k == "match") for k in names
    ):
        raise CatalogError(field="fields")
    return tuple(dict.fromkeys(["id", *names]))


class Catalog:
    """Read-only session. Use an independent instance per thread or process."""

    def __init__(self, store: Store):
        self._store = store
        self._engine = Engine(store)
        self.snapshot = store.snapshot

    @classmethod
    def open(cls, snapshot: str | None = None, root: str | Path | None = None) -> Self:
        path, pin = locate(root, snapshot)
        return cls(Store(path, pin))

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._store.clear()
        self._engine = Engine(self._store)

    def describe(self, *, detail: bool = False) -> dict:
        m = self._store.manifest
        summary = dict(
            ok=True,
            installed=True,
            snapshot=self.snapshot,
            contract=CONTRACT,
            release=m["release"],
            records=m["records"],
            synthetic=m["synthetic"],
            observed_on=m["observed_on"],
            abstracts=sum(e["coverage"]["abstract"] for e in m["editions"]),
            editions={
                e["key"]: {
                    "records": e["records"],
                    "abstracts": e["coverage"]["abstract"],
                    "status": e["status"],
                    **({"gap": e["gap"]} if e["gap"] else {}),
                }
                for e in m["editions"]
            },
        )
        if detail:
            summary["editions"] = deepcopy(m["editions"])
        return summary

    def verify(self) -> dict:
        self.close()
        return verify(self._store.root, self.snapshot)

    def _project(self, n: int, names: tuple[str, ...], result: Results | None = None) -> Record:
        row = self._store.record(n, full=any(k not in CARD_FIELDS for k in names))
        projected = Record((k, deepcopy(row[k])) for k in names if k != "match")
        if "match" in names and result:
            projected["match"] = self._engine.explain(result, row)
        if "abstract" in names and not row["abstract"]:
            projected["abstract_missing"] = row["evidence"]["missing"].get("abstract", "unverified")
        return projected

    def _find(self, value: str, *, only_id: bool = False) -> int:
        if (
            not isinstance(value, str)
            or not value
            or len(value) > 2048
            or re.search(r"[\x00-\x1f\ud800-\udfff]", value)
        ):
            raise CatalogError(field="identifier")
        if only_id and not PAPER_ID.fullmatch(value):
            raise CatalogError(field="id")
        route = identifier(value)
        if route is None:
            raise NotFound()
        ids = self._store.find(route[0])
        if not ids:
            raise NotFound()
        if len(ids) != 1:
            raise CatalogError("AMBIGUOUS_ID", candidates=[self._store.record(n)["id"] for n in ids])
        return ids[0]

    def resolve(self, text: str) -> Record:
        n = self._find(text)
        row = self._project(n, DEFAULT)
        if self._store.record(n)["status"] in ("withdrawn", "retracted"):
            row["status"] = self._store.record(n)["status"]
        return row

    def get(self, id: str, fields: Iterable[str] | None = None) -> Record:
        return self._project(self._find(id, only_id=True), _names(fields, PAPER_FIELDS))

    def get_many(
        self,
        ids: Sequence[str],
        fields: Iterable[str] | None = None,
        *,
        cursor: str | None = None,
        max_bytes: int = 65536,
    ) -> Page:
        if (
            not isinstance(ids, (list, tuple))
            or not 1 <= len(ids) <= 50
            or any(
                not isinstance(i, str) or len(i) > 2048 or re.search(r"[\x00-\x1f\ud800-\udfff]", i)
                for i in ids
            )
        ):
            raise CatalogError(field="ids", minimum=1, maximum=50)
        names = _names(fields, PAPER_FIELDS)
        binding = digest(encode(["get", self.snapshot, ids, names]))

        def key(index: int) -> tuple:
            return (index, digest(ids[index].encode()))

        start = page_start(cursor, binding, len(ids), key)

        def rows() -> Iterator[Record]:
            for pos, pid in enumerate(ids[start:], start):
                try:
                    item = self._project(self._find(pid, only_id=True), names)
                    yield Record(status="ok", index=pos, record=item)
                except CatalogError as exc:
                    if exc.code not in ("NOT_FOUND", "INVALID_ARGUMENT", "AMBIGUOUS_ID"):
                        raise
                    yield Record(status=exc.code.lower(), index=pos, id=pid)

        meta = dict(
            ok=True,
            contract=CONTRACT,
            snapshot=self.snapshot,
            total=len(ids),
            complete=True,
            warnings=[],
        )
        return fit_page(
            meta, rows(), budget=max_bytes, limit=50, start=start, key=key, binding=binding, batch=True
        )

    def search(
        self,
        query: Query,
        limit: int = 10,
        cursor: str | None = None,
        fields: Iterable[str] | None = None,
        facets: Iterable[str] = (),
        max_bytes: int = 16384,
    ) -> Page:
        if type(limit) is not int or not 1 <= limit <= 50:
            raise CatalogError(field="limit", minimum=1, maximum=50)
        if not isinstance(facets, (list, tuple)) or not all(isinstance(f, str) for f in facets):
            raise CatalogError(field="facets")
        names = _names(fields, DEFAULT, search=True)
        keys = tuple(dict.fromkeys(facets))
        query = Query.parse(query)
        binding = digest(encode(["search", self.snapshot, query.json(), names, keys], sort=True))
        result = self._engine.execute(query, keys)
        total = len(result.order)

        def key(i: int) -> tuple:
            n = result.order[i]
            return result.key(n, self._engine.years[self._engine.columns["edition"][n]])

        start = page_start(cursor, binding, total, key)
        meta = dict(
            ok=True,
            contract=CONTRACT,
            snapshot=self.snapshot,
            query=query.json(),
            scope=dict(result.scope),
            complete=True,
            total=total,
            warnings=list(result.warnings),
        )
        if keys:
            meta["facets"] = deepcopy(result.facets)
        aliases = {
            " ".join(a.terms): " ".join(a.alias)
            for group in result.expression.groups
            for a in group
            if a.alias
        }
        if aliases:
            meta["expansions"] = aliases
        if result.expression.exploration:
            meta["terms"] = [
                a.terms[0] for a in result.expression.groups[0] if a.terms[0] not in result.unmatched
            ]
            if result.unmatched:
                meta["unmatched"] = list(result.unmatched)
        rows = (self._project(n, names, result) for n in result.order[start : start + limit])
        return fit_page(
            meta, rows, budget=max_bytes, limit=limit, start=start, key=key, binding=binding
        )

    def review_link(self, query: Query, *, paper: str | None = None, base: str = "") -> str:
        query = Query.parse(query)
        result = self._engine.execute(query)
        if paper and self._find(paper, only_id=True) not in result.order:
            raise CatalogError(field="paper", reason="outside_query")
        if (
            not isinstance(base, str)
            or base
            and not re.fullmatch(
                r"(?:https://[A-Za-z0-9.-]+|http://(?:localhost|127\.0\.0\.1))(?::\d+)?(?:/[A-Za-z0-9_./-]*)?",
                base,
            )
        ):
            raise CatalogError(field="base")
        params = [("s", self.snapshot)]
        for k, v in query.json().items():
            if isinstance(v, list):
                params.extend((k[:-1], str(x)) for x in v)
            elif v and not (k == "sort" and v == "relevance"):
                params.append((k, "1" if v is True else str(v)))
        if paper:
            params.append(("paper", paper))
        link = base.rstrip("/") + "/#/search?" + urlencode(params)
        if len(link) > 4096:
            raise CatalogError(field="query", reason="use_review_file")
        return link

    def export(
        self,
        query: Query,
        output: str | Path,
        format: str,
        *,
        selected_ids: Sequence[str] | None = None,
        reason: str | None = None,
    ) -> dict:
        from .export import export

        return export(
            self, Query.parse(query), output, format, selected_ids=selected_ids, reason=reason
        )
