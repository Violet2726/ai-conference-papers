"""Streaming citation and review export. Bibliographic output never contains private data."""

from __future__ import annotations

import hashlib
import os
import sys
import tempfile
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from itertools import batched
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO

from paperdata.codec import CONTRACT, encode
from paperdata.errors import CatalogError
from paperdata.native import scalar

from .query import Query

if TYPE_CHECKING:
    from .catalog import Catalog

FORMATS = ("review", "bibtex", "ris", "csl-json", "csv", "jsonl")


def cite_key(pid: str) -> str:
    return scalar("cite_key", text=pid)


def _write_stream(sink: BinaryIO, chunks: Iterator[bytes]) -> tuple[int, str]:
    """Write in bounded batches without needing scratch space for a pipe."""
    size = 0
    checksum = hashlib.sha256()
    pending = bytearray()

    def send() -> None:
        nonlocal size
        if sink.write(pending) != len(pending):
            raise OSError("Incomplete export")
        checksum.update(pending)
        size += len(pending)
        pending.clear()

    for chunk in chunks:
        pending.extend(chunk)
        if len(pending) >= 64 * 1024:
            send()
    if pending:
        send()
    sink.flush()
    return size, checksum.hexdigest()


def export(
    db: Catalog,
    query: Query,
    output: str | Path,
    format: str,
    *,
    selected_ids: Sequence[str] | None = None,
    reason: str | None = None,
) -> dict:
    if format not in FORMATS:
        raise CatalogError(field="format")
    if reason is not None and (format != "review" or not isinstance(reason, str) or len(reason) > 512):
        raise CatalogError(field="reason")
    if not isinstance(output, (str, Path)) or not str(output) or "\x00" in str(output):
        raise CatalogError(field="output")
    results = db._review(query, selected_ids)
    if results["outside"] or results["duplicate"]:
        raise CatalogError(field="selected_ids", reason="duplicate_or_outside_query")
    selection = "all" if selected_ids is None else "selected"
    order = results["ordinals"]
    if selected_ids is None and format != "review":
        order = db._reader.call("rank", query=query.json())["order"]
    warnings = results["warnings"]
    inactive = [db._store.record(n)["id"] for n in results["inactive"]]
    if inactive and "INACTIVE" not in warnings:
        warnings.append("INACTIVE")
    meta = dict(
        contract=CONTRACT,
        snapshot=db.snapshot,
        query=query.json(),
        selection=selection,
        created_at=datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
    )

    def stream() -> Iterator[bytes]:
        if format == "review":
            obj = dict(kind="review", **meta)
            if selected_ids is not None:
                obj["ids"] = results["matched"]
            if reason is not None:
                obj["reason"] = reason
            yield encode(obj) + b"\n"
            return
        # Keep the output streaming and retain detail records only for one page.
        offset = 0
        for batch in batched(order, 32):
            rows = db._reader.call("records", role="details", ordinals=batch)
            yield db._reader.call(
                "format",
                encode(rows),
                format=format,
                offset=offset,
                start=offset == 0,
                end=offset + len(rows) == len(order),
            ).encode()
            offset += len(rows)
        if not order:
            yield db._reader.call("format", b"[]", format=format, start=True, end=True).encode()

    dest = None if str(output) == "-" else Path(output)

    def write_to(sink: BinaryIO) -> dict:
        length, digest = _write_stream(sink, stream())
        return dict(
            ok=True,
            **meta,
            format=format,
            records=results["count"] if selected_ids is None else len(order),
            total=results["count"],
            bytes=length,
            sha256=digest,
            warnings=warnings,
            inactive_ids=inactive,
            sources=results["sources"],
        )

    try:
        if dest is None:
            return write_to(sys.stdout.buffer)
        if not dest.name:
            raise CatalogError(field="output")
        receipt_path = dest.with_name(dest.name + ".receipt.json")
        if dest.exists() or receipt_path.exists():
            raise CatalogError(field="output", reason="already_exists")
        with tempfile.TemporaryDirectory(dir=dest.parent) as temp:
            data = Path(temp) / "data"
            with data.open("xb") as file:
                receipt = write_to(file)
            meta_file = Path(temp) / "receipt"
            meta_file.write_bytes(encode(receipt) + b"\n")
            os.link(data, dest)
            try:
                os.link(meta_file, receipt_path)
            except BaseException:
                if dest.exists() and dest.samefile(data):
                    dest.unlink()
                raise
            return receipt
    except OSError:
        raise CatalogError("IO_ERROR") from None
