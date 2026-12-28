"""Registered destinations keep separate, explicit resolution policies."""

import socket

import httpx
import pytest
from pydantic import ValidationError

from scisvc.config import ProviderProfile, Settings
from scisvc.errors import ServiceError
from scisvc.models import SummaryRequest
from scisvc.provider.gateway import make_client
from scisvc.security import PinnedTransport, _address, authorized

HTTPS = "https://model.example/v1"
FAKE4 = "198.18.17.2"
FAKE6 = "2001:2::a4"


def _reply(monkeypatch, *addresses):
    def resolve(host, port, type):
        return [(None, None, None, None, (value, port)) for value in addresses]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)


def _registry(**options):
    return ProviderProfile(id="lab", label="Lab", models=["sample"], **options)


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost/v1",
        "https://127.0.0.1/v1",
        "https://example.localhost",
        "https://198.18.17.2/v1",
    ],
)
def test_opt_in_requires_https_hostname(url):
    with pytest.raises(ValidationError):
        _registry(base_url=url, synthetic_dns=True)


@pytest.mark.parametrize(
    "answers",
    [
        [],
        ["10.0.0.2"],
        ["::1"],
        ["127.0.0.2"],
        ["192.0.2.12"],
        [FAKE4, "10.1.1.1"],
        [FAKE6, "8.8.8.8"],
        ["8.8.8.8", "127.0.0.1"],
    ],
)
def test_disallow_private_or_mixed_answers(monkeypatch, answers):
    _reply(monkeypatch, *answers)
    with pytest.raises(ServiceError) as denied:
        _address("model.example", 443, local=True, synthetic_dns=True)
    assert denied.value.code == "EGRESS_DENIED"


def test_loopback_is_a_literal_operator_choice():
    assert _address("localhost", 8080, local=True) == "127.0.0.1"
    assert _address("127.0.0.1", 8080, local=True) == "127.0.0.1"
    assert _address("::1", 8080, local=True) == "::1"


async def test_publisher_and_default_profiles_reject_tunnel_addresses(monkeypatch):
    _reply(monkeypatch, FAKE4, FAKE6)
    with pytest.raises(ServiceError):
        _address("model.example", 443, local=True)
    async with PinnedTransport(hosts=["model.example"], synthetic_dns=True) as transport:
        with pytest.raises(ServiceError) as error:
            await transport.handle_async_request(httpx.Request("GET", HTTPS + "/paper.pdf"))
        assert error.value.code == "EGRESS_DENIED"


async def test_registered_model_pins_one_address_and_keeps_the_tls_name(monkeypatch):
    _reply(monkeypatch, FAKE6, FAKE4)

    async def capture(self, request):
        assert request.url.host == FAKE4
        assert request.headers["host"] == "model.example"
        assert request.extensions["sni_hostname"] == "model.example"
        assert request.headers["accept-encoding"] == "identity"
        return httpx.Response(200, json={})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", capture)
    registered = _registry(base_url=HTTPS, synthetic_dns=True)
    assert "synthetic_dns" not in registered.public()
    settings = Settings(_env_file=None, providers=[registered])
    request = SummaryRequest(
        kind="summary",
        source={"type": "text", "title": "Some title"},
        provider_id="lab",
        model="sample",
        rights_confirmed=True,
        outputs=["text"],
        target_language="zh-CN",
        limits=dict(requests=1, input_tokens=4000, output_tokens=256, seconds=15),
    )
    profile, _ = authorized(settings, request, None)
    async with make_client(profile) as client:
        assert (await client.post("chat/completions", json={})).status_code == 200
        with pytest.raises(ServiceError):
            await client.post("https://other.example/v1/chat/completions", json={})
