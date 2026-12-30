"""End-of-attempt publication, independent of the hosting platform."""

import base64
import hashlib
import json
from uuid import uuid4

import httpx
import pytest

from scisvc import cloud
from scisvc.database import encode
from scisvc.publication import archive, deliver

CONTROL = {
    "result": "https://app.example.org/finish",
    "original": "https://app.example.org/claim",
    "token": "single-attempt",
}
OBJECT = "https://store.example.org/temporary"
RESULT = {"files": {"text": {"bytes": 42}}, "task": {"status": "succeeded"}}


def ack(req):
    assert req.headers["authorization"] == "Bearer " + CONTROL["token"]
    return httpx.Response(204, headers={"x-acp-received": hashlib.sha256(req.content).hexdigest()})


@pytest.mark.parametrize("failure", ["lost", "unbound", "wrong", "timeout", "redirect", "missing"])
async def test_unconfirmed_delivery_falls_back_to_the_identical_bytes_once(failure):
    writes = []

    def handle(req):
        if req.method == "POST":
            assert str(req.url) == CONTROL["result"]
            assert req.content == encode(RESULT).encode()
            if failure == "lost":
                raise httpx.ReadError("unconfirmed")
            if failure == "timeout":
                raise TimeoutError()
            if failure == "wrong":
                return httpx.Response(204, headers={"x-acp-received": "0" * 64})
            if failure == "redirect":
                return httpx.Response(307, headers={"location": "https://elsewhere.example"})
            return httpx.Response(200)
        assert req.method == "PUT" and str(req.url) == OBJECT
        assert "authorization" not in req.headers
        writes.append(req.content)
        return httpx.Response(201)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle), follow_redirects=True) as c:
        assert await deliver(c, {} if failure == "missing" else CONTROL, OBJECT, RESULT)
    assert writes == [encode(RESULT).encode()]


async def test_only_a_confirmed_reference_suppresses_the_original_upload(tmp_path):
    path = tmp_path / "source"
    data = b"%PDF-verified"
    path.write_bytes(data)
    info = {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
    requests = []

    def handle(req):
        requests.append(req.method)
        if str(req.url) == CONTROL["result"]:
            return ack(req)
        if str(req.url) == CONTROL["original"]:
            assert req.content == encode(info).encode()
            return ack(req) if len(requests) == 1 else httpx.Response(404)
        assert str(req.url) == OBJECT and req.content == data
        assert "authorization" not in req.headers
        return httpx.Response(201)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as c:
        await archive(c, CONTROL, OBJECT, path, info)
        assert await deliver(c, CONTROL, OBJECT, RESULT)
        assert requests == ["POST", "POST"]
        await archive(c, CONTROL, OBJECT, path, info)
        assert requests == ["POST", "POST", "POST", "PUT"]


async def test_summary_is_one_digest_checked_record_without_a_text_upload(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cloud, "STATE", tmp_path / "state.json")

    async def answer(*_args, **_kwargs):
        return "方法", "我们提出一种方法。", None

    monkeypatch.setattr("scisvc.execution.translate_summary", answer)
    data = {
        "id": str(uuid4()),
        "action": "translate",
        "output": {},
        "key": "temporary-test-value",
        "profile": {
            "base_url": "https://model.example.org/v1",
            "id": "local",
            "model": "test",
            "reasoning": False,
        },
        "order": {
            "source": {"type": "text", "title": "Method", "abstract": "We propose a method."},
            "provider_id": "local",
            "kind": "summary",
            "model": "test",
            "target_language": "zh-CN",
            "outputs": ["text"],
            "rights_confirmed": True,
            "limits": {"requests": 3, "input_tokens": 8192, "output_tokens": 8192, "seconds": 90},
        },
    }

    def no_transfer(_req):
        pytest.fail("Unexpected request to storage")

    async with httpx.AsyncClient(transport=httpx.MockTransport(no_transfer)) as client:
        result = await cloud.dispatch(data, client)
    assert result["task"]["status"] == "succeeded"
    assert "temporary-test-value" not in encode(result)
    info = result["files"]["text"]
    body = base64.b64decode(info["content"], validate=True)
    assert len(body) == info["bytes"] and hashlib.sha256(body).hexdigest() == info["sha256"]
    assert json.loads(body)["abstract"] == "我们提出一种方法。"


async def test_repeat_import_requires_a_fresh_download_and_full_inspection(tmp_path):
    first = b"%PDF-import"
    requested = []
    uploads = []

    class Catalog:
        async def download(self, paper, target):
            requested.append(paper["pdf_url"])
            target.write_bytes(first)
            return hashlib.sha256(first).hexdigest(), len(first)

    class Manager:
        @property
        def settings(self):
            return self

        data_dir = tmp_path

        async def upload(self, _owner, _key, chunks, size):
            body = b"".join([piece async for piece in chunks])
            assert len(body) == size
            return {"sha256": hashlib.sha256(body).hexdigest(), "pages": 1}

    def put(req):
        uploads.append(req.content)
        return httpx.Response(201)

    data = {"url": "https://example.org/p.pdf", "destination": OBJECT}
    async with httpx.AsyncClient(transport=httpx.MockTransport(put)) as c:
        prior = await cloud.import_pdf(c, Catalog(), Manager(), "reader", data)
        hit = await cloud.import_pdf(c, Catalog(), Manager(), "reader", dict(data, known=prior))
        assert hit == {**prior, "matched": True}
        assert uploads == [first]
        changed = dict(data, known=dict(prior, sha256="f" * 64))
        await cloud.import_pdf(c, Catalog(), Manager(), "reader", changed)
        assert uploads == [first, first] and requested == [data["url"]] * 3


async def test_no_durable_ack_leaves_the_terminal_record_for_the_host():
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda req: httpx.Response(403))
    ) as c:
        assert not await deliver(c, CONTROL, OBJECT, RESULT)
        assert not await deliver(c, CONTROL, None, RESULT)
