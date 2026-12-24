"""Standard registered sensors backed by device reports."""

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import EntityCategory, UnitOfTemperature

from . import FIELDS
from .entity import RinnaiEntity


async def async_setup_entry(hass, entry, async_add_entities):
    definitions = [(entity_id, name, kind) for entity_id, name, kind in FIELDS.values()]
    definitions += [
        ("sensor.rinnai_c33_last_packet", "通信状态", "diagnostic"),
        ("sensor.rinnai_c33_native_custom1", "原厂自定义1时段", "schedule"),
        ("sensor.rinnai_c33_native_schedule_readback", "原厂采暖预约回读", "diagnostic"),
    ]
    async_add_entities(RinnaiSensor(entry.runtime_data, *definition) for definition in definitions)


class RinnaiSensor(RinnaiEntity, SensorEntity):
    def __init__(self, runtime, entity_id, name, kind):
        super().__init__(runtime, entity_id, name)
        self.source_id = entity_id
        if kind == "temperature":
            self._attr_device_class = SensorDeviceClass.TEMPERATURE
            self._attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
        if kind in ("raw", "diagnostic", "switch"):
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def available(self):
        return self.source_id.endswith("_last_packet") or self.known(self.source_id)

    @property
    def native_value(self):
        value = self.reported(self.source_id)[0]
        return None if value == "unavailable" else value

    @property
    def extra_state_attributes(self):
        return {
            k: v
            for k, v in self.reported(self.source_id)[1].items()
            if k not in ("friendly_name", "unit_of_measurement", "device_class")
        }
