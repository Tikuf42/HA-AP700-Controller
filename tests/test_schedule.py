"""The schedule model: segments, fades, wrap at midnight, DST, frames, the moon, and override decisions."""
import json
import pathlib
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from protocol import color
from protocol import schedule as sch
from protocol.schedule import Expect, Point, Schedule, Watch, decide

CAL = json.loads((pathlib.Path(__file__).parent.parent / "docs" / "captures" / "calibration_KD00000001.json")
                 .read_text())["rows_1_to_66"]
TZ = ZoneInfo("America/Edmonton")

# The user's schedule (from the lamp's saved program, plus moonlight all night and a 30 min sunrise).
REEF = [
    Point(time(9, 0), "Deep Ocean Blue", 1, fade=30),
    Point(time(11, 0), "Deep Ocean Blue", 5),
    Point(time(13, 0), "Ocean Blue 2", 30),
    Point(time(17, 0), "Ocean Blue 3", 30),
    Point(time(19, 0), "Deep Ocean Blue", 1),
    Point(time(21, 30), "Moonlight Red", 100),
]


def at(h, m=0, day=date(2026, 12, 7)):
    return datetime.combine(day, time(h, m), tzinfo=TZ)


def test_validate_sorts_and_rejects_bad_points():
    pts = sch.validate(list(reversed(REEF)))
    assert [p.at for p in pts] == sorted(p.at for p in REEF)
    with pytest.raises(sch.ScheduleError):
        sch.validate([REEF[0]])
    with pytest.raises(sch.ScheduleError, match="Two points"):
        sch.validate([REEF[0], Point(time(9, 0), "Red", 5), REEF[1]])
    with pytest.raises(sch.ScheduleError, match="longer"):
        sch.validate([Point(time(9, 0), "Red", 5), Point(time(10, 0), "Red", 9, fade=61)])
    with pytest.raises(sch.ScheduleError, match="unknown target"):
        sch.validate([Point(time(9, 0), "Pink", 5), REEF[1]])
    with pytest.raises(sch.ScheduleError, match="level"):
        sch.validate([Point(time(9, 0), "Red", 0), REEF[1]])


def test_point_from_selector_dict():
    p = Point.from_dict({"at": "08:30:00", "target": "Red", "level": 7, "fade": ""})
    assert p == Point(time(8, 30), "Red", 7, None)
    assert Point.from_dict(p.as_dict()) == p


def test_ramp_over_the_whole_gap():
    s = Schedule(REEF).segment(at(12))
    assert (s.prev.at, s.next.at) == (time(11), time(13))
    assert s.fraction == pytest.approx(0.5)
    assert s.ramping


def test_fade_holds_then_ramps_and_wraps_over_midnight():
    sc = Schedule(REEF)
    night = sc.segment(at(3))  # 21:30 moonlight held until the 30 min sunrise fade starts at 08:30
    assert night.prev.target == "Moonlight Red" and night.next.at == time(9)
    assert night.fraction == 0.0 and not night.ramping
    assert night.prev_at.date() == date(2026, 12, 6)
    assert sc.next_change(at(3)) == at(8, 30)
    assert sc.segment(at(8, 45)).fraction == pytest.approx(0.5)
    assert sc.next_change(at(8, 45)) == at(9)


def test_snap_fade_zero():
    sc = Schedule([Point(time(9), "Red", 10), Point(time(20), "Moonlight Blue", 0, fade=0)])
    assert sc.segment(at(19, 59)).fraction == 0.0
    assert sc.segment(at(20)).prev.target == "Moonlight Blue"


def test_dst_days_keep_point_times():
    sc = Schedule(REEF)
    spring = date(2027, 3, 14)  # 02:00 -> 03:00 in Edmonton
    fall = date(2026, 11, 1)  # 02:00 -> 01:00
    for d in (spring, fall):
        s = sc.segment(datetime.combine(d, time(12), tzinfo=TZ))
        assert s.prev_at.timetz().replace(tzinfo=None) == time(11) and s.fraction == pytest.approx(0.5)
        # the night segment spans the change and still ends at 08:30 local
        assert sc.next_change(datetime.combine(d, time(4), tzinfo=TZ)).time() == time(8, 30)


def test_desired_frames():
    sc = Schedule(REEF)
    # same color both ends: the app's model at the interpolated slider position
    d = sch.desired(sc.segment(at(10)), CAL)
    assert d.power and d.frame == color.named_color("Deep Ocean Blue", 3, CAL)
    # different colors: the channels blend
    mix = sch.desired(sc.segment(at(12)), CAL).frame[0]
    a, b = color.named_color("Deep Ocean Blue", 5, CAL)[0], color.named_color("Ocean Blue 2", 30, CAL)[0]
    assert mix == [round(x + (y - x) * 0.5) for x, y in zip(a, b)]
    # held moonlight at night, moon factor applied
    d = sch.desired(sc.segment(at(3)), CAL, moon=0.5)
    assert d.frame == color.moonlight("red", 50, CAL)
    # a blend between different colors ends exactly on the next point
    s = sc.segment(at(18, 59))
    end = sch.desired(sch.Segment(s.prev, s.next, s.prev_at, s.next_at, s.ramp_start, 1.0), CAL)
    assert end.frame == color.named_color("Deep Ocean Blue", 1, CAL)


def test_off_points_power_off_and_on():
    sc = Schedule([Point(time(8), "Ocean Blue 3", 30, fade=60), Point(time(22), sch.OFF, 0)])
    assert sch.desired(sc.segment(at(23)), CAL).power is False
    assert sch.desired(sc.segment(at(6, 59)), CAL).power is False
    assert sch.desired(sc.segment(at(7, 30)), CAL).power is True  # the hour-long sunrise from dark
    mid = sch.desired(sc.segment(at(15)), CAL)
    assert mid.power and mid.frame != color.named_color("Ocean Blue 3", 30, CAL)


def test_day_curve_covers_the_day():
    curve = Schedule(REEF).day_curve(date(2026, 12, 7), TZ, step_minutes=60, moon=1.0)
    assert len(curve) == 25
    assert curve[10][1:] == ("Deep Ocean Blue", 3.0)
    assert curve[3][1] == "Moonlight Red"


# --------------------------------------------------------------------------- moon

@pytest.mark.parametrize("when,expected", [
    (datetime(2026, 12, 24, 1, 28, tzinfo=timezone.utc), 1.0),  # full moon
    (datetime(2026, 12, 9, 0, 52, tzinfo=timezone.utc), 0.0),  # new moon
])
def test_moon_illumination_known_dates(when, expected):
    assert sch.moon_illumination(when) == pytest.approx(expected, abs=0.03)


def test_moon_is_pinned_to_the_night():
    evening, early = at(21, 30), at(3, day=date(2026, 12, 8))
    assert sch.night_reference(evening) == sch.night_reference(early)
    assert sch.moon_factor(evening) == sch.moon_factor(early)
    assert sch.moon_factor(datetime(2026, 12, 9, 2, tzinfo=TZ), floor=0.1) == pytest.approx(0.1, abs=0.02)


def test_moon_phase_names():
    assert sch.moon_phase(datetime(2026, 12, 24, 1, tzinfo=timezone.utc)) == "full_moon"
    assert sch.moon_phase(datetime(2026, 12, 9, 1, tzinfo=timezone.utc)) == "new_moon"


# --------------------------------------------------------------------------- override decisions

ON = Expect(power=True, byte=17)


def test_matching_poll_is_ok():
    w = Watch()
    assert decide(True, 0x02, 17, ON, w) == sch.OK


def test_two_differing_polls_make_an_override():
    w = Watch()
    assert decide(True, 0x02, 40, ON, w) == sch.PENDING
    assert decide(True, 0x02, 40, ON, w) == sch.OVERRIDE


def test_one_blip_is_forgiven():
    w = Watch()
    assert decide(True, 0x02, 40, ON, w) == sch.PENDING
    assert decide(True, 0x02, 17, ON, w) == sch.OK
    assert decide(True, 0x02, 40, ON, w) == sch.PENDING


def test_poll_racing_a_write_matches_the_previous_frame():
    w = Watch(previous=Expect(True, 16))
    assert decide(True, 0x02, 16, ON, w) == sch.OK


def test_moonlight_byte_zero_and_off_compare_power_only():
    assert decide(True, 0x02, 0, Expect(True, 0), Watch()) == sch.OK
    # power off flips the mode to program by itself
    assert decide(False, 0x09, 77, Expect(False, 0), Watch()) == sch.OK
    w = Watch()
    decide(True, 0x02, 30, Expect(False, 0), w)
    assert decide(True, 0x02, 30, Expect(False, 0), w) == sch.OVERRIDE  # someone turned it on


def test_lamp_program_while_on_means_reverted():
    # program mode reports byte 3 on a 0-255 scale; it is not compared, it's a revert
    assert decide(True, 0x09, 77, ON, Watch()) == sch.REVERTED


def test_turned_off_outside_ha_is_an_override():
    w = Watch()
    decide(False, 0x09, 77, ON, w)
    assert decide(False, 0x09, 77, ON, w) == sch.OVERRIDE


def test_overall_status():
    assert sch.overall_status(False, ["running"]) == "off"
    assert sch.overall_status(True, ["running", "running"]) == "running"
    assert sch.overall_status(True, ["paused", "paused"]) == "paused"
    assert sch.overall_status(True, ["paused", "running"]) == "partly_paused"
    assert sch.overall_status(True, ["waiting", "waiting"]) == "waiting"
    assert sch.overall_status(True, ["waiting", "running"]) == "running"
    assert sch.overall_status(True, []) == "waiting"


def test_mix_ends_exactly():
    a, b = color.named_color("Red", 10, CAL), color.moonlight("red", 0, CAL)
    assert sch.mix(a, b, 0) == (a[0], a[1]) and sch.mix(a, b, 1) == (b[0], b[1])
    assert sch.describe(REEF[2]) == "13:00 Ocean Blue 2 · 30 %"


def test_ramp_fraction_is_real_time_across_dst():
    """01:00 -> 05:00 on the spring-forward night is 3 real hours: halfway is 1.5 h in, at 03:30 local."""
    tz = ZoneInfo("America/New_York")
    s = sch.Schedule([sch.Point(time(1), "Deep Ocean Blue", 1), sch.Point(time(5), "Deep Ocean Blue", 100),
                      sch.Point(time(12), "Deep Ocean Blue", 1, fade=0)])
    seg = s.segment(datetime(2026, 3, 8, 3, 30, tzinfo=tz))
    assert abs(seg.fraction - 0.5) < 1e-9


def test_ramp_into_moonlight_never_goes_dark():
    """2026-12-09: the straight blend from Deep Ocean Blue into Moonlight Red left the tank dark for ~50 min."""
    sc = Schedule([Point(time(9), "Deep Ocean Blue", 1), Point(time(18), "Deep Ocean Blue", 1),
                   Point(time(19, 45), "Moonlight Red", 5)])
    entry, row = color.moon_entry("red", CAL), color.moonlight("red", 5 * 0.15, CAL)
    lit, t, dark = None, at(18), []
    while t <= at(19, 45):
        frame = sch.desired(sc.segment(t), CAL, moon=0.15).frame
        if (k := color.kick_frame(lit, frame)) is not None:
            lit = color.lit_after(lit, k[0])
        lit = color.lit_after(lit, frame[0])
        if not any(lit):
            dark.append(t.strftime("%H:%M:%S"))
        t += timedelta(seconds=15)
    assert not dark, dark[:3]
    assert sch.desired(sc.segment(at(19, 44)), CAL, moon=0.15).frame == entry  # at Red 1 % a minute before
    assert sch.desired(sc.segment(at(19, 45)), CAL, moon=0.15).frame == row  # then settled at the moonlight level
    assert lit[11]


def test_ramp_out_of_moonlight_lights_the_color_first():
    """2026-12-10: the straight blend from Moonlight Red into the sunrise kept the blue in the dead zone (dark tank,
    and the kick at 495 only flashed). Now: the color at 1 % within the first minute, then up from there."""
    sc = Schedule([Point(time(9), "Deep Ocean Blue", 5, fade=30), Point(time(19, 45), "Moonlight Red", 5)])
    assert sch.desired(sc.segment(at(8, 31)), CAL, moon=0.15).frame == color.named_color("Deep Ocean Blue", 1, CAL)
    lvl = 1 + 4 * (15 * 60 - 60) / (30 * 60 - 60)
    assert sch.desired(sc.segment(at(8, 45)), CAL, moon=0.15).frame == color.named_color("Deep Ocean Blue", lvl, CAL)
    assert sch.desired(sc.segment(at(9)), CAL, moon=0.15).frame == color.named_color("Deep Ocean Blue", 5, CAL)
    row = color.moonlight("red", 0.75, CAL)
    lit = color.lit_after(color.lit_after(None, color.kick_frame(None, row)[0]), row[0])
    t, dark = at(8, 30), []
    while t <= at(9):
        frame = sch.desired(sc.segment(t), CAL, moon=0.15).frame
        if (k := color.kick_frame(lit, frame)) is not None:
            lit = color.lit_after(lit, k[0])
        lit = color.lit_after(lit, frame[0])
        if not any(lit) and t > at(8, 31):
            dark.append(t.strftime("%H:%M:%S"))
        t += timedelta(seconds=5)
    assert not dark, dark[:3]
