"""BLE connection handling for one DiFluid device."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from datetime import timedelta
from typing import Any

from bleak import BleakClient
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from homeassistant.components import bluetooth
from homeassistant.components.bluetooth.match import ADDRESS, BluetoothCallbackMatcher
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from . import protocol as p
from .const import EVENT_BREW, EVENT_ERROR, EVENT_TDS, KIND_R2
from .history import History
from .session import BrewPoint, BrewRecorder

_LOGGER = logging.getLogger(__name__)

RECONNECT_COOLDOWN = 5.0
POLL_INTERVAL = timedelta(seconds=30)


class DifluidDevice:
    """Keeps a connection to one R2 or Microbalance and turns data into state."""

    def __init__(
        self,
        hass: HomeAssistant,
        address: str,
        name: str,
        kind: str,
        history: History,
    ) -> None:
        self.hass = hass
        self.address = address
        self.name = name
        self.kind = kind
        self.history = history

        self._client: BleakClient | None = None
        self._write_char: str | None = None
        self._good_char: str | None = None  # channel that answered before
        self._buffer = p.FrameBuffer()
        self._lock = asyncio.Lock()
        self._listeners: list[Callable[[], None]] = []
        self._unsubs: list[Callable[[], None]] = []
        self._last_attempt = 0.0
        self._stopping = False
        self._connect_task: asyncio.Task | None = None

        # shared state
        self.connected = False
        self.model: str | None = None
        self.firmware: str | None = None

        # R2 state
        self._r2 = p.R2Parser()
        self.r2_status: str | None = None
        self.r2_error: str | None = None
        self.last_reading: dict[str, Any] | None = None
        self.average_count = 3

        # scale state
        self.sample: p.ScaleSample | None = None
        self.scale_status: p.ScaleStatus | None = None
        self.recorder = BrewRecorder()
        self.dose: float | None = None
        self.last_brew: dict[str, Any] | None = None

    # -- lifecycle -----------------------------------------------------------
    async def async_start(self) -> None:
        self._unsubs.append(
            bluetooth.async_register_callback(
                self.hass,
                self._on_advertisement,
                BluetoothCallbackMatcher({ADDRESS: self.address}),
                bluetooth.BluetoothScanningMode.ACTIVE,
            )
        )
        self._unsubs.append(
            async_track_time_interval(self.hass, self._on_interval, POLL_INTERVAL)
        )
        if self.kind != KIND_R2:
            self._unsubs.append(
                async_track_time_interval(self.hass, self._on_tick, timedelta(seconds=2))
            )
        self._schedule_connect()

    async def async_stop(self) -> None:
        self._stopping = True
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        if self._connect_task:
            self._connect_task.cancel()
        if self._client:
            try:
                await self._client.disconnect()
            except BleakError:
                pass
        self._client = None

    @callback
    def add_listener(self, cb: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(cb)
        return lambda: self._listeners.remove(cb)

    @callback
    def _notify(self) -> None:
        for cb in list(self._listeners):
            cb()

    # -- connection ----------------------------------------------------------
    @callback
    def _on_advertisement(
        self, info: bluetooth.BluetoothServiceInfoBleak, change: bluetooth.BluetoothChange
    ) -> None:
        if not self.connected:
            self._schedule_connect()

    @callback
    def _on_interval(self, _now: Any) -> None:
        if not self.connected:
            self._schedule_connect()
        elif self.kind != KIND_R2:
            self.hass.async_create_task(self._safe_send(p.SCALE_GET_STATUS))

    @callback
    def _schedule_connect(self) -> None:
        if self._stopping or (self._connect_task and not self._connect_task.done()):
            return
        if time.monotonic() - self._last_attempt < RECONNECT_COOLDOWN:
            return
        self._connect_task = self.hass.async_create_background_task(
            self._connect(), f"difluid connect {self.address}"
        )

    async def _connect(self) -> None:
        self._last_attempt = time.monotonic()
        ble_device: BLEDevice | None = bluetooth.async_ble_device_from_address(
            self.hass, self.address, connectable=True
        )
        if ble_device is None:
            return
        try:
            client = await establish_connection(
                BleakClientWithServiceCache,
                ble_device,
                self.name,
                disconnected_callback=self._on_disconnect,
                ble_device_callback=lambda: bluetooth.async_ble_device_from_address(
                    self.hass, self.address, connectable=True
                )
                or ble_device,
            )
        except (BleakError, TimeoutError) as err:
            _LOGGER.debug("%s: connect failed: %s", self.name, err)
            return

        try:
            await self._setup_client(client)
        except (BleakError, TimeoutError) as err:
            _LOGGER.warning("%s: setup failed: %s", self.name, err)
            await client.disconnect()
            return

    async def _setup_client(self, client: BleakClient) -> None:
        notify_chars = []
        cleartext = None
        encrypted = None
        for service in client.services:
            for char in service.characteristics:
                uuid = char.uuid.lower()
                if "notify" in char.properties or "indicate" in char.properties:
                    notify_chars.append(char)
                if uuid == p.CHAR_CLEARTEXT:
                    cleartext = char
                elif uuid == p.CHAR_ENCRYPTED:
                    encrypted = char
        # R2 and Microbalance Ti use AA01; the docs tell the original
        # Microbalance to use FF01. We listen on both and pick the writer below.
        for char in notify_chars:
            await client.start_notify(char, self._on_notify)

        self._client = client
        self.connected = True
        _LOGGER.info("%s: connected", self.name)

        if self._good_char:
            self._write_char = self._good_char
        else:
            # Docs: R2 and Microbalance Ti use AA01, the original Microbalance FF01.
            order = [cleartext, encrypted] if self.kind == KIND_R2 else [encrypted, cleartext]
            candidates = [c for c in order if c is not None]
            for char in candidates:
                self._write_char = char.uuid
                if await self._probe():
                    self._good_char = char.uuid
                    break
            else:
                _LOGGER.warning(
                    "%s: no answer on %s; check the firmware supports the open protocol",
                    self.name,
                    [c.uuid for c in candidates],
                )
                if candidates:
                    self._write_char = candidates[0].uuid
        _LOGGER.debug("%s: writing to %s", self.name, self._write_char)

        if self.kind == KIND_R2:
            await self._send(p.CMD_GET_FIRMWARE)
        else:
            await self._send(p.SCALE_ENABLE_AUTO_SEND)
            await self._send(p.SCALE_GET_STATUS)
            await self._send(p.CMD_GET_FIRMWARE)
        self._notify()

    async def _probe(self) -> bool:
        """Ask for the model; True if the device answered on this channel."""
        self.model = None
        try:
            await self._send(p.CMD_GET_MODEL)
        except BleakError:
            return False
        for _ in range(20):
            await asyncio.sleep(0.1)
            if self.model:
                return True
        return False

    def _on_disconnect(self, _client: BleakClient) -> None:
        self.hass.loop.call_soon_threadsafe(self._handle_disconnect)

    @callback
    def _handle_disconnect(self) -> None:
        _LOGGER.info("%s: disconnected", self.name)
        self.connected = False
        self._client = None
        brew = self.recorder.abort()
        if brew:
            self.hass.async_create_task(self._save_brew(brew))
        self._notify()

    async def _send(self, frame: bytes) -> None:
        if not self._client or not self._write_char:
            raise BleakError(f"{self.name} is not connected")
        async with self._lock:
            await self._client.write_gatt_char(self._write_char, frame, response=False)

    async def _safe_send(self, frame: bytes) -> None:
        try:
            await self._send(frame)
        except (BleakError, TimeoutError) as err:
            _LOGGER.debug("%s: send failed: %s", self.name, err)

    async def async_command(self, frame: bytes) -> None:
        """Send a command, connecting first if needed (for buttons)."""
        if not self.connected:
            self._last_attempt = 0
            await self._connect()
        await self._send(frame)

    # -- data ------------------------------------------------------------------
    def _on_notify(self, _char: Any, data: bytearray) -> None:
        for frame in self._buffer.feed(bytes(data)):
            self._handle_frame(frame)

    @callback
    def _handle_frame(self, frame: p.Frame) -> None:
        if frame.func == 0:
            if frame.cmd == 1:
                self.model = p.decode_string(frame.data)
            elif frame.cmd == 2:
                self.firmware = p.decode_string(frame.data)
            self._notify()
            return
        if self.kind == KIND_R2:
            self._handle_r2(frame)
        else:
            self._handle_scale(frame)

    @callback
    def _handle_r2(self, frame: p.Frame) -> None:
        for ev in self._r2.handle(frame):
            if ev.kind == "status":
                self.r2_status = ev.status
                if ev.status in ("test_start", "average_test_start"):
                    self.r2_error = None
            elif ev.kind == "error":
                self.r2_error = ev.error
                self.r2_status = "error"
                self.hass.bus.async_fire(
                    EVENT_ERROR, {"device": self.name, "address": self.address, "error": ev.error}
                )
            elif ev.kind == "reading" and ev.reading:
                self.r2_status = "test_finished"
                self.hass.async_create_task(self._save_reading(ev.reading))
        self._notify()

    async def _save_reading(self, reading: p.R2Reading) -> None:
        row = await self.history.async_add_tds(reading, self.name)
        self.last_reading = row
        self.hass.bus.async_fire(EVENT_TDS, {**row, "address": self.address})
        self._notify()

    @callback
    def _handle_scale(self, frame: p.Frame) -> None:
        decoded = p.decode_scale(frame)
        if isinstance(decoded, p.ScaleStatus):
            self.scale_status = decoded
        elif isinstance(decoded, p.ScaleSample):
            self.sample = decoded
            brew = self.recorder.feed(decoded, time.monotonic(), dt_util.now())
            if brew:
                self.hass.async_create_task(self._save_brew(brew))
        else:
            return
        self._notify()

    @callback
    def _on_tick(self, _now: Any) -> None:
        brew = self.recorder.tick(time.monotonic())
        if brew:
            self.hass.async_create_task(self._save_brew(brew))

    async def _save_brew(self, brew: Any) -> None:
        summary = await self.history.async_add_brew(brew, self.dose)
        self.last_brew = summary
        self.hass.bus.async_fire(
            EVENT_BREW,
            {
                **summary,
                "address": self.address,
                "svg_url": self.history.brew_svg_url(brew.id),
            },
        )
        self._notify()

    @property
    def live_points(self) -> list[BrewPoint]:
        return self.recorder.points
