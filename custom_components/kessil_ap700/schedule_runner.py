"""Runs a schedule entry: drives its lamps along the schedule and steps aside when someone else takes over.

The runner doesn't pre-compute long fades. Every step it works out what the lamps should show *now*
(protocol.schedule) and sends it if it changed: once a second while ramping, otherwise it sleeps until the next
change. So a restart or a lamp coming back after a power cut is just "evaluate now".

Per lamp:
  - running: the schedule drives it.
  - paused: someone changed it (in HA, or outside HA: the app, the lamp's button). Until the next scheduled change.
    Saved, so an HA restart neither undoes nor clears it.
  - waiting: the lamp isn't reachable or its entry isn't loaded. When it's back, the schedule re-applies.
Taking over again (Resume, switching the schedule on, the end of a pause, a lamp back) fades from what the lamp
shows to where the schedule is, over the catch-up time.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from functools import partial
from typing import Any

from homeassistant.config_entries import (
    SIGNAL_CONFIG_ENTRY_CHANGED,
    ConfigEntry,
    ConfigEntryChange,
    ConfigEntryState,
)
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import async_track_point_in_time
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    CONF_FOLLOW_MOON,
    CONF_LAMPS,
    CONF_MOON_FLOOR,
    CONF_POINTS,
    CONF_RESUME_FADE,
    DEFAULT_MOON_FLOOR,
    DEFAULT_POINTS,
    DEFAULT_RESUME_FADE,
    DOMAIN,
)
from .coordinator import AP700Coordinator
from .protocol import AP700Error
from .protocol import color as colormodel
from .protocol import schedule as sch

_LOGGER = logging.getLogger(__name__)

RAMP_TICK = 1.0  # seconds between steps while ramping or catching up
RETRY = 5.0  # after a write the lamp didn't confirm
WAIT_RETRY = 15.0  # while a lamp isn't loaded
MAX_SLEEP = 300.0  # look in at least this often, whatever happens

EVENT_TYPES = ["point_reached", "paused", "resumed", "lamp_recovered"]


@dataclass
class Lamp:
    serial: str
    paused: bool = False
    until: datetime | None = None
    reason: str | None = None
    coordinator: AP700Coordinator | None = None
    offline: bool = False
    expect: sch.Expect | None = None
    watch: sch.Watch = field(default_factory=sch.Watch)
    sent: tuple | None = None  # (channels, byte, power) last confirmed
    catchup: tuple[colormodel.Frame, datetime, float] | None = None
    busy: bool = False
    unsubs: list[Callable[[], None]] = field(default_factory=list)

    @property
    def state(self) -> str:
        if self.paused:
            return sch.PAUSED
        if self.coordinator is None or self.offline:
            return sch.WAITING
        return sch.RUNNING


class ScheduleRunner:
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        o = entry.options
        self.schedule = sch.Schedule([sch.Point.from_dict(d) for d in o.get(CONF_POINTS, DEFAULT_POINTS)])
        self.lamps: dict[str, Lamp] = {s: Lamp(s) for s in o.get(CONF_LAMPS, [])}
        self.follow_moon: bool = o.get(CONF_FOLLOW_MOON, True)
        self.moon_floor: float = o.get(CONF_MOON_FLOOR, DEFAULT_MOON_FLOOR) / 100.0
        self.resume_fade: float = float(o.get(CONF_RESUME_FADE, DEFAULT_RESUME_FADE))
        self.enabled = True
        self._store: Store[dict] = Store(hass, 1, f"{DOMAIN}.schedule.{entry.entry_id}")
        self._listeners: list[CALLBACK_TYPE] = []
        self._event_listeners: list[Callable[[str, dict], None]] = []
        self._timer: CALLBACK_TYPE | None = None
        self._last_prev_at: datetime | None = None
        self._stopped = False
        self._unsub_entries: CALLBACK_TYPE | None = None

    # ------------------------------------------------------------------ lifecycle

    async def async_start(self) -> None:
        saved = await self._store.async_load() or {}
        self.enabled = saved.get("enabled", True)
        now = dt_util.now()
        for serial, st in saved.get("lamps", {}).items():
            lamp = self.lamps.get(serial)
            if lamp is None or not st.get("paused"):
                continue
            until = dt_util.parse_datetime(st["until"]) if st.get("until") else None
            if until is None or until > now:
                lamp.paused, lamp.until, lamp.reason = True, until, st.get("reason")
        self._unsub_entries = async_dispatcher_connect(self.hass, SIGNAL_CONFIG_ENTRY_CHANGED, self._on_entry_changed)
        self._schedule_at(now + timedelta(seconds=1))

    async def async_stop(self) -> None:
        """Unload: stop, and write the state now (a reload's new runner reads it straight away)."""
        self._stopped = True
        if self._unsub_entries:
            self._unsub_entries()
            self._unsub_entries = None
        if self._timer:
            self._timer()
            self._timer = None
        for lamp in self.lamps.values():
            for u in lamp.unsubs:
                u()
            lamp.unsubs.clear()
        await self._store.async_save(self._data())

    @callback
    def _on_entry_changed(self, change: ConfigEntryChange, entry: ConfigEntry) -> None:
        """A lamp's entry loaded, unloaded, reloaded or went away: re-attach now, not at the next tick."""
        if entry.domain == DOMAIN and entry.unique_id in self.lamps:
            self._schedule_at(dt_util.now())

    async def async_remove(self) -> None:
        await self._store.async_remove()
        for serial in self.lamps:
            ir.async_delete_issue(self.hass, DOMAIN, self._issue_id(serial))

    # ------------------------------------------------------------------ for the entities

    @callback
    def async_add_listener(self, cb: CALLBACK_TYPE) -> CALLBACK_TYPE:
        self._listeners.append(cb)
        return lambda: self._listeners.remove(cb)

    @callback
    def async_add_event_listener(self, cb: Callable[[str, dict], None]) -> CALLBACK_TYPE:
        self._event_listeners.append(cb)
        return lambda: self._event_listeners.remove(cb)

    async def async_set_enabled(self, on: bool) -> None:
        if on == self.enabled:
            return
        self.enabled = on
        if on:  # take over again, smoothly, from whatever the lamps show
            for lamp in self.lamps.values():
                self._resume(lamp, fire=False)
        self._save()
        self._notify()
        self._schedule_at(dt_util.now())

    async def async_resume(self) -> None:
        """Resume now: every lamp fades back to where the schedule is."""
        for lamp in self.lamps.values():
            self._resume(lamp, fire=lamp.paused)
        self._save()
        self._notify()
        self._schedule_at(dt_util.now())

    def status(self) -> str:
        return sch.overall_status(self.enabled, [lamp.state for lamp in self.lamps.values()])

    def moon(self, now: datetime | None = None) -> float:
        return sch.moon_factor(now or dt_util.now(), self.moon_floor) if self.follow_moon else 1.0

    def lamp_name(self, serial: str) -> str:
        dev = dr.async_get(self.hass).async_get_device(identifiers={(DOMAIN, serial)})
        return (dev.name_by_user or dev.name) if dev else serial

    def attributes(self) -> dict[str, Any]:
        now = dt_util.now()
        seg = self.schedule.segment(now)
        target, level = sch.blend_label(seg, self.moon(now))
        paused = [lamp for lamp in self.lamps.values() if lamp.paused]
        until = min((lamp.until for lamp in paused if lamp.until), default=None)
        return {
            "current": sch.OFF if target == sch.OFF else f"{target} · {level:.0f} %",
            "next": sch.describe(seg.next, seg.next_at),
            "paused_until": until.isoformat() if until else None,
            "reason": next((lamp.reason for lamp in paused if lamp.reason), None),
            "lamps": {s: {"name": self.lamp_name(s), "state": lamp.state,
                          "until": lamp.until.isoformat() if lamp.until else None, "reason": lamp.reason}
                      for s, lamp in self.lamps.items()},
            "points": [sch.describe(p) for p in self.schedule.points],
        }

    def next_change(self) -> datetime:
        return self.schedule.next_change(dt_util.now())

    # ------------------------------------------------------------------ internals

    def _issue_id(self, serial: str) -> str:
        return f"missing_lamp_{self.entry.entry_id}_{serial}"

    def _who(self, lamp: Lamp) -> dict[str, str]:
        return {"lamp": self.lamp_name(lamp.serial), "serial": lamp.serial}

    def _attach(self, lamp: Lamp) -> None:
        """Find the lamp's coordinator (its entry may load after ours, or reload) and follow it."""
        entry = self.hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, lamp.serial)
        if entry is None or entry.disabled_by is not None:
            ir.async_create_issue(
                self.hass, DOMAIN, self._issue_id(lamp.serial), is_fixable=False,
                severity=ir.IssueSeverity.WARNING, translation_key="missing_lamp",
                translation_placeholders={"serial": lamp.serial, "schedule": self.entry.title},
            )
        else:
            ir.async_delete_issue(self.hass, DOMAIN, self._issue_id(lamp.serial))
        coord = entry.runtime_data if entry and entry.state is ConfigEntryState.LOADED else None
        if coord is lamp.coordinator:
            return
        for u in lamp.unsubs:
            u()
        lamp.unsubs.clear()
        lamp.coordinator, lamp.sent, lamp.expect, lamp.watch = coord, None, None, sch.Watch()
        if coord is None:
            return
        lamp.unsubs = [
            coord.async_add_listener(partial(self._on_poll, lamp)),
            coord.async_add_override_listener(partial(self._on_override, lamp)),
        ]
        lamp.offline = not coord.last_update_success
        self._start_catchup(lamp)

    def _start_catchup(self, lamp: Lamp) -> None:
        c = lamp.coordinator
        if c is None or self.resume_fade <= 0:
            lamp.catchup = None
            return
        # A lamp that is off comes straight back at the schedule's frame: a fade in from dark crawls every channel
        # through the LEDs' dead zone, so they pop on one by one (2026-12-11). Also None while the lamp's program
        # or an effect shows: snap instead.
        start = None if c.data is not None and not c.data.power else c.frame_now()
        lamp.catchup = (start, dt_util.now(), self.resume_fade) if start is not None else None

    def _resume(self, lamp: Lamp, fire: bool = True) -> None:
        was = lamp.paused
        lamp.paused, lamp.until, lamp.reason = False, None, None
        lamp.sent, lamp.expect, lamp.watch = None, None, sch.Watch()
        self._start_catchup(lamp)
        if fire and was:
            self._fire("resumed", self._who(lamp))

    def _pause(self, lamp: Lamp, reason: str) -> None:
        now = dt_util.now()
        lamp.paused, lamp.until, lamp.reason = True, self.schedule.next_change(now), reason
        lamp.catchup = None
        _LOGGER.info("%s: schedule paused for %s until %s (%s)", self.entry.title, lamp.serial, lamp.until, reason)
        self._fire("paused", {**self._who(lamp), "reason": reason, "until": lamp.until.isoformat()})
        self._save()
        self._notify()
        self._schedule_at(now)  # re-plan: the other lamps keep their steps, this one wakes at `until`

    @callback
    def _on_override(self, lamp: Lamp, reason: str) -> None:
        """Someone changed the lamp through HA (signalled before their first write)."""
        if self.enabled and not lamp.paused:
            self._pause(lamp, f"{reason}_in_ha")

    @callback
    def _on_poll(self, lamp: Lamp) -> None:
        """After every status poll of the lamp: unreachable, back, reverted, or changed outside HA?"""
        c = lamp.coordinator
        if c is None or self._stopped:
            return
        if not c.last_update_success:
            if not lamp.offline:
                lamp.offline = True
                self._notify()
            return
        if lamp.offline:  # back after being unreachable (a power cut): not an override, re-apply
            lamp.offline = False
            self._recovered(lamp)
            return
        if not self.enabled or lamp.paused or lamp.busy or c.data is None:
            return
        d = c.data
        verdict = sch.decide(d.power, d.mode, d.raw[3], lamp.expect, lamp.watch)
        if verdict == sch.OVERRIDE:
            self._pause(lamp, "changed_outside_ha")
        elif verdict == sch.REVERTED:  # the lamp fell back to its own program (reboot, power blip)
            self._recovered(lamp)

    def _recovered(self, lamp: Lamp) -> None:
        lamp.sent, lamp.expect, lamp.watch, lamp.catchup = None, None, sch.Watch(), None
        self._fire("lamp_recovered", self._who(lamp))
        if lamp.coordinator is not None:
            self.entry.async_create_background_task(
                self.hass, lamp.coordinator.async_sync_clock(), f"{DOMAIN} clock {lamp.serial}")
        self._notify()
        self._schedule_at(dt_util.now())

    def _color_hint(self, lamp: Lamp, seg: sch.Segment, moon: float):
        """The color the light entity should show (and a plain turn on bring back): the nearer point."""
        c = lamp.coordinator
        near, far = (seg.next, seg.prev) if seg.fraction >= 0.5 else (seg.prev, seg.next)
        p = far if near.is_off else near
        if p.is_off:
            return None
        target, level = sch.blend_label(seg, moon)
        if p.moon_kind:
            moon_effect = p.target
            return replace(c.color, effect=moon_effect, moon_level=round(p.level * moon), red=0, green=0)
        pct = max(1, round(level)) if target == p.target else p.level
        return replace(c.color, effect=p.target, hue=colormodel.NAMED_COLOR_HUE[p.target], percent=pct,
                       red=0, green=0)  # the schedule's frames carry no red/green override

    async def _async_tick(self, _now: datetime | None = None) -> None:
        self._timer = None
        if self._stopped:
            return
        now = dt_util.now()
        seg = self.schedule.segment(now)
        if self._last_prev_at is not None and seg.prev_at != self._last_prev_at:
            self._fire("point_reached", {"point": sch.describe(seg.prev, seg.prev_at)})
        self._last_prev_at = seg.prev_at
        moon = self.moon(now)
        changed = False
        for lamp in self.lamps.values():
            self._attach(lamp)
            if lamp.paused and lamp.until and now >= lamp.until:
                self._resume(lamp)
                changed = True
            c = lamp.coordinator
            if not self.enabled or lamp.paused or c is None or lamp.offline or lamp.busy:
                continue
            want = sch.desired(seg, c.calibration, moon)
            frame, power = want.frame, want.power
            if lamp.catchup is not None and (want.power or (c.data is not None and c.data.power)):
                start, t0, dur = lamp.catchup
                f = (now - t0).total_seconds() / dur
                if f >= 1.0:
                    lamp.catchup = None
                else:
                    frame, power = sch.mix(start, want.frame, f), True
            else:
                lamp.catchup = None
            # Arrived at moonlight (not mid-ramp or catch-up): kick once regardless, so a channel that went dark
            # during the ramp still lights. `settle` is part of the key, so arriving sends once even when the
            # ramp's last frame already equals the moonlight frame.
            settle = power and lamp.catchup is None and not seg.ramping and bool(
                (seg.next if seg.fraction >= 1.0 else seg.prev).moon_kind)
            key = (tuple(frame[0]), frame[1], power, settle)
            if key == lamp.sent:
                continue
            lamp.busy = True
            self.entry.async_create_background_task(
                self.hass, self._send(lamp, frame, power, key, self._color_hint(lamp, seg, moon), settle),
                f"{DOMAIN} schedule {lamp.serial}")
        if changed:
            self._save()
        self._notify()
        self._schedule_next(now, seg)

    async def _send(self, lamp: Lamp, frame: colormodel.Frame, power: bool, key: tuple, hint,
                    settle: bool = False) -> None:
        c = lamp.coordinator
        try:
            # Expect the new frame before it goes out, so a poll during the write matches the old or the new one.
            lamp.watch.previous = lamp.expect
            lamp.expect = sch.Expect(power, frame[1] if power else 0)
            if await c.async_show_frame(frame, power, hint, settle):
                lamp.sent = key
        except AP700Error as err:
            _LOGGER.debug("%s: schedule step not confirmed by %s: %s", self.entry.title, lamp.serial, err)
            lamp.sent = None
        finally:
            lamp.busy = False
            if not self._stopped:  # plan the next step from here: 1 s on in a ramp, RETRY after a failure
                now = dt_util.now()
                self._schedule_next(now, self.schedule.segment(now))

    def _schedule_next(self, now: datetime, seg: sch.Segment) -> None:
        when = self.schedule.next_change(now)
        soon: float | None = None
        if self.enabled:
            for lamp in self.lamps.values():
                if lamp.paused:
                    if lamp.until:
                        when = min(when, lamp.until)
                    continue
                if lamp.busy:
                    continue  # its send plans the next step when it finishes
                if lamp.coordinator is None or lamp.offline:
                    soon = min(soon or WAIT_RETRY, WAIT_RETRY)
                elif lamp.sent is None:  # the last step failed (a tick sends to every lamp that needs it)
                    soon = min(soon or RETRY, RETRY)
                elif seg.ramping or lamp.catchup is not None:
                    soon = RAMP_TICK
        when = min(when, now + timedelta(seconds=soon if soon is not None else MAX_SLEEP))
        self._schedule_at(when)

    def _schedule_at(self, when: datetime) -> None:
        if self._stopped:
            return
        if self._timer:
            self._timer()
        self._timer = async_track_point_in_time(self.hass, self._async_tick, max(when, dt_util.now()))

    def _data(self) -> dict:
        return {"enabled": self.enabled,
                "lamps": {s: {"paused": lamp.paused, "until": lamp.until.isoformat() if lamp.until else None,
                              "reason": lamp.reason} for s, lamp in self.lamps.items()}}

    def _save(self) -> None:
        self._store.async_delay_save(self._data, 1)

    def _notify(self) -> None:
        for cb in list(self._listeners):
            cb()

    def _fire(self, event_type: str, data: dict) -> None:
        for cb in list(self._event_listeners):
            cb(event_type, data)
