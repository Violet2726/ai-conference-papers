"""Install a higher numbered simulator build over the UI test installation.

Verify preservation of the test library, source PDFs and any offline translations.
The signing identity and a real iPhone still need separate device checks.
"""
import base64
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
    directory = root.parent / "Catalog"
    receipt = json.loads((directory / "selection.json").read_bytes())
    current = receipt["current"]
    seed = Path("App/CatalogSeed.json").read_bytes()
    if (receipt.get("pending") or current["snapshot"] != hashlib.sha256(seed).hexdigest()
            or base64.b64decode(current["manifest"], validate=True) != seed
            or (app / "CatalogSeed.json").read_bytes() != seed):
        raise ValueError("incomplete catalog transition")
    manifest = json.loads(seed)
    if sorted(current["editions"]) != sorted(e["key"] for e in manifest["editions"]):
        raise ValueError("missing downloaded editions")
    total = 0
    for digest in current["hashes"]:
        data = (directory / "blocks" / digest).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("damaged offline catalog")
        total += len(data)
    if total != current["bytes"] or not total:
        raise ValueError("offline receipt has the wrong size")
    print(f"Verified {len(current['hashes'])} downloaded blocks ({total} bytes).")
    return library(root), receipt


def library(root):
    db = sqlite3.connect((root / "device.sqlite").as_uri() + "?mode=ro", uri=True)
    try:
        if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("damaged library")
        rows = {key: json.loads(blob) for key, blob in db.execute("SELECT slot, payload FROM records")}
    finally:
        db.close()
    receipt = rows["local/comparison"]
    sections = {item["id"]: item["count"] for item in receipt["sections"]}
    editions = Path(".builds/reader").is_dir()
    if sections["notes"] != 2 or sections["bookmarks"] != 1 or sections["files"] != (7 if editions else 1):
        raise ValueError("missing comparison for stored notes, bookmark or offline file")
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
    if len(files) != sections["files"]:
        raise ValueError("different number of PDF files")
    for item in files:
        path = pdf / (item["digest"] + ".pdf")
        with path.open("rb") as stream:
            if path.stat().st_size != item["bytes"] or hashlib.file_digest(stream, "sha256").hexdigest() != item["digest"]:
                raise ValueError("damaged downloaded file")
    if editions:
        samples = json.loads(Path("../tests/translation-papers.json").read_bytes())
        for key in ("range", "statistics"):
            sample = samples[key]
            paper = sample["paper"]
            scope = sample["pages"] if sample["pages"] != "all" else {}
            source_page = scope.get("first", 1) + 1
            total = sample["source_pages"]
            length = scope.get("last", total) - scope.get("first", 1) + 1
            copies = {f["origin"]["kind"]: f for f in files if f["origin"].get("paper") == paper}
            for kind, count, page in (("original", total, source_page), ("monolingual", length, 2), ("bilingual", length, 2)):
                file = copies[kind]
                if (file["pages"], file["page"]) != (count, page) or file["visited"] <= 0:
                    raise ValueError(f"incorrect offline {kind} position for {paper}")
            position = rows[f"papers/{paper}"]["value"]["pdfPosition"]
            if (position["page"] != source_page or position["sha256"] != copies["original"]["digest"]
                    or position.get("first") != scope.get("first") or position.get("last") != scope.get("last")
                    or position["copy"]["kind"] != "monolingual"
                    or position["copy"]["id"] != copies["monolingual"]["origin"]["task"]):
                raise ValueError(f"{paper} is no longer anchored to its original source page")
    return rows, files


before = snapshot(int(build))
simulator("install", product)
simulator("ui", "appearance", "dark")
simulator("ui", "content_size", "extra-extra-extra-large")
simulator("launch", bundle, "-AppleLanguages", "(zh-Hans)", "-AppleLocale", "zh_CN", flags=["--terminate-running-process"])

# Wait for the new executable itself to open the installed receipt and publish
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
print(f"Simulator update {build} → {int(build) + 1}: offline catalog, library, notes, all PDF digests and positions preserved.")
