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
        "curl", "--fail", "--silent", "--show-error", "--location", "--retry", "3", "--max-time", "90",
        "--proto", "=https", "--proto-redir", "=https", card["pdf_url"],
    ])
    if hashlib.sha256(original).hexdigest() != expected:
        raise ValueError("Publisher source no longer matches this translation")
    # Public runs have no account. Group the two local editions by the
    # verified report, without inventing an account or a remote task.
    key = str(uuid.UUID(bytes=hashlib.sha256(raw).digest()[:16], version=4))
    scope = {} if pages == "all" else pages
    selected = list(range(scope.get("first", 1), scope.get("last", total) + 1))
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
            origin.update(hash=expected, task=key, **scope)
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
    with Catalog(Store(Path("../paperdata/release"), pin["snapshot"])) as db:
        for name in ("range", "statistics"):
            files.extend(editions(db, samples[name], results / name, directory))
    (directory / "index.json").write_text(json.dumps(files, ensure_ascii=False))


if __name__ == "__main__":
    prepare(*map(Path, sys.argv[1:]))
