"""Restrict outbound traffic to operator policy and preserve the HTTPS hostname when dialing."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit

import httpx
from pydantic import SecretStr

from scisvc.config import Settings, origin, supports_synthetic_dns
from scisvc.errors import ServiceError
from scisvc.models import Limits, TranslationOptions
from scisvc.provider.profile import ProviderInput


def authorized(
    settings: Settings, request: TranslationOptions, credential: str | None
) -> tuple[ProviderInput, Limits]:
    profile = next((p for p in settings.providers if p.id == request.provider_id), None)
    if profile is None or request.model not in profile.models:
        raise ServiceError(
            "MODEL_NOT_ALLOWED", "Choose a provider and model listed in your session.", 403
        )
    if profile.requires_key and not credential:
        raise ServiceError(
            "PROVIDER_KEY_REQUIRED", "A provider key is required for this model.", 422
        )
    if credential is not None and (
        not profile.requires_key
        or len(credential) > 8192
        or not credential.isascii()
        or not credential.isprintable()
        or credential != credential.strip()
    ):
        raise ServiceError("INVALID_PROVIDER_KEY", "Check the key and provider configuration.", 422)
    supplied = request.limits
    caps = [v for v in (supplied.max_cost_usd, settings.max_cost_usd) if v is not None]
    if caps and profile.input_usd_per_million_tokens is None:
        raise ServiceError(
            "COST_UNAVAILABLE", "The provider does not have registered token prices.", 422
        )
    limits = Limits(
        requests=min(
            settings.max_model_requests,
            supplied.requests,
            3 if request.kind == "summary" else supplied.requests,
        ),
        input_tokens=min(settings.max_input_tokens, supplied.input_tokens),
        output_tokens=min(settings.max_output_tokens, supplied.output_tokens),
        seconds=min(settings.max_task_seconds, supplied.seconds),
        max_cost_usd=min(caps) if caps else None,
    )
    config = profile.model_dump(exclude={"id", "label", "models", "requires_key"})
    config["timeout_seconds"] = max(5, min(limits.seconds, profile.timeout_seconds))
    return ProviderInput(
        **config,
        model=request.model,
        api_key=SecretStr(credential or ""),
        max_model_requests=limits.requests,
        max_prompt_tokens=limits.input_tokens,
        max_completion_tokens=limits.output_tokens,
        max_cost_usd=limits.max_cost_usd,
    ), limits


def validate_download_url(url: str, allowed_hosts: list[str]) -> str:
    try:
        parsed = urlsplit(url)
        if (
            parsed.scheme == "https"
            and parsed.hostname in allowed_hosts
            and parsed.port in (443, None)
            and not parsed.fragment
            and parsed.username is None
            and parsed.password is None
            and "\\" not in url
            and not any(c.isspace() for c in url)
        ):
            return url
    except ValueError:
        pass
    raise ServiceError(
        "PAPER_SOURCE_UNAVAILABLE", "The registered publication link is unavailable.", 422
    )


# Some operator-managed DNS tunnels return addresses from the IANA
# benchmarking ranges for all external names. This mode applies only to
# one registered HTTPS model endpoint. It never changes publisher policy.
_SYNTHETIC = (ipaddress.ip_network("198.18.0.0/15"), ipaddress.ip_network("2001:2::/48"))


def _address(host: str, port: int, *, local: bool, synthetic_dns: bool = False) -> str:
    if local and host == "localhost":
        return "127.0.0.1"
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if local and literal is not None and literal.is_loopback:
        return str(literal)
    try:
        addresses = [
            ipaddress.ip_address(r[4][0])
            for r in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        ]
    except (OSError, ValueError):
        addresses = []
    public = all(a.is_global and not a.is_multicast and not a.is_reserved for a in addresses)
    tunnel = (
        local
        and synthetic_dns
        and port == 443
        and literal is None
        and all(any(a in prefix for prefix in _SYNTHETIC) for a in addresses)
    )
    if not addresses or not (public or tunnel):
        raise ServiceError(
            "EGRESS_DENIED", "The selected destination is unavailable under the local policy.", 403
        )
    return str(next((a for a in addresses if a.version == 4), addresses[0]))


class PinnedTransport(httpx.AsyncHTTPTransport):
    """Resolve once, use that IP for the connection and the requested name for TLS/Host."""

    def __init__(
        self,
        *,
        api_base: str | None = None,
        hosts: list[str] | None = None,
        synthetic_dns: bool = False,
        list_models: bool = False,
    ):
        self.list_models = list_models
        self.synthetic_dns = bool(synthetic_dns and api_base and supports_synthetic_dns(api_base))
        super().__init__(
            retries=0,
            trust_env=False,
            # A gateway is private to one job and one exact endpoint. Allow
            # sequential completions to share its TLS connection. Publisher
            # redirects can change the server name on the same IP and never pool.
            limits=httpx.Limits(
                max_connections=8,
                max_keepalive_connections=1 if api_base else 0,
                keepalive_expiry=15,
            ),
        )
        self.api_base = api_base
        self.hosts = hosts or []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        remote = str(request.url)
        if self.api_base is not None:
            method, path = ("GET", "/models") if self.list_models else ("POST", "/chat/completions")
            if remote != self.api_base.rstrip("/") + path or request.method != method:
                raise ServiceError("EGRESS_DENIED", "No provider redirection is permitted.", 403)
            origin(self.api_base, base=True)
        else:
            validate_download_url(remote, self.hosts)
        name = request.url.host
        address = await asyncio.to_thread(
            _address,
            name,
            request.url.port or (443 if request.url.scheme == "https" else 80),
            local=self.api_base is not None,
            synthetic_dns=self.synthetic_dns,
        )
        headers = {
            k: v
            for k, v in request.headers.items()
            if k.lower()
            in {"host", "accept", "content-type", "content-length", "user-agent", "authorization"}
        }
        if not self.api_base:
            headers.pop("authorization", None)
        headers["accept-encoding"] = "identity"
        pinned = httpx.Request(
            request.method,
            request.url.copy_with(host=address),
            headers=headers,
            stream=request.stream,
            extensions={**request.extensions, "sni_hostname": name},
        )
        return await super().handle_async_request(pinned)
