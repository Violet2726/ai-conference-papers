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
import time
from pathlib import Path

udid, product, build = sys.argv[1:4]
bundle = "io.github.violet2726.papers"


def simulator(operation, *args, flags=()):
    return subprocess.check_output(["xcrun", "simctl", operation, *flags, udid, *args], text=True).strip()


def snapshot(version):
    app = Path(simulator("get_app_container", bundle, "app"))
    info = plistlib.loads((app / "Info.plist").read_bytes())
    if info["CFBundleVersion"] != str(version) or info["DTPlatformName"] != "iphonesimulator":
        raise ValueError("incorrect simulator build")
    root = Path(simulator("get_app_container", bundle, "data")) / "Library/Application Support/Library"
    return library(root)


def library(root):
    db = sqlite3.connect((root / "device.sqlite").as_uri() + "?mode=ro", uri=True)
    try:
        if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("damaged library")
        rows = {key: json.loads(blob) for key, blob in db.execute("SELECT slot, payload FROM records")}
    finally:
        db.close()
    paper = rows["papers/aaai-2023-25070"]["value"]
    if not paper["saved"] or paper["note"] != "Ad hoc teamwork" or paper.get("tags") != ["Agents"]:
        raise ValueError("missing saved note or tag")
    acl = rows["papers/acl-2023-short.133"]["value"]
    normalized = "".join(acl["note"].lower().translate(str.maketrans("", "", "-\u00ad\u2010\u2011")).split())
    if "typically" not in normalized or acl["pdfPosition"]["page"] != 3:
        raise ValueError("missing PDF excerpt or source page")
    pdf = root / "PDF/device"
    files = json.loads((pdf / "index.json").read_bytes())
    original = next(f for f in files if f["origin"].get("paper") == "acl-2023-short.133")
    if original["page"] != 3 or acl["pdfPosition"]["sha256"] != original["digest"]:
        raise ValueError("different source or page")
    with (pdf / (original["digest"] + ".pdf")).open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != original["digest"]:
            raise ValueError("damaged downloaded file")
    return rows, files


before = snapshot(int(build))
simulator("install", product)
simulator("ui", "appearance", "dark")
simulator("ui", "content_size", "extra-extra-extra-large")
simulator("launch", bundle, "-AppleLanguages", "(zh-Hans)", "-AppleLocale", "zh_CN", flags=["--terminate-running-process"])

# Wait for the new executable itself to open the bundled database and publish
# its version. An installed bundle by itself is insufficient proof of launch.
info = plistlib.loads((Path(product) / "Info.plist").read_bytes())
version = info["CFBundleShortVersionString"]
preferences = Path(simulator("get_app_container", bundle, "data")) / f"Library/Preferences/{bundle}.plist"
deadline = time.monotonic() + 45
while time.monotonic() < deadline:
    if preferences.exists():
        defaults = plistlib.loads(preferences.read_bytes())
        if defaults.get("install.current") == f"{version} ({int(build) + 1})":
            if defaults.get("install.previous") != f"{version} ({build})":
                raise ValueError("previous installed version lost")
            break
    time.sleep(0.5)
else:
    raise TimeoutError("the updated app did not record a successful catalog load")
simulator("io", "screenshot", str(Path(".builds/Updated.png").resolve()))
if snapshot(int(build) + 1) != before:
    raise ValueError("library or document state changed during the upgrade")
print(f"Simulator update {build} → {int(build) + 1}: library, notes, local PDF digest and position preserved.")
