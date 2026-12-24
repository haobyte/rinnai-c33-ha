"""Push-only entities sharing one registry device and the existing relay."""

from homeassistant.core import callback
from homeassistant.helpers.entity import DeviceInfo, Entity

DOMAIN = "rinnai_c33_capture"
LEGACY_CONTROLS = {
    "number.rinnai_dhw_temperature": "rinnai_mobile_dhw_temperature",
    "switch.rinnai_heating": "rinnai_mobile_heating",
    "switch.rinnai_fast_hot_water": "rinnai_mobile_fast_hot_water",
}


def unique_id(device_id, entity_id):
    return f"{device_id}_{entity_id}"


class Runtime:
    def __init__(self, hass, device_id):
        self.hass, self.device_id = hass, device_id
        self.states = {}
        self.listeners = {}
        self.relay = None

    @callback
    def set(self, entity_id, value, attributes):
        if self.states.get(entity_id) == (value, attributes):
            return
        self.states[entity_id] = (value, attributes)
        for listener, source in tuple(self.listeners.items()):
            if source == entity_id or entity_id == "binary_sensor.rinnai_c33_connected":
                listener()


class RinnaiEntity(Entity):
    _attr_should_poll = False
    _attr_has_entity_name = True

    def __init__(self, runtime, entity_id, name):
        self.runtime = runtime
        self.entity_id = entity_id  # Registry overrides this if the owner renamed it.
        self._attr_unique_id = unique_id(runtime.device_id, entity_id)
        self._attr_name = name
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, runtime.device_id)},
            name="林内壁挂炉",
            manufacturer="Rinnai",
            model="C33 协议 / HF-LPB100 控制器",
        )

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.runtime.listeners[self.async_write_ha_state] = getattr(
            self, "source_id", self.entity_id
        )
        self.async_on_remove(lambda: self.runtime.listeners.pop(self.async_write_ha_state, None))

    def reported(self, entity_id):
        return self.runtime.states.get(entity_id, ("unavailable", {}))

    def known(self, entity_id):
        return bool(
            self.runtime.relay
            and self.runtime.relay.available
            and self.reported(entity_id)[0] not in (None, "unknown", "unavailable")
        )
