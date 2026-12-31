"""Explicit, bounded installation. Copy into private staging before switching the pointer."""

from __future__ import annotations

import os
import stat
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import IO

from paperdata.codec import MAX_FILE, MAX_MANIFEST, SAFE_PATH
from paperdata.errors import CatalogError, IntegrityError
from paperdata.snapshot import BUNDLED, PIN, check_snapshot, home, parse_manifest
from paperdata.verify import verify

MAX_PACKAGE = 2 * 1024**3
MAX_ENTRIES = 60_000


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
        raise CatalogError(field="max_bytes", required=total)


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
        raise CatalogError(field="max_bytes", required=source.stat().st_size)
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
    root: str | Path | None = None,
    max_bytes: int = MAX_PACKAGE,
) -> dict:
    """Select the bundled data or install a pinned local directory or ZIP."""
    if type(max_bytes) is not int or not 0 < max_bytes <= MAX_PACKAGE:
        raise CatalogError(field="max_bytes")
    if source is not None and (
        not isinstance(source, (str, Path)) or not str(source) or "\x00" in str(source)
    ):
        raise CatalogError(field="source")
    builtin = source is None
    if snapshot is None:
        if not builtin:
            raise CatalogError(field="snapshot")
        snapshot = PIN["snapshot"]
    check_snapshot(snapshot)
    if builtin and snapshot != PIN["snapshot"]:
        raise CatalogError("SNAPSHOT_MISSING")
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
                assert source is not None
                package = Path(source)
                if package.is_dir() and work.resolve().is_relative_to(package.resolve()):
                    raise CatalogError(field="source", reason="overlapping_directories")
                staged = work / "ready"
                staged.mkdir()
                _unpack(package, staged, snapshot, max_bytes)
                result = verify(staged, snapshot)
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
            pointer = work / "active"
            pointer.write_bytes((snapshot + "\n").encode("ascii"))
            os.replace(pointer, base / "active")
            return result
    except FileNotFoundError:
        raise CatalogError("SNAPSHOT_MISSING") from None
    except OSError:
        raise CatalogError("IO_ERROR") from None
