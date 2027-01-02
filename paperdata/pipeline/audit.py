"""Produce one row per edition. The report deliberately contains no paper text."""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from itertools import groupby
from pathlib import Path
from urllib.parse import urlsplit

from paperdata.codec import digest
from paperdata.snapshot import Store

from .abstracts import supplement
from .dataset import EDITIONS, VOLUMES
from .records import CORRECTABLE, DECISIONS, UNRESOLVED, check_edition, edition_digest, read_inputs


def review_inputs(source: Path, metadata: Path) -> dict:
    """Show what a new admission would change. Never update the registry here."""
    records, _ = read_inputs(source)
    variants = supplement(records, metadata)
    groups: dict[str, list[dict]] = defaultdict(list)
    for row in records:
        groups[row["evidence"]["source"]].append(row)
    result = {}
    for key, group in groups.items():
        sha = edition_digest(group)
        result[key] = {
            "changed": EDITIONS[key].get("release_sha256") != sha,
            "release_sha256": sha,
            "records": len(group),
            "abstracts": sum(bool(r["abstract"]) for r in group),
            "providers": Counter(r["evidence"]["abstract"]["provider"] for r in group if r["abstract"]),
            "decisions": sorted(r["id"] for r in group if r["id"] in DECISIONS),
            "preprint_byline_review": {
                r["id"]: variants[r["id"]] for r in group if r["id"] in variants
            },
        }
    return result


def audit(source: Path, release: Path, snapshot: str) -> dict:
    store = Store(release, snapshot)
    inputs = {f["path"]: f for f in json.loads((source / "manifest.json").read_bytes())["files"]}
    groups = {e["key"]: e for e in store.manifest["editions"]}
    report = []
    for key, records in groupby(store.records(), key=lambda r: r["evidence"]["source"]):
        path = f"papers/{key}.jsonl"
        original = (source / path).read_bytes()
        if digest(original) != EDITIONS[key]["sha256"]:
            raise ValueError(f"{key}: private input changed")
        before = {doc["id"]: doc for doc in map(json.loads, original.splitlines())}
        after = {doc["id"]: doc for doc in records}
        same = before.keys() & after.keys()
        changed = {
            k: sum(before[pid][k] != after[pid][k] for pid in same)
            for k in (*CORRECTABLE, "doi", "url", "track", "openreview_id", "topic", "presentation")
        }
        reasons = Counter(
            r["evidence"]["missing"]["abstract"] for r in after.values() if not r["abstract"]
        )
        check_edition(key, list(after.values()), synthetic=False)
        unsafe = bool(
            before.keys() != after.keys()
            or any(
                before[pid][field] != after[pid][field]
                and after[pid][field] != DECISIONS.get(pid, {}).get(field, before[pid][field])
                for field in CORRECTABLE
                if field != "title" or key not in VOLUMES or VOLUMES[key].get("provider") == "program"
                for pid in same
            )
            or changed["doi"]
            or any(
                before[pid]["url"] != after[pid]["url"]
                and after[pid]["url"] != UNRESOLVED["records"].get(before[pid]["doi"])
                for pid in same
            )
            or changed["openreview_id"]
            or changed["track"]
            or changed["presentation"]
            or changed["topic"]
            and VOLUMES.get(key, {}).get("provider") != "program"
        )
        report.append(
            dict(
                **groups[key],
                source_hosts=sorted({urlsplit(s).hostname for s in inputs[path]["sources"]}),
                source_sha256=EDITIONS[key]["sha256"],
                primary=VOLUMES.get(key),
                added=sorted(after.keys() - before.keys()),
                removed=sorted(before.keys() - after.keys()),
                changed=changed,
                corrections=sorted(pid for pid in same if pid in DECISIONS),
                abstract_providers=dict(
                    Counter(
                        r["evidence"]["abstract"]["provider"] for r in after.values() if r["abstract"]
                    )
                ),
                missing_abstracts=dict(reasons),
                published_abstract_changed=sum(
                    bool(after[pid]["abstract"]) and before[pid]["abstract"] != after[pid]["abstract"]
                    for pid in same
                ),
                decision="review_required" if unsafe else "reviewed_inputs",
            )
        )
    if {e["key"] for e in report} != set(EDITIONS) or len(report) != len(EDITIONS):
        raise ValueError("not all registered editions were audited")
    return {
        "release": store.manifest["release"],
        "snapshot": snapshot,
        "records": store.size,
        "published_abstracts": sum(e["coverage"]["abstract"] for e in report),
        "review_required": [e["key"] for e in report if e["decision"] == "review_required"],
        "scope": "Differences in identity, bibliographic fields and provenance from the reviewed inputs.",
        "editions": report,
    }


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--input", type=Path, required=True)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--metadata", type=Path, help="Review the proposed edition digests before building"
    )
    mode.add_argument(
        "--release", type=Path, help="Verify the built catalog against the approved source"
    )
    cli.add_argument("--snapshot")
    args = cli.parse_args()
    if bool(args.release) != bool(args.snapshot):
        cli.error("--snapshot is required only with --release")
    if args.metadata:
        print(json.dumps(review_inputs(args.input, args.metadata), indent=2, ensure_ascii=False))
        raise SystemExit
    result = audit(args.input, args.release, args.snapshot)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if any(e["decision"] == "review_required" for e in result["editions"]):
        raise SystemExit(1)
