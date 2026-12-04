"""Fill missing abstracts from OpenAlex using exact publication DOIs."""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from urllib.parse import urlencode

from .http import FetchError, Fetcher
from .text import clean, clean_or_none, title_key

WORKS = "https://api.openalex.org/works"
BATCH_SIZE = 100


def _abstract(index: object) -> str | None:
    if not isinstance(index, dict) or not index:
        return None
    tokens = {}
    for token, positions in index.items():
        if not token or not isinstance(positions, list) or not positions:
            return None
        for position in positions:
            if type(position) is not int or position < 0 or position in tokens:
                return None
            tokens[position] = token
    if max(tokens) + 1 != len(tokens):
        return None
    return clean_or_none(" ".join(tokens[position] for position in range(len(tokens))))


def enrich_abstracts(records: list[dict], fetcher: Fetcher) -> list[str]:
    """Fill absent abstracts and return the exact batch URLs queried."""
    candidates = {record["doi"].lower(): record for record in records if record["doi"] and not record["abstract"]}
    dois = sorted(candidates)
    sources = []
    for start in range(0, len(dois), BATCH_SIZE):
        query = urlencode({
            "filter": "doi:" + "|".join(dois[start:start + BATCH_SIZE]),
            "select": "doi,title,abstract_inverted_index",
            "per-page": BATCH_SIZE,
        })
        url = f"{WORKS}?{query}"
        key = hashlib.sha256(query.encode("utf-8")).hexdigest()
        page = json.loads(fetcher.fetch(url, f"openalex/{key}.json", "json", quiet=True))
        results = page["results"]
        if len(results) != page["meta"]["count"]:
            raise FetchError(f"OpenAlex returned {len(results)} of {page['meta']['count']} DOI results")
        matches = [(clean(work.get("doi")).lower().removeprefix("https://doi.org/"), work) for work in results]
        counts = Counter(doi for doi, _ in matches)
        for doi, work in matches:
            record = candidates.get(doi)
            if record and not record["abstract"] and counts[doi] == 1:
                title = title_key(clean(work.get("title")))
                if title and title == title_key(record["title"]):
                    record["abstract"] = _abstract(work.get("abstract_inverted_index"))
        sources.append(url)
    return sources
