"""Complete checks run during installation, never implicitly on a normal query."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from .codec import CARD_FIELDS, CONTRACT, PAGE, PAPER_FIELDS, digest, encode
from .errors import IntegrityError
from .query import identifier
from .snapshot import Store


def positions(deltas: list[int], size: int):
    if not isinstance(deltas, list) or not deltas:
        raise IntegrityError("postings")
    p = 0
    for i, delta in enumerate(deltas):
        if type(delta) is not int or delta < 0 or i and delta == 0:
            raise IntegrityError("postings")
        p += delta
        if p >= size * 65536:
            raise IntegrityError("postings")
        yield p


def verify(path: Path, snapshot: str) -> dict:
    store = Store(path, snapshot)
    try:
        return _verify(store)
    except (KeyError, ValueError, IndexError, AttributeError, TypeError, OverflowError):
        raise IntegrityError("cross_reference") from None


def _verify(store: Store) -> dict:
    inventory = store.inventory()
    actual = set()
    for file in store.root.rglob("*"):
        if file.is_symlink() or not (file.is_dir() or file.is_file()):
            raise IntegrityError("paths")
        if file.is_file():
            actual.add(file.relative_to(store.root).as_posix())
    if actual != set(inventory) | {"manifest.json"}:
        raise IntegrityError("paths")
    ids: list[str] = []
    signatures = []
    locators = {}
    keys: dict[str, list[int]] = {}
    fac = store.read(store.files["facets"], cache=False)
    cols = fac["columns"]
    values = fac["values"]
    if values["edition"] != [e["key"] for e in store.manifest["editions"]] or any(
        len(cols[name]) != store.size
        for name in ("edition", "track", "topic", "presentation", "abstract", "status")
    ):
        raise IntegrityError("facets")
    for i, info in enumerate(store.directory("details")):
        docs = store.read(info, cache=False)
        cards = store.read(store.directory("cards")[i], cache=False)
        for j, (r, card) in enumerate(zip(docs, cards, strict=True)):
            n = i * PAGE + j
            pid = r["id"]
            if not pid.isascii() or (ids and pid <= ids[-1]) or set(r) != set(PAPER_FIELDS):
                raise IntegrityError("details")
            if card != {k: r[k] for k in CARD_FIELDS}:
                raise IntegrityError("cards")
            for name in ("edition", "track", "topic", "presentation", "status"):
                index = cols[name][n]
                if (
                    type(index) is not int
                    or not 0 <= index < len(values[name])
                    or values[name][index]
                    != (r["evidence"]["source"] if name == "edition" else r[name])
                ):
                    raise IntegrityError("facets")
            if cols["abstract"][n] != int(bool(r["abstract"])) or (
                r["abstract"] and r["evidence"]["abstract"]["decision"] not in ("publish", "educational")
            ):
                raise IntegrityError("rights")
            ids.append(pid)
            signatures.append(digest(encode(r, sort=True)))
            locators[pid] = {k: r[k] for k in ("id", "title", "url", "pdf_url", "status")}
            for field in ("id", "url", "pdf_url", "doi"):
                if r[field]:
                    route = identifier(r[field])
                    if not route:
                        raise IntegrityError("identifiers")
                    target = keys.setdefault(route[0], [])
                    if not target or target[-1] != n:
                        target.append(n)
            if r["openreview_id"]:
                key = "or:" + r["openreview_id"]
                if key in keys and keys[key] != [n]:
                    raise IntegrityError("identifiers")
                keys[key] = [n]
    signatures_by_id = dict(zip(ids, signatures, strict=True))
    counts = {e["key"]: e for e in store.manifest["editions"]}
    for info in store.manifest["files"]:
        role = info["role"]
        if role in ("sources", "contracts", "lexicon"):
            store.read(info, cache=False)
        elif role == "catalog":
            rows = store.read(info, cache=False)
            ed = counts[info["edition"]]
            if (
                len(rows) != ed["records"]
                or Counter(r["track"] for r in rows) != ed["tracks"]
                or any(sum(r[f] is not None for r in rows) != v for f, v in ed["coverage"].items())
            ):
                raise IntegrityError(role)
            for row in rows:
                if row["evidence"]["source"] != ed["key"] or digest(
                    encode(row, sort=True)
                ) != signatures_by_id.pop(row["id"]):
                    raise IntegrityError(role)
        elif role == "locator":
            for record in store.read(info, cache=False):
                if record != locators.pop(record["id"]) or not record["id"].startswith(
                    info["edition"].replace("/", "-") + "-"
                ):
                    raise IntegrityError(role)
    if locators or signatures_by_id:
        raise IntegrityError("coverage")
    for info in store.directory("identifiers"):
        for key, value in store.read(info, cache=False).items():
            if int(digest(key.encode())[:2], 16) != info["bucket"] or keys.pop(key) != (
                value if isinstance(value, list) else [value]
            ):
                raise IntegrityError("identifiers")
    if keys:
        raise IntegrityError("identifiers")
    if sorted(store.read(store.files["titles"], cache=False)) != list(range(store.size)):
        raise IntegrityError("titles")
    previous = None
    last = -1
    for info in store.directory("postings"):
        block = store.read(info, cache=False)
        if (
            list(block) != sorted(block)
            or next(iter(block)) != info["first"]
            or next(reversed(block)) != info["last"]
        ):
            raise IntegrityError("postings")
        for term, deltas in block.items():
            for p in positions(deltas, store.size):
                if term == previous and p <= last:
                    raise IntegrityError("postings")
                previous, last = term, p
    return dict(
        ok=True,
        contract=CONTRACT,
        snapshot=store.snapshot,
        release=store.manifest["release"],
        records=store.size,
        files=len(inventory) + 1,
        bytes=sum(i["bytes"] for i in inventory.values())
        + (store.root / "manifest.json").stat().st_size,
    )
