"""Gate delivery on actual UI tests, including their final checkpoints."""

import hashlib
import json
import os
import re
import sys
from pathlib import Path

REQUIRED = {
    "PapersUITests/testCatalogDownload()": "Offline catalog",
    "PapersUITests/testCatalogTabs()": "Restored catalog year",
    "PapersUITests/testFindAuthorInLongByline()": "Filtered byline",
    "PapersUITests/testNativeMathAndLiteralSource()": "Large type notation",
    "PapersUITests/testPrintedNameAndLiteralSearch()": "Printed model name",
    "PapersUITests/testPublishedPDFAndOfflineResume()": "Jump to Equations",
    "PapersUITests/testSaveAndRelaunchOffline()": "Bibliography",
    "PapersUITests/testSearchAndEvidence()": "Author evidence",
    "PapersUITests/testSharedSearchLink()": "Reopened search",
    "PapersUITests/testStyledAbstract()": "Wrapped method name",
    "PapersUITests/testTopicSearchAndReturn()": "Restored question",
    "PapersUITests/testVerifyLocalInstallation()": "Fixed query timings",
    "PublisherLayoutTests/testPrintedDestinations()": "Publisher layout",
}
TRANSLATED = {
    "PapersUITests/testFullTranslation()": "Full translation resumed",
    "PapersUITests/testTranslatedEditions()": "Partial translation resumed",
}
HISTORICAL = {
    f"PapersUITests/{name}()": REQUIRED[f"PapersUITests/{name}()"]
    for name in (
        "testCatalogDownload",
        "testPublishedPDFAndOfflineResume",
        "testSaveAndRelaunchOffline",
        "testVerifyLocalInstallation",
    )
}
BASELINE = json.loads(Path(__file__).with_name("baseline.json").read_bytes())
FORMULA = r"$\{(x_1, y_1), \ldots, (x_n, y_n)\}$"

EXTRA = {
    "PapersUITests/testVerifyLocalInstallation()": ("Offline verification", "Upgrade comparison"),
    "PapersUITests/testCatalogTabs()": ("Translation tab",),
    "PapersUITests/testSharedSearchLink()": ("Verified link",),
    "PapersUITests/testTopicSearchAndReturn()": ("Strict question", "Partial matches", "Topic terms"),
    "PapersUITests/testFullTranslation()": (
        "Full downloaded editions",
        "Full downloads",
        "Full offline review",
    ),
    "PapersUITests/testTranslatedEditions()": (
        "Partial downloaded editions",
        "Partial downloads",
        "Partial offline review",
        "Partial search results",
        "Partial search selection",
    ),
    "PapersUITests/testNativeMathAndLiteralSource()": (
        "Inline notation",
        "Formula detail",
        "Formula actions",
        "Pasted formula_" + hashlib.sha256(FORMULA.encode()).hexdigest(),
        "Typeset note",
        "Formula excerpt",
        "Literal abstract",
        "Restored notation",
    ),
    "PapersUITests/testPublishedPDFAndOfflineResume()": ("Reopened PDF", "Jump to Tables"),
}


def verify_formula_note(stored: str) -> None:
    """Check both committed edits independently of UIKit and the test order."""
    pasted, _, excerpt = stored.partition("\n\n")
    if pasted != FORMULA:
        raise ValueError("Stored formula paste differs from the published expression")
    if excerpt != f"〔原文摘要〕\n{FORMULA}":
        raise ValueError("Stored formula excerpt is incomplete or missing its attribution")


def _cases(nodes):
    for node in nodes:
        if node["nodeType"] == "Test Case":
            yield node
        else:
            yield from _cases(node.get("children", []))


def stage_recordings(folder: Path, destination: Path) -> None:
    """Exclude only recordings of unambiguously successful tests."""
    for path in (folder, folder / "previous"):
        videos = [v for v in path.glob("*.mp4") if v.is_file() and not v.is_symlink()]
        if not videos:
            continue
        passed, keep = set(), set()
        try:
            data = json.loads((path / "Tests.json").read_bytes())
            results = {}
            for case in _cases(data["testNodes"]):
                results.setdefault(case["nodeIdentifier"], []).append(case["result"])
            report = json.loads((path / "Summary.json").read_bytes())
            failed = {f["testIdentifierString"] for f in report.get("testFailures", [])}
            manifest = json.loads((path / "manifest.json").read_bytes())
            for entry in manifest:
                test = entry["testIdentifier"]
                success = test not in failed and results.get(test) == ["Passed"]
                for item in entry["attachments"]:
                    if success and not item.get("isAssociatedWithFailure"):
                        passed.add(item["exportedFileName"])
                    else:
                        keep.add(item["exportedFileName"])
        except (FileNotFoundError, ValueError, KeyError, TypeError):
            # An interrupted export is when a recording can be most valuable.
            passed.clear()
        for video in videos:
            if video.name not in passed or video.name in keep:
                target = destination / video.relative_to(folder)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.hardlink_to(video)


def _failure_lines(folder: Path) -> dict[str, int]:
    """Accept only a line number from the expected test source, never assertion text."""
    lines = {}
    try:
        data = json.loads((folder / "Tests.json").read_bytes())
        for case in _cases(data["testNodes"]):
            test = case["nodeIdentifier"]
            if test not in REQUIRED and test not in TRANSLATED:
                continue
            file = re.escape(test.split("/")[0] + ".swift")
            for item in case.get("children", []):
                if item["nodeType"] == "Failure Message" and (
                    match := re.match(rf"{file}:([1-9][0-9]{{0,5}}):", item["name"])
                ):
                    lines[test] = int(match[1])
                    break
    except (FileNotFoundError, ValueError, KeyError, TypeError):
        # The summary and test tree are exported separately.
        pass
    return lines


def annotate_failures(folder: Path) -> None:
    """Locate failures without publishing assertion text, user content or attachment names."""
    for path, run in ((folder, "Candidate"), (folder / "previous", "Baseline")):
        report = path / "Summary.json"
        if not report.is_file():
            continue
        failures = json.loads(report.read_bytes()).get("testFailures", [])
        if not failures:
            continue
        index = path / "manifest.json"
        manifest = json.loads(index.read_bytes()) if index.is_file() else []
        failed = {item.get("testIdentifierString") for item in failures}
        # A historical executable has its own source revision.
        lines = _failure_lines(path) if path == folder else {}
        # Only constants from the checked-in acceptance list may become
        # workflow commands. A screenshot records progress, not a pass.
        for test, final in (REQUIRED | TRANSLATED).items():
            if test not in failed:
                continue
            captures = [
                item["suggestedHumanReadableName"]
                for case in manifest
                if case["testIdentifier"] == test
                for item in case["attachments"]
            ]
            seen = [
                label
                for label in (*EXTRA.get(test, ()), final)
                if any(name.startswith(label + "_") for name in captures)
            ]
            suite = test.split("/")[0]
            line = f",line={lines[test]}" if test in lines else ""
            print(
                f"::error file=ios/UITests/{suite}.swift{line},title={run} iPhone test failed::"
                f"{test} — recorded checkpoints: {', '.join(seen) or 'none'}"
            )
        if failed - REQUIRED.keys() - TRANSLATED.keys():
            print(f"::error::{run} failed outside the named checkpoints. See the test summary.")


def _run(folder: Path, required: dict[str, str]) -> None:
    summary = json.loads((folder / "Summary.json").read_bytes())
    if (
        summary["failedTests"]
        or summary["expectedFailures"]
        or summary["skippedTests"]
        or summary["passedTests"] != summary["totalTestCount"]
        or summary["passedTests"] < len(required)
    ):
        raise ValueError("Incomplete iPhone test run")
    devices = [run["device"] for run in summary["devicesAndConfigurations"]]
    if len(devices) != 1 or (
        devices[0]["modelName"],
        devices[0]["osVersion"],
        devices[0]["platform"],
    ) != ("iPhone 17", "26.5", "iOS Simulator"):
        raise ValueError("Unexpected simulator")
    cases = list(_cases(json.loads((folder / "Tests.json").read_bytes())["testNodes"]))
    completed = {case["nodeIdentifier"] for case in cases if case["result"] == "Passed"}
    if (
        len(cases) != summary["totalTestCount"]
        or len(completed) != len(cases)
        or not required.keys() <= completed
    ):
        raise ValueError("Missing, retried or unsuccessful iPhone test")
    manifest = json.loads((folder / "manifest.json").read_bytes())
    reviews = (
        json.loads((folder / "reviews.json").read_bytes())
        if TRANSLATED.keys() <= required.keys()
        else {}
    )
    for test, final in required.items():
        files = [
            capture
            for case in manifest
            if case["testIdentifier"] == test
            for capture in case["attachments"]
        ]
        checkpoints = [*EXTRA.get(test, ()), final]
        if test in TRANSLATED:
            # The expected link comes from the verified public receipt,
            # independently of what the simulator managed to display.
            label = final.split()[0]
            report = reviews[label]
            resumed = report["page_mapping"][1]["source_page"]
            here = any(resumed in issue.get("source_pages", []) for issue in report["reasons"])
            checkpoints.append(f"{label} offline review_{'current' if here else 'other'}")
            for issue in report["reasons"]:
                pages = issue.get("source_pages", [])
                if len(pages) == 1 and pages[0] != resumed:
                    checkpoints.append(f"{label} review page {pages[0]}")
                    break
        for checkpoint in checkpoints:
            if not any(
                capture["suggestedHumanReadableName"].startswith(checkpoint + "_")
                and (folder / capture["exportedFileName"]).stat().st_size > 0
                for capture in files
            ):
                raise ValueError(f"Missing {checkpoint} from {test}")
    if not (folder / "Updated.png").stat().st_size:
        raise ValueError("Missing update capture")


def verify_upgrade(folder: Path, commit: str, build: int, *, historical: bool, pdfs: int) -> dict:
    proof = json.loads((folder / "Upgrade.json").read_bytes())
    prior, candidate = proof["from"], proof["to"]
    kept = proof["preserved"]
    if (
        proof["baseline"] != (BASELINE if historical else None)
        or proof["commit"] != commit
        or prior["build"] != (BASELINE["build"] if historical else build)
        or candidate["build"] != (build if historical else build + 1)
        or candidate["build"] <= prior["build"]
        or any(
            not re.fullmatch(r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}", identity["uuid"], re.I)
            or not identity["version"]
            for identity in (prior, candidate)
        )
        or (historical and prior["uuid"].lower() == candidate["uuid"].lower())
        or (not historical and prior["version"] != candidate["version"])
    ):
        raise ValueError("Unexpected upgrade baseline or candidate")
    if (
        not re.fullmatch("[a-f0-9]{64}", kept["catalog"])
        or (historical and kept["catalog"] != BASELINE["snapshot"])
        or kept["pdfs"] != pdfs
        or any(type(kept[k]) is not int or kept[k] <= 0 for k in ("blocks", "bytes", "records", "pdfs"))
    ):
        raise ValueError("Incomplete evidence of preserved offline data")
    # Rebuilding the same source with a new bundle number can reuse the
    # linked image. Only the historical upgrade needs two distinct images.
    return candidate if historical else prior


def verify(folder: Path, translated: bool) -> None:
    required = REQUIRED | TRANSLATED if translated else REQUIRED
    _run(folder, required)
    commit, build = os.environ["GITHUB_SHA"], int(os.environ["GITHUB_RUN_NUMBER"])
    installed = verify_upgrade(folder, commit, build, historical=False, pdfs=7 if translated else 1)
    if translated:
        previous = folder / "previous"
        _run(previous, HISTORICAL)
        if installed != verify_upgrade(previous, commit, build, historical=True, pdfs=1):
            raise ValueError("Different simulator candidates in the two upgrade checks")
        print(f"Verified historical simulator build {BASELINE['build']} → {build}.")
    print(f"Verified {len(required)} iPhone tests and in-place update {build} → {build + 1}.")


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--diagnose":
        stage_recordings(Path(sys.argv[2]), Path(sys.argv[3]))
        annotate_failures(Path(sys.argv[2]))
    else:
        verify(Path(sys.argv[1]), bool(os.environ["READER_RUNS"]))
