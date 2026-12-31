"""Stage files privately, publish checked outputs and coordinate retirement with downloads."""

from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
import stat
from collections import defaultdict
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID

from scisvc.database import Database, missing, now_iso
from scisvc.sandbox import failure


def _uuid(name: str) -> bool:
    try:
        return str(UUID(name)) == name
    except ValueError:
        return False


def _remove(path: Path):
    if path.is_symlink():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)
    elif path.is_file():
        path.unlink()


def _hash(file: Path) -> str:
    with file.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _copy(input_path: Path, destination: Path, expected: str, max_bytes: int):
    if input_path.is_symlink() or not input_path.is_file() or input_path.stat().st_size > max_bytes:
        raise failure("INVALID_PDF")
    shutil.copyfile(input_path, destination)
    if _hash(destination) != expected:
        raise failure("INVALID_PDF")


def _stage(work: Path, files: dict[str, Path], cap: int) -> dict:
    # Only checked, regular output files move into the visible tree.
    staging = work / "deliver"
    staging.mkdir(mode=0o700)
    result = {}
    total = 0
    for kind, source in files.items():
        if (
            kind not in {"text", "bilingual", "monolingual"}
            or source.is_symlink()
            or not source.is_file()
        ):
            raise failure("OUTPUT_INVALID")
        size = source.stat().st_size
        total += size
        if size < 1 or total > cap:
            raise failure("OUTPUT_TOO_LARGE")
        final = staging / kind
        source.replace(final)
        final.chmod(0o600)
        result[kind] = {"bytes": size, "sha256": _hash(final)}
    return result


@contextmanager
def store_lock(root: Path):
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if root.is_symlink():
        raise RuntimeError("The data directory must be private.")
    lock_file = root / ".owner.lock"
    if lock_file.is_symlink():
        raise RuntimeError("Invalid ownership lock.")
    with lock_file.open("a+b") as f:
        try:
            if os.name == "nt":
                import msvcrt

                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise RuntimeError("Another process owns this service store.") from None
        yield


async def publish(work: Path, target: Path, files: dict[str, Path], cap: int) -> dict:
    """A late thread may finish hashing, but only the owning coroutine can expose results."""
    stage = asyncio.create_task(asyncio.to_thread(_stage, work, files, cap))
    try:
        result = await asyncio.shield(stage)
    except asyncio.CancelledError:
        # This only waits for local file operations, never the engine or a model.
        await asyncio.gather(stage, return_exceptions=True)
        raise
    (work / "deliver").rename(target)
    return result


def _available(path: Path, info: dict) -> bool:
    try:
        state = path.stat(follow_symlinks=False)
        return (
            not path.parent.is_symlink()
            and stat.S_ISREG(state.st_mode)
            and state.st_nlink == 1
            and state.st_size == info["bytes"]
        )
    except OSError:
        return False


class Artifacts:
    """Keep downloads alive until their final byte and withdraw invalid files across all views."""

    def __init__(self, root: Path, db: Database, cleanup: Callable[[Path], None]):
        self.root = root
        self.db = db
        self.cleanup = cleanup
        self.leases: dict[str, int] = defaultdict(int)
        self._pending: dict[str, set[Path]] = defaultdict(set)

    def retire(self, rid: str, kind: str | None = None):
        path = self.root / rid
        if kind:
            path /= kind
        if self.leases.get(rid):
            self._pending[rid].add(path)
        else:
            self.cleanup(path)

    def reconcile(self, owner: str, record: tuple[dict, dict], invalid: str | None = None) -> dict:
        task, files = record
        rid = task["id"]
        if task["artifact_state"] != "available":
            return task
        expired = task["expires_at"] <= now_iso()
        valid = (
            {}
            if expired
            else {
                name: info
                for name, info in files.items()
                if name != invalid and _available(self.root / rid / name, info)
            }
        )
        if valid == files and valid:
            return task
        state = "expired" if expired else "available" if valid else "unavailable"
        updated = self.db.update(
            rid,
            ("succeeded",),
            artifact_state=state,
            artifacts=valid,
            quality=task["quality"] if valid else None,
        )
        if updated:
            if valid:
                for name in files.keys() - valid.keys():
                    self.retire(rid, name)
            else:
                self.retire(rid)
        return self.db.read_task(owner, rid)[0]

    def get(self, owner: str, rid: str) -> dict:
        return self.reconcile(owner, self.db.read_task(owner, rid))

    async def acquire(self, owner: str, rid: str, kind: str):
        record = self.db.read_task(owner, rid)
        task = self.reconcile(owner, record)
        if task["artifact_state"] in ("expired", "unavailable"):
            raise failure("ARTIFACT_UNAVAILABLE")
        if kind not in task["available_outputs"]:
            raise missing()
        info = record[1][kind]
        path = self.root / rid / kind
        self.leases[rid] += 1
        try:
            try:
                verified = await asyncio.to_thread(_hash, path) == info["sha256"]
            except OSError:
                verified = False
            if not verified:
                # Re-read after yielding so we cannot undo a concurrent delete or sibling loss.
                self.reconcile(owner, self.db.read_task(owner, rid), invalid=kind)
                raise failure("ARTIFACT_UNAVAILABLE")
            return path, info
        except BaseException:
            self.release(rid)
            raise

    def release(self, rid: str):
        self.leases[rid] -= 1
        if self.leases[rid] == 0:
            del self.leases[rid]
            for path in self._pending.pop(rid, ()):
                self.cleanup(path)
