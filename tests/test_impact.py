"""Keep release independence and the joint acceptance edges explicit."""

import json
import re
import subprocess
from pathlib import Path

import pytest

from tools.impact import ALL, Acceptance, acceptance, plan, preview_push


def test_release_can_ship_without_rebuilding_an_installed_client():
    data = plan(["paperdata/pin.json", "paperdata/release/manifest.json"])
    assert {"data", "python", "wasm", "interop", "web", "pdf"} <= data
    assert "swift" in data
    assert plan(["ios/Tests/PapersCoreTests/CatalogTests.swift"]) == {"swift"}
    assert data.isdisjoint({"iphone", "wheels", "translation"})
    assert plan(["paperdata/pipeline/compile.py"]) == {"python", "data", "wasm", "web", "swift"}


def test_changes_follow_implementations_and_consumers():
    assert plan(["ios/App/PapersApp.swift"]) == {"iphone"}
    assert plan(["ios/Scripts/acceptance.sh"]) == {"python", "iphone"}
    assert plan(["ios/App/CatalogSeed.json"]) == {"iphone", "interop", "accounts", "wasm"}
    assert plan(["documents/new-interface"]) == {*ALL, "wasm"}
    assert plan(["README.md"]) == set()
    assert plan([], live=True) == {"pdf", "wasm"}
    assert plan([], reader=True) == {"iphone"}
    assert {"translation", "pdf", "interop", "iphone"} <= plan(["tests/translation-papers.json"])
    assert {"web", "accounts", "interop", "pdf"} <= plan(["contracts/position.ts"])
    assert {"iphone", "web", "interop", "wheels", "python", "data", "rust", "pdf"} <= plan(
        ["core/src/api.rs"]
    )
    assert {"web", "pdf", "accounts", "wasm"} <= plan(["core/build-wasm.sh"])
    assert plan(["translation/src/scisvc/worker.py"]) == {"translation", "accounts", "pdf", "wasm"}
    assert "translation" not in plan(["cloud/db/schema.sql"])
    assert "iphone" not in plan(["web/src/views/Reader.vue"])
    paths = [f"paperdata/release/{i}.gz" for i in range(6000)]
    assert "iphone" in plan(paths + ["ios/App/Reader.swift"])


def test_documentation_and_published_notices_have_different_consumers():
    assert not plan(["web/docs/design-system.md", "cloud/README.md", "translation/docs/operations.md"])
    assert plan(["docs/data-disclaimer.md"]) == {"web", "wasm"}
    assert "web" in plan(["web/docs/third-party-notices.md"])


def test_consumer_workflows_are_not_global_triggers():
    assert plan([".github/workflows/web.yml"]) == {"web", "interop", "accounts", "wasm"}
    assert plan([".github/workflows/translation.yml"]) == {"translation"}
    assert plan([".github/workflows/ios.yml"]) == {"iphone"}
    assert plan(["cloud/tools/image.ts"]) == {"interop", "pdf", "accounts", "wasm"}
    assert plan([".github/workflows/ci.yml"]) == {*ALL, "wasm"}
    assert {"web", "swift", "python"} <= plan(["tools/handoff.py"])


def test_shared_fixtures_and_runner_configuration_reach_all_consumers():
    assert {"python", "translation", "pdf"} <= plan(["translation/tests/fixtures/holdout.json"])
    for path in ("tests/translation-receipts.json", "translation/tests/fixtures/reference_papers.json"):
        assert {"translation", "pdf", "interop", "accounts"} <= plan([path])
    for path in ("confpapers/export.py", "uv.lock", "paperdata/codec.py"):
        assert {"wheels", "swift", "web", "interop"} <= plan([path])
    assert "data" in plan(["tests/relevance.json"])
    assert "data" in plan(["paperdata/publish.ts"])
    assert {"web", "accounts", "pdf"} <= plan(["web/playwright.config.ts"])


BRANCH = "refs/heads/dev/monorepo"


def push(message):
    return acceptance("push", {"ref": BRANCH, "head_commit": {"message": message}})


def test_push_preview_checks_the_tip_and_the_complete_outgoing_diff(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def git(*args):
        subprocess.run(["git", *args], check=True)

    git("init", "-b", "dev/monorepo")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.invalid")
    git("config", "commit.gpgSign", "false")
    Path("README.md").touch()
    git("add", ".")
    git("commit", "-m", "base")
    git("update-ref", "refs/remotes/origin/dev/monorepo", "HEAD")
    Path("core/src").mkdir(parents=True)
    Path("core/src/api.rs").touch()
    git("add", ".")
    git("commit", "-m", "[full-check] [reader-check 12 34]")
    with pytest.raises(ValueError, match="model-check"):
        preview_push()
    Path("README.md").unlink()
    git("commit", "-am", "readers", "-m", "[reader-check 12 34]")
    Path("core/src/api.rs").unlink()  # Uncommitted changes cannot affect CI.
    checks, paths = preview_push()
    assert checks == Acceptance(reader="12 34")
    assert set(paths) == {"README.md", "core/src/api.rs"}
    assert {"iphone", "web", "pdf", "wheels"} <= checks.jobs(paths)


def test_end_to_end_selection_is_explicit_and_bound_to_the_integration_branch():
    assert push("Regular edit") == Acceptance()
    assert push("[model-check]") == Acceptance(paper="article", model="qwen3")
    assert push("[model-check] [statistics] [gemma4]") == Acceptance(paper="statistics", model="gemma4")
    assert push("[page-range] [model-check] [qwen35]") == Acceptance(paper="range", model="qwen35")
    assert push("[model-check] [gemma4] [holdout]") == Acceptance(paper="holdout", model="gemma4")
    assert push("[reader-check 123 456]").jobs([]) == {"iphone"}
    assert acceptance("pull_request", {"head_commit": {"message": "[model-check]"}}) == Acceptance()
    with pytest.raises(ValueError):
        acceptance("workflow_dispatch", {"ref": "refs/heads/sdk", "inputs": {"suite": "full"}})


def test_public_samples_are_individually_selectable_from_both_workflow_entries():
    root = Path(__file__).resolve().parents[1]
    reader = json.loads((root / "tests/translation-papers.json").read_bytes())
    panel = json.loads((root / "translation/tests/fixtures/holdout.json").read_bytes())
    workflow = (root / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    form = workflow.split("\n      paper:", 1)[1].split("\n      model:", 1)[0]
    options = re.search(r"options:\s*\[([^\]]+)\]", form)
    assert options
    assert set(re.split(r",\s*", options[1])) == {*reader, *panel, "holdout"}
    for name in panel:
        inputs = dict(suite="model", paper=name, model="gemma4")
        manual = acceptance("workflow_dispatch", {"ref": BRANCH, "inputs": inputs})
        assert manual.jobs([]) == {"pdf", "wasm"}
        selected = push(f"[model-check] [holdout {name}] [gemma4]")
        assert selected == Acceptance(paper=name, model="gemma4")
        assert (selected.paper, selected.model) == (manual.paper, manual.model)


@pytest.mark.parametrize(
    "message",
    [
        "[reader-check 123]",
        "[reader-check 123 123]",
        "[reader-check 123 456] [reader-check 123 456]",
        "[reader-check 123 456\nmodel=qwen3]",
        "[reader-check 123 456",
        "[full-check]",
        "[full-check] [model-check]",
        "[full-check] [reader-check 123 456]",
        "[model-check] [page-range] [statistics]",
        "[model-check] [holdout] [statistics]",
        "[holdout]",
        "[model-check] [holdout unexpected]",
        "[model-check] [holdout lasso",
        "[model-check] [holdout lasso indic]",
        "[model-check] [holdout lasso] [holdout]",
        "[model-check] [holdout lasso] [statistics]",
        "[model-check] [holdout range]",
        "[holdout segmented]",
        "[model-check] [gemma4] [qwen35]",
        "[model-check invalid]",
        "[qwen35]",
    ],
)
def test_invalid_acceptance_cannot_fall_back_to_a_smaller_suite(message):
    with pytest.raises(ValueError):
        push(message)


def test_manual_runs_do_not_depend_on_a_previous_commit_message():
    def dispatch(suite, runs=""):
        return acceptance(
            "workflow_dispatch",
            {
                "ref": BRANCH,
                "head_commit": {"message": "[statistics] [model-check]"},
                "inputs": {"suite": suite, "reader_runs": runs, "paper": "article", "model": "gemma4"},
            },
        )

    assert dispatch("reader", "123 456").jobs(["core/src/lib.rs"]) == {"iphone"}
    assert dispatch("model").jobs(["ios/App/Reader.swift"]) == {"pdf", "wasm"}
    assert dispatch("math").jobs([]) == plan(["tools/math/main.swift"]) == {"math", "wasm"}
    assert plan(["tools/math/catalog.ts"]) == {"math", "interop", "accounts", "wasm", "pdf"}
    for path in ("paperdata/publish.ts", "paperdata/reader/core.ts", "paperdata/reader/snapshot.ts"):
        assert "pdf" in plan([path])
    for path in ("ios/App/FormulaLayout.swift", "ios/Scripts/math_package.py"):
        assert plan([path]) == {"iphone", "math", "wasm"}
    assert plan(["core/src/math.rs"]) == plan(["core/src/api.rs"]) | {"math"}
    assert plan(["core/src/math/prose.rs"]) == plan(["core/src/math.rs"])
    assert plan(["web/src/data/math.ts"]) == plan(["web/src/data/client.ts"]) | {"math", "pdf"}
    assert plan(["web/src/data/local.ts"]) == plan(["web/src/data/math.ts"])
    full = dispatch("full", "123 456")
    assert full == push("[full-check] [reader-check 123 456] [model-check] [gemma4]")
    assert full.jobs([]) == {*ALL, "wasm"}
    assert full.jobs(["tools/math/study.ts"]) == {*ALL, "wasm", "math"}
    with pytest.raises(ValueError):
        dispatch("full")
