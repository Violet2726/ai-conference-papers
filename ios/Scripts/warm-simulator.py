"""Warm immutable objects on a fresh simulator, without installing a receipt.

The UI still plans, fetches missing objects over HTTPS, verifies the complete
release and commits the selection. Nothing from this directory enters the IPA.
"""
import gzip
import hashlib
import json
import sys
from pathlib import Path

root = Path(sys.argv[1]) / "Library/Application Support/Catalog/blocks"
root.mkdir(parents=True, exist_ok=False)
release = Path("../paperdata/release")
manifest = json.loads((release / "manifest.json").read_bytes())
count = 0
for directory in manifest["files"]:
    if directory["role"] not in {"postings", "identifiers", "details"}:
        continue
    raw = (release / directory["path"]).read_bytes()
    if hashlib.sha256(raw).hexdigest() != directory["sha256"]:
        raise ValueError(directory["path"])
    for item in json.loads(gzip.decompress(raw)):
        data = (release / item["path"]).read_bytes()
        if hashlib.sha256(data).hexdigest() != item["sha256"]:
            raise ValueError(item["path"])
        (root / item["sha256"]).write_bytes(data)
        count += 1
print(f"Seeded {count} validated search and paper blocks in the simulator. No roots or selection.")
