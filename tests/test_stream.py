"""A pipe does not require a writable library, working directory or OS temporary folder."""

from __future__ import annotations

import hashlib
import io
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from confpapers import Catalog, Query
from confpapers.export import FORMATS, _write_stream
from confpapers.snapshot import PIN


@pytest.fixture(scope="module")
def bundled():
    with Catalog.open(snapshot=PIN["snapshot"]) as db:
        yield db


@pytest.mark.parametrize("format", FORMATS)
def test_stdout_export_works_without_scratch_space(bundled, monkeypatch, capsysbinary, format):
    def forbidden(*_, **__):
        raise AssertionError("stdout export attempted to stage a file")

    query = Query("retrieval augmented generation")
    expected = bundled.search(query, limit=1).total
    assert expected > 50
    with monkeypatch.context() as patch:
        patch.setattr(tempfile, "TemporaryDirectory", forbidden)
        receipt = bundled.export(query, "-", format)
    out, err = capsysbinary.readouterr()
    assert err == b""
    assert receipt["records"] == expected and receipt["bytes"] == len(out)
    assert receipt["sha256"] == hashlib.sha256(out).hexdigest()
    if format == "review":
        assert json.loads(out)["query"] == query.json()
    else:
        assert len(out) > 65536


def test_write_stream_does_not_wait_for_the_full_result():
    sink = io.BytesIO()

    def produce():
        yield b"x" * 65536
        assert sink.tell() == 65536
        yield b"a"
        yield b"b"

    size, digest = _write_stream(sink, produce())
    assert size == 65538
    assert sink.getvalue().endswith(b"ab")
    assert digest == hashlib.sha256(sink.getvalue()).hexdigest()


def test_failed_sink_never_generates_a_success_receipt():
    class ShortWrite(io.BytesIO):
        def write(self, data):
            return len(data) - 1

    with pytest.raises(OSError):
        _write_stream(ShortWrite(), iter([b"a", b"b"]))


def test_failed_receipt_publication_rolls_back_only_new_file(bundled, tmp_path, monkeypatch):
    import os

    link = os.link
    dest = tmp_path / "results.jsonl"
    receipt = tmp_path / "results.jsonl.receipt.json"

    def claim(src, target):
        if Path(target) == receipt:
            receipt.write_bytes(b"somebody else's receipt")
        link(src, target)

    monkeypatch.setattr(os, "link", claim)
    from confpapers import CatalogError

    with pytest.raises(CatalogError) as error:
        bundled.export(Query("C#"), dest, "jsonl")
    assert error.value.code == "IO_ERROR"
    assert not dest.exists() and receipt.read_bytes() == b"somebody else's receipt"


@pytest.mark.parametrize("mode", ["review", "csv", "jsonl", "search"])
def test_closed_receiver_returns_one_io_error_and_the_documented_exit(mode, tmp_path):
    (tmp_path / "active").write_text(PIN["snapshot"], encoding="ascii")
    args = (
        ["search", "C#"]
        if mode == "search"
        else [
            "export",
            "C#" if mode == "review" else "retrieval augmented generation",
            "--format",
            mode,
            "--output",
            "-",
        ]
    )
    with subprocess.Popen(
        [sys.executable, "-m", "confpapers", "--root", str(tmp_path), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as proc:
        proc.stdout.close()
        status = proc.wait(timeout=40)
        diagnostic = proc.stderr.read()
    assert status == 5, (status, diagnostic[:230])
    assert json.loads(diagnostic)["error"]["code"] == "IO_ERROR"


@pytest.mark.parametrize(
    ("args", "body"),
    [
        (["export", "--output", "-", "--format", "csv", "query", "--title", "conflict"], None),
        (["export", "--output=-", "--format", "csv", "--unknown-option"], None),
        (["export", "--input", "-"], {"output": "-", "format": "csv", "query": {"years": "invalid"}}),
        (["export", "--input", "-"], {"output": "-", "format": "review", "wrong": True}),
    ],
)
def test_explicit_stdout_never_carries_argument_errors(args, body):
    result = subprocess.run(
        [sys.executable, "-m", "confpapers", *args],
        input=json.dumps(body).encode() if body else None,
        capture_output=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 2 and not result.stdout
    assert json.loads(result.stderr)["ok"] is False
