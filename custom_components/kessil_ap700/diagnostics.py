"""Diagnostics download: lamp info, raw status, client counters. Contains no secrets."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.core import HomeAssistant

from .coordinator import AP700ConfigEntry


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: AP700ConfigEntry) -> dict[str, Any]:
    c = entry.runtime_data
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
