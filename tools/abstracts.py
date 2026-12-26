"""Select attributable abstracts before indexing. Never change a paper's identity or status."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
import zipfile
from collections import defaultdict
from collections.abc import Iterable, Iterator
from datetime import date
from pathlib import Path

from .acquire.text import clean
from .rights import DECISIONS, INACTIVE, POLICIES, SOURCES

PINS = json.loads((SOURCES / "abstracts.json").read_bytes())
INVALID = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ufffd\ufeff]|<(?:/?(?:jats:|mml:|span|script|font|sub>|sup>))"
    r"|&(?:#\d+|nbsp|quot|apos|lt|gt|amp);|^\s*(?:this (?:paper|article|submission) (?:has been|is) )?withdrawn\b",
    re.I,
)


def checked(path: Path, expected: str) -> Path:
    with path.open("rb") as src:
        if hashlib.file_digest(src, "sha256").hexdigest() != expected:
            raise ValueError(f"Unreviewed abstract source: {path.name}")
    return path


def key(value: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", value.casefold()) if c.isalnum())


def title_key(value: str) -> str:
    # Punctuation associated with technical names is identity-bearing.
    # In particular, an extended model name is not the original title.
    return "".join(
        c
        for c in unicodedata.normalize("NFKD", value.casefold())
        if c.isalnum() or c in "+#%=&<>≠≈≥≤×±∓"
    )


def cleaned(value: str | None) -> str | None:
    if not value or INVALID.search(value):
        return None
    text = " ".join(unicodedata.normalize("NFC", value).split())
    text = re.sub(r"^abstract\s*[:.]\s*", "", text, flags=re.I)
    return text if 100 <= len(text) <= 8000 else None


def _attach(row: dict, provider: str, locator: str, abstract: str | None) -> None:
    rule = POLICIES["supplements"][provider]
    if (
        rule["decision"] != "publish"
        or not rule["license"]
        or row["abstract"] is not None
        or row["status"] in INACTIVE
        or DECISIONS.get(row["id"], {}).get("withhold_abstract")
    ):
        return
    text = cleaned(abstract)
    if text is None:
        return
    row["abstract"] = text
    row["evidence"]["abstract"] = {
        "decision": "publish",
        "license": rule["license"],
        "terms": rule["terms"],
        "transform": "normalized_plain_text",
        "provider": provider,
        "locator": locator,
        "observed_on": PINS[provider]["observed_on"],
    }
    row["evidence"]["missing"].pop("abstract", None)


def _source(root: Path, kind: str) -> Iterator[dict]:
    for name, sha in PINS[kind]["files"].items():
        with checked(root / kind / name, sha).open("rb") as f:
            yield from map(json.loads, f)


def openreview(rows: list[dict], notes: Iterable[dict]) -> None:
    by_forum = {
        r["openreview_id"]: r for r in rows if r["venue"] in {"ICLR", "NeurIPS"} and r["openreview_id"]
    }
    seen: set[str] = set()
    for note in notes:
        forum = note["id"]
        row = by_forum.get(forum)
        if row is None:
            continue
        if forum in seen:
            raise ValueError("Duplicate archive forum")
        seen.add(forum)
        if note["status"] not in {"Poster", "Oral", "Spotlight", "Top-25%", "Top-5%"}:
            continue
        if title_key(note["title"]) != title_key(row["title"]):
            continue
        # Profile names may expand initials. The forum is the primary key.
        byline = [n.split() for n in (note.get("author") or "").split(";") if n.strip()]
        names = {key(" ".join(n)) for n in byline}
        if not names.intersection(map(key, row["authors"])):
            if not _byline_matches(
                row["authors"], [[n[-1], n[0], ""] for n in byline], same_forum=True
            ):
                continue
        _attach(row, "openreview", "https://openreview.net/forum?id=" + forum, note.get("abstract"))


def licensed(deposit: dict, as_of: str) -> bool:
    licenses = {
        item["URL"].removesuffix("legalcode").rstrip("/")
        for item in deposit.get("license") or []
        if item.get("content-version") == "vor"
        and item.get("start", {}).get("date-time")
        and date.fromisoformat(item["start"]["date-time"][:10]) <= date.fromisoformat(as_of)
    }
    return licenses == {POLICIES["supplements"]["crossref"]["license"].rstrip("/")}


def acm(rows: list[dict], archive: Iterable[dict], deposits: Iterable[dict]) -> None:
    by_id = {r["id"]: r for r in rows if (r["doi"] or "").startswith("10.1145/")}
    verified = {}
    for deposit in deposits:
        doi = deposit["doi"]
        if doi in verified:
            raise ValueError("Duplicate deposit")
        verified[doi] = deposit
    for item in archive:
        row = by_id.get(item["id"])
        if not row or any(item[k] != row[k] for k in ("doi", "authors", "title", "url")):
            continue
        doi = row["doi"].lower()
        deposit = verified.get(doi)
        if not deposit or not licensed(deposit, PINS["crossref"]["observed_on"]):
            continue
        if title_key(row["title"]) not in {title_key(clean(t)) for t in deposit["title"]}:
            continue
        authors = [key(" ".join(a)) for a in deposit["authors"]]
        if authors != list(map(key, row["authors"])):
            continue
        _attach(row, "crossref", "https://doi.org/" + doi, item["abstract"])


def arxiv_records(path: Path) -> Iterator[dict]:
    with zipfile.ZipFile(path) as archive, archive.open("arxiv-metadata-oai-snapshot.json") as src:
        yield from map(json.loads, src)


def _byline_matches(names: list[str], authors: list[list[str]], *, same_forum: bool = False) -> bool:
    if len(names) != len(authors) or not names:
        return False
    # A verified forum ID anchors an OpenReview note independently of the
    # name variant on a profile. A preprint lacks that shared identifier.
    corroborated = same_forum
    for name, parts in zip(names, authors, strict=True):
        if len(parts) < 3 or not all(isinstance(x, str) for x in parts[:3]):
            return False
        family, given, suffix = parts[:3]
        full = key(name)
        if key(given + family + suffix) == full:
            corroborated = True
            continue
        last, first = key(family), key(given)
        if not (first and last and full.startswith(first[0]) and full.endswith(last + key(suffix))):
            return False
        # Initials alone can hide a different given name. Require at least
        # one aligned name or a documented abbreviation in the byline.
        normalized = full.removesuffix(last + key(suffix))
        if (
            bool(normalized)
            and (normalized.startswith(first) or first.startswith(normalized))
            or (given and re.fullmatch(r"[A-Z. ]+", given) and len(first) <= 3)
        ):
            corroborated = True
        elif given and len(key(given.split()[0])) == 1 and len(given.split()) > 1:
            corroborated |= normalized.endswith(key("".join(given.split()[1:])))
    return corroborated


def arxiv(rows: list[dict], records: Iterable[dict]) -> None:
    # A title collision, conflicting DOI or second matching preprint makes
    # the association unsuitable for automatic publication.
    titles: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        titles[title_key(row["title"])].append(row)
    candidates: dict[str, dict | None] = {}
    for doc in records:
        title = title_key(doc["title"])
        group = titles.get(title)
        if not group or len(group) != 1 or group[0]["abstract"] is not None:
            continue
        row = group[0]
        if not re.fullmatch(r"\d{4}\.\d{4,5}", doc["id"]):
            continue
        if doc.get("doi") and row.get("doi") and doc["doi"].lower() != row["doi"].lower():
            continue
        if not _byline_matches(row["authors"], doc["authors_parsed"]):
            continue
        if re.search(
            r"\b(?:withdraw(?:n|ing|al|s)?|retract(?:ed|ing|ion|s)?)\b", doc.get("comments") or "", re.I
        ):
            continue
        versions = doc.get("versions") or []
        if not versions or not re.fullmatch(r"v[1-9]\d*", versions[-1]["version"]):
            continue
        candidates[title] = None if title in candidates else doc
    for title, doc in candidates.items():
        if doc:
            version = doc["versions"][-1]["version"]
            _attach(
                titles[title][0],
                "arxiv",
                f"https://arxiv.org/abs/{doc['id']}{version}",
                doc["abstract"],
            )


def supplement(rows: list[dict], root: Path) -> None:
    openreview(rows, _source(root, "openreview"))
    deposit = PINS["crossref"]
    with checked(root / deposit["path"], deposit["sha256"]).open("rb") as f:
        acm(rows, _source(root, "acm"), map(json.loads, f))
    metadata = PINS["arxiv"]
    arxiv(rows, arxiv_records(checked(root / metadata["path"], metadata["sha256"])))
