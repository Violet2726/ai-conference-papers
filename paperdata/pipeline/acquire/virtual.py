"""ICLR, ICML and NeurIPS from official proceedings and conference programmes.

Programmes supply presentations, topical areas and abstracts. When formal
proceedings are available, their main-conference books define the paper list.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict

from . import byline, proceedings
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


def _kind(event: dict) -> str:
    return str(event.get("eventtype") or event.get("event_type") or "").lower()


def presentation(event: dict) -> str:
    decision = str(event.get("decision") or "").lower()
    kind = _kind(event)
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
    posters = [e for e in events if _kind(e) == "poster"]
    return min(posters or events, key=lambda e: int(e.get("id") or 0))


def _authors(event: dict) -> list[str]:
    names = (a.get("fullname") if isinstance(a, dict) else a for a in event.get("authors") or [])
    return [value for name in names if (value := clean(name))]


def _title(event: dict) -> tuple[str | None, str]:
    return event.get("_track"), title_key(clean(event.get("name")))


def group_events(events: list[dict]) -> list[list[dict]]:
    """Resolve explicit paper links and programme relations before considering titles."""
    by_id = {e.get("id"): e for e in events}
    if None in by_id or len(by_id) != len(events):
        raise FetchError("missing or duplicate programme event ID")
    # A renamed talk can precede its poster. Either side can be the only
    # one naming the other. Ignore pointers outside the selected tracks.
    adjacent = {i: set() for i in by_id}
    anchors = {}
    first = {}
    for i, event in by_id.items():
        links = paper_links(event)
        anchors[i] = (
            proceedings.openreview_id(links),
            proceedings.pmlr_link(links),
            event.get("_book"),
        )
        related = [r for r in event.get("related_events_ids") or [] if r in by_id]
        for key in anchors[i]:
            if key:
                related.append(first.setdefault(key, i))
        for other in related:
            adjacent[i].add(other)
            adjacent[other].add(i)

    groups = []
    candidates = defaultdict(set)
    unlinked = defaultdict(list)
    for i in by_id:
        if i not in adjacent:
            continue
        component = set()
        pending = [i]
        while pending:
            current = pending.pop()
            if current in adjacent:
                component.add(current)
                pending.extend(adjacent.pop(current))
        if any(
            len(set(keys) - {None}) > 1 for keys in zip(*(anchors[j] for j in component), strict=True)
        ):
            raise FetchError(f"conflicting paper identifiers for events {sorted(component)}")
        group = [by_id[j] for j in sorted(component)]
        if len(group) == 1 and not any(anchors[i]) and _title(group[0])[1]:
            unlinked[_title(group[0])].append(group[0])
            continue
        for event in group:
            candidates[_title(event)].add(len(groups))
        groups.append(group)

    for key, entries in unlinked.items():
        choices = candidates[key]
        if len(choices) > 1:
            raise FetchError(f"ambiguous title for programme event {entries[0]['id']}")
        target = groups[next(iter(choices))] if choices else []
        # Title alone cannot collapse two independently listed posters.
        possible = [*target, *entries]
        if sum(_kind(e) == "poster" for e in possible) > 1:
            raise FetchError(f"ambiguous posters for programme event {entries[0]['id']}")
        names = {tuple(map(title_key, authors)) for e in possible if (authors := _authors(e))}
        if len(names) > 1:
            raise FetchError(f"conflicting bylines for programme event {entries[0]['id']}")
        target.extend(sorted(entries, key=lambda e: e["id"]))
        if not choices:
            groups.append(target)
    return groups


def build_records(slug: str, year: int, program: dict, abstracts: dict, log=print) -> list[dict]:
    venue, site = SITES[slug]
    volume_url = proceedings.BOOK.format(slug=slug, year=year)
    events = []
    skipped = 0
    for event in program.get("results", []) if isinstance(program, dict) else program:
        if not isinstance(event, dict) or not clean(event.get("name")):
            continue
        kind = _kind(event)
        decision = str(event.get("decision") or "")
        if kind not in EVENT_TYPES or re.search(r"reject|withdraw", decision, re.I):
            continue
        track = event_track(event, venue, year)
        if track is None:
            skipped += 1
            continue
        url = str(event.get("paper_url") or "")
        book = url if proceedings.book_pdf(url, volume_url) else None
        events.append({**event, "_track": track, "_book": book})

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
        authors = _authors(main)
        url = pdf = None
        proceedings_url = next((e["_book"] for e in ordered if e["_book"]), None)
        if pmlr_ref := proceedings.pmlr_link(links):
            volume, key = pmlr_ref
            url = f"https://proceedings.mlr.press/{volume}/{key}.html"
            pdf = f"https://openreview.net/pdf?id={oid}" if oid else None
        elif proceedings_url:
            url = proceedings_url
            pdf = proceedings.book_pdf(url, volume_url)
        elif oid:
            url = f"https://openreview.net/forum?id={oid}"
            pdf = f"https://openreview.net/pdf?id={oid}"
        else:
            # Programme links may be placeholders or unrelated external material.
            path = main.get("virtualsite_url") or f"/virtual/{year}/poster/{main.get('id')}"
            if not isinstance(path, str) or not re.fullmatch(
                rf"/virtual/{year}/[a-zA-Z0-9_-]+/\d+/?", path
            ):
                raise FetchError(f"{venue} {year}: unexpected programme path")
            url = site + path
        paper_id = f"{slug}-{year}-{oid or main.get('id')}"
        title = clean(main.get("name"))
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
        linked = by_url.get(url)
        forum = fields.get("openreview_id")
        discussion = by_forum.get(forum)
        if linked and discussion and linked["id"] != discussion["id"]:
            raise FetchError(f"{url}: conflicting programme URL and forum matches")
        record = linked or discussion
        if not record and key and published_titles[key] == 1:
            record = by_title.get(key)
        if record and forum and record["openreview_id"] not in (None, forum):
            raise FetchError(f"{url}: conflicting published and programme OpenReview IDs")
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
        else:
            papers, proceedings_sources = proceedings.conference_book(slug, year, fetcher)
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
        if papers and slug != "iclr":
            sources.extend(proceedings.fill_published_metadata(slug, year, records, programme, fetcher))
        if papers:
            sources.extend(byline.verify(records, fetcher))
        results[year] = records, sources
    return results
