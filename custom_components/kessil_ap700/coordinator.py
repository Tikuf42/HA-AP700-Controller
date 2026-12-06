"""Polls each lamp's 0x29 status, holds the lamp's client and calibration, and sends colors."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import DOMAIN, MODE_MANUAL, SCAN_INTERVAL
from .protocol import AP700Client, AP700Error, LampInfo, Status
from .protocol import color as colormodel

_LOGGER = logging.getLogger(__name__)


@dataclass
class AP700State:
    """Decoded status (docs/PROTOCOL.md, verified 2026-12-06)."""

    power: bool
    mode: int  # byte 1: 0x02 manual, 0x09 program, 0x0B.. effects
    intensity: int  # byte 3: intensity currently in use (percent)
    manual_intensity: int  # byte 5: intensity of the last manual 0x01 frame
    raw: bytes

    @classmethod
    def from_status(cls, st: Status) -> AP700State:
        r = st.raw
        return cls(power=st.power, mode=r[1], intensity=r[3], manual_intensity=r[5], raw=r)


@dataclass
class AP700Color:
    """The manual color HA last sent (the lamp can't report its channels). Restored after a restart."""

    hue: float = colormodel.NAMED_COLOR_HUE["Ocean Blue 3"]  # app wheel angle
    percent: int = 50  # app intensity slider, 1-100
    red: int = 0  # red override (channel 11), blue side only; 0 = off
    green: int = 0  # green override (channel 5), blue side only; 0 = off
    effect: str | None = None  # a named color, sent as its band's own patterns

    def frame(self, cal: colormodel.Calibration) -> tuple[list[int], int]:
        if self.effect:
            return colormodel.named_color(self.effect, self.percent, cal, self.red, self.green)
        return colormodel.ios_color(self.hue, self.percent, cal, self.red, self.green)

    @property
    def overrides_apply(self) -> bool:
        if self.effect:
            return self.effect in colormodel.BLUE_BANDS
        return colormodel.is_blue_side(self.hue)


type AP700ConfigEntry = ConfigEntry[AP700Coordinator]


class AP700Coordinator(DataUpdateCoordinator[AP700State]):
    """One per lamp."""

    config_entry: AP700ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: AP700ConfigEntry, client: AP700Client, info: LampInfo,
                 calibration: colormodel.Calibration) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {info.serial}",
            update_interval=SCAN_INTERVAL,
        )
        self.client = client
        self.info = info
        self.calibration = calibration
        self.color = AP700Color()

    async def _async_update_data(self) -> AP700State:
        try:
            return AP700State.from_status(await self.client.get_status())
        except AP700Error as err:
            raise UpdateFailed(f"Could not read status from {self.client.host}: {err}") from err

    async def async_send_color(self, new: AP700Color, power_on: bool) -> None:
        """Send a manual color (powering the lamp on first if needed), then remember it. Raises AP700Error."""
        channels, intensity = new.frame(self.calibration)
        _LOGGER.debug("%s: color %s -> channels %s, intensity %s", self.info.serial, new, channels, intensity)
        await self.client.set_channels(channels, intensity)
        if power_on:
            # Color first, then power: the lamp keeps a color sent while it's off and powers up straight into it,
            # with no flash of the previous color (verified on the lamps 2026-12-06). If it powers up into its
            # program instead, send the color again.
            await self.client.set_power(True)
            if (await self.client.get_status()).raw[1] != MODE_MANUAL:
                await self.client.set_channels(channels, intensity)
        self.color = new
        await self.async_refresh()  # read the status back now, so HA shows the lamp's own confirmation
