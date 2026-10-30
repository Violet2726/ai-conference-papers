"""AAAI: technical and special tracks from the AAAI OJS proceedings.

Issue pages give the paper list, section (track) and PDF galley; the OJS
OAI-PMH feed adds abstracts, DOIs and structured author names. Journal-track,
senior-member, new-faculty, student-abstract and demo sections are not
main-conference papers and are dropped.
"""
from __future__ import annotations

import datetime as dt
import re
import shutil
import urllib.parse
from typing import Optional
from xml.etree import ElementTree as ET

from .http import FetchError, Fetcher
from .text import clean, clean_or_none, paper_record, strip_tags

BASE = "https://ojs.aaai.org/index.php/AAAI"
ARCHIVE = BASE + "/issue/archive"
OAI = BASE + "/oai"

EXCLUDED_SECTIONS = re.compile(
    r"journal track|senior member|new faculty|student abstract|demonstration|doctoral consortium|"
    r"undergraduate|keynote|invited|\bIAAI\b|\bEAAI\b",
    re.I,
)
SPECIAL_TRACKS = {
    "ai alignment": "AI Alignment",
    "ai for social impact": "AI for Social Impact",
    "safe and robust ai": "Safe and Robust AI",
    "safe, robust and responsible ai": "Safe, Robust and Responsible AI",
}

_ISSUE_LINK = re.compile(r'<a\b[^>]*href="(?P<url>[^"]*/issue/view/(?P<id>\d+))"[^>]*>(?P<label>.*?)</a>', re.S)
_ISSUE_TOKENS = re.compile(
    r'<div class="section">\s*<h2>(?P<section>.*?)</h2>'
    r'|<a id="article-(?P<aid>\d+)"[^>]*>(?P<title>.*?)</a>'
    r'|<div class="authors">(?P<authors>.*?)</div>'
    r'|<a class="obj_galley_link pdf" href="(?P<pdf>[^"]+)"',
    re.S,
)
NS = {
    "o": "http://www.openarchives.org/OAI/2.0/",
    "dc": "http://purl.org/dc/elements/1.1/",
    "oai_dc": "http://www.openarchives.org/OAI/2.0/oai_dc/",
}


def classify_section(name: str) -> Optional[tuple[str, Optional[str]]]:
    """Map an OJS section heading to ``(track, topic)``; ``None`` drops the section.

    "AAAI Technical Track on Computer Vision VIII" -> ("Main", "Computer Vision");
    "AAAI Special Track on AI for Social Impact II" -> ("AI for Social Impact", None).
    """
    text = strip_tags(name)
    if not text or EXCLUDED_SECTIONS.search(text):
        return None
    match = re.match(r"(?:AAAI\s+)?(Technical|Special)\s+Track\s+on\s+(.+)$", text, re.I)
    area = match.group(2) if match else text
    area = re.sub(r"\s+Track$", "", area.strip())
    area = re.sub(r"\s+\([A-Z]{2,}\)$", "", area)      # "Intelligent Robots (ROB)"
    area = re.sub(r"\s+[IVXL]+$", "", area).strip()     # part numbers: "Computer Vision VIII"
    special = SPECIAL_TRACKS.get(area.lower())
    if special:
        return special, None
    if match and match.group(1).lower() == "special":
        raise ValueError(f"unknown AAAI special track {text!r}; add it to SPECIAL_TRACKS and schema.TRACKS")
    return "Main", area


def discover_issues(fetcher: Fetcher, years: list[int], log=print) -> dict[int, list[tuple[str, str]]]:
    """Technical-track issue URLs per year, read from the paginated issue archive."""
    found: dict[int, dict[str, str]] = {}
    for page in range(1, 30):
        url = ARCHIVE if page == 1 else f"{ARCHIVE}/{page}"
        html = fetcher.fetch(url, f"aaai/archive_{page}.html", "html").decode("utf-8", "replace")
        labels = [(m.group("url"), strip_tags(m.group("label"))) for m in _ISSUE_LINK.finditer(html)]
        issue_years = []
        for issue_url, label in labels:
            match = re.search(r"\bAAAI-(\d{2})\b", label)
            if not match:
                continue
            year = 2000 + int(match.group(1))
            issue_years.append(year)
            if year in years and re.search(r"technical tracks?|special tracks?", label, re.I):
                found.setdefault(year, {})[issue_url] = label
        if not labels or (issue_years and max(issue_years) < min(years)):
            break
    return {year: sorted(issues.items(), key=lambda kv: int(kv[0].rsplit("/", 1)[1])) for year, issues in found.items()}


def parse_issue(html: str) -> list[dict]:
    """Articles of one issue page with their section heading and PDF galley."""
    articles: list[dict] = []
    section = ""
    for match in _ISSUE_TOKENS.finditer(html):
        if match.group("section") is not None:
            section = strip_tags(match.group("section"))
        elif match.group("aid"):
            articles.append({"id": match.group("aid"), "title": clean(strip_tags(match.group("title"))),
                             "section": section, "authors": "", "pdf": None})
        elif match.group("authors") is not None and articles:
            articles[-1]["authors"] = strip_tags(match.group("authors"))
        elif match.group("pdf") and articles and articles[-1]["pdf"] is None:
            articles[-1]["pdf"] = match.group("pdf")
    return articles


_NAME_SUFFIXES = {"Jr", "Jr.", "Sr", "Sr.", "II", "III", "IV"}


def _flip(name: str) -> str:
    """OAI creators are "Family, Given" (or "Family, Jr, Given"); display them as "Given Family Jr"."""
    name = clean(name)
    if ", " not in name:
        return name
    family, given = name.split(", ", 1)
    suffix = ""
    if ", " in given and given.split(", ", 1)[0] in _NAME_SUFFIXES:
        suffix, given = given.split(", ", 1)
    return clean(f"{given} {family} {suffix}")


def parse_oai_page(xml: bytes) -> tuple[dict[str, dict], Optional[str], Optional[str]]:
    """Records keyed by article id, the resumption token and an OAI error code."""
    root = ET.fromstring(xml)
    error = root.find("o:error", NS)
    if error is not None:
        return {}, None, error.get("code")
    records = {}
    for record in root.iterfind(".//o:record", NS):
        header = record.find("o:header", NS)
        if header is None or header.get("status") == "deleted":
            continue
        identifier = header.findtext("o:identifier", default="", namespaces=NS)  # oai:ojs.aaai.org:article/33519
        article = re.search(r"article/(\d+)$", identifier)
        meta = record.find(".//oai_dc:dc", NS)
        if article is None or meta is None:
            continue
        descriptions = [clean(e.text) for e in meta.findall("dc:description", NS) if clean(e.text)]
        identifiers = [clean(e.text) for e in meta.findall("dc:identifier", NS) if e.text]
        records[article.group(1)] = {
            "title": clean(meta.findtext("dc:title", default="", namespaces=NS)),
            "authors": [_flip(e.text) for e in meta.findall("dc:creator", NS) if clean(e.text)],
            "abstract": descriptions[0] if descriptions else None,
            "doi": next((i for i in identifiers if i.startswith("10.")), None),
        }
    token = root.find(".//o:resumptionToken", NS)
    return records, (token.text.strip() if token is not None and token.text and token.text.strip() else None), None


class _ExpiredToken(FetchError):
    pass


class _NotCached(FetchError):
    pass


_STAMP = "%Y-%m-%dT%H:%M:%SZ"
MIN_WINDOW = dt.timedelta(seconds=30)
_PARTS = 8


def _harvest_pages(fetcher: Fetcher, folder: str, first_url: str) -> dict[str, dict]:
    records: dict[str, dict] = {}
    token: Optional[str] = None
    for page in range(1, 10_000):
        url = first_url if token is None else f"{OAI}?verb=ListRecords&resumptionToken={urllib.parse.quote(token)}"
        xml = fetcher.fetch(url, f"{folder}/{page:04d}.xml", "xml", delay=0.5, retries=3)
        page_records, token, error = parse_oai_page(xml)
        if error == "badResumptionToken":
            raise _ExpiredToken(f"expired OAI-PMH resumption token at page {page}")
        if error and error != "noRecordsMatch":
            raise FetchError(f"OAI-PMH error {error} at {url}")
        records.update(page_records)
        if not token:
            return records
    raise FetchError("OAI-PMH harvest did not terminate")


def _harvest_window(fetcher: Fetcher, start: dt.datetime, end: dt.datetime, log) -> dict[str, dict]:
    """ListRecords for one datestamp window, cached per window.

    OJS answers HTTP 500 for any page that contains a record it cannot
    serialise. Such a window is split into eight parts and retried, which
    isolates the broken record in a window of at most ``MIN_WINDOW``; that
    window is skipped and its articles are fetched one by one later.
    """
    folder = f"aaai/oai/{start:%Y%m%dT%H%M%S}-{end:%Y%m%dT%H%M%S}"
    root = fetcher.path(folder)
    done, split, skipped = root / "complete", root / "split", root / "skipped"

    def subwindows() -> dict[str, dict]:
        step = (end - start) / _PARTS
        found: dict[str, dict] = {}
        for part in range(_PARTS):
            a = (start + step * part).replace(microsecond=0)
            b = end if part == _PARTS - 1 else (start + step * (part + 1)).replace(microsecond=0) - dt.timedelta(seconds=1)
            if b >= a:
                found.update(_harvest_window(fetcher, a, b, log))
        return found

    # Markers left by earlier runs: a window that had to be split, or a broken one that was skipped.
    if skipped.is_file():
        return {}
    if split.is_file():
        return subwindows()
    if fetcher.offline and not done.is_file():
        raise _NotCached(f"OAI-PMH window {folder} is not cached and --offline is set")
    url = f"{OAI}?verb=ListRecords&metadataPrefix=oai_dc&from={start.strftime(_STAMP)}&until={end.strftime(_STAMP)}"
    try:
        try:
            records = _harvest_pages(fetcher, folder, url)
        except _ExpiredToken:
            shutil.rmtree(root, ignore_errors=True)
            records = _harvest_pages(fetcher, folder, url)
    except _NotCached:
        raise
    except FetchError as error:
        shutil.rmtree(root, ignore_errors=True)
        root.mkdir(parents=True, exist_ok=True)
        if end - start <= MIN_WINDOW:
            skipped.write_text(f"{error}\n", encoding="utf-8")
            log(f"  skipping OAI-PMH window {start:%Y-%m-%d %H:%M:%S}+{(end - start).seconds}s: {error}")
            return {}
        split.write_text(f"{error}\n", encoding="utf-8")
        log(f"  OAI-PMH window {start:%Y-%m-%d %H:%M:%S} .. {end:%Y-%m-%d %H:%M:%S} failed; splitting")
        return subwindows()
    done.parent.mkdir(parents=True, exist_ok=True)
    done.write_text(f"{len(records)}\n", encoding="utf-8")
    return records


def harvest(fetcher: Fetcher, since: dt.date, log=print) -> tuple[dict[str, dict], str]:
    """All OAI-PMH records with datestamps from ``since`` until now, in monthly windows."""
    if fetcher.refresh:
        shutil.rmtree(fetcher.path("aaai/oai"), ignore_errors=True)
    records: dict[str, dict] = {}
    month = dt.datetime(since.year, since.month, 1, tzinfo=dt.timezone.utc)
    last = dt.datetime.now(dt.timezone.utc)
    if fetcher.offline:  # replay the cached harvest only up to the month it reached
        cached = sorted(p.name for p in fetcher.path("aaai/oai").glob("*T*-*T*") if p.is_dir())
        if not cached:
            raise FetchError("no cached OAI-PMH harvest; run the build once without --offline")
        last = dt.datetime.strptime(cached[-1][:15], "%Y%m%dT%H%M%S").replace(tzinfo=dt.timezone.utc)
    while month <= last:
        following = (month + dt.timedelta(days=32)).replace(day=1)
        found = _harvest_window(fetcher, month, following - dt.timedelta(seconds=1), log)
        if found:
            log(f"  OAI-PMH {month:%Y-%m}: {len(found):,} records")
        records.update(found)
        month = following
    return records, f"{OAI}?verb=ListRecords&metadataPrefix=oai_dc&from={since.isoformat()}"


def fetch_record(fetcher: Fetcher, article_id: str) -> Optional[dict]:
    """GetRecord for one article (used for articles the windowed harvest could not return)."""
    url = f"{OAI}?verb=GetRecord&metadataPrefix=oai_dc&identifier=oai:ojs.aaai.org:article/{article_id}"
    try:
        xml = fetcher.fetch(url, f"aaai/oai-records/{article_id}.xml", "xml", delay=0.3, retries=2)
    except FetchError:
        return None
    return parse_oai_page(xml)[0].get(article_id)


def collect(years: list[int], fetcher: Fetcher, log=print) -> dict[int, tuple[list[dict], list[str]]]:
    issues = discover_issues(fetcher, years, log)
    missing = [year for year in years if year not in issues]
    if missing:
        raise FetchError(f"no AAAI technical-track issues found for {missing}")
    oai, oai_url = harvest(fetcher, dt.date(min(years), 1, 1), log)
    log(f"AAAI OAI-PMH: {len(oai):,} records")

    selected: dict[int, list[tuple[dict, str, Optional[str]]]] = {}
    dropped: dict[int, int] = {}
    for year in years:
        selected[year], dropped[year] = [], 0
        for issue_url, label in issues[year]:
            html = fetcher.fetch(issue_url, f"aaai/issue_{issue_url.rsplit('/', 1)[1]}.html", "html", delay=0.3)
            for article in parse_issue(html.decode("utf-8", "replace")):
                placement = classify_section(article["section"] or label)
                if placement is None:
                    dropped[year] += 1
                else:
                    selected[year].append((article, *placement))
    missing = [a["id"] for items in selected.values() for a, _, _ in items if a["id"] not in oai]
    if missing:
        log(f"  fetching {len(missing)} articles missing from the OAI-PMH windows one by one")
        for article_id in missing:
            record = fetch_record(fetcher, article_id)
            if record:
                oai[article_id] = record

    results = {}
    for year in years:
        records = {}
        for article, track, topic in selected[year]:
            meta = oai.get(article["id"], {})
            authors = meta.get("authors") or [a.strip() for a in article["authors"].split(",") if a.strip()]
            pdf = article["pdf"]
            if pdf:
                pdf = pdf.replace("/article/view/", "/article/download/")
            pid = f"aaai-{year}-{article['id']}"
            records[pid] = paper_record(
                id=pid,
                venue="AAAI",
                year=year,
                title=article["title"] or meta.get("title", ""),
                authors=authors,
                abstract=clean_or_none(meta.get("abstract")),
                track=track,
                topic=topic,
                url=f"{BASE}/article/view/{article['id']}",
                pdf_url=pdf,
                doi=meta.get("doi"),
            )
        papers = list(records.values())
        with_abstract = sum(1 for r in papers if r["abstract"])
        log(f"AAAI {year}: {len(papers)} papers from {len(issues[year])} issues "
            f"({dropped[year]} non-main-track items dropped, {with_abstract} with abstract)")
        results[year] = (papers, [url for url, _ in issues[year]] + [oai_url])
    return results
