"""Polls each lamp's 0x29 status, holds the lamp's client and calibration, and sends colors."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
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
        self._override_listeners: list[Callable[[str], None]] = []
        self._lit: list[bool] | None = None  # which LED channels are lit (None = unknown): for the moonlight kick
        self._override_seq = 0  # bumped on every HA command, so a schedule write in progress can step aside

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

    async def _set_frame(self, frame: colormodel.Frame) -> None:
        await self.client.set_channels(list(frame[0]), frame[1])
        self.shown = (list(frame[0]), frame[1])
        self._lit = colormodel.lit_after(self._lit, list(frame[0]))

    async def _show(self, frame: colormodel.Frame, seq: int | None = None, kick: bool = False) -> bool:
        """Send a frame. With `kick` (a moonlight frame that has to light), dark channels the frame would leave dark
        are kicked first. Never for steps partway through a fade: a channel passing through the LEDs' dead zone
        lights by itself once it's past it, and a kick there is only a flash (2026-12-11). With `seq`, returns
        False without sending if an HA command came in during the kick."""
        if kick and self.moon_kick and (k := colormodel.kick_frame(self._lit, frame)) is not None:
            await self._set_frame(k)
            await asyncio.sleep(colormodel.KICK_SECONDS)
        if seq is not None and seq != self._override_seq:
            return False
        await self._set_frame(frame)
        return True

    async def _power(self, on: bool) -> None:
        await self.client.set_power(on)
        self._lit = None  # the LEDs start dark after a power change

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
        return colormodel.blend_frames(start, target, n)

    def _run_frames(self, frames: list[colormodel.Frame], duration: float, power_off: bool = False,
                    kick_last: bool = False) -> None:
        """Send the frames evenly over `duration` in the background. A new command cancels it."""
        interval = duration / len(frames)

        async def run() -> None:
            loop = asyncio.get_running_loop()
            t0 = loop.time()
            try:
                for i, frame in enumerate(frames):
                    await asyncio.sleep(max(0.0, t0 + i * interval - loop.time()))
                    await self._show(frame, kick=kick_last and i == len(frames) - 1)  # moonlight's end: kick
                if power_off:
                    await self._power(False)
                    self.faded_off = True
            except AP700Error as err:
                _LOGGER.warning("%s: transition stopped, the lamp did not confirm a step: %s", self.info.serial, err)
            await self.async_refresh()

        self._transition = self.config_entry.async_create_background_task(
            self.hass, run(), f"{DOMAIN} transition {self.info.serial}"
        )

    # ------------------------------------------------------------------ who changed the lamp

    def async_add_override_listener(self, cb: Callable[[str], None]) -> Callable[[], None]:
        """`cb(reason)` runs when someone changes the lamp through HA (not the schedule). Returns a remover."""
        self._override_listeners.append(cb)
        return lambda: self._override_listeners.remove(cb) if cb in self._override_listeners else None

    def signal_override(self, reason: str) -> None:
        """Called by the entities BEFORE their first write, so a schedule tick can't land in between."""
        self._override_seq += 1
        for cb in list(self._override_listeners):
            cb(reason)

    # ------------------------------------------------------------------ the schedule's own writes

    async def async_show_frame(self, frame: colormodel.Frame, power: bool, color: AP700Color | None = None,
                               settle: bool = False) -> bool:
        """Show `frame` for the schedule: power on first if needed (with the moonlight kick), or power off.
        No override signal, and a running light transition is stopped. Returns False, leaving the rest unsent, as
        soon as an HA command has come in meanwhile: the user's change wins. With `settle` (the schedule has arrived
        at moonlight) the kick is sent whatever the lit tracking thinks, as the LEDs can't be read back.
        Raises AP700Error."""
        seq = self._override_seq
        if settle:
            self._lit = None

        def stale() -> bool:
            return seq != self._override_seq

        await self._cancel_transition()
        if stale():
            return False
        d = self.data
        if not power:
            if d is None or d.power:
                await self._power(False)
            if stale():
                return False
            self.faded_off = True  # a plain turn on brings back the last color
            self.shown = None
            if color is not None:
                self.color = color
            if d is None or d.power:
                await self.async_refresh()
            else:
                self.async_update_listeners()
            return True
        if d is None or not d.power:
            await self._power(True)
            if stale():
                return False
        if not await self._show(frame, seq, kick=settle):
            return False  # someone changed the lamp during the kick: leave their change alone
        if stale():
            return False
        self.faded_off = False
        if color is not None:
            self.color = color
        if d is not None and (not d.power or d.mode != MODE_MANUAL):
            await self.async_refresh()  # let HA see the lamp back in our color now
        else:
            self.async_update_listeners()
        return True

    def frame_now(self) -> colormodel.Frame | None:
        """What the lamp shows now if it's a manual color, else None (public for the schedule's catch-up fade)."""
        return self._current_frame()

    # ------------------------------------------------------------------ commands (all raise AP700Error)

    async def async_send_color(self, new: AP700Color, power_on: bool, transition: float = 0.0) -> None:
        """Show a manual color, powering the lamp on first if needed, optionally fading over `transition` s."""
        await self._cancel_transition()
        self.faded_off = False
        if new.is_moonlight:
            self._lit = None  # moonlight picked in HA: always kick, the LEDs' state can't be read back
        if power_on:
            # Power first: a color sent while the lamp is off is echoed but not kept (verified 2026-12-06).
            await self._power(True)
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
                self._run_frames(frames[1:], transition * (len(frames) - 1) / len(frames), kick_last=new.is_moonlight)
            await self.async_refresh()
            return

        frame = new.frame(self.calibration)
        await self._show(frame, kick=new.is_moonlight)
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
        await self._power(True)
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
        await self._power(False)
        await self.async_refresh()

    async def async_run_preset(self, code: int, power_on: bool) -> None:
        """Start one of the lamp's effects (Storm, ...). The last manual color is kept for when it stops."""
        await self._cancel_transition()
        if power_on:
            await self._power(True)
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
