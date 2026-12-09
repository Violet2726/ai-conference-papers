"""Assemble only the static files the browser needs for Vercel."""

from pathlib import Path
from shutil import copy2, copytree, ignore_patterns, rmtree

ROOT = Path(__file__).resolve().parents[1]
RUNTIME_FILES = ("index.html", "LICENSE", "data-version.json")
RUNTIME_DIRS = ("assets", "src", "vendor")


def package_site(root: Path = ROOT) -> Path:
    root = Path(root).resolve()
    output = (root / "dist").resolve()
    if output.parent != root:
        raise ValueError("deployment output must stay in the project root")
    if output.exists():
        if not output.is_dir():
            raise NotADirectoryError(output)
        rmtree(output)
    output.mkdir()

    for name in RUNTIME_FILES:
        source = root / name
        if not source.is_file():
            raise FileNotFoundError(source)
        copy2(source, output / name)
    for name in RUNTIME_DIRS:
        source = root / name
        if not source.is_dir():
            raise FileNotFoundError(source)
        copytree(
            source,
            output / name,
            ignore=ignore_patterns(".*.lock", ".update-*"),
        )
    return output


if __name__ == "__main__":
    destination = package_site()
    files = sum(path.is_file() for path in destination.rglob("*"))
    print(f"Packaged {files} runtime files in {destination.name}/")
