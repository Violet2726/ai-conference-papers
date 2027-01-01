"""Prepare the pinned SwiftMath sources, one unmodified font and their notices.

The SDK, catalog and Linux Swift tests have no Apple rendering dependency.
Both the Apple app and the rendering study use this same package.
"""

import hashlib
import io
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "https://github.com/mgriebling/SwiftMath"
REVISION = "c4e9bd8c572266dfde749673e0119548ff25face"
PACKAGE = ROOT / ".builds/SwiftMath"
RESOURCES = Path("Sources/SwiftMath/mathFonts.bundle")
FONT = "latinmodern-math.otf"
METRICS = "latinmodern-math.plist"
DIGEST = "6075562b771f8b82f0c179e363389684f2dd09de30038269e2628e504bd7be0f"
CREDITS = """SwiftMath
{repository}/tree/{revision}
Unmodified Swift sources. Only Latin Modern Math is packaged for this viewer.

Latin Modern Math 1.959
Copyright 2012–2014 for the Latin Modern math extensions by B. Jackowski,
P. Strzelczyk and P. Pianowski on behalf of TeX Users Groups.
Maintained by Bogusław Jackowski, Piotr Strzelczyk and Piotr Pianowski.
https://www.gust.org.pl/projects/e-foundry/lm-math
Distributed unchanged under the GUST Font License (included below).
https://www.latex-project.org/lppl/lppl-1-3c.txt
"""


def notices(package=PACKAGE):
    return b"\n\n".join(
        [
            (ROOT.parent / "core/NOTICES.txt").read_bytes(),
            CREDITS.format(repository=REPOSITORY, revision=REVISION).encode(),
            (package / "LICENSE").read_bytes(),
            (package / RESOURCES / "LICENSE").read_bytes(),
            (package / RESOURCES / "GUST-FONT-LICENSE.txt").read_bytes(),
        ]
    )


def prepare(target):
    target.parent.mkdir(parents=True, exist_ok=True)
    cache = target.parent / "swiftmath-source.git"
    if not cache.exists():
        subprocess.run(["git", "init", "--bare", "-q", cache], check=True)
    git = ["git", "-C", cache]
    if subprocess.run(
        [*git, "cat-file", "-e", REVISION + "^{commit}"], stderr=subprocess.DEVNULL
    ).returncode:
        subprocess.run(
            [*git, "fetch", "-q", "--no-tags", "--depth=1", REPOSITORY + ".git", REVISION], check=True
        )
    source = subprocess.check_output(
        [*git, "archive", REVISION, "Package.swift", "LICENSE", "Sources", "Tests"]
    )
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        with tarfile.open(fileobj=io.BytesIO(source)) as archive:
            keep = {FONT, METRICS, "GUST-FONT-LICENSE.txt", "LICENSE"}
            for member in archive:
                path = Path(member.name)
                if member.isfile() and (RESOURCES not in path.parents or path.name in keep):
                    archive.extract(member, folder, filter="data")
        staged = Path(folder)
        if hashlib.sha256((staged / RESOURCES / FONT).read_bytes()).hexdigest() != DIGEST:
            raise ValueError("unexpected Latin Modern Math font")
        stamp = ".papers-managed"
        (staged / stamp).write_text(REVISION)
        if target.exists():
            if not (target / stamp).is_file() or target.is_symlink():
                raise ValueError(f"unmanaged package at {target}")
            shutil.rmtree(target)
        staged.rename(target)
    print(f"SwiftMath {REVISION}, Latin Modern Math {DIGEST}")


if __name__ == "__main__":
    if len(sys.argv) == 2:
        prepare(Path(sys.argv[1]))
    else:
        prepare(PACKAGE)
        (ROOT / "App/NOTICES.txt").write_bytes(notices())
