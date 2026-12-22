"""Presentation evidence from the official main-conference program guide."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable
from difflib import SequenceMatcher
from io import BytesIO

from .http import Fetcher, FetchError
from .text import title_key

GUIDES = {2026: "https://media.eventhosts.cc/Conferences/CVPR2026/CVPR_main_conf_2026_15.pdf"}
_SESSION = re.compile(r"\b(Oral|Poster)\s+Session\s+(\d+[A-Z]?)\b")
_ROW = re.compile(r"^(\d{1,3})\s+(.+)")
_HEADER = re.compile(
    r"\bPROGRAM GUIDE|\|\s*CVPR 20\d\d|\d{1,2}:\d\d\s*[-–]|\s*[-–]\s*(?:Award candidate|Highlight) paper"
)
_SYMBOL = re.compile(r"\\(alpha|beta|gamma|delta|phi|pi|mu|omega|theta|sigma|lambda)\b", re.I)
_RANK = {"Poster": 1, "Spotlight": 2, "Oral": 3}


def _key(text: str) -> str:
    def letter(m: re.Match[str]) -> str:
        return unicodedata.lookup("GREEK SMALL LETTER " + m[1].upper().replace("LAMBDA", "LAMDA"))

    return title_key(re.sub(r"(?<=\d)\s*deg\b", "", _SYMBOL.sub(letter, text), flags=re.I))


def sessions(pages: Iterable[str]):
    """The numbered main sessions begin after the agenda and Findings listing."""
    active = False
    track = None
    lines: list[str] = []
    for page in pages:
        if not active and "Award candidate paper" not in page:
            continue
        active = True
        for raw in page.splitlines():
            line = raw.strip(" \t\r\n").replace("\x07", " ")
            event = _SESSION.search(line)
            if event or _HEADER.search(line):
                if event and lines:
                    yield track, " ".join(lines)
                    lines = []
                if event:
                    track = event[1]
                continue
            if not track or not line:
                continue
            row = _ROW.fullmatch(line)
            if row:
                if lines:
                    yield track, " ".join(lines)
                lines = [row[2]]
            elif lines:
                lines.append(line)
    if lines:
        yield track, " ".join(lines)


def _team(record: dict) -> set[str]:
    return {_key(n) for n in record["authors"] if len(_key(n)) >= 4}


def matches(records: list[dict], pages: Iterable[str]):
    titles = defaultdict(list)
    prefixes = defaultdict(set)
    writers = defaultdict(set)
    teams = {}
    by_id = {r["id"]: r for r in records}
    for record in records:
        pid = record["id"]
        name = _key(record["title"])
        titles[name].append(pid)
        if len(name) >= 8:
            prefixes[name[:8]].add(name)
        names = teams[pid] = _team(record)
        for name in names:
            writers[name].add(pid)
    for track, raw in sessions(pages):
        field, sep, names = raw.partition(",\u2002")
        key = _key(field)
        if not key:
            continue
        hits = titles[key]
        if len(hits) == 1:
            pid = hits[0]
            if sep and any(n in _key(names) for n in teams[pid]):
                yield pid, track, raw, "title"
            continue
        # A line break may consume the publisher's author separator.
        # Match a full unique title prefix and require independent author evidence.
        if len(key) >= 8:
            combined = _key(raw)
            candidates = [
                titles[name][0]
                for name in prefixes[key[:8]]
                if len(titles[name]) == 1
                and combined.startswith(name)
                and any(n in combined[len(name) :] for n in teams[titles[name][0]])
            ]
            if len(candidates) == 1:
                yield candidates[0], track, raw, "byline"
                continue
        if not sep:
            continue
        people = {_key(n) for n in names.split(",")}
        votes = Counter(pid for n in people for pid in writers[n])
        proposals = []
        for pid, count in votes.items():
            if count < 2 or count * 5 < 3 * len(teams[pid]):
                continue
            title = _key(by_id[pid]["title"])
            score = SequenceMatcher(a=title, b=key, autojunk=False).ratio()
            if score >= 0.74 or (count == len(teams[pid]) and score >= 0.5):
                proposals.append((score, pid))
        proposals.sort(reverse=True)
        if proposals and (len(proposals) == 1 or proposals[0][0] - proposals[1][0] >= 0.1):
            yield proposals[0][1], track, raw, "team"


def apply(records: list[dict], pages: Iterable[str]) -> None:
    choices = {}
    for pid, track, raw, _ in matches(records, pages):
        kind = "Oral" if track == "Oral" else "Spotlight" if "❉" in raw else "Poster"
        if _RANK[kind] > _RANK.get(choices.get(pid), 0):
            choices[pid] = kind
    if not choices:
        raise FetchError("Main conference presentation evidence is missing")
    for r in records:
        r["presentation"] = choices.get(r["id"])


def read(year: int, records: list[dict], fetcher: Fetcher) -> str:
    from pypdf import PdfReader

    url = GUIDES[year]
    data = fetcher.fetch(url, f"cvf/program-{year}.pdf", "pdf")
    doc = PdfReader(BytesIO(data))
    apply(records, (p.extract_text() for p in doc.pages))
    return url
