"""Build an educational abstract-enriched release from a verified catalog and a prior archive.

The archive must be a JSONL gzip stream of [paper_id, normalized_abstract] pairs.
It is treated as source-derived material. This tool never invents text and refuses
duplicate IDs, malformed text, ID mismatches, or an unexpected archive digest.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import unicodedata
from pathlib import Path

from confpapers.snapshot import Store
from confpapers.verify import verify

from .compile import build_release

ARCHIVE_SHA256 = "cc54528fcc27a23227ef85cb36d00b1eebb2f42a58d6a3965de524129545b82d"
MIN_LENGTH = 100
MAX_LENGTH = 8000
TERMS = {
    "AAAI": "https://aaai.org/aaai-publications/",
    "NeurIPS": "https://proceedings.neurips.cc/",
    "ICLR": "https://iclr.cc/FAQ/Copyright",
    "CVPR": "https://openaccess.thecvf.com/",
    "ICCV": "https://openaccess.thecvf.com/",
    "KDD": "https://www.acm.org/publications/policies/open-access",
    "ACM MM": "https://www.acm.org/publications/policies/open-access",
    "WWW": "https://www.acm.org/publications/policies/open-access",
    "SIGIR": "https://www.acm.org/publications/policies/open-access",
}
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ufffd]")
LEADING_LABEL = re.compile(r"^\s*abstract\s*[:.]\s*", re.I)


def clean_text(value: str) -> str:
    value = unicodedata.normalize("NFC", value).replace("\u00a0", " ").replace("\x02", "-")
    value = LEADING_LABEL.sub("", value)
    value = " ".join(value.split()).strip()
    if not value or len(value) < MIN_LENGTH or len(value) > MAX_LENGTH or CONTROL.search(value):
        raise ValueError("abstract failed text-quality bounds")
    return value


def load_archive(path: Path) -> dict[str, str]:
    actual = hashlib.sha256(path.read_bytes()).hexdigest()
    if actual != ARCHIVE_SHA256:
        raise ValueError(f"unexpected archive digest {actual}")
    result: dict[str, str] = {}
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        for line_no, line in enumerate(stream, 1):
            value = json.loads(line)
            if not isinstance(value, list) or len(value) != 2:
                raise ValueError(f"archive line {line_no}: expected [id, abstract]")
            pid, abstract = value
            if not isinstance(pid, str) or not isinstance(abstract, str) or pid in result:
                raise ValueError(f"archive line {line_no}: invalid or duplicate ID")
            result[pid] = clean_text(abstract)
    return result


def enrich(source: Path, snapshot: str, archive: Path, destination: Path, release: str) -> dict:
    verify(source, snapshot)
    store = Store(source, snapshot)
    rows = []
    for info in store.manifest["files"]:
        if info["role"] == "catalog":
            rows.extend(store.read(info, cache=False))
    by_id = {row["id"]: row for row in rows}
    archived = load_archive(archive)
    unknown = sorted(set(archived) - set(by_id))
    if unknown:
        raise ValueError(f"archive contains {len(unknown)} unknown IDs")
    restored = 0
    for row in rows:
        if row["abstract"] is not None or row["id"] not in archived:
            continue
        row["abstract"] = archived[row["id"]]
        evidence = row["evidence"]
        evidence["abstract"] = {
            "decision": "educational",
            "license": None,
            "terms": TERMS[row["venue"]],
            "transform": "normalized_plain_text",
        }
        evidence["missing"].pop("abstract", None)
        restored += 1
    editions = [dict(ed) for ed in store.manifest["editions"]]
    for ed in editions:
        ed["observed_on"] = "2026-12-23"
    result = build_release(destination, rows, editions, release, example=False)
    result.update(
        restored_abstracts=restored,
        remaining_missing=sum(row["abstract"] is None for row in rows),
        source_archive_sha256=ARCHIVE_SHA256,
    )
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--snapshot", required=True)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--release", required=True)
    args = parser.parse_args()
    print(json.dumps(enrich(args.source, args.snapshot, args.archive, args.output, args.release), ensure_ascii=False))


if __name__ == "__main__":
    main()
