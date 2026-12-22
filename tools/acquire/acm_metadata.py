"""Read ACM publication metadata from Crossref and DBLP by proceedings DOI."""

from __future__ import annotations

import json
import re
from urllib.parse import urlencode

from ..dataset import VENUES
from .http import Fetcher, FetchError
from .text import clean, clean_or_none, paper_record, strip_tags

_CROSSREF = "https://api.crossref.org/v1/works"


def record(slug: str, year: int, doi: str, **fields) -> dict:
    return paper_record(
        id=f"{slug}-{year}-{doi.split('/', 1)[1]}",
        year=year,
        venue=VENUES[slug],
        doi=doi,
        url=f"https://doi.org/{doi}",
        **fields,
    )


def crossref_records(volume: str, fetcher: Fetcher) -> tuple[dict[str, dict], list[str]]:
    """Collect ACM-deposited metadata matching a specific proceedings DOI."""
    doi = f"10.1145/{volume}"
    root = f"acm/crossref/{volume}"
    registration = f"{_CROSSREF}/{doi}"
    source = json.loads(fetcher.fetch(registration, f"{root}/volume.json", "json"))["message"]
    if source["DOI"].lower() != doi or source["type"] != "proceedings":
        raise FetchError(f"invalid ACM proceedings registration for {doi}")
    filters = f"prefix:10.1145,type:proceedings-article,container-title:{source['title'][0]}"
    sources = [registration]
    found = {}
    cursor = "*"
    for number in range(10):
        query = urlencode(
            {
                "filter": filters,
                "rows": 1000,
                "cursor": cursor,
                "select": "DOI,title,author,container-title,page,abstract,link",
            }
        )
        url = f"{_CROSSREF}?{query}"
        page = json.loads(fetcher.fetch(url, f"{root}/papers-{number}.json", "json", delay=0.5))[
            "message"
        ]
        matches = {
            entry["DOI"].lower(): entry
            for entry in page["items"]
            if entry["DOI"].lower().startswith(doi + ".")
        }
        if number == 0:
            sources.append(url)
        found.update(matches)
        if len(page["items"]) < 1000 or (number + 1) * 1000 >= page["total-results"]:
            break
        cursor = page["next-cursor"]
    else:
        raise FetchError(f"ACM proceedings query for {doi} exceeded ten pages")
    if not found:
        raise FetchError(f"no ACM-deposited articles found for {doi}")
    return found, sources


def dblp_records(volume: str, fetcher: Fetcher) -> tuple[dict[str, dict], str]:
    """Supply ACM-chapter DOIs whose publisher deposits are absent in Crossref."""
    query = f"""PREFIX dblp: <https://dblp.org/rdf/schema#>
SELECT ?doi ?title ?page ?ordinal ?name WHERE {{
  ?book dblp:doi <https://doi.org/10.1145/{volume}> .
  ?paper dblp:publishedAsPartOf ?book ; dblp:doi ?doi ; dblp:title ?title ;
    dblp:pagination ?page ; dblp:hasSignature ?signature .
  ?signature dblp:signatureOrdinal ?ordinal ; dblp:signatureDblpName ?name .
}}"""
    url = "https://sparql.dblp.org/sparql?" + urlencode({"query": query, "format": "json"})
    data = json.loads(fetcher.fetch(url, f"acm/dblp/{volume}.json", "json"))
    found = {}
    for row in data["results"]["bindings"]:
        doi = row["doi"]["value"].removeprefix("https://doi.org/")
        if not doi.startswith(f"10.1145/{volume}."):
            continue
        record = found.setdefault(
            doi,
            {
                "DOI": doi,
                "title": [row["title"]["value"].removesuffix(".")],
                "page": row["page"]["value"],
                "author": [],
            },
        )
        # DBLP appends a four-digit disambiguation suffix to some display names.
        name = re.sub(r" 0\d{3}$", "", row["name"]["value"])
        record["author"].append((int(row["ordinal"]["value"]), name))
    for record in found.values():
        record["author"] = [{"name": name} for _, name in sorted(set(record["author"]))]
    if not found:
        raise FetchError(f"no proceedings chapters in the DBLP record for 10.1145/{volume}")
    return found, url


def from_metadata(entry: dict, slug: str, year: int, track: str) -> dict:
    authors = [
        clean(
            name.get("name")
            or " ".join(name[part] for part in ("given", "family", "suffix") if name.get(part))
        )
        for name in entry.get("author", [])
    ]
    doi = entry["DOI"].lower()
    pdf_url = next(
        (
            link["URL"]
            for link in entry.get("link", [])
            if link["URL"].startswith("https://dl.acm.org/doi/pdf/")
        ),
        None,
    )
    return record(
        slug,
        year,
        doi,
        title=clean(entry["title"][0].replace("<scp>", "").replace("</scp>", "")),
        authors=[name for name in authors if name],
        abstract=clean_or_none(strip_tags(entry.get("abstract"))),
        pdf_url=pdf_url,
        track=track,
    )
