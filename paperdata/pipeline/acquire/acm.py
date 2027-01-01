"""ACM conference proceedings and official track rosters."""

from __future__ import annotations

import json
import re

from ..dataset import VENUES, VOLUMES
from . import acm_guide, acm_metadata
from .http import Fetcher, FetchError
from .text import clean, clean_abstract, clean_or_none, title_key

_VOLUMES = {
    "kdd": {
        2023: ("3580305",),
        2024: ("3637528",),
        2025: ("3690624", "3711896"),
        2026: ("3770854", "3770855"),
    },
    "acmmm": {2023: ("3581783",), 2024: ("3664647",), 2025: ("3746027",), 2026: ("3767308",)},
    "www": {2023: ("3543507",), 2024: ("3589334",), 2025: ("3696410",), 2026: ("3774904",)},
    "sigir": {2023: ("3539618",), 2024: ("3626772",), 2025: ("3726302",), 2026: ("3805712",)},
}
_TOC = {
    ("kdd", 2023): "https://kdd.org/kdd2023/wp-content/uploads/2023/08/toc.html",
    ("sigir", 2023): "https://www.sigir.org/sigir2023/program/proceedings/",
    ("sigir", 2024): "https://sigir-2024.github.io/proceedings.html",
    ("sigir", 2025): "https://sigir2025.dei.unipd.it/proceedings.html",
    **{
        ("www", year): f"https://www.sigweb.hosting.acm.org/toc/www{suffix}.html"
        for year, suffix in ((2023, "23"), (2024, "24"), (2025, "25a"), (2026, "26a"))
    },
}
_DOI = re.compile(r"10\.1145/\d+\.\d+")
_SESSIONS = re.compile(r"<h2\b[^>]*>\s*SESSION:\s*(.*?)</h2>", re.I | re.S)
_ARTICLES = re.compile(
    r'<h3\b[^>]*>\s*<a\b[^>]*class="DLtitleLink"[^>]*href="([^"]+)"[^>]*>(.*?)</a>\s*</h3>', re.I | re.S
)
_AUTHOR_LIST = re.compile(r'<ul\b[^>]*class="DLauthors"[^>]*>(.*?)</ul>', re.I | re.S)
_AUTHOR = re.compile(r"<li\b[^>]*>(.*?)</li>", re.I | re.S)
_ABSTRACT = re.compile(r'<div\b[^>]*class="DLabstract"[^>]*>(.*?)</div>\s*</div>', re.I | re.S)
_AUXILIARY = re.compile(
    r"^(?:session:\s*)?(?:keynote|demos?\b|SIRIP\b|doctoral consortium|workshops?\b|"
    r"(?:hands on |lecture style )?tutorials?\b|panel\b|poster previews?\b)",
    re.I,
)
_TRACK_SECTIONS = (
    ("applied data", "Applied Data Science"),
    ("dataset and benchmark", "Datasets and Benchmarks"),
    ("datasets and benchmarks", "Datasets and Benchmarks"),
    ("industry", "Industry"),
    ("short", "Short"),
    ("reproducibility", "Reproducibility"),
    ("perspective", "Perspectives"),
    ("resource paper", "Resources"),
    ("low resource", "Low Resource Environments"),
)


def parse_toc(html: str, slug: str, year: int, volume: str) -> dict[str, dict]:
    """Parse the publisher-exported table of contents hosted by the conference."""
    records = {}
    sections = list(_SESSIONS.finditer(html))
    for section, following in zip(sections, sections[1:] + [None], strict=False):
        label = clean(section.group(1))
        if _AUXILIARY.match(label):
            continue
        lower = label.lower().removeprefix("session: ")
        track = next((value for prefix, value in _TRACK_SECTIONS if lower.startswith(prefix)), "Main")
        if "web4good" in lower:
            track = "Web4Good"
        topic = (
            None if slug == "kdd" or track != "Main" or lower.startswith("poster session") else label
        )
        presentation = "Poster" if lower.startswith("poster session") else None
        contents = html[section.end() : following.start() if following else len(html)]
        articles = list(_ARTICLES.finditer(contents))
        for article, following_article in zip(articles, articles[1:] + [None], strict=False):
            doi = _DOI.search(article.group(1))
            if doi is None or not doi[0].startswith(f"10.1145/{volume}."):
                continue
            metadata = contents[
                article.end() : following_article.start() if following_article else len(contents)
            ]
            names = _AUTHOR_LIST.search(metadata)
            abstract = _ABSTRACT.search(metadata)
            records[doi[0]] = acm_metadata.record(
                slug,
                year,
                doi[0],
                title=acm_metadata.title_text(article.group(2)),
                authors=[clean(name) for name in _AUTHOR.findall(names[1])] if names else [],
                abstract=clean_or_none(abstract[1]) if abstract else None,
                pdf_url=f"https://dl.acm.org/doi/pdf/{doi[0]}",
                track=track,
                topic=topic,
                presentation=presentation,
            )
    if not records:
        raise FetchError(f"no papers parsed from ACM proceedings {volume}")
    return records


# Printed section boundaries for books with missing or incomplete online TOC exports.
# Companion volumes are separate ISBNs and are never queried. Each source listed
# below identifies the corresponding archive, paper roster, or printed sections.
_PAGES = {
    "3637528": ((5, 4733, "Main"), (4741, 6409, "Applied Data Science")),
    "3581783": ((7, 9281, "Main"), (9282, 9335, "Brave New Ideas")),
    "3664647": (
        (8, 11118, "Main"),
        (11119, 11122, "Reproducibility"),
        (11137, 11193, "Brave New Ideas"),
    ),
    "3746027": (
        (5, 12139, "Main"),
        (12140, 12555, "Brave New Ideas"),
        (12556, 13470, "Datasets"),
        (13669, 13685, "Reproducibility"),
    ),
    "3767308": (
        (7, 16487, "Main"),
        (16488, 16716, "Brave New Ideas"),
        (16717, 17095, "Datasets"),
        (17096, 17099, "Reproducibility"),
    ),
    "3696410": ((8, 5021, "Main"), (5022, 5375, "Web4Good")),
    "3774904": (
        (7, 7690, "Main"),
        (7691, 8304, "Industry"),
        (8305, 8796, "Short"),
        (8797, 9834, "Web4Good"),
    ),
    "3726302": (
        (9, 2544, "Main"),
        (2545, 3094, "Short"),
        (3095, 3124, "Low Resource Environments"),
        (3125, 3397, "Reproducibility"),
        (3398, 3842, "Resources"),
        (3843, 3953, "Perspectives"),
    ),
    "3805712": (
        (4, 2643, "Main"),
        (2644, 2789, "Perspectives"),
        (2790, 3091, "Reproducibility"),
        (3092, 3567, "Resources"),
        (3568, 4432, "Short"),
        (4433, 5128, "Industry"),
        (5256, 5307, "Low Resource Environments"),
    ),
}
_SCOPE_SOURCES = {
    ("kdd", 2024): tuple(
        f"https://www.kdd.org/kdd2024/{track}-track-papers/"
        for track in ("research", "applied-data-science")
    ),
    ("acmmm", 2023): (
        "https://www.acmmm2023.org/list-of-accepted-papers-to-the-main-track/",
        "https://www.acmmm2023.org/bni-program/",
        "https://dblp.org/db/conf/mm/mm2023.html",
    ),
    ("acmmm", 2024): (
        "https://2024.acmmm.org/regular-papers",
        "https://dblp.org/db/conf/mm/mm2024.html",
    ),
    ("acmmm", 2025): (
        "https://acmmm2025.org/accepted-regular-papers/",
        "https://acmmm2025.org/accepted-papers-brave-new-ideas/",
        "https://acmmm2025.org/accepted-papers-datasets/",
        "https://dblp.org/db/conf/mm/mm2025.html",
    ),
    ("acmmm", 2026): ("https://www.acmmm.org/",),
    ("www", 2025): ("https://dblp.org/db/conf/www/www2025.html",),
    ("www", 2026): ("https://dblp.org/db/conf/www/www2026.html",),
    ("sigir", 2025): (
        "https://sigir2025.dei.unipd.it/accepted-papers.html",
        "https://dblp.org/db/conf/sigir/sigir2025.html",
    ),
    ("sigir", 2026): ("https://dblp.org/db/conf/sigir/sigir2026.html",),
}
_KDD2025 = {
    f"https://kdd2025.kdd.org/{path}-track-papers-2/": track
    for path, track in (
        ("research", "Main"),
        ("applied-data-science-ads", "Applied Data Science"),
        ("datasets-and-benchmarks", "Datasets and Benchmarks"),
    )
}
_KDD2026 = "https://kdd2026.kdd.org/papers/"
_KDD_CODES = {
    "rtp": "Main",
    "ads": "Applied Data Science",
    "dtb": "Datasets and Benchmarks",
    "ais": "AI for Sciences",
    "bsi": "Blue Sky Ideas",
}
_SIGIR2024 = "https://sigir-2024.github.io/infofiles/sigir2024-papers.updated.v3.jsonl"


def _kdd_roster(year: int, fetcher: Fetcher) -> tuple[dict[str, tuple[str, list[str]]], list[str]]:
    roster = {}
    if year == 2025:
        for url, track in _KDD2025.items():
            html = fetcher.fetch(url, f"acm/kdd/2025/{url.split('/')[-2]}.html", "html").decode("utf-8")
            roster.update({doi: (track, []) for doi in _DOI.findall(html)})
        return roster, list(_KDD2025)
    html = fetcher.fetch(_KDD2026, "acm/kdd/2026/roster.html", "html").decode("utf-8")
    for match in re.finditer(r"const cycle[12]Papers = (\[.*?\])\.map\(", html, re.S):
        for entry in json.loads(match[1]):
            doi = _DOI.search(entry.get("url") or "")
            if doi and not clean(entry["title"]).lstrip("*").upper().startswith("WITHDRAWN/"):
                authors = [
                    clean(author.partition(" (")[0])
                    for author in entry["authors"].split(";")
                    if clean(author)
                ]
                roster[doi[0]] = (_KDD_CODES[entry["track"]], authors)
    return roster, [_KDD2026]


def sigir_program(html: str) -> dict[str, tuple[str | None, str, str | None]]:
    """Join by published DOI. A paper can have both a talk and a poster."""
    metadata = {}
    for tab in re.split(r'(?=<div id="tab-(?:oral|poster)")', html)[1:]:
        oral = tab.startswith('<div id="tab-oral"')
        mode = "Oral" if oral else "Poster"
        for session in re.split(r'(?=<span class="sname">)', tab):
            heading, *papers = re.split(r'<div class="paper"(?: [^>]*)?>', session)
            name = re.search(r'<span class="sname">(.*?)</span>', heading, re.S)
            topic = clean_or_none(name[1]) if oral and name else None
            # A numbered track or time slot conveys no research subject.
            if topic and re.fullmatch(r"(?:\w+ )?Session (?:[IVXLCDM]+|\d+)", topic, re.I):
                topic = None
            for body in papers:
                doi = re.search(r'<a class="ptitle" href="https://doi.org/(10\.1145/\d+\.\d+)"', body)
                if doi is None:
                    continue
                abstract = re.search(r'<div class="abstxt">(.*?)</div>', body, re.S)
                text = clean_abstract(abstract[1]) if abstract else None
                key = doi[1]
                if key in metadata:
                    previous, presentation, _ = metadata[key]
                    if mode == presentation or previous != text:
                        raise FetchError(f"inconsistent program entries for {key}")
                    if not oral:
                        continue
                metadata[key] = text, mode, topic
    if not metadata:
        raise FetchError("no DOIs in the SIGIR technical program")
    return metadata


def _select_pages(entries: dict[str, dict], volume: str) -> dict[str, str]:
    selected = {}
    for doi, entry in entries.items():
        page = (entry.get("page") or "").split("-")[0]
        if not page.isdecimal():
            continue
        start_page = int(page)
        for first, last, track in _PAGES[volume]:
            if first <= start_page <= last:
                selected[doi] = track
                break
    return selected


def collect(
    slug: str, years: list[int], fetcher: Fetcher, log=print
) -> dict[int, tuple[list[dict], list[str]]]:
    results = {}
    for year in years:
        key = (slug, year)
        volumes = _VOLUMES[slug][year]
        sources = [f"https://dl.acm.org/doi/proceedings/10.1145/{volume}" for volume in volumes]
        sources.extend(_SCOPE_SOURCES.get(key, ()))
        toc = {}
        if url := _TOC.get(key):
            html = fetcher.fetch(url, f"acm/{slug}/{year}/toc.html", "html").decode("utf-8")
            toc = parse_toc(html, slug, year, volumes[0])
            sources.append(url)

        records = toc
        if slug == "kdd" and year >= 2025:
            roster, roster_sources = _kdd_roster(year, fetcher)
            if not roster:
                raise FetchError(f"no DOIs in the official KDD {year} paper roster")
            sources.extend(roster_sources)
            records = {}
            for volume in volumes:
                entries, metadata_sources = acm_metadata.crossref_records(volume, fetcher)
                sources.extend(metadata_sources)
                prefix = f"10.1145/{volume}."
                expected = {doi: track for doi, track in roster.items() if doi.startswith(prefix)}
                if set(expected).difference(entries):
                    indexed, index_url = acm_metadata.dblp_records(volume, fetcher)
                    entries = indexed | entries
                    sources.append(index_url)
                if missing := set(expected).difference(entries):
                    raise FetchError(
                        f"{len(missing)} official KDD {year} DOIs missing in Crossref, including {min(missing)}"
                    )
                for doi, (track, authors) in expected.items():
                    record = acm_metadata.from_metadata(entries[doi], slug, year, track)
                    if not record["authors"]:
                        record["authors"] = authors
                    records[doi] = record
        elif volumes[0] in _PAGES:
            volume = volumes[0]
            entries, metadata_sources = acm_metadata.crossref_records(volume, fetcher)
            sources.extend(metadata_sources)
            if volume in {"3581783", "3774904"}:
                indexed, index_url = acm_metadata.dblp_records(volume, fetcher)
                sources.append(index_url)
                entries = indexed | entries
            tracks = _select_pages(entries, volume)
            records = {}
            for doi, track in tracks.items():
                record = toc.get(doi) or acm_metadata.from_metadata(entries[doi], slug, year, track)
                record["track"] = track
                records[doi] = record

        if key == ("sigir", 2024):
            roster = fetcher.fetch(_SIGIR2024, "acm/sigir/2024/roster.jsonl", "text").decode("utf-8")
            sources.append(_SIGIR2024)
            track_by_title = {}
            tracks_by_authors = {}
            for line in roster.splitlines():
                if line.strip():
                    entry = json.loads(line)
                    code = entry["submssion_id"][:2]
                    track = {"fp": "Main", "sp": "Short", "rr": "Resources", "pp": "Perspectives"}.get(
                        code
                    )
                    track_by_title[title_key(entry["title"])] = track
                    authors = tuple(title_key(author["name"]) for author in entry["authors"])
                    tracks_by_authors.setdefault(authors, set()).add(track)
            for record in records.values():
                title = title_key(record["title"])
                track = track_by_title.get(title)
                if title not in track_by_title:
                    authors = tuple(title_key(author) for author in record["authors"])
                    possible = tracks_by_authors.get(authors, set())
                    track = next(iter(possible)) if len(possible) == 1 else None
                if track is not None:
                    record["track"] = track

        if key == ("sigir", 2026):
            program = VOLUMES[f"{slug}/{year}"]["url"]
            html = fetcher.fetch(program, f"acm/{slug}/{year}/program.html", "html").decode("utf-8")
            sources.append(program)
            for doi, (abstract, presentation, topic) in sigir_program(html).items():
                if doi in records:
                    records[doi]["abstract"] = abstract or records[doi]["abstract"]
                    records[doi]["presentation"] = presentation
                    records[doi]["topic"] = topic

        if not records:
            raise FetchError(f"no published main-conference papers for {slug} {year}")
        papers = list(records.values())
        if slug == "acmmm" and year in acm_guide.PROGRAMS:
            sources.append(acm_guide.apply(year, papers, fetcher))
        abstracts = sum(paper["abstract"] is not None for paper in papers)
        log(f"{VENUES[slug]} {year}: {len(papers)} papers, {abstracts} abstracts")
        results[year] = (papers, sources)
    return results
