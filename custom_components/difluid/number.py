"""Numbers: R2 average-test count, coffee dose for extraction yield."""

from __future__ import annotations

from homeassistant.components.number import NumberMode, RestoreNumber
from homeassistant.const import EntityCategory, UnitOfMass
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import DifluidConfigEntry
from .const import KIND_R2
from .device import DifluidDevice
from .entity import DifluidEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DifluidConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    device = entry.runtime_data
    if device.kind == KIND_R2:
        async_add_entities([AverageCount(device)])
    else:
        async_add_entities([Dose(device)])


class AverageCount(DifluidEntity, RestoreNumber):
    """How many measurements the 'Average test' button takes."""

    _attr_native_min_value = 1
    _attr_native_max_value = 10
    _attr_native_step = 1
    _attr_mode = NumberMode.BOX
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:counter"

    def __init__(self, device: DifluidDevice) -> None:
        super().__init__(device, "average_count")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last := await self.async_get_last_number_data()) and last.native_value:
            self.device.average_count = int(last.native_value)

    @property
    def native_value(self) -> float:
        return self.device.average_count

    async def async_set_native_value(self, value: float) -> None:
        self.device.average_count = int(value)
        self.async_write_ha_state()


class Dose(DifluidEntity, RestoreNumber):
    """Coffee dose; saved with each brew so extraction yield can be computed."""

    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 0.1
    _attr_native_unit_of_measurement = UnitOfMass.GRAMS
    _attr_mode = NumberMode.BOX
    _attr_icon = "mdi:coffee-outline"

    def __init__(self, device: DifluidDevice) -> None:
        super().__init__(device, "dose")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last := await self.async_get_last_number_data()) and last.native_value:
            self.device.dose = last.native_value

    @property
    def native_value(self) -> float | None:
        return self.device.dose

    async def async_set_native_value(self, value: float) -> None:
        self.device.dose = value or None
        self.async_write_ha_state()
