"""Keep release independence and the joint acceptance edges explicit."""

import json

import pytest

from ios.Scripts.verify_captures import REQUIRED, TRANSLATED, verify
from tools.impact import ALL, Acceptance, acceptance, plan


def test_release_can_ship_without_rebuilding_an_installed_client():
    data = plan(["paperdata/pin.json", "paperdata/release/manifest.json"])
    assert {"data", "python", "wasm", "interop", "web", "pdf"} <= data
    assert "swift" in data
    assert plan(["ios/Tests/PapersCoreTests/CatalogTests.swift"]) == {"swift"}
    assert data.isdisjoint({"iphone", "wheels", "translation"})
    assert plan(["paperdata/pipeline/compile.py"]) == {"python", "data", "wasm", "web", "swift"}


def test_changes_follow_implementations_and_consumers():
    assert plan(["ios/App/PapersApp.swift"]) == {"iphone"}
    assert plan(["ios/App/CatalogSeed.json"]) == {"iphone", "interop", "accounts", "wasm"}
    assert plan(["documents/new-interface"]) == {*ALL, "wasm"}
    assert plan(["README.md"]) == set()
    assert plan([], live=True) == {"pdf", "wasm"}
    assert plan([], reader=True) == {"iphone"}
    assert {"translation", "pdf", "interop", "iphone"} <= plan(["tests/translation-papers.json"])
    assert {"web", "accounts", "interop", "pdf"} <= plan(["contracts/position.ts"])
    assert {"iphone", "web", "interop", "wheels", "python", "data", "rust"} <= plan(["core/src/api.rs"])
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
    for path in ("confpapers/export.py", "uv.lock", "paperdata/codec.py"):
        assert {"wheels", "swift", "web", "interop"} <= plan([path])
    assert "data" in plan(["tests/relevance.json"])
    assert "data" in plan(["paperdata/publish.ts"])
    assert {"web", "accounts", "pdf"} <= plan(["web/playwright.config.ts"])


BRANCH = "refs/heads/dev/monorepo"


def push(message):
    return acceptance("push", {"ref": BRANCH, "head_commit": {"message": message}})


def test_end_to_end_selection_is_explicit_and_bound_to_the_integration_branch():
    assert push("Regular edit") == Acceptance()
    assert push("[model-check]") == Acceptance(paper="article", model="qwen3")
    assert push("[model-check] [statistics] [gemma4]") == Acceptance(paper="statistics", model="gemma4")
    assert push("[page-range] [model-check] [qwen35]") == Acceptance(paper="range", model="qwen35")
    assert push("[reader-check 123 456]").jobs([]) == {"iphone"}
    assert acceptance("pull_request", {"head_commit": {"message": "[model-check]"}}) == Acceptance()
    with pytest.raises(ValueError):
        acceptance("workflow_dispatch", {"ref": "refs/heads/sdk", "inputs": {"suite": "full"}})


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
    for path in ("ios/App/FormulaLayout.swift", "ios/Scripts/math_package.py"):
        assert plan([path]) == {"iphone", "math", "wasm"}
    assert plan(["core/src/math.rs"]) == plan(["core/src/api.rs"]) | {"math"}
    assert plan(["web/src/data/math.ts"]) == plan(["web/src/data/client.ts"]) | {"math"}
    full = dispatch("full", "123 456")
    assert full == push("[full-check] [reader-check 123 456] [model-check] [gemma4]")
    assert full.jobs([]) == {*ALL, "wasm"}
    assert full.jobs(["tools/math/study.ts"]) == {*ALL, "wasm", "math"}
    with pytest.raises(ValueError):
        dispatch("full")


def test_delivery_requires_real_reader_checkpoints_and_no_skipped_cases(tmp_path):
    required = REQUIRED | TRANSLATED
    summary = dict(
        totalTestCount=len(required),
        passedTests=len(required),
        failedTests=0,
        skippedTests=0,
        expectedFailures=0,
    )
    report = tmp_path / "Summary.json"
    report.write_text(json.dumps(summary))
    manifest = tmp_path / "manifest.json"
    (tmp_path / "Updated.png").write_bytes(b"updated")
    rows = []
    for test, checkpoint in required.items():
        filename = f"{len(rows)}.png"
        (tmp_path / filename).write_bytes(b"test")
        capture = dict(suggestedHumanReadableName=checkpoint + "_0_case.png", exportedFileName=filename)
        rows.append(dict(testIdentifier=test, attachments=[capture]))
    manifest.write_text(json.dumps(rows))
    verify(tmp_path, True)
    report.write_text(json.dumps(dict(summary, skippedTests=1)))
    with pytest.raises(ValueError, match="Incomplete"):
        verify(tmp_path, True)
    report.write_text(json.dumps(summary))
    manifest.write_text(json.dumps(rows[:-1]))
    with pytest.raises(ValueError, match="Partial translation resumed"):
        verify(tmp_path, True)
