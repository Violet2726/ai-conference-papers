"""Materialize the public schemas and fail on contract drift in CI."""

import argparse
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

REPO_DIR = Path(__file__).resolve().parents[1]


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


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--check", action="store_true")
    build(cli.parse_args().check)
