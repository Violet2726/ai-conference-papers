"""Match IEEE DOI deposits to the corresponding CVF main proceedings."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Callable
from difflib import SequenceMatcher
from io import BytesIO

from .byline import fetch_article
from .crossref import deposits
from .http import Fetcher, FetchError
from .text import author_name, clean, title_key

NAMES = {
    "cvpr": "IEEE/CVF Conference on Computer Vision and Pattern Recognition (CVPR)",
    "iccv": "IEEE/CVF International Conference on Computer Vision (ICCV)",
}
_DEGREE = re.compile(r"(?<=\d)\s*deg\b", re.I)
_EXCLUDE = re.compile(r"^(?:(?:notice of )?(?:withdrawal|removal|retraction)|retracted)\b", re.I)


def title_identity(title: str) -> str:
    return title_key(_DEGREE.sub("", clean(title)))


def _signature(names: list[str]) -> tuple[str, ...]:
    return tuple(title_key(n) for n in names if n)


def _author_list(item: dict) -> list[str]:
    return [
        author_name(clean(a.get("name") or " ".join(a.get(k) or "" for k in ("given", "family"))))
        for a in item.get("author", [])
    ]


def _same_name(a: str, b: str) -> bool:
    """IEEE may abbreviate given names and swap family and given fields."""
    if title_key(a) == title_key(b):
        return True
    left, right = [title_key(s) for s in a.split()], [title_key(s) for s in b.split()]
    if min(len(left), len(right)) < 2:
        return False
    for names in (left, left[::-1]):
        if names[-1] != right[-1] or len(right[-1]) < 2:
            continue
        if names[0] == right[0] or (len(right[0]) == 1 and names[0].startswith(right[0])):
            return True
    return False


def _same_team(original: list[str], registered: list[str]) -> bool:
    if not original or not registered:
        return False
    common = len(set(_signature(original)) & set(_signature(registered)))
    if common * 2 >= min(len(original), len(registered)):
        return True
    if len(original) != len(registered):
        return False
    matches = sum(_same_name(a, b) for a, b in zip(original, registered, strict=True))
    return matches * 4 >= len(original) * 3


def _variant(left: str, right: str, a: tuple[str, ...], b: tuple[str, ...]) -> bool:
    shared = len(set(a) & set(b))
    if shared < 2 or shared * 4 < max(len(a), len(b)) * 3 or min(len(left), len(right)) < 20:
        return False
    similarity = SequenceMatcher(a=left, b=right, autojunk=False).ratio()
    return similarity >= 0.90 or (a == b and similarity >= 0.8)


def associate(
    records: list[dict],
    entries: list[dict],
    read_title: Callable[[dict], str] | None = None,
) -> dict[str, dict]:
    """Require one-to-one identity. Contradictory bylines never resolve on title alone."""
    titles = defaultdict(set)
    writers = defaultdict(set)
    info = {}
    for item in entries:
        names = _author_list(item)
        title = clean((item.get("title") or [""])[0])
        key = title_identity(title)
        if not key or _EXCLUDE.search(title):
            continue
        doi = item["DOI"].lower()
        if doi in info:
            raise FetchError("Duplicate IEEE registration")
        info[doi] = key, names, item
        titles[key].add(doi)
        for name in set(_signature(names)):
            writers[name].add(doi)

    active = defaultdict(set)
    owners = Counter()
    for record in records:
        pid, original = record["id"], record["authors"]
        key = title_identity(record["title"])
        byline = _signature(original)
        if not key or not byline or len(titles[key]) > 1:
            continue
        candidates = titles[key]
        if not candidates:
            votes = Counter(doi for name in set(byline) for doi in writers[name])
            candidates = {d for d, c in votes.items() if c >= 2}
        aligned = set()
        unresolved = set()
        for doi in candidates:
            title, names, _ = info[doi]
            authors = _signature(names)
            if key == title and names:
                if _same_team(original, names):
                    aligned.add(doi)
            elif title != key and _variant(key, title, byline, authors):
                aligned.add(doi)
            elif min(len(title), len(key)) >= 20 and (
                (key == title and not names)
                or (len(set(byline) & set(authors)) >= 3 and _same_team(original, names))
            ):
                unresolved.add(doi)

        # Check the printed title when author names are missing from a
        # registration or when the index and the deposit use different titles.
        if not aligned and read_title and unresolved:
            printed = title_identity(read_title(record))
            for doi in unresolved:
                title, names, _ = info[doi]
                if printed.startswith(title) or (
                    printed.startswith(key) and title.startswith(key) and names
                ):
                    aligned.add(doi)
        active[pid] = aligned
        owners.update(aligned)
    return {
        pid: info[d][2]
        for pid, choices in active.items()
        if len(choices) == 1
        for d in choices
        if owners[d] == 1
    }


def register(records: list[dict], slug: str, year: int, fetcher: Fetcher) -> list[str]:
    name = f"{year} {NAMES[slug]}"
    entries, source = deposits(
        fetcher,
        f"cvf/{slug.upper()}{year}-deposits",
        f"prefix:10.1109,container-title:{name}",
        "DOI,title,container-title,author",
    )
    main = [
        r
        for r in entries
        if r.get("container-title") == [name] and r["DOI"].lower().startswith(f"10.1109/{slug}")
    ]
    sources = [source]
    headers = {}

    def proof(record: dict) -> str:
        from pypdf import PdfReader

        page = PdfReader(BytesIO(fetch_article(fetcher, record["pdf_url"]))).pages[0]
        header = clean(page.extract_text()[:1600])
        headers[record["id"]] = header
        sources.append(record["pdf_url"])
        return header

    matches = associate(records, main, proof)
    for row in records:
        item = matches.get(row["id"])
        if not item:
            continue
        row["doi"] = item["DOI"].lower()
        registered = _author_list(item)
        names = [a for a in row["authors"] if not (a.endswith(" blank") and len(a.split()) > 2)]
        if len(names) != len(row["authors"]) and _signature(names) == _signature(registered):
            row["authors"] = names
        if header := headers.get(row["id"]):
            title = clean(item["title"][0])
            if title_identity(header).startswith(title_identity(title)) and title_identity(
                row["title"]
            ) != title_identity(title):
                row["title"] = title
                # Only use fully spelled, printed names in the deposited order.
                if len(registered) == len(names) and all(len(a) > 1 for a in registered):
                    text = title_key(header)
                    for author in registered:
                        _, found, text = text.partition(title_key(author))
                        if not found:
                            break
                    else:
                        row["authors"] = registered
    return sources
