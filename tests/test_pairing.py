"""Synthetic remote pairing on loopback only."""

import asyncio
import importlib
import socket
import unittest
from unittest.mock import patch

from test_transport import IDENTITY, frame, protocol

pairing = importlib.import_module(protocol.__package__ + ".pairing")
HOST = "127.0.0.1"


class PairingTests(unittest.IsolatedAsyncioTestCase):
    def test_private_pair(self):
        pairing.validate_addresses("192.168.50.20", "192.168.50.31")
        for a, b in [
            ("0.0.0.0", "10.0.0.8"),
            ("10.0.0.2", "10.0.0.2"),
            ("example.org", "10.0.0.1"),
            ("192.0.2.4", "10.0.0.8"),
        ]:
            with self.subTest(a=a, b=b), self.assertRaises(ValueError):
                pairing.validate_addresses(a, b)

    async def listen(self, peer=HOST, timeout=1.0):
        ready = asyncio.Event()
        start = asyncio.start_server

        async def opened(callback, host, port):
            server = await start(callback, host, port)
            self.port = server.sockets[0].getsockname()[1]
            ready.set()
            return server

        with patch.object(asyncio, "start_server", opened):
            self.task = asyncio.create_task(pairing.identify(HOST, peer, 0, timeout=timeout))
            await asyncio.wait_for(ready.wait(), 1)

    async def exchange(self, data):
        reader, writer = await asyncio.open_connection(HOST, self.port)
        try:
            async with asyncio.timeout(1):
                self.assertEqual(await reader.readexactly(11), pairing.OPENING_QUERY)
                for part in data:
                    writer.write(part)
                    await writer.drain()
                    await asyncio.sleep(0)
                self.assertEqual(await reader.read(), b"")
        finally:
            writer.close()
            await writer.wait_closed()

    async def test_invalid_first_frame_does_not_claim_device(self):
        await self.listen()
        await self.exchange([frame(IDENTITY + IDENTITY[:-1] + b"\x05")])
        await self.exchange([frame(b"\x14\x06\x01\x29")])
        self.assertFalse(self.task.done())
        data = frame(IDENTITY)
        await self.exchange([data[:3], data[3:]])
        self.assertEqual(await self.task, "01020304")

    async def test_source_filter_and_timeout_release_socket(self):
        await self.listen("127.0.0.2", timeout=0.15)
        reader, writer = await asyncio.open_connection(HOST, self.port)
        self.assertEqual(await asyncio.wait_for(reader.read(), 1), b"")
        writer.close()
        await writer.wait_closed()
        with self.assertRaises(TimeoutError):
            await self.task
        server = await asyncio.start_server(lambda r, w: w.close(), HOST, self.port)
        server.close()
        await server.wait_closed()

    async def test_port_conflict_is_not_silently_ignored(self):
        with socket.socket() as bound:
            bound.bind((HOST, 0))
            bound.listen()
            with self.assertRaises(OSError):
                await pairing.identify(HOST, HOST, bound.getsockname()[1], timeout=1)
