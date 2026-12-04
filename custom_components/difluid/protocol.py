"""DiFluid BLE wire protocol (R2 Extract refractometer, Microbalance scales).

Pure Python, no Home Assistant imports, so it can be unit tested on its own.

Based on the official, MIT-licensed protocol docs:
https://github.com/DiFluid/difluid-sdk-demo/tree/master/docs

Frame layout (max 20 bytes):
    DF DF | Func | Cmd | Len | Data0 .. DataN | Checksum
Checksum = low byte of the sum of every byte before it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum

HEADER = b"\xdf\xdf"
MIN_FRAME = 6  # header(2) + func + cmd + len + checksum

# --- BLE UUIDs ---------------------------------------------------------------
SERVICE_R2 = "000000ff-0000-1000-8000-00805f9b34fb"
SERVICE_MICROBALANCE = "000000ee-0000-1000-8000-00805f9b34fb"
SERVICE_MICROBALANCE_TI = "000000dd-0000-1000-8000-00805f9b34fb"
CHAR_ENCRYPTED = "0000ff01-0000-1000-8000-00805f9b34fb"
CHAR_CLEARTEXT = "0000aa01-0000-1000-8000-00805f9b34fb"


class DeviceKind(IntEnum):
    """Which kind of DiFluid device we are talking to."""

    R2 = 1
    SCALE = 2


SERVICE_TO_KIND = {
    SERVICE_R2: DeviceKind.R2,
    SERVICE_MICROBALANCE: DeviceKind.SCALE,
    SERVICE_MICROBALANCE_TI: DeviceKind.SCALE,
}


# --- Framing ---------------------------------------------------------------
def checksum(data: bytes) -> int:
    """Low byte of the sum of all bytes."""
    return sum(data) & 0xFF


def build(func: int, cmd: int, data: bytes = b"") -> bytes:
    """Build a complete command frame."""
    body = HEADER + bytes((func, cmd, len(data))) + data
    return body + bytes((checksum(body),))


@dataclass(frozen=True)
class Frame:
    """One decoded frame."""

    func: int
    cmd: int
    data: bytes


class FrameBuffer:
    """Reassembles frames from BLE notifications.

    Notifications normally carry exactly one frame, but this also copes with
    frames that are split across, or packed into, notifications.
    """

    def __init__(self) -> None:
        self._buf = bytearray()
        self.bad_checksums = 0

    def feed(self, chunk: bytes) -> list[Frame]:
        self._buf.extend(chunk)
        frames: list[Frame] = []
        while True:
            start = self._buf.find(HEADER)
            if start < 0:
                # Keep a trailing 0xDF, it may be the first header byte.
                del self._buf[: max(0, len(self._buf) - 1)]
                return frames
            if start:
                del self._buf[:start]
            if len(self._buf) < MIN_FRAME:
                return frames
            length = self._buf[4]
            total = MIN_FRAME + length
            if len(self._buf) < total:
                return frames
            raw = bytes(self._buf[:total])
            if checksum(raw[:-1]) != raw[-1]:
                self.bad_checksums += 1
                del self._buf[:1]  # resync on the next header
                continue
            del self._buf[:total]
            frames.append(Frame(raw[2], raw[3], raw[5:-1]))


def _i16(b: bytes) -> int:
    return int.from_bytes(b, "big", signed=True)


def _i32(b: bytes) -> int:
    return int.from_bytes(b, "big", signed=True)


def _u32(b: bytes) -> int:
    return int.from_bytes(b, "big", signed=False)


# --- Common: device info (func 0) ------------------------------------------
CMD_GET_SN = build(0, 0)
CMD_GET_MODEL = build(0, 1)
CMD_GET_FIRMWARE = build(0, 2)


def decode_string(data: bytes) -> str:
    return data.decode("ascii", errors="replace").strip("\x00 ")


# --- R2 Extract ------------------------------------------------------------
R2_FUNC_ACTION = 3
R2_CMD_SINGLE = 0
R2_CMD_AVERAGE = 1
R2_CMD_CALIBRATE = 2
R2_CMD_ERROR = 254
R2_CMD_UNKNOWN_ERROR = 255

R2_STATUS = {
    0: "test_finished",
    1: "calibration_finished",
    4: "average_test_start",
    5: "average_test_ongoing",
    6: "average_test_finished",
    7: "loop_test_start",
    8: "loop_test_ongoing",
    9: "loop_test_finished",
    10: "average_test_ongoing",
    11: "test_start",
    12: "calibration_start",
}
R2_ERRORS = {1: "test_error", 2: "calibration_failed", 3: "no_liquid", 4: "beyond_range"}

R2_CMD_SINGLE_TEST = build(R2_FUNC_ACTION, R2_CMD_SINGLE)
R2_CMD_CALIBRATE_FRAME = build(R2_FUNC_ACTION, R2_CMD_CALIBRATE)


def r2_average_test(count: int) -> bytes:
    """Average test over `count` (1-10) measurements."""
    return build(R2_FUNC_ACTION, R2_CMD_AVERAGE, bytes((max(1, min(10, count)),)))


@dataclass
class R2Reading:
    """One finished R2 measurement."""

    tds: float  # % (concentration)
    refractive_index: float | None
    prism_temp: float | None
    tank_temp: float | None
    temp_unit: str  # "C" or "F"
    mode: str  # "single" or "average"
    readings: list[float] = field(default_factory=list)  # individual values (average)


@dataclass
class R2Event:
    """Something the R2 parser wants to tell the caller."""

    kind: str  # "status" | "reading" | "error"
    status: str | None = None
    reading: R2Reading | None = None
    error: str | None = None


class R2Parser:
    """Stateful parser turning R2 action frames into readings."""

    def __init__(self) -> None:
        self._temps: tuple[float, float, str] | None = None
        self._readings: list[float] = []
        self._last_ri: float | None = None
        self._avg: tuple[float, float | None] | None = None

    def handle(self, frame: Frame) -> list[R2Event]:
        if frame.func != R2_FUNC_ACTION:
            return []
        d = frame.data
        if frame.cmd == R2_CMD_ERROR:
            if len(d) >= 2 and d[0] == 2:
                err = R2_ERRORS.get(d[1], f"general_error_{d[1]}")
            elif len(d) >= 2:
                err = f"hardware_error_{d[1]}"
            else:
                err = "error"
            return [R2Event("error", error=err)]
        if frame.cmd == R2_CMD_UNKNOWN_ERROR:
            return [R2Event("error", error="unknown_error")]
        if frame.cmd not in (R2_CMD_SINGLE, R2_CMD_AVERAGE, R2_CMD_CALIBRATE) or not d:
            return []

        pack = d[0]
        if pack == 0 and len(d) >= 2:
            status = R2_STATUS.get(d[1], f"status_{d[1]}")
            if d[1] in (11, 4, 7, 12):  # a new test starts
                self._readings = []
                self._avg = None
            return [R2Event("status", status=status)]

        if pack == 1 and len(d) >= 6:
            unit = "F" if d[5] == 1 else "C"
            self._temps = (_i16(d[1:3]) / 10, _i16(d[3:5]) / 10, unit)
            return []

        if pack == 2 and len(d) >= 3:
            tds = _i16(d[1:3]) / 100
            ri = None
            if len(d) >= 7:
                ri = _u32(d[3:7]) / 100000
            elif len(d) >= 5:
                ri = int.from_bytes(d[3:5], "big") / 100000
            self._last_ri = ri
            if frame.cmd == R2_CMD_CALIBRATE:
                return []
            if frame.cmd == R2_CMD_SINGLE:
                return [R2Event("reading", reading=self._make(tds, ri, "single", [tds]))]
            self._readings.append(tds)
            return []

        if pack == 3 and len(d) >= 3 and frame.cmd == R2_CMD_AVERAGE:
            ri = _i32(d[3:7]) / 100000 if len(d) >= 7 else None
            self._avg = (_i16(d[1:3]) / 100, ri if ri and ri > 0 else None)
            return []

        if pack == 4 and len(d) >= 7 and frame.cmd == R2_CMD_AVERAGE:
            unit = self._temps[2] if self._temps else "C"
            self._temps = (_i16(d[1:3]) / 10, _i16(d[3:5]) / 10, unit)
            current, total = d[5], d[6]
            if current >= total and total > 0:
                readings = list(self._readings[-total:])
                if self._avg is not None and self._avg[0] >= 0:
                    tds, ri = self._avg
                else:  # fall back to our own mean
                    tds = round(sum(readings) / len(readings), 2) if readings else 0.0
                    ri = self._last_ri
                self._readings = []
                self._avg = None
                return [R2Event("reading", reading=self._make(tds, ri, "average", readings))]
            return []
        return []

    def _make(self, tds: float, ri: float | None, mode: str, readings: list[float]) -> R2Reading:
        prism, tank, unit = self._temps if self._temps else (None, None, "C")
        return R2Reading(tds, ri, prism, tank, unit, mode, readings)


# --- Microbalance scale ----------------------------------------------------
SCALE_FUNC_SETTINGS = 1
SCALE_FUNC_DATA = 3
SCALE_CMD_SENSOR = 0
SCALE_CMD_STATUS = 5

SCALE_ENABLE_AUTO_SEND = build(SCALE_FUNC_SETTINGS, 0, b"\x01")
SCALE_GET_SENSOR = build(SCALE_FUNC_DATA, SCALE_CMD_SENSOR)
SCALE_GET_STATUS = build(SCALE_FUNC_DATA, SCALE_CMD_STATUS)
SCALE_TARE = build(SCALE_FUNC_DATA, 2, b"\x01")  # power button single click
SCALE_TIMER_START = build(SCALE_FUNC_DATA, 2, b"\x00")  # DLink single click
SCALE_TIMER_STOP = build(SCALE_FUNC_DATA, 1, b"\x00")  # DLink press

SCALE_UNITS = {0: "g", 1: "oz", 2: "gering"}
SCALE_STATUS = {
    0: "power_down",
    1: "charging",
    2: "low_power_mode_1",
    3: "low_battery_shutdown",
    4: "startup",
    5: "idle",
    6: "show_device_info",
    7: "tare",
    8: "ota",
    9: "ota_failed",
    10: "timing",
    11: "timer_paused",
    12: "reserved",
    13: "low_power_mode_2",
    14: "auto_stop",
}
OZ_TO_G = 28.349523125


@dataclass(frozen=True)
class ScaleSample:
    """One sensor-data frame from the scale."""

    weight_g: float  # converted to grams
    flow_rate: float  # unit/s as reported (x10 decoded)
    timer: int  # raw timer value from the scale
    device_tick: int
    unit: str


@dataclass(frozen=True)
class ScaleStatus:
    status: str
    battery: int
    charging: bool


def decode_scale(frame: Frame) -> ScaleSample | ScaleStatus | None:
    """Decode a scale frame, or None if it is not one we care about."""
    d = frame.data
    if frame.func != SCALE_FUNC_DATA:
        return None
    if frame.cmd == SCALE_CMD_SENSOR and len(d) >= 12:
        unit_code = d[12] if len(d) >= 13 else 0
        raw = _i32(d[0:4])
        if unit_code == 1:
            weight = raw / 1000 * OZ_TO_G
        else:
            weight = raw / 10
        # Flow rate x10, in the scale's display unit per second. Use grams on
        # the scale if you want g/s; the docs don't say how oz flow is scaled.
        flow = _i16(d[4:6]) / 10
        return ScaleSample(
            weight_g=round(weight, 2),
            flow_rate=round(flow, 2),
            timer=int.from_bytes(d[6:8], "big"),
            device_tick=_u32(d[8:12]),
            unit=SCALE_UNITS.get(unit_code, str(unit_code)),
        )
    if frame.cmd == SCALE_CMD_STATUS and len(d) >= 3:
        return ScaleStatus(SCALE_STATUS.get(d[0], f"status_{d[0]}"), d[1], d[2] == 1)
    return None
