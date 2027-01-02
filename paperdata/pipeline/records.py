"""Join reviewed observations, record corrections and bind each edition to a digest."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

from paperdata.codec import digest, encode
from paperdata.verify import check_abstract

from .dataset import EDITIONS, REPO_DIR, VENUES, VOLUMES
from .schema import check_record
from .volumes import publication, published

SOURCES = REPO_DIR / "paperdata/sources"
DECISIONS = json.loads((SOURCES / "decisions.json").read_bytes())
UNRESOLVED = json.loads((SOURCES / "unresolved-dois.json").read_bytes())
INACTIVE = {"withdrawn", "retracted"}
CORRECTABLE = ("title", "authors", "pdf_url")


def abstract_source(provider: str, locator: str, observed_on: str) -> dict:
    return {
        "provider": provider,
        "locator": locator,
        "observed_on": observed_on,
        "transform": "normalized_plain_text",
    }


def known_incomplete(pid: str, text: str) -> bool:
    rejected = DECISIONS.get(pid, {}).get("incomplete_sha256")
    return bool(rejected and digest(text.encode()) == rejected)


def admit(row: dict, edition: str, meta: dict, *, synthetic: bool = False) -> dict:
    slug = edition.split("/")[0]
    errors = check_record(row, slug, int(edition.split("/")[1]))
    if errors:
        raise ValueError(f"{edition}: invalid input record")
    decision = DECISIONS.get(row["id"], {})
    if synthetic and urlsplit(row["url"]).hostname != "papers.example.invalid":
        raise ValueError("synthetic records must have an example.invalid locator")
    status = decision.get("status", meta["status"])
    if status not in INACTIVE | {"published", "accepted"}:
        raise ValueError("unsupported publication status")
    if status in INACTIVE and not decision.get("notice"):
        raise ValueError("inactive record requires an authoritative notice")
    edits = {k: decision[k] for k in CORRECTABLE if k in decision}
    record = {**row, **edits}
    if edits:
        if not decision.get("notice") or not decision.get("effective_on") or not all(edits.values()):
            raise ValueError(f"{row['id']}: unsubstantiated metadata correction")
        if check_record(record, slug, int(edition.split("/")[1])):
            raise ValueError(f"{row['id']}: invalid corrected metadata")
        record["authors"] = record["authors"].copy()
    if any("?" in name for name in record["authors"]):
        raise ValueError(f"{row['id']}: verify the author spelling against the publication")
    incomplete = record["abstract"] and known_incomplete(row["id"], record["abstract"])
    if status in INACTIVE or incomplete:
        record["abstract"] = None
    missing = {k: "not_provided" for k, v in record.items() if v is None}
    if status in INACTIVE or incomplete:
        missing["abstract"] = "unverified"
    elif not record["abstract"] and decision.get("rejected_preprint"):
        missing["abstract"] = "ambiguous"
    source = {} if synthetic else publication(edition, record)
    credit = None
    if record["abstract"]:
        provider, locator = "synthetic" if synthetic else "proceedings", record["url"]
        if source.get("provider") == "program":
            provider, locator = "program", source["url"]
        elif "abstract_sha256" in source and not source.get("corrections"):
            provider, locator = "publisher_pdf", source["url"]
        credit = abstract_source(provider, locator, source.get("observed_on", meta["observed_on"]))
    correction = source if source.get("corrections") else {}
    record.update(
        status=status,
        relations=decision.get("relations", []),
        evidence={
            "source": edition,
            "locator": record["url"],
            "observed_on": meta["observed_on"],
            "publication": source.get("url"),
            "metadata": "synthetic" if synthetic else "bibliographic_facts",
            "abstract": credit,
            "missing": missing,
            "notice": decision.get("notice", correction.get("url")),
            "effective_on": decision.get("effective_on", correction.get("observed_on")),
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
        if key in VOLUMES:
            published(root, key, raw)
            meta = {**meta, "observed_on": VOLUMES[key]["observed_on"]}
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
        credit = row["evidence"]["abstract"]
        if decision.get("abstract_sha256") and (
            not credit
            or credit["provider"] != "publisher_pdf"
            or digest(row["abstract"].encode()) != decision["abstract_sha256"]
        ):
            raise ValueError(f"{row['id']}: inconsistent page evidence")
        for field in CORRECTABLE:
            if field in decision and row[field] != decision[field]:
                raise ValueError(f"{row['id']}: unresolved {field} correction")
        check_abstract(row, synthetic=synthetic)
    if not synthetic and edition_digest(rows) != EDITIONS[key]["release_sha256"]:
        raise ValueError(f"{key}: public records differ from the reviewed edition")
