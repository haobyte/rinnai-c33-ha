"""Identity-checked relay with serialized, acknowledged commands and bounded I/O."""

import asyncio
import ipaddress
import time

from .local import OPENING_QUERY, reply_stream
from .pairing import validate_addresses
from .protocol import (
    HEATING_TEMPERATURE,
    Decoder,
    FrameError,
    command_frame,
    custom1_activation_frame,
    custom1_frames,
)
from .schedule import custom1_enabled, decode_hours, encode_hours

SNAPSHOT_FIELDS = {0x16, 0x1A, 0x1B, 0x1C, 0x1D, 0x1E}
NATIVE_SWITCH_FIELDS = {0x19, 0x1D, 0x1F}
NATIVE_CONTEXT_FIELDS = NATIVE_SWITCH_FIELDS | {0x20}


class CommandError(RuntimeError):
    pass


class Relay:
    def __init__(
        self,
        *,
        host,
        port,
        device_id,
        mode="proxy",
        upstream_ip=None,
        upstream_port=6969,
        allowed_peer="",
        command_timeout=8,
        stale_after=120,
        on_state=lambda values: None,
        on_status=lambda values: None,
    ):
        self.host, self.port = host, port
        self.upstream_ip, self.upstream_port = upstream_ip, upstream_port
        self.device_id = bytes.fromhex(device_id)
        if len(self.device_id) != 4:
            raise ValueError("expected a four-byte device identifier")
        self.mode = mode
        if mode == "proxy":
            upstream_address = ipaddress.ip_address(upstream_ip)
            if upstream_address.is_unspecified or (upstream_ip == host and upstream_port == port):
                raise ValueError("use a distinct fixed upstream IP to avoid DNS loops")
        elif mode in ("local_readonly", "local"):
            if upstream_ip is not None:
                raise ValueError("remove upstream_ip in LAN mode")
            validate_addresses(host, allowed_peer)
        else:
            raise ValueError("unsupported transport mode")
        self.allowed_peer = allowed_peer
        self.command_timeout, self.stale_after = command_timeout, stale_after
        self.on_state, self.on_status = on_state, on_status
        self.server = None
        self.tasks = set()
        self.active = None
        self.pending = None
        self.snapshot_pending = None
        self.native_pending = None
        self.native_transaction = None
        self.lock = asyncio.Lock()
        self.values = {}
        self.reported_fields = {}
        self.last_seen = 0
        self.sequence = 0
        self.packet_count = 0
        self.lan_diagnostics = {"split_replies": 0, "invalid_frames": 0}
        self.watchdog = None

    @property
    def available(self):
        return bool(
            self.active
            and not self.active["writer"].is_closing()
            and time.monotonic() - self.last_seen < self.stale_after
        )

    @property
    def controls_ready(self):
        if not self.available or self.mode == "local_readonly":
            return False
        return self.mode == "proxy" or self.active.get("settings_seen", False)

    def check_control(self):
        if not self.available:
            raise CommandError("device is offline or stale")
        if not self.controls_ready:
            raise CommandError("局域网只读模式或尚未收到本次连接的完整设置，未发送控制指令")

    def status(self, message=""):
        self.on_status(
            {
                "online": self.available,
                "packet_count": self.packet_count,
                "lan_diagnostics": dict(self.lan_diagnostics),
                "mode": self.mode,
                "controls_ready": self.controls_ready,
                "lan_clock_sent": bool(self.active and self.active.get("clock_sent")),
                "lan_heartbeats": self.active.get("beats", 0) if self.active else 0,
                "message": message,
                "connection": self.sequence,
                "reported_fields": dict(self.reported_fields) if self.available else {},
            }
        )

    def readback(self):
        """Return only observed setting fields; never send a request to the device."""
        return {
            "online": self.available,
            "connection": self.sequence,
            "fields": dict(self.reported_fields) if self.available else {},
        }

    async def start(self):
        self.server = await asyncio.start_server(self.accept, self.host, self.port)
        self.watchdog = asyncio.create_task(self.watch())
        self.status("listening")

    async def watch(self):
        while True:
            await asyncio.sleep(min(10, self.stale_after))
            if self.active and not self.available:
                self.active["writer"].close()
                self.status("device heartbeat timed out")
            elif self.available and not self.active.get("snapshot_requested"):
                self.active["snapshot_requested"] = True
                if not all(
                    f"{field:02x}" in self.reported_fields
                    for field in SNAPSHOT_FIELDS | NATIVE_CONTEXT_FIELDS
                ):
                    job = asyncio.create_task(self.refresh_missing_settings(self.active))
                    self.tasks.add(job)
                    job.add_done_callback(self.tasks.discard)

    async def refresh_missing_settings(self, session):
        if self.active is not session or not self.available:
            return
        try:
            await self.refresh_snapshot(expected_session=session)
        except (CommandError, OSError) as error:
            self.status(f"setting snapshot unavailable: {error}")

    async def close_writer(self, writer):
        if writer is None:
            return
        writer.close()
        try:
            await asyncio.wait_for(writer.wait_closed(), 2)
        except (OSError, asyncio.TimeoutError):
            pass

    def fail_pending(self, message):
        if self.native_transaction is not None:
            self.native_transaction["error"] = message
        if self.native_pending and not self.native_pending["future"].done():
            self.native_pending["future"].set_exception(CommandError(message))
        if self.snapshot_pending and not self.snapshot_pending["future"].done():
            self.snapshot_pending["future"].set_exception(CommandError(message))
        if self.pending:
            self.pending["error"] = message
            if not self.pending["future"].done():
                self.pending["future"].set_exception(CommandError(message))

    async def stop(self):
        if self.server:
            self.server.close()
        self.fail_pending("proxy stopped")
        jobs = list(self.tasks)
        if self.watchdog:
            jobs.append(self.watchdog)
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
        if self.server:
            await self.server.wait_closed()
        self.active = None
        self.status("stopped")

    def observe(self, session, parsed, from_device):
        if not parsed:
            return
        if from_device:
            for frame in parsed:
                ids = [
                    f.value
                    for f in frame
                    if f.number == 2 and f.operation in (5, 6) and len(f.value) == 4
                ]
                if ids and any(value != self.device_id for value in ids):
                    raise FrameError("unexpected device identity")
                if self.device_id in ids:
                    session["verified"] = True
            if not session["verified"]:
                return
            if self.active is not session:
                if self.active and session["sequence"] < self.active["sequence"]:
                    raise FrameError("superseded device connection")
                self.fail_pending("device connection replaced")
                if self.active:
                    self.active["writer"].close()
                self.active = session
                self.values = {}
                self.reported_fields = {}
                self.on_state({})
            self.last_seen = time.monotonic()
        if self.active is not session:
            return
        for frame in parsed:
            for item in frame:
                pending = self.pending
                if not from_device:
                    if (
                        item.operation == 0x0E
                        and 0x19 <= item.number <= 0x20
                        and self.native_transaction is not None
                    ):
                        self.fail_pending("原厂 App 正在修改预约，请重新读取后再保存")
                    if item.operation == 0x0E and pending and pending["field"] == item.number:
                        self.fail_pending("concurrent original-app command; confirmation ambiguous")
                    continue
                if item.operation == 6 and 0x10 <= item.number <= 0x4E and len(item.value) <= 4:
                    self.reported_fields[f"{item.number:02x}"] = item.value.hex()
                    if self.snapshot_pending:
                        self.snapshot_pending["fields"].add(item.number)
                if (
                    item.operation == 6
                    and len(item.value) == 1
                    and item.number in (0x13, 0x14, 0x16, 0x18, 0x42, 0x43, 0x47)
                ):
                    value = item.value[0]
                    if item.number in (0x13, 0x18) and value not in (0, 1):
                        continue
                    if item.number == 0x14 and not 30 <= value <= 65:
                        continue
                    if item.number == 0x16 and not 0 <= value <= 100:
                        continue
                    self.values[item.number] = value
                    self.on_state(dict(self.values))
                    if pending and pending["field"] == item.number:
                        pending["report"] = value
                if (
                    item.operation == 7
                    and not item.value
                    and pending
                    and item.number == pending["field"]
                    and not pending["future"].done()
                ):
                    if pending.get("report", pending["value"]) != pending["value"]:
                        self.fail_pending("reported state contradicts requested value")
                    else:
                        pending["future"].set_result(True)
                native = self.native_pending
                if (
                    native
                    and item.operation == 7
                    and not item.value
                    and item.number in native["expected_acks"]
                ):
                    native["acks"].add(item.number)
                    if native["acks"] == native["expected_acks"] and not native["future"].done():
                        native["future"].set_result(True)
                if (
                    item.number == 4
                    and item.operation == 7
                    and not item.value
                    and self.snapshot_pending
                ):
                    self.snapshot_pending["acknowledged"] = True
        snapshot = self.snapshot_pending
        if (
            snapshot
            and snapshot["acknowledged"]
            and snapshot["required"].issubset(snapshot["fields"])
        ):
            if not snapshot["future"].done():
                snapshot["future"].set_result(True)
        self.status("connected")

    async def refresh_snapshot(self, expected_session=None):
        """Request fresh settings without changing any setting value."""
        async with self.lock:
            return await self._refresh_snapshot_locked(expected_session, SNAPSHOT_FIELDS)

    async def _refresh_snapshot_locked(self, expected_session, required, *, partial_fields=None):
        if not self.available:
            raise CommandError("device is offline or stale")
        session = self.active
        if expected_session is not None and session is not expected_session:
            raise CommandError("device connection changed")
        future = asyncio.get_running_loop().create_future()
        snapshot = {"future": future, "fields": set(), "acknowledged": False, "required": required}
        self.snapshot_pending = snapshot
        try:
            session["writer"].write(bytes.fromhex("fad49f37ffff0300040e00"))
            await asyncio.wait_for(session["writer"].drain(), 2)
            try:
                await asyncio.wait_for(future, self.command_timeout)
            except asyncio.TimeoutError:
                if (
                    partial_fields
                    and snapshot["acknowledged"]
                    and partial_fields.issubset(snapshot["fields"])
                    and self.available
                    and self.active is session
                ):
                    # A read may use a fresh bitmap on its own. Never authorize a
                    # write using context fields left in the cache by an earlier query.
                    result = self.readback()
                    result["fields"] = {
                        key: value
                        for key, value in result["fields"].items()
                        if int(key, 16) in snapshot["fields"]
                    }
                    return result
                raise
            if self.active is not session:
                raise CommandError("device connection changed")
            return self.readback()
        except asyncio.TimeoutError as error:
            raise CommandError("full setting snapshot was not received") from error
        finally:
            if not future.done():
                future.cancel()
            self.snapshot_pending = None

    @staticmethod
    def native_result(snapshot, changed=False):
        reports = snapshot["fields"]
        hours = decode_hours(bytes.fromhex(reports["1d"]))
        enabled = custom1_enabled(reports)
        supported = enabled is True and reports.get("20") in ("00", "01")
        return {
            "hours": hours,
            "enabled": enabled,
            "supported": supported,
            "changed": changed,
            "verified": True,
            "connection": snapshot["connection"],
        }

    async def read_native_custom1(self):
        async with self.lock:
            return self.native_result(
                await self._refresh_snapshot_locked(
                    None, NATIVE_CONTEXT_FIELDS, partial_fields={0x1D}
                )
            )

    async def set_native_custom1(self, hours, expected_hours):
        frames = custom1_frames(hours)
        expected = encode_hours(expected_hours).hex()
        desired = encode_hours(hours)

        def should_write(before):
            current = self.native_result(before)
            if not current["supported"]:
                if current["enabled"] is False:
                    raise CommandError("请先开启自定义1预约，再保存时段")
                raise CommandError("设备当前状态暂不支持通过 HA 保存")
            if before["fields"]["1d"] != expected:
                raise CommandError("设备时段已被其他操作修改，请重新读取后编辑")
            return expected != desired.hex()

        def verify(before, after):
            if after["fields"]["1d"] != desired.hex():
                raise CommandError("设备回读时段与保存内容不一致")
            if not self.native_result(after)["supported"]:
                raise CommandError("保存后设备未回读到受支持的自定义1状态")

        return await self._write_native(
            frames, {0x1F, 0x1D}, NATIVE_CONTEXT_FIELDS, should_write, verify
        )

    async def set_native_custom1_enabled(self, enabled):
        frame = custom1_activation_frame(enabled)

        def should_write(before):
            current = self.native_result(before)
            if current["enabled"] is None:
                raise CommandError("设备未处于可切换的自定义1状态，请重新读取预约")
            if current["enabled"] is enabled:
                return False
            if enabled and not current["hours"]:
                raise CommandError("自定义1没有已保存的采暖时段")
            return True

        def verify(before, after):
            if custom1_enabled(after["fields"]) is not enabled:
                raise CommandError("壁挂炉回读的预约开关状态与请求不一致")
            if after["fields"]["1d"] != before["fields"]["1d"]:
                raise CommandError("切换期间设备的预约时段发生变化")

        return await self._write_native(frame, {0x19}, NATIVE_SWITCH_FIELDS, should_write, verify)

    async def _write_native(self, frames, expected_acks, required, should_write, verify):
        async with self.lock:
            self.check_control()
            session = self.active
            self.native_transaction = {}
            attempted = readback_received = False
            future = None
            try:
                before = await self._refresh_snapshot_locked(session, required)
                if self.native_transaction.get("error"):
                    raise CommandError(self.native_transaction["error"])
                if not should_write(before):
                    return self.native_result(before)
                future = asyncio.get_running_loop().create_future()
                self.native_pending = {
                    "future": future,
                    "acks": set(),
                    "expected_acks": expected_acks,
                }
                attempted = True
                session["writer"].write(frames)
                await asyncio.wait_for(session["writer"].drain(), 2)
                await asyncio.wait_for(future, self.command_timeout)
                if self.native_transaction.get("error"):
                    raise CommandError(self.native_transaction["error"])
                # Ordinary reports may still show the old value while a command
                # is in progress. Only the newly requested snapshot verifies it.
                after = await self._refresh_snapshot_locked(session, required)
                if self.native_transaction.get("error"):
                    raise CommandError(self.native_transaction["error"])
                readback_received = True
                verify(before, after)
                return self.native_result(after, changed=True)
            except (CommandError, OSError, asyncio.TimeoutError) as error:
                if attempted:
                    raise CommandError(
                        "保存未确认，可能已生效；请重新读取核对。未自动重试。" + str(error)
                    ) from error
                raise
            finally:
                if attempted and not readback_received:
                    # Isolate late ACKs; never retry or automatically roll back a write.
                    session["writer"].close()
                if future and not future.done():
                    future.cancel()
                elif future and not future.cancelled():
                    future.exception()  # retrieve errors when drain failed first
                self.native_pending = None
                self.native_transaction = None

    async def pump(self, reader, writer, session, from_device):
        decoder = Decoder()
        pre_identity = bytearray()
        while True:
            data = await asyncio.wait_for(
                reader.read(65536), self.stale_after if session["verified"] else 20
            )
            if not data:
                return
            self.packet_count += 1
            parsed = decoder.feed(data)
            self.observe(session, parsed, from_device)
            if from_device and not session["verified"]:
                pre_identity.extend(data)
                if len(pre_identity) > 8192:
                    raise FrameError("identity not found in bounded initial data")
                continue
            if pre_identity:
                writer.write(pre_identity)
                pre_identity.clear()
            writer.write(data)
            await writer.drain()

    async def serve_local(self, reader, writer, session):
        # No outbound sockets in either LAN mode. Only the configured peer gets
        # the read-only opening query. Validate every complete report separately.
        writer.write(OPENING_QUERY)
        await asyncio.wait_for(writer.drain(), 2)
        decoder = Decoder()
        while True:
            data = await asyncio.wait_for(
                reader.read(65536), self.stale_after if session["verified"] else 20
            )
            if not data:
                return
            frames = decoder.feed(data)
            if decoder.discarded:
                raise FrameError("unexpected data on local connection")
            for fields in frames:
                try:
                    response = reply_stream(
                        fields, self.device_id, int(time.time()), initial=not session["verified"]
                    )
                except FrameError:
                    self.lan_diagnostics["invalid_frames"] += 1
                    self.lan_diagnostics["last_invalid_layout"] = [
                        (item.number, item.operation, len(item.value)) for item in fields[:12]
                    ]
                    raise
                if int.from_bytes(response[6:8], "little") + 8 < len(response):
                    self.lan_diagnostics["split_replies"] += 1
                if self.active and session["sequence"] < self.active["sequence"]:
                    raise FrameError("superseded device connection")
                # Do not arm control from a heartbeat alone, a stale cache, or
                # a settings report split over different connections.
                reported = {
                    f.number: f.value[0] for f in fields if f.operation == 6 and len(f.value) == 1
                }
                if (
                    reported.get(0x13) in (0, 1)
                    and reported.get(0x18) in (0, 1)
                    and 30 <= reported.get(0x14, -1) <= 65
                    and 0 <= reported.get(0x16, -1) <= 100
                ):
                    session["settings_seen"] = True
                self.packet_count += 1
                self.observe(session, [fields], True)
                writer.write(response)
                await asyncio.wait_for(writer.drain(), 2)
                # Bounded diagnostics, recorded only on transitions. No raw messages.
                if any(f.number == 6 and f.operation == 4 for f in fields):
                    session["clock_sent"] = True
                if len(fields) == 1 and fields[0].number == 2 and fields[0].operation == 6:
                    session["beats"] = min(3, session.get("beats", 0) + 1)
                self.status("connected")

    async def accept(self, reader, writer):
        task = asyncio.current_task()
        self.tasks.add(task)
        upstream = None
        pumps = []
        peer = writer.get_extra_info("peername")
        self.sequence += 1
        session = {"writer": writer, "verified": False, "sequence": self.sequence}
        try:
            if self.allowed_peer and (not peer or peer[0] != self.allowed_peer):
                return
            if self.mode != "proxy":
                await self.serve_local(reader, writer, session)
                return
            remote_reader, upstream = await asyncio.wait_for(
                asyncio.open_connection(self.upstream_ip, self.upstream_port), 8
            )
            pumps = [
                asyncio.create_task(self.pump(reader, upstream, session, True)),
                asyncio.create_task(self.pump(remote_reader, writer, session, False)),
            ]
            done, _ = await asyncio.wait(pumps, return_when=asyncio.FIRST_COMPLETED)
            for item in done:
                item.result()
        except (OSError, asyncio.TimeoutError, FrameError) as error:
            if self.active is session:
                self.status(type(error).__name__)
        finally:
            writer.close()
            if upstream is not None:
                upstream.close()
            for job in pumps:
                job.cancel()
            await asyncio.gather(*pumps, return_exceptions=True)
            if self.active is session:
                self.fail_pending("device disconnected")
                self.active = None
                self.values = {}
                self.reported_fields = {}
                self.status("disconnected")
            await self.close_writer(writer)
            await self.close_writer(upstream)
            self.tasks.discard(task)

    async def send(self, field, value, *, expected_current=None, evidence=None):
        """Optionally require a fresh, unchanged DHW setting in the same connection."""
        frame = command_frame(field, value)
        guarded = expected_current is not None
        if guarded and (
            self.mode != "local"
            or field != 0x14
            or type(expected_current) is not int
            or value != expected_current
        ):
            raise ValueError("same-value check requires local DHW and an identical target")
        async with self.lock:
            self.check_control()
            session = self.active
            result = {"writes": 0, "ack": False}
            if guarded:
                before = await self._refresh_snapshot_locked(session, {field})
                before_c = int(before["fields"]["14"], 16)
                result["before_c"] = before_c
                if evidence is not None:
                    evidence.update(result)
                if (
                    before_c != expected_current
                    or self.values.get(field) != expected_current
                    or self.active is not session
                    or not self.controls_ready
                ):
                    raise CommandError("DHW precondition changed; no write sent")
            future = asyncio.get_running_loop().create_future()
            pending = {"field": field, "value": value, "future": future}
            self.pending = pending
            success = False
            try:
                sent_at = time.monotonic()
                session["writer"].write(frame)
                if guarded and evidence is not None:
                    evidence["writes"] = 1
                await asyncio.wait_for(session["writer"].drain(), 2)
                await asyncio.wait_for(future, self.command_timeout)
                if guarded:
                    result.update(
                        writes=1, ack=True, ack_ms=round((time.monotonic() - sent_at) * 1000, 1)
                    )
                    if evidence is not None:
                        evidence.update(result)
                if pending.get("error"):
                    raise CommandError(pending["error"])
                if pending.get("report", value) != value:
                    raise CommandError("reported state contradicts requested value")
                if self.active is not session:
                    raise CommandError("device connection changed")
                if self.mode == "local" or field == HEATING_TEMPERATURE:
                    snapshot = await self._refresh_snapshot_locked(session, {field})
                    if guarded:
                        result["after_c"] = int(snapshot["fields"]["14"], 16)
                        if evidence is not None:
                            evidence.update(result)
                    if pending.get("error"):
                        raise CommandError(pending["error"])
                    if snapshot["fields"].get(f"{field:02x}") != f"{value:02x}":
                        raise CommandError(
                            "设备回读的采暖温度与设定值不一致"
                            if field == HEATING_TEMPERATURE
                            else "设备回读与设定值不一致"
                        )
                else:
                    self.values[field] = value
                    self.on_state(dict(self.values))
                success = True
                if guarded:
                    return result
            except asyncio.TimeoutError as error:
                # No retry: never replay an uncertain command after reconnect.
                if field == HEATING_TEMPERATURE:
                    raise CommandError(
                        "设备未确认采暖调温，可能已生效。请重新读取温度。"
                    ) from error
                raise CommandError("device did not acknowledge command") from error
            except (CommandError, OSError) as error:
                if field == HEATING_TEMPERATURE:
                    raise CommandError(
                        f"采暖调温未核实，可能已生效。请重新读取温度。{error}"
                    ) from error
                raise
            finally:
                if not success:
                    session["writer"].close()
                if not future.done():
                    future.cancel()
                elif not future.cancelled():
                    future.exception()  # The drain may have failed before we awaited the ACK.
                self.pending = None
