"""Image entity showing the latest brew's flow graph."""

from __future__ import annotations

from homeassistant.components.image import ImageEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import DifluidConfigEntry
from .device import DifluidDevice
from .entity import DifluidEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DifluidConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([FlowGraph(hass, entry.runtime_data)])


class FlowGraph(DifluidEntity, ImageEntity):
    """The newest flow graph (weight and flow over time) as SVG."""

    _attr_content_type = "image/svg+xml"

    def __init__(self, hass: HomeAssistant, device: DifluidDevice) -> None:
        DifluidEntity.__init__(self, device, "flow_graph")
        ImageEntity.__init__(self, hass)
        self._svg = device.history.latest_svg
        if self._svg:
            self._attr_image_last_updated = dt_util.utcnow()

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.device.history.add_listener(self._handle_update))

    @callback
    def _handle_update(self) -> None:
        svg = self.device.history.latest_svg
        if svg and svg != self._svg:
            self._svg = svg
            self._attr_image_last_updated = dt_util.utcnow()
            self.async_write_ha_state()

    async def async_image(self) -> bytes | None:
        return self._svg.encode() if self._svg else None
