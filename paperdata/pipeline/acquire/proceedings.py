"""Resolve ICLR, PMLR and NeurIPS publication links, official books and article metadata."""

from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from urllib.parse import urlencode, urljoin

from paperdata.errors import InvalidQuery
from paperdata.index import identifier

from ..dataset import EDITIONS
from .http import Fetcher, FetchError, MissingResource
from .text import author_name, clean, clean_or_none, title_key

CROSSREF_WORKS = "https://api.crossref.org/works"

# PMLR volume of each ICML; unknown years are looked up on the PMLR index page.
PMLR_VOLUMES = {2023: "v202", 2024: "v235", 2025: "v267", 2026: "v306"}
PMLR_INDEX = "https://proceedings.mlr.press/{volume}/"
BOOK = "https://proceedings.{slug}.cc/paper_files/paper/{year}"

_PMLR = re.compile(r"url:proceedings\.mlr\.press/(v\d+)/([A-Za-z0-9_-]+)(?:\.html|(?:/\2)?\.pdf)")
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


def _publication_key(link: str) -> str:
    """Use the reader's exact URL identity rules, ignoring placeholder and unrelated links."""
    if "/" not in link:
        return ""
    try:
        route = identifier(link)
    except InvalidQuery:
        return ""
    return route[0] if route and not route[1] else ""


def openreview_id(links: list[str]) -> str | None:
    ids = {key[3:] for link in links if (key := _publication_key(link)).startswith("or:")}
    if len(ids) > 1:
        raise FetchError("conflicting OpenReview paper IDs")
    return next(iter(ids), None)


def pmlr_link(links: list[str]) -> tuple[str, str] | None:
    refs = {m.groups() for link in links if (m := _PMLR.fullmatch(_publication_key(link)))}
    if len(refs) > 1:
        raise FetchError("conflicting PMLR paper links")
    return next(iter(refs), None)


def parse_pmlr_index(html: str, year: int) -> dict[str, dict]:
    """Read the title, author list and links of each paper in the PMLR volume."""
    papers = {}
    for title, entry in _PMLR_ENTRY.findall(html):
        links = [unescape(link) for link in _HREF.findall(entry)]
        ref = pmlr_link(links)
        if ref:
            volume, key = ref
            url = f"https://proceedings.mlr.press/{volume}/{key}.html"
            if url in papers:
                raise FetchError(f"{url}: duplicate PMLR entry")
            # Index entries may also link to code, appendices and other papers.
            published = {
                f"https://proceedings.mlr.press/{volume}/{key}/{key}.pdf",
                f"https://proceedings.mlr.press/{volume}/{key}.pdf",
                f"https://raw.githubusercontent.com/mlresearch/{volume}/main/assets/{key}/{key}.pdf",
            }
            pdf = next((link for link in links if link in published), None)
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
    base = re.sub(r"/vol\d+-main-conference$", "", index_url.rstrip("/"))
    records = {}
    for track, path, title, authors in _BOOK_ENTRY.findall(html):
        if track not in _BOOK_TRACKS:
            continue
        url = urljoin(index_url, unescape(path))
        pdf = book_pdf(url, base)
        if not pdf:
            raise FetchError(f"{base}: invalid article link in proceedings")
        if url in records:
            raise FetchError(f"{url}: duplicate proceedings entry")
        records[url] = {
            "title": clean(title),
            "authors": [author_name(name) for name in clean(authors).split(",") if name.strip()],
            "track": _BOOK_TRACKS[track],
            "pdf_url": pdf,
        }
    return records


def book_pdf(url: str, base: str) -> str | None:
    """An ICLR/NeurIPS article and its PDF must belong to the same volume."""
    if not url.startswith(base + "/hash/"):
        return None
    name = url[len(base) + len("/hash/") :]
    if not re.fullmatch(r"[a-zA-Z0-9_-]+-Abstract-[a-zA-Z0-9_-]+\.html", name):
        return None
    return base + "/file/" + name.removesuffix(".html").replace("-Abstract-", "-Paper-") + ".pdf"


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
        target = urljoin(index_url, main_book.group(1))
        if not re.fullmatch(re.escape(index_url) + r"/vol\d+-main-conference", target):
            raise FetchError(f"{index_url}: unexpected main proceedings volume")
        index_url = target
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

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(fetch_detail, incomplete))

    # Resolve renamed papers only after all worker results are available.
    # Both inputs already have normalized whitespace. A title search key
    # would erase signs, punctuation and LaTeX from the scientific claims.
    def abstract(record):
        return unicodedata.normalize("NFC", record["abstract"] or "")

    used = {r["id"] for r in records}
    known = {e["id"] for e in programme}
    by_abstract = {}
    for entry in programme:
        if text := abstract(entry):
            by_abstract[text] = None if text in by_abstract or entry["id"] in used else entry
    published = Counter(map(abstract, records))
    for record in incomplete:
        if record["id"] in known or record["openreview_id"]:
            continue
        text = abstract(record)
        entry = by_abstract.get(text)
        if not entry or published[text] != 1:
            continue
        # A revision can change order. Always retain the published byline.
        names = sorted(map(title_key, record["authors"]))
        if names and all(names) and names == sorted(map(title_key, entry["authors"])):
            for key in ("id", "openreview_id", "topic", "presentation"):
                record[key] = entry[key]
    return [record["url"] for record in incomplete]
