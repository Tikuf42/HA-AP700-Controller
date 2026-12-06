"""Constants for the Kessil AP700 integration."""

from __future__ import annotations

from datetime import timedelta

DOMAIN = "kessil_ap700"
MANUFACTURER = "Kessil"
DEFAULT_PORT = 8899
SCAN_INTERVAL = timedelta(seconds=30)

# Status byte 1 ("mode"), verified on the lamps 2026-12-06 (docs/PROTOCOL.md).
MODE_MANUAL = 0x02
MODE_PROGRAM = 0x09
MODE_NAMES: dict[int, str] = {
    0x02: "manual",
    0x09: "program",
    0x0B: "storm",
    # Probably 0x0C rainbow, 0x0D aurora, 0x0E cloud (same order as preset codes 31-33). Not yet verified.
    0x0C: "rainbow",
    0x0D: "aurora",
    0x0E: "cloud",
}


def mode_name(mode: int) -> str:
    return MODE_NAMES.get(mode, f"unknown_0x{mode:02x}")
