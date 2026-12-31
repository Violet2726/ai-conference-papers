"""Import a public Services range evaluation into a fresh simulator, never the app bundle."""
import hashlib
import json
import subprocess
import sys
import time
import uuid
from pathlib import Path

from confpapers import Catalog
from paperdata.snapshot import Store


def prepare(result: Path, container: Path):
    report = json.loads((result / "paper.json").read_bytes())
    paper = "acl-2025-long.502"
    expected = "db94931982d58ca9ab25842bf03a4a710fe4b555bd4c24ac2dfbf9b86ca78dbc"
    if (report["status"] != "succeeded" or report["source_sha256"] != expected
            or report["pages"] != {"first": 4, "last": 7} or report["source_pages"] != 16):
        raise ValueError("Expected the public Uni-Retrieval evaluation for pages 4–7")
    with Catalog(Store(Path("../paperdata/release"), json.loads(Path("../paperdata/pin.json").read_bytes())["snapshot"])) as db:
        card = db.get(paper)
    if card["pdf_url"] != "https://aclanthology.org/2025.acl-long.502.pdf":
        raise ValueError("Unrecognized publisher URL")
    original = subprocess.check_output([
        "curl", "--fail", "--silent", "--show-error", "--location", "--retry", "3", "--max-time", "90",
        "--proto", "=https", "--proto-redir", "=https", card["pdf_url"],
    ])
    if hashlib.sha256(original).hexdigest() != expected:
        raise ValueError("Publisher source no longer matches this translation")

    directory = container / "Library/Application Support/Library/PDF/device"
    directory.mkdir(parents=True, exist_ok=False)
    # The anonymous evaluation has no account or cloud job. Group the two
    # local files by this exact report without synthesizing a server record.
    key = str(uuid.UUID(bytes=hashlib.sha256((result / "paper.json").read_bytes()).digest()[:16], version=4))
    origin = dict(title=card["title"], paper=paper)
    files = []
    for kind in ("original", "monolingual", "bilingual"):
        start = dict(origin, kind=kind)
        if kind == "original":
            data, pages = original, 16
        else:
            info = report["files"][kind]
            data = (result / f"paper-{kind}.pdf").read_bytes()
            if (len(data) != info["bytes"] or hashlib.sha256(data).hexdigest() != info["sha256"]
                    or [row["source"] for row in info["pages"]] != [4, 5, 6, 7]):
                raise ValueError(f"Unverified {kind} edition")
            start.update(hash=expected, task=key, first=4, last=7)
            pages = 4
        digest = hashlib.sha256(data).hexdigest()
        (directory / f"{digest}.pdf").write_bytes(data)
        files.append(dict(origin=start, digest=digest, bytes=len(data), pages=pages,
                          added=time.time() - 978307200, page=1, visited=0))
    (directory / "index.json").write_text(json.dumps(files, ensure_ascii=False))
    print(f"Verified {paper}, source and both partial editions from {report['model']}.")


if __name__ == "__main__":
    prepare(*map(Path, sys.argv[1:]))
