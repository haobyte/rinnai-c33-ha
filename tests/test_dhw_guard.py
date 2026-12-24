"""Guarded DHW write against one synthetic loopback peer."""

import asyncio
import unittest

import test_local as loop
from lan_peer import ID, report
from test_transport import protocol, transport


class GuardedWaterTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = loop.EndpointTests.asyncSetUp
    asyncTearDown = loop.EndpointTests.asyncTearDown
    start = loop.EndpointTests.start
    join = loop.EndpointTests.join
    deliver = loop.EndpointTests.deliver

    async def query(self):
        self.assertEqual(
            protocol.fields(await loop.read(self.reader)), [protocol.Field(4, 14, b"")]
        )

    async def begin(self):
        await self.start()
        await self.deliver(report(water=42))
        self.job = asyncio.create_task(self.relay.send(0x14, 42, expected_current=42))
        await self.query()
        self.assertTrue(self.relay.lock.locked())

    async def write_once(self):
        await self.begin()
        await self.deliver(report(water=42, acknowledged=True))
        self.assertEqual(await loop.read(self.reader), protocol.command_frame(0x14, 42))
        self.assertFalse(self.job.done())

    async def quiet(self):
        # Some failures close the stream; either EOF or silence is acceptable.
        try:
            self.assertEqual(await asyncio.wait_for(self.reader.read(1), 0.04), b"")
        except TimeoutError:
            pass

    async def fails(self):
        with self.assertRaises(transport.CommandError):
            await asyncio.wait_for(self.job, 1)
        await self.quiet()

    async def test_same_value_still_writes_and_needs_ack_then_fresh_read(self):
        await self.write_once()
        await self.deliver(ID + bytes((0x14, 7, 0)))
        await self.query()
        self.assertFalse(self.job.done())
        await self.deliver(report(water=42, acknowledged=True))
        result = await asyncio.wait_for(self.job, 1)
        self.assertEqual(result["before_c"], 42)
        self.assertIs(result["ack"], True)
        self.assertEqual(result["after_c"], 42)
        self.assertEqual(result["writes"], 1)
        await self.quiet()

    async def test_fresh_43_overrides_cached_42(self):
        await self.begin()
        await self.deliver(report(water=43, acknowledged=True))
        await self.fails()

    async def test_snapshot_ack_without_water_cannot_reuse_cached_42(self):
        await self.begin()
        await self.deliver(ID + bytes((4, 7, 0)))
        await self.fails()

    async def test_disconnect_before_write_does_not_carry_over(self):
        await self.begin()
        self.writer.close()
        with self.assertRaises(transport.CommandError):
            await asyncio.wait_for(self.job, 1)
        await self.join()
        await self.deliver(report(water=42))
        await self.quiet()

    async def test_matching_report_without_command_ack_no_retry(self):
        await self.write_once()
        await self.deliver(report(water=42))
        await self.fails()

    async def test_ack_but_fresh_readback_differs_no_retry(self):
        await self.write_once()
        await self.deliver(ID + bytes((0x14, 7, 0)))
        await self.query()
        await self.deliver(report(water=43, acknowledged=True))
        await self.fails()

    async def test_wrong_field_or_nonidentical_value_rejected(self):
        await self.start()
        await self.deliver(report(water=42))
        for field, value in ((0x16, 42), (0x14, 43)):
            with self.assertRaises(ValueError):
                await self.relay.send(field, value, expected_current=42)
        await self.quiet()

    async def test_read_only_mode_rejected(self):
        await self.start("local_readonly")
        await self.deliver(report(water=42))
        with self.assertRaises(ValueError):
            await self.relay.send(0x14, 42, expected_current=42)
        await self.quiet()
