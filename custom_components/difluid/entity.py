"""Base entity for DiFluid."""

from __future__ import annotations

from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN, KIND_R2
from .device import DifluidDevice


class DifluidEntity(Entity):
    """Common device info and update wiring."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, device: DifluidDevice, key: str) -> None:
        self.device = device
        self._attr_unique_id = f"{device.address}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device.address)},
            connections={(CONNECTION_BLUETOOTH, device.address)},
            manufacturer="DiFluid",
            model="R2 Extract" if device.kind == KIND_R2 else "Microbalance",
            name=device.name,
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.device.add_listener(self._handle_update))

    def _handle_update(self) -> None:
        self.async_write_ha_state()
