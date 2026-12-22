"""Streaming citation and review export. Bibliographic output never contains private data."""

from __future__ import annotations

import csv
import hashlib
import io
import os
import sys
import tempfile
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO

from .codec import CONTRACT, encode
from .errors import CatalogError
from .query import Query

if TYPE_CHECKING:
    from .catalog import Catalog

FORMATS = ("review", "bibtex", "ris", "csl-json", "csv", "jsonl")
COLUMNS = ("id", "title", "authors", "venue", "year", "track", "status", "doi", "url", "pdf_url")
TEX = {
    "\\": r"\textbackslash{}",
    "{": r"\{",
    "}": r"\}",
    "&": r"\&",
    "%": r"\%",
    "#": r"\#",
    "_": r"\_",
    "$": r"\$",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
}


def cite_key(pid: str) -> str:
    return "p" + pid.encode().hex()


def tex(value: str) -> str:
    # Preserve literal technical strings. Never turn an untrusted command into TeX.
    return "".join(TEX.get(ch, ch) for ch in value)


def bibtex(row: dict) -> bytes:
    fields = dict(
        title="{" + tex(row["title"]) + "}",
        author=" and ".join("{" + tex(name) + "}" for name in row["authors"]),
        booktitle=tex(row["venue"]),
        year=str(row["year"]),
        doi=tex(row["doi"] or ""),
        url=tex(row["url"]),
        note=row["status"] if row["status"] in ("withdrawn", "retracted") else "",
    )
    parts = [f"  {name} = {{{value}}}" for name, value in fields.items() if value]
    return ("@inproceedings{" + cite_key(row["id"]) + ",\n" + ",\n".join(parts) + "\n}\n\n").encode()


def ris(row: dict) -> bytes:
    fields = [
        ("TY", "CONF"),
        ("ID", cite_key(row["id"])),
        ("TI", row["title"]),
        *(("AU", name) for name in row["authors"]),
        ("T2", row["venue"]),
        ("PY", row["year"]),
        ("DO", row["doi"]),
        ("UR", row["url"]),
        ("N1", row["status"] if row["status"] in ("withdrawn", "retracted") else None),
    ]
    return ("".join(f"{k}  - {v}\r\n" for k, v in fields if v) + "ER  - \r\n\r\n").encode()


def csl(row: dict) -> dict:
    fields = {
        "id": cite_key(row["id"]),
        "type": "paper-conference",
        "title": row["title"],
        "author": [{"literal": name} for name in row["authors"]],
        "container-title": row["venue"],
        "issued": {"date-parts": [[row["year"]]]},
        "URL": row["url"],
    }
    if row["doi"]:
        fields["DOI"] = row["doi"]
    if row["status"] in ("withdrawn", "retracted"):
        fields["note"] = row["status"]
    return fields


def csv_line(values: Sequence) -> bytes:
    output = io.StringIO(newline="")

    def cell(value):
        if isinstance(value, list):
            value = "; ".join(value)
        if isinstance(value, str) and value.lstrip().startswith(
            ("=", "+", "-", "@", "\uff1d", "\uff0b", "\uff0d", "\uff20")
        ):
            return "'" + value
        return value

    csv.writer(output).writerow([cell(v) for v in values])
    return output.getvalue().encode()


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
    results = db._engine.execute(query)
    order = results.order
    selection = "all" if selected_ids is None else "selected"
    if selected_ids is not None:
        if (
            not isinstance(selected_ids, (list, tuple))
            or not 1 <= len(selected_ids) <= 5000
            or any(not isinstance(k, str) for k in selected_ids)
        ):
            raise CatalogError(field="selected_ids", maximum=5000)
        chosen = [db._find(pid, only_id=True) for pid in selected_ids]
        if len(set(chosen)) != len(chosen) or not set(chosen) <= set(order):
            raise CatalogError(field="selected_ids", reason="duplicate_or_outside_query")
        order = chosen
    warnings = list(results.warnings)
    inactive = [
        db._store.record(n)["id"]
        for n in order
        if db._engine.columns["status"][n] in ("withdrawn", "retracted")
    ]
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
                obj["ids"] = [db._store.record(i)["id"] for i in order]
            if reason is not None:
                obj["reason"] = reason
            yield encode(obj) + b"\n"
            return
        if format == "csl-json":
            yield b"["
        if format == "csv":
            yield csv_line(COLUMNS)
        for i, n in enumerate(order):
            row = db._store.record(n, True)
            if format == "bibtex":
                yield bibtex(row)
            elif format == "ris":
                yield ris(row)
            elif format == "jsonl":
                yield encode(row) + b"\n"
            elif format == "csl-json":
                yield (b"," if i else b"") + encode(csl(row))
            else:
                yield csv_line([row[k] for k in COLUMNS])
        if format == "csl-json":
            yield b"]\n"

    dest = None if str(output) == "-" else Path(output)

    def write_to(sink: BinaryIO) -> dict:
        length, digest = _write_stream(sink, stream())
        return dict(
            ok=True,
            **meta,
            format=format,
            records=len(order),
            total=len(results.order),
            bytes=length,
            sha256=digest,
            warnings=warnings,
            inactive_ids=inactive,
            sources=sorted(
                {db._engine.editions[db._engine.columns["edition"][n]]["key"] for n in order}
            ),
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
