"""Fresh HA UI install and reconfiguration with a synthetic loopback controller.

Run in a Home Assistant environment using python -B tests/check_onboarding.py.
No pre-existing registry, YAML integration config, helpers, or cloud peers.
"""

import asyncio
import json
import socket
import sys
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path

from homeassistant import bootstrap, config_entries
from homeassistant.bootstrap import async_from_config_dict
from homeassistant.components.config.config_entries import ConfigManagerFlowIndexView
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType as Flow
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.loader import async_setup as setup_loader
from lan_peer import ID, report

DOMAIN = "rinnai_c33_capture"
HOST = "127.0.0.1"
OPENING = bytes.fromhex("fad41134ffff0300020c00")
HEARTBEAT_REPLY = bytes.fromhex("fad41c1fffff0300020f00")


def isolate():
    """Reject all non-loopback connections, including HA Core UDP route checks."""
    unexpected = []

    def guard(event, args):
        if event == "socket.connect" and isinstance(args[1], tuple):
            if args[1][0] not in (HOST, "::1"):
                caller = sys._getframe(1).f_code
                if not (
                    args[0].type == socket.SOCK_DGRAM
                    and args[1][1] == 1
                    and caller.co_filename.endswith("/homeassistant/components/network/util.py")
                    and caller.co_name == "async_get_source_ip"
                ):
                    unexpected.append(caller.co_name)
                raise OSError("Non-loopback connection blocked")

    sys.addaudithook(guard)
    return unexpected


def frame(payload):
    return bytes.fromhex("fad40000ffff") + len(payload).to_bytes(2, "little") + payload


@asynccontextmanager
async def controller(port):
    """The HA flow starts its temporary listener in a background task."""
    async with asyncio.timeout(5):
        while True:
            try:
                reader, writer = await asyncio.open_connection(HOST, port)
                break
            except ConnectionRefusedError:
                await asyncio.sleep(0.02)
    try:
        assert await asyncio.wait_for(reader.readexactly(11), 3) == OPENING
        yield reader, writer
    finally:
        writer.close()
        await writer.wait_closed()


async def begin(hass, port):
    manager = hass.config_entries.flow
    form = await manager.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert form["type"] == Flow.FORM and form["step_id"] == "user", form
    schema = ConfigManagerFlowIndexView(manager)._prepare_result_json(form)["data_schema"]
    assert {item["name"] for item in schema} == {"host", "remote_host", "port"}
    assert next(item for item in schema if item["name"] == "port")["default"] == 6969
    flow_id = form["flow_id"]
    progress = await manager.async_configure(
        flow_id, {"host": HOST, "remote_host": HOST, "port": port}
    )
    assert progress["type"] == Flow.SHOW_PROGRESS and progress["step_id"] == "wait", progress
    return flow_id


async def cancel_pairing(hass, port):
    """Cancel while a client is connected. The next flow should reuse the port."""
    flow_id = await begin(hass, port)
    async with controller(port) as (reader, _writer):
        hass.config_entries.flow.async_abort(flow_id)
        assert await asyncio.wait_for(reader.read(1), 3) == b""
    await hass.async_block_till_done()
    assert not hass.config_entries.async_entries(DOMAIN)


async def pair(hass, port):
    manager = hass.config_entries.flow
    flow_id = await begin(hass, port)
    async with controller(port) as (reader, writer):
        writer.write(frame(ID))
        await writer.drain()
        assert await asyncio.wait_for(reader.read(1), 3) == b""
    await hass.async_block_till_done()
    confirm = await manager.async_configure(flow_id)
    assert confirm["type"] == Flow.FORM and confirm["step_id"] == "confirm", confirm
    assert not hass.config_entries.async_entries(DOMAIN)
    result = await manager.async_configure(flow_id, {})
    assert result["type"] == Flow.CREATE_ENTRY, result
    await hass.async_block_till_done()
    entry = result["result"]
    assert entry.source == config_entries.SOURCE_USER
    assert entry.unique_id == entry.data["device_id"] == ID[3:].hex()
    assert entry.data["mode"] == "local_readonly"
    assert "upstream_ip" not in entry.data
    return entry.entry_id


def registry_ids(hass, entry_id):
    entries = hass.config_entries.async_entries(DOMAIN)
    assert len(entries) == 1 and entries[0].entry_id == entry_id
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry_id)
    assert len(entities) == 16
    return {entity.entity_id: entity.id for entity in entities}


async def edit_form(hass, entry_id):
    manager = hass.config_entries.flow
    form = await manager.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_RECONFIGURE, "entry_id": entry_id}
    )
    assert form["type"] == Flow.FORM and form["step_id"] == "reconfigure", form
    schema = ConfigManagerFlowIndexView(manager)._prepare_result_json(form)["data_schema"]
    current = hass.config_entries.async_get_entry(entry_id).data
    assert {item["name"]: item["default"] for item in schema} == {
        "host": current["host"],
        "remote_host": current["remote_host"],
        "port": current["port"],
        "allow_control": current["mode"] == "local",
    }
    return form


async def reconfigure(hass, entry_id, enabled):
    manager = hass.config_entries.flow
    form = await edit_form(hass, entry_id)
    if enabled:
        # A saved weekly plan could otherwise start controlling the boiler immediately.
        weekly = "input_boolean.rinnai_heating_schedule_enabled"
        hass.states.async_set(weekly, "on")
        blocked = await manager.async_configure(form["flow_id"], {"allow_control": True})
        assert blocked["type"] == Flow.FORM and blocked["errors"]["base"] == "disable_weekly"
        assert hass.data[DOMAIN].mode == "local_readonly"
        hass.states.async_remove(weekly)
    result = await manager.async_configure(form["flow_id"], {"allow_control": enabled})
    assert result["type"] == Flow.ABORT and result["reason"] == "reconfigure_successful", result
    await hass.async_block_till_done()


async def change_network(hass, entry_id, ids, port):
    """Validate edits before replacing the listener, keeping the same paired device."""
    manager = hass.config_entries.flow
    entry = hass.config_entries.async_get_entry(entry_id)
    original = dict(entry.data)
    relay = hass.data[DOMAIN]
    form = await edit_form(hass, entry_id)
    async with controller(port) as (reader, writer):
        with socket.socket() as occupied:
            occupied.bind((HOST, 0))
            occupied.listen()
            new_port = occupied.getsockname()[1]
            for change, reason in [
                ({"host": "0.0.0.0"}, "invalid_addresses"),
                ({"remote_host": "bad ip"}, "invalid_addresses"),
                ({"port": new_port}, "cannot_listen"),
            ]:
                outcome = await manager.async_configure(form["flow_id"], change)
                assert outcome["type"] == Flow.FORM and outcome["errors"]["base"] == reason, outcome
                assert entry.data == original and hass.data[DOMAIN] is relay
        writer.write(frame(ID))
        await writer.drain()
        assert await asyncio.wait_for(reader.readexactly(11), 3) == HEARTBEAT_REPLY

        result = await manager.async_configure(
            form["flow_id"], {"port": new_port, "remote_host": "127.0.0.2"}
        )
        assert result["type"] == Flow.ABORT and result["reason"] == "reconfigure_successful", result
        await hass.async_block_till_done()
        assert await asyncio.wait_for(reader.read(1), 3) == b""
    assert registry_ids(hass, entry_id) == ids
    assert entry.unique_id == ID[3:].hex()
    assert entry.data == {**original, "port": new_port, "remote_host": "127.0.0.2"}
    assert hass.data[DOMAIN].allowed_peer == "127.0.0.2"
    # The previous remote is refused on the new port.
    reader, writer = await asyncio.open_connection(HOST, new_port)
    try:
        assert await asyncio.wait_for(reader.read(1), 3) == b""
    finally:
        writer.close()
        await writer.wait_closed()

    # Reproduce an obsolete HA address after a subnet migration. Only bind the
    # actual loopback address, even on systems without an alternate loopback IP.
    assert await hass.config_entries.async_unload(entry_id)
    hass.config_entries.async_update_entry(entry, data={**entry.data, "host": "127.0.0.2"})
    form = await edit_form(hass, entry_id)
    result = await manager.async_configure(
        form["flow_id"], {"host": f" {HOST} ", "remote_host": HOST}
    )
    assert result["type"] == Flow.ABORT and result["reason"] == "reconfigure_successful", result
    await hass.async_block_till_done()
    assert entry.data == {**original, "port": new_port}
    assert registry_ids(hass, entry_id) == ids
    assert hass.data[DOMAIN].host == HOST
    assert not hass.data[DOMAIN].controls_ready
    return new_port


async def verify_mode(hass, port, entry_id, ids, enabled, *, toggle=True):
    assert registry_ids(hass, entry_id) == ids
    mode = "local" if enabled else "local_readonly"
    relay = hass.data[DOMAIN]
    assert relay.mode == mode and relay.upstream_ip is None
    assert not relay.controls_ready, "Controls must wait for fresh reports"
    async with controller(port) as (reader, writer):
        writer.write(frame(report()))
        await writer.drain()
        assert len(await asyncio.wait_for(reader.readexactly(159), 3)) == 159
        await hass.async_block_till_done()
        assert hass.states.is_state("binary_sensor.rinnai_c33_connected", "on")
        assert float(hass.states.get("sensor.rinnai_c33_dhw_target_temperature").state) == 43
        attrs = hass.states.get("sensor.rinnai_c33_last_packet").attributes
        assert attrs["mode"] == mode and attrs["controls_ready"] is enabled
        assert relay.controls_ready is enabled
        if not enabled:
            try:
                await hass.services.async_call(
                    DOMAIN, "set_dhw_temperature", {"temperature": 43}, blocking=True
                )
            except HomeAssistantError:
                pass
            else:
                raise AssertionError("Write service accepted a read-only request")
        writer.write(frame(ID))
        await writer.drain()
        assert await asyncio.wait_for(reader.readexactly(11), 3) == HEARTBEAT_REPLY
        if toggle:
            # Reconfigure without manually disconnecting the synthetic remote.
            await reconfigure(hass, entry_id, not enabled)
            assert await asyncio.wait_for(reader.read(1), 3) == b""


async def verify_import_guard(hass, entry_id):
    """A YAML import remains managed by YAML, even with the same remote ID."""
    config = dict(hass.config_entries.async_get_entry(entry_id).data)
    await hass.config_entries.async_remove(entry_id)
    manager = hass.config_entries.flow
    imported = await manager.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_IMPORT}, data=config
    )
    assert imported["type"] == Flow.CREATE_ENTRY, imported
    await hass.async_block_till_done()
    entry = imported["result"]
    result = await manager.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_RECONFIGURE, "entry_id": entry.entry_id}
    )
    assert result["type"] == Flow.ABORT and result["reason"] == "yaml_managed", result
    assert entry.data == config


async def main():
    unexpected = isolate()
    bootstrap.DEFAULT_INTEGRATIONS = bootstrap.DEFAULT_INTEGRATIONS - {"marketplace"}
    root = Path(__file__).resolve().parents[1]
    with socket.socket() as a, socket.socket() as b:
        a.bind((HOST, 0))
        b.bind((HOST, 0))
        http_port, port = a.getsockname()[1], b.getsockname()[1]
    config = {"http": {"server_host": HOST, "server_port": http_port}}
    with tempfile.TemporaryDirectory(prefix="c33-ui-") as folder:
        Path(folder, "custom_components").symlink_to(
            root / "custom_components", target_is_directory=True
        )
        hass = HomeAssistant(folder)
        setup_loader(hass)
        try:
            assert await async_from_config_dict(config, hass) is hass
            await hass.async_start()
            await cancel_pairing(hass, port)
            entry_id = await pair(hass, port)
            ids = registry_ids(hass, entry_id)
            await verify_mode(hass, port, entry_id, ids, False)
            await verify_mode(hass, port, entry_id, ids, True)
            assert hass.data[DOMAIN].mode == "local_readonly"
            assert registry_ids(hass, entry_id) == ids
            port = await change_network(hass, entry_id, ids, port)
            await verify_mode(hass, port, entry_id, ids, False, toggle=False)
            # Test persistence with no YAML import path and the saved UI entry only.
            await hass.async_stop()
            hass = HomeAssistant(folder)
            setup_loader(hass)
            assert await async_from_config_dict(config, hass) is hass
            await hass.async_start()
            await hass.async_block_till_done()
            await verify_mode(hass, port, entry_id, ids, False, toggle=False)
            await verify_import_guard(hass, entry_id)
        finally:
            await hass.async_stop()
    assert not unexpected, unexpected
    print(
        json.dumps(
            {
                "result": "PASS",
                "ui_pairing": True,
                "entities_preserved": len(ids),
                "cancel_releases_port": True,
                "reconfigure_network": True,
                "failed_edits_keep_connection": True,
                "weekly_interlock": True,
                "yaml_reconfigure_blocked": True,
                "cold_boot_read_only": True,
                "modes": ["local_readonly", "local", "local_readonly"],
                "unexpected_external_attempts": len(unexpected),
            }
        )
    )


if __name__ == "__main__":
    asyncio.run(asyncio.wait_for(main(), timeout=90))
