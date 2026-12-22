"""Wire constants. All manifest sizes refer to bytes, never code points."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import re
from typing import Any

from .errors import IntegrityError

CONTRACT = 1
PAGE = 32
AUTHOR_STRIDE = 32
SHARDS = ("cards", "details", "identifiers", "postings")
ROOT_ROLES = ("catalog", "locator", "sources", "contracts", "lexicon", "facets", "titles", *SHARDS)
CARD_FIELDS = ("id", "title", "venue", "year", "authors", "track", "topic", "presentation", "status")
PAPER_FIELDS = (
    *CARD_FIELDS,
    "abstract",
    "url",
    "pdf_url",
    "doi",
    "openreview_id",
    "evidence",
    "relations",
)
DIGEST = re.compile("[0-9a-f]{64}")
RELEASE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")
SAFE_PATH = re.compile(r"(?:[a-z0-9][a-z0-9_-]*/)*[a-z0-9][a-z0-9_-]*\.jsonl?\.gz")
MAX_FILE = 64 * 1024**2
MAX_MANIFEST = 2 * 1024**2


def encode(value: Any, *, sort: bool = False) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, separators=(",", ":"), sort_keys=sort, allow_nan=False
    ).encode("utf-8")


def digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def compress(data: bytes) -> bytes:
    buffer = io.BytesIO()
    with gzip.GzipFile(fileobj=buffer, mode="wb", mtime=0, compresslevel=6, filename="") as f:
        f.write(data)
    return buffer.getvalue()


def descriptor(info: dict, role: str | None = None) -> None:
    if (
        not isinstance(info, dict)
        or info.get("role") not in ROOT_ROLES
        or (role is not None and info.get("role") != role)
        or not isinstance(info.get("path"), str)
        or not SAFE_PATH.fullmatch(info["path"])
        or not isinstance(info.get("sha256"), str)
        or not DIGEST.fullmatch(info["sha256"])
        or any(
            type(info.get(k)) is not int or not 0 < info[k] <= MAX_FILE
            for k in ("bytes", "max_decoded_bytes", "records")
        )
    ):
        raise IntegrityError(role or "manifest")


def decode(info: dict, raw: bytes) -> bytes:
    import zlib

    if len(raw) != info["bytes"] or digest(raw) != info["sha256"]:
        raise IntegrityError(info["role"])
    try:
        obj = zlib.decompressobj(16 + zlib.MAX_WBITS)
        data = obj.decompress(raw, info["max_decoded_bytes"] + 1)
    except zlib.error:
        raise IntegrityError(info["role"]) from None
    if len(data) != info["max_decoded_bytes"] or not obj.eof or obj.unused_data or obj.unconsumed_tail:
        raise IntegrityError(info["role"])
    return data
