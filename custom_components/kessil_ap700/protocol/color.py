"""Color model for the Kessil AP700: wheel angle + intensity -> the 12 channel values for cmd 0x01.

The model reproduces what the Kessil iOS app sends. It was fitted to packet captures of the app driving real
lamps, and it explains every captured color frame (tests/test_color_ios.py). Each lamp stores its own
calibration (66 patterns of 12 channels, read with cmd 0x03), and colors are interpolated from those patterns.

Calibration indexing: `cal[0]` is pattern 1.

How the app's color wheel is laid out (named bands, their angles and calibration patterns):
  - Blue side (90 deg < angle < 270 deg): nine flat bands, Sky Blue ... Deep Ocean Blue. Every angle inside a band
    gives the same color, and red/green overrides can replace channels 11/5.
  - Warm side: neighbouring bands (Indigo, Purple, Red, Orange, Yellow, Green, Blue) are blended linearly.
Intensity: low -> mid pattern over 0-50 %, mid -> high pattern over 50-100 %. The intensity byte sent is ceil(%).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

Calibration = list[list[int]]


@dataclass(frozen=True)
class ColorRegion:
    name: str
    high_angle: float
    low_angle: float
    high: int  # 0-based index into the calibration table (pattern number - 1)
    mid: int
    low: int


REGIONS: dict[str, ColorRegion] = {
    r.name: r
    for r in (
        ColorRegion("Sky Blue", 91.0, 109.0, 24, 25, 26),
        ColorRegion("Ocean Blue 7", 110.0, 129.0, 21, 22, 23),
        ColorRegion("Ocean Blue 6", 130.0, 149.0, 18, 19, 20),
        ColorRegion("Ocean Blue 5", 150.0, 169.0, 15, 16, 17),
        ColorRegion("Ocean Blue 4", 170.0, 189.0, 12, 13, 14),
        ColorRegion("Ocean Blue 3", 190.0, 209.0, 9, 10, 11),
        ColorRegion("Ocean Blue 2", 210.0, 229.0, 6, 7, 8),
        ColorRegion("Ocean Blue 1", 230.0, 249.0, 3, 4, 5),
        ColorRegion("Deep Ocean Blue", 250.0, 267.0, 0, 1, 2),
        ColorRegion("Indigo", 270.0, 271.0, 48, 49, 50),
        ColorRegion("Purple", 285.0, 325.0, 51, 52, 53),
        ColorRegion("Red", 325.0, 339.0, 33, 34, 35),
        ColorRegion("Orange", 340.0, 359.0, 36, 37, 38),
        ColorRegion("Yellow", 15.0, 64.0, 39, 40, 41),
        ColorRegion("Green", 65.0, 110.0, 42, 43, 44),
        ColorRegion("Blue", 90.0, 90.0, 45, 46, 47),
        ColorRegion("Moon Red", 400.0, 400.0, 27, 28, 29),
        ColorRegion("Mood Blue", 401.0, 401.0, 30, 31, 32),
    )
}

# Wheel bands as [start, end) in degrees -> (band, neighbour it blends towards). 90 deg exactly is "Blue".
_BANDS: tuple[tuple[float, float, str, str], ...] = (
    (0.0, 15.0, "Orange", "Yellow"),
    (15.0, 65.0, "Yellow", "Green"),
    (65.0, 90.0, "Green", "Blue"),
    (90.0, 110.0, "Sky Blue", "Ocean Blue 7"),
    (110.0, 130.0, "Ocean Blue 7", "Ocean Blue 6"),
    (130.0, 150.0, "Ocean Blue 6", "Ocean Blue 5"),
    (150.0, 170.0, "Ocean Blue 5", "Ocean Blue 4"),
    (170.0, 190.0, "Ocean Blue 4", "Ocean Blue 3"),
    (190.0, 210.0, "Ocean Blue 3", "Ocean Blue 2"),
    (210.0, 230.0, "Ocean Blue 2", "Ocean Blue 1"),
    (230.0, 250.0, "Ocean Blue 1", "Deep Ocean Blue"),
    (250.0, 270.0, "Deep Ocean Blue", "Indigo"),
    (270.0, 285.0, "Indigo", "Purple"),
    (285.0, 325.0, "Purple", "Red"),
    (325.0, 340.0, "Red", "Orange"),
    (340.0, 360.0, "Orange", "Yellow"),
)

BLUE_SIDE = (90.0, 270.0)  # exclusive: flat blue bands, red/green overrides allowed
ALL_ONES = [1] * 12  # what the app sends at 0 %


def _trunc(x: float) -> int:
    return math.trunc(x)


def angle_to_color(angle: float) -> tuple[str | None, str | None]:
    """The band an angle falls in, and the neighbouring band it blends towards. (None, None) outside 0-360."""
    if angle == 90.0:
        return "Blue", "Sky Blue"
    for start, end, band, nxt in _BANDS:
        if start <= angle < end:
            return band, nxt
    return None, None


def ios_region_value(cal: Calibration, region: str, percent: float) -> list[int]:
    """One band's channels at a slider position: low -> mid over 0-50 %, mid -> high over 50-100 %.

    Truncated per channel. The capture shows truncation happens here, before any warm-side blend.
    """
    r = REGIONS[region]
    p = min(max(float(percent), 0.0), 100.0)
    if p < 50.0:
        a, b, t = cal[r.low], cal[r.mid], p / 50.0
    else:
        a, b, t = cal[r.mid], cal[r.high], (p - 50.0) / 50.0
    return [_trunc(x + (y - x) * t) for x, y in zip(a, b)]


def _blend_ratio(angle: float, band: str) -> float:
    """How far `angle` sits from `band`'s start towards its neighbour (0..1), linear in angle.

    The captures prove that warm colors are linear blends of two neighbouring bands. They can't show the
    app's exact angle-to-ratio mapping, because frames carry no angle, so a linear mapping across the
    band's angle range is assumed. Band edges were checked by eye against the app (pure red matched).
    """
    r = REGIONS[band]
    d = angle + 360.0 if angle < 15.0 else angle
    span = abs(r.high_angle - r.low_angle)
    ratio = abs(r.high_angle - d) / span if span > 0.0 else 0.0
    return min(max(ratio, 0.0), 1.0)


def ios_color(angle: float, percent: float, cal: Calibration, red: int = 0, green: int = 0) -> tuple[list[int], int]:
    """Channels + intensity byte for a wheel angle (0-359) and slider percent (0-100), as the iOS app sends.

    - percent 0                    -> all channels 1, byte 0
    - blue side (90 < angle < 270) -> the band's values; red/green overrides replace ch11/ch5
    - warm side                    -> trunc(lerp(V(band), V(neighbour), ratio))
    - intensity byte               -> ceil(percent)
    """
    p = min(max(float(percent), 0.0), 100.0)
    if p <= 0.0:
        return list(ALL_ONES), 0
    a = float(angle) % 360.0
    band, nxt = angle_to_color(a)
    if BLUE_SIDE[0] < a < BLUE_SIDE[1]:
        ch = ios_region_value(cal, band, p)
        if green > 0:
            ch[5] = int(green)
        if red > 0:
            ch[11] = int(red)
    else:
        r = _blend_ratio(a, band)
        v1, v2 = ios_region_value(cal, band, p), ios_region_value(cal, nxt, p)
        ch = [_trunc(x + (y - x) * r) for x, y in zip(v1, v2)]
    return ch, math.ceil(p)


def ios_moonlight(kind: str, cal: Calibration) -> tuple[list[int], int]:
    """Moonlight buttons: low pattern of Mood Blue (pattern 33) or Moon Red (pattern 30), intensity byte 0."""
    if kind == "blue":
        return list(cal[REGIONS["Mood Blue"].low]), 0
    if kind == "red":
        return list(cal[REGIONS["Moon Red"].low]), 0
    raise ValueError(kind)


def ios_explain(ch: list[int], ib: int, cal: Calibration, window: tuple[float, float] = (-3.0, 1.0), steps: int = 160):
    """Search for model parameters that reproduce a captured frame. Used by the golden tests.

    The slider position is searched in [ib + window[0], ib + window[1]], because during fast drags the app's
    intensity byte can lag the channels by a few steps. Returns a description or None.
    """
    if ch == ALL_ONES:
        return ("off",)
    for kind in ("blue", "red"):
        if [ch, ib] == list(ios_moonlight(kind, cal)):
            return ("moonlight", kind)
    warm_bands = {"Moon Red", "Mood Blue", "Indigo", "Purple", "Red", "Orange", "Yellow", "Green"}
    blue = [n for n in REGIONS if n not in warm_bands]
    warm = [("Indigo", "Purple"), ("Purple", "Red"), ("Red", "Orange"), ("Orange", "Yellow"),
            ("Yellow", "Green"), ("Green", "Blue"), ("Deep Ocean Blue", "Indigo")]
    lo, hi = window
    for k in range(steps + 1):
        p = max(0.0, ib + lo + (hi - lo) * k / steps)
        for reg in blue:
            v = ios_region_value(cal, reg, p)
            if v == ch:
                return ("blue", reg, p)
            if all(v[i] == ch[i] for i in range(12) if i not in (5, 11)):
                return ("blue+override", reg, p, ch[11], ch[5])
        for c1, c2 in warm:
            r = _ratio_interval(ios_region_value(cal, c1, p), ios_region_value(cal, c2, p), ch)
            if r is not None:
                return ("warm", c1, c2, p, r)
    return None


def _ratio_interval(a: list[int], b: list[int], ch: list[int]):
    """The range of blend ratios r for which trunc(a + (b - a) * r) == ch on every channel, or None."""
    lo, hi = -1e-9, 1.0 + 1e-9
    for x, y, c in zip(a, b, ch):
        if y == x:
            if x != c:
                return None
            continue
        t1, t2 = (c - x) / (y - x), (c + 1 - x) / (y - x)
        if t1 > t2:
            t1, t2 = t2, t1
        lo, hi = max(lo, t1), min(hi, t2)
        if lo > hi + 1e-12:
            return None
    return lo, hi


# --------------------------------------------------------------------------- Home Assistant mapping

BLUE_BANDS = ("Sky Blue", "Ocean Blue 7", "Ocean Blue 6", "Ocean Blue 5", "Ocean Blue 4", "Ocean Blue 3",
              "Ocean Blue 2", "Ocean Blue 1", "Deep Ocean Blue")
WARM_BANDS = ("Indigo", "Purple", "Red", "Orange", "Yellow", "Green", "Blue")
NAMED_COLORS = BLUE_BANDS + WARM_BANDS

# The wheel angle shown in Home Assistant (as hue) for each named color: the middle of a blue band, or a point
# inside the warm band. A named color itself is sent as the band's own calibration patterns (no blending).
NAMED_COLOR_HUE: dict[str, float] = {
    **{name: 100.0 + 20.0 * i for i, name in enumerate(BLUE_BANDS)},
    "Indigo": 277.0, "Purple": 305.0, "Red": 332.0, "Orange": 357.0, "Yellow": 40.0, "Green": 77.0, "Blue": 90.0,
}


def percent_from_brightness(brightness: int) -> int:
    """HA brightness 1-255 -> the app's slider percent, 1-100 (whole percent, as the app's slider shows)."""
    return min(100, max(1, round(brightness * 100 / 255)))


def brightness_from_percent(percent: int) -> int:
    """The lamp's intensity percent -> HA brightness 1-255. Round-trips with percent_from_brightness."""
    return min(255, max(1, round(percent * 255 / 100)))


def is_blue_side(hue: float) -> bool:
    return BLUE_SIDE[0] < float(hue) % 360.0 < BLUE_SIDE[1]


def named_color(name: str, percent: float, cal: Calibration, red: int = 0, green: int = 0) -> tuple[list[int], int]:
    """Channels + intensity byte for a named color: the band's own patterns at the slider position.

    For the blue bands this is exactly what the app sends for any angle inside the band. Red/green overrides
    apply to blue bands only, as in the app.
    """
    if name not in NAMED_COLORS:
        raise ValueError(f"unknown color {name!r}")
    p = min(max(float(percent), 0.0), 100.0)
    if p <= 0.0:
        return list(ALL_ONES), 0
    ch = ios_region_value(cal, name, p)
    if name in BLUE_BANDS:
        if green > 0:
            ch[5] = int(green)
        if red > 0:
            ch[11] = int(red)
    return ch, math.ceil(p)


# --------------------------------------------------------------------------- moonlight level and the LED floor
# The app's moonlight row sits at the LEDs' hold floor: Moon Red ch12 = 499 holds, <= 470 goes dark, and a dark
# channel only relights above ~540-550 (seen on both lamps 2026-12-06, docs/PROTOCOL.md). So moonlight is never
# dimmed below the row: level 0 % = the app's row, 100 % = the row x MOON_MAX ("full moon", the user's pick).
MOON_MAX = 1.08
# The LEDs have hysteresis (both lamps, 2026-12-06): a lit channel holds down to ~490 (dark at 470/480); a dark one
# lights again only from ~540-550. So a channel whose target sits in that band needs a short kick when it's dark.
HOLD_MIN = 490  # below this a channel goes dark
RELIGHT = 560  # from here a dark channel lights (measured 540 / 550, plus margin)
# A dark channel is kicked only once its target reaches KICK_FROM: a kick at the very edge of the hold band (490)
# followed by a slow ramp left Moonlight Red dark on 2026-12-08. The app's rows start at 499, so 495 still kicks
# every moonlight row, and the kick itself goes to at least KICK_LEVEL (clear of the 540/550 relight point).
KICK_FROM = 495
# 2026-12-09: a 650 kick still left the lamps dark at night. Red 1 % (907) is the level seen to relight and hold
# (2026-12-06), so kick to that.
KICK_LEVEL = 907
KICK_FACTOR = 1.1
KICK_SECONDS = 2.0


def moonlight(kind: str, level: float, cal: Calibration) -> tuple[list[int], int]:
    """Moonlight at `level` 0-100 %: 0 = exactly the app's button, 100 = full moon (row x MOON_MAX)."""
    ch, ib = ios_moonlight(kind, cal)
    f = 1.0 + (MOON_MAX - 1.0) * min(max(float(level), 0.0), 100.0) / 100.0
    return [round(v * f) if v > 1 else v for v in ch], ib


MOON_ENTRY_BLUE = 1.3  # Moon Blue's channels x this: the "1 % blue" a ramp into blue moonlight passes through


def moon_entry(kind: str, cal: Calibration) -> tuple[list[int], int]:
    """The frame a ramp into moonlight goes through before settling to the moonlight level: the moonlight's own
    color at about 1 % (Red 1 % = channel 12 at 907 for Moon Red), so its LEDs are lit well before the color they
    replace fades out, and the settle down to moonlight stays above the hold floor."""
    if kind == "red":
        return named_color("Red", 1, cal)
    ch, _ = ios_moonlight(kind, cal)
    return [round(v * MOON_ENTRY_BLUE) if v > 1 else v for v in ch], 1


def lit_after(lit: list[bool] | None, channels: list[int]) -> list[bool]:
    """Which channels are lit after showing `channels`, given which were lit before (None = unknown = dark)."""
    before = lit if lit is not None else [False] * len(channels)
    return [True if v >= RELIGHT else False if v < HOLD_MIN else b for v, b in zip(channels, before)]


def kick_frame(lit: list[bool] | None, target: tuple[list[int], int]) -> tuple[list[int], int] | None:
    """The frame to show for KICK_SECONDS before `target`, or None: needed when a channel's target sits between
    KICK_FROM and RELIGHT while that channel is dark (it would stay dark). The kick lifts those channels well past
    RELIGHT. A channel between HOLD_MIN and KICK_FROM is left dark: too close to the floor to keep a kick."""
    ch, ib = target
    before = lit if lit is not None else [False] * len(ch)
    if not any(KICK_FROM <= t < RELIGHT and not b for t, b in zip(ch, before)):
        return None
    return [max(round(t * KICK_FACTOR), KICK_LEVEL) if KICK_FROM <= t < RELIGHT else t for t in ch], ib


# --------------------------------------------------------------------------- transitions

Frame = tuple[list[int], int]  # 12 channel values + intensity byte


def transition_steps(start: Frame, end: Frame, duration: float, rate: float) -> int:
    """How many frames a fade needs: `rate` per second, but no more than there are distinct values to show."""
    span = max([abs(a - b) for a, b in zip(start[0], end[0])] + [abs(start[1] - end[1])])
    return max(1, min(round(duration * rate), span))


def blend_frames(start: Frame, end: Frame, n: int) -> list[Frame]:
    """n frames from just after `start` to exactly `end`, each channel and the intensity byte linear."""
    out = []
    for i in range(1, n + 1):
        t = i / n
        ch = [round(a + (b - a) * t) for a, b in zip(start[0], end[0])]
        out.append((ch, round(start[1] + (end[1] - start[1]) * t)))
    return out
