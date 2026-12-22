"""Match entries in an ACM Multimedia program to an independently registered paper."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from difflib import SequenceMatcher
from io import BytesIO

from .http import Fetcher, FetchError
from .text import clean, title_key

PROGRAMS = {2026: "https://2026.acmmm.org/site/ACMMM2026_Full_Programme.pdf"}
_SLOT = re.compile(r"^(?:(Poster)-\S+|(Oral)-.{1,48}?\d\d:\d\d.\d\d:\d\d)\s+")


def sessions(pages: Iterable[str]):
    for block in re.split(r"(?m)^\s*•\s*", "\n".join(pages)):
        if match := _SLOT.match(block):
            text = clean(block[match.end() :])
            yield match[1] or match[2], title_key(text)


def _variant(key: str, names: set[str], text: str) -> bool:
    """Check title variants only with a matching byline immediately after the title."""
    offsets = [text.find(n) for n in names if n in text]
    if len(offsets) < 2 or len(offsets) * 4 < 3 * len(names):
        return False
    printed = text[: min(offsets)]
    if min(len(printed), len(key)) < 14:
        return False
    if len(offsets) == len(names) and (key.startswith(printed) or key.endswith(printed)):
        return True
    return SequenceMatcher(a=printed, b=key, autojunk=False).ratio() >= 0.82


def presentations(records: list[dict], pages: Iterable[str]) -> dict[str, str]:
    """An oral with a poster is one oral presentation. Never infer publication from a session."""
    names = {}
    keys = {}
    by_start = defaultdict(list)
    by_author = defaultdict(set)
    for r in records:
        pid = r["id"]
        key = keys[pid] = title_key(r["title"])
        by_start[key[:8]].append(pid)
        names[pid] = {title_key(n) for n in r["authors"] if len(title_key(n)) >= 4}
        for name in names[pid]:
            by_author[name].add(pid)
    found = {}
    for kind, text in sessions(pages):
        hits = []
        for pid in by_start[text[:8]]:
            key = keys[pid]
            if not text.startswith(key):
                continue
            tail = text[len(key) :]
            if (not tail and len(key) >= 32) or any(n in tail for n in names[pid]):
                hits.append(pid)
        if not hits:
            head = text[:2400]
            votes = Counter(pid for n, ids in by_author.items() if n in head for pid in ids)
            hits = [
                pid
                for pid, count in votes.items()
                if count >= 2 and _variant(keys[pid], names[pid], head)
            ]
        if len(hits) != 1:
            continue
        pid = hits[0]
        if kind == "Oral" or pid not in found:
            found[pid] = kind
    return found


def apply(year: int, records: list[dict], fetcher: Fetcher) -> str:
    from pypdf import PdfReader

    url = PROGRAMS[year]
    data = fetcher.fetch(url, f"acm/program-{year}.pdf", "pdf")
    pages = PdfReader(BytesIO(data)).pages
    assigned = presentations(records, (p.extract_text() for p in pages))
    if not assigned:
        raise FetchError("No program entries matched the registered ACM volume")
    for record in records:
        record["presentation"] = assigned.get(record["id"])
    return url
