"""CVPR and ICCV main proceedings from the Computer Vision Foundation."""
from __future__ import annotations

import json
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode

from .http import FetchError, Fetcher
from .text import clean, clean_or_none, paper_record, title_key

CVF = "https://openaccess.thecvf.com"
CROSSREF = "https://api.crossref.org/works"
CONFERENCE_NAMES = {
    "cvpr": "IEEE/CVF Conference on Computer Vision and Pattern Recognition (CVPR)",
    "iccv": "IEEE/CVF International Conference on Computer Vision (ICCV)",
}
PROGRAMS = {"cvpr": {2024, 2025}, "iccv": {2025}}
CVPR_ACCEPTED_LISTS = {2023, 2025}
ICCV_2023_PROGRAM = "https://iccv2023.thecvf.com/main.conference.program-107.php"
# The CVPR 2024 catalog links to outdated CVF paths for these two published papers.
_CVF_PATH_FIXES = {
    "Soucek_GenHowTo_Learning_to_Generate_Actions_and_State_Transformations_from_Instructional_CVPR_2024_paper":
        "Souek_GenHowTo_Learning_to_Generate_Actions_and_State_Transformations_from_Instructional_CVPR_2024_paper",
    "Zhang_DePT_Decoupled_Prompt_Tuning_CVPR_2024_paperOriginal":
        "Zhang_DePT_Decoupled_Prompt_Tuning_CVPR_2024_paper",
}
_SPORTSSLOMO = "Chen_SportsSloMo_A_New_Benchmark_and_Baselines_for_Human-centric_Video_Frame_CVPR_2024_paper"
_RANK = {"Poster": 1, "Spotlight": 2, "Oral": 3}
_ENTRY = re.compile(r'<dt\b[^>]*\bclass="ptitle"[^>]*>', re.I)
_TITLE = re.compile(r'<a href="([^"]+)">(.*?)</a>\s*</dt>', re.S)
_AUTHOR = re.compile(r'<input type="hidden" name="query_author" value="([^"]*)">')
_PDF = re.compile(r'<a href="([^"]+)">pdf</a>')
_ABSTRACT = re.compile(r'<div\b[^>]*\bid="abstract"[^>]*>(.*?)</div>', re.I | re.S)
_DEGREE = re.compile(r"(?<=\d)\s*deg\b", re.I)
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
        if not url.startswith(f"/content/{edition}/html/") or not pdf[1].startswith(f"/content/{edition}/papers/"):
            raise FetchError(f"{edition}: paper entry points outside the main proceedings: {url}")
        stem = url.rsplit("/", 1)[-1].removesuffix(".html")
        url, pdf_url = CVF + url, CVF + pdf[1]
        if corrected := _CVF_PATH_FIXES.get(stem):
            url = url.replace(stem, corrected)
            pdf_url = pdf_url.replace(stem, corrected)
        if stem == _SPORTSSLOMO:
            # The official catalog links the preprint and the program has the abstract.
            url = "https://cvpr.thecvf.com/virtual/2024/poster/29724"
            pdf_url = "https://arxiv.org/pdf/2308.16876"
        records.append(paper_record(
            id=f"{slug}-{year}-{stem}",
            venue=venue,
            year=year,
            title=clean(title[2]),
            authors=authors,
            track="Main",
            url=url,
            pdf_url=pdf_url,
        ))
    if not records:
        raise FetchError(f"{edition}: the CVF proceedings index has no papers")
    return records


def parse_abstract(html: str) -> str | None:
    match = _ABSTRACT.search(html)
    return clean_or_none(match[1]) if match else None


def _doi_title(title: str) -> str:
    # The CVF index spells the degree symbol as "deg" in some titles.
    return title_key(_DEGREE.sub("", title))


def program_metadata(events: list[dict], records: list[dict], slug: str, year: int) -> dict[str, str]:
    """Apply explicit presentation decisions to unique main-proceedings matches."""
    site_group = f"thecvf.com/{slug.upper()}/{year}/Conference"
    counts = Counter(_doi_title(record["title"]) for record in records)
    by_title = {_doi_title(record["title"]): record for record in records}
    abstracts = {}
    for event in events:
        key = _doi_title(clean(event.get("name")))
        if counts[key] != 1:
            continue
        record = by_title[key]
        source = event.get("sourceurl") or ""
        links = (event.get("paper_url"), event.get("paper_pdf_url"))
        if not source.endswith(site_group) and record["url"] not in links and record["pdf_url"] not in links:
            continue
        kind = clean(event.get("eventtype")).lower()
        decision = clean(event.get("decision")).lower()
        if kind not in {"oral", "poster"} or "reject" in decision or "withdraw" in decision:
            continue
        presentation = "Oral" if kind == "oral" or "oral" in decision else "Spotlight" if "highlight" in decision else "Poster"
        if _RANK[presentation] > _RANK.get(record["presentation"], 0):
            record["presentation"] = presentation
        if value := clean_or_none(event.get("abstract")):
            abstracts.setdefault(record["id"], value)
    return abstracts


def apply_accepted_list(html: str, records: list[dict]) -> None:
    """Read explicit Highlight badges and poster slots from CVPR's accepted list."""
    forms = {}
    for row in _PROGRAM_ROW.findall(html):
        if 'class="elc-where"' not in row or not (match := _PROGRAM_TITLE.search(row)):
            continue
        key = _doi_title(clean(match[1]))
        if 'title="Highlight"' in row:
            forms[key] = "Spotlight"
        elif "Poster Location:" in row or "in Poster Session" in row:
            forms.setdefault(key, "Poster")
    if not forms:
        raise FetchError("CVPR accepted paper list has no presentation metadata")
    counts = Counter(_doi_title(record["title"]) for record in records)
    for record in records:
        key = _doi_title(record["title"])
        if counts[key] == 1 and (form := forms.get(key)) and _RANK[form] > _RANK.get(record["presentation"], 0):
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
            key = _doi_title(clean(match[2]))
            if kind == "Orals":
                forms[key] = "Oral"
            else:
                forms.setdefault(key, "Poster")
                topics[key] = clean(match[1])
    if not topics:
        raise FetchError("ICCV 2023 main program has no paper sessions")
    counts = Counter(_doi_title(record["title"]) for record in records)
    for record in records:
        key = _doi_title(record["title"])
        if counts[key] == 1:
            record["presentation"] = forms.get(key)
            record["topic"] = topics.get(key)


def crossref_dois(slug: str, year: int, fetcher: Fetcher) -> tuple[dict[str, str], list[str]]:
    """Read unique proceedings titles from the publisher's DOI deposit."""
    container = f"{year} {CONFERENCE_NAMES[slug]}"
    query = {"filter": f"prefix:10.1109,container-title:{container}", "select": "DOI,title,container-title", "rows": 1000}
    edition = f"{slug.upper()}{year}"
    titles: dict[str, set[str]] = {}
    sources = []
    while True:
        offset = len(sources) * query["rows"]
        url = f"{CROSSREF}?{urlencode({**query, 'offset': offset})}"
        data = fetcher.fetch(url, f"cvf/{edition}-crossref-{offset}.json", "json", delay=0.5)
        message = json.loads(data)["message"]
        for item in message["items"]:
            if item.get("container-title") != [container] or not item.get("title"):
                continue
            key = _doi_title(clean(item["title"][0]))
            titles.setdefault(key, set()).add(item["DOI"])
        sources.append(url)
        if offset + len(message["items"]) >= message["total-results"]:
            break
        if len(message["items"]) != query["rows"]:
            raise FetchError(f"{edition}: incomplete Crossref proceedings metadata")
    return {key: next(iter(dois)) for key, dois in titles.items() if len(dois) == 1}, sources


def collect(slug: str, years: list[int], fetcher: Fetcher, log=print) -> dict[int, tuple[list[dict], list[str]]]:
    results = {}
    for year in years:
        if slug == "iccv" and year % 2 == 0:
            continue
        edition = f"{slug.upper()}{year}"
        index = f"{CVF}/{edition}?day=all"
        html = fetcher.fetch(index, f"cvf/{edition}.html", "html").decode("utf-8")
        records = parse_index(html, slug, year)
        sources = [index]
        dois = {}
        try:
            dois, crossref_sources = crossref_dois(slug, year, fetcher)
            sources.extend(crossref_sources)
        except FetchError as error:
            log(f"  no Crossref DOI metadata for {edition}: {error}")
        title_counts = Counter(_doi_title(record["title"]) for record in records)
        for record in records:
            key = _doi_title(record["title"])
            if title_counts[key] == 1:
                record["doi"] = dois.get(key)

        abstracts = {}
        if year in PROGRAMS[slug]:
            site = f"https://{slug}.thecvf.com"
            program_url = f"{site}/static/virtual/data/{slug}-{year}-orals-posters.json"
            data = fetcher.fetch(program_url, f"cvf/{slug}-{year}-program.json", "json")
            program = json.loads(data)
            events = program["results"]
            if len(events) != program["count"]:
                raise FetchError(f"{edition}: incomplete conference program ({len(events)}/{program['count']} events)")
            abstracts = program_metadata(events, records, slug, year)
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

        def abstract(record: dict) -> str | None:
            url = record["url"]
            if not url.startswith(CVF + "/"):
                return abstracts.get(record["id"])
            name = url.rsplit("/", 1)[-1]
            try:
                paper = fetcher.fetch(url, f"cvf/{edition}/{name}", "html", retries=3, quiet=True)
            except FetchError as error:
                if not str(error).endswith(("HTTP 404", "HTTP 410")):
                    raise
                return abstracts.get(record["id"])
            return parse_abstract(paper.decode("utf-8")) or abstracts.get(record["id"])

        with ThreadPoolExecutor(max_workers=8) as workers:
            for record, value in zip(records, workers.map(abstract, records)):
                record["abstract"] = value
        log(f"{edition}: {len(records)} main papers, {sum(bool(r['abstract']) for r in records)} abstracts, "
            f"{sum(bool(r['doi']) for r in records)} DOIs, {sum(bool(r['presentation']) for r in records)} presentation types")
        results[year] = records, sources
    return results
