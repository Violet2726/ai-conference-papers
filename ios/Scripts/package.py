"""Package an unsigned device build. Refuse simulators, profiles and bundled catalog blocks."""
import hashlib
import json
import plistlib
import stat
import sys
import tomllib
import zipfile
from pathlib import Path

from math_package import DIGEST, FONT, METRICS, PACKAGE, RESOURCES, REVISION, notices

app, out = map(Path, sys.argv[1:3])
commit, build = sys.argv[3:5]
info = plistlib.loads((app / "Info.plist").read_bytes())
pin = json.loads(Path("../paperdata/pin.json").read_bytes())
expected = {
    "CFBundleIdentifier": "io.github.violet2726.papers",
    "CFBundleVersion": build,
    "CFBundleExecutable": "Papers",
    "CFBundleSupportedPlatforms": ["iPhoneOS"],
    "UIDeviceFamily": [1],
    "MinimumOSVersion": "26.0",
    "DTPlatformName": "iphoneos",
    "LSSupportsOpeningDocumentsInPlace": True,
}
for name, value in expected.items():
    if info.get(name) != value:
        raise ValueError((name, value, info.get(name)))
if not any(t.get("CFBundleTypeRole") == "Viewer" and "com.adobe.pdf" in t.get("LSItemContentTypes", [])
           for t in info.get("CFBundleDocumentTypes", [])):
    raise ValueError("missing PDF document handler")
if (app / "embedded.mobileprovision").exists() or (app / "_CodeSignature").exists():
    raise ValueError("unexpected provisioning material")
manifest = (app / "CatalogSeed.json").read_bytes()
if hashlib.sha256(manifest).hexdigest() != pin["snapshot"]:
    raise ValueError("wrong catalog seed")
meta = json.loads(manifest)
if meta["release"] != pin["release"] or meta["synthetic"] or meta["contract"] != 5:
    raise ValueError("unexpected catalog")
if (app / "NOTICES.txt").read_bytes() != notices():
    raise ValueError("wrong dependency notices")
fonts = list(app.rglob("*.otf"))
if len(fonts) != 1 or fonts[0].name != FONT or hashlib.sha256(fonts[0].read_bytes()).hexdigest() != DIGEST:
    raise ValueError("missing, modified or unused math font")
if plistlib.loads(fonts[0].with_name(METRICS).read_bytes()) != plistlib.loads((PACKAGE / RESOURCES / METRICS).read_bytes()):
    raise ValueError("wrong math metrics")
for file in app.rglob("*"):
    if file.suffix.lower() in {".sqlite", ".pdf", ".gz", ".wasm", ".gguf", ".zip", ".a"}:
        raise ValueError(f"unexpected bundled data: {file.name}")
out.mkdir(exist_ok=True, parents=True)
version = info["CFBundleShortVersionString"]
ipa = out / f"Papers-{version}-{build}.ipa"
with zipfile.ZipFile(ipa, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
    for path in sorted(app.rglob("*")):
        if path.is_symlink():
            raise ValueError("unexpected symlink")
        if path.is_file():
            archive.write(path, "Payload/Papers.app/" + path.relative_to(app).as_posix())
with zipfile.ZipFile(ipa) as archive:
    if archive.testzip() or not (archive.getinfo("Payload/Papers.app/Papers").external_attr >> 16) & stat.S_IXUSR:
        raise ValueError("invalid IPA")
with ipa.open("rb") as f:
    sha = hashlib.file_digest(f, "sha256").hexdigest()
receipt = dict(file=ipa.name, sha256=sha, bytes=ipa.stat().st_size, commit=commit, build=int(build),
               version=version, bundle=info["CFBundleIdentifier"], platform="iphoneos", arch="arm64",
               minimumOS=info["MinimumOSVersion"], sdk=info["DTSDKName"], signed=False,
               snapshot=pin["snapshot"], papers=meta["records"], catalogBundled=False,
               swiftMath=REVISION, mathFontSha256=DIGEST,
               coreVersion=tomllib.loads(Path("../core/Cargo.toml").read_text())["package"]["version"], seedBytes=len(manifest))
(out / "manifest.json").write_text(json.dumps(receipt, indent=2) + "\n")
print(json.dumps(receipt))
