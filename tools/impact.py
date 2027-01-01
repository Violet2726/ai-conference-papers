"""Plan independent builds from a complete Git diff, including both sides of moves."""

import os
import re
import subprocess
from pathlib import Path

# First match wins. The outputs are consumers, not folders to build recursively.
ALL = "rust python wheels data web accounts interop translation pdf swift iphone".split()
RULES = [
    ((".github/workflows/ios.",), "iphone"),
    ((".github/workflows/python.",), "wheels data"),
    ((".github/workflows/web.",), "web interop"),
    ((".github/workflows/translation.",), "translation"),
    ((".github/workflows/system.",), "pdf"),
    ((".github/", "tools/impact.py", "tests/test_impact.py"), " ".join(ALL)),
    (("ios/Tests/Interop/", "ios/Scripts/test-web."), "interop"),
    (("ios/Tests/", "ios/Scripts/oracle.", "ios/Scripts/sample.", "ios/Scripts/test-core."), "swift"),
    (("ios/Sources/", "ios/Scripts/build-core."), "iphone interop"),
    (("ios/README", "ios/INSTALL"), ""),
    (("ios/",), "iphone"),
    (("core/tests/", "core/notices."), "rust"),
    (("LICENSE", "core/NOTICES.txt"), "rust wheels web iphone"),
    (("core/build-wasm.",), "rust web interop"),
    (("core/", "rust-toolchain.toml"), "rust wheels data web interop iphone"),
    (("paperdata/pipeline/", "paperdata/schema/", "paperdata/sources/"), "data"),
    # Existing installations select a new publication without recompiling the app.
    (("paperdata/release/", "paperdata/pin.json"), "data web interop pdf swift"),
    (("paperdata/reader/", "paperdata/publish."), "web interop"),
    (("paperdata/",), "wheels data interop"),
    (("confpapers/", "pyproject.toml", "uv.lock", "README.en.md"), "wheels interop"),
    (("contracts/catalog/",), "data web interop swift"),
    (("tools/handoff.",), "python web swift"),
    (("tools/accept_wheel.",), "wheels"),
    (("tools/assess.", "tools/oracle."), "data"),
    (("tests/translation-papers.json",), "translation pdf interop iphone"),
    (("tools/", "tests/"), "python"),
    (("cloud/README",), ""),
    (("cloud/tests/",), "accounts"),
    (
        ("cloud/tools/image.", "cloud/tools/identity.", "cloud/runtime.", "cloud/sandbox."),
        "interop pdf",
    ),
    (("cloud/", "api/"), "interop"),
    (("translation/src/", "translation/uv.lock", "translation/pyproject."), "translation pdf accounts"),
    (("translation/tests/layout/", "translation/scripts/"), "translation pdf"),
    (("translation/README", "translation/docs/"), ""),
    (("translation/",), "translation"),
    (("web/tests/account.",), "accounts"),
    (("web/tests/translation.",), "pdf"),
    (("web/tests/",), "web"),
    (("web/src/translation/", "web/package.json"), "web interop pdf"),
    (("web/README", "web/docs/images/", "web/docs/design-system.md"), ""),
    (("web/",), "web interop"),
    (
        ("contracts/", "package", "tsconfig.", ".prettierrc", "vercel.", ".vercelignore"),
        "web interop pdf",
    ),
    (("docs/data-disclaimer.md",), "web"),
    ((".gitignore", "docs/", "README.md", "CITATION.", "CHANGELOG."), ""),
]


def plan(paths: list[str], *, live: bool = False, reader: bool = False) -> set[str]:
    selected: set[str] = set()
    if live:
        selected.add("pdf")
    if reader:
        selected.add("iphone")
    for name in paths:
        for prefixes, jobs in RULES:
            if name.startswith(prefixes):
                selected.update(jobs.split())
                break
        else:
            selected.update(ALL)
    if selected.intersection({"data", "wheels"}):
        selected.add("python")
    if "interop" in selected:
        selected.add("accounts")
    if selected.intersection({"rust", "web", "accounts", "pdf", "data"}):
        selected.add("wasm")
    return selected


def changes(base: str) -> list[str]:
    if not base or not base.strip("0"):
        return ["<full>"]
    if not re.fullmatch("[a-f0-9]{40}", base):
        raise ValueError("Expected a commit ID")
    raw = subprocess.check_output(["git", "diff", "--name-only", "-z", "--no-renames", base, "HEAD"])
    return [os.fsdecode(name) for name in raw.split(b"\0") if name]


if __name__ == "__main__":
    paths = changes(os.getenv("BASE", ""))
    jobs = plan(
        paths, live=os.getenv("LIVE_PAPERS") == "true", reader=os.getenv("READER_PAPERS") == "true"
    )
    print("Changed paths:", len(paths), "Consumers:", " ".join(sorted(jobs)))
    if out := os.getenv("GITHUB_OUTPUT"):
        with Path(out).open("a") as f:
            for job in [*ALL, "wasm"]:
                print(f"{job}={str(job in jobs).lower()}", file=f)
