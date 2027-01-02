"""Install a higher numbered simulator build over the UI test installation.

Verify preservation of the test library, source PDFs and any offline translations.
The signing identity and a real iPhone still need separate device checks.
"""
import base64
import hashlib
import json
import os
import plistlib
import re
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

from verify_captures import verify_formula_note

udid, product, build = sys.argv[1:4]
previous = sys.argv[4:] == ["--previous"]
if sys.argv[4:] and not previous:
    raise ValueError("unrecognized upgrade selection")
baseline = json.loads(Path("Scripts/baseline.json").read_bytes()) if previous else None
destination = int(os.environ["GITHUB_RUN_NUMBER"]) if previous else int(build) + 1
if destination <= int(build) or (previous and int(build) != baseline["build"]):
    raise ValueError("expected a forward upgrade from the requested baseline")
bundle = "io.github.violet2726.papers"


def simulator(operation, *args, flags=()):
    return subprocess.check_output(["xcrun", "simctl", operation, *flags, udid, *args], text=True).strip()


def identity(app, version):
    info = plistlib.loads((app / "Info.plist").read_bytes())
    if (info["CFBundleIdentifier"] != bundle or info["CFBundleVersion"] != str(version)
            or info["DTPlatformName"] != "iphonesimulator"):
        raise ValueError("incorrect simulator build")
    # A simulator installation may be re-signed. Compare the linked image
    # UUID rather than signature bytes or just the editable build number.
    output = subprocess.check_output(["xcrun", "dwarfdump", "--uuid", app / "Papers"], text=True)
    ids = re.findall(r"^UUID: ([A-Fa-f0-9-]{36}) ", output, re.MULTILINE)
    if len(ids) != 1:
        raise ValueError("expected one simulator executable")
    return {"build": int(version), "version": info["CFBundleShortVersionString"], "uuid": ids[0]}


def installed(version):
    app = Path(simulator("get_app_container", bundle, "app"))
    expected = seed if previous and int(version) == int(build) else Path("App/CatalogSeed.json").read_bytes()
    if (app / "CatalogSeed.json").read_bytes() != expected:
        raise ValueError("incorrect catalog bundled with executable")
    return identity(app, version)


def snapshot(*, legacy=False):
    root = Path(simulator("get_app_container", bundle, "data")) / "Library/Application Support/Library"
    directory = root.parent / "Catalog"
    receipt = json.loads((directory / "selection.json").read_bytes())
    current = receipt["current"]
    if (receipt.get("pending") or current["snapshot"] != hashlib.sha256(seed).hexdigest()
            or base64.b64decode(current["manifest"], validate=True) != seed
            or len(set(current["hashes"])) != len(current["hashes"])):
        raise ValueError("incomplete catalog transition")
    manifest = json.loads(seed)
    if sorted(current["editions"]) != sorted(e["key"] for e in manifest["editions"]):
        raise ValueError("missing downloaded editions")
    total = 0
    for digest in current["hashes"]:
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("invalid catalog object name")
        data = (directory / "blocks" / digest).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("damaged offline catalog")
        total += len(data)
    if total != current["bytes"] or not total:
        raise ValueError("offline receipt has the wrong size")
    print(f"Verified {len(current['hashes'])} downloaded blocks ({total} bytes).")
    rows, files = library(root, legacy=legacy)
    return rows, files, receipt


def library(root, *, legacy):
    db = sqlite3.connect((root / "device.sqlite").as_uri() + "?mode=ro", uri=True)
    try:
        if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("damaged library")
        rows = {}
        indexed = []
        for key, blob, pending in db.execute("SELECT slot, payload, pending FROM records"):
            item = json.loads(blob)
            if key.startswith("local/pdf/"):
                origin = item["origin"]
                file_id = "/".join((origin.get("paper", ""), origin.get("task", ""), origin["kind"], item["digest"]))
                if pending or key != "local/pdf/" + file_id:
                    raise ValueError("unexpected PDF identity or upload")
                indexed.append(item)
            else:
                rows[key] = item
    finally:
        db.close()
    receipt = rows["local/comparison"]
    sections = {item["id"]: item["count"] for item in receipt["sections"]}
    editions = not previous and Path(".builds/reader").is_dir()
    if (sections["notes"] != (2 if previous else 3) or sections["bookmarks"] != 1
            or sections["files"] != (7 if editions else 1)):
        raise ValueError("missing comparison for stored notes, bookmark or offline file")
    paper = rows["papers/aaai-2023-25070"]["value"]
    if not paper["saved"] or paper["note"] != "Ad hoc teamwork" or paper.get("tags") != ["Agents"]:
        raise ValueError("missing saved note or tag")
    acl = rows["papers/acl-2023-short.133"]["value"]
    normalized = "".join(acl["note"].lower().translate(str.maketrans("", "", "-\u00ad\u2010\u2011")).split())
    if "typically" not in normalized or acl["pdfPosition"]["page"] != 3:
        raise ValueError("missing PDF excerpt or source page")
    if not previous and not re.match(r"^【#S[0-9a-f]{24}(?:/\d+)? · 原文第 1 页】\n“", acl["note"]):
        raise ValueError("missing position-bound source excerpt")
    pdf = root / "PDF/device"
    manifest = pdf / "index.json"
    if manifest.exists() != legacy or legacy and indexed:
        raise ValueError("missing or incomplete migration of the offline PDF index")
    files = json.loads(manifest.read_bytes()) if legacy else indexed
    files.sort(key=lambda f: (f["digest"], f["origin"].get("task", ""), f["origin"].get("paper", "")))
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


seed = Path(".builds/previous/paperdata/release/manifest.json" if previous else "App/CatalogSeed.json").read_bytes()
prior = installed(build)
candidate = identity(Path(product), destination)
if previous:
    source = Path(".builds/PriorDerivedData/Build/Products/Release-iphonesimulator/Papers.app")
    if (prior != identity(source, build) or prior["uuid"] == candidate["uuid"]
            or hashlib.sha256(seed).hexdigest() != baseline["snapshot"]):
        raise ValueError("expected two different releases and a pinned catalog")
before = snapshot(legacy=previous)
if not previous:
    verify_formula_note(before[0]["papers/icml-2023-23694"]["value"]["note"])
simulator("install", product)
if installed(destination) != candidate:
    raise ValueError("different simulator product installed")
simulator("ui", "appearance", "dark")
simulator("ui", "content_size", "extra-extra-extra-large")
simulator("launch", bundle, "-AppleLanguages", "(zh-Hans)", "-AppleLocale", "zh_CN", flags=["--terminate-running-process"])

# Wait for the new executable itself to open the installed receipt and publish
# its version. An installed bundle by itself is insufficient proof of launch.
preferences = Path(simulator("get_app_container", bundle, "data")) / f"Library/Preferences/{bundle}.plist"
deadline = time.monotonic() + 45
while time.monotonic() < deadline:
    if preferences.exists():
        defaults = plistlib.loads(preferences.read_bytes())
        if defaults.get("install.current") == f"{candidate['version']} ({destination})":
            if defaults.get("install.previous") != f"{prior['version']} ({build})":
                raise ValueError("previous installed version lost")
            break
    time.sleep(0.5)
else:
    raise TimeoutError("the updated app did not record a successful catalog load")
capture = Path(".builds/Previous.png" if previous else ".builds/Updated.png")
simulator("io", "screenshot", str(capture.resolve()))
if snapshot() != before:
    raise ValueError("library or document state changed during the upgrade")
# Emit only public build identities and aggregate evidence, never the
# serialized library, notes, credentials or simulator paths.
rows, files, receipt = before
catalog = receipt["current"]
proof = {
    "baseline": baseline,
    "commit": os.environ["GITHUB_SHA"],
    "from": prior,
    "to": candidate,
    "preserved": {
        "catalog": catalog["snapshot"],
        "blocks": len(catalog["hashes"]),
        "bytes": catalog["bytes"],
        "records": len(rows),
        "pdfs": len(files),
    },
}
capture.with_suffix(".json").write_text(json.dumps(proof, indent=2) + "\n")
print(f"Simulator update {build} → {destination}: offline catalog, library, notes, all PDF digests and positions preserved.")
