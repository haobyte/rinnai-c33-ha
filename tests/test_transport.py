"""Real loopback tests; no appliance, cloud or Home Assistant dependency."""

import asyncio
import importlib
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from lan_peer import SYNTHETIC_FIELD_1C

package = types.ModuleType("rinnai_test_core")
package.__path__ = [
    str(Path(__file__).resolve().parents[1] / "custom_components/rinnai_c33_capture")
]
sys.modules[package.__name__] = package
protocol = importlib.import_module("rinnai_test_core.protocol")
transport = importlib.import_module("rinnai_test_core.transport")
schedule = importlib.import_module("rinnai_test_core.schedule")


def frame(payload):
    return bytes.fromhex("fad40000ffff") + len(payload).to_bytes(2, "little") + payload


IDENTITY = bytes.fromhex("02060401020304")
REPORT = frame(IDENTITY + bytes.fromhex("1406012b1806010113060100"))
ACK = frame(IDENTITY + bytes.fromhex("140700"))


class FramingTests(unittest.TestCase):
    def test_native_hour_bitmap_and_interval_boundaries(self):
        self.assertEqual(schedule.decode_hours(bytes.fromhex("0c084300")), [1, 6, 7, 12, 20, 21])
        self.assertEqual(
            schedule.format_intervals([1, 6, 7, 12, 20, 21]),
            "01:00–02:00、06:00–08:00、12:00–13:00、20:00–22:00",
        )
        for hour in range(24):
            self.assertEqual(
                schedule.decode_hours((1 << (23 - hour)).to_bytes(4, "little")), [hour]
            )
        self.assertEqual(schedule.format_intervals(schedule.decode_hours(bytes(4))), "未选择时段")
        self.assertEqual(schedule.format_intervals([23]), "23:00–24:00")
        for raw in [bytes(3), bytes.fromhex("00000080")]:
            with self.assertRaises(ValueError):
                schedule.decode_hours(raw)

    def test_every_split_coalescing_and_resync(self):
        expected = protocol.fields(REPORT)
        for i in range(len(REPORT) + 1):
            decoder = protocol.Decoder()
            self.assertEqual(
                decoder.feed(b"junk" + REPORT[:i]) + decoder.feed(REPORT[i:] + REPORT),
                [expected, expected],
            )

    def test_bounds_and_malformed(self):
        for raw in (bytes.fromhex("fad40000ffffffff"), frame(b"\x14\x06\x04\x01")):
            with self.assertRaises(protocol.FrameError):
                protocol.Decoder().feed(raw)

    def test_whole_celsius_normalizes_template_inputs(self):
        for value in (42, 42.0, "42", "42.0", "42.000", " 42 ", "+42.00"):
            with self.subTest(value=value):
                normalized = protocol.whole_celsius(value)
                self.assertIs(type(normalized), int)
                self.assertEqual(normalized, 42)

    def test_whole_celsius_never_truncates_or_rounds(self):
        for value in (
            42.5,
            "42.5",
            "42." + "0" * 18 + "1",
            True,
            False,
            None,
            "",
            "  ",
            "NaN",
            "inf",
            float("nan"),
            float("inf"),
            float("-inf"),
            "42°C",
            [],
            {},
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                protocol.whole_celsius(value)

    def test_commands_are_bounded(self):
        self.assertEqual(protocol.command_frame(0x14, 43).hex(), "fad49f37ffff0400140e012b")
        self.assertEqual(protocol.command_frame(0x16, 42).hex(), "fad49f37ffff0400160e012a")
        for field, value in [
            (0x14, 29),
            (0x14, 66),
            (0x18, 2),
            (0x42, 1),
            (0x14, 43.5),
            (0x16, 34),
            (0x16, 61),
            (0x16, 42.5),
        ]:
            with self.assertRaises(ValueError):
                protocol.command_frame(field, value)


class PeerTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_peer_is_rejected_before_handshake(self):
        for mode in ("local_readonly", "local", "proxy"):
            relay = transport.Relay(
                host="127.0.0.1",
                port=6969,
                device_id="01020304",
                mode=mode,
                allowed_peer="127.0.0.1",
                upstream_ip="127.0.0.2" if mode == "proxy" else None,
            )
            for peer in (None, (), ("127.0.0.2", 1000)):
                writer = MagicMock()
                writer.get_extra_info.return_value = peer
                writer.wait_closed = AsyncMock()
                with (
                    self.subTest(mode=mode, peer=peer),
                    patch.object(
                        asyncio,
                        "open_connection",
                        side_effect=AssertionError("unexpected upstream"),
                    ),
                ):
                    await relay.accept(None, writer)
                    writer.close.assert_called()
                    writer.wait_closed.assert_awaited_once()
                    writer.write.assert_not_called()
                    self.assertFalse(relay.available)
                    self.assertFalse(relay.tasks)


class RelayTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.cloud_data = bytearray()
        self.cloud_writer = None
        self.cloud_jobs = set()

        async def cloud(reader, writer):
            job = asyncio.current_task()
            self.cloud_jobs.add(job)
            self.cloud_writer = writer
            try:
                while data := await reader.read(4096):
                    self.cloud_data.extend(data)
            finally:
                writer.close()
                await writer.wait_closed()
                self.cloud_jobs.discard(job)

        self.cloud = await asyncio.start_server(cloud, "127.0.0.1", 0)
        self.relay = transport.Relay(
            host="127.0.0.1",
            port=0,
            upstream_ip="127.0.0.1",
            upstream_port=self.cloud.sockets[0].getsockname()[1],
            device_id="01020304",
            allowed_peer="127.0.0.1",
            command_timeout=0.2,
        )
        await self.relay.start()
        self.reader, self.writer = await asyncio.open_connection(
            "127.0.0.1", self.relay.server.sockets[0].getsockname()[1]
        )

    async def asyncTearDown(self):
        self.writer.close()
        await self.relay.stop()
        self.cloud.close()
        await self.cloud.wait_closed()
        await asyncio.gather(*self.cloud_jobs, return_exceptions=True)

    async def ready(self, writer=None):
        writer = writer or self.writer
        for byte in REPORT:
            writer.write(bytes([byte]))
            await writer.drain()
        for _ in range(100):
            if self.relay.available and self.relay.values.get(0x14) == 43:
                return
            await asyncio.sleep(0.005)
        self.fail("device failed to become available")

    async def test_round_trip_ack_and_no_optimistic_state(self):
        await self.ready()
        command = asyncio.create_task(self.relay.send(0x14, 44))
        raw = await asyncio.wait_for(self.reader.readexactly(12), 1)
        self.assertEqual(raw, protocol.command_frame(0x14, 44))
        self.assertEqual(self.relay.values[0x14], 43)
        self.writer.write(ACK)
        await self.writer.drain()
        await command
        self.assertEqual(self.relay.values[0x14], 44)
        self.assertTrue(bytes(self.cloud_data).startswith(REPORT))

    async def test_timeout_closes_session_without_retry(self):
        await self.ready()
        with self.assertRaises(transport.CommandError):
            await self.relay.send(0x14, 44)
        received = await asyncio.wait_for(self.reader.read(), 1)
        self.assertEqual(received, protocol.command_frame(0x14, 44))
        self.assertNotEqual(self.relay.values.get(0x14), 44)

    async def test_heating_ack_requires_matching_fresh_report(self):
        await self.ready()
        command = asyncio.create_task(self.relay.send(0x16, 42))
        self.assertEqual(await self.reader.readexactly(12), protocol.command_frame(0x16, 42))
        self.writer.write(frame(IDENTITY + bytes.fromhex("160700")))
        await self.writer.drain()
        self.assertEqual(await self.reader.readexactly(11), bytes.fromhex("fad49f37ffff0300040e00"))
        self.assertFalse(command.done())
        self.assertNotIn(0x16, self.relay.values)
        self.writer.write(frame(IDENTITY + bytes.fromhex("16060129040700")))
        await self.writer.drain()
        with self.assertRaisesRegex(transport.CommandError, "回读的采暖温度"):
            await command
        self.assertNotEqual(self.relay.values.get(0x16), 42)
        self.assertEqual(await self.reader.read(), b"")

    async def test_ack_followed_by_contradictory_report_is_not_success(self):
        await self.ready()
        command = asyncio.create_task(self.relay.send(0x14, 44))
        await self.reader.readexactly(12)
        self.writer.write(ACK + REPORT)
        await self.writer.drain()
        with self.assertRaises(transport.CommandError):
            await command
        self.assertNotEqual(self.relay.values.get(0x14), 44)

    async def test_original_app_collision_is_not_success(self):
        await self.ready()
        command = asyncio.create_task(self.relay.send(0x14, 44))
        await self.reader.readexactly(12)
        self.cloud_writer.write(protocol.command_frame(0x14, 45))
        await self.cloud_writer.drain()
        with self.assertRaises(transport.CommandError):
            await command

    async def test_wrong_identity_never_reaches_cloud(self):
        self.writer.write(frame(bytes.fromhex("02060405060708")))
        await self.writer.drain()
        self.assertEqual(await asyncio.wait_for(self.reader.read(), 1), b"")
        self.assertFalse(self.relay.available)
        self.assertEqual(self.cloud_data, b"")

    async def test_stop_with_active_connection(self):
        await self.ready()
        await asyncio.wait_for(self.relay.stop(), 1)
        self.assertEqual(await self.reader.read(), b"")

    async def test_offline_command_fails(self):
        with self.assertRaises(transport.CommandError):
            await self.relay.send(0x18, 1)

    async def test_new_connection_replaces_old_and_preserves_new_state(self):
        await self.ready()
        old = self.relay.active
        reader2, writer2 = await asyncio.open_connection(
            "127.0.0.1", self.relay.server.sockets[0].getsockname()[1]
        )
        writer2.write(REPORT)
        await writer2.drain()
        for _ in range(100):
            if self.relay.active is not old:
                break
            await asyncio.sleep(0.005)
        self.assertIsNot(self.relay.active, old)
        with self.assertRaises(protocol.FrameError):
            self.relay.observe(old, [protocol.fields(REPORT)], True)
        self.assertEqual(await asyncio.wait_for(self.reader.read(), 1), b"")
        self.assertEqual(self.relay.values.get(0x14), 43)
        writer2.close()
        await writer2.wait_closed()

    async def test_cancelling_command_does_not_allow_late_ack_reuse(self):
        await self.ready()
        task = asyncio.create_task(self.relay.send(0x14, 44))
        await self.reader.readexactly(12)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertFalse(self.relay.available)
        with self.assertRaises(transport.CommandError):
            await self.relay.send(0x14, 45)

    async def test_invalid_report_values_do_not_create_false_state(self):
        await self.ready()
        self.writer.write(frame(IDENTITY + bytes.fromhex("140601ff180601ff")))
        await self.writer.drain()
        await asyncio.sleep(0.02)
        self.assertEqual(self.relay.values[0x14], 43)
        self.assertEqual(self.relay.values[0x18], 1)

    async def test_readback_retains_multibyte_settings_without_identity_or_commands(self):
        await self.ready()
        fields = bytes.fromhex("16060129") + bytes((0x1C, 6, 4)) + SYNTHETIC_FIELD_1C
        self.writer.write(frame(IDENTITY + fields))
        await self.writer.drain()
        for _ in range(100):
            if self.relay.values.get(0x16) == 41:
                break
            await asyncio.sleep(0.005)
        snapshot = self.relay.readback()
        self.assertEqual(snapshot["fields"]["16"], "29")
        self.assertEqual(snapshot["fields"]["1c"], SYNTHETIC_FIELD_1C.hex())
        self.assertNotIn("02", snapshot["fields"])
        snapshot["fields"]["16"] = "00"
        self.assertEqual(self.relay.readback()["fields"]["16"], "29")
        with self.assertRaises(asyncio.TimeoutError):
            await asyncio.wait_for(self.reader.read(1), 0.02)
        await self.relay.stop()
        self.assertEqual(self.relay.readback()["fields"], {})

    async def test_full_snapshot_request_waits_for_report_and_ack(self):
        await self.ready()
        task = asyncio.create_task(self.relay.refresh_snapshot())
        self.assertEqual(await self.reader.readexactly(11), bytes.fromhex("fad49f37ffff0300040e00"))
        self.writer.write(frame(IDENTITY + bytes.fromhex("040700")))
        await self.writer.drain()
        await asyncio.sleep(0.01)
        self.assertFalse(task.done(), "ACK without full settings is not a snapshot")
        payload = IDENTITY + bytes.fromhex("16060129")
        for field in range(0x1A, 0x1F):
            value = SYNTHETIC_FIELD_1C if field == 0x1C else bytes(4)
            payload += bytes([field, 6, len(value)]) + value
        self.writer.write(frame(payload))
        await self.writer.drain()
        result = await task
        self.assertEqual(result["fields"]["16"], "29")
        self.assertEqual(result["fields"]["1c"], SYNTHETIC_FIELD_1C.hex())


if __name__ == "__main__":
    unittest.main()
