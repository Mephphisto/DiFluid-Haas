"""Buttons: R2 tests, scale tare and timer."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from bleak.exc import BleakError

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import DifluidConfigEntry
from . import protocol as p
from .const import KIND_R2
from .device import DifluidDevice
from .entity import DifluidEntity


@dataclass(frozen=True, kw_only=True)
class DifluidButtonDescription(ButtonEntityDescription):
    frame: Callable[[DifluidDevice], bytes]


R2_BUTTONS = (
    DifluidButtonDescription(
        key="single_test", icon="mdi:water-check", frame=lambda _d: p.R2_CMD_SINGLE_TEST
    ),
    DifluidButtonDescription(
        key="average_test",
        icon="mdi:water-sync",
        frame=lambda d: p.r2_average_test(d.average_count),
    ),
    DifluidButtonDescription(
        key="calibrate",
        icon="mdi:tune-vertical",
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
        frame=lambda _d: p.R2_CMD_CALIBRATE_FRAME,
    ),
)

SCALE_BUTTONS = (
    DifluidButtonDescription(key="tare", icon="mdi:scale-balance", frame=lambda _d: p.SCALE_TARE),
    DifluidButtonDescription(
        key="timer_start", icon="mdi:timer-play-outline", frame=lambda _d: p.SCALE_TIMER_START
    ),
    DifluidButtonDescription(
        key="timer_stop", icon="mdi:timer-stop-outline", frame=lambda _d: p.SCALE_TIMER_STOP
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DifluidConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    device = entry.runtime_data
    descs = R2_BUTTONS if device.kind == KIND_R2 else SCALE_BUTTONS
    async_add_entities(DifluidButton(device, d) for d in descs)


class DifluidButton(DifluidEntity, ButtonEntity):
    """Sends one command to the device."""

    entity_description: DifluidButtonDescription

    def __init__(self, device: DifluidDevice, desc: DifluidButtonDescription) -> None:
        super().__init__(device, desc.key)
        self.entity_description = desc

    async def async_press(self) -> None:
        try:
            await self.device.async_command(self.entity_description.frame(self.device))
        except (BleakError, TimeoutError) as err:
            raise HomeAssistantError(
                f"{self.device.name} is not reachable; is it switched on? ({err})"
            ) from err
