"""Materialize portable, deterministic archives after validating every referenced block."""

from __future__ import annotations

import argparse
import tempfile
import zipfile
from pathlib import Path

from confpapers.codec import digest
from confpapers.verify import verify


def pack(root: Path, output: Path) -> dict:
    snapshot = digest((root / "manifest.json").read_bytes())
    receipt = verify(root, snapshot)
    if output.exists():
        raise FileExistsError(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        archive = Path(temp) / "data.zip"
        with zipfile.ZipFile(archive, "x") as z:
            for file in sorted(root.rglob("*")):
                if file.is_file():
                    info = zipfile.ZipInfo(file.relative_to(root).as_posix(), (1980, 1, 1, 0, 0, 0))
                    info.create_system = 3
                    info.external_attr = 0o100644 << 16
                    z.writestr(info, file.read_bytes(), compress_type=zipfile.ZIP_STORED)
        receipt["archive_sha256"] = digest(archive.read_bytes())
        archive.rename(output)
    return receipt


if __name__ == "__main__":
    import json

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    print(json.dumps(pack(args.root, args.output)))
