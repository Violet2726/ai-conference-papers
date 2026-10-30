"""Record-level rules shared by the build pipeline and ``confpapers validate``.

Keep in sync with ``schema/paper.schema.json`` (checked by the test suite).
"""
from __future__ import annotations

import re
from typing import Optional

from .dataset import FIELDS, VENUES

# Tracks admitted per venue. Only CCF-A main-conference proceedings are in scope;
# a new value here is a deliberate scope decision (see docs/sources.md).
TRACKS = {
    "ACL": ("Long", "Short"),
    "AAAI": ("Main", "AI Alignment", "AI for Social Impact", "Safe and Robust AI", "Safe, Robust and Responsible AI"),
    "ICML": ("Main", "Position"),
    "NeurIPS": ("Main", "Datasets and Benchmarks", "Evaluations and Datasets", "Position"),
    "ICLR": ("Main",),
}
PRESENTATIONS = ("Oral", "Spotlight", "Poster")

_ID_TAIL = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9._-]*$")  # OpenReview ids may start with - or _
_DOI = re.compile(r"^10\.\d{4,9}/\S+$")
_OPENREVIEW = re.compile(r"^[A-Za-z0-9_-]{8,14}$")


def _clean_string(value: object) -> bool:
    return isinstance(value, str) and value != "" and value == value.strip() and "\n" not in value


def check_record(record: object, slug: Optional[str] = None, year: Optional[int] = None) -> list[str]:
    """Return a list of problems with one record (empty when valid)."""
    if not isinstance(record, dict):
        return ["record is not a JSON object"]
    errors = []
    if tuple(record) != FIELDS:
        missing = [f for f in FIELDS if f not in record]
        extra = [f for f in record if f not in FIELDS]
        detail = f"missing {missing}" if missing else f"unexpected {extra}" if extra else "wrong field order"
        return [f"fields: {detail}"]

    venue = record["venue"]
    if venue not in VENUES.values():
        errors.append(f"venue {venue!r} not in {list(VENUES.values())}")
    elif slug is not None and VENUES.get(slug) != venue:
        errors.append(f"venue {venue!r} stored under {slug}/")
    if not isinstance(record["year"], int) or isinstance(record["year"], bool):
        errors.append("year must be an integer")
    elif year is not None and record["year"] != year:
        errors.append(f"year {record['year']} stored in {year}.jsonl")

    prefix = f"{str(venue).lower()}-{record['year']}-"
    pid = record["id"]
    if not isinstance(pid, str) or not pid.startswith(prefix) or not _ID_TAIL.match(pid[len(prefix):]):
        errors.append(f"id {pid!r} must look like {prefix}<source id>")

    if not _clean_string(record["title"]):
        errors.append("title must be a non-empty trimmed single-line string")
    authors = record["authors"]
    if not isinstance(authors, list) or not all(_clean_string(a) for a in authors):
        errors.append("authors must be a list of non-empty trimmed strings")
    for name in ("abstract", "topic"):
        if record[name] is not None and not _clean_string(record[name]):
            errors.append(f"{name} must be null or a non-empty trimmed single-line string")

    if venue in TRACKS and record["track"] not in TRACKS[venue]:
        errors.append(f"track {record['track']!r} not allowed for {venue} {TRACKS[venue]}")
    if record["presentation"] is not None and record["presentation"] not in PRESENTATIONS:
        errors.append(f"presentation {record['presentation']!r} not in {PRESENTATIONS}")

    if not isinstance(record["url"], str) or not record["url"].startswith("https://"):
        errors.append("url must be an https URL")
    if record["pdf_url"] is not None and (not isinstance(record["pdf_url"], str) or not record["pdf_url"].startswith("https://")):
        errors.append("pdf_url must be null or an https URL")
    if record["doi"] is not None and (not isinstance(record["doi"], str) or not _DOI.match(record["doi"])):
        errors.append(f"doi {record['doi']!r} is malformed")
    oid = record["openreview_id"]
    if oid is not None and (not isinstance(oid, str) or not _OPENREVIEW.match(oid)):
        errors.append(f"openreview_id {oid!r} is malformed")
    return errors


def sort_key(record: dict) -> tuple[str, str]:
    """Canonical order of records inside a file (stable, diff-friendly)."""
    return (record["title"].casefold(), record["id"])
