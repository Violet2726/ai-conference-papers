"""Materialize the public schemas and fail on contract drift in CI."""

import argparse
import gzip
import json
from pathlib import Path

from confpapers.schema import (
    ERROR,
    MANIFEST,
    PAPER,
    QUERY,
    REQUESTS,
    REVIEW,
    SCHEMA,
    command,
)
from paperdata.pipeline.dataset import REPO_DIR, catalog_definitions


def check_embedded(bundle: Path) -> None:
    with gzip.open(bundle) as src:
        embedded = json.load(src)
    expected = catalog_definitions()
    drift = [
        name
        for name in sorted(embedded.keys() | expected.keys())
        if name not in embedded or name not in expected or embedded[name] != expected[name]
    ]
    if drift:
        raise SystemExit(
            "Pinned catalog differs from contracts/catalog: "
            + ", ".join(drift)
            + ". Rebuild and verify a new release before distributing the wheel."
        )


def build(check=False):
    definitions = {
        "paper": PAPER,
        "review": REVIEW,
        "error": ERROR,
        "query": QUERY,
        "manifest": MANIFEST,
    }
    outputs = {name + ".schema.json": {"$schema": SCHEMA, **spec} for name, spec in definitions.items()}
    outputs["commands.json"] = {name: command(name) for name in REQUESTS}
    for name, spec in outputs.items():
        file = REPO_DIR / "contracts" / "catalog" / name
        raw = (
            json.dumps(
                spec, ensure_ascii=False, sort_keys=True, indent=2 if name != "commands.json" else None
            )
            + "\n"
        ).encode()
        if check:
            if file.read_bytes() != raw:
                raise SystemExit(f"outdated contract {name}")
        else:
            file.write_bytes(raw)
    if check:
        check_embedded(REPO_DIR / "paperdata/release/contracts/definitions.json.gz")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--check", action="store_true")
    build(cli.parse_args().check)
