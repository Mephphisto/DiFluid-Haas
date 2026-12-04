"""Saves TDS readings and brew flow graphs to disk.

Shared by all DiFluid config entries, so a TDS reading from the R2 can be
attached to the brew the scale just recorded.

Files (inside the HA config directory):
    difluid/tds_log.csv              one row per TDS reading
    difluid/brews/<id>.json          full flow graph + summary
    difluid/brews/<id>.csv           t, weight, flow, timer
    www/difluid/brews/<id>.svg       rendered graph (/local/difluid/brews/<id>.svg)
    www/difluid/latest.svg           newest graph
"""

from __future__ import annotations

import csv
import json
import logging
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DATA_DIR, DOMAIN, HISTORY_KEEP, LINK_TDS_WINDOW_S, WWW_DIR
from .protocol import R2Reading
from .session import Brew, render_svg

_LOGGER = logging.getLogger(__name__)
STORE_VERSION = 1
TDS_HEADER = [
    "timestamp", "tds_percent", "refractive_index", "prism_temp", "tank_temp",
    "temp_unit", "mode", "readings", "device", "brew_id",
]


class History:
    """Persistent history of TDS readings and brews."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._store: Store[dict[str, Any]] = Store(hass, STORE_VERSION, f"{DOMAIN}.history")
        self.tds: list[dict[str, Any]] = []
        self.brews: list[dict[str, Any]] = []  # summaries, newest last
        self.latest_svg: str | None = None
        self._listeners: list[Callable[[], None]] = []
        self.data_dir = Path(hass.config.path(DATA_DIR))
        self.www_dir = Path(hass.config.path(WWW_DIR))

    async def async_load(self) -> None:
        data = await self._store.async_load() or {}
        self.tds = data.get("tds", [])
        self.brews = data.get("brews", [])
        self.latest_svg = await self.hass.async_add_executor_job(self._read_latest_svg)

    @callback
    def add_listener(self, cb: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(cb)
        return lambda: self._listeners.remove(cb)

    def _notify(self) -> None:
        for cb in list(self._listeners):
            cb()

    def _save(self) -> None:
        self._store.async_delay_save(
            lambda: {"tds": self.tds[-HISTORY_KEEP:], "brews": self.brews[-HISTORY_KEEP:]}, 1
        )

    # -- TDS ---------------------------------------------------------------
    async def async_add_tds(self, reading: R2Reading, device: str) -> dict[str, Any]:
        now = dt_util.now()
        brew = self._brew_to_link(now)
        row = {
            "timestamp": now.isoformat(),
            "tds_percent": reading.tds,
            "refractive_index": reading.refractive_index,
            "prism_temp": reading.prism_temp,
            "tank_temp": reading.tank_temp,
            "temp_unit": reading.temp_unit,
            "mode": reading.mode,
            "readings": reading.readings,
            "device": device,
            "brew_id": brew["id"] if brew else None,
        }
        self.tds.append(row)
        del self.tds[:-HISTORY_KEEP]
        await self.hass.async_add_executor_job(self._append_tds_csv, row)
        if brew:
            await self._attach_tds(brew, reading.tds)
        self._save()
        self._notify()
        return row

    def _brew_to_link(self, now: datetime) -> dict[str, Any] | None:
        if not self.brews:
            return None
        last = self.brews[-1]
        if last.get("tds") is not None:
            return None
        started = dt_util.parse_datetime(last["started"])
        if started is None:
            return None
        ended = started.timestamp() + last.get("duration", 0)
        if started.timestamp() <= now.timestamp() <= ended + LINK_TDS_WINDOW_S:
            return last
        return None

    async def _attach_tds(self, summary: dict[str, Any], tds: float) -> None:
        summary["tds"] = tds
        if summary.get("dose"):
            summary["extraction_yield"] = round(
                tds * summary["final_weight"] / summary["dose"], 2
            )
        brew = await self.hass.async_add_executor_job(self._load_brew, summary["id"])
        if brew is None:
            return
        brew.tds = summary["tds"]
        brew.extraction_yield = summary.get("extraction_yield")
        await self.hass.async_add_executor_job(self._write_brew_files, brew)
        self.latest_svg = render_svg(brew)

    # -- Brews ---------------------------------------------------------------
    async def async_add_brew(self, brew: Brew, dose: float | None) -> dict[str, Any]:
        if dose:
            brew.dose = dose
        await self.hass.async_add_executor_job(self._write_brew_files, brew)
        summary = brew.summary()
        self.brews.append(summary)
        del self.brews[:-HISTORY_KEEP]
        self.latest_svg = render_svg(brew)
        self._save()
        self._notify()
        return summary

    def brew_svg_url(self, brew_id: str) -> str:
        return f"/local/difluid/brews/{brew_id}.svg"

    # -- blocking file helpers (executor) ------------------------------------
    def _append_tds_csv(self, row: dict[str, Any]) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        path = self.data_dir / "tds_log.csv"
        new = not path.exists()
        with path.open("a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if new:
                w.writerow(TDS_HEADER)
            w.writerow(
                [
                    row[k] if k != "readings" else " ".join(str(v) for v in row[k])
                    for k in TDS_HEADER
                ]
            )

    def _write_brew_files(self, brew: Brew) -> None:
        brews = self.data_dir / "brews"
        svgs = self.www_dir / "brews"
        brews.mkdir(parents=True, exist_ok=True)
        svgs.mkdir(parents=True, exist_ok=True)
        (brews / f"{brew.id}.json").write_text(json.dumps(brew.to_dict()), encoding="utf-8")
        with (brews / f"{brew.id}.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["t_s", "weight_g", "flow_g_s", "scale_timer"])
            for p in brew.points:
                w.writerow([p.t, p.weight, p.flow, p.timer])
        svg = render_svg(brew)
        (svgs / f"{brew.id}.svg").write_text(svg, encoding="utf-8")
        (self.www_dir / "latest.svg").write_text(svg, encoding="utf-8")

    def _load_brew(self, brew_id: str) -> Brew | None:
        path = self.data_dir / "brews" / f"{brew_id}.json"
        try:
            return Brew.from_dict(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError) as err:
            _LOGGER.warning("Could not read brew %s: %s", brew_id, err)
            return None

    def _read_latest_svg(self) -> str | None:
        path = self.www_dir / "latest.svg"
        try:
            return path.read_text(encoding="utf-8")
        except OSError:
            return None


async def async_get_history(hass: HomeAssistant) -> History:
    """Return the shared History, creating it once."""
    domain_data = hass.data.setdefault(DOMAIN, {})
    if "history" not in domain_data:
        history = History(hass)
        domain_data["history"] = history
        domain_data["history_loaded"] = hass.async_create_task(history.async_load())
    await domain_data["history_loaded"]
    return domain_data["history"]
