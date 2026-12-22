"""Explicit, bounded installation. Copy into private staging before switching the pointer."""

from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import IO

from .codec import MAX_FILE, MAX_MANIFEST, RELEASE, SAFE_PATH
from .errors import CatalogError, IntegrityError
from .snapshot import BUNDLED, PIN, check_snapshot, home, parse_manifest
from .verify import verify

MAX_PACKAGE = 2 * 1024**3
MAX_ENTRIES = 60_000
DIST = Path(__file__).parent
REPOSITORY = "https://github.com/Violet2726/ai-conference-papers/releases/download"


def _copy(source: IO[bytes], dest: Path, expected: int) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("xb") as out:
        while expected > 0:
            part = source.read(min(256 * 1024, expected))
            if not part:
                raise IntegrityError("package")
            out.write(part)
            expected -= len(part)
        if source.read(1):
            raise IntegrityError("package")


def _paths(items: list[tuple[str, int]], limit: int) -> None:
    if (
        len(items) > MAX_ENTRIES
        or len(set(p for p, _ in items)) != len(items)
        or not any(p == "manifest.json" for p, _ in items)
    ):
        raise IntegrityError("package")
    total = 0
    for name, size in items:
        if (name != "manifest.json" and not SAFE_PATH.fullmatch(name)) or len(name) > 215:
            raise IntegrityError("paths")
        if not 0 < size <= (MAX_MANIFEST if name == "manifest.json" else MAX_FILE):
            raise IntegrityError("package")
        total += size
    if total > limit:
        raise CatalogError(field="max_download_bytes", required=total)


def _unpack(source: Path, stage: Path, snapshot: str, limit: int) -> None:
    if source.is_symlink():
        raise IntegrityError("paths")
    if source.is_dir():
        paths = []
        for f in source.rglob("*"):
            if f.is_symlink() or not (f.is_dir() or f.is_file()):
                raise IntegrityError("paths")
            if f.is_file():
                paths.append((f.relative_to(source).as_posix(), f.stat().st_size))
        _paths(paths, limit)
        parse_manifest((source / "manifest.json").read_bytes(), snapshot)
        for name, size in paths:
            with (source / name).open("rb") as fp:
                _copy(fp, stage / name, size)
        return
    if source.stat().st_size > limit:
        raise CatalogError(field="max_download_bytes", required=source.stat().st_size)
    import zipfile

    try:
        with zipfile.ZipFile(source) as z:
            entries = z.infolist()
            for entry in entries:
                mode = entry.external_attr >> 16
                if (
                    entry.orig_filename != entry.filename
                    or entry.flag_bits & 1
                    or stat.S_IFMT(mode) not in (0, stat.S_IFREG)
                    or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                ):
                    raise IntegrityError("package")
            _paths([(f.filename, f.file_size) for f in entries], limit)
            parse_manifest(z.read("manifest.json"), snapshot)
            for item in entries:
                with z.open(item) as member:
                    _copy(member, stage / item.filename, item.file_size)
    except (zipfile.BadZipFile, NotImplementedError, EOFError, RuntimeError):
        raise IntegrityError("package") from None


def _download(release: str, dest: Path, limit: int) -> None:
    import urllib.error
    import urllib.request

    if not RELEASE.fullmatch(release):
        raise CatalogError(field="release")
    url = f"{REPOSITORY}/{release}/confpapers-{release}.zip"
    try:
        with urllib.request.urlopen(url, timeout=60) as response:
            if not response.geturl().startswith("https://"):
                raise IntegrityError("package")
            length = response.headers.get("Content-Length", "")
            if not length.isdecimal() or not 0 < int(length) <= limit:
                raise CatalogError(field="max_download_bytes", reason="unknown_or_over_budget")
            _copy(response, dest, int(length))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise CatalogError("SNAPSHOT_MISSING") from None
        raise CatalogError("RATE_LIMITED" if e.code == 429 else "NETWORK_TIMEOUT") from None
    except (urllib.error.URLError, TimeoutError, ConnectionError):
        raise CatalogError("NETWORK_TIMEOUT") from None


@contextmanager
def _publish_lock(base: Path):
    """Serialize repair and publication without leaving a stale lease after a crash."""
    with (base / ".publish.lock").open("a+b") as lock:
        if sys.platform == "win32":
            import msvcrt

            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def sync(
    *,
    source: str | Path | None = None,
    snapshot: str | None = None,
    release: str | None = None,
    root: str | Path | None = None,
    max_download_bytes: int = MAX_PACKAGE,
) -> dict:
    """Install a pinned local folder/ZIP or an explicitly named release. No floating aliases."""
    if type(max_download_bytes) is not int or not 0 < max_download_bytes <= MAX_PACKAGE:
        raise CatalogError(field="max_download_bytes")
    if source is not None and (
        not isinstance(source, (str, Path)) or not str(source) or "\x00" in str(source)
    ):
        raise CatalogError(field="source")
    if source is not None and release is not None:
        raise CatalogError(field="release", reason="exclusive_source")
    builtin = source is None and release is None
    if builtin:
        if snapshot is not None and snapshot != PIN["snapshot"]:
            raise CatalogError("SNAPSHOT_MISSING")
        snapshot = PIN["snapshot"]
    if snapshot is None:
        raise CatalogError(field="snapshot")
    check_snapshot(snapshot)
    if release is not None and (not isinstance(release, str) or not RELEASE.fullmatch(release)):
        raise CatalogError(field="release")
    if snapshot in json.loads((DIST / "withdrawn.json").read_bytes())["snapshots"]:
        raise CatalogError("SNAPSHOT_WITHDRAWN")
    base = home(root)
    try:
        if builtin:
            built_in_result = verify(BUNDLED, snapshot)
            if (
                root is None
                and not os.environ.get("CONFPAPERS_HOME")
                and not (base / "active").exists()
            ):
                return built_in_result
            base.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=base, prefix=".sync-") as temp:
                pointer = Path(temp) / "active"
                pointer.write_bytes((snapshot + "\n").encode("ascii"))
                os.replace(pointer, base / "active")
            return built_in_result
        target = base / "snapshots" / snapshot
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_symlink():
            raise IntegrityError("paths")
        with tempfile.TemporaryDirectory(dir=base, prefix=".sync-") as temp:
            work = Path(temp)
            result = None
            if target.is_dir():
                try:
                    result = verify(target, snapshot)
                except CatalogError as exc:
                    if exc.code not in ("INTEGRITY_FAILED", "DATA_INCOMPLETE", "SNAPSHOT_MISSING"):
                        raise
            if result is None:
                package = Path(source) if source is not None else work / "download.zip"
                if release is not None:
                    _download(release, package, max_download_bytes)
                if package.is_dir() and work.resolve().is_relative_to(package.resolve()):
                    raise CatalogError(field="source", reason="overlapping_directories")
                staged = work / "ready"
                staged.mkdir()
                _unpack(package, staged, snapshot, max_download_bytes)
                result = verify(staged, snapshot)
                if release is not None and result["release"] != release:
                    raise IntegrityError("release")
                with _publish_lock(base):
                    if target.is_symlink():
                        raise IntegrityError("paths")
                    if target.exists():
                        try:
                            result = verify(target, snapshot)
                        except CatalogError as exc:
                            if exc.code not in (
                                "INTEGRITY_FAILED",
                                "DATA_INCOMPLETE",
                                "SNAPSHOT_MISSING",
                            ):
                                raise
                            # A fresh copy was fully verified first. Preserve the damaged files for diagnosis.
                            quarantine = (
                                base / "quarantine" / work.name.removeprefix(".sync-") / snapshot
                            )
                            quarantine.parent.mkdir(parents=True)
                            target.rename(quarantine)
                            try:
                                staged.rename(target)
                            except BaseException:
                                quarantine.rename(target)
                                raise
                    else:
                        staged.rename(target)
            if release is not None and result["release"] != release:
                raise IntegrityError("release")
            pointer = work / "active"
            pointer.write_bytes((snapshot + "\n").encode("ascii"))
            os.replace(pointer, base / "active")
            return result
    except FileNotFoundError:
        raise CatalogError("SNAPSHOT_MISSING") from None
    except OSError:
        raise CatalogError("IO_ERROR") from None
