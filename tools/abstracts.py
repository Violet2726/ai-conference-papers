"""Select attributable abstracts before indexing. Never change a paper's identity or status."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
import zipfile
from collections import defaultdict
from collections.abc import Iterable, Iterator
from pathlib import Path

from confpapers.codec import digest

from .acquire.text import clean
from .records import DECISIONS, INACTIVE, SOURCES, abstract_source

PINS = json.loads((SOURCES / "abstracts.json").read_bytes())
INVALID = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ufffd\ufeff]|<(?:/?(?:jats:|mml:|span|script|font|sub>|sup>))"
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
    if not value:
        return None
    text = clean(unicodedata.normalize("NFC", value))
    text = re.sub(r"^\\begin\{abstract\}\s*|\s*\\end\{abstract\}$", "", text, flags=re.I)
    text = re.sub(r"^abstract\s*[:.]\s*", "", text, flags=re.I)
    if INVALID.search(text):
        return None
    return text if 100 <= len(text) <= 8000 else None


def _attach(row: dict, provider: str, locator: str, abstract: str | None, date: str) -> None:
    if row["abstract"] is not None or row["status"] in INACTIVE:
        return
    if text := cleaned(abstract):
        incomplete = DECISIONS.get(row["id"], {}).get("incomplete_sha256")
        if incomplete and digest(text.encode()) == incomplete:
            row["evidence"]["missing"]["abstract"] = "unverified"
            return
        row["abstract"] = text
        row["evidence"]["abstract"] = abstract_source(provider, locator, date)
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
        _attach(
            row,
            "openreview",
            "https://openreview.net/forum?id=" + forum,
            note.get("abstract"),
            PINS["openreview"]["observed_on"],
        )


def archived(row: dict, item: dict, observed_on: str) -> None:
    """An archive ID alone does not establish identity across editions."""
    if not item["abstract"] or row["abstract"]:
        return
    decision = DECISIONS.get(row["id"], {})
    title = decision.get("archived_title", row["title"])
    shared = item["url"] == row["url"]
    for field in ("doi", "openreview_id"):
        if item[field] and row[field]:
            if item[field] != row[field]:
                raise ValueError(f"{row['id']}: conflicting {field}")
            shared = True
    match = {key(clean(name)) for name in item["authors"]}.intersection(map(key, row["authors"]))
    if (
        row["id"] != item["id"]
        or row["year"] != item["year"]
        or row["venue"] != item["venue"]
        or not shared
        or title_key(title) != title_key(item["title"])
        or not match
    ):
        raise ValueError(f"{row['id']}: conflicting archived identity")
    # A control byte represents a hyphen in the reviewed ICCV 2023 extraction.
    text = item["abstract"].replace("\x02", "-")
    # C1 characters in the archive are misdecoded Windows-1252 punctuation.
    text = re.sub(r"[\x80-\x9f]", lambda m: bytes([ord(m[0])]).decode("cp1252"), text)
    _attach(row, "archive", row["url"], text, observed_on)


def archive(rows: list[dict], root: Path) -> None:
    manifest = json.loads(checked(root / "manifest.json", PINS["archive"]["sha256"]).read_bytes())
    by_id = {r["id"]: r for r in rows}
    seen = set()
    for source in manifest["files"]:
        with checked(root / source["path"], source["sha256"]).open("rb") as f:
            for item in map(json.loads, f):
                pid = item["id"]
                if pid in seen:
                    raise ValueError("Duplicate archive paper")
                seen.add(pid)
                if row := by_id.get(pid):
                    archived(row, item, source["retrieved"])


def additional(rows: list[dict], root: Path) -> None:
    """Use registered page transcriptions and exact metadata matches before secondary versions."""
    source = PINS["observations"]
    by_id = {r["id"]: r for r in rows}
    seen = set()
    with checked(root / source["path"], source["sha256"]).open("rb") as f:
        for item in map(json.loads, f):
            pid = item["id"]
            if pid in seen:
                raise ValueError("Duplicate observation")
            seen.add(pid)
            if (row := by_id.get(pid)) is None:
                continue
            if row["doi"] != item["doi"] or title_key(row["title"]) != title_key(item["title"]):
                raise ValueError(f"{pid}: mismatched observation")
            if item["provider"] == "publisher_pdf":
                proof = DECISIONS[pid]
                if (
                    item["locator"] != row["pdf_url"]
                    or proof["notice"] != row["pdf_url"]
                    or digest(item["abstract"].encode()) != proof["abstract_sha256"]
                    or item["abstract"] != cleaned(item["abstract"])
                ):
                    raise ValueError(f"{pid}: inconsistent first-page transcription")
                checked(root / (pid + ".pdf"), proof["sha256"])
                row["evidence"]["publication"] = item["locator"]
                row["abstract"] = None
            elif not row["doi"]:
                raise ValueError(f"{pid}: unanchored observation")
            elif item["provider"] == "arxiv" and item["authors"] != row["authors"]:
                raise ValueError(f"{pid}: mismatched preprint byline")
            _attach(row, item["provider"], item["locator"], item["abstract"], item["observed_on"])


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
        if not group or len(group) != 1:
            continue
        row = group[0]
        decision = DECISIONS.get(row["id"], {})
        if row["status"] in INACTIVE or decision.get("exclude_preprint"):
            continue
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
            link = f"https://arxiv.org/abs/{doc['id']}{version}"
            row = titles[title][0]
            if row["abstract"] is not None:
                row["evidence"]["preprint"] = link
            else:
                _attach(row, "arxiv", link, doc["abstract"], PINS["arxiv"]["observed_on"])


def supplement(rows: list[dict], root: Path) -> None:
    additional(rows, root)
    openreview(rows, _source(root, "openreview"))
    archive(rows, root / "archive")
    metadata = PINS["arxiv"]
    arxiv(rows, arxiv_records(checked(root / metadata["path"], metadata["sha256"])))
