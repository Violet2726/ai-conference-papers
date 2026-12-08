import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit

from scisvc.config import Settings
from scisvc.errors import ServiceError

# Managed egress DNS can map public domains to these reserved proxy addresses.
_EGRESS_PROXY_NETWORKS = (
    ipaddress.ip_network("198.18.0.0/15"),
    ipaddress.ip_network("2001:2::/48"),
)


def _is_public_egress_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return address.is_global or any(address in network for network in _EGRESS_PROXY_NETWORKS)


def _host_matches(host: str, allowlist: list[str]) -> bool:
    return host in allowlist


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
            if not _is_public_egress_address(ipaddress.ip_address(address)):
                return False
        except ValueError:
            return False
    return True


def _resolved_addresses_are_private(host: str, port: int) -> bool:
    try:
        records = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        return False
    if not records:
        return False
    for record in records:
        try:
            address = ipaddress.ip_address(record[4][0].split("%", 1)[0])
        except ValueError:
            return False
        if (
            not address.is_private
            or address.is_unspecified
            or address.is_multicast
            or address.is_reserved
        ):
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
    private_allowed = settings.allow_private_provider_urls
    if parsed.scheme == "http":
        try:
            is_private = private_allowed and await asyncio.wait_for(
                asyncio.to_thread(_resolved_addresses_are_private, host, port), timeout=4
            )
        except TimeoutError:
            is_private = False
        if not is_private:
            raise ServiceError(
                "PROVIDER_URL_NOT_ALLOWED",
                "HTTP is allowed only for resolvable self-hosted private endpoints.",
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
        or parsed.fragment
    ):
        raise ServiceError(
            "PAPER_SOURCE_UNAVAILABLE", "The paper source URL is not an approved HTTPS URL.", 422
        )
    host = parsed.hostname.rstrip(".").lower()
    try:
        port = parsed.port
    except ValueError:
        port = -1
    if port not in {None, 443}:
        raise ServiceError(
            "PAPER_SOURCE_UNAVAILABLE",
            "The paper PDF URL must use the standard HTTPS port.",
            422,
        )
    if not _host_matches(host, allowed_hosts):
        raise ServiceError(
            "PAPER_SOURCE_UNAVAILABLE", "The paper PDF host is not allowlisted.", 422
        )
    return url


async def validate_download_destination(url: str) -> str:
    """Re-check the resolved address for each allowlisted source URL and redirect."""
    parsed = urlsplit(url)
    host = (parsed.hostname or "").rstrip(".").lower()
    try:
        port = parsed.port or 443
    except ValueError:
        raise ServiceError(
            "PAPER_SOURCE_UNAVAILABLE", "The paper PDF URL has an invalid port.", 422
        ) from None
    try:
        public = await asyncio.wait_for(
            asyncio.to_thread(_resolved_addresses_are_public, host, port), timeout=4
        )
    except TimeoutError:
        public = False
    if not public:
        raise ServiceError(
            "PAPER_SOURCE_UNAVAILABLE",
            "The paper PDF host did not resolve exclusively to public addresses.",
            403,
        )
    return url
