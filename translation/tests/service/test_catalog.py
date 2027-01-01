"""Local-only catalog and approved publication-source behavior."""

from __future__ import annotations

import asyncio
import concurrent.futures
import gzip
import hashlib
import json
import os
import re
import threading
from collections import Counter
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from scripts import catalog_acceptance
from scripts.test_support import LocalOpenAIModel, paper_pdf

from scisvc.app import create_app
from scisvc.catalog import PaperCatalog
from scisvc.config import Settings
from scisvc.errors import ServiceError
from scisvc.models import PaperSource
from tests.service.support import configure, headers, pdf, summary, wait

PAPER = "iclr-2023--locator"
HOST = "publisher.example"
PUBLISHED = f"https://{HOST}/original.pdf"


def test_literal_probe_checks_the_actual_summary_fields_and_repeated_values(monkeypatch):
    row = dict(
        id="fixture",
        title=r"Estimates as $x\to0$",
        abstract=r"See https://papers.example/Fig9, <code>Figure2</code>, $x\to0$ and $x\to0$.",
    )
    counts = Counter()
    catalog_acceptance.check_literals(row, counts)
    assert counts == {"fields": 2, "fields_with_literals": 2, "formula": 3, "code": 1, "url": 1}
    fields = catalog_acceptance.prepare_summary(row["title"], row["abstract"])
    assert fields["title"].markers.keys().isdisjoint(fields["abstract"].markers)
    # One original occurrence still exists. Losing the other must fail
    # before a model can see the input, without printing that input.
    tokens = fields["abstract"].markers
    first = next(key for key, value in tokens.items() if value == r"$x\to0$")
    tokens[first] = r"$x\to1$"
    monkeypatch.setattr(catalog_acceptance, "prepare_summary", lambda *_: fields)
    with pytest.raises(ValueError, match=r"^Literal protection failed in fixture abstract$"):
        catalog_acceptance.check_literals(row, Counter())


def test_reader_match_uses_raw_utf16_ranges_even_for_repeated_identical_text(monkeypatch):
    title = "𝕽 $ y $ or $ y $"
    row = dict(id="fixture", title=title)
    fields = {hashlib.sha256(title.encode()).hexdigest(): [[3, 8], [12, 17]]}
    counts = Counter()
    catalog_acceptance.check_literals(row, counts, fields)
    assert counts["reader_spans"] == counts["formula"] == 2
    with pytest.raises(ValueError, match="Missing reader field"):
        catalog_acceptance.check_literals(row, Counter(), {})
    # A check based solely on the engine's matches would miss this omission.
    monkeypatch.setattr(catalog_acceptance, "FORMULA_PATTERN", re.compile(r"\$ y \$$"))
    with pytest.raises(ValueError, match="Reader formula mismatch in fixture title"):
        catalog_acceptance.check_literals(row, Counter(), fields)


def test_project_name_does_not_absorb_the_subtitle_in_the_catalog_request(monkeypatch):
    row = dict(id="fixture", title="Axis-3:Mapping scenes", abstract="See https://host/x/Axis-3.")
    counts = Counter()
    catalog_acceptance.check_literals(row, counts)
    assert counts["project_names"] == 1
    fields = catalog_acceptance.prepare_summary(row["title"], row["abstract"])
    fields["title"].markers["[[V1]]"] += ":Mapping"
    monkeypatch.setattr(catalog_acceptance, "prepare_summary", lambda *_: fields)
    with pytest.raises(ValueError, match=r"^Project name not isolated in fixture$"):
        catalog_acceptance.check_literals(row, Counter())


def write_catalog(root: Path) -> str:
    entries = []
    files = []
    for year in range(2023, 2027):
        edition = f"iclr/{year}"
        data = [
            dict(
                id=f"iclr-{year}--locator",
                title="A synthetic paper",
                url=f"https://{HOST}/record",
                pdf_url=PUBLISHED,
                status="accepted",
            ),
            dict(
                id=f"iclr-{year}-_missing",
                title="No link",
                url=f"https://{HOST}/missing",
                pdf_url=None,
                status="published",
            ),
        ]
        for state in ("withdrawn", "retracted"):
            data.append(dict(data[0], id=f"iclr-{year}-{state}", status=state))
        rows = json.dumps(data, separators=(",", ":")).encode()
        compressed = gzip.compress(rows, mtime=0)
        member = f"lookup/{edition}.json.gz"
        path = root / member
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(compressed)
        entries.append(dict(key=edition, records=len(data)))
        files.append(
            dict(
                edition=edition,
                role="locator",
                path=member,
                bytes=len(compressed),
                records=len(data),
                sha256=hashlib.sha256(compressed).hexdigest(),
                max_decoded_bytes=len(rows),
            )
        )
    manifest = json.dumps(
        dict(contract=5, records=sum(e["records"] for e in entries), editions=entries, files=files)
    ).encode()
    (root / "manifest.json").write_bytes(manifest)
    return hashlib.sha256(manifest).hexdigest()


def source(pin, pid=PAPER):
    return PaperSource(type="paper", paper_id=pid, snapshot=pin)


def test_pinned_projection_rechecks_files_and_bounds_memory(tmp_path):
    root = tmp_path / "catalog"
    pin = write_catalog(root)
    settings = Settings(
        _env_file=None, catalog_dir=root, snapshot=pin, paper_pdf_host_allowlist=HOST
    )
    catalog = PaperCatalog(settings)
    catalog.load()
    assert catalog.enabled
    for year in range(2023, 2027):
        assert (
            catalog.resolve(source(pin, PAPER.replace("2023", str(year))))["pdf_url"] == PUBLISHED
        )
        assert len(catalog._cache) <= 3
    for item, code in [
        (source(pin, "iclr-2026-_missing"), "PAPER_SOURCE_UNAVAILABLE"),
        (source(pin, "iclr-2026-withdrawn"), "PAPER_SOURCE_UNAVAILABLE"),
        (source(pin, "iclr-2026-retracted"), "PAPER_SOURCE_UNAVAILABLE"),
        (source(pin, "iclr-2026-unknown"), "PAPER_NOT_FOUND"),
        (source("a" * 64), "SNAPSHOT_MISMATCH"),
    ]:
        with pytest.raises(ServiceError) as err:
            catalog.resolve(item)
        assert err.value.code == code
    shard = root / "lookup/iclr/2023.json.gz"
    shard.write_bytes(b"X" * shard.stat().st_size)
    for call in (lambda: catalog.resolve(source(pin)), catalog.load):
        with pytest.raises(ServiceError) as err:
            call()
        assert err.value.code == "CATALOG_INTEGRITY_FAILED"
    assert not catalog.enabled


def test_catalog_mismatch_degrades_only_fetch_by_id(tmp_path):
    model = LocalOpenAIModel()
    try:
        settings, (user, _) = configure(
            tmp_path / "store",
            model,
            catalog_dir=tmp_path / "other",
            snapshot="b" * 64,
            paper_pdf_host_allowlist=HOST,
        )
        with TestClient(create_app(settings)) as client:
            caps = client.get("/v1/capabilities").json()
            assert caps["summary"] and caps["snapshot"] is None and not caps["paper_source"]
            response = client.post(
                "/v1/translations",
                headers=headers(user),
                json=pdf("", source=source("a" * 64).model_dump()),
            )
            assert response.status_code == 409 and response.json()["code"] == "SNAPSHOT_MISMATCH"
            assert not model.requests
            task = client.post("/v1/translations", headers=headers(user), json=summary()).json()
            assert wait(client, user, task["id"])["status"] == "succeeded"
    finally:
        model.close()


@pytest.mark.parametrize(
    "mode", ["redirect", "different_host", "partial", "oversize", "not_pdf", "error"]
)
async def test_operator_policy_applies_to_every_fetch_and_all_files_are_accounted_for(
    tmp_path, mode
):
    calls = []
    data = b"%PDF-1.7\nTest publication bytes"

    class BrokenStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield data
            raise httpx.ReadError("interrupted")

    class FragmentedStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield data[:2]
            yield data[2:]

    def receive(request):
        calls.append(str(request.url))
        assert "authorization" not in request.headers and "cookie" not in request.headers
        if mode == "error":
            return httpx.Response(404)
        if mode == "partial":
            return httpx.Response(200, stream=BrokenStream())
        if mode == "not_pdf":
            return httpx.Response(200, content=b"an HTML page")
        if mode == "oversize":
            return httpx.Response(200, content=b"%PDF-" + b"x" * 2048)
        if len(calls) == 1:
            return httpx.Response(
                302,
                headers={
                    "location": "/after.pdf"
                    if mode == "redirect"
                    else "https://other.example/paper.pdf",
                    "set-cookie": "public_preference=none",
                },
            )
        return httpx.Response(200, stream=FragmentedStream())

    settings = Settings(_env_file=None, max_pdf_bytes=1024, paper_pdf_host_allowlist=HOST)
    reader = PaperCatalog(settings, httpx.MockTransport(receive))
    path = tmp_path / "source.pdf"
    if mode == "redirect":
        digest, size = await reader.download({"pdf_url": PUBLISHED}, path)
        assert digest == hashlib.sha256(data).hexdigest() and size == len(data)
        assert len(calls) == 2
        assert path.read_bytes() == data
    else:
        with pytest.raises(ServiceError):
            await reader.download({"pdf_url": PUBLISHED}, path)
        assert calls == [PUBLISHED] * (3 if mode == "partial" else 1)
        assert not path.exists()


async def test_existing_destination_is_not_part_of_an_unsuccessful_transfer(tmp_path):
    settings = Settings(_env_file=None, paper_pdf_host_allowlist=HOST)
    reader = PaperCatalog(settings, httpx.MockTransport(lambda r: httpx.Response(404)))
    path = tmp_path / "source.pdf"
    path.write_bytes(b"separate file")
    with pytest.raises(ServiceError):
        await reader.download({"pdf_url": PUBLISHED}, path)
    assert path.read_bytes() == b"separate file"


@pytest.mark.engine
def test_approved_paper_by_id_does_not_block_text_and_replay_never_refetches(tmp_path):
    assets = os.environ.get("SCISVC_TEST_ASSETS")
    if not assets:
        pytest.skip("Set SCISVC_TEST_ASSETS for the engine integration test")
    root = tmp_path / "catalog"
    pin = write_catalog(root)
    calls = []
    entered, release = threading.Event(), threading.Event()
    data = paper_pdf()

    async def receive(request):
        calls.append(str(request.url))
        entered.set()
        assert await asyncio.to_thread(release.wait, 8)
        return httpx.Response(200, content=data)

    model = LocalOpenAIModel()
    try:
        settings, (user, _) = configure(
            tmp_path / "store",
            model,
            pdf_enabled=True,
            assets_dir=Path(assets),
            bwrap_path=os.environ.get("SCISVC_TEST_BWRAP"),
            catalog_dir=root,
            snapshot=pin,
            paper_pdf_host_allowlist=HOST,
        )
        app = create_app(settings, paper_transport=httpx.MockTransport(receive))
        with TestClient(app) as client:
            assert client.get("/v1/capabilities").json()["paper_source"]
            key = uuid4()
            req = pdf("", source=source(pin).model_dump())
            denied = client.post(
                "/v1/translations", headers=headers(user), json=req | {"rights_confirmed": False}
            )
            assert denied.status_code == 422 and not calls
            with concurrent.futures.ThreadPoolExecutor(2) as pool:
                future = pool.submit(
                    client.post, "/v1/translations", headers=headers(user, key), json=req
                )
                assert entered.wait(3)
                try:
                    response = pool.submit(
                        client.post, "/v1/translations", headers=headers(user), json=summary()
                    ).result(3)
                    assert response.status_code == 202
                    assert (
                        wait(client, user, response.json()["id"], timeout=3)["status"]
                        == "succeeded"
                    )
                finally:
                    release.set()
                result = future.result(10)
                assert result.status_code == 202, result.text
            rid = result.json()["id"]
            task = wait(client, user, rid, timeout=120)
            assert task["status"] == "succeeded", task
            assert task["source_sha256"] == hashlib.sha256(data).hexdigest()
            assert task["source"]["paper_id"] == PAPER and task["source"]["snapshot"] == pin
            retry = client.post("/v1/translations", headers=headers(user, key), json=req)
            assert retry.json()["id"] == rid
            assert calls == [PUBLISHED]
            # A navigation hint alone does not assert the identity of the
            # upload. An explicit catalog binding must pass before spending.
            uploaded = client.post(
                "/v1/uploads",
                headers={
                    **headers(user),
                    "Content-Type": "application/pdf",
                    "X-Rights-Confirmed": "true",
                },
                content=data,
            )
            assert uploaded.status_code == 201
            upload_id = uploaded.json()["upload_id"]
            before = len(model.requests)
            check = client.post(
                "/v1/translations",
                headers=headers(user),
                json=pdf(
                    upload_id,
                    source={
                        "type": "upload",
                        "upload_id": upload_id,
                        "reader_paper_id": PAPER,
                        "snapshot": pin,
                    },
                ),
            )
            assert check.status_code == 422
            assert check.json()["code"] == "PAPER_FILE_MISMATCH"
            assert len(model.requests) == before
            assert not list(settings.intake_root.iterdir())
    finally:
        release.set()
        model.close()


@pytest.mark.parametrize(
    ("status", "headers", "result"),
    [
        (403, {}, "PUBLISHER_ACCESS_REQUIRED"),
        (302, {"location": "/challenge?redirect=private"}, "PUBLISHER_ACCESS_REQUIRED"),
        (302, {"location": "http://publisher.example/document"}, "PUBLISHER_REDIRECT_BLOCKED"),
        (302, {"location": "https://other.example/paper"}, "PUBLISHER_REDIRECT_BLOCKED"),
        (200, {"content-type": "text/html"}, "PUBLISHER_NOT_PDF"),
        (404, {}, "PUBLISHER_NOT_FOUND"),
        (429, {"retry-after": "90"}, "PUBLISHER_RATE_LIMITED"),
    ],
)
async def test_browser_access_and_non_pdf_are_actionable_not_replayed(
    tmp_path, status, headers, result
):
    calls = []

    def receive(request):
        calls.append(request)
        return httpx.Response(status, headers=headers, content=b"private")

    reader = PaperCatalog(
        Settings(_env_file=None, paper_pdf_host_allowlist=HOST), httpx.MockTransport(receive)
    )
    path = tmp_path / "source.pdf"
    with pytest.raises(ServiceError) as err:
        await reader.download({"pdf_url": PUBLISHED}, path)
    assert err.value.code == result
    assert err.value.details == {"http_status": status, "attempts": 1}
    assert not path.exists() and len(calls) == 1 and "private" not in str(err.value)


async def test_publisher_restarts_transient_get_and_allows_pmlr_content_type(tmp_path, monkeypatch):
    attempts = []

    async def wait(attempt, retry_after):
        attempts.append((attempt, retry_after))
        return attempt < 3

    monkeypatch.setattr("scisvc.catalog.backoff", wait)

    def receive(request):
        if not attempts:
            return httpx.Response(503, headers={"Retry-After": "1"})
        return httpx.Response(
            200,
            headers={"Content-Type": "application/octet-stream"},
            content=b"%PDF-1.7 test original",
        )

    reader = PaperCatalog(
        Settings(_env_file=None, paper_pdf_host_allowlist=HOST), httpx.MockTransport(receive)
    )
    path = tmp_path / "source.pdf"
    await reader.download({"pdf_url": PUBLISHED}, path)
    assert path.read_bytes() == b"%PDF-1.7 test original"
    assert attempts == [(1, "1")]


@pytest.mark.parametrize("status", [403, 404, 503])
async def test_official_proceedings_hosts_preserve_the_file_and_stop_at_access_checks(
    tmp_path, status
):
    urls = []
    path = "/paper_files/paper/2025/file/" + "f" * 32 + "-Paper-Conference.pdf"
    primary = "https://proceedings.neurips.cc" + path
    paper = {"id": "neurips-2025-abc", "pdf_url": primary}
    settings = Settings(
        _env_file=None, paper_pdf_host_allowlist="proceedings.neurips.cc,papers.nips.cc"
    )

    def receive(req):
        assert "cookie" not in req.headers and "authorization" not in req.headers
        urls.append(str(req.url))
        if len(urls) == 1:
            return httpx.Response(status)
        return httpx.Response(200, stream=httpx.ByteStream(b"%PDF-1.7\nexample"))

    reader = PaperCatalog(settings, httpx.MockTransport(receive))
    if status == 403:
        with pytest.raises(ServiceError) as e:
            await reader.download(paper, tmp_path / "file.pdf")
        assert e.value.code == "PUBLISHER_ACCESS_REQUIRED"
        assert urls == [primary]
    else:
        await reader.download(paper, tmp_path / "file.pdf")
        assert urls == [primary, "https://papers.nips.cc" + path]
