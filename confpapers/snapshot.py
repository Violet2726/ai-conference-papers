"""A read session pins one immutable manifest. No read operation performs network I/O."""

from __future__ import annotations

import json
import os
from collections import Counter, OrderedDict
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from .codec import (
    CONTRACT,
    DIGEST,
    MAX_MANIFEST,
    PAGE,
    RELEASE,
    ROOT_ROLES,
    SHARDS,
    decode,
    descriptor,
    digest,
)
from .errors import CatalogError, IntegrityError

BUNDLED = Path(__file__).resolve().parent / "data"
PIN = json.loads(BUNDLED.with_name("pin.json").read_bytes())
WITHDRAWN = frozenset(json.loads(BUNDLED.with_name("withdrawn.json").read_bytes())["snapshots"])


def home(root: str | Path | None) -> Path:
    return Path(
        root or os.environ.get("CONFPAPERS_HOME") or Path.home() / ".local" / "share" / "confpapers"
    )


def check_snapshot(snapshot: str) -> None:
    if not isinstance(snapshot, str) or not DIGEST.fullmatch(snapshot):
        raise CatalogError(field="snapshot")
    if snapshot in WITHDRAWN:
        raise CatalogError("SNAPSHOT_WITHDRAWN")


def locate(root: str | Path | None, snapshot: str | None) -> tuple[Path, str]:
    base = home(root)
    if snapshot is not None:
        check_snapshot(snapshot)
    if root is not None and (base / "manifest.json").is_file():
        if snapshot is None:
            raise CatalogError(field="snapshot", reason="direct_directory_requires_pin")
        return base, snapshot
    if snapshot is None:
        try:
            snapshot = (base / "active").read_text(encoding="ascii").strip()
        except FileNotFoundError:
            if root is None and not os.environ.get("CONFPAPERS_HOME"):
                return BUNDLED, PIN["snapshot"]
            raise CatalogError("SNAPSHOT_MISSING") from None
        except (UnicodeError, OSError):
            raise IntegrityError("active") from None
        if not DIGEST.fullmatch(snapshot):
            raise IntegrityError("active")
    path = base / "snapshots" / snapshot
    if snapshot == PIN["snapshot"] and not path.exists():
        return BUNDLED, snapshot
    return path, snapshot


def _validate_manifest(value: dict) -> None:
    if (
        not isinstance(value, dict)
        or type(value.get("contract")) is not int
        or value["contract"] != CONTRACT
    ):
        raise CatalogError("CONTRACT_UNSUPPORTED")
    try:
        size = value["records"]
        if (
            type(size) is not int
            or not 0 < size <= 2_000_000
            or value["page_size"] != PAGE
            or not RELEASE.fullmatch(value["release"])
        ):
            raise IntegrityError()
        editions = value["editions"]
        names = {e["key"] for e in editions}
        if len(names) != len(editions) or sum(e["records"] for e in editions) != size:
            raise IntegrityError()
        if any(
            type(e["records"]) is not int
            or e["records"] < 1
            or e["year"] != int(e["key"].split("/")[1])
            or not 0 <= e["coverage"]["abstract"] <= e["records"]
            for e in editions
        ):
            raise IntegrityError()
        paths = set()
        files = value["files"]
        for entry in files:
            descriptor(entry)
            if entry["path"] in paths:
                raise IntegrityError()
            paths.add(entry["path"])
        counts = Counter(f["role"] for f in files)
        for role in ROOT_ROLES:
            if role == "locator":
                if (
                    counts[role] != len(names)
                    or {f["edition"] for f in files if f["role"] == role} != names
                ):
                    raise IntegrityError(role)
            elif counts[role] != 1:
                raise IntegrityError(role)
    except (KeyError, ValueError, TypeError, IndexError, AttributeError):
        raise IntegrityError() from None


def parse_manifest(data: bytes, snapshot: str) -> dict:
    if len(data) > MAX_MANIFEST or digest(data) != snapshot:
        raise IntegrityError()
    try:
        value = json.loads(data)
    except (ValueError, RecursionError):
        raise IntegrityError() from None
    _validate_manifest(value)
    return value


def read_file(root: Path, relative: str, limit: int, role: str) -> bytes:
    path = root / relative
    try:
        # The manifest path grammar disallows traversal. lstat only the finite chain
        # below this root, avoiding two Windows handle walks for each of 6,583 files.
        if (
            path.is_symlink()
            or path.is_junction()
            or any(
                parent.is_symlink() or parent.is_junction()
                for parent in path.parents[: len(Path(relative).parts) - 1]
            )
        ):
            raise IntegrityError(role)
        with path.open("rb") as f:
            data = f.read(limit + 1)
    except FileNotFoundError:
        raise CatalogError(
            "SNAPSHOT_MISSING" if role == "manifest" else "DATA_INCOMPLETE", role=role
        ) from None
    except (OSError, RuntimeError):
        raise CatalogError("IO_ERROR", role=role) from None
    if len(data) > limit:
        raise IntegrityError(role)
    return data


class Store:
    def __init__(self, path: Path, snapshot: str):
        check_snapshot(snapshot)
        self.root = path
        self.snapshot = snapshot
        raw = read_file(path, "manifest.json", MAX_MANIFEST, "manifest")
        self.manifest = parse_manifest(raw, snapshot)
        self.files = {f["role"]: f for f in self.manifest["files"] if f["role"] != "locator"}
        self.size = self.manifest["records"]
        self._directories: dict[str, list[dict]] = {}
        self._cache: OrderedDict[str, tuple[int, Any]] = OrderedDict()
        self._decoded = 0

    def clear(self) -> None:
        self._cache.clear()
        self._directories.clear()
        self._decoded = 0

    def read(self, info: dict, *, cache: bool = True) -> Any:
        path = info["path"]
        if cache and path in self._cache:
            self._cache.move_to_end(path)
            return self._cache[path][1]
        role = info["role"]
        raw = read_file(self.root, path, info["bytes"], role)
        data = decode(info, raw)
        try:
            value = json.loads(data)
            if not isinstance(value, (list, dict)) or len(value) != info["records"]:
                raise IntegrityError(role)
        except (ValueError, RecursionError):
            raise IntegrityError(role) from None
        if cache and len(data) <= 12 * 1024 * 1024:
            while self._cache and self._decoded + len(data) > 12 * 1024 * 1024:
                self._decoded -= self._cache.popitem(last=False)[1][0]
            self._cache[path] = (len(data), value)
            self._decoded += len(data)
        return value

    def directory(self, role: str) -> list[dict]:
        if role not in self._directories:
            items = self.read(self.files[role], cache=False)
            if not isinstance(items, list):
                raise IntegrityError(role)
            previous = ""
            buckets = set()
            for i, item in enumerate(items):
                descriptor(item, role)
                if role in ("cards", "details") and item["records"] != min(PAGE, self.size - i * PAGE):
                    raise IntegrityError(role)
                if role == "identifiers":
                    n = item.get("bucket")
                    if type(n) is not int or not 0 <= n < 256 or n in buckets:
                        raise IntegrityError(role)
                    buckets.add(n)
                if role == "postings":
                    first, last = item.get("first"), item.get("last")
                    if (
                        not isinstance(first, str)
                        or not isinstance(last, str)
                        or not first
                        or first < previous
                        or first > last
                    ):
                        raise IntegrityError(role)
                    previous = last
            if role in ("cards", "details") and sum(item["records"] for item in items) != self.size:
                raise IntegrityError(role)
            self._directories[role] = items
        return self._directories[role]

    def records(self) -> Iterator[dict]:
        """Read each canonical record once without retaining decoded pages."""
        for info in self.directory("details"):
            yield from self.read(info, cache=False)

    def record(self, n: int, full: bool = False) -> dict:
        role = "details" if full else "cards"
        if type(n) is not int or not 0 <= n < self.size:
            raise IntegrityError(role)
        page = self.read(self.directory(role)[n // PAGE])
        if not isinstance(page, list) or not isinstance(page[n % PAGE], dict):
            raise IntegrityError(role)
        return page[n % PAGE]

    def find(self, key: str) -> list[int]:
        bucket = int(digest(key.encode())[:2], 16)
        for info in self.directory("identifiers"):
            if info["bucket"] == bucket:
                value = self.read(info).get(key, [])
                ids = value if isinstance(value, list) else [value]
                if any(type(i) is not int or i < 0 or i >= self.size for i in ids):
                    raise IntegrityError("identifiers")
                return ids
        return []

    def inventory(self) -> dict[str, dict]:
        entries = self.manifest["files"] + [block for role in SHARDS for block in self.directory(role)]
        paths = {f["path"]: f for f in entries}
        if len(paths) != len(entries):
            raise IntegrityError("paths")
        return paths
