"""Verify public model evaluations and import them only into a fresh simulator."""
import hashlib
import json
import subprocess
import sys
import time
import uuid
from pathlib import Path

from confpapers import Catalog
from paperdata.snapshot import Store


def editions(db: Catalog, sample: dict, result: Path, directory: Path):
    raw = (result / "paper.json").read_bytes()
    report = json.loads(raw)
    paper = sample["paper"]
    expected = sample["sha256"]
    pages = sample["pages"]
    total = sample["source_pages"]
    if (report["status"] != "succeeded" or report["source_sha256"] != expected
            or report["pages"] != pages or report["source_pages"] != total):
        raise ValueError(f"Expected the public {paper} evaluation for {pages}")
    card = db.get(paper)
    if card["pdf_url"] != sample["url"].rstrip("/") + ".pdf":
        raise ValueError("Unrecognized publisher URL")
    original = subprocess.check_output([
        "curl", "--disable", "--globoff", "--fail", "--silent", "--show-error", "--location",
        "--retry", "3", "--max-time", "90", "--max-filesize", str(sample["source_bytes"]),
        "--proto", "=https", "--proto-redir", "=https", card["pdf_url"],
    ])
    if len(original) != sample["source_bytes"] or hashlib.sha256(original).hexdigest() != expected:
        raise ValueError("Publisher source no longer matches this translation")
    # Public runs have no account. Group the two local editions by the
    # verified report, without inventing an account or a remote task.
    key = str(uuid.UUID(bytes=hashlib.sha256(raw).digest()[:16], version=4))
    scope = {} if pages == "all" else pages
    selected = list(range(scope.get("first", 1), scope.get("last", total) + 1))
    # Only the portable evidence goes on the simulator, never the model
    # transcript, terminology strings, credentials or the service job.
    quality = report["quality"]
    mapping = [{"output_page": i, "source_page": n} for i, n in enumerate(selected, 1)]
    if (quality["semantic_review"] != "not_performed" or quality["page_mapping"] != mapping
            or quality["coverage"]["source_pages"] != len(selected)
            or quality["coverage"]["checked_pages"] != len(selected)):
        raise ValueError(f"Incomplete page review for {paper}")
    review = {k: quality[k] for k in ("level", "coverage", "semantic_review", "page_mapping")}
    review["reasons"] = []
    for issue in quality["reasons"]:
        outputs = issue.get("output_pages", [])
        source_pages = issue.get("source_pages") or [
            row["source_page"] for row in mapping if row["output_page"] in outputs
        ]
        if outputs and outputs != [
            row["output_page"] for row in mapping if row["source_page"] in source_pages
        ]:
            raise ValueError(f"Conflicting review page numbers for {paper}")
        review["reasons"].append({"source_pages": source_pages} | {k: issue[k] for k in (
            "code", "terminology_term_count", "unverified_block_count",
            "unverified_source_char_share",
        ) if k in issue})
    for kind in ("original", "monolingual", "bilingual"):
        origin = dict(title=card["title"], paper=paper, kind=kind)
        if kind == "original":
            data, count = original, total
        else:
            info = report["files"][kind]
            data = (result / f"paper-{kind}.pdf").read_bytes()
            if (len(data) != info["bytes"] or hashlib.sha256(data).hexdigest() != info["sha256"]
                    or [row["source"] for row in info["pages"]] != selected):
                raise ValueError(f"Unverified {kind} edition")
            origin.update(hash=expected, task=key, review=review, **scope)
            count = len(selected)
        digest = hashlib.sha256(data).hexdigest()
        (directory / f"{digest}.pdf").write_bytes(data)
        yield dict(origin=origin, digest=digest, bytes=len(data), pages=count,
                   added=time.time() - 978307200, page=1, visited=0)
    print(f"Verified {paper}, original and both translations from {report['model']}.")


def prepare(results: Path, container: Path):
    directory = container / "Library/Application Support/Library/PDF/device"
    directory.mkdir(parents=True, exist_ok=False)
    samples = json.loads(Path("../tests/translation-papers.json").read_bytes())
    pin = json.loads(Path("../paperdata/pin.json").read_bytes())
    files = []
    reviews = {}
    with Catalog(Store(Path("../paperdata/release"), pin["snapshot"])) as db:
        for name, label in (("range", "Partial"), ("statistics", "Full")):
            copies = list(editions(db, samples[name], results / name, directory))
            files.extend(copies)
            reviews[label] = copies[1]["origin"]["review"]
    (results / "reviews.json").write_text(json.dumps(reviews))
    (directory / "index.json").write_text(json.dumps(files, ensure_ascii=False))


if __name__ == "__main__":
    prepare(*map(Path, sys.argv[1:]))
