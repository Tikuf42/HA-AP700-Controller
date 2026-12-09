"""Moonlight levels and the kick past the LEDs' relight point (docs/PROTOCOL.md, seen on the lamps 2026-12-06)."""
import json
import pathlib

import pytest

from protocol import color

CALS = {s: json.loads((pathlib.Path(__file__).parent.parent / "docs" / "captures" / f"calibration_{s}.json")
                      .read_text())["rows_1_to_66"] for s in ("KD00000001", "KD00000002")}


@pytest.mark.parametrize("serial", CALS)
@pytest.mark.parametrize("kind", ["red", "blue"])
def test_level_zero_is_the_apps_button(serial, kind):
    assert color.moonlight(kind, 0, CALS[serial]) == color.ios_moonlight(kind, CALS[serial])


def test_full_moon_is_the_users_pick_on_the_right_lamp():
    ch, ib = color.moonlight("red", 100, CALS["KD00000001"])
    assert ch[11] == 539 and ib == 0  # 499 x 1.08; 540 was picked by eye


@pytest.mark.parametrize("kind", ["red", "blue"])
def test_levels_never_go_below_the_row_and_rise_monotonically(kind):
    cal = CALS["KD00000002"]
    row = color.ios_moonlight(kind, cal)[0]
    prev = row
    for lvl in range(0, 101, 5):
        ch = color.moonlight(kind, lvl, cal)[0]
        assert all(c >= r for c, r in zip(ch, row))
        assert all(c >= p for c, p in zip(ch, prev))
        assert [c > 1 for c in ch] == [r > 1 for r in row]  # no channel switches on or off: no hue shift
        prev = ch


def test_kick_from_dark_into_moonlight_red():
    cal = CALS["KD00000002"]  # Left: row 509, relights at 550
    target = color.moonlight("red", 0, cal)
    kick = color.kick_frame(None, target)
    assert kick is not None and kick[0][11] == color.KICK_LEVEL and kick[1] == target[1]
    # from a blue color (channel 12 dark): the bug that left the Left lamp dark on 2026-12-06
    lit = color.lit_after(None, color.named_color("Deep Ocean Blue", 1, cal)[0])
    assert color.kick_frame(lit, target) is not None


def test_no_kick_once_lit():
    cal = CALS["KD00000001"]
    row = color.moonlight("red", 0, cal)
    lit = color.lit_after(None, color.kick_frame(None, row)[0])  # after the kick
    lit = color.lit_after(lit, row[0])
    assert color.kick_frame(lit, color.moonlight("red", 100, cal)) is None  # up to full moon
    assert color.kick_frame(color.lit_after(lit, color.moonlight("red", 100, cal)[0]), row) is None  # back down


def test_blue_moonlight_and_colors_need_no_kick():
    cal = CALS["KD00000001"]
    assert color.kick_frame(None, color.moonlight("blue", 0, cal)) is None  # 576/597: lights from dark (seen)
    assert color.kick_frame(None, color.named_color("Ocean Blue 3", 30, cal)) is None


def test_a_slow_ramp_into_moonlight_kicks_once():
    cal = CALS["KD00000002"]
    start, end = color.named_color("Deep Ocean Blue", 1, cal), color.moonlight("red", 0, cal)
    lit, kicks = color.lit_after(None, start[0]), 0
    for frame in color.blend_frames(start, end, 600):
        if (k := color.kick_frame(lit, frame)) is not None:
            kicks += 1
            lit = color.lit_after(lit, k[0])
        lit = color.lit_after(lit, frame[0])
    assert kicks == 1 and lit[11]


@pytest.mark.parametrize("serial", CALS)
def test_a_ramp_kicks_clear_of_the_hold_edge(serial):
    """2026-12-08: the kick at 490 (the hold edge) didn't keep Moonlight Red lit. Kick from KICK_FROM, high enough."""
    cal = CALS[serial]
    start, end = color.named_color("Deep Ocean Blue", 1, cal), color.moonlight("red", 0, cal)
    lit = color.lit_after(None, start[0])
    for frame in color.blend_frames(start, end, 2000):
        if (k := color.kick_frame(lit, frame)) is not None:
            assert frame[0][11] >= color.KICK_FROM and k[0][11] >= color.KICK_LEVEL > 550
            return
        lit = color.lit_after(lit, frame[0])
    pytest.fail("no kick")


def test_dropping_below_the_floor_counts_as_dark():
    lit = color.lit_after(None, [0] * 11 + [600])
    assert lit[11]
    assert not color.lit_after(lit, [0] * 11 + [480])[11]
