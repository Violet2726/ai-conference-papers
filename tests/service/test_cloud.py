"""Cloud entry: no operator capabilities or untrusted provider responses cross the boundary."""

import socket

import httpx
import pytest
from pydantic import SecretStr

from scisvc.cloud import dispatch, profile
from scisvc.errors import ServiceError
from scisvc.provider.gateway import ModelGateway, list_models
from scisvc.provider.profile import ProviderInput
from scisvc.security import PinnedTransport

PROFILE = {"base_url": "https://api.example.org/v1", "model": "a", "id": "test", "reasoning": False}
KEY = "test-for-isolation"
P = ProviderInput(model="a", api_key=SecretStr(KEY), base_url=PROFILE["base_url"])


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:8000",
        "https://127.0.0.1",
        "https://[::1]",
        "https://127.1",
        "https://localhost",
        "https://x.localhost",
        "https://x.internal",
        "https://a.b:80",
        "https://legal.org@evil.org",
        "https://legal.org#fragment",
        "https://legal.org/?q",
        "https://legal.org/%2e%2e/x",
        "https://legal.org/../x",
        "https://foo.test/chat/completions",
    ],
)
def test_no_local_or_ambiguous_profile(url):
    with pytest.raises((ValueError, ServiceError)):
        profile(dict(PROFILE, base_url=url), KEY)


async def test_no_synthetic_dns_or_mixed_answers(monkeypatch):
    item = profile(dict(PROFILE, synthetic_dns=True, requires_key=False), KEY)
    assert not item.synthetic_dns and item.requires_key
    for ip in ["192.168.1.1", "127.0.0.1", "::1", "169.254.169.254", "198.18.0.1", "fc00::2"]:
        monkeypatch.setattr(
            socket,
            "getaddrinfo",
            lambda *_a, address=ip, **_k: [
                (None, None, None, None, (x, 443)) for x in ["1.1.1.1", address]
            ],
        )
        async with PinnedTransport(api_base=item.base_url) as transport:
            with pytest.raises(ServiceError, match=".*") as exc:
                await transport.handle_async_request(
                    httpx.Request("POST", item.base_url + "/chat/completions")
                )
            assert exc.value.code == "EGRESS_DENIED"


async def test_discovery_is_opt_in_pinned_and_filtered(monkeypatch):
    calls = []

    async def handler(self, req):
        calls.append(req)
        return httpx.Response(
            200, json={"data": [{"id": "b"}, {"id": "a"}, {"id": "b"}, {"id": KEY}, {}]}
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handler)
    monkeypatch.setattr(
        socket, "getaddrinfo", lambda *a, **k: [(None, None, None, None, ("1.1.1.1", 443))]
    )
    assert await list_models(P) == ["a", "b"]
    assert len(calls) == 1 and calls[0].method == "GET"
    assert str(calls[0].url) == "https://1.1.1.1/v1/models"
    assert calls[0].extensions["sni_hostname"] == "api.example.org"
    assert calls[0].headers["authorization"] == "Bearer " + KEY
    for discovery, method, path in [
        (False, "GET", "models"),
        (True, "POST", "chat/completions"),
        (True, "GET", "other"),
    ]:
        async with PinnedTransport(api_base=P.base_url, list_models=discovery) as transport:
            with pytest.raises(ServiceError):
                await transport.handle_async_request(httpx.Request(method, P.base_url + "/" + path))
    assert len(calls) == 1


async def test_upstream_redirect_and_secret_echo_are_not_forwarded(monkeypatch):
    calls = []

    async def redirect(self, req):
        calls.append(req)
        if req.method == "GET":
            return httpx.Response(302, headers={"Location": "https://example.net"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "row: " + KEY}}]})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", redirect)
    monkeypatch.setattr(
        socket, "getaddrinfo", lambda *a, **k: [(None, None, None, None, ("1.1.1.1", 443))]
    )
    data = {"action": "models", "profile": PROFILE, "key": KEY}
    async with httpx.AsyncClient() as client:
        result = await dispatch(data, client)
    assert result == {"code": "PROVIDER_REQUEST_REJECTED"} and "key" not in data
    async with ModelGateway(P) as gateway:
        with pytest.raises(ServiceError) as exc:
            await gateway.complete([{"role": "user", "content": "hello"}], request_kind="summary")
        assert KEY not in str(exc.value)
    assert len(calls) == 2


async def test_original_precedes_extraction(tmp_path):
    import hashlib

    from scisvc.cloud import _CloudCatalog
    from scisvc.config import Settings

    original = b"%PDF-1.7 full original bytes"
    transport = httpx.MockTransport(lambda req: httpx.Response(200, content=original))
    cfg = Settings(_env_file=None, data_dir=tmp_path, paper_pdf_host_allowlist="docs.example.org")
    catalog = _CloudCatalog(cfg, transport)
    workspace = tmp_path / "work.pdf"
    checksum, size = await catalog.download(
        {"pdf_url": "https://docs.example.org/paper.pdf"}, workspace
    )
    workspace.write_bytes(b"%PDF-1.7 re-rendered selection")
    assert catalog.original.read_bytes() == original
    assert (checksum, size) == (hashlib.sha256(original).hexdigest(), len(original))
