"""Resolve ICLR, PMLR and NeurIPS publication links, official books and article metadata."""

from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode, urljoin

from ..dataset import EDITIONS
from .http import Fetcher, FetchError, MissingResource
from .text import author_name, clean, clean_or_none, title_key

CROSSREF_WORKS = "https://api.crossref.org/works"

# PMLR volume of each ICML; unknown years are looked up on the PMLR index page.
PMLR_VOLUMES = {2023: "v202", 2024: "v235", 2025: "v267", 2026: "v306"}
PMLR_INDEX = "https://proceedings.mlr.press/{volume}/"
BOOK = "https://proceedings.{slug}.cc/paper_files/paper/{year}"

_OPENREVIEW = re.compile(r"openreview\.net/(?:forum|pdf)\?id=([A-Za-z0-9_-]+)")
_PMLR = re.compile(r"proceedings\.mlr\.press/(v\d+)/([A-Za-z0-9_-]+?)(?:/|\.html|\.pdf)")
_PMLR_ENTRY = re.compile(
    r'<div class="paper">\s*<p class="title">(.*?)</p>(.*?)</div>',
    re.S,
)
_BOOK_ENTRY = re.compile(
    r'<li\b[^>]+data-track="([^"]+)">\s*<div class="paper-content">\s*'
    r'<a title="paper title" href="([^"]+)">(.*?)</a>\s*'
    r'<span class="paper-authors">(.*?)</span>',
    re.S,
)
_BOOK_TRACKS = {
    "conference": "Main",
    "datasets_and_benchmarks": "Datasets and Benchmarks",
    "datasets_and_benchmarks_track": "Datasets and Benchmarks",
    "evaluations_and_datasets_track": "Evaluations and Datasets",
    "position_paper_track": "Position",
}
_PAPER_ABSTRACT = {
    "icml": re.compile(r'<div\s+id="abstract"[^>]*>\s*(.*?)</div>', re.S),
    "neurips": re.compile(r'<p class="paper-abstract">(.*?)</section>', re.S),
}
_HREF = re.compile(r'<a\b[^>]*?\shref="([^"]+)"')


def openreview_id(links: list[str]) -> str | None:
    """Read a forum ID, skipping longer presentation placeholders in the programme."""
    for link in links:
        match = _OPENREVIEW.search(link)
        if match and 8 <= len(match.group(1)) <= 14:
            return match.group(1)
    return None


def pmlr_link(links: list[str]) -> tuple[str, str] | None:
    for link in links:
        match = _PMLR.search(link)
        if match:
            return match.group(1), match.group(2)
    return None


def parse_pmlr_index(html: str, year: int) -> dict[str, dict]:
    """Read the title, author list and links of each paper in the PMLR volume."""
    papers = {}
    for title, entry in _PMLR_ENTRY.findall(html):
        links = _HREF.findall(entry)
        ref = pmlr_link(links)
        if ref:
            volume, key = ref
            url = f"https://proceedings.mlr.press/{volume}/{key}.html"
            pdf = next(
                (link for link in links if link.startswith("https://") and link.endswith(".pdf")), None
            )
            byline = re.search(r'<span class="authors">(.*?)</span>', entry, re.S)
            authors = byline.group(1).split(",&nbsp;") if byline else []
            title = clean(title)
            papers[url] = {
                "title": title,
                "authors": [clean(name) for name in authors],
                "pdf_url": pdf,
                "openreview_id": openreview_id(links),
                "track": "Position" if year == 2024 and title.startswith("Position:") else None,
            }
    return papers


def parse_book(html: str, index_url: str) -> dict[str, dict]:
    """Read research tracks from a conference book, excluding non-paper entries."""
    return {
        urljoin(index_url, path): {
            "title": clean(title),
            "authors": [author_name(name) for name in clean(authors).split(",") if name.strip()],
            "track": _BOOK_TRACKS[track],
            "pdf_url": urljoin(
                index_url,
                path.replace("/hash/", "/file/").replace("-Abstract", "-Paper").removesuffix(".html")
                + ".pdf",
            ),
        }
        for track, path, title, authors in _BOOK_ENTRY.findall(html)
        if track in _BOOK_TRACKS
    }


def conference_book(slug: str, year: int, fetcher: Fetcher) -> tuple[dict[str, dict], list[str]]:
    if slug == "iclr" and year < 2024:
        return {}, []
    index_url = BOOK.format(slug=slug, year=year)
    cache_name = f"{slug}/proceedings-{year}.html"
    unpublished = EDITIONS.get(f"{slug}/{year}", {}).get("status") == "accepted"
    if unpublished and fetcher.offline and not fetcher.path(cache_name).is_file():
        return {}, []
    try:
        body = fetcher.fetch(index_url, cache_name, "html")
    except MissingResource:
        if unpublished:
            return {}, []
        raise
    html = body.decode("utf-8")
    sources = [index_url]
    # The independent Creative AI book can occupy the root index.
    main_book = re.search(r'href="([^"]+/vol\d+-main-conference)"', html)
    if main_book:
        index_url = urljoin(index_url, main_book.group(1))
        html = fetcher.fetch(index_url, f"{slug}/proceedings-{year}-main.html", "html").decode("utf-8")
        sources.append(index_url)
    papers = parse_book(html, index_url)
    if not papers:
        raise FetchError(f"{index_url}: no main-conference paper entries")
    return papers, sources


def pmlr_volume(fetcher: Fetcher, year: int) -> str | None:
    if year in PMLR_VOLUMES:
        return PMLR_VOLUMES[year]
    try:
        html = fetcher.fetch(
            "https://proceedings.mlr.press/", f"pmlr/index-{year}.html", "html"
        ).decode("utf-8", "replace")
    except FetchError:
        return None
    match = re.search(rf'href="(v\d+)"[^<]*<b>Volume \d+</b></a>\s*Proceedings of ICML {year}\b', html)
    return match.group(1) if match else None


def neurips_dois(year: int, fetcher: Fetcher) -> tuple[dict[str, str], str]:
    volume = year - 1987
    query = {
        "filter": f"prefix:10.52202,container-title:Advances in Neural Information Processing Systems {volume}",
        "select": "DOI,title",
        "rows": 1000,
        "cursor": "*",
    }
    source = f"{CROSSREF_WORKS}?{urlencode(query)}"
    url = source
    dois: dict[str, str | None] = {}
    seen = set()
    for page in range(1, 100):
        response = json.loads(fetcher.fetch(url, f"neurips/doi-{volume}-{page}.json", "json"))[
            "message"
        ]
        for work in response["items"]:
            doi = work["DOI"]
            titles = work.get("title") or []
            if titles and (key := title_key(clean(titles[0]))) and doi not in seen:
                dois[key] = None if key in dois else doi
            seen.add(doi)
        if len(seen) >= response["total-results"]:
            return {key: doi for key, doi in dois.items() if doi}, source
        if len(response["items"]) < query["rows"]:
            break
        query["cursor"] = response["next-cursor"]
        url = f"{CROSSREF_WORKS}?{urlencode(query)}"
    raise FetchError(f"incomplete Crossref results for NeurIPS {year}")


def fill_published_metadata(
    slug: str,
    year: int,
    records: list[dict],
    programme: list[dict],
    fetcher: Fetcher,
) -> list[str]:
    """Fill missing abstracts and NeurIPS DOIs from official article pages."""
    incomplete = [
        record
        for record in records
        if not record["abstract"] or (slug == "neurips" and not record["doi"])
    ]
    if not incomplete:
        return []
    used_ids = {record["id"] for record in records}
    by_abstract = {}
    for entry in programme:
        if entry["id"] not in used_ids and entry["abstract"]:
            key = title_key(entry["abstract"])
            by_abstract[key] = None if key in by_abstract else entry

    def fetch_detail(record):
        url = record["url"]
        name = url.rsplit("/", 1)[-1]
        html = fetcher.fetch(url, f"{slug}/{year}/papers/{name}", "html").decode("utf-8")
        abstract = _PAPER_ABSTRACT[slug].search(html)
        if not record["abstract"] and abstract:
            record["abstract"] = clean_or_none(abstract.group(1))
        doi = re.search(r'<meta name="citation_doi" content="([^"]+)">', html)
        if not record["doi"] and doi:
            record["doi"] = clean_or_none(doi.group(1))
        if entry := by_abstract.get(title_key(record["abstract"] or "")):
            if sorted(map(title_key, entry["authors"])) == sorted(map(title_key, record["authors"])):
                for key in ("id", "openreview_id", "topic", "presentation"):
                    record[key] = entry[key]

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(fetch_detail, incomplete))
    return [record["url"] for record in incomplete]
