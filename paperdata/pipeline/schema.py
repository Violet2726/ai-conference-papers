"""Private input validation for the acquisition and release pipeline.

Keep in sync with ``schema/paper.schema.json`` (checked by the test suite).
"""

from __future__ import annotations

import re

from .dataset import FIELDS, VENUES, venue_slug

# Tracks admitted per venue. Only CCF-A main-conference proceedings are in scope;
# a new value here is a deliberate scope decision (see docs/sources.md).
TRACKS = {
    "ACL": ("Long", "Short"),
    "AAAI": (
        "Main",
        "AI Alignment",
        "AI for Social Impact",
        "Safe and Robust AI",
        "Safe, Robust and Responsible AI",
    ),
    "ICML": ("Main", "Position"),
    "NeurIPS": ("Main", "Datasets and Benchmarks", "Evaluations and Datasets", "Position"),
    "ICLR": ("Main",),
    "CVPR": ("Main",),
    "ICCV": ("Main",),
    "KDD": (
        "Main",
        "Applied Data Science",
        "Datasets and Benchmarks",
        "AI for Sciences",
        "Blue Sky Ideas",
    ),
    "ACM MM": ("Main", "Datasets", "Reproducibility", "Brave New Ideas"),
    "WWW": ("Main", "Short", "Industry", "Web4Good"),
    "SIGIR": (
        "Main",
        "Short",
        "Resources",
        "Reproducibility",
        "Perspectives",
        "Low Resource Environments",
        "Industry",
    ),
}
PRESENTATIONS = ("Oral", "Spotlight", "Poster")

_ID_TAIL = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9._-]*$")  # OpenReview ids may start with - or _
_DOI = re.compile(r"^10\.\d{4,9}/\S+$")
_OPENREVIEW = re.compile(r"^[A-Za-z0-9_-]{8,14}$")
HTTPS_URL = re.compile(r"^https://[^/\s?#]+(?:[/?#][^\s]*)?$")


def _clean_string(value: object) -> bool:
    return (
        isinstance(value, str)
        and bool(value)
        and value == value.strip()
        and "\r" not in value
        and "\n" not in value
    )


def check_record(record: object, slug: str | None = None, year: int | None = None) -> list[str]:
    """Return a list of problems with one record (empty when valid)."""
    if not isinstance(record, dict):
        return ["record is not a JSON object"]
    errors = []
    if tuple(record) != FIELDS:
        missing = [f for f in FIELDS if f not in record]
        extra = [f for f in record if f not in FIELDS]
        detail = (
            f"missing {missing}" if missing else f"unexpected {extra}" if extra else "wrong field order"
        )
        return [f"fields: {detail}"]

    venue = record["venue"]
    if venue not in VENUES.values():
        errors.append(f"venue {venue!r} not in {list(VENUES.values())}")
    elif slug is not None and VENUES.get(slug) != venue:
        errors.append(f"venue {venue!r} stored under {slug}/")
    record_year = record["year"]
    if type(record_year) is not int or not 2000 <= record_year <= 2100:
        errors.append("year must be an integer from 2000 to 2100")
    elif year is not None and record_year != year:
        errors.append(f"year {record_year} stored in {year}.jsonl")

    pid = record["id"]
    if venue in VENUES.values():
        prefix = f"{venue_slug(venue)}-{record_year}-"
        if (
            not isinstance(pid, str)
            or not pid.startswith(prefix)
            or not _ID_TAIL.fullmatch(pid[len(prefix) :])
        ):
            errors.append(f"id {pid!r} must look like {prefix}<source id>")

    if not _clean_string(record["title"]):
        errors.append("title must be a non-empty trimmed single-line string")
    authors = record["authors"]
    if not isinstance(authors, list) or not all(_clean_string(a) for a in authors):
        errors.append("authors must be a list of non-empty trimmed strings")
    for name in ("abstract", "topic"):
        if record[name] is not None and not _clean_string(record[name]):
            errors.append(f"{name} must be null or a non-empty trimmed single-line string")

    if isinstance(venue, str) and venue in TRACKS and record["track"] not in TRACKS[venue]:
        errors.append(f"track {record['track']!r} not allowed for {venue} {TRACKS[venue]}")
    if record["presentation"] is not None and record["presentation"] not in PRESENTATIONS:
        errors.append(f"presentation {record['presentation']!r} not in {PRESENTATIONS}")

    if not isinstance(record["url"], str) or not HTTPS_URL.fullmatch(record["url"]):
        errors.append("url must be an https URL")
    if record["pdf_url"] is not None and (
        not isinstance(record["pdf_url"], str) or not HTTPS_URL.fullmatch(record["pdf_url"])
    ):
        errors.append("pdf_url must be null or an https URL")
    if record["doi"] is not None and (
        not isinstance(record["doi"], str) or not _DOI.fullmatch(record["doi"])
    ):
        errors.append(f"doi {record['doi']!r} is malformed")
    oid = record["openreview_id"]
    if oid is not None and (not isinstance(oid, str) or not _OPENREVIEW.fullmatch(oid)):
        errors.append(f"openreview_id {oid!r} is malformed")
    return errors


def sort_key(record: dict) -> tuple[str, str]:
    """Canonical order of records inside a file (stable, diff-friendly)."""
    return (record["title"].casefold(), record["id"])


def duplicate_identity(record: dict, seen: dict) -> str | None:
    """Return the first repeated paper identifier within a proceedings shard."""
    duplicate = None
    for field in ("id", "doi", "openreview_id", "url"):
        value = record[field]
        if value is None:
            continue
        identity = (field, value.casefold() if field == "doi" else value)
        if identity in seen and duplicate is None:
            duplicate = f"duplicate {field} {value} (also used by {seen[identity]})"
        seen[identity] = record["id"]
    return duplicate
