"""Diagnostics download: lamp info, raw status, client counters; or a schedule's points and lamp states.
Contains no secrets."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .schedule_runner import ScheduleRunner


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, Any]:
    c = entry.runtime_data
    if isinstance(c, ScheduleRunner):
        return {
            "options": dict(entry.options),
            "enabled": c.enabled,
            "status": c.status(),
            "attributes": c.attributes(),
            "moon": c.moon(),
            "lamps": {s: {"state": lamp.state, "offline": lamp.offline, "expect": lamp.expect and asdict(lamp.expect),
                          "strikes": lamp.watch.strikes, "catchup": lamp.catchup is not None, "busy": lamp.busy}
                      for s, lamp in c.lamps.items()},
        }
    d = c.data
    return {
        "entry": dict(entry.data),
        "lamp": asdict(c.info),
        "status_raw": d.raw.hex(" ") if d else None,
        "decoded": {"power": d.power, "mode": d.mode, "intensity": d.intensity,
                    "manual_intensity": d.manual_intensity} if d else None,
        "color": asdict(c.color),
        "calibration_patterns": len(c.calibration),
        "client": asdict(c.client.stats),
        "last_update_success": c.last_update_success,
    }
