"""Gate delivery on actual UI tests, including their final checkpoints."""

import json
import os
import sys
from pathlib import Path

REQUIRED = {
    "PapersUITests/testCatalogDownload()": "Offline catalog",
    "PapersUITests/testNativeMathAndLiteralSource()": "Restored notation",
    "PapersUITests/testPrintedNameAndLiteralSearch()": "Printed model name",
    "PapersUITests/testPublishedPDFAndOfflineResume()": "Jump to Equations",
    "PapersUITests/testSaveAndRelaunchOffline()": "Bibliography",
    "PapersUITests/testSearchAndEvidence()": "Author evidence",
    "PapersUITests/testVerifyLocalInstallation()": "Fixed query timings",
    "PublisherLayoutTests/testPrintedDestinations()": "Publisher layout",
}
TRANSLATED = {
    "PapersUITests/testFullTranslation()": "Full translation resumed",
    "PapersUITests/testTranslatedEditions()": "Partial translation resumed",
}


def verify(folder: Path, translated: bool) -> None:
    summary = json.loads((folder / "Summary.json").read_bytes())
    required = REQUIRED | TRANSLATED if translated else REQUIRED
    if (
        summary["failedTests"]
        or summary["expectedFailures"]
        or summary["skippedTests"]
        or summary["passedTests"] != summary["totalTestCount"]
        or summary["passedTests"] < len(required)
    ):
        raise ValueError("Incomplete iPhone test run")
    manifest = json.loads((folder / "manifest.json").read_bytes())
    for test, checkpoint in required.items():
        if not any(
            capture["suggestedHumanReadableName"].startswith(checkpoint + "_")
            and (folder / capture["exportedFileName"]).stat().st_size > 0
            for case in manifest
            if case["testIdentifier"] == test
            for capture in case["attachments"]
        ):
            raise ValueError(f"Missing {checkpoint} from {test}")
    if not (folder / "Updated.png").stat().st_size:
        raise ValueError("Missing update capture")
    print(
        f"Verified {len(required)} required iPhone tests and upgrade. Translated editions: {translated}."
    )


if __name__ == "__main__":
    verify(Path(sys.argv[1]), bool(os.environ["READER_RUNS"]))
