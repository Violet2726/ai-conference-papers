"""ICLR, ICML and NeurIPS from official proceedings and conference programmes.

Programmes supply presentations, topical areas and abstracts. When formal
proceedings are available, their main-conference books define the paper list.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode, urljoin

from .http import Fetcher, FetchError
from .text import clean, clean_or_none, paper_record, title_key

SITES = {
    "iclr": ("ICLR", "https://iclr.cc"),
    "icml": ("ICML", "https://icml.cc"),
    "neurips": ("NeurIPS", "https://neurips.cc"),
}
PROGRAM = "{site}/static/virtual/data/{slug}-{year}-orals-posters.json"
ABSTRACTS = "{site}/static/virtual/data/{slug}-{year}-abstracts.json"
CROSSREF_WORKS = "https://api.crossref.org/works"

# PMLR volume of each ICML; unknown years are looked up on the PMLR index page.
PMLR_VOLUMES = {2023: "v202", 2024: "v235", 2025: "v267", 2026: "v306"}
PMLR_INDEX = "https://proceedings.mlr.press/{volume}/"
NEURIPS_INDEX = "https://proceedings.neurips.cc/paper_files/paper/{year}"

# Track is decided by the OpenReview group the event was imported from. Anything else
# (journal-track presentations, blog posts, workshops, reproducibility challenge,
# satellite programmes without a paper) is not a main-conference paper.
TRACK_PATTERNS = (
    (re.compile(r"Datasets_and_Benchmarks", re.I), "Datasets and Benchmarks"),
    (re.compile(r"Evaluations_and_Datasets", re.I), "Evaluations and Datasets"),
    (re.compile(r"Position_Paper_Track", re.I), "Position"),
    (re.compile(r"\.cc/\d{4}/Conference\b", re.I), "Main"),
)
EVENT_TYPES = {"poster", "oral", "spotlight"}
# Area labels ICLR 2023 stored among the keywords (later years use the "topic" field).
ICLR_AREAS = {
    "Applications",
    "Deep Learning and representational learning",
    "General Machine Learning",
    "Generative models",
    "Infrastructure",
    "Machine Learning for Sciences",
    "Neuroscience and Cognitive Science",
    "Optimization",
    "Probabilistic Methods",
    "Reinforcement Learning",
    "Social Aspects of Machine Learning",
    "Theory",
    "Unsupervised and Self-supervised learning",
}
_OPENREVIEW = re.compile(r"openreview\.net/(?:forum|pdf)\?id=([A-Za-z0-9_-]+)")
_PMLR = re.compile(r"proceedings\.mlr\.press/(v\d+)/([A-Za-z0-9_-]+?)(?:/|\.html|\.pdf)")
_PMLR_ENTRY = re.compile(
    r'<div class="paper">\s*<p class="title">(.*?)</p>(.*?)</div>',
    re.S,
)
_NEURIPS_ENTRY = re.compile(
    r'<li\b[^>]+data-track="([^"]+)">\s*<div class="paper-content">\s*'
    r'<a title="paper title" href="([^"]+)">(.*?)</a>\s*'
    r'<span class="paper-authors">(.*?)</span>',
    re.S,
)
_NEURIPS_TRACKS = {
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
_RANK = {"Poster": 1, "Spotlight": 2, "Oral": 3}


def event_track(event: dict, venue: str, year: int) -> str | None:
    source = str(event.get("sourceurl") or "")
    if f"{venue.lower()}.cc/{year}/" not in source.lower():
        return None
    for pattern, track in TRACK_PATTERNS:
        if pattern.search(source):
            return track
    return None


def presentation(event: dict) -> str:
    decision = str(event.get("decision") or "").lower()
    kind = str(event.get("eventtype") or event.get("event_type") or "").lower()
    if (
        kind == "oral"
        or "oral" in decision
        or "notable-top-5%" in decision
        or "outstanding" in decision
    ):
        return "Oral"
    if kind == "spotlight" or "spotlight" in decision or "notable-top-25%" in decision:
        return "Spotlight"
    return "Poster"


def topic_of(event: dict) -> str | None:
    topic = clean(event.get("topic"))
    if topic:
        if "->" not in topic:
            topic = re.sub(r"(?<=\S)/(?=\S)", "->", topic, count=1)  # NeurIPS 2023 used "A/B"
        return topic
    for keyword in event.get("keywords") or []:
        if keyword in ICLR_AREAS:
            return keyword
    return None


def paper_links(event: dict) -> list[str]:
    links = [event.get("paper_url"), event.get("paper_pdf_url")]
    links.extend(m.get("uri") for m in event.get("eventmedia") or [] if isinstance(m, dict))
    return [link for link in links if isinstance(link, str)]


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


def parse_neurips_index(html: str, index_url: str) -> dict[str, dict]:
    """Read the research tracks of the NeurIPS proceedings book."""
    return {
        urljoin(index_url, path): {
            "title": clean(title),
            "authors": [name.strip() for name in clean(authors).split(",") if name.strip()],
            "track": _NEURIPS_TRACKS[track],
            "pdf_url": urljoin(
                index_url,
                path.replace("/hash/", "/file/").replace("-Abstract", "-Paper").removesuffix(".html")
                + ".pdf",
            ),
        }
        for track, path, title, authors in _NEURIPS_ENTRY.findall(html)
        if track in _NEURIPS_TRACKS
    }


def neurips_proceedings(year: int, fetcher: Fetcher) -> tuple[dict[str, dict], list[str]]:
    index_url = NEURIPS_INDEX.format(year=year)
    cache_name = f"neurips/proceedings-{year}.html"
    if year == 2026 and fetcher.offline and not fetcher.path(cache_name).is_file():
        return {}, []
    try:
        body = fetcher.fetch(index_url, cache_name, "html")
    except FetchError as error:
        if year >= 2026 and str(error).endswith(": HTTP 404"):
            return {}, []
        raise
    html = body.decode("utf-8")
    sources = [index_url]
    # The independent Creative AI book can occupy the root index.
    main_book = re.search(r'href="([^"]+/vol\d+-main-conference)"', html)
    if main_book:
        index_url = urljoin(index_url, main_book.group(1))
        html = fetcher.fetch(index_url, f"neurips/proceedings-{year}-main.html", "html").decode("utf-8")
        sources.append(index_url)
    papers = parse_neurips_index(html, index_url)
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


def _primary(events: list[dict]) -> dict:
    posters = [
        e for e in events if str(e.get("eventtype") or e.get("event_type") or "").lower() == "poster"
    ]
    return min(posters or events, key=lambda e: int(e.get("id") or 0))


def group_events(events: list[dict]) -> list[list[dict]]:
    """Merge the events of one paper.

    Events sharing an OpenReview id belong together. An event without an id
    (orals with placeholder links, ICML 2023-2024) joins the paper named in its
    ``related_events_ids`` (an oral points to its poster, even when the paper
    was renamed in between), otherwise the paper with the same title.
    """
    by_id: dict[str, list[dict]] = {}
    without: list[dict] = []
    for event in events:
        oid = openreview_id(paper_links(event))
        (by_id.setdefault(oid, []) if oid else without).append(event)
    groups = list(by_id.values())
    by_event: dict[object, list[dict]] = {}
    by_title: dict[str, list[dict]] = {}
    for group in groups:
        by_title.setdefault(title_key(clean(group[0].get("name"))), group)
        for event in group:
            by_event[event.get("id")] = group
    for event in without:
        key = title_key(clean(event.get("name")))
        related = next(
            (by_event[r] for r in event.get("related_events_ids") or [] if r in by_event), None
        )
        group = related if related is not None else by_title.get(key)
        if group is None:
            group = []
            groups.append(group)
            by_title[key] = group
        group.append(event)
        by_event[event.get("id")] = group
    return groups


def build_records(slug: str, year: int, program: dict, abstracts: dict, log=print) -> list[dict]:
    venue, site = SITES[slug]
    events = []
    skipped = 0
    for event in program.get("results", []) if isinstance(program, dict) else program:
        if not isinstance(event, dict) or not clean(event.get("name")):
            continue
        kind = str(event.get("eventtype") or event.get("event_type") or "").lower()
        decision = str(event.get("decision") or "")
        if kind not in EVENT_TYPES or re.search(r"reject|withdraw", decision, re.I):
            continue
        track = event_track(event, venue, year)
        if track is None:
            skipped += 1
            continue
        event["_track"] = track
        events.append(event)

    records = []
    for group in group_events(events):
        main = _primary(group)
        ordered = [main] + [e for e in group if e is not main]
        links = [link for e in ordered for link in paper_links(e)]
        oid = openreview_id(links)
        abstract = next(
            (
                clean(e.get("abstract") or abstracts.get(str(e.get("id"))))
                for e in ordered
                if clean(e.get("abstract") or abstracts.get(str(e.get("id"))))
            ),
            None,
        )
        topic = next((topic_of(e) for e in ordered if topic_of(e)), None)
        best = max((presentation(e) for e in group), key=_RANK.__getitem__)
        authors = [
            clean(a.get("fullname") if isinstance(a, dict) else a) for a in main.get("authors") or []
        ]
        authors = [a for a in authors if a]
        url = pdf = None
        proceedings = next(
            (
                str(e.get("paper_url"))
                for e in ordered
                if "proceedings.neurips.cc" in str(e.get("paper_url") or "")
            ),
            None,
        )
        if pmlr_ref := pmlr_link(links):
            volume, key = pmlr_ref
            url = f"https://proceedings.mlr.press/{volume}/{key}.html"
            pdf = f"https://openreview.net/pdf?id={oid}" if oid else None
        elif proceedings:
            url = proceedings
            pdf = re.sub(
                r"-Abstract-(.+)\.html$", r"-Paper-\1.pdf", proceedings.replace("/hash/", "/file/")
            )
            pdf = pdf if pdf.endswith(".pdf") else None
        elif oid:
            url = f"https://openreview.net/forum?id={oid}"
            pdf = f"https://openreview.net/pdf?id={oid}"
        else:
            # Valid OpenReview links were handled above; any left are placeholders.
            urls = (str(e.get("paper_url") or "") for e in ordered)
            url = next(
                (u for u in urls if u.startswith("https://") and "openreview.net" not in u), None
            )
            url = url or site + str(
                main.get("virtualsite_url") or f"/virtual/{year}/poster/{main.get('id')}"
            )
        paper_id = f"{slug}-{year}-{oid or main.get('id')}"
        title = clean(main.get("name"))
        # The ICLR programme export drops the leading math token from this
        # title. Keep the author title confirmed by arXiv:2602.01771 in data.
        if paper_id == "iclr-2026-eXidGkRUFt" and title.startswith(
            ": One LLM Token for Explicit Graph Structural Understanding"
        ):
            title = "$<SOG_k>$" + title
        records.append(
            paper_record(
                id=paper_id,
                venue=venue,
                year=year,
                title=title,
                authors=authors,
                abstract=clean_or_none(abstract),
                track=main["_track"],
                topic=topic,
                presentation=best,
                url=url.replace("http://", "https://", 1),
                pdf_url=pdf,
                openreview_id=oid,
            )
        )
    log(
        f"{venue} {year}: {len(records)} programme papers from {len(events)} events ({skipped} non-main-track events dropped)"
    )
    return records


def reconcile_proceedings(
    slug: str, year: int, programme: list[dict], papers: dict[str, dict], log=print
) -> list[dict]:
    """Keep exactly the published papers, matching events by link, forum or unique title."""
    by_url = {record["url"]: record for record in programme}
    by_forum = {record["openreview_id"]: record for record in programme if record["openreview_id"]}
    by_title = {}
    for record in programme:
        key = title_key(record["title"])
        by_title[key] = None if key in by_title else record
    published_titles = Counter(title_key(fields["title"]) for fields in papers.values())
    used = set()
    records = []
    for url, fields in papers.items():
        key = title_key(fields["title"])
        record = by_url.get(url) or by_forum.get(fields.get("openreview_id"))
        if not record and published_titles[key] == 1:
            record = by_title.get(key)
        if record and record["id"] in used:
            raise FetchError(
                f"{url}: programme paper {record['id']} matches more than one proceedings entry"
            )
        if record:
            used.add(record["id"])
            record = record.copy()
        else:
            suffix = url.rsplit("/", 1)[-1].split("-Abstract", 1)[0].removesuffix(".html")
            record = paper_record(id=f"{slug}-{year}-{suffix}", venue=SITES[slug][0], year=year)
        record.update(
            title=fields["title"],
            authors=fields["authors"] or record["authors"],
            track=fields["track"] or record["track"] or "Main",
            url=url,
            pdf_url=fields["pdf_url"] or record["pdf_url"],
            openreview_id=fields.get("openreview_id") or record["openreview_id"],
        )
        records.append(record)
    log(f"  proceedings: {len(records)} papers, {len(used)} matched to the programme")
    return records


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


def collect(
    slug: str, years: list[int], fetcher: Fetcher, log=print
) -> dict[int, tuple[list[dict], list[str]]]:
    venue, site = SITES[slug]
    results = {}
    for year in years:
        url = PROGRAM.format(site=site, slug=slug, year=year)
        program = json.loads(fetcher.fetch(url, f"{slug}/{year}.json", "json"))
        sources = [url]
        events = program.get("results", []) if isinstance(program, dict) else program
        abstracts: dict = {}
        if events and sum(1 for e in events if isinstance(e, dict) and e.get("abstract")) < 0.5 * len(
            events
        ):
            abstracts_url = ABSTRACTS.format(site=site, slug=slug, year=year)
            try:
                abstracts = json.loads(
                    fetcher.fetch(abstracts_url, f"{slug}/{year}-abstracts.json", "json")
                )
                sources.append(abstracts_url)
            except FetchError as error:
                log(f"  no separate abstracts file for {venue} {year}: {error}")
        papers = {}
        if slug == "icml":
            volume = pmlr_volume(fetcher, year)
            if volume:
                index_url = PMLR_INDEX.format(volume=volume)
                html = fetcher.fetch(index_url, f"pmlr/{volume}.html", "html").decode(
                    "utf-8", "replace"
                )
                papers = parse_pmlr_index(html, year)
                if not papers:
                    raise FetchError(f"{index_url}: proceedings index has no paper entries")
                sources.append(index_url)
        elif slug == "neurips":
            papers, proceedings_sources = neurips_proceedings(year, fetcher)
            sources.extend(proceedings_sources)
        programme = build_records(slug, year, program, abstracts, log)
        records = programme
        if papers:
            records = reconcile_proceedings(slug, year, programme, papers, log)
        if slug == "neurips" and papers:
            dois, doi_source = neurips_dois(year, fetcher)
            if dois:
                titles = Counter(title_key(record["title"]) for record in records)
                for record in records:
                    key = title_key(record["title"])
                    if titles[key] == 1:
                        record["doi"] = dois.get(key)
                sources.append(doi_source)
        if papers:
            sources.extend(fill_published_metadata(slug, year, records, programme, fetcher))
        results[year] = records, sources
    return results
