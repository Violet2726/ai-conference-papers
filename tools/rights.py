"""Bounded admission: nothing textual reaches any derivative until the decision is applied."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

from confpapers.codec import encode
from confpapers.verify import check_abstract

from .dataset import EDITIONS, REPO_DIR, VENUES
from .schema import check_record
from .volumes import PINS, publication, published

SOURCES = REPO_DIR / "sources"
POLICIES = json.loads((SOURCES / "policies.json").read_bytes())
DECISIONS = json.loads((SOURCES / "decisions.json").read_bytes())
UNRESOLVED = json.loads((SOURCES / "unresolved-dois.json").read_bytes())
INACTIVE = {"withdrawn", "retracted"}


def eligible(row: dict, rule: dict) -> bool:
    if rule.get("decision") != "publish":
        return False
    parts = urlsplit(row["url"])
    if parts.hostname != rule["host"]:
        return False
    if row["venue"] == "ACL":
        return bool(re.fullmatch(rf"/{row['year']}\.acl-(?:long|short)\.\d+/?", parts.path))
    if row["venue"] == "ICML":
        volumes = {2023: 202, 2024: 235, 2025: 267, 2026: 306}
        return parts.path.startswith(f"/v{volumes.get(row['year'])}/") and parts.path.endswith(".html")
    return False


def admit(row: dict, edition: str, meta: dict, *, synthetic: bool = False) -> dict:
    slug = edition.split("/")[0]
    errors = check_record(row, slug, int(edition.split("/")[1]))
    if errors:
        raise ValueError(f"{edition}: invalid input record")
    rule = POLICIES["abstract"].get(slug, {})
    decision = DECISIONS.get(row["id"], {})
    if synthetic and urlsplit(row["url"]).hostname != "papers.example.invalid":
        raise ValueError("synthetic records must have an example.invalid locator")
    allowed = (synthetic or eligible(row, rule)) and not decision.get("withhold_abstract")
    status = decision.get("status", meta["status"])
    if status not in INACTIVE | {"published", "accepted"}:
        raise ValueError("unsupported publication status")
    if status in INACTIVE and not decision.get("notice"):
        raise ValueError("inactive record requires an authoritative notice")
    allowed = allowed and status not in INACTIVE
    record = dict(row)
    if "authors" in decision:
        authors = decision["authors"]
        if not decision.get("notice") or not decision.get("effective_on") or not authors:
            raise ValueError(f"{row['id']}: unsubstantiated byline correction")
        record["authors"] = authors.copy()
        if check_record(record, slug, int(edition.split("/")[1])):
            raise ValueError(f"{row['id']}: invalid corrected byline")
    if any("?" in name for name in record["authors"]):
        raise ValueError(f"{row['id']}: verify the author spelling against the publication")
    if not allowed:
        record["abstract"] = None
    reason = None
    if not allowed:
        reason = decision.get("reason", "withheld_rights")
    elif row["abstract"] is None:
        reason = "not_provided"
    missing = {k: "not_provided" for k, v in record.items() if v is None and k != "abstract"}
    if reason:
        missing["abstract"] = reason
    record.update(
        status=status,
        relations=decision.get("relations", []),
        evidence={
            "source": edition,
            "locator": record["url"],
            "observed_on": meta["observed_on"],
            "publication": None if synthetic else publication(edition, record),
            "metadata": "synthetic" if synthetic else "bibliographic_facts",
            "abstract": {
                "decision": "publish" if allowed else "link_only",
                "license": ("CC0-1.0" if synthetic else rule.get("license")) if allowed else None,
                "terms": None if synthetic else rule.get("terms"),
                "transform": "normalized_plain_text" if record["abstract"] else None,
            },
            "missing": missing,
            "notice": decision.get("notice"),
            "effective_on": decision.get("effective_on"),
        },
    )
    if target := UNRESOLVED["records"].get(row["doi"]):
        if row["url"] != UNRESOLVED["resolver"] + row["doi"] or not target.startswith(
            "https://dblp.org/rec/conf/"
        ):
            raise ValueError(f"{row['id']}: invalid DOI resolution evidence")
        record["url"] = record["evidence"]["locator"] = target
        record["evidence"]["doi_unresolved_on"] = UNRESOLVED["observed_on"]
    return record


def read_inputs(root: Path, requested: list[str] | None = None) -> tuple[list[dict], list[dict]]:
    manifest = json.loads((root / "manifest.json").read_bytes())
    files = {e["path"]: e for e in manifest["files"]}
    if len(files) != len(manifest["files"]):
        raise ValueError("duplicate edition")
    if requested is None and set(files) != {f"papers/{key}.jsonl" for key in EDITIONS}:
        raise ValueError("input edition registry mismatch")
    papers = []
    editions = []
    for key in sorted(set(requested or EDITIONS)):
        if key not in EDITIONS:
            raise ValueError("unknown edition")
        slug, year = key.split("/")
        path = f"papers/{key}.jsonl"
        meta = EDITIONS[key]
        entry = files[path]
        data = (root / path).read_bytes()
        if (
            not (hashlib.sha256(data).hexdigest() == meta["sha256"] == entry["sha256"])
            or entry["retrieved"] != meta["observed_on"]
        ):
            raise ValueError(f"{key}: unreviewed input, inspect the diff before changing the registry")
        raw = [json.loads(line) for line in data.split(b"\n") if line]
        if key in PINS:
            published(root, key, raw)
            meta = {**meta, "observed_on": PINS[key]["observed_on"]}
        group = [admit(r, key, meta) for r in raw]
        if (
            not group
            or len(group) != meta["records"]
            or Counter(r["track"] for r in group) != meta["tracks"]
        ):
            raise ValueError(f"{key}: count or track discrepancy")
        editions.append(
            dict(
                key=key,
                venue=VENUES[slug],
                year=int(year),
                records=len(group),
                status=meta["status"],
                observed_on=meta["observed_on"],
                gap=meta["gap"],
            )
        )
        papers.extend(group)
    return papers, editions


def edition_digest(rows: list[dict]) -> str:
    """Bind every public field, its evidence and the byline to the reviewed edition."""
    result = hashlib.sha256()
    for row in sorted(rows, key=lambda item: item["id"]):
        result.update(encode(row, sort=True) + b"\n")
    return result.hexdigest()


def check_edition(key: str, rows: list[dict], *, synthetic: bool) -> None:
    for row in rows:
        decision = DECISIONS.get(row["id"], {})
        if row["abstract"] is not None and decision.get("withhold_abstract"):
            raise ValueError(f"{row['id']}: withheld abstract")
        if "authors" in decision and row["authors"] != decision["authors"]:
            raise ValueError(f"{row['id']}: unresolved author correction")
        check_abstract(row, POLICIES, synthetic=synthetic)
    if not synthetic and edition_digest(rows) != EDITIONS[key]["release_sha256"]:
        raise ValueError(f"{key}: public records differ from the reviewed edition")
