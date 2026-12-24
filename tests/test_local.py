"""Only loopback sockets and synthetic peers; fail if the relay dials out."""

import asyncio
import importlib
import time
import unittest
from unittest.mock import patch

from lan_peer import ID, report
from test_transport import frame, protocol, transport

local = importlib.import_module("rinnai_test_core.local")
connect = asyncio.open_connection
OPTIONS = dict(host="127.0.0.1", port=0, allowed_peer="127.0.0.1", device_id="01020304")


async def read(reader):
    async with asyncio.timeout(1):
        header = await reader.readexactly(8)
        return header + await reader.readexactly(int.from_bytes(header[6:8], "little"))


class LocalProtocolTests(unittest.TestCase):
    def test_mode_must_be_explicit_and_lan_only(self):
        for overrides in (
            {"mode": "off"},
            {"mode": "proxy"},
            {"upstream_ip": "127.0.0.1"},
            {"allowed_peer": ""},
            {"host": "0.0.0.0"},
            {"allowed_peer": "192.0.2.1"},
        ):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                transport.Relay(**(OPTIONS | {"mode": "local"} | overrides))

    def test_partial_initial_read_not_appended_to_ordinary_reports(self):
        fields = protocol.fields(frame(ID + bytes.fromhex("4206012a43060128")))
        first = local.reply(fields, ID[3:], 1, initial=True)
        later = local.reply(fields, ID[3:], 1)
        self.assertEqual(
            protocol.fields(first), protocol.fields(later) + [protocol.Field(4, 14, b"")]
        )
        self.assertTrue(all(f.operation == 15 for f in protocol.fields(later)))

    def test_reject_unobserved_length(self):
        fields = protocol.fields(frame(ID + bytes.fromhex("4206012a") * 4))
        with self.assertRaises(protocol.FrameError):
            local.reply(fields, ID[3:], 1)

    def test_clock_order_duplicates_and_no_id_or_values_echoed(self):
        fields = protocol.fields(frame(report(acknowledged=True)))
        response = protocol.fields(local.reply(fields, ID[3:], 1796000000))
        self.assertEqual(len(response), 49)
        self.assertEqual(response[1], protocol.Field(6, 13, (1796000000).to_bytes(4, "little")))
        self.assertEqual(response.count(protocol.Field(2, 15, b"")), 2)
        self.assertEqual(
            [f.number for f in response if f.operation == 15],
            [f.number for f in fields if f.operation == 6],
        )
        self.assertFalse(any(f.value for f in response if f.operation == 15))


class EndpointTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.guard = patch.object(
            asyncio, "open_connection", side_effect=AssertionError("unexpected upstream connection")
        )
        self.dial = self.guard.start()
        self.addCleanup(self.guard.stop)
        self.writers = []

    async def asyncTearDown(self):
        for writer in self.writers:
            writer.close()
        if hasattr(self, "relay"):
            await self.relay.stop()
        self.dial.assert_not_called()

    async def start(self, mode="local", **kw):
        self.relay = transport.Relay(**(OPTIONS | kw), mode=mode, command_timeout=0.15)
        await self.relay.start()
        await self.join()

    async def join(self):
        self.reader, self.writer = await connect(
            "127.0.0.1", self.relay.server.sockets[0].getsockname()[1]
        )
        self.writers.append(self.writer)
        self.assertEqual(await read(self.reader), local.OPENING_QUERY)

    async def deliver(self, body):
        self.writer.write(frame(body))
        await self.writer.drain()
        return protocol.fields(await read(self.reader))

    async def closed(self):
        self.assertEqual(await asyncio.wait_for(self.reader.read(), 1), b"")
        for _ in range(50):
            if not self.relay.active:
                break
            await asyncio.sleep(0.005)
        self.assertFalse(self.relay.available)
        self.assertFalse(self.relay.readback()["fields"])

    async def test_heartbeat_only_cannot_enable_settings(self):
        await self.start()
        self.assertEqual(await self.deliver(ID), [protocol.Field(2, 15, b"")])
        self.assertTrue(self.relay.available)
        self.assertFalse(self.relay.controls_ready)
        with self.assertRaises(transport.CommandError):
            await self.relay.send(0x18, 1)
        self.assertEqual(await self.deliver(ID), [protocol.Field(2, 15, b"")])

    async def test_readonly_snapshot_allowed_all_writes_blocked(self):
        await self.start("local_readonly")
        await self.deliver(report())
        self.assertFalse(self.relay.controls_ready)
        for attempt in (
            self.relay.send(0x13, 0),
            self.relay.send(0x14, 43),
            self.relay.send(0x16, 41),
            self.relay.send(0x18, 1),
            self.relay.set_native_custom1([5], [6]),
            self.relay.set_native_custom1_enabled(True),
        ):
            with self.assertRaises(transport.CommandError):
                await attempt
        refresh = asyncio.create_task(self.relay.refresh_snapshot())
        self.assertEqual(protocol.fields(await read(self.reader)), [protocol.Field(4, 14, b"")])
        await self.deliver(report(heating=42, acknowledged=True))
        self.assertEqual((await refresh)["fields"]["16"], "2a")

    async def test_fragmentation_two_combined_reports_and_time(self):
        await self.start()
        packet = frame(ID + bytes((6, 4, 0)))
        self.writer.write(packet[:5])
        await self.writer.drain()
        self.writer.write(packet[5:] + frame(ID))
        first = protocol.fields(await read(self.reader))
        self.assertLess(abs(int.from_bytes(first[1].value, "little") - time.time()), 2)
        self.assertEqual(protocol.fields(await read(self.reader)), [protocol.Field(2, 15, b"")])

    async def test_inconsistent_second_id_ends_session(self):
        await self.start()
        await self.deliver(report())
        self.writer.write(frame(ID + ID[:-1] + b"\x05"))
        await self.closed()

    async def test_missing_identity_not_accepted_after_valid_packet(self):
        await self.start()
        self.writer.write(frame(ID) + frame(bytes.fromhex("1406012b")))
        self.assertEqual(protocol.fields(await read(self.reader)), [protocol.Field(2, 15, b"")])
        await self.closed()

    async def test_disconnect_mid_write_reconnect_and_no_replay(self):
        await self.start()
        await self.deliver(report())
        self.assertTrue(self.relay.controls_ready)
        job = asyncio.create_task(self.relay.send(0x18, 0))
        self.assertEqual(await read(self.reader), protocol.command_frame(0x18, 0))
        self.writer.close()
        with self.assertRaises(transport.CommandError):
            await job
        await self.join()
        self.assertEqual(await self.deliver(ID), [protocol.Field(2, 15, b"")])
        self.assertFalse(self.relay.controls_ready)
        self.assertNotIn("18", self.relay.readback()["fields"])
        await self.deliver(report())
        self.assertTrue(self.relay.controls_ready)
        self.assertEqual(self.relay.values[0x18], 1)

    async def test_real_readback_required_after_switch_ack(self):
        await self.start()
        await self.deliver(report())
        change = asyncio.create_task(self.relay.send(0x18, 0))
        self.assertEqual(await read(self.reader), protocol.command_frame(0x18, 0))
        await self.deliver(ID + bytes([0x18, 7, 0]))
        self.assertEqual(protocol.fields(await read(self.reader)), [protocol.Field(4, 14, b"")])
        self.assertFalse(change.done())
        self.assertEqual(self.relay.values[0x18], 1)
        await self.deliver(report(enabled=0, acknowledged=True))
        await change
        self.assertEqual(self.relay.values[0x18], 0)

    async def test_false_confirmation_returns_failure(self):
        await self.start()
        await self.deliver(report())
        change = asyncio.create_task(self.relay.send(0x13, 1))
        await read(self.reader)
        await self.deliver(ID + bytes([0x13, 7, 0]))
        await read(self.reader)
        self.writer.write(frame(report(fast=0, acknowledged=True)))
        with self.assertRaises(transport.CommandError):
            await change
        self.assertNotEqual(self.relay.values.get(0x13), 1)

    async def test_watchdog_offline_after_silence(self):
        await self.start(stale_after=0.1)
        await self.deliver(report())
        await self.closed()


class BurstTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = EndpointTests.asyncSetUp
    asyncTearDown = EndpointTests.asyncTearDown
    start = EndpointTests.start
    join = EndpointTests.join
    deliver = EndpointTests.deliver

    async def test_43_byte_status_burst_keeps_same_connection(self):
        await self.start()
        block = ID + b"".join(bytes([x, 6, 1, 0]) for x in range(0x40, 0x47))
        self.assertEqual(len(frame(block)), 43)
        one = await self.deliver(block)
        two = protocol.fields(await read(self.reader))
        self.assertEqual([f.number for f in one + two], [2, *range(0x40, 0x47)])
        self.assertTrue(all(f.operation == 15 and not f.value for f in one + two))
        self.assertFalse(self.relay.controls_ready)
        await self.deliver(report(water=42))
        self.assertTrue(self.relay.controls_ready)
        self.assertEqual(self.relay.sequence, 1)
        self.assertEqual(self.relay.lan_diagnostics["split_replies"], 1)

    async def test_time_and_extra_reports_maintain_order(self):
        await self.start()
        one = await self.deliver(ID + bytes((6, 4, 0, 0x42, 6, 1, 42)))
        two = protocol.fields(await read(self.reader))
        self.assertEqual(
            [(f.number, f.operation) for f in one + two], [(2, 15), (6, 13), (0x42, 15)]
        )

    def test_malformed_burst_not_accepted(self):
        for data in (
            ID + bytes([0x42, 6, 1, 0]) * 70,
            ID + bytes([0x42, 6, 1, 0]) * 5 + bytes([0x14, 14, 1, 42]),
            ID + bytes([0x42, 6, 1, 0]) * 7 + ID[:-1] + b"\x06",
        ):
            with self.assertRaises(protocol.FrameError):
                local.reply_stream(protocol.fields(frame(data)), ID[3:], 1)
