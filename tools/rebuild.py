"""Recompile a verified release without access to upstream documents or any other branch."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from confpapers.snapshot import Store
from confpapers.verify import verify

from .compile import build_release


def rebuild(root: Path, pin: str, destination: Path) -> dict:
    verify(root, pin)
    store = Store(root, pin)
    rows = []
    for entry in store.manifest["files"]:
        if entry["role"] == "catalog":
            rows.extend(store.read(entry, cache=False))
    result = build_release(
        destination,
        rows,
        store.manifest["editions"],
        store.manifest["release"],
        example=store.manifest["synthetic"],
    )
    if result["snapshot"] != pin:
        raise ValueError(
            "different release bytes. Use the exact contracts, compiler and toolchain for this pin."
        )
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--snapshot", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(rebuild(args.root, args.snapshot, args.output)))
