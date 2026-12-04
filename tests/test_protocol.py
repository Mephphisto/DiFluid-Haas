"""Tests against the example frames in DiFluid's protocol docs."""

from datetime import datetime

import pytest

from custom_components.difluid import protocol as p
from custom_components.difluid.session import BrewRecorder, render_svg


def hx(s: str) -> bytes:
    return bytes.fromhex(s)


@pytest.mark.parametrize(
    "func,cmd,data,expected",
    [
        (0, 0, b"", "DF DF 00 00 00 BE"),
        (0, 1, b"", "DF DF 00 01 00 BF"),
        (3, 0, b"", "DF DF 03 00 00 C1"),
        (3, 1, b"\x03", "DF DF 03 01 01 03 C6"),
        (1, 0, b"\x01", "DF DF 01 00 01 01 C1"),
        (3, 2, b"\x01", "DF DF 03 02 01 01 C5"),
        (3, 5, b"", "DF DF 03 05 00 C6"),
    ],
)
def test_build(func, cmd, data, expected):
    assert p.build(func, cmd, data) == hx(expected)


def test_model_and_firmware():
    buf = p.FrameBuffer()
    [f] = buf.feed(hx("DF DF 00 01 08 44 46 54 2D 52 31 30 32 B7"))
    assert p.decode_string(f.data) == "DFT-R102"
    [f] = buf.feed(hx("DF DF 00 02 04 54 30 30 33 AB"))
    assert p.decode_string(f.data) == "T003"


def test_split_and_packed_frames_and_bad_checksum():
    buf = p.FrameBuffer()
    a = hx("DF DF 03 00 03 00 0B 00 CF")
    b = hx("DF DF 03 00 06 01 03 17 03 14 01 FA")
    assert buf.feed(a[:4]) == []
    assert len(buf.feed(a[4:] + b)) == 2
    assert buf.feed(hx("DF DF 03 00 00 00")) == []  # wrong checksum
    assert buf.bad_checksums == 1
    assert len(buf.feed(hx("00 DF DF 03 00 00 C1"))) == 1


def _run(parser, frames):
    buf = p.FrameBuffer()
    events = []
    for line in frames:
        for f in buf.feed(hx(line)):
            events += parser.handle(f)
    return events


def test_r2_single_test_from_docs():
    events = _run(
        p.R2Parser(),
        [
            "DF DF 03 00 03 00 0B 00 CF",
            "DF DF 03 00 03 00 00 00 C4",
            "DF DF 03 00 06 01 03 17 03 14 01 FA",
            "DF DF 03 00 07 02 00 4F 00 02 09 3D 61",
        ],
    )
    assert [e.status for e in events if e.kind == "status"] == ["test_start", "test_finished"]
    [r] = [e.reading for e in events if e.kind == "reading"]
    assert r.tds == 0.79
    assert r.refractive_index == 1.33437
    assert (r.prism_temp, r.tank_temp, r.temp_unit) == (79.1, 78.8, "F")
    assert r.mode == "single"


def test_r2_average_test_from_docs():
    events = _run(
        p.R2Parser(),
        [
            "DF DF 03 01 03 00 04 00 C9",
            "DF DF 03 01 03 00 05 00 CA",
            "DF DF 03 01 06 01 03 20 03 1C 01 0C",
            "DF DF 03 01 07 02 FF F9 00 02 08 A6 73",
            "DF DF 03 01 07 03 FF F9 FF FF E4 44 EA",
            "DF DF 03 01 07 04 03 21 03 1B 01 03 13",
            "DF DF 03 01 03 00 05 00 CA",
            "DF DF 03 01 06 01 03 1F 03 1B 01 0A",
            "DF DF 03 01 07 02 FF F9 00 02 08 A6 73",
            "DF DF 03 01 07 03 FF F9 FF FF E4 44 EA",
            "DF DF 03 01 07 04 03 1F 03 1B 02 03 12",
            "DF DF 03 01 03 00 05 00 CA",
            "DF DF 03 01 06 01 03 1F 03 1B 01 0A",
            "DF DF 03 01 07 02 FF FA 00 02 08 A9 77",
            "DF DF 03 01 07 03 FF F9 FF FF E4 44 EA",
            "DF DF 03 01 07 04 03 1F 03 1B 03 03 13",
            "DF DF 03 01 03 00 06 00 CB",
        ],
    )
    readings = [e.reading for e in events if e.kind == "reading"]
    assert len(readings) == 1  # only once all 3 measurements are in
    r = readings[0]
    assert r.mode == "average"
    assert r.readings == [-0.07, -0.07, -0.06]  # docs' example is plain water
    assert r.tds == pytest.approx(-0.07, abs=0.01)
    assert r.prism_temp == 79.9


def test_r2_error():
    parser = p.R2Parser()
    [e] = parser.handle(p.Frame(3, 254, bytes((2, 3))))
    assert e.error == "no_liquid"


def test_scale_sensor_and_status_from_docs():
    buf = p.FrameBuffer()
    [f] = buf.feed(hx("DF DF 03 00 0D 00 00 02 F8 00 00 00 00 00 0A 27 B0 00 A9"))
    s = p.decode_scale(f)
    assert s.weight_g == 76.0 and s.flow_rate == 0 and s.timer == 0 and s.unit == "g"
    assert s.device_tick == 665520
    [f] = buf.feed(hx("DF DF 03 05 08 05 64 01 00 00 00 00 00 38"))
    st = p.decode_scale(f)
    assert (st.status, st.battery, st.charging) == ("idle", 100, True)


def test_scale_negative_weight():
    data = (-15).to_bytes(4, "big", signed=True) + b"\x00\x00\x00\x00" + b"\x00" * 4 + b"\x00"
    s = p.decode_scale(p.Frame(3, 0, data))
    assert s.weight_g == -1.5


def _sample(w, flow, timer):
    return p.ScaleSample(w, flow, timer, 0, "g")


def test_brew_recorder_full_pour():
    rec = BrewRecorder()
    wall = datetime(2026, 12, 4, 8, 30, 0)
    t = 0.0
    assert rec.feed(_sample(0, 0, 0), t, wall) is None
    # 30 s pour at 10 Hz, timer in seconds
    brew = None
    for i in range(1, 301):
        t = i / 10
        brew = rec.feed(_sample(i * 0.12, 1.2, int(t)), t, wall)
        assert brew is None
    assert rec.active
    # timer stops; weight settles
    for i in range(1, 120):
        brew = rec.feed(_sample(36.0, 0, 30), 30 + i / 10, wall) or brew
        if brew:
            break
    assert brew is not None and not rec.active
    assert brew.id == "20261204-083000"
    assert 28 <= brew.duration <= 31
    assert brew.final_weight == pytest.approx(36.0, abs=0.2)
    assert brew.peak_flow == 1.2
    svg = render_svg(brew)
    assert svg.startswith("<svg") and "polyline" in svg


def test_brew_recorder_reset_ends_brew_and_short_brews_dropped():
    rec = BrewRecorder()
    wall = datetime(2026, 12, 4)
    rec.feed(_sample(0, 0, 0), 0, wall)
    for i in range(1, 30):
        rec.feed(_sample(i, 1, i // 10), i / 10, wall)
    assert rec.feed(_sample(3, 0, 0), 3.1, wall) is None  # 2.9 s: too short, dropped
    assert not rec.active


def test_brew_recorder_disconnect_keeps_brew():
    rec = BrewRecorder()
    wall = datetime(2026, 12, 4)
    rec.feed(_sample(0, 0, 0), 0, wall)
    for i in range(1, 100):
        rec.feed(_sample(i, 1, i // 10), i / 10, wall)
    brew = rec.abort()
    assert brew is not None and brew.duration > 5
