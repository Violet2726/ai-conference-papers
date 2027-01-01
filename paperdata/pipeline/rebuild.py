"""Recompile a verified release locally, optionally applying reviewed publisher titles."""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

from paperdata.snapshot import Store
from paperdata.verify import verify

from .abstracts import title_key
from .acquire.acm_metadata import from_metadata
from .compile import build_release
from .records import DECISIONS


def reviewed_title(row: dict, work: dict) -> dict:
    """Allow typesetting corrections only. A change of identity requires a full admission."""
    review = DECISIONS.get(row["id"], {})
    evidence = row["evidence"]
    doi = row["doi"]
    slug, year = evidence["source"].split("/")
    if (
        not doi
        or not doi.startswith("10.1145/")
        or work.get("type") != "proceedings-article"
        or work.get("publisher") != "ACM"
        or work.get("DOI") != doi
        or work["published"]["date-parts"][0][0] != row["year"]
        or len(work["title"]) != 1
        or work.get("subtitle")
        or row["status"] != "published"
        or evidence["notice"]
        or evidence["effective_on"]
        or review.get("archived_title") != row["title"]
        or review.get("notice") != "https://api.crossref.org/works/" + doi
        or not review.get("basis")
        or not review.get("corroboration")
        or date.fromisoformat(review["effective_on"]) < date.fromisoformat(evidence["observed_on"])
    ):
        raise ValueError(f"{row['id']}: expected an independently reviewed ACM title correction")
    printed = from_metadata(work, slug, int(year), row["track"])
    title = printed["title"]
    if (
        printed["id"] != row["id"]
        or printed["authors"] != row["authors"]
        or title != review["title"]
        or title == row["title"]
        or title_key(title) != title_key(row["title"])
    ):
        raise ValueError(f"{row['id']}: conflicting publisher title or byline")
    return {
        **row,
        "title": title,
        "evidence": {**evidence, "notice": review["notice"], "effective_on": review["effective_on"]},
    }


def apply_reviews(rows: list[dict], deposits: list[Path]) -> None:
    pending = {}
    for path in deposits:
        work = json.loads(path.read_bytes())["message"]
        doi = work["DOI"]
        if doi in pending:
            raise ValueError("duplicate title deposit")
        pending[doi] = work
    changes = {}
    for i, row in enumerate(rows):
        doi = row["doi"]
        if doi in pending:
            changes[i] = reviewed_title(row, pending[doi])
    if len(changes) != len(pending):
        raise ValueError("each deposit needs a matching publication")
    for index, correction in changes.items():
        rows[index] = correction


def rebuild(
    root: Path,
    pin: str,
    destination: Path,
    *,
    deposits: list[Path] | None = None,
    release: str | None = None,
) -> dict:
    verify(root, pin)
    store = Store(root, pin)
    if bool(deposits) != bool(release) or (
        deposits and (store.manifest["synthetic"] or release == store.manifest["release"])
    ):
        raise ValueError("title reviews require a real publication and a new release name")
    rows = list(store.records())
    if deposits:
        apply_reviews(rows, deposits)
    result = build_release(
        destination,
        rows,
        store.manifest["editions"],
        release or store.manifest["release"],
        example=store.manifest["synthetic"],
    )
    if not deposits and result["snapshot"] != pin:
        raise ValueError(
            "different release bytes. Use the exact contracts, compiler and toolchain for this pin."
        )
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--snapshot", required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--title-deposit", action="append", type=Path)
    parser.add_argument("--release", help="new version for reviewed title corrections only")
    args = parser.parse_args()
    print(
        json.dumps(
            rebuild(
                args.root, args.snapshot, args.output, deposits=args.title_deposit, release=args.release
            )
        )
    )
