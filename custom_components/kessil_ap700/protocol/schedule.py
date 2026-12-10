"""The light schedule: points through the day, what to show at any moment, the moon, and telling the schedule's
own changes apart from someone else's. No Home Assistant imports, so it is testable on its own.

A point is reached AT its time. Its `fade` says how the light gets there from the previous point:
  None = ramp over the whole gap since the previous point (as the lamp's own program does),
  0    = snap at the point's time,
  N    = hold the previous point, then ramp over the last N minutes.
The day wraps: the last point leads into the next day's first point.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone

from . import color

OFF = "Off"
MOONLIGHT = {"Moonlight Blue": "blue", "Moonlight Red": "red"}
TARGETS: tuple[str, ...] = (*color.NAMED_COLORS, *MOONLIGHT, OFF)

MODE_MANUAL = 0x02
MODE_PROGRAM = 0x09


@dataclass(frozen=True)
class Point:
    at: time
    target: str  # a named color, "Moonlight Blue" / "Moonlight Red", or "Off"
    level: int = 100  # color: the app's slider 1-100. Moonlight: 0-100 between the app's moonlight and full moon.
    fade: int | None = None  # minutes, see the module docstring

    @property
    def is_off(self) -> bool:
        return self.target == OFF

    @property
    def moon_kind(self) -> str | None:
        return MOONLIGHT.get(self.target)

    def label(self) -> str:
        if self.is_off:
            return OFF
        return f"{self.target} · {self.level} %"

    def as_dict(self) -> dict:
        return {"at": self.at.strftime("%H:%M"), "target": self.target, "level": self.level, "fade": self.fade}

    @classmethod
    def from_dict(cls, d: dict) -> Point:
        at = d["at"]
        if isinstance(at, str):
            hh, mm = at.split(":")[:2]  # the time selector sends HH:MM:SS
            at = time(int(hh), int(mm))
        fade = d.get("fade")
        fade = None if fade in (None, "") else int(fade)
        return cls(at=at, target=str(d["target"]), level=int(d.get("level", 100)), fade=fade)


class ScheduleError(ValueError):
    """A schedule that can't be used; the message says why (shown in the options flow)."""


def _minutes(t: time) -> int:
    return t.hour * 60 + t.minute


def validate(points: list[Point]) -> list[Point]:
    """Sorted, checked points. Raises ScheduleError."""
    if len(points) < 2:
        raise ScheduleError("A schedule needs at least 2 points")
    pts = sorted(points, key=lambda p: _minutes(p.at))
    for p in pts:
        if p.target not in TARGETS:
            raise ScheduleError(f"{p.at:%H:%M}: unknown target {p.target!r}")
        lo = 0 if (p.moon_kind or p.is_off) else 1
        if not lo <= p.level <= 100:
            raise ScheduleError(f"{p.at:%H:%M}: level must be {lo}-100")
        if p.fade is not None and p.fade < 0:
            raise ScheduleError(f"{p.at:%H:%M}: fade can't be negative")
    for a, b in zip(pts, pts[1:]):
        if _minutes(a.at) == _minutes(b.at):
            raise ScheduleError(f"Two points at {a.at:%H:%M}")
    for i, p in enumerate(pts):
        gap = (_minutes(p.at) - _minutes(pts[i - 1].at)) % 1440 or 1440
        if p.fade is not None and p.fade > gap:
            raise ScheduleError(f"{p.at:%H:%M}: the fade ({p.fade} min) is longer than the {gap} min since the "
                                f"previous point")
    return pts


# --------------------------------------------------------------------------- where the schedule is

@dataclass(frozen=True)
class Segment:
    prev: Point  # the point last reached
    next: Point  # the point being worked towards
    prev_at: datetime
    next_at: datetime
    ramp_start: datetime  # before this the light holds `prev`
    fraction: float  # 0 = prev, 1 = next

    @property
    def ramping(self) -> bool:
        return 0.0 < self.fraction < 1.0


def _occurrence(day: date, p: Point, tz) -> datetime:
    # A wall time in a DST gap is normalised through UTC (02:30 on a spring-forward day becomes 03:30).
    return datetime.combine(day, p.at, tzinfo=tz).astimezone(timezone.utc).astimezone(tz)


class Schedule:
    def __init__(self, points: list[Point]) -> None:
        self.points = validate(points)

    def _occurrences(self, now: datetime) -> list[tuple[datetime, Point]]:
        tz = now.tzinfo
        d = now.date()
        occ = [(_occurrence(d + timedelta(days=k), p, tz), p) for k in (-1, 0, 1) for p in self.points]
        return sorted(occ, key=lambda o: o[0])

    def segment(self, now: datetime) -> Segment:
        """Where the schedule is at `now` (timezone-aware, local time zone).
        The arithmetic runs in UTC: same-zone aware datetimes subtract on wall-clock time, wrong on DST days."""
        tz = now.tzinfo
        u = now.astimezone(timezone.utc)
        occ = [(t.astimezone(timezone.utc), q) for t, q in self._occurrences(now)]
        i = max(k for k, (t, _) in enumerate(occ) if t <= u)
        (pa, p), (na, n) = occ[i], occ[i + 1]
        start = pa if n.fade is None else max(pa, na - timedelta(minutes=n.fade))
        if u < start:
            frac = 0.0
        elif na <= start:
            frac = 1.0
        else:
            frac = (u - start) / (na - start)
        return Segment(prev=p, next=n, prev_at=pa.astimezone(tz), next_at=na.astimezone(tz),
                       ramp_start=start.astimezone(tz), fraction=min(max(frac, 0.0), 1.0))

    def next_change(self, now: datetime) -> datetime:
        """When the light next starts to change: the start of the coming ramp, or the next point's time."""
        s = self.segment(now)
        return s.ramp_start if now.astimezone(timezone.utc) < s.ramp_start.astimezone(timezone.utc) else s.next_at

    def day_curve(self, day: date, tz, step_minutes: int = 10,
                  moon: float = 1.0) -> list[tuple[datetime, str, float]]:
        """(time, target, level) samples over one local day, for previews and the card. Off = level 0."""
        out = []
        t = datetime.combine(day, time(0), tzinfo=tz)
        end = t + timedelta(days=1)
        while t <= end:
            s = self.segment(t)
            out.append((t, *blend_label(s, moon)))
            t += timedelta(minutes=step_minutes)
        return out


def _point_level(p: Point, moon: float) -> float:
    if p.is_off:
        return 0.0
    if p.moon_kind:
        return p.level * moon
    return float(p.level)


def blend_label(s: Segment, moon: float = 1.0) -> tuple[str, float]:
    """The target name and level showing in a segment (for display; the frame comes from `frame_at`)."""
    a, b = s.prev, s.next
    la, lb = _point_level(a, moon), _point_level(b, moon)
    p = b if s.fraction >= 0.5 else a
    return p.target, round(la + (lb - la) * s.fraction, 1)


# --------------------------------------------------------------------------- what to send

MOON_SETTLE_SECONDS = 60  # the end of a ramp into moonlight: from the ~1 % entry color down to the moonlight level


@dataclass(frozen=True)
class Desired:
    frame: color.Frame
    power: bool


def point_frame(p: Point, cal: color.Calibration, moon: float = 1.0, level: float | None = None) -> color.Frame:
    lvl = _point_level(p, moon) if level is None else level
    if p.is_off:
        return list(color.ALL_ONES), 0
    if p.moon_kind:
        return color.moonlight(p.moon_kind, lvl, cal)
    return color.named_color(p.target, lvl, cal)


def desired(s: Segment, cal: color.Calibration, moon: float = 1.0) -> Desired:
    """The frame (and power) for a segment. `moon` is the moon factor 0-1 applied to moonlight points.

    Same color or same moonlight on both ends: that model at the interpolated level (each step is a color the app
    could show). Anything else: the channels blend linearly. Off ends blend to/from all-ones (the app's dark).
    """
    a, b, f = s.prev, s.next, s.fraction
    if a.is_off and (f <= 0.0 or b.is_off):
        return Desired((list(color.ALL_ONES), 0), power=False)
    if f >= 1.0 and b.is_off:
        return Desired((list(color.ALL_ONES), 0), power=False)
    if f <= 0.0:
        return Desired(point_frame(a, cal, moon), power=True)
    if f >= 1.0:
        return Desired(point_frame(b, cal, moon), power=True)
    if a.target == b.target:
        lvl = _point_level(a, moon) + (_point_level(b, moon) - _point_level(a, moon)) * f
        return Desired(point_frame(a, cal, moon, level=lvl), power=True)
    fa, fb = point_frame(a, cal, moon), point_frame(b, cal, moon)
    if a.moon_kind and not b.moon_kind and not b.is_off:
        # Out of moonlight into a color: a straight blend creeps the color's channels up from 0 through the LEDs'
        # dead zone, so the tank sits dark for most of the ramp and a kick there only flashes (2026-12-10). So go
        # to the color at 1 % (the app's dimmest, which lights) within the first minute, then ramp up from there.
        total = (s.next_at.astimezone(timezone.utc) - s.ramp_start.astimezone(timezone.utc)).total_seconds()
        k = min(MOON_SETTLE_SECONDS, total / 2) / total if total > 0 else 1.0
        entry = point_frame(b, cal, moon, level=1)
        if f < k:
            return Desired(mix(fa, entry, f / k), power=True)
        lvl = 1.0 + (_point_level(b, moon) - 1.0) * (f - k) / (1.0 - k)
        return Desired(point_frame(b, cal, moon, level=lvl), power=True)
    if b.moon_kind and not a.moon_kind:
        # Into moonlight: a straight blend leaves the moonlight channels below the LEDs' turn-on level until the
        # last minute, long after the old color has faded out (dark tank, 2026-12-09). So blend to the moonlight's
        # own color at ~1 % (lit from about half way, the kick helps), then settle down to the moonlight level.
        entry = color.moon_entry(b.moon_kind, cal)
        total = (s.next_at.astimezone(timezone.utc) - s.ramp_start.astimezone(timezone.utc)).total_seconds()
        k = 1.0 - min(MOON_SETTLE_SECONDS, total / 2) / total if total > 0 else 0.0
        if f < k:
            return Desired(mix(fa, entry, f / k), power=True)
        return Desired(mix(entry, fb, (f - k) / (1.0 - k)), power=True)
    ch = [round(x + (y - x) * f) for x, y in zip(fa[0], fb[0])]
    return Desired((ch, round(fa[1] + (fb[1] - fa[1]) * f)), power=True)


# --------------------------------------------------------------------------- the moon

SYNODIC_DAYS = 29.530588853
_NEW_MOON = datetime(2000, 1, 6, 18, 14, tzinfo=timezone.utc)
PHASES = ("new_moon", "waxing_crescent", "first_quarter", "waxing_gibbous",
          "full_moon", "waning_gibbous", "last_quarter", "waning_crescent")


def moon_age(t: datetime) -> float:
    """Days since the last new moon (mean synodic month; within about half a day)."""
    return ((t - _NEW_MOON).total_seconds() / 86400.0) % SYNODIC_DAYS


def moon_illumination(t: datetime) -> float:
    """Lit fraction of the moon's disc, 0 (new) to 1 (full)."""
    return (1.0 - math.cos(2.0 * math.pi * moon_age(t) / SYNODIC_DAYS)) / 2.0


def moon_phase(t: datetime) -> str:
    return PHASES[int((moon_age(t) / SYNODIC_DAYS) * 8 + 0.5) % 8]


def night_reference(now: datetime) -> datetime:
    """The moment that stands for 'tonight': the midnight inside the night now belongs to. Before noon that is the
    midnight just past, after noon the coming one, so one night keeps one moon (no jump at 00:00)."""
    day = now.date() if now.hour < 12 else now.date() + timedelta(days=1)
    return datetime.combine(day, time(0), tzinfo=now.tzinfo)


def moon_factor(now: datetime, floor: float = 0.1) -> float:
    """Tonight's moonlight factor 0-1: the illumination, but at least `floor` so new-moon nights aren't dark."""
    return max(floor, moon_illumination(night_reference(now)))


# --------------------------------------------------------------------------- whose change was it

@dataclass(frozen=True)
class Expect:
    """What the schedule last had confirmed by the lamp."""

    power: bool
    byte: int  # the intensity byte of the confirmed frame


@dataclass
class Watch:
    """Per-lamp state for `decide`: two differing polls in a row are needed to call an override."""

    strikes: int = 0
    previous: Expect | None = field(default=None)


OK, OVERRIDE, REVERTED, PENDING = "ok", "override", "reverted", "pending"


def decide(power: bool, mode: int, byte: int, expected: Expect | None, watch: Watch) -> str:
    """Compare a status poll (power, status byte 1, raw status byte 3) with what the schedule sent.

    - Power off flips the mode to program by itself, so when off is expected only power is compared.
    - The poll may have been read just before the last write landed: the previous expectation also matches.
    - An uncommanded switch to the lamp's program (mode 0x09) while on means it reverted (power blip, reboot):
      re-apply, it's not someone taking over.
    - Anything else needs two polls in a row before it counts as an override.
    """
    if expected is None:
        watch.strikes = 0
        return OK
    cands = [e for e in (expected, watch.previous) if e is not None]
    if any(_matches(power, mode, byte, e) for e in cands):
        watch.strikes = 0
        return OK
    if power and mode == MODE_PROGRAM and expected.power:
        watch.strikes = 0
        return REVERTED
    watch.strikes += 1
    return OVERRIDE if watch.strikes >= 2 else PENDING


def _matches(power: bool, mode: int, byte: int, e: Expect) -> bool:
    if not e.power:
        return not power
    return power and mode == MODE_MANUAL and byte == e.byte


# --------------------------------------------------------------------------- the schedule as a whole

RUNNING, PAUSED, WAITING, DISABLED, PARTLY_PAUSED = "running", "paused", "waiting", "off", "partly_paused"


def overall_status(enabled: bool, lamp_states: list[str]) -> str:
    """One status for the schedule from its lamps' states: off / running / paused / partly_paused / waiting."""
    if not enabled:
        return DISABLED
    if not lamp_states:
        return WAITING
    if all(s == RUNNING for s in lamp_states):
        return RUNNING
    if all(s == PAUSED for s in lamp_states):
        return PAUSED
    if PAUSED in lamp_states:
        return PARTLY_PAUSED
    return WAITING if all(s == WAITING for s in lamp_states) else RUNNING


def mix(a: color.Frame, b: color.Frame, f: float) -> color.Frame:
    """A frame `f` (0-1) of the way from `a` to `b`: the catch-up fade when the schedule takes over again."""
    f = min(max(f, 0.0), 1.0)
    return [round(x + (y - x) * f) for x, y in zip(a[0], b[0])], round(a[1] + (b[1] - a[1]) * f)


def describe(p: Point, when: datetime | None = None) -> str:
    """'13:00 Ocean Blue 2 · 30 %' for sensors and the preview."""
    t = (when.strftime("%H:%M") if when else p.at.strftime("%H:%M"))
    return f"{t} {p.label()}"
