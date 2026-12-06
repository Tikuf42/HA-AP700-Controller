"""The Home Assistant mapping: brightness <-> percent, and named colors."""
import json
import pathlib

import pytest

from protocol import color

CAL = json.loads((pathlib.Path(__file__).parent.parent / "docs" / "captures" / "calibration_KD00000001.json")
                 .read_text())["rows_1_to_66"]


def test_brightness_round_trips_through_percent():
    for p in range(1, 101):
        assert color.percent_from_brightness(color.brightness_from_percent(p)) == p
    assert color.percent_from_brightness(1) == 1 and color.percent_from_brightness(255) == 100


@pytest.mark.parametrize("name", color.BLUE_BANDS)
def test_named_blue_band_equals_any_angle_in_the_band(name):
    hue = color.NAMED_COLOR_HUE[name]
    assert color.angle_to_color(hue)[0] == name
    for p in (1, 21, 50, 77, 100):
        assert color.named_color(name, p, CAL) == color.ios_color(hue, p, CAL)
        assert color.named_color(name, p, CAL, red=900, green=300) == color.ios_color(hue, p, CAL, red=900, green=300)


@pytest.mark.parametrize("name", color.WARM_BANDS)
def test_named_warm_color_hue_lies_in_its_band(name):
    assert color.angle_to_color(color.NAMED_COLOR_HUE[name])[0] == name
