"""Golden tests: the iOS color model must explain every cmd-0x01 frame captured from the user's app."""
import json
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from analyze_frames import load  # noqa: E402
from protocol import color  # noqa: E402

CAPTURES = ROOT / "docs" / "captures"
SERIALS = {"R": "KD00000001", "L": "KD00000002"}


def cal(lamp):
    return json.loads((CAPTURES / f"calibration_{SERIALS[lamp]}.json").read_text())["rows_1_to_66"]


CAL = {k: cal(k) for k in SERIALS}


def parse01(f):
    a = f[5:-2]
    return [a[2 * i] | (a[2 * i + 1] << 8) for i in range(12)], a[29], bytes(a[24:29])


def unique_color_frames(name):
    seen = {}
    for x in load(str(CAPTURES / name)):
        if x["dir"] == "tx" and x["f"][4] == 0x01:
            ch, ib, pad = parse01(x["f"])
            seen.setdefault((x["lamp"], tuple(ch), ib, pad), x["t"])
    return seen


FRAMES = unique_color_frames("matrix1.frames.jsonl")


def test_capture_has_frames():
    assert len(FRAMES) > 2000


def test_padding_always_zero():
    assert all(pad == b"\x00" * 5 for (_, _, _, pad) in FRAMES)


def test_every_captured_frame_is_explained():
    unexplained = [
        (t, lamp, ib, list(ch))
        for (lamp, ch, ib, _), t in FRAMES.items()
        if color.ios_explain(list(ch), ib, CAL[lamp]) is None
    ]
    assert not unexplained, f"{len(unexplained)} frames unexplained, e.g. {unexplained[:3]}"


@pytest.mark.parametrize("lamp", ["R", "L"])
def test_full_and_half_intensity_are_calibration_rows(lamp):
    c = CAL[lamp]
    for name in ("Ocean Blue 3", "Deep Ocean Blue", "Sky Blue"):
        r = color.REGIONS[name]
        angle = (r.high_angle + r.low_angle) / 2
        assert color.ios_color(angle, 100, c) == (c[r.high], 100)
        assert color.ios_color(angle, 50, c) == (c[r.mid], 50)


@pytest.mark.parametrize("lamp", ["R", "L"])
def test_generated_frames_are_in_model_space(lamp):
    c = CAL[lamp]
    for angle in range(0, 360, 7):
        for pct in (1, 13, 37, 50, 51, 74, 99, 100):
            ch, ib = color.ios_color(angle, pct, c)
            assert ib == pct
            assert all(0 <= v <= 4095 for v in ch)
            assert color.ios_explain(ch, ib, c) is not None, (angle, pct, ch)


@pytest.mark.parametrize("lamp", ["R", "L"])
def test_moonlight_matches_capture(lamp):
    c = CAL[lamp]
    captured = {(ch, ib) for (l, ch, ib, _) in FRAMES if l == lamp}
    blue_ch, blue_ib = color.ios_moonlight("blue", c)
    red_ch, red_ib = color.ios_moonlight("red", c)
    assert (tuple(blue_ch), blue_ib) in captured
    assert (tuple(red_ch), red_ib) in captured


def test_zero_percent_is_all_ones():
    assert color.ios_color(200, 0, CAL["R"]) == ([1] * 12, 0)

