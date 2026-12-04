"""Brew session detection and flow-graph rendering (pure Python)."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from datetime import datetime

from .protocol import ScaleSample

STALL_SECONDS = 10.0  # timer stopped moving this long -> brew is over
MIN_DURATION = 5.0  # shorter "brews" are discarded
MAX_POINTS = 20000  # ~30 min at 10 Hz, a safety cap


@dataclass
class BrewPoint:
    t: float  # seconds since brew start
    weight: float  # g
    flow: float  # g/s (scale's unit/s)
    timer: int  # raw scale timer


@dataclass
class Brew:
    id: str
    started: str  # ISO timestamp
    duration: float
    final_weight: float
    peak_flow: float
    avg_flow: float
    points: list[BrewPoint] = field(default_factory=list)
    tds: float | None = None
    extraction_yield: float | None = None
    dose: float | None = None

    def summary(self) -> dict:
        d = asdict(self)
        d.pop("points")
        d["samples"] = len(self.points)
        return d

    def to_dict(self) -> dict:
        d = asdict(self)
        d["points"] = [[p.t, p.weight, p.flow, p.timer] for p in self.points]
        return d

    @classmethod
    def from_dict(cls, d: dict) -> Brew:
        pts = [BrewPoint(*p) for p in d.get("points", [])]
        fields = {k: v for k, v in d.items() if k != "points" and k in cls.__dataclass_fields__}
        return cls(points=pts, **fields)


class BrewRecorder:
    """Turns a stream of scale samples into finished brews.

    A brew is recorded while the scale's timer is running. It ends when the
    timer is reset to 0, stops moving for STALL_SECONDS, or the scale
    disconnects.
    """

    def __init__(self) -> None:
        self._last_timer: int | None = None
        self._active = False
        self._start_mono = 0.0
        self._start_wall: datetime | None = None
        self._last_change_mono = 0.0
        self._points: list[BrewPoint] = []

    @property
    def active(self) -> bool:
        return self._active

    @property
    def points(self) -> list[BrewPoint]:
        return self._points

    def feed(self, s: ScaleSample, mono: float, wall: datetime) -> Brew | None:
        prev, self._last_timer = self._last_timer, s.timer
        finished: Brew | None = None
        if self._active:
            if s.timer == 0 and (prev or 0) > 0:
                return self._finish()
            if s.timer != prev:
                self._last_change_mono = mono
            elif mono - self._last_change_mono >= STALL_SECONDS:
                return self._finish()
            if len(self._points) < MAX_POINTS:
                self._points.append(
                    BrewPoint(round(mono - self._start_mono, 2), s.weight_g, s.flow_rate, s.timer)
                )
            return None
        if prev is not None and s.timer > 0 and s.timer != prev:
            self._active = True
            self._start_mono = mono
            self._start_wall = wall
            self._last_change_mono = mono
            self._points = [BrewPoint(0.0, s.weight_g, s.flow_rate, s.timer)]
        return finished

    def tick(self, mono: float) -> Brew | None:
        """Call periodically: ends a brew if samples stopped arriving."""
        if self._active and mono - self._last_change_mono >= STALL_SECONDS:
            return self._finish()
        return None

    def abort(self) -> Brew | None:
        """Scale disconnected: keep what we have."""
        self._last_timer = None
        return self._finish() if self._active else None

    def _finish(self) -> Brew | None:
        self._active = False
        pts = self._points
        self._points = []
        # Drop the tail recorded after the timer stopped moving.
        if pts:
            last_timer = pts[-1].timer
            while len(pts) > 1 and pts[-2].timer == last_timer:
                pts.pop()
        if not pts or self._start_wall is None:
            return None
        duration = pts[-1].t
        if duration < MIN_DURATION:
            return None
        flows = [p.flow for p in pts if p.flow > 0]
        final_weight = max(p.weight for p in pts[-max(1, len(pts) // 20) :])
        return Brew(
            id=self._start_wall.strftime("%Y%m%d-%H%M%S"),
            started=self._start_wall.isoformat(),
            duration=round(duration, 1),
            final_weight=round(final_weight, 1),
            peak_flow=round(max(flows), 1) if flows else 0.0,
            avg_flow=round(final_weight / duration, 2) if duration else 0.0,
            points=pts,
        )


def downsample(points: list[BrewPoint], max_points: int = 300) -> list[BrewPoint]:
    if len(points) <= max_points:
        return points
    step = len(points) / max_points
    out = [points[int(i * step)] for i in range(max_points)]
    out[-1] = points[-1]
    return out


def render_svg(brew: Brew, width: int = 800, height: int = 400) -> str:
    """Render weight (left axis) and flow rate (right axis) over time."""
    pts = downsample(brew.points, 600)
    pad_l, pad_r, pad_t, pad_b = 56, 56, 40, 40
    w, h = width - pad_l - pad_r, height - pad_t - pad_b
    t_max = max((p.t for p in pts), default=1.0) or 1.0
    w_max = max((p.weight for p in pts), default=1.0)
    w_max = max(10.0, _nice(w_max))
    f_max = max(2.0, _nice(max((p.flow for p in pts), default=1.0)))

    def x(t: float) -> float:
        return pad_l + t / t_max * w

    def yw(v: float) -> float:
        return pad_t + h - max(0.0, v) / w_max * h

    def yf(v: float) -> float:
        return pad_t + h - max(0.0, v) / f_max * h

    weight_path = " ".join(f"{x(p.t):.1f},{yw(p.weight):.1f}" for p in pts)
    flow_path = " ".join(f"{x(p.t):.1f},{yf(p.flow):.1f}" for p in pts)

    grid = []
    for i in range(5):
        gy = pad_t + h * i / 4
        grid.append(f'<line x1="{pad_l}" y1="{gy:.1f}" x2="{pad_l + w}" y2="{gy:.1f}" class="g"/>')
        grid.append(f'<text x="{pad_l - 8}" y="{gy + 4:.1f}" text-anchor="end" class="wl">{w_max * (4 - i) / 4:g}</text>')
        grid.append(f'<text x="{pad_l + w + 8}" y="{gy + 4:.1f}" class="fl">{f_max * (4 - i) / 4:g}</text>')
    step = _nice(t_max / 6)
    t = 0.0
    while t <= t_max + 1e-6:
        grid.append(f'<text x="{x(t):.1f}" y="{pad_t + h + 18}" text-anchor="middle" class="ax">{_mmss(t)}</text>')
        t += step

    title = (
        f"{brew.started[:16].replace('T', ' ')} · {brew.final_weight:g} g in {_mmss(brew.duration)}"
        f" · peak {brew.peak_flow:g} g/s"
    )
    if brew.tds is not None:
        title += f" · TDS {brew.tds:g}%"
    if brew.extraction_yield is not None:
        title += f" · EY {brew.extraction_yield:g}%"

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}">
<style>
text{{font:12px -apple-system,Segoe UI,Roboto,sans-serif;fill:#666}}
.t{{font-size:14px;fill:#222}} .g{{stroke:#e6e6e6}} .wl{{fill:#2b6cb0}} .fl{{fill:#c05621}}
.w{{fill:none;stroke:#2b6cb0;stroke-width:2.5}} .f{{fill:none;stroke:#c05621;stroke-width:1.5;opacity:.85}}
</style>
<rect width="100%" height="100%" fill="#fff"/>
<text x="{pad_l}" y="24" class="t">{title}</text>
{''.join(grid)}
<polyline class="f" points="{flow_path}"/>
<polyline class="w" points="{weight_path}"/>
<text x="{pad_l}" y="{height - 6}" class="wl">— weight (g)</text>
<text x="{pad_l + 110}" y="{height - 6}" class="fl">— flow (g/s)</text>
</svg>"""


def _nice(v: float) -> float:
    """Smallest 'nice' number (1, 2, 2.5, 5 x 10^n) that is >= v."""
    if v <= 0:
        return 1.0
    mag = 10 ** math.floor(math.log10(v))
    for m in (1, 2, 2.5, 5, 10):
        if m * mag >= v - 1e-9:
            return m * mag
    return 10 * mag


def _mmss(s: float) -> str:
    s = int(round(s))
    return f"{s // 60}:{s % 60:02d}"
