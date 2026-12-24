"""Native write transactions against fake loopback peers only."""

import asyncio
import unittest

import test_transport as core
from test_transport import IDENTITY, frame, protocol, schedule, transport


class CodecTests(unittest.TestCase):
    def test_custom1_activation_from_confirmed_reports(self):
        self.assertTrue(schedule.custom1_enabled({"19": "03", "1f": "03"}))
        self.assertIs(schedule.custom1_enabled({"19": "00", "1f": "03"}), False)
        self.assertIsNone(schedule.custom1_enabled({"19": "00", "1f": "02"}))
        self.assertIsNone(schedule.custom1_enabled({"1f": "03"}))

    def test_hour_validation_and_pair(self):
        for hours in ([0], [23], list(range(24)), [4, 8, 12]):
            self.assertEqual(schedule.decode_hours(schedule.encode_hours(hours)), sorted(hours))
        for hours in ([True], [-1], [24], [4.0], [1, 1], "04", None):
            with self.assertRaises(ValueError):
                schedule.encode_hours(hours)
        with self.assertRaises(ValueError):
            protocol.custom1_frames([])
        frames = protocol.Decoder().feed(protocol.custom1_frames([4]))
        self.assertEqual(
            [(f[0].number, f[0].operation, f[0].value) for f in frames],
            [(0x1F, 14, b"\x03"), (0x1D, 14, bytes.fromhex("00000800"))],
        )
        self.assertEqual(protocol.custom1_activation_frame(False).hex(), "fad49f37ffff0400190e0100")
        self.assertEqual(protocol.custom1_activation_frame(True).hex(), "fad49f37ffff0400190e0103")


class NativeTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = core.RelayTests.asyncSetUp
    ready = core.RelayTests.ready

    async def asyncTearDown(self):
        if hasattr(self, "simulator"):
            self.simulator.cancel()
            await asyncio.gather(self.simulator, return_exceptions=True)
        await core.RelayTests.asyncTearDown(self)

    async def simulate(self, mode="ok", *, before_status=1, after_status=None, activation=3):
        await self.ready()
        self.mask = schedule.encode_hours([6, 7])
        self.writes = []
        self.queries = 0

        async def run():
            nonlocal activation
            while True:
                header = await self.reader.readexactly(8)
                body = await self.reader.readexactly(int.from_bytes(header[6:8], "little"))
                field = body[0]
                if field == 4:
                    self.queries += 1
                    reports = IDENTITY + bytes.fromhex("16060129")
                    for number in range(0x1A, 0x1F):
                        value = self.mask if number == 0x1D else bytes(4)
                        reports += bytes([number, 6, 4]) + value
                    if mode != "missing":
                        profile = (
                            2
                            if mode == "unsupported" or (mode == "profile_changed" and self.writes)
                            else 3
                        )
                        status = (
                            after_status
                            if self.writes and after_status is not None
                            else before_status
                        )
                        reports += bytes(
                            [0x19, 6, 1, activation, 0x1F, 6, 1, profile, 0x20, 6, 1, status]
                        )
                    self.writer.write(frame(reports + bytes.fromhex("040700")))
                    await self.writer.drain()
                    continue
                value = body[3:]
                self.writes.append((field, value))
                if field == 0x19:
                    if mode != "mismatch":
                        activation = value[0]
                    if mode == "slots_changed":
                        self.mask = schedule.encode_hours([6])
                if field == 0x1D:
                    if mode == "old_report_before_ack":
                        self.writer.write(frame(IDENTITY + bytes.fromhex("1d0604") + self.mask))
                    if mode != "mismatch":
                        self.mask = value
                    if mode == "concurrent":
                        self.cloud_writer.write(protocol.custom1_frames([9]))
                        await self.cloud_writer.drain()
                        await asyncio.sleep(0.02)
                    if mode == "disconnect":
                        self.writer.close()
                        return
                if not (mode == "timeout" and field in (0x19, 0x1D)):
                    self.writer.write(frame(IDENTITY + bytes([field, 7, 0])))
                    await self.writer.drain()

        self.simulator = asyncio.create_task(run())

    async def test_custom1_switch_changes_only_activation(self):
        await self.simulate(activation=0)
        initial = await self.relay.read_native_custom1()
        self.assertIs(initial["enabled"], False)
        self.assertEqual(initial["hours"], [6, 7])
        self.assertFalse((await self.relay.set_native_custom1_enabled(False))["changed"])
        self.assertEqual(self.writes, [])
        result = await self.relay.set_native_custom1_enabled(True)
        self.assertIs(result["enabled"], True)
        self.assertEqual(result["hours"], [6, 7])
        result = await self.relay.set_native_custom1_enabled(False)
        self.assertIs(result["enabled"], False)
        self.assertEqual(result["hours"], [6, 7])
        self.assertEqual(self.writes, [(0x19, b"\x03"), (0x19, b"\x00")])

    async def test_custom1_switch_rejects_other_profile(self):
        await self.simulate("unsupported", activation=0)
        with self.assertRaisesRegex(transport.CommandError, "可切换的自定义1状态"):
            await self.relay.set_native_custom1_enabled(True)
        self.assertEqual(self.writes, [])

    async def test_custom1_switch_ack_alone_does_not_confirm(self):
        await self.simulate("mismatch", activation=0)
        with self.assertRaisesRegex(transport.CommandError, "回读的预约开关状态与请求不一致"):
            await self.relay.set_native_custom1_enabled(True)
        self.assertEqual(self.writes, [(0x19, b"\x03")])
        self.assertEqual(self.queries, 2)

    async def test_custom1_switch_detects_changed_hours(self):
        await self.simulate("slots_changed", activation=0)
        with self.assertRaisesRegex(transport.CommandError, "预约时段发生变化"):
            await self.relay.set_native_custom1_enabled(True)
        self.assertEqual(self.writes, [(0x19, b"\x03")])

    async def test_confirm_readback_and_same_value_noop(self):
        await self.simulate()
        result = await self.relay.read_native_custom1()
        self.assertEqual(result["hours"], [6, 7])
        self.assertTrue(result["supported"])
        result = await self.relay.set_native_custom1([4, 6, 7], [6, 7])
        self.assertTrue(result["changed"])
        self.assertTrue(result["verified"])
        self.assertEqual(result["hours"], [4, 6, 7])
        self.assertEqual([f for f, v in self.writes], [0x1F, 0x1D])
        result = await self.relay.set_native_custom1([4, 6, 7], [4, 6, 7])
        self.assertFalse(result["changed"])
        self.assertEqual(len(self.writes), 2)

    async def test_stale_editor_cannot_overwrite(self):
        await self.simulate()
        with self.assertRaisesRegex(transport.CommandError, "其他操作"):
            await self.relay.set_native_custom1([4], [1])
        self.assertEqual(self.writes, [])

    async def test_save_while_scheduled_hour_is_active(self):
        await self.simulate(before_status=0)
        self.assertTrue((await self.relay.read_native_custom1())["supported"])
        result = await self.relay.set_native_custom1([4, 6, 7], [6, 7])
        self.assertEqual(result["hours"], [4, 6, 7])
        self.assertTrue(result["changed"])
        self.assertEqual([f for f, v in self.writes], [0x1F, 0x1D])

    async def test_old_report_during_save_does_not_preempt_fresh_readback(self):
        await self.simulate("old_report_before_ack")
        result = await self.relay.set_native_custom1([4, 6, 7], [6, 7])
        self.assertEqual(result["hours"], [4, 6, 7])
        self.assertTrue(result["verified"])
        self.assertEqual(self.queries, 2)
        self.assertEqual([f for f, v in self.writes], [0x1F, 0x1D])

    async def test_status_can_change_during_save(self):
        await self.simulate(before_status=0, after_status=1)
        result = await self.relay.set_native_custom1([4, 7], [6, 7])
        self.assertTrue(result["verified"])
        self.assertEqual(result["hours"], [4, 7])
        self.assertEqual(self.relay.reported_fields["20"], "01")

    async def test_unexpected_profile_after_save_is_failure(self):
        await self.simulate("profile_changed")
        with self.assertRaisesRegex(transport.CommandError, "保存未确认"):
            await self.relay.set_native_custom1([4], [6, 7])

    async def test_unsupported_context_no_write(self):
        await self.simulate("unsupported")
        result = await self.relay.read_native_custom1()
        self.assertEqual(result["hours"], [6, 7])
        self.assertFalse(result["supported"])
        with self.assertRaisesRegex(transport.CommandError, "不支持通过 HA 保存"):
            await self.relay.set_native_custom1([4], [6, 7])
        self.assertEqual(self.writes, [])

    async def test_missing_fresh_context_no_write(self):
        await self.simulate("missing")
        # Old cached context cannot turn a new bitmap-only read into permission to save.
        self.writer.write(frame(IDENTITY + bytes.fromhex("190601031f06010320060101")))
        await self.writer.drain()
        async with asyncio.timeout(1):
            while self.relay.reported_fields.get("20") != "01":
                await asyncio.sleep(0.005)
        result = await self.relay.read_native_custom1()
        self.assertEqual(result["hours"], [6, 7])
        self.assertTrue(result["verified"])
        self.assertFalse(result["supported"])
        with self.assertRaises(transport.CommandError):
            await self.relay.set_native_custom1([4], [6, 7])
        self.assertEqual(self.writes, [])

    async def test_partial_ack_does_not_retry(self):
        await self.simulate("timeout")
        with self.assertRaisesRegex(transport.CommandError, "保存未确认"):
            await self.relay.set_native_custom1([4], [6, 7])
        self.assertEqual([f for f, v in self.writes], [0x1F, 0x1D])
        self.assertEqual(self.queries, 1)
        self.assertFalse(self.relay.available)

    async def test_wrong_readback_is_failure(self):
        await self.simulate("mismatch")
        with self.assertRaisesRegex(transport.CommandError, "保存未确认"):
            await self.relay.set_native_custom1([4], [6, 7])
        self.assertEqual(len(self.writes), 2)
        self.assertTrue(self.relay.available)

    async def test_original_app_collision_is_failure(self):
        await self.simulate("concurrent")
        with self.assertRaisesRegex(transport.CommandError, "保存未确认"):
            await self.relay.set_native_custom1([4], [6, 7])
        self.assertFalse(self.relay.available)

    async def test_disconnect_during_save_is_failure(self):
        await self.simulate("disconnect")
        with self.assertRaisesRegex(transport.CommandError, "保存未确认"):
            await self.relay.set_native_custom1([4], [6, 7])
        self.assertFalse(self.relay.available)
