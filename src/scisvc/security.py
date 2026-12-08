import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit

from scisvc.config import Settings
from scisvc.errors import ServiceError


def _host_matches(host: str, allowlist: list[str]) -> bool:
    return any(host == allowed or host.endswith("." + allowed) for allowed in allowlist)


def _resolved_addresses_are_public(host: str, port: int) -> bool:
    try:
        records = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        return False
    if not records:
        return False
    for record in records:
        address = record[4][0].split("%", 1)[0]
        try:
            if not ipaddress.ip_address(address).is_global:
                return False
        except ValueError:
            return False
    return True


async def validate_provider_url(base_url: str, settings: Settings) -> str:
    parsed = urlsplit(base_url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ServiceError("INVALID_PROVIDER_URL", "Use an http(s) provider base URL.", 422)
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ServiceError(
            "INVALID_PROVIDER_URL",
            "The base URL cannot contain credentials, a query, or a fragment.",
            422,
        )
    if parsed.path.rstrip("/").endswith("/chat/completions"):
        raise ServiceError(
            "INVALID_PROVIDER_URL",
            "Enter the API base URL, not the chat-completions endpoint.",
            422,
        )

    try:
        host = parsed.hostname.rstrip(".").lower()
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError:
        raise ServiceError(
            "INVALID_PROVIDER_URL", "The provider URL contains an invalid port.", 422
        ) from None
    private_allowed = (
        settings.deployment_mode == "self_hosted" and settings.allow_private_provider_urls
    )
    if settings.deployment_mode == "hosted":
        if parsed.scheme != "https":
            raise ServiceError(
                "PROVIDER_URL_NOT_ALLOWED", "Hosted mode requires HTTPS model endpoints.", 403
            )
        if not settings.provider_hosts or not _host_matches(host, settings.provider_hosts):
            raise ServiceError(
                "PROVIDER_URL_NOT_ALLOWED",
                "This model endpoint is not allowlisted by the service operator.",
                403,
            )

    if parsed.scheme == "http" and not private_allowed:
        raise ServiceError(
            "PROVIDER_URL_NOT_ALLOWED",
            "HTTP is allowed only for explicitly enabled self-hosted private endpoints.",
            403,
        )

    if not private_allowed:
        try:
            public = await asyncio.wait_for(
                asyncio.to_thread(_resolved_addresses_are_public, host, port), timeout=4
            )
        except TimeoutError as exc:
            raise ServiceError(
                "PROVIDER_URL_UNAVAILABLE", "Provider host resolution timed out.", 422
            ) from exc
        if not public:
            raise ServiceError(
                "PROVIDER_URL_NOT_ALLOWED",
                "Provider host must resolve only to public IP addresses.",
                403,
            )
    return base_url.rstrip("/")


def validate_download_url(url: str, allowed_hosts: list[str]) -> str:
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise ServiceError(
            "PAPER_SOURCE_UNAVAILABLE", "The paper source URL is not an approved HTTPS URL.", 422
        )
    host = parsed.hostname.rstrip(".").lower()
    if not _host_matches(host, allowed_hosts):
        raise ServiceError(
            "PAPER_SOURCE_UNAVAILABLE", "The paper PDF host is not allowlisted.", 422
        )
    return url
