"""Polls each lamp's 0x29 status and holds the lamp's client."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import DOMAIN, SCAN_INTERVAL
from .protocol import AP700Client, AP700Error, LampInfo, Status

_LOGGER = logging.getLogger(__name__)


@dataclass
class AP700State:
    """Decoded status (docs/PROTOCOL.md, verified 2026-12-06)."""

    power: bool
    mode: int  # byte 1: 0x02 manual, 0x09 program, 0x0B.. effects
    intensity: int  # byte 3: intensity currently in use (percent on iOS-style frames)
    manual_intensity: int  # byte 5: intensity of the last manual 0x01 frame
    raw: bytes

    @classmethod
    def from_status(cls, st: Status) -> AP700State:
        r = st.raw
        return cls(power=st.power, mode=r[1], intensity=r[3], manual_intensity=r[5], raw=r)


type AP700ConfigEntry = ConfigEntry[AP700Coordinator]


class AP700Coordinator(DataUpdateCoordinator[AP700State]):
    """One per lamp."""

    config_entry: AP700ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: AP700ConfigEntry, client: AP700Client, info: LampInfo) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {info.serial}",
            update_interval=SCAN_INTERVAL,
        )
        self.client = client
        self.info = info

    async def _async_update_data(self) -> AP700State:
        try:
            return AP700State.from_status(await self.client.get_status())
        except AP700Error as err:
            raise UpdateFailed(f"Could not read status from {self.client.host}: {err}") from err
