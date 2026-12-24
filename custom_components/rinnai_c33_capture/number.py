"""Temperature controls for domestic hot water and space heating."""

from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.const import UnitOfTemperature
from homeassistant.exceptions import HomeAssistantError

from .entity import DOMAIN, RinnaiEntity
from .protocol import HEATING_MAX_C, HEATING_MIN_C


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities(
        [RinnaiDhwTemperature(entry.runtime_data), RinnaiHeatingTemperature(entry.runtime_data)]
    )


class RinnaiTemperature(RinnaiEntity, NumberEntity):
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_device_class = NumberDeviceClass.TEMPERATURE
    _attr_mode = NumberMode.SLIDER

    @property
    def available(self):
        return self.known(self.source_id)

    @property
    def native_value(self):
        return self.reported(self.source_id)[0] if self.available else None

    async def async_set_native_value(self, value):
        if not float(value).is_integer():
            raise HomeAssistantError("温度须为整数")
        await self.hass.services.async_call(
            DOMAIN,
            self.set_service,
            {"temperature": int(value)},
            blocking=True,
            context=self._context,
        )


class RinnaiDhwTemperature(RinnaiTemperature):
    _attr_native_min_value = 30
    _attr_native_max_value = 65
    _attr_icon = "mdi:water-thermometer"
    source_id = "sensor.rinnai_c33_dhw_target_temperature"
    set_service = "set_dhw_temperature"

    def __init__(self, runtime):
        super().__init__(runtime, "number.rinnai_dhw_temperature", "生活热水温度")


class RinnaiHeatingTemperature(RinnaiTemperature):
    _attr_native_min_value = HEATING_MIN_C
    _attr_native_max_value = HEATING_MAX_C
    _attr_icon = "mdi:radiator"
    source_id = "sensor.rinnai_c33_heating_target_temperature"
    set_service = "set_heating_temperature"

    def __init__(self, runtime):
        super().__init__(runtime, "number.rinnai_heating_temperature", "采暖设定温度")
