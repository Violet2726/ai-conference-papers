"""Validate incomplete author fields and mathematical title prefixes against publisher first pages."""

from __future__ import annotations

import hashlib
import re
import unicodedata

from .http import Fetcher
from .text import clean, title_key

_INVALID = frozenset({"anonymous", "placeholder", "unknown"})
_ORG = re.compile(r"\b(?:institute of|university|research cent(?:er|re))\b", re.I)
_SUFFIX = re.compile(r"^[\w.'’\-]+(?: [\w.'’\-]+){1,4}$")


def byline_candidate(name: str) -> bool:
    return len(name) < 2 or name.casefold() in _INVALID


def needs_front_matter(record: dict) -> bool:
    return record["title"].startswith(":") or any(
        byline_candidate(n) or _ORG.search(n) for n in record["authors"]
    )


def _missing_author(names: list[str], index: int, text: str) -> str:
    """A placeholder between two unambiguous neighbors may be replaced by a single printed name."""
    if not 0 < index < len(names) - 1:
        raise ValueError("Missing boundary author, confirm the byline")
    before, after = names[index - 1], names[index + 1]
    value = " ".join(text.split())
    if value.count(before) != 1 or value.count(after) != 1:
        raise ValueError("Ambiguous author neighbors")
    part = value.split(before)[1].split(after)[0]
    name = re.sub(r"^[\d\s,†∗*‡]+|[\d\s,†∗*‡]+$", "", part)
    if not _SUFFIX.fullmatch(name) or any(c.isdigit() for c in name) or _ORG.search(name):
        raise ValueError("Unclear replacement author")
    return name


def _prefix(parts: list[tuple[str, float, float]], title: str) -> str:
    """Recover leading math delimited by angle brackets, including lowered glyphs."""
    runs = []
    for text, base, size in parts:
        if not runs:
            if not text.startswith("<"):
                continue
            baseline = base
            height = size
        if len(runs) >= 30 or size == 0:
            break
        runs.append(("_" if base < baseline - 1 and size < height * 0.9 else "") + text)
        if text.endswith(">"):
            token = "".join(runs)
            if re.fullmatch(r"<[\w_-]{1,32}>", token):
                return "$" + token + "$" + title
            break
    raise ValueError("Unverified title prefix")


def printed_record(record: dict, data: bytes) -> dict:
    """Read only the front matter of a publisher-supplied article. No full text is persisted."""
    from io import BytesIO

    from pypdf import PdfReader

    parts: list[tuple[str, float, float]] = []

    def collect(text, _cm, matrix, _font, size):
        if text.strip():
            parts.append((text.strip(), matrix[5], size))

    page = PdfReader(BytesIO(data)).pages[0]
    text = unicodedata.normalize("NFKC", page.extract_text(visitor_text=collect))
    header = re.split(r"(?im)^\s*abstract\b", text, maxsplit=1)[0]
    if len(header) > 3500 or title_key(record["title"]) not in title_key(header):
        raise ValueError("Publisher first page does not verify the paper title")
    names = record["authors"].copy()
    for i, name in enumerate(names):
        if byline_candidate(name):
            names[i] = _missing_author(record["authors"], i, header)
        elif _ORG.search(name):
            candidates = {
                clean(line).strip("†∗*‡")
                for line in header.splitlines()
                if len(line.split()) >= 2 and _SUFFIX.fullmatch(clean(line).strip("†∗*‡"))
            }
            possible = [s for s in candidates if name.endswith(" " + s) and not _ORG.search(s)]
            if len(possible) == 1:
                names[i] = possible[0]
    if len(set(names)) < len(set(record["authors"])):
        raise ValueError("Publisher byline would merge two names")
    title = record["title"]
    if title.startswith(":"):
        title = _prefix(parts, title)
    return dict(record, authors=names, title=title)


def fetch_article(fetcher: Fetcher, url: str) -> bytes:
    """Use a content-independent key so duplicate requests share the verified URL."""
    key = hashlib.sha256(url.encode()).hexdigest()
    return fetcher.fetch(url, f"front/{key}.pdf", "pdf", delay=0.5)


def verify(records: list[dict], fetcher: Fetcher) -> list[str]:
    """Require the publisher PDF for unresolved names and truncated title prefixes."""
    evidence = []
    for record in records:
        if not needs_front_matter(record):
            continue
        url = record.get("pdf_url")
        if not url:
            raise ValueError(f"{record['id']}: missing first-page evidence")
        data = fetch_article(fetcher, url)
        result = printed_record(record, data)
        if needs_front_matter(result):
            raise ValueError(f"{record['id']}: byline or title needs review")
        record.update(result)
        evidence.append(url)
    return evidence
