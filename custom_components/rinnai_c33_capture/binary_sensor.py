"""Connectivity belongs to the same device as the controls."""

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory

from .entity import RinnaiEntity


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([RinnaiConnection(entry.runtime_data)])


class RinnaiConnection(RinnaiEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, runtime):
        super().__init__(runtime, "binary_sensor.rinnai_c33_connected", "连接")

    @property
    def is_on(self):
        return bool(self.runtime.relay and self.runtime.relay.available)
