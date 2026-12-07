"""Constants for the Kessil AP700 integration."""

from __future__ import annotations

from datetime import timedelta

DOMAIN = "kessil_ap700"
MANUFACTURER = "Kessil"
DEFAULT_PORT = 8899
SCAN_INTERVAL = timedelta(seconds=30)

# Status byte 1 ("mode"), all verified on the lamps 2026-12-06 (docs/PROTOCOL.md).
MODE_MANUAL = 0x02
MODE_PROGRAM = 0x09
MODE_NAMES: dict[int, str] = {
    0x02: "manual",
    0x09: "program",
    0x0B: "storm",
    0x0C: "rainbow",
    0x0D: "aurora",
    0x0E: "cloud",
}


def mode_name(mode: int) -> str:
    return MODE_NAMES.get(mode, f"unknown_0x{mode:02x}")


# Lamp effects started with cmd 0x18 <code> (codes from the app capture), and the status mode each one shows.
# "Program" (code 7) starts the lamp's own stored schedule, as the app does on Automatic.
PRESET_EFFECTS: dict[str, int] = {"Program": 7, "Storm": 30, "Rainbow": 31, "Aurora": 32, "Cloud": 33}
PRESET_MODES: dict[int, str] = {0x09: "Program", 0x0B: "Storm", 0x0C: "Rainbow", 0x0D: "Aurora", 0x0E: "Cloud"}
PRESET_STOP = 99

# The app's moonlight buttons: a fixed calibration row at intensity byte 0 (see protocol.color.ios_moonlight).
MOONLIGHT_EFFECTS: dict[str, str] = {"Moonlight Blue": "blue", "Moonlight Red": "red"}

# Lamp option: kick moonlight past the LEDs' relight point (docs/PROTOCOL.md). On by default.
CONF_MOON_KICK = "moon_kick"

# Fades: frames per second per lamp. The lamp confirmed every frame at up to 15/s when each frame waits for its echo
# (tools/rate_test.py, 2026-12-06); 8/s leaves room for status polls.
TRANSITION_RATE = 8.0
