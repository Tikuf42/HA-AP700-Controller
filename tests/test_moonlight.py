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
    assert kick is not None and kick[0][11] == 560 and kick[1] == target[1]
    assert color.kick_frame(list(color.ALL_ONES), target) is not None
    # from a blue color (channel 12 at 0) as well: the bug that left the Left lamp dark on 2026-12-06
    assert color.kick_frame(color.named_color("Deep Ocean Blue", 1, cal)[0], target) is not None


def test_no_kick_when_already_lit_or_bright():
    cal = CALS["KD00000001"]
    row = color.moonlight("red", 0, cal)
    assert color.kick_frame(row[0], color.moonlight("red", 50, cal)) is None  # lit, going up
    assert color.kick_frame(row[0], color.moonlight("red", 100, cal)) is None  # lit, up to full moon
    assert color.kick_frame(color.moonlight("red", 100, cal)[0], row) is None  # lit, going down to the row
    assert color.kick_frame(None, color.named_color("Ocean Blue 3", 30, cal)) is None  # nothing near the floor
