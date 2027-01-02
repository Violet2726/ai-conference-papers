"""The SDK and CLI share projection, pagination, evidence and output limits."""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Sequence
from copy import deepcopy
from pathlib import Path
from typing import Self
from urllib.parse import urlencode

from paperdata.codec import CARD_FIELDS, CONTRACT, PAPER_FIELDS, digest, encode
from paperdata.errors import CatalogError, IntegrityError, NotFound
from paperdata.index import identifier, paper_key
from paperdata.native import Reader
from paperdata.snapshot import Store, locate
from paperdata.verify import verify

from .pagination import Page, Record, cursor_offset, fit_page, page_start
from .query import FACETS, Query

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
        self._session: Reader | None = None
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
        self._session = None

    @property
    def _reader(self) -> Reader:
        if self._session is None:
            self._session = Reader(self._store)
        return self._session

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

    @staticmethod
    def _select(row: dict, names: tuple[str, ...], hits: dict | None = None) -> Record:
        projected = Record((k, row[k]) for k in names if k != "match")
        if hits is not None:
            projected["match"] = hits["matches"]
        if "abstract" in names and not row["abstract"]:
            projected["abstract_missing"] = row["evidence"]["missing"].get("abstract", "unverified")
        return projected

    def _project(
        self, ordinals: list[int], names: tuple[str, ...], keys: list[str] | None = None
    ) -> Iterator[Record]:
        if not ordinals:
            return
        role = "details" if any(k not in CARD_FIELDS for k in names) else "cards"
        rows = self._reader.call("records", role=role, ordinals=ordinals)
        for i, row in enumerate(rows):
            if keys and keys[i].startswith("id:") and keys[i] != "id:" + row["id"]:
                raise IntegrityError("identifiers")
            yield self._select(row, names)

    def _results(self, result: dict, names: tuple[str, ...], budget: int) -> Iterator[Record]:
        # Bound speculative reads when a small agent response cannot fit a
        # whole page of abstracts. Only selected records cross the binding.
        explain = "match" in names
        details = (explain and result["requiresAbstract"]) or any(
            k not in CARD_FIELDS and k != "match" for k in names
        )
        role = "details" if details else "cards"
        estimate = 2048 if "abstract" in names else 512 if explain else 128
        step = min(50, max(1, budget // estimate))
        order = result["order"]
        for start in range(0, len(order), step):
            ids = order[start : start + step]
            if explain:
                hits = self._reader.call("hits", role=role, query=result["query"], ordinals=ids)
                for hit in hits:
                    yield self._select(hit["paper"], names, hit)
            else:
                yield from self._project(ids, names)

    def _find(self, value: str, *, only_id: bool = False) -> tuple[int, str]:
        if (
            not isinstance(value, str)
            or not value
            or len(value) > 2048
            or re.search(r"[\x00-\x1f\ud800-\udfff]", value)
        ):
            raise CatalogError(field="identifier")
        if only_id:
            key = paper_key(value)
            if key is None:
                raise CatalogError(field="id")
        else:
            route = identifier(value)
            if route is None:
                raise NotFound()
            key = route[0]
        (ids,) = self._reader.call("lookup", keys=[key])
        if not ids:
            raise NotFound()
        if len(ids) != 1:
            raise CatalogError("AMBIGUOUS_ID", candidates=[self._store.record(n)["id"] for n in ids])
        return ids[0], key

    def resolve(self, text: str) -> Record:
        n, key = self._find(text)
        (row,) = self._project([n], (*DEFAULT, "status"), [key])
        if row["status"] not in ("withdrawn", "retracted"):
            del row["status"]
        return row

    def get(self, id: str, fields: Iterable[str] | None = None) -> Record:
        n, key = self._find(id, only_id=True)
        (row,) = self._project([n], _names(fields, PAPER_FIELDS), [key])
        return row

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
            # Bound speculative reads of full records, especially for small
            # agent replies. Leave the exact cursor and byte count to fit_page.
            details = any(k not in CARD_FIELDS for k in names)
            step = min(4, max(1, max_bytes // 4096)) if details else min(50, max(1, max_bytes // 512))
            for offset in range(start, len(ids), step):
                batch = ids[offset : offset + step]
                items = [
                    Record(status="invalid_argument", index=offset + i, id=pid)
                    for i, pid in enumerate(batch)
                ]
                keys = {i: k for i, pid in enumerate(batch) if (k := paper_key(pid))}
                if keys:
                    hits = self._reader.call("lookup", keys=list(keys.values()))
                    found = {}
                    for i, matches in zip(keys, hits, strict=True):
                        if len(matches) == 1:
                            found[i] = matches[0]
                        else:
                            items[i]["status"] = "ambiguous_id" if matches else "not_found"
                    records = self._project(list(found.values()), names, [keys[i] for i in found])
                    for i, record in zip(found, records, strict=True):
                        items[i] = Record(status="ok", index=offset + i, record=record)
                yield from items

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

    def suggest_papers(
        self,
        *,
        first_page: Sequence[dict] = (),
        metadata_title: str | None = None,
        editions: Sequence[str] = (),
    ) -> list[Record]:
        """Suggest local matches using positioned first-page text or PDF metadata.

        Each run has text, bold, point size (size), optional font and x, y, width
        as top-left page fractions. A matching title does not establish provenance.
        """
        if not isinstance(first_page, (list, tuple)) or len(first_page) > 2048:
            raise CatalogError(field="first_page")
        if metadata_title is not None and (
            not isinstance(metadata_title, str)
            or len(metadata_title) > 512
            or re.search(r"[\ud800-\udfff]", metadata_title)
        ):
            raise CatalogError(field="metadata_title")
        if not isinstance(editions, (list, tuple)):
            raise CatalogError(field="editions")
        scope = Query(editions=list(editions))
        try:
            payload = encode(first_page)
        except (TypeError, ValueError, OverflowError, RecursionError):
            raise CatalogError(field="first_page") from None
        matches = self._reader.call(
            "suggest", payload, text=metadata_title, editions=scope.json()["editions"]
        )
        results = []
        for match in matches:
            (item,) = self._project([match["ordinal"]], (*DEFAULT, "authors", "status"))
            item["matched_by"] = "printed_title" if match["printed"] else "metadata_title"
            results.append(item)
        return results

    def interpret(self, query: Query, *, pasted: bool = False) -> Query:
        """Resolve interactive input to an ordinary, replayable query in this catalog.

        Use once for user input. Saved queries, links and review documents
        already describe the intended search and go straight to search().
        """
        if type(pasted) is not bool:
            raise CatalogError(field="pasted")
        result = self._reader.call(
            "rank", query=Query.parse(query).json(), input="paste" if pasted else "text", limit=0
        )
        return Query.parse(result["query"])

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
        if not isinstance(facets, (list, tuple)) or not all(
            isinstance(f, str) and f in FACETS for f in facets
        ):
            raise CatalogError(field="facets")
        names = _names(fields, DEFAULT, search=True)
        keys = tuple(dict.fromkeys(facets))
        query = Query.parse(query)
        binding = digest(encode(["search", self.snapshot, query.json(), names, keys], sort=True))
        offset = cursor_offset(cursor)
        result = self._reader.call("rank", query=query.json(), offset=offset, limit=limit, keys=True)
        total = result["total"]

        def key(i: int) -> tuple:
            # One additional key precedes the requested page to authenticate
            # its cursor against this exact query, snapshot and projection.
            return tuple(result["keys"][i - max(0, offset - 1)])

        start = page_start(cursor, binding, total, key)
        meta = dict(
            ok=True,
            contract=CONTRACT,
            snapshot=self.snapshot,
            query=query.json(),
            scope=result["scope"],
            complete=True,
            total=total,
            warnings=result["warnings"],
        )
        if keys:
            counts = {k: result["facets"][k] for k in keys}
            if "years" in counts:
                counts["years"] = {int(year): v for year, v in counts["years"].items()}
            meta["facets"] = counts
        if result["expansions"]:
            meta["expansions"] = result["expansions"]
        if result["terms"] or result["unmatched"]:
            meta["terms"] = result["terms"]
            if result["unmatched"]:
                meta["unmatched"] = result["unmatched"]
        rows = self._results(result, names, max_bytes)
        return fit_page(
            meta, rows, budget=max_bytes, limit=limit, start=start, key=key, binding=binding
        )

    def _review(self, query: Query, ids: Sequence[str] | None) -> dict:
        if ids is not None and (
            not isinstance(ids, (list, tuple))
            or not 1 <= len(ids) <= 5000
            or any(
                not isinstance(i, str) or len(i) > 2048 or re.search(r"[\ud800-\udfff]", i) for i in ids
            )
        ):
            raise CatalogError(field="selected_ids", maximum=5000)
        report: dict = self._reader.call("review", query=query.json(), ids=ids)
        if report["missing"]:
            raise NotFound()
        return report

    def review_link(self, query: Query, *, paper: str | None = None, base: str = "") -> str:
        query = Query.parse(query)
        report = self._review(query, [paper] if paper is not None else None)
        if report["outside"]:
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
        if paper is not None:
            params.append(("paper", report["matched"][0]))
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
