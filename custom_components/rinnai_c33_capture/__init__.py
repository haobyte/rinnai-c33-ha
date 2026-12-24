"""Rinnai relay and acknowledged controls for Home Assistant.

Based on 948462448/rinnai-c33-ha (MIT); hardened stream parsing and command ACKs.
"""

from __future__ import annotations

import logging
from pathlib import Path

import homeassistant.helpers.config_validation as cv
import voluptuous as vol
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import SOURCE_IMPORT
from homeassistant.const import EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import HomeAssistant, SupportsResponse
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers import entity_registry as er

from .entity import LEGACY_CONTROLS, Runtime, unique_id
from .pairing import validate_addresses
from .protocol import (
    DHW_MAX_C,
    DHW_MIN_C,
    HEATING_MAX_C,
    HEATING_MIN_C,
    HEATING_TEMPERATURE,
    whole_celsius,
)
from .schedule import custom1_enabled, decode_hours, encode_hours, format_intervals
from .transport import CommandError, Relay

DOMAIN = "rinnai_c33_capture"
PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.NUMBER, Platform.SWITCH]
SERVICES = (
    "get_reported_fields",
    "refresh_snapshot",
    "read_native_custom1",
    "set_native_custom1",
    "set_native_custom1_enabled",
    "set_dhw_temperature",
    "set_heating_temperature",
    "set_heating",
    "set_fast_hot_water",
)
_LOGGER = logging.getLogger(__name__)
FIELDS = {
    0x14: ("sensor.rinnai_c33_dhw_target_temperature", "生活热水目标温度", "temperature"),
    0x16: ("sensor.rinnai_c33_heating_target_temperature", "采暖设定温度", "temperature"),
    0x13: ("sensor.rinnai_c33_fast_hot_water_state", "快速热水状态", "switch"),
    0x18: ("sensor.rinnai_c33_heating_state", "采暖状态", "switch"),
    0x42: ("sensor.rinnai_c33_field_42", "原始字段 42", "raw"),
    0x43: ("sensor.rinnai_c33_field_43", "原始字段 43", "raw"),
    0x47: ("sensor.rinnai_c33_field_47", "原始字段 47", "raw"),
}


def _temperature_schema(minimum: int, maximum: int) -> vol.Schema:
    def validate(value):
        try:
            return whole_celsius(value)
        except ValueError as exc:
            raise vol.Invalid("Expected an integer Celsius temperature") from exc

    return vol.Schema(
        {vol.Required("temperature"): vol.All(validate, vol.Range(min=minimum, max=maximum))}
    )


def _mode_config(conf):
    if conf["mode"] == "proxy" and not conf.get("upstream_ip"):
        raise vol.Invalid("upstream_ip required for proxy mode")
    if conf["mode"] != "proxy" and ("upstream_ip" in conf or not conf.get("remote_host")):
        raise vol.Invalid("LAN mode requires remote_host and no upstream_ip")
    try:
        validate_addresses(conf["host"], conf["remote_host"])
    except ValueError as exc:
        raise vol.Invalid("Set host and remote_host to separate private IPv4 addresses") from exc
    return conf


CONFIG_SCHEMA = vol.Schema(
    {
        DOMAIN: vol.All(
            vol.Schema(
                {
                    vol.Required("host"): cv.string,
                    vol.Optional("port", default=6969): cv.port,
                    vol.Optional("mode", default="local_readonly"): vol.In(
                        ["proxy", "local_readonly", "local"]
                    ),
                    vol.Optional("upstream_ip"): cv.string,
                    vol.Optional("upstream_port", default=6969): cv.port,
                    vol.Required("device_id"): vol.All(str, vol.Match(r"^[0-9a-fA-F]{8}$")),
                    vol.Required("remote_host"): cv.string,
                    vol.Optional("command_timeout", default=8): vol.All(
                        vol.Coerce(float), vol.Range(min=1, max=20)
                    ),
                    vol.Optional("stale_after", default=120): vol.All(
                        vol.Coerce(int), vol.Range(min=60, max=600)
                    ),
                }
            ),
            _mode_config,
        )
    },
    extra=vol.ALLOW_EXTRA,
)


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    await hass.http.async_register_static_paths(
        [
            StaticPathConfig(
                "/rinnai-c33/native-schedule-card.js",
                str(Path(__file__).parent / "frontend" / "native-schedule-card.js"),
                False,
            )
        ]
    )
    if DOMAIN in config:
        conf = dict(config[DOMAIN], device_id=config[DOMAIN]["device_id"].lower())
        entries = hass.config_entries.async_entries(DOMAIN)
        if entries:
            if entries[0].source != SOURCE_IMPORT:
                _LOGGER.error("An existing UI entry cannot be changed by YAML. Use Reconfigure")
                return False
            if len(entries) != 1 or entries[0].unique_id != conf["device_id"]:
                _LOGGER.error("Only one Rinnai controller is supported; YAML identity differs")
                return False
            hass.config_entries.async_update_entry(entries[0], data=conf)
        else:
            hass.async_create_task(
                hass.config_entries.flow.async_init(
                    DOMAIN, context={"source": SOURCE_IMPORT}, data=conf
                )
            )
    return True


async def async_setup_entry(hass, entry):
    conf = entry.data
    runtime = entry.runtime_data = Runtime(hass, conf["device_id"])
    registry = er.async_get(hass)
    # The upgraded package must no longer load these three template entities.
    # HA's migration API preserves entity IDs, history and user customizations.
    for entity_id, old_unique_id in LEGACY_CONTROLS.items():
        old_id = registry.async_get_entity_id(entity_id.split(".")[0], "template", old_unique_id)
        if old_id:
            registry.async_update_entity_platform(
                old_id,
                DOMAIN,
                new_config_entry_id=entry.entry_id,
                new_unique_id=unique_id(conf["device_id"], entity_id),
            )
    for entity, name, _ in FIELDS.values():
        runtime.set(entity, "unavailable", {"friendly_name": name})

    def update_state(values):
        for field, (entity, name, kind) in FIELDS.items():
            if field not in values:
                runtime.set(entity, "unavailable", {"friendly_name": name})
                continue
            value = values[field]
            attrs = {
                "friendly_name": name,
                "field": f"{field:02x}",
                "source": "device report or acknowledged command",
            }
            if kind == "temperature":
                attrs.update(unit_of_measurement="°C", device_class="temperature")
            if field == 0x16:
                attrs["source"] = "device report"
            runtime.set(entity, ("on" if value else "off") if kind == "switch" else value, attrs)

    def update_status(status):
        online = status["online"]
        runtime.set(
            "binary_sensor.rinnai_c33_connected",
            "on" if online else "off",
            {"friendly_name": "林内连接", "device_class": "connectivity"},
        )
        runtime.set("sensor.rinnai_c33_last_packet", "connected" if online else "offline", status)
        reports = status.get("reported_fields", {})
        schedule_fields = {
            key: value
            for key, value in reports.items()
            if key in ("19", "1a", "1b", "1c", "1d", "1e", "1f", "20")
        }
        received = all(key in reports for key in ("1a", "1b", "1c", "1d", "1e"))
        enabled = custom1_enabled(reports) if online else None
        activation = "unknown" if enabled is None else "on" if enabled else "off"
        runtime.set("switch.rinnai_native_custom1_enabled", activation, {})
        hours = None
        if online and "1d" in reports:
            try:
                hours = decode_hours(bytes.fromhex(reports["1d"]))
            except ValueError:
                pass
        runtime.set(
            "sensor.rinnai_c33_native_custom1",
            format_intervals(hours) if hours is not None else "unavailable",
            {
                "friendly_name": "原厂自定义1时段",
                "field": "1d",
                "selected_hours": hours if hours is not None else [],
                "decoded": hours is not None,
                "source": "device report; bitmap matched original-app screenshot",
                "activation": activation,
                "recurrence": "unverified",
                "read_only": not status["controls_ready"],
                "transport_mode": status["mode"],
                "lan_clock_sent": status["lan_clock_sent"],
                "lan_heartbeats": status["lan_heartbeats"],
                "write_service": DOMAIN + ".set_native_custom1",
            },
        )
        runtime.set(
            "sensor.rinnai_c33_native_schedule_readback",
            (
                "自定义1已回读；"
                + {True: "预约已开启", False: "预约已关闭", None: "启用状态未知"}[enabled]
                if hours is not None
                else "原始数据已收到，待解码"
                if received
                else "等待设备上报"
            )
            if online
            else "unavailable",
            {
                "friendly_name": "原厂采暖预约回读",
                "raw_fields": schedule_fields if online else {},
                "custom1_decoded": hours is not None,
                "note": "重复规则未确认；HA本地周计划独立，不会自动导入",
            },
        )
        if not online:
            for entity, name, _ in FIELDS.values():
                runtime.set(entity, "unavailable", {"friendly_name": name})

    relay = Relay(
        host=conf["host"],
        port=conf["port"],
        mode=conf.get("mode", "proxy"),
        upstream_ip=conf.get("upstream_ip"),
        upstream_port=conf["upstream_port"],
        device_id=conf["device_id"],
        allowed_peer=conf["remote_host"],
        command_timeout=conf["command_timeout"],
        stale_after=conf["stale_after"],
        on_state=update_state,
        on_status=update_status,
    )
    try:
        await relay.start()
    except OSError as error:
        await relay.stop()
        raise ConfigEntryNotReady("Relay listener is not ready") from error
    except ValueError:
        await relay.stop()
        raise
    hass.data[DOMAIN] = relay
    runtime.relay = relay
    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except BaseException:
        await relay.stop()
        hass.data.pop(DOMAIN, None)
        raise

    async def send(field, value):
        try:
            await relay.send(field, value)
        except (CommandError, ValueError, OSError) as error:
            raise HomeAssistantError(str(error)) from error

    async def temperature(call):
        await send(0x14, call.data["temperature"])

    async def heating_temperature(call):
        await send(HEATING_TEMPERATURE, call.data["temperature"])

    async def heating(call):
        await send(0x18, int(call.data["enabled"]))

    async def fast_water(call):
        await send(0x13, int(call.data["enabled"]))

    async def readback(_call):
        return relay.readback()

    hass.services.async_register(
        DOMAIN,
        "get_reported_fields",
        readback,
        schema=vol.Schema({}),
        supports_response=SupportsResponse.ONLY,
    )

    async def refresh(_call):
        try:
            return await relay.refresh_snapshot()
        except (CommandError, OSError) as error:
            raise HomeAssistantError(str(error)) from error

    hass.services.async_register(
        DOMAIN,
        "refresh_snapshot",
        refresh,
        schema=vol.Schema({}),
        supports_response=SupportsResponse.ONLY,
    )

    def hours_list(value):
        try:
            encode_hours(value)
        except ValueError as error:
            raise vol.Invalid(str(error)) from error
        return value

    async def read_native(_call):
        try:
            return await relay.read_native_custom1()
        except (CommandError, ValueError, OSError) as error:
            raise HomeAssistantError(str(error)) from error

    async def write_native(call):
        if hass.states.is_state("input_boolean.rinnai_heating_schedule_enabled", "on"):
            raise HomeAssistantError("请先关闭独立的 HA 本地周计划，再编辑原厂预约")
        try:
            return await relay.set_native_custom1(call.data["hours"], call.data["expected_hours"])
        except (CommandError, ValueError, OSError) as error:
            raise HomeAssistantError(str(error)) from error

    async def activate_native(call):
        enabled = call.data["enabled"]
        if enabled and hass.states.is_state("input_boolean.rinnai_heating_schedule_enabled", "on"):
            raise HomeAssistantError("请先关闭 HA 本地周计划，再开启自定义1预约")
        try:
            return await relay.set_native_custom1_enabled(enabled)
        except (CommandError, ValueError, OSError) as error:
            raise HomeAssistantError(str(error)) from error

    hass.services.async_register(
        DOMAIN,
        "read_native_custom1",
        read_native,
        schema=vol.Schema({}),
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "set_native_custom1",
        write_native,
        schema=vol.Schema(
            {vol.Required("hours"): hours_list, vol.Required("expected_hours"): hours_list}
        ),
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "set_native_custom1_enabled",
        activate_native,
        schema=vol.Schema({vol.Required("enabled"): cv.boolean}),
        supports_response=SupportsResponse.OPTIONAL,
    )

    hass.services.async_register(
        DOMAIN,
        "set_dhw_temperature",
        temperature,
        schema=_temperature_schema(DHW_MIN_C, DHW_MAX_C),
    )
    hass.services.async_register(
        DOMAIN,
        "set_heating_temperature",
        heating_temperature,
        schema=_temperature_schema(HEATING_MIN_C, HEATING_MAX_C),
    )
    for name, handler in [("set_heating", heating), ("set_fast_hot_water", fast_water)]:
        hass.services.async_register(
            DOMAIN, name, handler, schema=vol.Schema({vol.Required("enabled"): cv.boolean})
        )

    async def stop(_event):
        await relay.stop()

    entry.async_on_unload(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, stop))
    return True


async def async_unload_entry(hass, entry):
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    await entry.runtime_data.relay.stop()
    for service in SERVICES:
        hass.services.async_remove(DOMAIN, service)
    hass.data.pop(DOMAIN, None)
    return True
