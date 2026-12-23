"""Checks addresses that users type in, so the server cannot be used to reach its own network."""

import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit

from app.errors import SDLCError


async def check_url(url: str, allow_private: bool) -> None:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
        raise SDLCError(f"Not a valid address: {url!r}")
    if allow_private:
        return
    if parts.scheme != "https":
        raise SDLCError("The address must start with https://")
    try:
        found = await asyncio.get_running_loop().getaddrinfo(parts.hostname, parts.port or 443, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise SDLCError(f"Cannot find the server {parts.hostname}") from exc
    if not all(ipaddress.ip_address(item[4][0].split("%")[0]).is_global for item in found):
        raise SDLCError("Only the owner can connect servers on a private network.")
