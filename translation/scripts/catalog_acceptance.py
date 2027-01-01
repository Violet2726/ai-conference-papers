"""Check published locators and literal protection offline. No PDF or model requests."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import time
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from scisvc.catalog import PaperCatalog
from scisvc.config import Settings
from scisvc.errors import ServiceError
from scisvc.models import PaperSource
from scisvc.protection import introduced_name, restore
from scisvc.provider.summary import prepare_summary
from scisvc.text_shape import CODE_PATTERN, EMAIL_PATTERN, FORMULA_PATTERN, URL_PATTERN


def check_literals(row: dict, counts: Counter) -> None:
    """Read source spellings before any TeX or whitespace normalization."""
    fields = None
    title, abstract = row["title"], row.get("abstract") or ""
    project = introduced_name(title, abstract)
    if project and " " not in project:
        fields = prepare_summary(title, abstract)
        if project not in fields["title"].markers.values():
            raise ValueError(f"Project name not isolated in {row['id']}")
        counts["project_names"] += 1
    for name in ("title", "abstract"):
        text = row.get(name) or ""
        if not text:
            continue
        counts["fields"] += 1
        expected = Counter()
        for kind, pattern, leads in (
            ("formula", FORMULA_PATTERN, "$\\"),
            ("url", URL_PATTERN, ":"),
            ("email", EMAIL_PATTERN, "@"),
            ("code", CODE_PATTERN, "`<"),
        ):
            if any(c in text for c in leads):
                for match in pattern.finditer(text):
                    expected[match[0]] += 1
                    counts[kind] += 1
        if not expected:
            continue
        counts["fields_with_literals"] += 1
        if fields is None:
            fields = prepare_summary(title, abstract)
        field = fields[name]
        restored = restore(field.text, field.markers)
        for value, occurrences in expected.items():
            if (
                value in field.text
                or restored.count(value) < occurrences
                or sum(token.count(value) for token in field.markers.values()) < occurrences
            ):
                raise ValueError(f"Literal protection failed in {row['id']} {name}")


def check(root: Path, pin: str) -> dict:
    started = time.perf_counter()
    raw = (root / "manifest.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != pin:
        raise ValueError("Catalog fingerprint does not match")
    manifest = json.loads(raw)
    expected = manifest["records"]

    def never_fetch(_request):
        raise AssertionError("The check must stay offline")

    # Build a local test policy covering each catalogued host. Never export this as
    # operator configuration and never perform a network lookup.
    hosts = Counter()

    def read(item):
        base = root.resolve()
        path = (base / item["path"]).resolve()
        if not path.is_relative_to(base) or path.stat().st_size != item["bytes"]:
            raise ValueError("Invalid record block")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != item["sha256"]:
            raise ValueError("Corrupt catalog block")
        block = gzip.decompress(data)
        if len(block) != item["max_decoded_bytes"]:
            raise ValueError("Incorrect block length")
        rows = json.loads(block)
        if not isinstance(rows, list) or len(rows) != item["records"]:
            raise ValueError("Incorrect block count")
        return rows

    (directory,) = (f for f in manifest["files"] if f["role"] == "details")
    files = read(directory)
    eligible = {"accepted", "published"}
    literals = Counter()

    for item in files:
        for row in read(item):
            check_literals(row, literals)
            if row["pdf_url"] and row["status"] in eligible:
                hosts[urlsplit(row["pdf_url"]).hostname] += 1
    settings = Settings(
        _env_file=None,
        catalog_dir=root,
        snapshot=pin,
        paper_pdf_host_allowlist=",".join(sorted(hosts)),
        providers=[],
    )
    reader = PaperCatalog(settings, httpx.MockTransport(never_fetch))
    reader.load()
    loaded = time.perf_counter()
    counts = Counter()
    no_link = inactive = 0
    peak_cache = 0
    seen = set()
    for item in files:
        for row in read(item):
            pid = row["id"]
            if pid in seen:
                raise ValueError("Duplicate paper")
            seen.add(pid)
            source = PaperSource(type="paper", paper_id=pid, snapshot=pin)
            counts[row["status"]] += 1
            try:
                locator = reader.resolve(source)
            except ServiceError as error:
                if error.code != "PAPER_SOURCE_UNAVAILABLE":
                    raise
                if row["status"] not in eligible:
                    inactive += 1
                elif row["pdf_url"] is None:
                    no_link += 1
                else:
                    raise
                continue
            assert locator == {k: row[k] for k in ("id", "title", "url", "pdf_url", "status")}
            peak_cache = max(peak_cache, len(reader._cache))
    assert len(seen) == expected and len(seen) == sum(hosts.values()) + no_link + inactive
    assert peak_cache <= 3
    return {
        "snapshot": pin,
        "editions": len(manifest["editions"]),
        "inactive": inactive,
        "checked": len(seen),
        "missing_pdf": no_link,
        "resolved": sum(hosts.values()),
        "summary_literals": literals,
        "statuses": counts,
        "peak_cached_editions": peak_cache,
        "locator_gzip_bytes": sum(f["bytes"] for f in manifest["files"] if f["role"] == "locator"),
        "network_requests": 0,
        "check_seconds": round(time.perf_counter() - loaded, 4),
        "overall_seconds": round(time.perf_counter() - started, 4),
        "scope": "offline metadata equality and recognized literals in summary requests",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", required=True, type=Path)
    parser.add_argument("--snapshot", required=True)
    args = parser.parse_args()
    print(json.dumps(check(args.catalog, args.snapshot), indent=2))
