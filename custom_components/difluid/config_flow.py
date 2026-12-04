"""Config flow for DiFluid: pick a discovered R2 or Microbalance."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_discovered_service_info,
)
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_ADDRESS

from .const import CONF_KIND, DOMAIN, KIND_R2, KIND_SCALE
from .protocol import SERVICE_TO_KIND, DeviceKind


def _kind(info: BluetoothServiceInfoBleak) -> str | None:
    for uuid in info.service_uuids:
        kind = SERVICE_TO_KIND.get(uuid.lower())
        if kind is DeviceKind.R2:
            return KIND_R2
        if kind is DeviceKind.SCALE:
            return KIND_SCALE
    return None


def _title(info: BluetoothServiceInfoBleak, kind: str) -> str:
    default = "DiFluid R2" if kind == KIND_R2 else "DiFluid Microbalance"
    name = info.name or ""
    if not name or name.replace(":", "").replace("-", "").upper() == info.address.replace(":", "").upper():
        return f"{default} {info.address[-5:]}"
    return name


class DifluidConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for DiFluid."""

    VERSION = 1

    def __init__(self) -> None:
        self._discovery: BluetoothServiceInfoBleak | None = None
        self._devices: dict[str, BluetoothServiceInfoBleak] = {}

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        kind = _kind(discovery_info)
        if kind is None:
            return self.async_abort(reason="not_supported")
        await self.async_set_unique_id(discovery_info.address)
        self._abort_if_unique_id_configured()
        self._discovery = discovery_info
        self.context["title_placeholders"] = {"name": _title(discovery_info, kind)}
        return await self.async_step_bluetooth_confirm()

    async def async_step_bluetooth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        assert self._discovery is not None
        kind = _kind(self._discovery) or KIND_SCALE
        title = _title(self._discovery, kind)
        if user_input is not None:
            return self.async_create_entry(
                title=title, data={CONF_ADDRESS: self._discovery.address, CONF_KIND: kind}
            )
        self._set_confirm_only()
        return self.async_show_form(
            step_id="bluetooth_confirm", description_placeholders={"name": title}
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            info = self._devices[user_input[CONF_ADDRESS]]
            await self.async_set_unique_id(info.address, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            kind = _kind(info) or KIND_SCALE
            return self.async_create_entry(
                title=_title(info, kind), data={CONF_ADDRESS: info.address, CONF_KIND: kind}
            )

        configured = self._async_current_ids(include_ignore=False)
        for info in async_discovered_service_info(self.hass):
            if info.address in configured or _kind(info) is None:
                continue
            self._devices[info.address] = info
        if not self._devices:
            return self.async_abort(reason="no_devices_found")
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ADDRESS): vol.In(
                        {
                            addr: f"{_title(info, _kind(info) or KIND_SCALE)} ({addr})"
                            for addr, info in self._devices.items()
                        }
                    )
                }
            ),
        )
