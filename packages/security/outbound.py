"""
Outbound HTTP for addresses that come from customers (connector base URLs, token URLs).

Without this check a customer could point a connector at the server's own network, for
example at the cloud metadata service, and read the reply (SSRF).
"""

import asyncio
import ipaddress
import socket
from typing import List

import httpx

from packages.config.settings import settings


class OutboundUrlError(ValueError):
    """The address may not be called from this server."""


def _allowed_private_hosts() -> set:
    return {h.strip().lower() for h in settings.connector_private_hosts.split(",") if h.strip()}


async def _resolve(host: str, port: int) -> List[str]:
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError):
        raise OutboundUrlError(f"Host '{host}' could not be found.") from None
    return [info[4][0] for info in infos]


async def resolve_public_address(url: httpx.URL) -> str:
    """Return an IP address for the URL's host, or raise if any of its addresses is internal."""
    if url.scheme != "https" and not (url.scheme == "http" and not settings.is_production):
        raise OutboundUrlError("Only https:// addresses are allowed.")
    host = url.host.lower()
    if not host:
        raise OutboundUrlError("The address has no host name.")
    addresses = await _resolve(host, url.port or (443 if url.scheme == "https" else 80))
    if host not in _allowed_private_hosts():
        for address in addresses:
            ip = ipaddress.ip_address(address.split("%")[0])
            ip = getattr(ip, "ipv4_mapped", None) or ip
            if not ip.is_global or ip.is_multicast:
                raise OutboundUrlError(f"Host '{host}' is on a private network and cannot be called.")
    return addresses[0]


class PublicOnlyTransport(httpx.AsyncHTTPTransport):
    """
    Connects only to public addresses.

    The request is sent to the very address that was checked, so a DNS answer that changes
    between the check and the connection cannot redirect it.
    """

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        address = await resolve_public_address(request.url)
        request.extensions = {**request.extensions, "sni_hostname": host}
        request.url = request.url.copy_with(host=address)
        return await super().handle_async_request(request)


def public_http_client(timeout: float = 30.0) -> httpx.AsyncClient:
    """HTTP client for customer-supplied addresses. Redirects are not followed."""
    return httpx.AsyncClient(timeout=timeout, transport=PublicOnlyTransport(), follow_redirects=False)
