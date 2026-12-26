"""Complete checks run during installation, never implicitly on a normal query."""

from __future__ import annotations

import re
from collections import Counter
from datetime import date
from pathlib import Path

from .codec import CARD_FIELDS, CONTRACT, PAGE, PAPER_FIELDS, digest
from .errors import IntegrityError
from .query import record_keys, title_postings, words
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


_PREPRINT = re.compile(r"https://arxiv\.org/abs/\d{4}\.\d{4,5}v[1-9]\d*")


def check_abstract(row: dict, *, synthetic: bool) -> None:
    """Bind the displayed text to one source and keep other versions distinct."""
    evidence = row["evidence"]
    claim = evidence["abstract"]
    missing = evidence["missing"].get("abstract")
    text = row["abstract"]
    if text is None:
        if (
            claim is not None
            or missing not in {"not_provided", "ambiguous", "unverified"}
            or "preprint" in evidence
        ):
            raise IntegrityError("abstract")
        return
    if (
        not isinstance(text, str)
        or not text.strip()
        or re.search(r"[\x00-\x1f\x7f-\x9f\ufffd]", text)
        or missing is not None
        or not isinstance(claim, dict)
        or set(claim) != {"provider", "locator", "observed_on", "transform"}
        or claim["transform"] != "normalized_plain_text"
    ):
        raise IntegrityError("abstract")
    provider, locator = claim["provider"], claim["locator"]
    date.fromisoformat(claim["observed_on"])
    if not locator.startswith("https://"):
        raise IntegrityError("abstract")
    if synthetic:
        if (
            provider != "synthetic"
            or evidence["metadata"] != "synthetic"
            or not locator.startswith("https://papers.example.invalid/")
            or "preprint" in evidence
        ):
            raise IntegrityError("abstract")
        return
    if row["status"] in {"withdrawn", "retracted"}:
        raise IntegrityError("abstract")
    if "preprint" in evidence and (
        provider == "arxiv" or not _PREPRINT.fullmatch(evidence["preprint"])
    ):
        raise IntegrityError("preprint")
    if not (
        provider in {"archive", "proceedings"}
        and locator == row["url"]
        or provider == "publisher_pdf"
        and locator == row["pdf_url"]
        or provider == "openreview"
        and row["openreview_id"]
        and locator == "https://openreview.net/forum?id=" + row["openreview_id"]
        or provider == "arxiv"
        and _PREPRINT.fullmatch(locator)
        or provider == "openalex"
        and row["doi"]
        and re.fullmatch(r"https://openalex\.org/W[0-9]+", locator)
        or provider == "semanticscholar"
        and row["doi"]
        and re.fullmatch(r"https://www\.semanticscholar\.org/paper/[0-9a-f]{40}", locator)
        or provider == "program"
        and row["venue"] == "ACM MM"
        and locator == f"https://{row['year']}.acmmm.org/site/technical-programme.html"
    ):
        raise IntegrityError("abstract")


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
    editions = {e["key"]: e for e in store.manifest["editions"]}
    by_track: dict[str, Counter] = {k: Counter() for k in editions}
    coverage: dict[str, Counter] = {k: Counter() for k in editions}
    inactive: Counter = Counter()
    previous_id = ""
    locators = {}
    keys: dict[str, list[int]] = {}
    fac = store.read(store.files["facets"], cache=False)
    cols = fac["columns"]
    values = fac["values"]
    if values["edition"] != [e["key"] for e in store.manifest["editions"]] or any(
        len(cols[name]) != store.size
        for name in (
            "edition",
            "track",
            "topic",
            "presentation",
            "abstract_words",
            "status",
            "title_words",
        )
    ):
        raise IntegrityError("facets")
    for i, info in enumerate(store.directory("details")):
        docs = store.read(info, cache=False)
        cards = store.read(store.directory("cards")[i], cache=False)
        for j, (r, card) in enumerate(zip(docs, cards, strict=True)):
            n = i * PAGE + j
            pid = r["id"]
            if not pid.isascii() or pid <= previous_id or set(r) != set(PAPER_FIELDS):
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
            for key in ("title", "abstract"):
                count = cols[key + "_words"][n]
                if (
                    type(count) is not int
                    or count != len(words(r[key] or ""))
                    or (count == 0) != (r[key] is None)
                ):
                    raise IntegrityError(key + "_words")
            check_abstract(r, synthetic=store.manifest["synthetic"])
            previous_id = pid
            key = r["evidence"]["source"]
            ed = editions[key]
            if (
                not pid.startswith(key.replace("/", "-") + "-")
                or r["venue"] != ed["venue"]
                or r["year"] != ed["year"]
                or r["evidence"]["locator"] != r["url"]
            ):
                raise IntegrityError("edition")
            if "doi_unresolved_on" in r["evidence"]:
                date.fromisoformat(r["evidence"]["doi_unresolved_on"])
                if not r["doi"] or not r["url"].startswith("https://dblp.org/rec/conf/"):
                    raise IntegrityError("doi")
            by_track[key][r["track"]] += 1
            inactive[key] += int(r["status"] in {"withdrawn", "retracted"})
            for field in ("abstract", "topic", "presentation", "doi", "openreview_id", "pdf_url"):
                coverage[key][field] += int(r[field] is not None)
            locators[pid] = {k: r[k] for k in ("id", "title", "url", "pdf_url", "status")}
            for key in record_keys(r):
                entries = keys.setdefault(key, [])
                if entries and key.startswith(("id:", "or:", "doi:")):
                    raise IntegrityError("identifiers")
                entries.append(n)
    keys.update(title_postings([row["title"] for row in locators.values()]))
    for key, ed in editions.items():
        if (
            by_track[key].total() != ed["records"]
            or dict(by_track[key]) != ed["tracks"]
            or dict(coverage[key]) != ed["coverage"]
            or inactive[key] != ed["inactive"]
        ):
            raise IntegrityError("coverage")
    for info in store.manifest["files"]:
        role = info["role"]
        if role in ("contracts", "lexicon"):
            store.read(info, cache=False)
        elif role == "locator":
            for record in store.read(info, cache=False):
                if record != locators.pop(record["id"]) or not record["id"].startswith(
                    info["edition"].replace("/", "-") + "-"
                ):
                    raise IntegrityError(role)
    if locators:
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
                field = (p >> 14) & 3
                if field < 2 and (p & 16383) >= cols[("title_words", "abstract_words")[field]][p >> 16]:
                    raise IntegrityError("postings")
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
