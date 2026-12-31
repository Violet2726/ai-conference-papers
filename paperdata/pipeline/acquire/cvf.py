"""CVPR and ICCV main proceedings from the Computer Vision Foundation."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter

from . import guide, ieee
from .http import Fetcher, FetchError
from .ieee import title_identity
from .text import clean, paper_record

CVF = "https://openaccess.thecvf.com"
PROGRAMS = {"cvpr": {2024, 2025}, "iccv": {2025}}
CVPR_ACCEPTED_LISTS = {2023, 2025}
ICCV_2023_PROGRAM = "https://iccv2023.thecvf.com/main.conference.program-107.php"
# The CVPR 2024 catalog links to outdated CVF paths for these two published papers.
_RANK = {"Poster": 1, "Spotlight": 2, "Oral": 3}
_ENTRY = re.compile(r'<dt\b[^>]*\bclass="ptitle"[^>]*>', re.I)
_TITLE = re.compile(r'<a href="([^"]+)">(.*?)</a>\s*</dt>', re.S)
_AUTHOR = re.compile(r'<input type="hidden" name="query_author" value="([^"]*)">')
_PDF = re.compile(r'<a href="([^"]+)">pdf</a>')
_PREPRINT = re.compile(r'href="https?://arxiv\.org/abs/(\d{4}\.\d{4,5}(?:v\d+)?)"')
_PROGRAM_ROW = re.compile(r"<tr(?:\s[^>]*)?>(.*?)</tr>", re.S)
_PROGRAM_TITLE = re.compile(r"<strong>(.*?)</strong>", re.S)
_ICCV_TABLE = re.compile(r'<table class="(Orals|Posters)">(.*?)</table>', re.S)
_ICCV_ROW = re.compile(r"<td>\s*<strong>(.*?)</strong>\s*</td>\s*<td>(.*?)<br>\s*<em>", re.S)


def parse_index(html: str, slug: str, year: int) -> list[dict]:
    """Parse the official All Papers index and require a complete record for every entry."""
    venue = slug.upper()
    edition = f"{venue}{year}"
    records = []
    for entry in _ENTRY.split(html)[1:]:
        title = _TITLE.search(entry)
        pdf = _PDF.search(entry)
        authors = [clean(name) for name in _AUTHOR.findall(entry)]
        if not title or not pdf or not authors or not all(authors):
            raise FetchError(f"{edition}: incomplete paper entry")
        url = title[1]
        if not url.startswith(f"/content/{edition}/html/") or not pdf[1].startswith(
            f"/content/{edition}/papers/"
        ):
            raise FetchError(f"{edition}: paper entry points outside the main proceedings: {url}")
        stem = url.rsplit("/", 1)[-1].removesuffix(".html")
        url, pdf_url = CVF + url, CVF + pdf[1]
        records.append(
            paper_record(
                id=f"{slug}-{year}-{stem}",
                venue=venue,
                year=year,
                title=clean(title[2]),
                authors=authors,
                track="Main",
                url=url,
                pdf_url=pdf_url,
            )
        )
    if not records:
        raise FetchError(f"{edition}: the CVF proceedings index has no papers")
    return records


def program_metadata(events: list[dict], records: list[dict], slug: str, year: int) -> dict[str, str]:
    """Apply explicit presentation decisions to unique main-proceedings matches."""
    schedule = {}
    site_group = f"thecvf.com/{slug.upper()}/{year}/Conference"
    counts = Counter(title_identity(record["title"]) for record in records)
    by_title = {title_identity(record["title"]): record for record in records}
    for event in events:
        key = title_identity(clean(event.get("name")))
        if counts[key] != 1:
            continue
        record = by_title[key]
        source = event.get("sourceurl") or ""
        links = (event.get("paper_url"), event.get("paper_pdf_url"))
        if (
            not source.endswith(site_group)
            and record["url"] not in links
            and record["pdf_url"] not in links
        ):
            continue
        kind = clean(event.get("eventtype")).lower()
        decision = clean(event.get("decision")).lower()
        if kind not in {"oral", "poster"} or "reject" in decision or "withdraw" in decision:
            continue
        official = event.get("paper_url") or ""
        root = f"{CVF}/content/{slug.upper()}{year}/html/"
        if (
            official.startswith(root)
            and re.fullmatch(r"[\w.-]+\.html", official[len(root) :])
            and record["url"] != official
        ):
            record["url"] = official
            record["pdf_url"] = official.replace("/html/", "/papers/").removesuffix(".html") + ".pdf"
        path = event.get("virtualsite_url") or ""
        if re.fullmatch(rf"/virtual/{year}/(?:poster|oral)/\d+", path):
            schedule[record["id"]] = f"https://{slug}.thecvf.com" + path
        presentation = (
            "Oral"
            if kind == "oral" or "oral" in decision
            else "Spotlight"
            if "highlight" in decision
            else "Poster"
        )
        if _RANK[presentation] > _RANK.get(record["presentation"], 0):
            record["presentation"] = presentation
    return schedule


def publication_links(
    records: list[dict], html: str, schedule: dict[str, str], fetcher: Fetcher
) -> None:
    """Use the official poster and its linked preprint only for a missing proceedings page."""
    if not schedule:
        return
    for r, entry in zip(records, _ENTRY.split(html)[1:], strict=True):
        if r["doi"] or r["id"] not in schedule:
            continue
        choices = set(_PREPRINT.findall(entry))
        if len(choices) != 1:
            continue
        key = hashlib.sha256(r["url"].encode()).hexdigest()
        if not fetcher.available(r["url"], f"cvf/availability/{key}"):
            r["url"] = schedule[r["id"]]
            r["pdf_url"] = "https://arxiv.org/pdf/" + choices.pop()


def apply_accepted_list(html: str, records: list[dict]) -> None:
    """Read explicit Highlight badges and poster slots from CVPR's accepted list."""
    forms = {}
    for row in _PROGRAM_ROW.findall(html):
        if 'class="elc-where"' not in row or not (match := _PROGRAM_TITLE.search(row)):
            continue
        key = title_identity(clean(match[1]))
        if 'title="Highlight"' in row:
            forms[key] = "Spotlight"
        elif "Poster Location:" in row or "in Poster Session" in row:
            forms.setdefault(key, "Poster")
    if not forms:
        raise FetchError("CVPR accepted paper list has no presentation metadata")
    counts = Counter(title_identity(record["title"]) for record in records)
    for record in records:
        key = title_identity(record["title"])
        if (
            counts[key] == 1
            and (form := forms.get(key))
            and _RANK[form] > _RANK.get(record["presentation"], 0)
        ):
            record["presentation"] = form


def apply_iccv_2023_program(html: str, records: list[dict]) -> None:
    """Transfer named sessions and presentation types from the ICCV 2023 main program."""
    topics: dict[str, str] = {}
    forms: dict[str, str] = {}
    for kind, table in _ICCV_TABLE.findall(html):
        for row in _PROGRAM_ROW.findall(table):
            match = _ICCV_ROW.search(row)
            if match is None or "Paper ID:" not in row:
                continue
            key = title_identity(clean(match[2]))
            if kind == "Orals":
                forms[key] = "Oral"
            else:
                forms.setdefault(key, "Poster")
                topics[key] = clean(match[1])
    if not topics:
        raise FetchError("ICCV 2023 main program has no paper sessions")
    counts = Counter(title_identity(record["title"]) for record in records)
    for record in records:
        key = title_identity(record["title"])
        if counts[key] == 1:
            record["presentation"] = forms.get(key)
            record["topic"] = topics.get(key)


def collect(
    slug: str, years: list[int], fetcher: Fetcher, log=print
) -> dict[int, tuple[list[dict], list[str]]]:
    results = {}
    for year in years:
        if slug == "iccv" and year % 2 == 0:
            continue
        edition = f"{slug.upper()}{year}"
        index = f"{CVF}/{edition}?day=all"
        html = fetcher.fetch(index, f"cvf/{edition}.html", "html").decode("utf-8")
        records = parse_index(html, slug, year)
        sources = [index]
        schedule = {}
        if year in PROGRAMS[slug]:
            site = f"https://{slug}.thecvf.com"
            program_url = f"{site}/static/virtual/data/{slug}-{year}-orals-posters.json"
            data = fetcher.fetch(program_url, f"cvf/{slug}-{year}-program.json", "json")
            program = json.loads(data)
            events = program["results"]
            if len(events) != program["count"]:
                raise FetchError(
                    f"{edition}: incomplete conference program ({len(events)}/{program['count']} events)"
                )
            schedule = program_metadata(events, records, slug, year)
            sources.append(program_url)
        if slug == "cvpr" and year in CVPR_ACCEPTED_LISTS:
            list_url = f"https://cvpr.thecvf.com/Conferences/{year}/AcceptedPapers"
            accepted = fetcher.fetch(list_url, f"cvf/{slug}-{year}-accepted.html", "html")
            apply_accepted_list(accepted.decode("utf-8"), records)
            sources.append(list_url)
        if slug == "iccv" and year == 2023:
            program_html = fetcher.fetch(ICCV_2023_PROGRAM, "cvf/iccv-2023-program.html", "html")
            apply_iccv_2023_program(program_html.decode("iso-8859-15"), records)
            sources.append(ICCV_2023_PROGRAM)

        if slug == "cvpr" and year in guide.GUIDES:
            sources.append(guide.read(year, records, fetcher))
        sources.extend(ieee.register(records, slug, year, fetcher))
        publication_links(records, html, schedule, fetcher)
        log(
            f"{edition}: {len(records)} main papers, "
            f"{sum(bool(r['doi']) for r in records)} DOIs, {sum(bool(r['presentation']) for r in records)} presentation types"
        )
        results[year] = records, sources
    return results
