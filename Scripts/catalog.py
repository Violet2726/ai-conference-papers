"""Package the SDK release verbatim at the record level. No retokenization or ranking."""
import argparse
import json
import sqlite3
import struct
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def compressed(data):
    return struct.pack("<I", len(data)) + zlib.compress(data, 5)


def terms(store):
    """Join split SDK lists. Every shard restarts its delta base at zero."""
    current = None
    position = 0
    data = bytearray()
    for block in store.directory("postings"):
        for key, values in store.read(block, cache=False).items():
            if key != current:
                if current is not None:
                    yield current, compressed(data)
                current, position, data = key, 0, bytearray()
            elif values[0] <= position:
                raise ValueError("postings out of order")
            values[0] -= position
            for value in values:
                position += value
                if value < 0 or position >= store.size * 65536:
                    raise ValueError("invalid position")
                while value >= 128:
                    data.append(128 | (value & 127))
                    value >>= 7
                data.append(value)
    if current is not None:
        yield current, compressed(data)


def compile_store(store, destination):
    from confpapers.codec import CARD_FIELDS, encode
    tmp = destination.with_suffix(".sqlite.new")
    tmp.unlink(missing_ok=True)
    db = sqlite3.connect(tmp)
    try:
        db.executescript("""
            PRAGMA page_size=4096;
            PRAGMA journal_mode=OFF;
            PRAGMA synchronous=OFF;
            PRAGMA cache_size=-65536;
            PRAGMA user_version=3;
            CREATE TABLE blocks (key TEXT PRIMARY KEY, data BLOB NOT NULL) WITHOUT ROWID;
            CREATE TABLE terms (key TEXT PRIMARY KEY, data BLOB NOT NULL) WITHOUT ROWID;
            CREATE TABLE routes (key TEXT PRIMARY KEY, data BLOB NOT NULL) WITHOUT ROWID;
        """)

        def put(key, value):
            db.execute("INSERT INTO blocks VALUES (?,?)", (key, compressed(encode(value))))

        m = store.manifest
        if m["contract"] != 5 or m["page_size"] != 32:
            raise ValueError("unsupported SDK contract")
        put("info", dict(snapshot=store.snapshot, release=m["release"], records=store.size,
                         editions=m["editions"], synthetic=m["synthetic"]))
        def integers(key, values, width):
            if len(values) != store.size:
                raise ValueError(f"wrong vector length for {key}")
            raw = struct.pack(f"<{len(values)}{width}", *values)
            db.execute("INSERT INTO blocks VALUES (?,?)", (key, compressed(raw)))

        # Avoid decoding hundreds of thousands of JSON numbers before the first query.
        facets = store.read(store.files["facets"], cache=False)
        put("labels", facets["values"])
        for name in ("edition", "status", "track", "topic", "presentation", "title_words", "abstract_words"):
            integers("column/" + name, facets["columns"][name], "H")
        integers("titles", store.read(store.files["titles"], cache=False), "I")
        put("lexicon", store.read(store.files["lexicon"], cache=False))
        # A single verified copy of each paper. Each compressed page begins
        # with the byte boundaries of its JSON records, so a result never
        # has to deserialize the other 31 papers in its block.
        pages = zip(store.directory("cards"), store.directory("details"), strict=True)
        for page, (card_info, detail_info) in enumerate(pages):
            cards = store.read(card_info, cache=False)
            details = store.read(detail_info, cache=False)
            if len(details) != min(32, store.size - 32 * page):
                raise ValueError("paper page size")
            offsets = [0]
            body = bytearray()
            for card, paper in zip(cards, details, strict=True):
                if card != {field: paper[field] for field in CARD_FIELDS}:
                    raise ValueError(f"paper card mismatch on page {page}")
                body.extend(encode(paper))
                offsets.append(len(body))
            header = struct.pack(f"<{len(offsets)}I", *offsets)
            db.execute("INSERT INTO blocks VALUES (?,?)", (f"papers/{page}", compressed(header + body)))
        for block in store.directory("identifiers"):
            entries = store.read(block, cache=False)
            db.executemany("INSERT INTO routes VALUES (?,?)",
                           ((k, encode(v if isinstance(v, list) else [v])) for k, v in entries.items()))
        db.executemany("INSERT INTO terms VALUES (?,?)", terms(store))
        db.commit()
        if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise ValueError("invalid SQLite file")
        print(m["release"], store.size, "papers", db.execute("SELECT count(*) FROM terms").fetchone()[0],
              "terms", tmp.stat().st_size, "bytes")
    finally:
        db.close()
    tmp.replace(destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sdk", type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / "App/Catalog.sqlite")
    args = parser.parse_args()
    pin = json.loads((ROOT / "Catalog.json").read_bytes())
    sdk = args.sdk.resolve()
    if json.loads((sdk / "confpapers/pin.json").read_bytes()) != {
        k: pin[k] for k in ("snapshot", "release")
    }:
        raise ValueError("expected SDK commit " + pin["commit"])
    sys.path.insert(0, str(sdk))
    from confpapers.snapshot import Store
    store = Store(sdk / "confpapers/data", pin["snapshot"])
    if store.manifest["synthetic"] or store.manifest["release"] != pin["release"]:
        raise ValueError("expected production release")
    compile_store(store, args.output)


if __name__ == "__main__":
    main()
