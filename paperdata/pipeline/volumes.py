"""Pinned publisher metadata. Resolve by the official landing page, never by a title guess."""

from __future__ import annotations

import argparse
import hashlib
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from .acquire.acl import parse
from .acquire.acm import sigir_program
from .acquire.fulltext import from_pdf
from .acquire.http import Fetcher
from .acquire.text import clean, title_key
from .dataset import VOLUMES


def _text(value: str) -> str:
    # PMLR uses braces for BibTeX case protection. Leave math groups intact.
    parts = re.split(r"(?<!\\)(\$\$?.+?(?<!\\)\$\$?)", value)
    for i in range(0, len(parts), 2):
        parts[i] = re.sub(r"(?<!\\)[{}]", "", parts[i])
    return clean("".join(parts))


def _pmlr(data: bytes) -> dict[str, dict]:
    # Only parse the publisher's pinned export layout. Fail on missing/duplicate canonical URLs.
    records = {}
    for block in re.split(r"^@InProceedings\{", data.decode("utf-8"), flags=re.M)[1:]:
        url = re.search(r"^  url\s*=\s*\{(.*?)\},\s*$", block, re.M)
        title = re.search(r"^  title\s*=\s*\{(.*?)\},\s*$", block, re.M)
        abstract = re.search(r"^  abstract\s*=\s*\{(.*?)\}\n\}", block, re.M | re.S)
        if not url or not title or not abstract or url[1] in records:
            raise ValueError("Unrecognized PMLR volume. Recheck metadata before admission.")
        records[url[1]] = dict(
            title=_text(title[1]), abstract=clean(abstract[1]), original=clean(title[1])
        )
    return records


def published(root: Path, edition: str, rows: list[dict]) -> None:
    """Bind fields to the reviewed version before tokenization."""
    pin = VOLUMES[edition]
    data = (root / "evidence" / pin["file"]).read_bytes()
    if hashlib.sha256(data).hexdigest() != pin["sha256"]:
        raise ValueError(f"{edition}: changed publisher metadata. Compare and review before use.")
    if pin.get("provider") == "program":
        # Proceedings determine membership, author order and title.
        # The schedule supplies presentations and named research sessions.
        schedule = sigir_program(data.decode("utf-8"))
        for row in rows:
            entry = schedule.get(row["doi"])
            if entry is None or row["presentation"] != entry[1]:
                raise ValueError(f"{row['id']}: schedule conflicts with the reviewed presentation")
            row["abstract"], _, row["topic"] = entry
        return
    primary = (
        {r["url"]: r for r in parse(data, int(edition.split("/")[1]))}
        if edition.startswith("acl/")
        else _pmlr(data)
    )
    if len(primary) != len(rows) or set(primary) != {r["url"] for r in rows}:
        raise ValueError(f"{edition}: incomplete volume alignment")
    articles = {e["url"]: e for e in pin.get("articles", [])}
    if len(articles) != len(pin.get("articles", [])):
        raise ValueError(f"{edition}: repeated article evidence")
    for r in rows:
        final = primary[r["url"]]
        title = final.get("original", final["title"])
        # Compare the literal characters first. An undelimited command next
        # to a name would otherwise swallow the name during title folding.
        flat = title.replace(r"\(", "").replace(r"\)", "")
        if r["title"] != flat and title_key(r["title"]) not in (
            title_key(title),
            title_key(title.replace("{", "").replace("}", "")),
        ):
            raise ValueError(f"{r['id']}: title conflict")
        if "authors" in final and (r["authors"] != final["authors"] or r["doi"] != final["doi"]):
            raise ValueError(f"{r['id']}: author or DOI conflict")
        r["title"] = final["title"]
        r["abstract"] = final["abstract"]
        if article := articles.pop(r["pdf_url"], None):
            if final.get("pdf_url") != r["pdf_url"]:
                raise ValueError(f"{r['id']}: article conflicts with volume")
            r["abstract"] = from_pdf(root / "evidence" / article["file"], r, article)
    if articles:
        raise ValueError(f"{edition}: unresolved article registrations")


def publication(edition: str, row: dict) -> dict:
    """Cite the evidence actually used for the released abstract."""
    pin = VOLUMES.get(edition, {})
    for article in pin.get("articles", []):
        if row.get("pdf_url") == article["url"]:
            return article
    return pin


def _inputs(editions: list[str] | None):
    for key in editions or list(VOLUMES):
        pin = VOLUMES[key]
        yield key, pin, Path(pin["file"]).suffix[1:]
        for article in pin.get("articles", []):
            yield key, article, "pdf"


def acquire(dest: Path, editions: list[str] | None = None) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=dest) as temp:
        fetcher = Fetcher(Path(temp), retries=2)
        for key, pin, kind in _inputs(editions):
            file = dest / pin["file"]
            if file.exists():
                if hashlib.sha256(file.read_bytes()).hexdigest() != pin["sha256"]:
                    raise ValueError(f"{key}: unrecognized local file")
                continue
            data = fetcher.fetch(pin["url"], pin["file"], kind, delay=0.4)
            if hashlib.sha256(data).hexdigest() != pin["sha256"]:
                raise ValueError(f"{key}: publisher metadata changed, review the new edition")
            (Path(temp) / pin["file"]).rename(file)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--input", required=True, type=Path)
    cli.add_argument("--edition", choices=sorted(VOLUMES), action="append")
    args = cli.parse_args()
    acquire(args.input / "evidence", args.edition)
