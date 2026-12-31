"""Install a higher numbered simulator build over the UI test installation.

This verifies preservation of the real test library and original document.
The signing identity and a real iPhone still need separate device checks.
"""
import hashlib
import json
import plistlib
import sqlite3
import subprocess
import sys
from pathlib import Path

udid, product, build = sys.argv[1:4]
bundle = "io.github.violet2726.papers"


def simulator(*args):
    return subprocess.check_output(["xcrun", "simctl", args[0], udid, *args[1:]], text=True).strip()


def snapshot(version):
    app = Path(simulator("get_app_container", bundle, "app"))
    info = plistlib.loads((app / "Info.plist").read_bytes())
    if info["CFBundleVersion"] != str(version) or info["DTPlatformName"] != "iphonesimulator":
        raise ValueError("incorrect simulator build")
    root = Path(simulator("get_app_container", bundle, "data")) / "Library/Application Support/Library"
    db = sqlite3.connect((root / "device.sqlite").as_uri() + "?mode=ro", uri=True)
    try:
        if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("damaged library")
        rows = {key: json.loads(blob) for key, blob in db.execute("SELECT slot, payload FROM records")}
    finally:
        db.close()
    paper = rows["papers/aaai-2023-25070"]["value"]
    if not paper["saved"] or paper["note"] != "Ad hoc teamwork":
        raise ValueError("missing saved note")
    pdf = root / "PDF/device"
    files = json.loads((pdf / "index.json").read_bytes())
    original = next(f for f in files if f["origin"].get("paper") == "acl-2023-short.133")
    with (pdf / (original["digest"] + ".pdf")).open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != original["digest"]:
            raise ValueError("damaged downloaded file")
    return rows, files


before = snapshot(int(build))
simulator("install", product)
simulator("launch", "--terminate-running-process", bundle)
if snapshot(int(build) + 1) != before:
    raise ValueError("library or document state changed during the upgrade")
print(f"Simulator update {build} → {int(build) + 1}: library, notes, local PDF digest and position preserved.")
