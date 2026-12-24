"""First connection from a single, user-selected controller on the home LAN."""

from __future__ import annotations

import asyncio
from ipaddress import IPv4Address, IPv4Network

from .local import OPENING_QUERY
from .protocol import Decoder, FrameError

LAN_RANGES = tuple(IPv4Network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def validate_addresses(host: str, remote_host: str) -> None:
    """Require concrete IPv4 addresses. Loopback is reserved for local tests."""
    local, peer = IPv4Address(host), IPv4Address(remote_host)
    if local.is_loopback and peer.is_loopback:
        return
    if local == peer or not all(any(ip in net for net in LAN_RANGES) for ip in (local, peer)):
        raise ValueError("Two different LAN IPv4 addresses are required")


async def identify(host: str, remote_host: str, port: int, *, timeout: float = 180) -> str:
    """Read one controller identifier in memory. Do not save a stream or send settings."""
    validate_addresses(host, remote_host)
    result = asyncio.get_running_loop().create_future()
    clients: set[asyncio.Task] = set()

    async def receive(reader, writer):
        try:
            writer.write(OPENING_QUERY)
            async with asyncio.timeout(10):
                await writer.drain()
                decoder = Decoder()
                while data := await reader.read(4104):
                    frames = decoder.feed(data)
                    if decoder.discarded:
                        return
                    if not frames:
                        continue
                    frame = frames[0]
                    if not frame:
                        return
                    first = frame[0]
                    if (first.number, first.operation, len(first.value)) != (2, 6, 4):
                        return
                    if any(
                        f.number == 2 and (f.operation not in (5, 6) or f.value != first.value)
                        for f in frame
                    ):
                        return
                    if not result.done():
                        result.set_result(first.value.hex())
                    return
        except (FrameError, OSError, TimeoutError):
            return
        finally:
            writer.close()

    def accept(reader, writer):
        peer = writer.get_extra_info("peername")
        if not peer or peer[0] != remote_host or clients or result.done():
            writer.close()
            return
        task = asyncio.create_task(receive(reader, writer))
        clients.add(task)
        task.add_done_callback(clients.discard)

    server = await asyncio.start_server(accept, host, port)
    try:
        async with asyncio.timeout(timeout):
            return await result
    finally:
        server.close()
        result.cancel()
        pending = tuple(clients)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        await server.wait_closed()
