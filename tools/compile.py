"""Build a new immutable release from reviewed private inputs or the synthetic fixture."""

from __future__ import annotations

import argparse
import itertools
import json
import sys
import tempfile
import unicodedata
from array import array
from collections import Counter, defaultdict
from collections.abc import Iterator, Sequence
from pathlib import Path

from confpapers.codec import (
    AUTHOR_STRIDE,
    CARD_FIELDS,
    CONTRACT,
    PAGE,
    RELEASE,
    compress,
    descriptor,
    digest,
    encode,
)
from confpapers.query import (
    ALIASES,
    FORMS,
    GREEK,
    normalize,
    record_keys,
    words,
)

from .dataset import REPO_DIR
from .rights import INACTIVE, POLICIES, admit, check_edition, read_inputs

KIB = 1024
TARGET = 96 * KIB
HOT = 256 * KIB


def batches(values: Sequence, n: int) -> Iterator:
    for offset in range(0, len(values), n):
        yield values[offset : offset + n]


def fixture() -> tuple[list[dict], list[dict]]:
    raw = json.loads((REPO_DIR / "sources/example.json").read_bytes())
    meta = dict(
        key="iclr/2025",
        venue="ICLR",
        year=2025,
        status="published",
        observed_on="2026-12-22",
        gap=None,
        records=len(raw),
    )
    return [admit(r, meta["key"], meta, synthetic=True) for r in raw], [meta]


def forms() -> dict:
    # The same lexical exceptions ship to the browser. Lowercase and casefold differ.
    exceptions = {
        c: c.casefold() for c in map(chr, range(sys.maxunicode + 1)) if c.lower() != c.casefold()
    }
    return {
        "unicode": unicodedata.unidata_version,
        "exceptions": exceptions,
        "greek": GREEK,
        "forms": FORMS,
        "aliases": ALIASES,
    }


def postings(rows: list[dict]) -> dict[str, array]:
    inverted: dict[str, array] = defaultdict(lambda: array("Q"))
    for n, row in enumerate(rows):
        base = n * 65536
        for field, key in enumerate(("title", "abstract", "topic")):
            terms = words(row[key] or "")
            if len(terms) > 16384:
                raise ValueError(f"{row['id']}: position overflow")
            for i, term in enumerate(terms):
                inverted[term].append(base + field * 16384 + i)
        for a, name in enumerate(row["authors"]):
            terms = words(name)
            if len(terms) > AUTHOR_STRIDE or (a + 1) * AUTHOR_STRIDE > 16384:
                raise ValueError(f"{row['id']}: author position overflow")
            for i, term in enumerate(terms):
                inverted[term].append(base + 49152 + a * AUTHOR_STRIDE + i)
    return inverted


def differences(seq: Sequence[int]) -> list[int]:
    return [seq[0], *(b - a for a, b in itertools.pairwise(seq))]


def term_chunks(inverted: dict[str, array]) -> Iterator[dict]:
    """Partition by sorted term. Oversize terms span disjoint ranges of documents."""

    def split(block: dict) -> Iterator[dict]:
        data = encode(block)
        if len(compress(data)) <= 128 * KIB:
            yield block
        elif len(block) > 1:
            entries = list(block.items())
            mid = len(entries) // 2
            yield from split(dict(entries[:mid]))
            yield from split(dict(entries[mid:]))
        elif len(compress(data)) <= HOT:
            yield block
        else:
            word, values = next(iter(block.items()))
            seq = list(itertools.accumulate(values))
            mid = len(seq) // 2
            while mid < len(seq) and seq[mid] // 65536 == seq[mid - 1] // 65536:
                mid += 1
            if mid == len(seq):
                raise ValueError("one posting segment exceeds the byte budget")
            yield from split({word: values[:mid]})
            yield from split({word: differences(seq[mid:])})

    current = {}
    size = 0
    for word in sorted(inverted):
        seq = inverted.pop(word)
        amount = len(seq) * 2.2 + len(word) + 8
        if current and size + amount > TARGET:
            yield from split(current)
            current = {}
            size = 0
        current[word] = differences(seq)
        size += amount
    if current:
        yield from split(current)


def lookup(rows: list[dict]) -> list[dict]:
    buckets: list[dict] = [{} for _ in range(256)]
    for n, row in enumerate(rows):
        for key in sorted(record_keys(row)):
            bucket = buckets[int(digest(key.encode())[:2], 16)]
            if key in bucket:
                if key.startswith(("doi:", "id:", "or:")):
                    raise ValueError(f"{row['id']}: ambiguous key {key.split(':')[0]}")
                prev = bucket[key]
                bucket[key] = [*prev, n] if isinstance(prev, list) else [prev, n]
            else:
                bucket[key] = n
    return buckets


def facets(rows: list[dict], editions: list[dict]) -> dict:
    tables: dict[str, list] = {"edition": [ed["key"] for ed in editions]}
    indices: dict[str, dict] = {}
    for name in ("track", "topic", "presentation", "status"):
        tables[name] = sorted({row[name] for row in rows}, key=lambda v: v or "")
    for name, v in tables.items():
        indices[name] = {value: i for i, value in enumerate(v)}
    columns = {
        name: [d[row["evidence"]["source"] if name == "edition" else row[name]] for row in rows]
        for name, d in indices.items()
    }
    columns["abstract"] = [int(bool(row["abstract"])) for row in rows]
    columns["title_words"] = [len(words(row["title"])) for row in rows]
    return {"values": tables, "columns": columns}


def compile_into(
    root: Path, rows: list[dict], editions: list[dict], release: str, *, example: bool = False
) -> dict:
    if not RELEASE.fullmatch(release) or not rows or len(rows) > 2_000_000:
        raise ValueError("invalid release name or size")
    if not example and unicodedata.unidata_version != "15.0.0":
        raise ValueError("use the pinned CPython 3.12 compiler")
    rows.sort(key=lambda r: r["id"].encode("ascii"))
    if not example:
        seen: dict[str, str] = {}
        for row in rows:
            if text := row["abstract"]:
                signature = digest(text.encode())
                if signature in seen:
                    raise ValueError(f"Check duplicate abstracts: {seen[signature]}, {row['id']}")
                seen[signature] = row["id"]
    files = []

    def write(role: str, path: str, value, **extra) -> dict:
        data = encode(value)
        raw = compress(data)
        info = dict(
            role=role,
            path=path,
            bytes=len(raw),
            max_decoded_bytes=len(data),
            records=len(value),
            sha256=digest(raw),
            **extra,
        )
        descriptor(info)
        dest = root / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("xb") as f:
            f.write(raw)
        return info

    for ed in editions:
        key = ed["key"]
        items = [r for r in rows if r["evidence"]["source"] == key]
        if len(items) != ed["records"]:
            raise ValueError(f"{key}: incomplete edition")
        check_edition(key, items, synthetic=example)
        ed["coverage"] = {
            k: sum(r[k] is not None for r in items)
            for k in ("abstract", "topic", "presentation", "doi", "openreview_id", "pdf_url")
        }
        ed["tracks"] = dict(sorted(Counter(r["track"] for r in items).items()))
        ed["inactive"] = sum(r["status"] in INACTIVE for r in items)
        subset = [{k: r[k] for k in ("id", "title", "url", "pdf_url", "status")} for r in items]
        files.append(write("locator", f"lookup/{key}.json.gz", subset, edition=key))
    if sum(e["records"] for e in editions) != len(rows):
        raise ValueError("unregistered record")
    policies = (
        POLICIES
        if not example
        else {
            "metadata": {"distribution": "synthetic"},
            "abstract": {"iclr": {"decision": "publish", "license": "CC0-1.0"}},
        }
    )
    files.append(write("sources", "sources/rights.json.gz", policies))
    definitions = {
        p.name: json.loads(p.read_bytes()) for p in sorted((REPO_DIR / "contracts").glob("*.json"))
    }
    if not definitions:
        raise ValueError("no contracts found")
    files.append(write("contracts", "contracts/definitions.json.gz", definitions))
    files.append(write("lexicon", "search/lexicon.json.gz", forms()))
    files.append(write("facets", "search/facets.json.gz", facets(rows, editions)))
    order = sorted(range(len(rows)), key=lambda i: normalize(rows[i]["title"]))
    rank = [0] * len(rows)
    for i, n in enumerate(order):
        rank[n] = i
    files.append(write("titles", "search/titles.json.gz", rank))
    for role in ("cards", "details", "identifiers", "postings"):
        blocks = []
        if role in ("cards", "details"):
            for i, group in enumerate(batches(rows, PAGE)):
                block = group if role == "details" else [{k: r[k] for k in CARD_FIELDS} for r in group]
                blocks.append(write(role, f"search/{role}/{i}.json.gz", block))
        elif role == "identifiers":
            for i, bucket in enumerate(lookup(rows)):
                if bucket:
                    blocks.append(write(role, f"lookup/keys/{i}.json.gz", bucket, bucket=i))
        else:
            for i, block in enumerate(term_chunks(postings(rows))):
                blocks.append(
                    write(
                        role,
                        f"search/terms/{i}.json.gz",
                        block,
                        first=next(iter(block)),
                        last=next(reversed(block)),
                    )
                )
        files.append(write(role, f"search/{role}.json.gz", blocks))
    manifest = dict(
        contract=CONTRACT,
        release=release,
        records=len(rows),
        page_size=PAGE,
        synthetic=example,
        observed_on=max([e["observed_on"] for e in editions] + [policies.get("reviewed_on", "")]),
        editions=editions,
        files=files,
    )
    raw = encode(manifest, sort=True) + b"\n"
    (root / "manifest.json").write_bytes(raw)
    return {"snapshot": digest(raw), "release": release}


def build_release(
    destination: Path, rows: list[dict], editions: list[dict], release: str, *, example: bool = False
) -> dict:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        raise FileExistsError("Refusing to replace an existing release directory.")
    with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
        stage = Path(temp) / "release"
        stage.mkdir()
        pin = compile_into(stage, rows, editions, release, example=example)
        stage.rename(destination)
    return pin


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--example", action="store_true")
    source.add_argument("--input", type=Path)
    parser.add_argument("--metadata", type=Path, help="Reviewed supplementary metadata directory")
    parser.add_argument("--edition", action="append")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--release", required=True)
    args = parser.parse_args()
    if args.example and (args.edition or args.metadata):
        parser.error("--edition and --metadata require --input")
    rows, editions = fixture() if args.example else read_inputs(args.input, args.edition)
    if args.metadata:
        from .abstracts import supplement

        supplement(rows, args.metadata)
    print(
        encode(build_release(args.output, rows, editions, args.release, example=args.example)).decode()
    )


if __name__ == "__main__":
    main()
