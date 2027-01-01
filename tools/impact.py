"""Plan independent builds from a complete Git diff, including both sides of moves."""

import argparse
import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

# First match wins. The outputs are consumers, not folders to build recursively.
ALL = "rust python wheels data web accounts interop translation pdf swift iphone".split()
CORE_CONSUMERS = "rust wheels data web interop iphone pdf"
RULES = [
    ((".github/workflows/ios.",), "iphone"),
    ((".github/workflows/python.",), "wheels data"),
    ((".github/workflows/web.",), "web interop"),
    ((".github/workflows/translation.",), "translation"),
    ((".github/workflows/system.",), "pdf"),
    ((".github/", "tools/impact.py", "tests/test_impact.py"), " ".join(ALL)),
    (("ios/Scripts/verify_captures.", "ios/Scripts/acceptance."), "python iphone"),
    (("ios/App/CatalogSeed.json",), "iphone interop"),
    (("ios/App/FormulaLayout.", "ios/Scripts/math_package."), "iphone math"),
    (("ios/Tests/Interop/", "ios/Scripts/test-web."), "interop"),
    (("ios/Tests/", "ios/Scripts/oracle.", "ios/Scripts/sample.", "ios/Scripts/test-core."), "swift"),
    (("ios/Sources/", "ios/Scripts/build-core."), "iphone interop"),
    (("ios/README", "ios/INSTALL"), ""),
    (("ios/",), "iphone"),
    (("core/tests/", "core/notices."), "rust"),
    (("core/src/math.", "core/src/math/"), CORE_CONSUMERS + " math"),
    (("LICENSE", "core/NOTICES.txt"), "rust wheels web iphone"),
    (("core/build-wasm.",), "rust web interop pdf"),
    (("core/", "rust-toolchain.toml"), CORE_CONSUMERS),
    (("paperdata/pipeline/compile.",), "data web swift"),
    (("paperdata/pipeline/", "paperdata/schema/", "paperdata/sources/"), "data"),
    # Existing installations select a new publication without recompiling the app.
    (("paperdata/release/", "paperdata/pin.json"), "data web interop pdf swift"),
    (("paperdata/publish.",), "data web interop pdf"),
    (("paperdata/reader/",), "web interop pdf"),
    (("paperdata/",), "wheels data web interop swift"),
    (("confpapers/", "pyproject.toml", "uv.lock"), "wheels web swift interop"),
    (("README.en.md",), "wheels"),
    (("contracts/catalog/",), "data web interop swift"),
    (("tools/handoff.",), "python web swift"),
    (("tools/accept_wheel.",), "wheels"),
    (("tools/assess.", "tools/oracle.", "tests/relevance.json"), "data"),
    (("tests/translation-papers.json",), "python translation pdf interop iphone"),
    (("translation/tests/fixtures/holdout.json",), "python translation pdf"),
    (
        ("tests/translation-receipts.json", "translation/tests/fixtures/reference_papers.json"),
        "translation pdf interop",
    ),
    (("tools/math/catalog.",), "math interop pdf"),
    (("tools/math/",), "math"),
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
    (("web/src/data/math.", "web/src/data/local."), "web interop math pdf"),
    (("web/playwright.", "web/tools/serve.", "web/vite.config."), "web interop pdf"),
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
    if selected.intersection({"rust", "web", "accounts", "pdf", "data", "math"}):
        selected.add("wasm")
    return selected


def changes(base: str) -> list[str]:
    if not base or not base.strip("0"):
        return ["<full>"]
    if not re.fullmatch("[a-f0-9]{40}", base):
        raise ValueError("Expected a commit ID")
    raw = subprocess.check_output(["git", "diff", "--name-only", "-z", "--no-renames", base, "HEAD"])
    return [os.fsdecode(name) for name in raw.split(b"\0") if name]


# Scope checks out just this script and the public sample manifest.
_PANEL = Path(__file__).resolve().parents[1] / "translation/tests/fixtures/holdout.json"
_HOLDOUT = json.loads(_PANEL.read_bytes())
if (
    not isinstance(_HOLDOUT, dict)
    or not _HOLDOUT
    or any(
        not re.fullmatch(r"[a-z][a-z0-9_-]*", name)
        or name in {"article", "range", "statistics", "holdout"}
        for name in _HOLDOUT
    )
):
    raise ValueError("Expected distinct public paper names in holdout.json")
_SAMPLES = {
    "page-range": "range",
    "statistics": "statistics",
    "holdout": "holdout",
    **{f"holdout {name}": name for name in _HOLDOUT},
}


@dataclass(frozen=True)
class Acceptance:
    suite: str = "changed"
    reader: str = ""
    paper: str = ""
    model: str = ""

    def __post_init__(self):
        if self.suite not in {"changed", "full", "reader", "model", "math"}:
            raise ValueError("Unknown acceptance suite")
        if self.reader or self.suite in {"full", "reader"}:
            if not re.fullmatch(r"[1-9][0-9]{0,18} [1-9][0-9]{0,18}", self.reader):
                raise ValueError("Provide range and full translation run IDs separated by a space")
            if len(set(self.reader.split())) != 2:
                raise ValueError("Two different translation runs are required")
        if self.paper or self.model or self.suite in {"full", "model"}:
            if self.paper != "article" and self.paper not in _SAMPLES.values():
                raise ValueError("Choose one public evaluation set")
            if self.model not in {"qwen3", "qwen35", "gemma4"}:
                raise ValueError("Choose one evaluation model")

    def jobs(self, paths: list[str]) -> set[str]:
        if self.suite == "math":
            return {"math", "wasm"}
        if self.suite == "full":
            paths = ["<full>", *paths]
        elif self.suite != "changed":
            paths = []
        return plan(paths, live=bool(self.model), reader=bool(self.reader))


def acceptance(event: str, payload: dict) -> Acceptance:
    if event not in {"push", "workflow_dispatch"}:
        return Acceptance()
    if payload.get("ref") != "refs/heads/dev/monorepo":
        raise ValueError("Run acceptance on dev/monorepo only")
    if event == "workflow_dispatch":
        inputs = payload["inputs"]
        suite = inputs["suite"]
        if suite == "math":
            return Acceptance(suite)
        if suite not in {"reader", "model", "full"}:
            raise ValueError("Select full, reader, model or math")
        return Acceptance(
            suite,
            inputs.get("reader_runs", "") if suite != "model" else "",
            inputs.get("paper", "") if suite != "reader" else "",
            inputs.get("model", "") if suite != "reader" else "",
        )

    message = (payload.get("head_commit") or {}).get("message", "").lower()
    selectors = re.findall(
        r"\[(reader-check|model-check|full-check|page-range|statistics|holdout|gemma4|qwen35)\b",
        message,
    )
    tags = re.findall(r"\[([^\[\]\r\n]+)\]", message)
    if len(selectors) != len(set(selectors)):
        raise ValueError("Do not repeat acceptance selectors")
    for tag in selectors:
        if tag == "holdout" and any(t.startswith("holdout ") and t in _SAMPLES for t in tags):
            continue
        if tag != "reader-check" and tag not in tags:
            raise ValueError(f"Malformed [{tag}] selector")
    reader = ""
    if "reader-check" in selectors:
        reader = next(
            (tag.removeprefix("reader-check ") for tag in tags if tag.startswith("reader-check ")), ""
        )
        if not reader:
            raise ValueError("Expected [reader-check RANGE_RUN STATISTICS_RUN]")
    papers = [_SAMPLES[tag] for tag in tags if tag in _SAMPLES]
    models = [tag for tag in ("gemma4", "qwen35") if tag in tags]
    live = "model-check" in tags
    if len(papers) > 1 or len(models) > 1 or ((papers or models) and not live):
        raise ValueError("Select one set and one model with [model-check]")
    if "full-check" in tags and (not reader or not live):
        raise ValueError(
            "[full-check] requires [reader-check RANGE_RUN STATISTICS_RUN] and [model-check]"
        )
    return Acceptance(
        "full" if "full-check" in tags else "changed",
        reader,
        (papers or ["article"])[0] if live else "",
        (models or ["qwen3"])[0] if live else "",
    )


def preview_push() -> tuple[Acceptance, list[str]]:
    """Use the last commit for selectors, but every outgoing commit for the diff."""

    def git(*args: str) -> str:
        return subprocess.check_output(["git", *args], encoding="utf-8").strip()

    payload = {
        "ref": git("symbolic-ref", "HEAD"),
        "head_commit": {"message": git("log", "-1", "--format=%B")},
    }
    checks = acceptance("push", payload)
    return checks, changes(git("rev-parse", "--verify", "refs/remotes/origin/dev/monorepo^{commit}"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--push",
        action="store_true",
        help="Preview commits since the last fetch of origin/dev/monorepo",
    )
    local = parser.parse_args().push
    if local:
        try:
            checks, paths = preview_push()
        except ValueError as error:
            parser.error(str(error))
    else:
        event = os.getenv("GITHUB_EVENT_NAME", "")
        payload = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes()) if event else {}
        checks = acceptance(event, payload)
        paths = changes(os.getenv("BASE", "")) if checks.suite == "changed" or event == "push" else []
    jobs = checks.jobs(paths)
    print("Changed paths:", len(paths), "Consumers:", " ".join(sorted(jobs)))
    print(
        "Live inference:", " ".join([checks.model, checks.paper]) if checks.model else "not requested"
    )
    print("Reader runs:", checks.reader or "not requested")
    if local:
        return
    if out := os.getenv("GITHUB_OUTPUT"):
        with Path(out).open("a") as f:
            for job in [*ALL, "wasm", "math"]:
                print(f"{job}={str(job in jobs).lower()}", file=f)
            print(f"reader={checks.reader}", file=f)
            print(f"paper={checks.paper}", file=f)
            print(f"model={checks.model}", file=f)
    if summary := os.getenv("GITHUB_STEP_SUMMARY"):
        with Path(summary).open("a") as f:
            print(f"### Acceptance · {checks.suite}", file=f)
            print("Selected consumers —", ", ".join(sorted(jobs)) or "none", file=f)
            print("\nReal inference —", checks.paper or "not requested", checks.model, file=f)
            print("\nReader editions —", checks.reader or "not requested", file=f)
            if "iphone" in jobs and not checks.reader:
                print("\nOriginal PDF only. No translated reader or verified IPA delivery.", file=f)


if __name__ == "__main__":
    main()
