"""DiFluid R2 Extract and Microbalance integration."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS, EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import Event, HomeAssistant

from .const import CONF_KIND, KIND_R2
from .device import DifluidDevice
from .history import async_get_history

PLATFORMS_R2 = [Platform.BUTTON, Platform.NUMBER, Platform.SENSOR]
PLATFORMS_SCALE = [Platform.BUTTON, Platform.IMAGE, Platform.NUMBER, Platform.SENSOR]

type DifluidConfigEntry = ConfigEntry[DifluidDevice]


def _platforms(entry: ConfigEntry) -> list[Platform]:
    return PLATFORMS_R2 if entry.data[CONF_KIND] == KIND_R2 else PLATFORMS_SCALE


async def async_setup_entry(hass: HomeAssistant, entry: DifluidConfigEntry) -> bool:
    """Set up a DiFluid device from a config entry."""
    history = await async_get_history(hass)
    device = DifluidDevice(
        hass, entry.data[CONF_ADDRESS].upper(), entry.title, entry.data[CONF_KIND], history
    )
    entry.runtime_data = device
    await hass.config_entries.async_forward_entry_setups(entry, _platforms(entry))
    # The device may be asleep; we connect whenever it advertises.
    await device.async_start()

    async def _stop(_event: Event) -> None:
        await device.async_stop()

    entry.async_on_unload(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _stop))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: DifluidConfigEntry) -> bool:
    """Unload a config entry."""
    ok = await hass.config_entries.async_unload_platforms(entry, _platforms(entry))
    if ok:
        await entry.runtime_data.async_stop()
    return ok
