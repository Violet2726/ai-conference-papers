"""ICLR, ICML and NeurIPS from the official conference sites' structured programmes.

Each ``<venue>.cc/static/virtual/data/<venue>-<year>-orals-posters.json`` lists
poster and oral events. Events are filtered to the main-conference tracks,
merged per paper (an oral usually also has a poster event) and enriched with
PMLR proceedings links for ICML.
"""
from __future__ import annotations

import json
import re
from typing import Optional

from .http import FetchError, Fetcher
from .text import clean, clean_or_none, paper_record, title_key

SITES = {"iclr": ("ICLR", "https://iclr.cc"), "icml": ("ICML", "https://icml.cc"), "neurips": ("NeurIPS", "https://neurips.cc")}
PROGRAM = "{site}/static/virtual/data/{slug}-{year}-orals-posters.json"
ABSTRACTS = "{site}/static/virtual/data/{slug}-{year}-abstracts.json"

# PMLR volume of each ICML; unknown years are looked up on the PMLR index page.
PMLR_VOLUMES = {2023: "v202", 2024: "v235", 2025: "v267", 2026: "v306"}
PMLR_BIB = "https://proceedings.mlr.press/{volume}/assets/bib/bibliography.bib"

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
    "Applications", "Deep Learning and representational learning", "General Machine Learning",
    "Generative models", "Infrastructure", "Machine Learning for Sciences", "Neuroscience and Cognitive Science",
    "Optimization", "Probabilistic Methods", "Reinforcement Learning", "Social Aspects of Machine Learning",
    "Theory", "Unsupervised and Self-supervised learning",
}
_OPENREVIEW = re.compile(r"openreview\.net/(?:forum|pdf)\?id=([A-Za-z0-9_-]+)")
_PMLR = re.compile(r"proceedings\.mlr\.press/(v\d+)/([A-Za-z0-9_-]+?)(?:/|\.html|\.pdf)")
_RANK = {"Poster": 1, "Spotlight": 2, "Oral": 3}


def event_track(event: dict, venue: str, year: int) -> Optional[str]:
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
    if kind == "oral" or "oral" in decision or "notable-top-5%" in decision or "outstanding" in decision:
        return "Oral"
    if kind == "spotlight" or "spotlight" in decision or "notable-top-25%" in decision:
        return "Spotlight"
    return "Poster"


def topic_of(event: dict) -> Optional[str]:
    topic = clean(event.get("topic"))
    if topic:
        if "->" not in topic:
            topic = re.sub(r"(?<=\S)/(?=\S)", "->", topic, count=1)  # NeurIPS 2023 used "A/B"
        return topic
    for keyword in event.get("keywords") or []:
        if keyword in ICLR_AREAS:
            return keyword
    return None


def openreview_id(event: dict) -> Optional[str]:
    """OpenReview forum id from the paper link or event media.

    Oral events of ICLR 2025/2026 and NeurIPS 2025 carry placeholder links such as
    ``forum?id=2025-Oral--7534-a5745671``; real ids are 8-14 characters long.
    """
    links = [event.get("paper_url")] + [m.get("uri") for m in event.get("eventmedia") or [] if isinstance(m, dict)]
    for link in links:
        match = _OPENREVIEW.search(str(link or ""))
        if match and 8 <= len(match.group(1)) <= 14:
            return match.group(1)
    return None


def pmlr_link(event: dict) -> Optional[tuple[str, str]]:
    links = [event.get("paper_url")] + [m.get("uri") for m in event.get("eventmedia") or [] if isinstance(m, dict)]
    for link in links:
        match = _PMLR.search(str(link or ""))
        if match:
            return match.group(1), match.group(2)
    return None


def _bib_field(entry: str, name: str) -> Optional[str]:
    match = re.search(rf"\b{name}\s*=\s*\{{", entry)
    if not match:
        return None
    depth, start = 1, match.end()
    for position in range(start, len(entry)):
        char = entry[position]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return entry[start:position]
    return None


def parse_pmlr_bib(text: str) -> dict[str, tuple[str, str]]:
    """Map normalised titles to ``(volume, key)`` for one PMLR volume."""
    index: dict[str, Optional[tuple[str, str]]] = {}
    for entry in re.split(r"\n@InProceedings\{", text, flags=re.I)[1:]:
        title = _bib_field(entry, "title")
        url = _bib_field(entry, "url") or ""
        match = _PMLR.search(url)
        if not title or not match:
            continue
        key = title_key(title)
        index[key] = None if key in index else (match.group(1), match.group(2))  # ambiguous titles -> None
    return {k: v for k, v in index.items() if v}


def pmlr_volume(fetcher: Fetcher, year: int) -> Optional[str]:
    if year in PMLR_VOLUMES:
        return PMLR_VOLUMES[year]
    try:
        html = fetcher.fetch("https://proceedings.mlr.press/", f"pmlr/index-{year}.html", "html").decode("utf-8", "replace")
    except FetchError:
        return None
    match = re.search(rf'href="(v\d+)"[^<]*<b>Volume \d+</b></a>\s*Proceedings of ICML {year}\b', html)
    return match.group(1) if match else None


def _primary(events: list[dict]) -> dict:
    posters = [e for e in events if str(e.get("eventtype") or e.get("event_type") or "").lower() == "poster"]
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
        oid = openreview_id(event)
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
        related = next((by_event[r] for r in event.get("related_events_ids") or [] if r in by_event), None)
        group = related if related is not None else by_title.get(key)
        if group is None:
            group = []
            groups.append(group)
            by_title[key] = group
        group.append(event)
        by_event[event.get("id")] = group
    return groups


def build_records(slug: str, year: int, program: dict, abstracts: dict, pmlr: dict, log=print) -> list[dict]:
    venue, site = SITES[slug]
    events = []
    skipped = 0
    for event in program.get("results", program if isinstance(program, list) else []):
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
    pmlr_hits = 0
    for group in group_events(events):
        main = _primary(group)
        ordered = [main] + [e for e in group if e is not main]
        oid = next((openreview_id(e) for e in ordered if openreview_id(e)), None)
        abstract = next((clean(e.get("abstract") or abstracts.get(str(e.get("id")))) for e in ordered
                         if clean(e.get("abstract") or abstracts.get(str(e.get("id"))))), None)
        topic = next((topic_of(e) for e in ordered if topic_of(e)), None)
        best = max((presentation(e) for e in group), key=_RANK.__getitem__)
        authors = [clean(a.get("fullname") if isinstance(a, dict) else a) for a in main.get("authors") or []]
        authors = [a for a in authors if a]
        # Oral and poster events occasionally carry different titles (renamed papers); the
        # one found in the PMLR proceedings is the published title.
        titles = [clean(e.get("name")) for e in ordered]
        title = next((t for t in titles if title_key(t) in pmlr), titles[0])

        url = pdf = None
        pmlr_ref = next((pmlr_link(e) for e in ordered if pmlr_link(e)), None) or pmlr.get(title_key(title))
        proceedings = next((str(e.get("paper_url")) for e in ordered
                            if "proceedings.neurips.cc" in str(e.get("paper_url") or "")), None)
        if pmlr_ref:
            volume, key = pmlr_ref
            url = f"https://proceedings.mlr.press/{volume}/{key}.html"
            pdf = f"https://proceedings.mlr.press/{volume}/{key}/{key}.pdf"
            pmlr_hits += 1
        elif proceedings:
            url = proceedings
            pdf = re.sub(r"-Abstract-(.+)\.html$", r"-Paper-\1.pdf", proceedings.replace("/hash/", "/file/"))
            pdf = pdf if pdf.endswith(".pdf") else None
        elif oid:
            url = f"https://openreview.net/forum?id={oid}"
            pdf = f"https://openreview.net/pdf?id={oid}"
        else:
            # Valid OpenReview links were handled above; any left are placeholders.
            links = (str(e.get("paper_url") or "") for e in ordered)
            url = next((u for u in links if u.startswith("https://") and "openreview.net" not in u), None)
            url = url or site + str(main.get("virtualsite_url") or f"/virtual/{year}/poster/{main.get('id')}")
        records.append(paper_record(
            id=f"{slug}-{year}-{oid or main.get('id')}",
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
        ))
    extra = f", {pmlr_hits} linked to PMLR" if pmlr else ""
    log(f"{venue} {year}: {len(records)} papers from {len(events)} events ({skipped} non-main-track events dropped{extra})")
    return records


def collect(slug: str, years: list[int], fetcher: Fetcher, log=print) -> dict[int, tuple[list[dict], list[str]]]:
    venue, site = SITES[slug]
    results = {}
    for year in years:
        url = PROGRAM.format(site=site, slug=slug, year=year)
        program = json.loads(fetcher.fetch(url, f"{slug}/{year}.json", "json"))
        sources = [url]
        events = program.get("results", []) if isinstance(program, dict) else program
        abstracts: dict = {}
        if events and sum(1 for e in events if isinstance(e, dict) and e.get("abstract")) < 0.5 * len(events):
            abstracts_url = ABSTRACTS.format(site=site, slug=slug, year=year)
            try:
                abstracts = json.loads(fetcher.fetch(abstracts_url, f"{slug}/{year}-abstracts.json", "json"))
                sources.append(abstracts_url)
            except FetchError as error:
                log(f"  no separate abstracts file for {venue} {year}: {error}")
        pmlr: dict = {}
        if slug == "icml":
            volume = pmlr_volume(fetcher, year)
            if volume:
                bib_url = PMLR_BIB.format(volume=volume)
                try:
                    text = fetcher.fetch(bib_url, f"pmlr/{volume}.bib", "bib").decode("utf-8", "replace")
                    pmlr = parse_pmlr_bib(text)
                    sources.append(bib_url)
                except FetchError as error:
                    log(f"  PMLR {volume} unavailable: {error}")
        results[year] = (build_records(slug, year, program, abstracts, pmlr, log), sources)
    return results
