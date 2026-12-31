"""Reproduce the notices shipped with the shared library from locked sources."""

import argparse
import json
import subprocess
import tomllib
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def notices() -> str:
    metadata = json.loads(
        subprocess.check_output(
            ["cargo", "metadata", "--all-features", "--locked", "--format-version", "1"],
            cwd=ROOT / "core",
        )
    )
    groups: dict[str, list[str]] = defaultdict(list)

    def include(name: str, legal: str):
        text = "\n".join(line.rstrip() for line in legal.strip().splitlines())
        groups[text].append(name)

    license_text = (ROOT / "LICENSE").read_text()
    include("AI Conference Papers", license_text)
    rust = tomllib.loads((ROOT / "rust-toolchain.toml").read_text())["toolchain"]["channel"]
    include(
        "Rust standard library " + rust,
        license_text.partition("---")[0].replace("2026 Violet2726", "The Rust Project Contributors"),
    )
    for item in sorted(metadata["packages"], key=lambda p: p["id"]):
        if item["source"] is None:
            continue
        source = Path(item["manifest_path"]).parent
        name = f"{item['name']} {item['version']}"
        licenses = sorted(source.glob("LICENSE-MIT*")) or sorted(source.glob("LICENSE*"))
        license_file = licenses[0]
        if license_file.name not in {"LICENSE", "LICENSE.md"} and "MIT" not in item["license"]:
            raise ValueError(f"Review the license for {name}")
        include(name, license_file.read_text(encoding="utf-8"))
        if "AND Unicode" in item["license"]:
            include(
                name + " and Unicode data", (source / "LICENSE-UNICODE").read_text(encoding="utf-8")
            )
    return "\n\n".join(f"{', '.join(packages)}\n\n{text}" for text, packages in groups.items()) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    path = ROOT / "core" / "NOTICES.txt"
    if parser.parse_args().check:
        if path.read_text(encoding="utf-8") != notices():
            raise SystemExit("Run python core/notices.py after reviewing the dependency changes.")
    else:
        path.write_text(notices(), encoding="utf-8")
