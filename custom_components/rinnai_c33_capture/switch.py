"""Native switches preserve manual heating override behavior."""

from homeassistant.components.switch import SwitchEntity
from homeassistant.exceptions import HomeAssistantError

from .entity import DOMAIN, RinnaiEntity


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities(
        [
            RinnaiSwitch(entry.runtime_data, "heating", "采暖", "mdi:radiator"),
            RinnaiSwitch(entry.runtime_data, "fast_hot_water", "快速热水", "mdi:water-boiler"),
            RinnaiSwitch(
                entry.runtime_data,
                "native_custom1_enabled",
                "自定义1预约",
                "mdi:calendar-clock",
                source_id="switch.rinnai_native_custom1_enabled",
            ),
        ]
    )


class RinnaiSwitch(RinnaiEntity, SwitchEntity):
    def __init__(self, runtime, key, name, icon, *, source_id=None):
        super().__init__(runtime, "switch.rinnai_" + key, name)
        self.key = key
        self.source_id = source_id or "sensor.rinnai_c33_" + key + "_state"
        self._attr_icon = icon

    @property
    def available(self):
        return self.known(self.source_id)

    @property
    def is_on(self):
        return self.reported(self.source_id)[0] == "on"

    async def _set(self, enabled):
        if not self.runtime.relay.controls_ready:
            raise HomeAssistantError("当前只读或设备未就绪，未修改控制项和周计划")
        if self.key == "heating" and self.hass.states.get(
            "input_boolean.rinnai_heating_schedule_enabled"
        ):
            await self.hass.services.async_call(
                "input_boolean",
                "turn_off",
                {"entity_id": "input_boolean.rinnai_heating_schedule_enabled"},
                blocking=True,
                context=self._context,
            )
        await self.hass.services.async_call(
            DOMAIN, "set_" + self.key, {"enabled": enabled}, blocking=True, context=self._context
        )

    async def async_turn_on(self, **kwargs):
        await self._set(True)

    async def async_turn_off(self, **kwargs):
        await self._set(False)
