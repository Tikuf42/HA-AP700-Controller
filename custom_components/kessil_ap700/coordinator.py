"""Polls each lamp's 0x29 status, holds the lamp's client and calibration, and sends colors."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
from datetime import datetime
from dataclasses import dataclass, field, replace

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import CONF_MOON_KICK, DOMAIN, MODE_MANUAL, MODE_PROGRAM, TRANSITION_RATE, MOONLIGHT_EFFECTS, PRESET_MODES, PRESET_STOP, SCAN_INTERVAL
from .protocol import AP700Client, AP700Error, LampInfo, Status
from .protocol import color as colormodel

_LOGGER = logging.getLogger(__name__)


@dataclass
class AP700State:
    """Decoded status (docs/PROTOCOL.md, verified 2026-12-06)."""

    power: bool
    mode: int  # byte 1: 0x02 manual, 0x09 program, 0x0B.. effects
    intensity: int  # intensity currently in use, percent (from byte 3)
    manual_intensity: int  # byte 5: intensity of the last manual 0x01 frame (percent)
    raw: bytes

    @classmethod
    def from_status(cls, st: Status) -> AP700State:
        r = st.raw
        # Byte 3 is a percent for manual colors, but 0-255 while the lamp's program runs: program points store
        # their level as percent * 2.55 (captured 2026-12-06: 30 % is stored as 77, 5 % as 13, 1 % as 3).
        level = round(r[3] * 100 / 255) if r[1] == MODE_PROGRAM else r[3]
        return cls(power=st.power, mode=r[1], intensity=level, manual_intensity=r[5], raw=r)


@dataclass
class AP700Color:
    """The manual color HA last sent (the lamp can't report its channels). Restored after a restart."""

    hue: float = colormodel.NAMED_COLOR_HUE["Ocean Blue 3"]  # app wheel angle
    percent: int = 50  # app intensity slider, 1-100
    red: int = 0  # red override (channel 11), blue side only; 0 = off
    green: int = 0  # green override (channel 5), blue side only; 0 = off
    effect: str | None = None  # a named color or a moonlight button; None = the wheel angle
    moon_level: int = 0  # moonlight 0-100: 0 = the app's moonlight (the LEDs' floor), 100 = full moon

    def frame(self, cal: colormodel.Calibration) -> tuple[list[int], int]:
        if self.effect in MOONLIGHT_EFFECTS:
            return colormodel.moonlight(MOONLIGHT_EFFECTS[self.effect], self.moon_level, cal)
        if self.effect:
            return colormodel.named_color(self.effect, self.percent, cal, self.red, self.green)
        return colormodel.ios_color(self.hue, self.percent, cal, self.red, self.green)

    @property
    def overrides_apply(self) -> bool:
        if self.effect:
            return self.effect in colormodel.BLUE_BANDS
        return colormodel.is_blue_side(self.hue)

    @property
    def is_moonlight(self) -> bool:
        return self.effect in MOONLIGHT_EFFECTS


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
        self.shown: colormodel.Frame | None = None  # the last color frame the lamp confirmed
        self.faded_off = False  # HA faded the lamp to dark before powering it off
        self._transition: asyncio.Task | None = None

    async def _async_update_data(self) -> AP700State:
        try:
            state = AP700State.from_status(await self.client.get_status())
        except AP700Error as err:
            raise UpdateFailed(f"Could not read status from {self.client.host}: {err}") from err
        if state.mode != MODE_MANUAL:
            self.shown = None  # the program or an effect is showing, not our frame
        return state

    # ------------------------------------------------------------------ helpers

    async def _cancel_transition(self) -> None:
        task, self._transition = self._transition, None
        if task and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    @property
    def moon_kick(self) -> bool:
        """Kick channels past the LEDs' relight point before a low moonlight level (lamp option, on by default)."""
        return self.config_entry.options.get(CONF_MOON_KICK, True)

    def _kick(self, prev: list[int] | None, target: colormodel.Frame) -> colormodel.Frame | None:
        return colormodel.kick_frame(prev, target) if self.moon_kick else None

    async def _set_frame(self, frame: colormodel.Frame) -> None:
        await self.client.set_channels(list(frame[0]), frame[1])
        self.shown = (list(frame[0]), frame[1])

    def _current_frame(self) -> colormodel.Frame | None:
        """What the lamp shows now, if it shows a manual color: the last frame sent, or (after a restart) the
        remembered color at the intensity the lamp reports."""
        d = self.data
        if not (d and d.power and d.mode == MODE_MANUAL):
            return None
        if self.shown is not None:
            return self.shown
        return replace(self.color, percent=d.intensity).frame(self.calibration)

    def _fade_frames(self, start: colormodel.Frame, start_percent: float | None, new: AP700Color,
                     duration: float) -> list[colormodel.Frame]:
        """Frames for a fade. A brightness-only fade follows the app's model at every step (each step is a color
        the app could show); anything else blends the channels linearly."""
        target = new.frame(self.calibration)
        n = colormodel.transition_steps(start, target, duration, TRANSITION_RATE)
        if start_percent is not None and not new.is_moonlight:
            return [replace(new, percent=start_percent + (new.percent - start_percent) * i / n).frame(self.calibration)
                    for i in range(1, n + 1)]
        if (kick := self._kick(start[0], target)) is not None:
            # A channel rising to a level below its relight point would stay dark: fade up past it, then settle.
            hold = max(1, math.ceil(colormodel.KICK_SECONDS * n / duration)) if duration > 0 else 1
            return (colormodel.blend_frames(start, kick, max(1, n - hold)) + [kick] * hold
                    + [(list(target[0]), target[1])])
        return colormodel.blend_frames(start, target, n)

    def _run_frames(self, frames: list[colormodel.Frame], duration: float, power_off: bool = False) -> None:
        """Send the frames evenly over `duration` in the background. A new command cancels it."""
        interval = duration / len(frames)

        async def run() -> None:
            loop = asyncio.get_running_loop()
            t0 = loop.time()
            try:
                for i, frame in enumerate(frames):
                    await asyncio.sleep(max(0.0, t0 + i * interval - loop.time()))
                    await self._set_frame(frame)
                if power_off:
                    await self.client.set_power(False)
                    self.faded_off = True
            except AP700Error as err:
                _LOGGER.warning("%s: transition stopped, the lamp did not confirm a step: %s", self.info.serial, err)
            await self.async_refresh()

        self._transition = self.config_entry.async_create_background_task(
            self.hass, run(), f"{DOMAIN} transition {self.info.serial}"
        )

    # ------------------------------------------------------------------ commands (all raise AP700Error)

    async def async_send_color(self, new: AP700Color, power_on: bool, transition: float = 0.0) -> None:
        """Show a manual color, powering the lamp on first if needed, optionally fading over `transition` s."""
        await self._cancel_transition()
        self.faded_off = False
        if power_on:
            # Power first: a color sent while the lamp is off is echoed but not kept (verified 2026-12-06).
            await self.client.set_power(True)
            start, start_percent = (list(colormodel.ALL_ONES), 0), 0.0
        else:
            start = self._current_frame()
            same_color = replace(self.color, percent=new.percent) == new
            start_percent = float(self.data.intensity) if (start and same_color and self.data) else None
            if start_percent is not None and self.color.is_moonlight:
                start_percent = None
        _LOGGER.debug("%s: color %s, transition %s s", self.info.serial, new, transition)

        if transition > 0 and start is not None:
            frames = self._fade_frames(start, start_percent, new, transition)
            self.color = new
            await self._set_frame(frames[0])
            if len(frames) > 1:
                self._run_frames(frames[1:], transition * (len(frames) - 1) / len(frames))
            await self.async_refresh()
            return

        frame = new.frame(self.calibration)
        if (kick := self._kick(None if start is None else start[0], frame)) is not None:
            await self._set_frame(kick)
            await asyncio.sleep(colormodel.KICK_SECONDS)
        await self._set_frame(frame)
        if self.data and self.data.mode in PRESET_MODES and not power_on:
            # An effect was running. If the color didn't end it, stop the effect and send the color again.
            if (await self.client.get_status()).raw[1] != MODE_MANUAL:
                await self.client.run_preset(PRESET_STOP)
                await self._set_frame(frame)
        self.color = new
        await self.async_refresh()  # read the status back now, so HA shows the lamp's own confirmation

    async def async_power_on(self, transition: float = 0.0) -> None:
        """Plain turn on. After a fade-out the lamp would come back dark, so bring back the color instead."""
        if self.faded_off or (self.color.is_moonlight and self.data and self.data.mode == MODE_MANUAL):
            # After a fade-out the lamp would come back dark; moonlight after power-on needs its kick.
            await self.async_send_color(self.color, power_on=True, transition=transition)
            return
        await self._cancel_transition()
        await self.client.set_power(True)
        await self.async_refresh()

    async def async_power_off(self, transition: float = 0.0) -> None:
        await self._cancel_transition()
        start = self._current_frame()
        if transition > 0 and start is not None:
            if self.color.is_moonlight:  # moonlight has no brightness of its own: blend to dark
                dark: colormodel.Frame = (list(colormodel.ALL_ONES), 0)
                n = colormodel.transition_steps(start, dark, transition, TRANSITION_RATE)
                frames = colormodel.blend_frames(start, dark, n)
            else:
                frames = self._fade_frames(start, float(self.data.intensity), replace(self.color, percent=0), transition)
            self._run_frames(frames, transition, power_off=True)
            return
        await self.client.set_power(False)
        await self.async_refresh()

    async def async_run_preset(self, code: int, power_on: bool) -> None:
        """Start one of the lamp's effects (Storm, ...). The last manual color is kept for when it stops."""
        await self._cancel_transition()
        if power_on:
            await self.client.set_power(True)
        await self.client.run_preset(code)
        await self.async_refresh()

    async def async_stop_preset(self) -> None:
        """Stop an effect and go back to the last manual color."""
        await self._cancel_transition()
        await self.client.run_preset(PRESET_STOP)
        await self.async_send_color(self.color, power_on=False)

    async def async_sync_clock(self, _now: datetime | None = None) -> None:
        """Set the lamp's clock to HA's local time (the lamp's own program runs on it). Logs instead of raising."""
        try:
            await self.client.set_clock(dt_util.now().replace(tzinfo=None))
        except AP700Error as err:
            _LOGGER.warning("%s: could not set the lamp's clock: %s", self.info.serial, err)
        else:
            _LOGGER.debug("%s: clock set", self.info.serial)

    async def async_shutdown(self) -> None:
        await self._cancel_transition()
        await super().async_shutdown()
