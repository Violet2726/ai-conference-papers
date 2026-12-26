"""Build a new immutable release from reviewed private inputs or the synthetic fixture."""

from __future__ import annotations

import argparse
import itertools
import json
import re
import sys
import tempfile
import unicodedata
from array import array
from collections import Counter, defaultdict
from collections.abc import Iterator, Sequence
from pathlib import Path

import snowballstemmer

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
    FORMS,
    GREEK,
    STOP,
    normalize,
    record_keys,
    title_postings,
    words,
)

from .dataset import REPO_DIR
from .records import INACTIVE, admit, check_edition, read_inputs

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


_SHORT_FORM = re.compile(r"\(\s*([A-Z][A-Za-z]{1,8}?)(?:s)?\s*\)")


def definitions(value: str) -> Iterator[tuple[str, tuple[str, ...], tuple[str, ...]]]:
    """Read explicit long form (ABC) definitions, aligning initials from right to left."""
    for m in _SHORT_FORM.finditer(value):
        label = m[1]
        if sum(c.isupper() for c in label) < 2:
            continue
        # Keep at most two uninitialled connecting words. Different
        # connectors may spell the same definition with the same initials.
        short = label.lower()
        before = words(value[max(0, m.start() - 160) : m.start()])
        initials = []
        for i, word in enumerate(reversed(before), 1):
            if i > len(short) + 2:
                break
            if word[0] == short[-len(initials) - 1]:
                initials.append(word)
            elif not initials or word not in STOP:
                break
            if len(initials) == len(short):
                yield short, tuple(reversed(initials)), before[-i:]
                break


PROSE_WORD = re.compile(r"\b[a-zA-Z]{2,}\b(?!://)")


def prose(row: dict) -> str:
    return unicodedata.normalize("NFKC", row["title"] + "\n" + (row["abstract"] or ""))


def vocabulary(rows: list[dict]) -> tuple[Counter[str], dict[str, list[str]]]:
    counts: Counter[str] = Counter()
    evidence: dict[str, Counter] = defaultdict(Counter)
    for row in rows:
        text = prose(row)
        counts.update({t.lower() if t.istitle() else t for t in PROSE_WORD.findall(text)})
        for label, meaning, phrase in set(definitions(text)):
            evidence[label][(meaning, phrase)] += 1
    # Avoid treating ordinary lowercase words as method names.
    upper: Counter[str] = Counter()
    all_forms: Counter[str] = Counter()
    for word, count in counts.items():
        singular = word[:-1] if word.endswith("s") and word[0].isupper() else word
        all_forms[singular.lower()] += count
        if not word.islower():
            upper[singular.lower()] += count
    aliases = {}
    for label, phrases in sorted(evidence.items()):
        if upper[label] * 5 < all_forms[label] * 4:
            continue
        # Require one dominant reading across papers and an attested
        # contiguous spelling. Never synthesize a phrase from fragments.
        (meaning, phrase), n = min(phrases.items(), key=lambda item: (-item[1], item[0]))
        agree = sum(count for (key, _), count in phrases.items() if key == meaning)
        if n >= 10 and agree * 10 >= phrases.total() * 9:
            aliases[label] = list(phrase)
    return counts, aliases


def inflections(counts: Counter[str], total: Counter[str]) -> dict[str, str]:
    """Pair only attested forms, without folding names or altering exact postings."""
    # Short lower-case words are ambiguous. For initials, require the
    # capitalized base and a literal lower-case plural s in the source.
    pairs: dict[str, set[str]] = defaultdict(set)
    for word, frequency in counts.items():
        if (
            frequency < 3
            or not re.fullmatch(r"(?:[a-z]{4,}|[A-Z]{2,})s", word)
            or word.endswith(("ss", "is", "us"))
        ):
            continue
        forms = [word[:-1]]
        if word.endswith("ies"):
            forms.append(word[:-3] + "y")
        if word.endswith(("ses", "xes", "zes", "ches", "shes")):
            forms.append(word[:-2])
        base = max(forms, key=lambda w: counts[w])
        folded = word.lower()
        # Both spellings must be used predominantly in the same way.
        # Case folding alone confuses method names with ordinary nouns.
        if (
            counts[base] < 12
            or folded in FORMS
            or base.lower() in FORMS
            or counts[base] * 2 <= total[base.lower()]
            or frequency * 2 <= total[folded]
        ):
            continue
        pairs[folded].add(base.lower())
        pairs[base.lower()].add(folded)
    # A spelling may have several different uses. Only reversible
    # one-to-one pairs are useful for exploration.
    return {w: v for w in sorted(pairs) if len(pairs[w]) == 1 for v in pairs[w] if len(pairs[v]) == 1}


def related_forms(
    rows: list[dict], counts: Counter[str], total: Counter[str], pairs: dict[str, str]
) -> dict[str, list[str]]:
    """Propose English relatives at build time, then require corpus evidence.

    A shared stem alone says little about meaning. Keep only pairs that
    occur together in eight papers and at twice the independent rate.
    """
    stemmer = snowballstemmer.stemmer("english")
    families: dict[str, list[str]] = defaultdict(list)
    for word, count in counts.items():
        if (
            4 <= len(word) <= 40
            and word.islower()
            and count >= 3
            and 2 * count > total[word]
            and word not in STOP
            and words(word) == (word,)
        ):
            stem = stemmer.stemWord(word)
            if len(stem) >= 3:
                families[stem].append(word)

    candidates = {}
    for family in families.values():
        if len(family) < 2:
            continue
        # A reversible plural pair is already scored as one unit. Prefer
        # the more frequent spelling as its representative.
        family.sort(key=lambda w: (-counts[w] - counts[pairs.get(w, "")], -counts[w], w))
        for word in family:
            seen = {word, pairs.get(word)}
            choices = []
            for other in family:
                if other not in seen:
                    choices.append(other)
                    seen.update((other, pairs.get(other)))
            if choices:
                candidates[word] = choices

    docs: Counter[str] = Counter()
    together: Counter[tuple[str, str]] = Counter()
    for row in rows:
        terms = {FORMS.get(t, t) for t in PROSE_WORD.findall(prose(row).lower())}
        terms.update({pairs[t] for t in terms if t in pairs})
        for word in terms:
            if word in candidates:
                docs[word] += 1
                for other in candidates[word]:
                    if other in terms:
                        together[word, other] += 1
    related = {}
    for word, choices in sorted(candidates.items()):
        strong = [
            other
            for other in choices
            if (n := together[word, other]) >= 8 and n * len(rows) >= 2 * docs[word] * docs[other]
        ]
        if strong:
            related[word] = strong
    return related


def author_spellings(rows: list[dict]) -> dict[str, list[str]]:
    """Index only variants actually used in bylines. Preserve the printed names."""
    variants: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        for name in row["authors"]:
            if name.isascii():
                continue
            for term in words(name):
                if term.isascii():
                    continue
                plain = "".join(
                    c for c in unicodedata.normalize("NFD", term) if not unicodedata.combining(c)
                )
                if plain and plain.isascii():
                    variants[plain].add(term)
    return {k: sorted(v) for k, v in sorted(variants.items())}


def forms(rows: list[dict]) -> dict:
    counts, aliases = vocabulary(rows)
    total: Counter[str] = Counter()
    for term, frequency in counts.items():
        total[term.lower()] += frequency
    pairs = inflections(counts, total)
    # The same lexical exceptions ship to the browser. Lowercase and casefold differ.
    exceptions = {
        c: c.casefold() for c in map(chr, range(sys.maxunicode + 1)) if c.lower() != c.casefold()
    }
    return {
        "unicode": unicodedata.unidata_version,
        "exceptions": exceptions,
        "greek": GREEK,
        "forms": FORMS,
        "aliases": aliases,
        "stop": sorted(STOP),
        "inflections": pairs,
        "related": related_forms(rows, counts, total, pairs),
        "author_spellings": author_spellings(rows),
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
    for key, ids in title_postings([row["title"] for row in rows]).items():
        buckets[int(digest(key.encode())[:2], 16)][key] = ids[0] if len(ids) == 1 else ids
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
    for key in ("title", "abstract"):
        columns[key + "_words"] = [len(words(row[key] or "")) for row in rows]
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
        ed["observed_on"] = max(
            [ed["observed_on"]]
            + [r["evidence"]["abstract"]["observed_on"] for r in items if r["abstract"]]
            + [r["evidence"]["effective_on"] for r in items if r["evidence"].get("effective_on")]
        )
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
    definitions = {
        p.name: json.loads(p.read_bytes()) for p in sorted((REPO_DIR / "contracts").glob("*.json"))
    }
    if not definitions:
        raise ValueError("no contracts found")
    files.append(write("contracts", "contracts/definitions.json.gz", definitions))
    files.append(write("lexicon", "search/lexicon.json.gz", forms(rows)))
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
        observed_on=max(e["observed_on"] for e in editions),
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
