"""Sensors for DiFluid R2 and Microbalance."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfMass,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import DifluidConfigEntry
from .const import KIND_R2
from .device import DifluidDevice
from .entity import DifluidEntity

LIVE_MIN_INTERVAL = 1.0  # s, keeps the recorder database small


@dataclass(frozen=True, kw_only=True)
class DifluidSensorDescription(SensorEntityDescription):
    value: Callable[[DifluidDevice], Any]
    attrs: Callable[[DifluidDevice], dict[str, Any] | None] = lambda _d: None
    live: bool = False  # only meaningful while connected, throttled


def _reading(key: str) -> Callable[[DifluidDevice], Any]:
    def get(d: DifluidDevice) -> Any:
        r = d.last_reading or (d.history.tds[-1] if d.history.tds else None)
        return r.get(key) if r else None

    return get


def _reading_attrs(d: DifluidDevice) -> dict[str, Any] | None:
    r = d.last_reading or (d.history.tds[-1] if d.history.tds else None)
    if not r:
        return None
    return {
        "measured_at": r["timestamp"],
        "mode": r["mode"],
        "readings": r["readings"],
        "brew_id": r.get("brew_id"),
    }


def _last_brew(d: DifluidDevice) -> dict[str, Any] | None:
    return d.last_brew or (d.history.brews[-1] if d.history.brews else None)


def _brew_attrs(d: DifluidDevice) -> dict[str, Any] | None:
    b = _last_brew(d)
    if not b:
        return None
    return {**b, "graph_url": d.history.brew_svg_url(b["id"])}


R2_SENSORS = (
    DifluidSensorDescription(
        key="tds",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        icon="mdi:coffee",
        value=_reading("tds_percent"),
        attrs=_reading_attrs,
    ),
    DifluidSensorDescription(
        key="refractive_index",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=5,
        icon="mdi:prism",
        value=_reading("refractive_index"),
    ),
    DifluidSensorDescription(
        key="prism_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        value=_reading("prism_temp"),
    ),
    DifluidSensorDescription(
        key="sample_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        value=_reading("tank_temp"),
    ),
    DifluidSensorDescription(
        key="test_status",
        icon="mdi:list-status",
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda d: d.r2_error if d.r2_status == "error" else d.r2_status,
    ),
)

SCALE_SENSORS = (
    DifluidSensorDescription(
        key="weight",
        device_class=SensorDeviceClass.WEIGHT,
        native_unit_of_measurement=UnitOfMass.GRAMS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        live=True,
        value=lambda d: d.sample.weight_g if d.sample else None,
    ),
    DifluidSensorDescription(
        key="flow_rate",
        native_unit_of_measurement="g/s",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        icon="mdi:water-outline",
        live=True,
        value=lambda d: d.sample.flow_rate if d.sample else None,
    ),
    DifluidSensorDescription(
        key="timer",
        icon="mdi:timer-outline",
        live=True,
        value=lambda d: d.sample.timer if d.sample else None,
    ),
    DifluidSensorDescription(
        key="brew_state",
        icon="mdi:record-rec",
        value=lambda d: "recording" if d.recorder.active else "idle",
    ),
    DifluidSensorDescription(
        key="battery",
        device_class=SensorDeviceClass.BATTERY,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        live=True,
        value=lambda d: d.scale_status.battery if d.scale_status else None,
    ),
    DifluidSensorDescription(
        key="scale_status",
        icon="mdi:scale",
        entity_category=EntityCategory.DIAGNOSTIC,
        live=True,
        value=lambda d: d.scale_status.status if d.scale_status else None,
    ),
    DifluidSensorDescription(
        key="last_brew_weight",
        device_class=SensorDeviceClass.WEIGHT,
        native_unit_of_measurement=UnitOfMass.GRAMS,
        icon="mdi:coffee-maker-outline",
        value=lambda d: (_last_brew(d) or {}).get("final_weight"),
        attrs=_brew_attrs,
    ),
    DifluidSensorDescription(
        key="last_brew_duration",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        value=lambda d: (_last_brew(d) or {}).get("duration"),
    ),
    DifluidSensorDescription(
        key="last_brew_extraction_yield",
        native_unit_of_measurement=PERCENTAGE,
        suggested_display_precision=1,
        icon="mdi:percent-outline",
        value=lambda d: (_last_brew(d) or {}).get("extraction_yield"),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DifluidConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    device = entry.runtime_data
    descs = R2_SENSORS if device.kind == KIND_R2 else SCALE_SENSORS
    async_add_entities(DifluidSensor(device, d) for d in descs)


class DifluidSensor(DifluidEntity, SensorEntity):
    """A DiFluid sensor."""

    entity_description: DifluidSensorDescription

    def __init__(self, device: DifluidDevice, desc: DifluidSensorDescription) -> None:
        super().__init__(device, desc.key)
        self.entity_description = desc
        self._last_write = 0.0
        if desc.key in ("last_brew_weight", "tds"):
            self._unrecorded_attributes = frozenset({"readings"})

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        # History updates (e.g. a TDS reading linked to a brew) refresh brew sensors.
        self.async_on_remove(self.device.history.add_listener(self._handle_update))

    @callback
    def _handle_update(self) -> None:
        if self.entity_description.live:
            now = time.monotonic()
            if now - self._last_write < LIVE_MIN_INTERVAL and self.device.connected:
                return
            self._last_write = now
        self.async_write_ha_state()

    @property
    def available(self) -> bool:
        if self.entity_description.live:
            return self.device.connected
        return True

    @property
    def native_value(self) -> Any:
        return self.entity_description.value(self.device)

    @property
    def native_unit_of_measurement(self) -> str | None:
        if self.entity_description.device_class == SensorDeviceClass.TEMPERATURE:
            r = self.device.last_reading or (
                self.device.history.tds[-1] if self.device.history.tds else None
            )
            if r and r.get("temp_unit") == "F":
                return UnitOfTemperature.FAHRENHEIT
            return UnitOfTemperature.CELSIUS
        return self.entity_description.native_unit_of_measurement

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        return self.entity_description.attrs(self.device)
