"""ICLR, ICML and NeurIPS from official proceedings and conference programmes.

Programmes supply presentations, topical areas and abstracts. When formal
proceedings are available, their main-conference books define the paper list.
"""

from __future__ import annotations

import json
import re
from collections import Counter

from . import proceedings
from .http import Fetcher, FetchError
from .text import clean, clean_or_none, paper_record, title_key

SITES = {
    "iclr": ("ICLR", "https://iclr.cc"),
    "icml": ("ICML", "https://icml.cc"),
    "neurips": ("NeurIPS", "https://neurips.cc"),
}
PROGRAM = "{site}/static/virtual/data/{slug}-{year}-orals-posters.json"
ABSTRACTS = "{site}/static/virtual/data/{slug}-{year}-abstracts.json"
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
        oid = proceedings.openreview_id(paper_links(event))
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
        oid = proceedings.openreview_id(links)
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
        proceedings_url = next(
            (
                str(e.get("paper_url"))
                for e in ordered
                if "proceedings.neurips.cc" in str(e.get("paper_url") or "")
            ),
            None,
        )
        if pmlr_ref := proceedings.pmlr_link(links):
            volume, key = pmlr_ref
            url = f"https://proceedings.mlr.press/{volume}/{key}.html"
            pdf = f"https://openreview.net/pdf?id={oid}" if oid else None
        elif proceedings_url:
            url = proceedings_url
            pdf = re.sub(
                r"-Abstract-(.+)\.html$", r"-Paper-\1.pdf", proceedings_url.replace("/hash/", "/file/")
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
            volume = proceedings.pmlr_volume(fetcher, year)
            if volume:
                index_url = proceedings.PMLR_INDEX.format(volume=volume)
                html = fetcher.fetch(index_url, f"pmlr/{volume}.html", "html").decode(
                    "utf-8", "replace"
                )
                papers = proceedings.parse_pmlr_index(html, year)
                if not papers:
                    raise FetchError(f"{index_url}: proceedings index has no paper entries")
                sources.append(index_url)
        elif slug == "neurips":
            papers, proceedings_sources = proceedings.neurips_proceedings(year, fetcher)
            sources.extend(proceedings_sources)
        programme = build_records(slug, year, program, abstracts, log)
        records = programme
        if papers:
            records = reconcile_proceedings(slug, year, programme, papers, log)
        if slug == "neurips" and papers:
            dois, doi_source = proceedings.neurips_dois(year, fetcher)
            if dois:
                titles = Counter(title_key(record["title"]) for record in records)
                for record in records:
                    key = title_key(record["title"])
                    if titles[key] == 1:
                        record["doi"] = dois.get(key)
                sources.append(doi_source)
        if papers:
            sources.extend(proceedings.fill_published_metadata(slug, year, records, programme, fetcher))
        results[year] = records, sources
    return results
