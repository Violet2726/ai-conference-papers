"""The SDK and CLI share projection, pagination, evidence and output limits."""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Callable, Iterable, Iterator, Sequence
from copy import deepcopy
from pathlib import Path
from typing import Any, Self
from urllib.parse import urlencode

from .codec import CARD_FIELDS, CONTRACT, PAPER_FIELDS, digest, encode
from .engine import Engine, Results
from .errors import CatalogError, NotFound
from .query import PAPER_ID, Query, identifier
from .snapshot import Store, locate
from .verify import verify

DEFAULT = ("id", "title", "venue", "year")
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
    error: dict

    def __init__(self, **values: Any) -> None:
        self.__dict__.update(values)

    def as_dict(self) -> dict:
        return self.__dict__.copy()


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


def _cursor(binding: str, index: int, key: tuple) -> str:
    return base64.urlsafe_b64encode(encode([CONTRACT, binding, index, key])).decode().rstrip("=")


def _start(cursor: str | None, binding: str, total: int, key: Callable[[int], tuple]) -> int:
    if cursor is None:
        return 0
    if isinstance(cursor, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,512}", cursor):
        try:
            obj = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
            index = obj[2]
            if (
                type(index) is int
                and 0 < index < total
                and cursor == _cursor(binding, index, key(index - 1))
            ):
                return index
        except (TypeError, KeyError, IndexError, ValueError, RecursionError):
            pass
    raise CatalogError("CURSOR_MISMATCH")


def _page(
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
    selected: list[Record] = []

    def envelope() -> dict:
        returned = len(selected)
        end = start + returned
        following = _cursor(binding, end, key(end - 1)) if returned and end < total else None
        answer = dict(**meta, returned=returned, items=selected, next_cursor=following)
        if batch and any(item.status != "ok" for item in selected):
            answer.update(ok=False, error=CatalogError("PARTIAL_LOOKUP").as_dict())
        return answer

    for item in items:
        selected.append(item)
        if len(encode(envelope())) > budget:
            selected.pop()
            break
        if len(selected) == limit:
            break
    data = envelope()
    if start < total and not selected:
        selected.append(item)
        minimum = len(encode(envelope()))
        raise CatalogError("OUTPUT_TOO_SMALL", minimum=minimum)
    if len(encode(data)) > budget:
        raise CatalogError("OUTPUT_TOO_SMALL", minimum=len(encode(data)))
    return Page(**data)


class Catalog:
    """Read-only session. Use an independent instance per thread or process."""

    def __init__(self, store: Store):
        self._store = store
        self._engine = Engine(store)
        self.snapshot = store.snapshot

    @classmethod
    def open(cls, snapshot: str | None = None, root: str | Path | None = None) -> Self:
        path, pin = locate(root, snapshot)
        if pin in json.loads(Path(__file__).with_name("withdrawn.json").read_bytes())["snapshots"]:
            raise CatalogError("SNAPSHOT_WITHDRAWN")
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
            rights="sources/rights.json.gz",
        )
        if detail:
            summary["editions"] = deepcopy(m["editions"])
            summary["rights"] = deepcopy(self._store.read(self._store.files["sources"]))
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

        start = _start(cursor, binding, len(ids), key)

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
        return _page(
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
            return result.key(n, self._engine.columns["years"][n])

        start = _start(cursor, binding, total, key)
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
        rows = (self._project(n, names, result) for n in result.order[start : start + limit])
        return _page(meta, rows, budget=max_bytes, limit=limit, start=start, key=key, binding=binding)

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
