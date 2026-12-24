"""Run inside the pinned HA image against simulated TCP peers, never the appliance."""

import asyncio
import json
import socket
import sys
import tempfile
from pathlib import Path

import yaml
from homeassistant import bootstrap
from homeassistant.bootstrap import async_from_config_dict
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.loader import async_setup as setup_loader
from lan_peer import SYNTHETIC_FIELD_1C, report


def frame(payload):
    return bytes.fromhex("fad40000ffff") + len(payload).to_bytes(2, "little") + payload


async def wait_for(predicate, description):
    for _ in range(250):
        if predicate():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("timed out: " + description)


async def check_temperature_inputs(hass, commands):
    """Exercise both registered service schemas with the loopback device."""
    # HA initializes its validation compatibility layer before integrations load.
    import voluptuous as vol

    for service, field, minimum, maximum in (
        ("set_dhw_temperature", 0x14, 30, 65),
        ("set_heating_temperature", 0x16, 35, 60),
    ):

        async def call(value):
            await hass.services.async_call(
                "rinnai_c33_capture", service, {"temperature": value}, blocking=True
            )

        count = len(commands)
        for value in (
            True,
            False,
            None,
            42.5,
            "42.5",
            "42." + "0" * 15 + "1",
            float("nan"),
            float("inf"),
            "NaN",
            "inf",
            "unknown",
            "",
            minimum - 1,
            str(maximum + 1),
        ):
            try:
                await call(value)
            except vol.Invalid:
                continue
            raise AssertionError(f"accepted invalid temperature for {service}: {value!r}")
        assert len(commands) == count, "invalid service data sent a setting"
        for value, expected in (
            (str(minimum), minimum),
            (float(maximum), maximum),
            (42, 42),
            (42.0, 42),
            ("42", 42),
            ("42.0", 42),
        ):
            before = len(commands)
            await call(value)
            assert commands[before:] == [(field, expected)]


async def main():
    # Keep the integration test independent of the marketplace's network startup.
    bootstrap.DEFAULT_INTEGRATIONS = bootstrap.DEFAULT_INTEGRATIONS - {"marketplace"}
    local = "--local" in sys.argv
    external = []
    ha_route_probes = []

    def isolated(event, args):
        if event == "socket.connect" and isinstance(args[1], tuple):
            if args[1][0] not in ("127.0.0.1", "::1"):
                caller = sys._getframe(1).f_code
                if (
                    args[0].type == socket.SOCK_DGRAM
                    and args[1][1] == 1
                    and caller.co_filename.endswith("/homeassistant/components/network/util.py")
                    and caller.co_name == "async_get_source_ip"
                ):
                    # HA Core's UDP route selection is not the component dialing
                    # upstream. Block it as well, and count it separately.
                    ha_route_probes.append("blocked")
                else:
                    external.append((caller.co_name, args[0].type))
                raise OSError("non-loopback connection blocked by test")

    sys.addaudithook(isolated)
    root = Path(__file__).resolve().parents[1]
    package = yaml.safe_load((root / "examples/rinnai_mobile_package.yaml").read_text())
    cloud_jobs = set()
    cloud_accepts = []

    async def cloud(reader, writer):
        cloud_accepts.append(True)
        task = asyncio.current_task()
        cloud_jobs.add(task)
        try:
            await reader.read()
        finally:
            writer.close()
            await writer.wait_closed()
            cloud_jobs.discard(task)

    cloud_server = None if local else await asyncio.start_server(cloud, "127.0.0.1", 0)
    with socket.socket() as reserve, socket.socket() as reserve_http:
        reserve.bind(("127.0.0.1", 0))
        relay_port = reserve.getsockname()[1]
        reserve_http.bind(("127.0.0.1", 0))
        http_port = reserve_http.getsockname()[1]
    http = {"server_host": "127.0.0.1", "server_port": http_port}
    with tempfile.TemporaryDirectory(prefix="rinnai-ha-check-") as folder:
        Path(folder, "custom_components").symlink_to(
            root / "custom_components", target_is_directory=True
        )
        # First boot an old-style template-only installation, then migrate its registry.
        legacy = HomeAssistant(folder)
        setup_loader(legacy)
        old_template = {
            "http": http,
            "template": [
                {
                    "number": [
                        {
                            "name": "Rinnai DHW temperature",
                            "unique_id": "rinnai_mobile_dhw_temperature",
                            "state": "43",
                            "min": 30,
                            "max": 65,
                            "step": 1,
                            "set_value": [{"event": "migration_test_noop"}],
                        }
                    ],
                    "switch": [
                        {
                            "name": name,
                            "unique_id": uid,
                            "state": "off",
                            "turn_on": [{"event": "migration_test_noop"}],
                            "turn_off": [{"event": "migration_test_noop"}],
                        }
                        for name, uid in [
                            ("Rinnai heating", "rinnai_mobile_heating"),
                            ("Rinnai fast hot water", "rinnai_mobile_fast_hot_water"),
                        ]
                    ],
                }
            ],
        }
        assert await async_from_config_dict(old_template, legacy) is legacy
        await legacy.async_start()
        legacy_registry = er.async_get(legacy)
        await wait_for(
            lambda: legacy_registry.async_get("switch.rinnai_heating"), "legacy registry"
        )
        legacy_registry.async_update_entity("switch.rinnai_heating", icon="mdi:radiator")
        old_registry_ids = {
            eid: legacy_registry.async_get(eid).id
            for eid in [
                "switch.rinnai_heating",
                "switch.rinnai_fast_hot_water",
                "number.rinnai_dhw_temperature",
            ]
        }
        await legacy.async_stop()
        hass = HomeAssistant(folder)
        setup_loader(hass)
        conf = {
            "rinnai_c33_capture": {
                "host": "127.0.0.1",
                "port": relay_port,
                "device_id": "01020304",
                "remote_host": "127.0.0.1",
                "command_timeout": 1,
                "stale_after": 120,
            }
        }
        if local:
            conf["rinnai_c33_capture"]["mode"] = "local"
        else:
            conf["rinnai_c33_capture"].update(
                mode="proxy",
                upstream_ip="127.0.0.1",
                upstream_port=cloud_server.sockets[0].getsockname()[1],
            )
        config = dict(
            package, **conf, http=http, schedule={"rinnai_heating": {"name": "Rinnai heating"}}
        )
        device_writer = None
        simulator = None
        commands = []
        native_mask = bytes.fromhex("0c084300")
        native_activation = 0
        heating_target = 41
        settings = {0x14: 43, 0x18: 1, 0x13: 0}

        def full(asked=False):
            return report(
                water=settings[0x14],
                heating=heating_target,
                enabled=settings[0x18],
                fast=settings[0x13],
                activation=native_activation,
                mask=native_mask,
                status=int(any(f == 0x1D for f, _ in commands)),
                acknowledged=asked,
            )

        try:
            assert await async_from_config_dict(config, hass) is hass
            await hass.async_start()
            await wait_for(lambda: "rinnai_c33_capture" in hass.data, "imported config entry relay")
            await hass.async_block_till_done()
            reader, device_writer = await asyncio.open_connection("127.0.0.1", relay_port)
            identity = bytes.fromhex("02060401020304")
            if local:
                assert await asyncio.wait_for(reader.readexactly(11), 2) == bytes.fromhex(
                    "fad41134ffff0300020c00"
                )
                assert hass.data["rinnai_c33_capture"].upstream_ip is None
            device_writer.write(frame(full()))
            await device_writer.drain()

            async def simulate():
                nonlocal native_mask, native_activation, heating_target
                while True:
                    header = await reader.readexactly(8)
                    data = header + await reader.readexactly(int.from_bytes(header[6:8], "little"))
                    if local and data[9] == 15:  # Acknowledgment of an incoming device report.
                        continue
                    if data == bytes.fromhex("fad49f37ffff0300040e00"):
                        device_writer.write(frame(full(asked=True)))
                        await device_writer.drain()
                        continue
                    field, value = data[8], data[11]
                    if field in (0x19, 0x1F, 0x1D):
                        commands.append((field, data[11:].hex()))
                        if field == 0x1D:
                            native_mask = data[11:]
                        if field == 0x19:
                            native_activation = value
                        device_writer.write(frame(identity + bytes([field, 7, 0])))
                        await device_writer.drain()
                        continue
                    commands.append((field, value))
                    device_writer.write(frame(identity + bytes([field, 7, 0])))
                    if field == 0x16:
                        heating_target = value  # The ACK does not include the temperature.
                    else:
                        settings[field] = value
                        device_writer.write(frame(identity + bytes([field, 6, 1, value])))
                    await device_writer.drain()

            simulator = asyncio.create_task(simulate())
            await wait_for(
                lambda: (
                    hass.states.is_state("number.rinnai_dhw_temperature", "43.0")
                    or hass.states.is_state("number.rinnai_dhw_temperature", "43")
                ),
                "number entity",
            )
            await wait_for(
                lambda: hass.states.is_state("switch.rinnai_heating", "on"), "heating switch"
            )
            assert hass.states.is_state("input_boolean.rinnai_heating_schedule_enabled", "off")
            assert hass.states.is_state("sensor.rinnai_c33_heating_target_temperature", "41")
            heating_number = "number.rinnai_heating_temperature"
            assert float(hass.states.get(heating_number).state) == 41
            assert hass.states.get(heating_number).attributes["min"] == 35
            assert hass.states.get(heating_number).attributes["max"] == 60
            assert hass.states.get(heating_number).attributes["mode"] == "slider"
            assert hass.states.get("number.rinnai_dhw_temperature").attributes["mode"] == "slider"
            readback = await hass.services.async_call(
                "rinnai_c33_capture", "get_reported_fields", {}, blocking=True, return_response=True
            )
            assert readback["fields"]["1c"] == SYNTHETIC_FIELD_1C.hex()
            assert "02" not in readback["fields"]
            assert not commands, "readback sent a command"
            entries = hass.config_entries.async_entries("rinnai_c33_capture")
            assert len(entries) == 1
            entry = entries[0]
            registry = er.async_get(hass)
            registered = er.async_entries_for_config_entry(registry, entry.entry_id)
            assert len(registered) == 16, [e.entity_id for e in registered]
            device_ids = {e.device_id for e in registered}
            assert len(device_ids) == 1 and None not in device_ids
            device = dr.async_get(hass).async_get(next(iter(device_ids)))
            assert device.name == "林内壁挂炉" and device.manufacturer == "Rinnai"
            for eid, old_id in old_registry_ids.items():
                entity = registry.async_get(eid)
                assert entity.id == old_id and entity.platform == "rinnai_c33_capture"
            assert registry.async_get("switch.rinnai_heating").icon == "mdi:radiator"
            assert not any(e.entity_id.endswith("_2") for e in registered)
            duplicate = await hass.config_entries.flow.async_init(
                "rinnai_c33_capture", context={"source": "import"}, data=entry.data
            )
            assert duplicate["type"] == "abort"
            assert len(hass.config_entries.async_entries("rinnai_c33_capture")) == 1
            refreshed = await hass.services.async_call(
                "rinnai_c33_capture", "refresh_snapshot", {}, blocking=True, return_response=True
            )
            assert refreshed["fields"]["1d"] == "0c084300"
            assert hass.states.get("sensor.rinnai_c33_native_custom1").attributes[
                "selected_hours"
            ] == [1, 6, 7, 12, 20, 21]
            assert not commands, "snapshot sent a thermal setting command"
            native = await hass.services.async_call(
                "rinnai_c33_capture", "read_native_custom1", {}, blocking=True, return_response=True
            )
            native_switch = "switch.rinnai_native_custom1_enabled"
            assert native["enabled"] is False and native["hours"] == [1, 6, 7, 12, 20, 21]
            assert hass.states.is_state(native_switch, "off")
            await hass.services.async_call(
                "switch", "turn_on", {"entity_id": native_switch}, blocking=True
            )
            assert commands[-1] == (0x19, "03") and hass.states.is_state(native_switch, "on")
            # Weekly helper must not override the appliance schedule.
            count = len(commands)
            hass.states.async_set(
                "schedule.rinnai_heating", "off", {"next_event": "2099-01-01T00:00:00+08:00"}
            )
            await hass.services.async_call(
                "input_boolean",
                "turn_on",
                {"entity_id": "input_boolean.rinnai_heating_schedule_enabled"},
                blocking=True,
            )
            await asyncio.sleep(0.15)
            assert len(commands) == count and hass.states.is_state("switch.rinnai_heating", "on")
            await hass.services.async_call(
                "input_boolean",
                "turn_off",
                {"entity_id": "input_boolean.rinnai_heating_schedule_enabled"},
                blocking=True,
            )
            saved = await hass.services.async_call(
                "rinnai_c33_capture",
                "set_native_custom1",
                {"hours": [4, 6, 7], "expected_hours": native["hours"]},
                blocking=True,
                return_response=True,
            )
            assert saved["verified"] and saved["changed"] and saved["hours"] == [4, 6, 7]
            assert commands[-2:] == [(0x1F, "03"), (0x1D, "00000b00")]
            assert hass.states.get("sensor.rinnai_c33_native_custom1").attributes[
                "selected_hours"
            ] == [4, 6, 7]
            disabled = await hass.services.async_call(
                "rinnai_c33_capture",
                "set_native_custom1_enabled",
                {"enabled": False},
                blocking=True,
                return_response=True,
            )
            assert disabled["enabled"] is False and disabled["hours"] == [4, 6, 7]
            assert commands[-1] == (0x19, "00") and hass.states.is_state(native_switch, "off")
            await check_temperature_inputs(hass, commands)
            await hass.services.async_call(
                "number",
                "set_value",
                {"entity_id": "number.rinnai_dhw_temperature", "value": 43},
                blocking=True,
            )
            assert commands[-1] == (0x14, 43)
            await hass.services.async_call(
                "number", "set_value", {"entity_id": heating_number, "value": 42}, blocking=True
            )
            assert commands[-1] == (0x16, 42)
            assert float(hass.states.get(heating_number).state) == 42
            assert hass.states.is_state("sensor.rinnai_c33_heating_target_temperature", "42")
            assert hass.states.is_state("switch.rinnai_heating", "on")
            assert hass.states.is_state("input_boolean.rinnai_heating_schedule_enabled", "off")
            # Explicitly simulate schedule states to test our automation, not wall-clock timing.
            hass.states.async_set(
                "schedule.rinnai_heating", "off", {"next_event": "2099-01-01T00:00:00+08:00"}
            )
            await hass.services.async_call(
                "input_boolean",
                "turn_on",
                {"entity_id": "input_boolean.rinnai_heating_schedule_enabled"},
                blocking=True,
            )
            await wait_for(
                lambda: hass.states.is_state("switch.rinnai_heating", "off"),
                "schedule off boundary",
            )
            assert commands[-1] == (0x18, 0)
            hass.states.async_set("schedule.rinnai_heating", "on")
            await wait_for(
                lambda: hass.states.is_state("switch.rinnai_heating", "on"), "schedule on boundary"
            )
            assert commands[-1] == (0x18, 1)
            await hass.services.async_call(
                "switch", "turn_off", {"entity_id": "switch.rinnai_heating"}, blocking=True
            )
            assert hass.states.is_state("input_boolean.rinnai_heating_schedule_enabled", "off")
            count = len(commands)
            hass.states.async_set("schedule.rinnai_heating", "off")
            hass.states.async_set("schedule.rinnai_heating", "on")
            await asyncio.sleep(0.15)
            assert len(commands) == count, "manual override was overwritten by schedule"
            device_writer.close()
            await device_writer.wait_closed()
            await wait_for(
                lambda: hass.states.is_state("switch.rinnai_heating", "unavailable"),
                "offline availability",
            )
            assert hass.states.is_state(heating_number, "unavailable")
            count = len(commands)
            await hass.config_entries.async_reload(entry.entry_id)
            assert len(er.async_entries_for_config_entry(registry, entry.entry_id)) == 16
            assert len(commands) == count, "reload sent a setting command"
            assert hass.states.is_state("switch.rinnai_heating", "unavailable")
            await hass.async_stop()
            cloud_before = len(cloud_accepts)
            if not local:
                assert cloud_before, "proxy reference peer was never contacted"
                # Keep the upstream listener alive to detect stale config on migration.
                new = dict(config["rinnai_c33_capture"], mode="local_readonly")
                new.pop("upstream_ip")
                new.pop("upstream_port")
                config["rinnai_c33_capture"] = new
            hass = HomeAssistant(folder)
            setup_loader(hass)
            assert await async_from_config_dict(config, hass) is hass
            await hass.async_start()
            await hass.async_block_till_done()
            entries_after_restart = hass.config_entries.async_entries("rinnai_c33_capture")
            assert (
                len(entries_after_restart) == 1
                and entries_after_restart[0].entry_id == entry.entry_id
            )
            registry_after_restart = er.async_get(hass)
            assert (
                len(er.async_entries_for_config_entry(registry_after_restart, entry.entry_id)) == 16
            )
            assert registry_after_restart.async_get(heating_number).capabilities["mode"] == "slider"
            assert (
                registry_after_restart.async_get("number.rinnai_dhw_temperature").capabilities[
                    "mode"
                ]
                == "slider"
            )
            for eid, old_id in old_registry_ids.items():
                assert registry_after_restart.async_get(eid).id == old_id
            assert hass.states.is_state("switch.rinnai_heating", "unavailable")
            assert len(commands) == count
            relay = hass.data["rinnai_c33_capture"]
            assert relay.upstream_ip is None and "upstream_ip" not in entries_after_restart[0].data
            assert relay.mode == ("local" if local else "local_readonly")
            reader, device_writer = await asyncio.open_connection("127.0.0.1", relay_port)
            assert await asyncio.wait_for(reader.readexactly(11), 2) == bytes.fromhex(
                "fad41134ffff0300020c00"
            )
            device_writer.write(frame(full()))
            await device_writer.drain()
            assert len(await asyncio.wait_for(reader.readexactly(159), 2)) == 159
            await wait_for(
                lambda: hass.states.is_state("sensor.rinnai_c33_heating_target_temperature", "42"),
                "fresh offline snapshot after restart",
            )
            assert relay.controls_ready is local
            if not local:
                for service, args in [
                    ("set_heating", {"enabled": True}),
                    ("set_dhw_temperature", {"temperature": 43}),
                    ("set_native_custom1_enabled", {"enabled": True}),
                ]:
                    try:
                        await hass.services.async_call(
                            "rinnai_c33_capture", service, args, blocking=True
                        )
                    except HomeAssistantError as error:
                        assert "只读" in str(error), str(error)
                    else:
                        raise AssertionError("setting allowed during read-only trial")
            device_writer.write(frame(identity))
            await device_writer.drain()
            assert await asyncio.wait_for(reader.readexactly(11), 2) == bytes.fromhex(
                "fad41c1fffff0300020f00"
            )
            await wait_for(
                lambda: (
                    hass.states.get("sensor.rinnai_c33_native_custom1").attributes.get(
                        "lan_heartbeats"
                    )
                    == 1
                ),
                "diagnostic heartbeat",
            )
            attributes = hass.states.get("sensor.rinnai_c33_native_custom1").attributes
            assert attributes["lan_clock_sent"] and attributes["transport_mode"] == relay.mode
            assert attributes["read_only"] is (not local)
            assert cloud_before == len(cloud_accepts), "old upstream was contacted after restart"
            assert not external, external
            print(
                json.dumps(
                    {
                        "result": "PASS",
                        "mode": "local" if local else "proxy",
                        "cold_boot_mode": relay.mode,
                        "upstream_connections_after_restart": len(cloud_accepts) - cloud_before,
                        "unexpected_external_attempts": len(external),
                        "blocked_ha_route_probes": len(ha_route_probes),
                        "checks": [
                            "YAML config entry import",
                            "16 standard entities on one device",
                            "template registry IDs and customizations preserved",
                            "duplicate import rejected",
                            "entry reload and cold restart without duplicate entities or setting commands",
                            "native number and switches",
                            "Custom 1 switch preserves saved hours",
                            "heating number write with separate readback",
                            "weekly interlock with native schedule",
                            "default schedule disabled",
                            "whole integer, float and decimal text inputs; invalid values send nothing",
                            "acknowledged number action",
                            "schedule on/off actions",
                            "manual control pauses schedule",
                            "offline controls unavailable",
                            "heating target readback",
                            "passive multibyte setting readback excludes identity",
                            "full snapshot request and native Custom 1 readback",
                            "native Custom 1 prepare/write/ACK/readback service",
                        ],
                        "simulated_commands": commands,
                    }
                )
            )
        finally:
            if device_writer:
                device_writer.close()
            if simulator:
                simulator.cancel()
                await asyncio.gather(simulator, return_exceptions=True)
            await hass.async_stop()
            if cloud_server:
                cloud_server.close()
            for task in list(cloud_jobs):
                task.cancel()
            await asyncio.gather(*cloud_jobs, return_exceptions=True)
            if cloud_server:
                await cloud_server.wait_closed()


if __name__ == "__main__":
    asyncio.run(main())
