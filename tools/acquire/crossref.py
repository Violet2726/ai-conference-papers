"""Paged publisher deposits. Read a single cursor chain and prove completeness."""

from __future__ import annotations

import json
from urllib.parse import urlencode

from .http import Fetcher, FetchError

WORKS = "https://api.crossref.org/works"


def deposits(
    fetcher: Fetcher,
    root: str,
    filters: str,
    fields: str,
    *,
    base: str = WORKS,
) -> tuple[list[dict], str]:
    query = {"filter": filters, "select": fields, "rows": 1000, "cursor": "*"}
    source = f"{base}?{urlencode(query)}"
    rows: dict[str, dict] = {}
    expected = None
    for number in range(100):
        url = f"{base}?{urlencode(query)}"
        data = fetcher.fetch(url, f"{root}-{number}.json", "json", delay=2.0)
        page = json.loads(data)["message"]
        if expected is None:
            expected = page["total-results"]
        if type(expected) is not int or expected < 0 or expected != page["total-results"]:
            raise FetchError("Crossref result count changed during pagination")
        items = page["items"]
        for item in items:
            key = (item.get("DOI") or "").lower()
            if not key or key in rows:
                raise FetchError("Missing or repeated DOI in publisher deposit")
            rows[key] = item
        if len(rows) == expected:
            return list(rows.values()), source
        cursor = page.get("next-cursor")
        if not items or not cursor or len(rows) > expected:
            break
        query["cursor"] = cursor
    raise FetchError(f"Incomplete Crossref volume ({len(rows)}/{expected})")
