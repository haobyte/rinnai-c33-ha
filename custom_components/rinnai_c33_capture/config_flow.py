"""HA setup for a single C33. Pair in read-only mode, enable writes separately."""

from __future__ import annotations

import asyncio

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import config_validation as cv

from . import CONFIG_SCHEMA, DOMAIN
from .pairing import identify, validate_addresses


class RinnaiConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1
    _task = None
    _settings = None
    _problem = None

    async def async_step_import(self, user_input):
        conf = CONFIG_SCHEMA({DOMAIN: user_input})[DOMAIN]
        conf["device_id"] = conf["device_id"].lower()
        await self.async_set_unique_id(conf["device_id"])
        self._abort_if_unique_id_configured()
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        return self.async_create_entry(title="林内壁挂炉", data=conf)

    async def async_step_user(self, user_input=None):
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        errors = {}
        if user_input is not None:
            host = user_input["host"].strip()
            peer = user_input["remote_host"].strip()
            try:
                validate_addresses(host, peer)
            except ValueError:
                errors["base"] = "invalid_addresses"
            else:
                self._settings = dict(host=host, remote_host=peer, port=user_input["port"])
                return await self.async_step_wait()
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required("host"): str,
                    vol.Required("remote_host"): str,
                    vol.Required("port", default=6969): cv.port,
                }
            ),
            errors=errors,
        )

    async def async_step_wait(self, user_input=None):
        if self._task is None:
            self._task = self.hass.async_create_task(identify(**self._settings))
        if not self._task.done():
            return self.async_show_progress(
                step_id="wait",
                progress_action="waiting",
                description_placeholders={
                    "host": self._settings["host"],
                    "remote": self._settings["remote_host"],
                },
                progress_task=self._task,
            )
        try:
            self._settings["device_id"] = self._task.result()
        except TimeoutError:
            self._problem = "timeout"
        except OSError:
            self._problem = "cannot_listen"
        return self.async_show_progress_done(next_step_id="confirm")

    async def async_step_confirm(self, user_input=None):
        if self._problem:
            return self.async_abort(reason=self._problem)
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        if user_input is None:
            return self.async_show_form(
                step_id="confirm",
                data_schema=vol.Schema({}),
                description_placeholders={"remote": self._settings["remote_host"]},
            )
        conf = CONFIG_SCHEMA({DOMAIN: dict(self._settings, mode="local_readonly")})[DOMAIN]
        await self.async_set_unique_id(conf["device_id"])
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title="林内壁挂炉", data=conf)

    async def async_step_reconfigure(self, user_input=None):
        entry = self._get_reconfigure_entry()
        if entry.source != config_entries.SOURCE_USER:
            return self.async_abort(reason="yaml_managed")
        errors = {}
        current = entry.data
        if user_input is not None:
            host = user_input["host"].strip()
            peer = user_input["remote_host"].strip()
            port = user_input["port"]
            enable = user_input["allow_control"]
            try:
                validate_addresses(host, peer)
                if (host, port) != (current["host"], current["port"]):
                    # Probe the local bind without accepting clients or interrupting
                    # the existing listener. The remote initiates its connection.
                    probe = await asyncio.get_running_loop().create_server(
                        asyncio.Protocol, host, port, start_serving=False
                    )
                    probe.close()
                    await probe.wait_closed()
            except ValueError:
                errors["base"] = "invalid_addresses"
            except OSError:
                errors["base"] = "cannot_listen"
            else:
                weekly = self.hass.states.get("input_boolean.rinnai_heating_schedule_enabled")
                if enable and weekly is not None and weekly.state != "off":
                    errors["base"] = "disable_weekly"
                else:
                    return self.async_update_reload_and_abort(
                        entry,
                        data_updates={
                            "host": host,
                            "remote_host": peer,
                            "port": port,
                            "mode": "local" if enable else "local_readonly",
                        },
                        reload_even_if_entry_is_unchanged=False,
                    )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema(
                {
                    vol.Required("host", default=current["host"]): str,
                    vol.Required("remote_host", default=current["remote_host"]): str,
                    vol.Required("port", default=current["port"]): cv.port,
                    vol.Required("allow_control", default=current["mode"] == "local"): bool,
                }
            ),
            errors=errors,
        )

    @callback
    def async_remove(self):
        if self._task and not self._task.done():
            self._task.cancel()
        super().async_remove()
