"""Keep release independence and the joint acceptance edges explicit."""

import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from ios.Scripts.verify_captures import (
    BASELINE,
    EXTRA,
    HISTORICAL,
    REQUIRED,
    TRANSLATED,
    annotate_failures,
    stage_recordings,
    verify,
    verify_formula_note,
    verify_upgrade,
)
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


def _capture_run(tmp_path, required):
    device = dict(modelName="iPhone 17", osVersion="26.5", platform="iOS Simulator")
    summary = dict(
        totalTestCount=len(required),
        passedTests=len(required),
        failedTests=0,
        skippedTests=0,
        expectedFailures=0,
        devicesAndConfigurations=[dict(device=device)],
    )
    report = tmp_path / "Summary.json"
    report.write_text(json.dumps(summary))
    manifest = tmp_path / "manifest.json"
    if TRANSLATED.keys() <= required.keys():
        reports = {
            name: {"page_mapping": [{"source_page": 1}, {"source_page": 2}], "reasons": []}
            for name in ("Full", "Partial")
        }
        (tmp_path / "reviews.json").write_text(json.dumps(reports))
    (tmp_path / "Updated.png").write_bytes(b"updated")
    rows = []
    for test, final in required.items():
        captures = []
        for checkpoint in (*EXTRA.get(test, ()), final):
            filename = f"{len(rows)}-{len(captures)}.png"
            (tmp_path / filename).write_bytes(b"test")
            captures.append(
                dict(suggestedHumanReadableName=checkpoint + "_0_case.png", exportedFileName=filename)
            )
        rows.append(dict(testIdentifier=test, attachments=captures))
    manifest.write_text(json.dumps(rows))
    tests = [dict(nodeType="Test Case", nodeIdentifier=name, result="Passed") for name in required]
    data = {"testNodes": [dict(nodeType="Test Plan", children=tests)]}
    (tmp_path / "Tests.json").write_text(json.dumps(data))
    return summary, rows


@pytest.mark.parametrize(("failure", "cleanup"), [(0, 0), (0, 13), (65, 0), (65, 13)])
def test_apple_cleanup_preserves_status_and_reports_independent_failures(failure, cleanup):
    script = """
        set -euo pipefail
        phase='Native UI tests'
        source Scripts/acceptance.sh
        udid=private-simulator-id
        xcrun() {
            [[ "$1" == simctl && "$2" == delete && "$3" == "$udid" ]] || return 91
            echo removed
            return "$cleanup_result"
        }
        cleanup_result=$2
        exit "$1"
    """
    shell = "bash"
    if sys.platform == "win32":
        # A bare bash.exe can resolve to System32's WSL launcher before
        # PATH. Git for Windows exposes git.exe through bin/ or cmd/.
        git = shutil.which("git.exe")
        assert git, "The acceptance probe needs Git for Windows"
        shell = str(Path(git).parent.parent / "bin" / "bash.exe")
    result = subprocess.run(
        [shell, "-c", script, "probe", str(failure), str(cleanup)],
        cwd=Path(__file__).resolve().parents[1] / "ios",
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == (failure or cleanup)
    assert result.stdout == "removed\n"
    expected = []
    if failure:
        expected.append("::error title=iOS acceptance failed::Native UI tests (exit 65)")
    if cleanup:
        expected.append("::error title=iOS acceptance failed::Simulator cleanup (exit 13)")
    assert result.stderr.splitlines() == expected


def test_upgrade_requires_both_literal_paste_and_source_excerpt():
    copied = r"$\{(x_1, y_1), \ldots, (x_n, y_n)\}$"
    excerpt = "〔原文摘要〕\n" + copied
    stored = copied + "\n\n" + excerpt
    verify_formula_note(stored)
    for note in (
        excerpt,
        copied,
        stored.replace("原文", "译文"),
        stored.replace("\n\n", "\n"),
        stored.replace(copied, "\ufffc", 1),
        stored.replace(copied, "$x$"),
        stored.replace(copied, "$x$", 1),
        stored + "\n",
    ):
        with pytest.raises(ValueError) as exc:
            verify_formula_note(note)
        assert note not in str(exc.value)


def test_paste_evidence_belongs_to_the_math_action_even_after_another_copy(tmp_path):
    _, rows = _capture_run(tmp_path, REQUIRED)
    formula = rb"$\{(x_1, y_1), \ldots, (x_n, y_n)\}$"
    key = "Pasted formula_" + hashlib.sha256(formula).hexdigest()
    original = json.dumps(rows)
    assert key in original
    verify(tmp_path, translated=False)
    for content in (formula[:-1], b"https://example.org/", b""):
        other = "Pasted formula_" + hashlib.sha256(content).hexdigest()
        (tmp_path / "manifest.json").write_text(original.replace(key, other))
        with pytest.raises(ValueError, match="Pasted formula"):
            verify(tmp_path, translated=False)


def test_select_only_failed_or_uncertain_recordings_without_changing_exports(tmp_path):
    root = tmp_path / "captures"
    videos = tmp_path / "videos"
    root.mkdir()
    tests = list(REQUIRED)[:5]
    summary, rows = _capture_run(root, {k: REQUIRED[k] for k in tests})
    for i, row in enumerate(rows):
        (root / f"{i}.mp4").write_bytes(b"video")
        row["attachments"].append(dict(exportedFileName=f"{i}.mp4", isAssociatedWithFailure=i == 3))
    (root / "manifest.json").write_text(json.dumps(rows))
    summary["testFailures"] = [dict(testIdentifierString=tests[2])]
    (root / "Summary.json").write_text(json.dumps(summary))
    data = json.loads((root / "Tests.json").read_bytes())
    cases = data["testNodes"][0]["children"]
    cases[1]["result"] = "Failed"
    cases.append(cases[4])
    (root / "Tests.json").write_text(json.dumps(data))
    # Preserve an unattached video and an interrupted export of the prior app.
    (root / "5.mp4").touch()
    (root / "previous").mkdir()
    (root / "previous/0.mp4").touch()
    stage_recordings(root, videos)
    assert {p.name for p in videos.glob("*.mp4")} == {f"{i}.mp4" for i in range(1, 6)}
    assert (videos / "previous/0.mp4").samefile(root / "previous/0.mp4")
    assert len(list(root.glob("*.mp4"))) == 6


def test_simulator_diagnostics_only_publish_named_checkpoints(tmp_path, capsys):
    test = "PapersUITests/testNativeMathAndLiteralSource()"
    summary, rows = _capture_run(tmp_path, {test: REQUIRED[test]})
    annotate_failures(tmp_path)
    assert capsys.readouterr().out == ""

    private = "sensitive\n::warning::untrusted"
    summary.update(
        failedTests=1,
        passedTests=0,
        testFailures=[
            dict(testIdentifierString=test, failureText=private),
            dict(testIdentifierString=private),
        ],
    )
    (tmp_path / "Summary.json").write_text(json.dumps(summary))
    rows[0]["attachments"] = rows[0]["attachments"][:2] + [dict(suggestedHumanReadableName=private)]
    (tmp_path / "manifest.json").write_text(json.dumps(rows))
    previous = tmp_path / "previous"
    previous.mkdir()
    old = "PapersUITests/testCatalogDownload()"
    (previous / "Summary.json").write_text(
        json.dumps({"testFailures": [dict(testIdentifierString=old)]})
    )
    annotate_failures(tmp_path)
    messages = capsys.readouterr().out.splitlines()
    assert len(messages) == 3
    assert all(line.startswith("::error") and "sensitive" not in line for line in messages)
    assert test in messages[0] and "Inline notation, Formula detail" in messages[0]
    assert "Pasted formula" not in messages[0]
    assert old in messages[2] and "Baseline" in messages[2] and "none" in messages[2]
    with pytest.raises(ValueError, match="Incomplete iPhone"):
        verify(tmp_path, translated=False)


def _upgrade_proof(folder):
    folder.mkdir()
    _capture_run(folder, HISTORICAL)
    proof = {
        "baseline": BASELINE,
        "commit": "a" * 40,
        "from": {"build": BASELINE["build"], "uuid": "680a2c58-3408-406b-a30e-d5cd0a57b611"},
        "to": {"build": BASELINE["build"] + 9, "uuid": "e5592872-7767-4983-899e-e50c75c41f71"},
    }
    (folder / "Upgrade.json").write_text(json.dumps(proof))
    return proof


def test_delivery_requires_real_reader_checkpoints_and_no_skipped_cases(tmp_path, monkeypatch):
    summary, rows = _capture_run(tmp_path, REQUIRED | TRANSLATED)
    previous = tmp_path / "previous"
    proof = _upgrade_proof(previous)
    monkeypatch.setenv("GITHUB_SHA", proof["commit"])
    monkeypatch.setenv("GITHUB_RUN_NUMBER", str(proof["to"]["build"]))
    report = tmp_path / "Summary.json"
    manifest = tmp_path / "manifest.json"
    verify(tmp_path, True)
    report.write_text(json.dumps(dict(summary, skippedTests=1)))
    with pytest.raises(ValueError, match="Incomplete"):
        verify(tmp_path, True)
    report.write_text(json.dumps(summary))
    manifest.write_text(json.dumps(rows).replace("Partial translation resumed_", "Other_"))
    with pytest.raises(ValueError, match="Partial translation resumed"):
        verify(tmp_path, True)
    with pytest.raises(ValueError, match="Formula excerpt"):
        manifest.write_text(json.dumps(rows).replace("Formula excerpt_", "Other_"))
        verify(tmp_path, True)
    with pytest.raises(ValueError, match="Partial offline review"):
        manifest.write_text(json.dumps(rows).replace("Partial offline review_", "Other_"))
        verify(tmp_path, True)
    manifest.write_text(json.dumps(rows))
    reviews = tmp_path / "reviews.json"
    reports = json.loads(reviews.read_bytes())
    reports["Full"]["reasons"] = [{"code": "pdf_math_symbols", "source_pages": [1]}]
    reviews.write_text(json.dumps(reports))
    with pytest.raises(ValueError, match="Full review page 1"):
        verify(tmp_path, True)
    reports["Full"]["reasons"] = []
    reviews.write_text(json.dumps(reports))
    (previous / "Upgrade.json").unlink()
    with pytest.raises(FileNotFoundError, match="Upgrade.json"):
        verify(tmp_path, True)


def test_original_pdf_only_checks_the_actual_device_and_test_identities(tmp_path):
    summary, _ = _capture_run(tmp_path, REQUIRED)
    verify(tmp_path, False)
    tests = tmp_path / "Tests.json"
    tree = json.loads(tests.read_bytes())
    children = tree["testNodes"][0]["children"]
    children[0] = children[1]
    tests.write_text(json.dumps(tree))
    with pytest.raises(ValueError, match="retried"):
        verify(tmp_path, False)
    summary["devicesAndConfigurations"][0]["device"]["osVersion"] = "17.5"
    (tmp_path / "Summary.json").write_text(json.dumps(summary))
    with pytest.raises(ValueError, match="Unexpected simulator"):
        verify(tmp_path, False)


def test_upgrade_must_use_the_candidate_and_a_different_accepted_executable(tmp_path):
    folder = tmp_path / "previous"
    proof = _upgrade_proof(folder)
    head = proof["commit"]
    build = proof["to"]["build"]
    verify_upgrade(folder, head, build)
    for commit, number in [("b" * 40, build), (head, build + 1)]:
        with pytest.raises(ValueError, match="baseline or candidate"):
            verify_upgrade(folder, commit, number)
    for changed in [
        {**proof, "baseline": {**BASELINE, "commit": "c" * 40}},
        {**proof, "to": {**proof["to"], "uuid": proof["from"]["uuid"].upper()}},
        {**proof, "from": {**proof["from"], "build": build - 1}},
    ]:
        (folder / "Upgrade.json").write_text(json.dumps(changed))
        with pytest.raises(ValueError, match="baseline or candidate"):
            verify_upgrade(folder, head, build)
