"""Produce one row per edition. The report deliberately contains no paper text."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

from confpapers.codec import digest
from confpapers.snapshot import Store

from .dataset import EDITIONS
from .rights import POLICIES
from .volumes import PINS


def audit(source: Path, release: Path, snapshot: str) -> dict:
    store = Store(release, snapshot)
    inputs = {f["path"]: f for f in json.loads((source / "manifest.json").read_bytes())["files"]}
    groups = {e["key"]: e for e in store.manifest["editions"]}
    report = []
    for entry in store.manifest["files"]:
        if entry["role"] != "catalog":
            continue
        key = entry["edition"]
        venue = key.split("/")[0]
        path = f"papers/{key}.jsonl"
        original = (source / path).read_bytes()
        if digest(original) != EDITIONS[key]["sha256"]:
            raise ValueError(f"{key}: private input changed")
        before = {doc["id"]: doc for doc in map(json.loads, original.splitlines())}
        after = {doc["id"]: doc for doc in store.read(entry, cache=False)}
        same = before.keys() & after.keys()
        changed = {
            k: sum(before[pid][k] != after[pid][k] for pid in same)
            for k in ("title", "authors", "doi", "url", "track", "openreview_id")
        }
        abstract_decisions = Counter(r["evidence"]["abstract"]["decision"] for r in after.values())
        reasons = Counter(
            r["evidence"]["missing"]["abstract"] for r in after.values() if not r["abstract"]
        )
        if any(
            r["abstract"] and r["evidence"]["abstract"]["decision"] not in ("publish", "educational") for r in after.values()
        ):
            raise ValueError("restricted field in catalog")
        unsafe = bool(
            before.keys() != after.keys()
            or changed["authors"]
            or changed["doi"]
            or changed["url"]
            or changed["openreview_id"]
            or changed["track"]
            or changed["title"]
            and key not in PINS
        )
        report.append(
            dict(
                **groups[key],
                source_hosts=sorted({urlsplit(s).hostname for s in inputs[path]["sources"]}),
                source_sha256=EDITIONS[key]["sha256"],
                primary=PINS.get(key),
                added=sorted(after.keys() - before.keys()),
                removed=sorted(before.keys() - after.keys()),
                changed=changed,
                abstract_decisions=dict(abstract_decisions),
                missing_abstracts=dict(reasons),
                published_abstract_changed=sum(
                    bool(after[pid]["abstract"]) and before[pid]["abstract"] != after[pid]["abstract"]
                    for pid in same
                ),
                abstract_terms=POLICIES["abstract"][venue]["terms"],
                decision="review_required" if unsafe else "local_candidate",
            )
        )
    if set(groups) != set(EDITIONS):
        raise ValueError("not all registered editions were audited")
    return {
        "release": store.manifest["release"],
        "snapshot": snapshot,
        "records": store.size,
        "published_abstracts": sum(e["coverage"]["abstract"] for e in report),
        "ready_for_publication": False,
        "pending": [
            "Review collection-level redistribution rights before external distribution.",
            "No new confirmation of publication status beyond each dated source.",
        ],
        "editions": report,
    }


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--input", type=Path, required=True)
    cli.add_argument("--release", type=Path, required=True)
    cli.add_argument("--snapshot", required=True)
    args = cli.parse_args()
    result = audit(args.input, args.release, args.snapshot)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if any(e["decision"] == "review_required" for e in result["editions"]):
        raise SystemExit(1)
