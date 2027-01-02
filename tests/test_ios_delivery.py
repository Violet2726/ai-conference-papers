"""Verify simulator evidence, upgrade receipts and diagnostic handling."""

import hashlib
import json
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

HEAD = "a" * 40
BUILD = BASELINE["build"] + 9
IMAGE = dict(build=BUILD, uuid="e5592872-7767-4983-899e-e50c75c41f71", version="0.1.0")


@pytest.fixture(autouse=True)
def candidate(monkeypatch):
    monkeypatch.setenv("GITHUB_SHA", HEAD)
    monkeypatch.setenv("GITHUB_RUN_NUMBER", str(BUILD))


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
    proof = dict(
        baseline=None,
        commit=HEAD,
        to=dict(IMAGE, build=BUILD + 1),
        preserved=dict(
            catalog="d" * 64,
            blocks=17,
            bytes=500,
            records=6,
            pdfs=7 if TRANSLATED.keys() <= required.keys() else 1,
        ),
    )
    proof["from"] = IMAGE
    (tmp_path / "Upgrade.json").write_text(json.dumps(proof))
    rows = []
    for test, final in required.items():
        captures = []
        for checkpoint in (*EXTRA.get(test, ()), final):
            if checkpoint.endswith("offline review"):
                checkpoint += "_other"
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
    report = tmp_path / "Tests.json"
    data = json.loads(report.read_bytes())
    data["testNodes"][0]["children"][0]["children"] = [
        dict(nodeType="Runtime Warning", name="PapersUITests.swift:47: " + private),
        dict(nodeType="Failure Message", name="Foreign.swift:32: " + private),
        dict(nodeType="Failure Message", name="PapersUITests.swift:116: " + private),
    ]
    report.write_text(json.dumps(data))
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
    assert "file=ios/UITests/PapersUITests.swift,line=116," in messages[0]
    assert "Pasted formula" not in messages[0]
    assert old in messages[2] and "Baseline" in messages[2] and "none" in messages[2]
    with pytest.raises(ValueError, match="Incomplete iPhone"):
        verify(tmp_path, translated=False)


def _upgrade_proof(folder):
    folder.mkdir()
    _capture_run(folder, HISTORICAL)
    proof = {
        "baseline": BASELINE,
        "commit": HEAD,
        "from": dict(IMAGE, build=BASELINE["build"], uuid="680a2c58-3408-406b-a30e-d5cd0a57b611"),
        "to": IMAGE,
        "preserved": dict(catalog=BASELINE["snapshot"], blocks=19, bytes=490, records=5, pdfs=1),
    }
    (folder / "Upgrade.json").write_text(json.dumps(proof))
    return proof


def test_delivery_requires_real_reader_checkpoints_and_no_skipped_cases(tmp_path):
    summary, rows = _capture_run(tmp_path, REQUIRED | TRANSLATED)
    previous = tmp_path / "previous"
    _upgrade_proof(previous)
    report = tmp_path / "Summary.json"
    manifest = tmp_path / "manifest.json"
    verify(tmp_path, True)
    report.write_text(json.dumps(dict(summary, skippedTests=1)))
    with pytest.raises(ValueError, match="Incomplete"):
        verify(tmp_path, True)
    report.write_text(json.dumps(summary))
    for checkpoint in (
        "Formula excerpt",
        "Partial translation resumed",
        "Partial offline review",
        "Partial search selection",
        "Full downloaded editions",
        "Full downloads",
        "Partial downloaded editions",
        "Partial downloads",
    ):
        manifest.write_text(json.dumps(rows).replace(checkpoint + "_", "Other_"))
        with pytest.raises(ValueError, match=checkpoint):
            verify(tmp_path, True)
    manifest.write_text(json.dumps(rows))
    reviews = tmp_path / "reviews.json"
    reports = json.loads(reviews.read_bytes())
    reports["Full"]["reasons"] = [
        {"code": "terminology_incomplete"},
        {"code": "upstream_fallback_used", "source_pages": [1, 2]},
    ]
    reviews.write_text(json.dumps(reports))
    with pytest.raises(ValueError, match="Full offline review_current"):
        verify(tmp_path, True)
    manifest.write_text(
        json.dumps(rows).replace("Full offline review_other", "Full offline review_current")
    )
    verify(tmp_path, True)
    manifest.write_text(json.dumps(rows))
    reports["Full"]["reasons"] = [{"code": "pdf_math_symbols", "source_pages": [1]}]
    reviews.write_text(json.dumps(reports))
    with pytest.raises(ValueError, match="Full review page 1"):
        verify(tmp_path, True)
    reports["Full"]["reasons"] = []
    reviews.write_text(json.dumps(reports))
    path = previous / "Upgrade.json"
    proof = json.loads(path.read_bytes())
    proof["to"]["uuid"] = "11111111-1111-1111-1111-111111111111"
    path.write_text(json.dumps(proof))
    with pytest.raises(ValueError, match="Different simulator candidates"):
        verify(tmp_path, True)
    path.unlink()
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
    verify_upgrade(folder, head, build, historical=True, pdfs=1)
    for commit, number in [("b" * 40, build), (head, build + 1)]:
        with pytest.raises(ValueError, match="baseline or candidate"):
            verify_upgrade(folder, commit, number, historical=True, pdfs=1)
    for changed in [
        {**proof, "baseline": {**BASELINE, "commit": "c" * 40}},
        {**proof, "to": {**proof["to"], "uuid": proof["from"]["uuid"].upper()}},
        {**proof, "from": {**proof["from"], "build": build - 1}},
    ]:
        (folder / "Upgrade.json").write_text(json.dumps(changed))
        with pytest.raises(ValueError, match="baseline or candidate"):
            verify_upgrade(folder, head, build, historical=True, pdfs=1)


def test_update_capture_requires_a_verified_in_place_receipt_for_this_run(tmp_path):
    _capture_run(tmp_path, REQUIRED)
    path = tmp_path / "Upgrade.json"
    proof = json.loads(path.read_bytes())
    for bad in (
        dict(proof, commit="b" * 40),
        dict(proof, baseline=BASELINE),
        dict(proof, to=IMAGE),
        dict(proof, to=dict(IMAGE, build=BUILD + 1, version="0.0.1")),
        dict(proof, preserved=dict(proof["preserved"], pdfs=7)),
        dict(proof, preserved=dict(proof["preserved"], records=0)),
    ):
        path.write_text(json.dumps(bad))
        with pytest.raises(ValueError, match="baseline or candidate|preserved offline data"):
            verify(tmp_path, False)
    path.unlink()
    with pytest.raises(FileNotFoundError, match="Upgrade.json"):
        verify(tmp_path, False)
