"""UDP broadcast discovery responder for Teacher Server."""

from __future__ import annotations

import asyncio
import socket

from common.protocol import (
    DEFAULT_DISCOVERY_PORT,
    DEFAULT_HTTP_PORT,
    DISCOVERY_MAGIC_REQUEST,
    DISCOVERY_MAGIC_RESPONSE,
)


class _DiscoveryProtocol(asyncio.DatagramProtocol):
    def __init__(self, lab_key: str, http_port: int) -> None:
        self.lab_key = lab_key
        self.http_port = http_port
        self.transport: asyncio.DatagramTransport | None = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport  # type: ignore[assignment]

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        text = data.decode("utf-8", errors="replace").strip()
        parts = text.split("|")
        if parts[0] != DISCOVERY_MAGIC_REQUEST:
            return
        req_key = parts[1] if len(parts) > 1 else ""
        if self.lab_key and req_key != self.lab_key:
            return
        reply = f"{DISCOVERY_MAGIC_RESPONSE}|{self.lab_key}|{self.http_port}".encode("utf-8")
        if self.transport:
            self.transport.sendto(reply, addr)


async def start_discovery_server(
    lab_key: str,
    http_port: int = DEFAULT_HTTP_PORT,
    discovery_port: int = DEFAULT_DISCOVERY_PORT,
) -> asyncio.DatagramTransport:
    """Bind UDP discovery listener on 0.0.0.0:discovery_port."""
    loop = asyncio.get_running_loop()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.bind(("0.0.0.0", discovery_port))
    transport, _ = await loop.create_datagram_endpoint(
        lambda: _DiscoveryProtocol(lab_key=lab_key, http_port=http_port),
        sock=sock,
    )
    return transport
