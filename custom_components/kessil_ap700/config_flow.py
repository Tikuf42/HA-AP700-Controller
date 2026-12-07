"""Config flow: add a lamp by IP (the lamp's serial is the unique ID), or add a light schedule for some lamps.

Options: a lamp has its moonlight kick; a schedule has its points (a list editor, then a preview of the day),
its lamps, and moon / resume settings.
"""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import SOURCE_IGNORE, ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PORT
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    ObjectSelector,
    ObjectSelectorConfig,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)
from homeassistant.util import dt as dt_util

from .const import (
    CONF_FOLLOW_MOON,
    CONF_KIND,
    CONF_LAMPS,
    CONF_MOON_FLOOR,
    CONF_MOON_KICK,
    CONF_POINTS,
    CONF_RESUME_FADE,
    DEFAULT_MOON_FLOOR,
    DEFAULT_POINTS,
    DEFAULT_PORT,
    DEFAULT_RESUME_FADE,
    DOMAIN,
    KIND_SCHEDULE,
)
from .protocol import AP700Client, AP700Error, ClientOptions, LampInfo
from .protocol import schedule as sch

_LOGGER = logging.getLogger(__name__)

SCHEMA = vol.Schema({vol.Required(CONF_HOST): str, vol.Optional(CONF_PORT, default=DEFAULT_PORT): int})

POINTS_SELECTOR = ObjectSelector(
    ObjectSelectorConfig(
        multiple=True,
        label_field="at",
        description_field="target",
        translation_key="schedule_point",
        fields={
            "at": {"required": True, "selector": {"time": {}}},
            "target": {"required": True, "selector": {"select": {"options": list(sch.TARGETS), "mode": "dropdown"}}},
            "level": {"required": True, "selector": {"number": {"min": 0, "max": 100, "step": 1, "mode": "slider",
                                                                "unit_of_measurement": "%"}}},
            "fade": {"required": False, "selector": {"number": {"min": 0, "max": 1440, "step": 1, "mode": "box",
                                                                "unit_of_measurement": "min"}}},
        },
    )
)


async def _probe(host: str, port: int) -> LampInfo:
    return await AP700Client(host, ClientOptions(port=port)).get_info()


def _is_schedule(entry: ConfigEntry) -> bool:
    return entry.data.get(CONF_KIND) == KIND_SCHEDULE


def _lamp_options(hass: HomeAssistant, exclude_entry_id: str | None = None) -> list[SelectOptionDict]:
    """Lamps that can follow a schedule: every lamp not already in another schedule."""
    taken = {s for e in hass.config_entries.async_entries(DOMAIN)
             if _is_schedule(e) and e.entry_id != exclude_entry_id for s in e.options.get(CONF_LAMPS, [])}
    return [SelectOptionDict(value=e.unique_id, label=e.title) for e in hass.config_entries.async_entries(DOMAIN)
            if not _is_schedule(e) and e.source != SOURCE_IGNORE and e.unique_id and e.unique_id not in taken]


def _lamps_schema(hass: HomeAssistant, exclude_entry_id: str | None = None) -> vol.Schema:
    return vol.Schema({vol.Required(CONF_LAMPS): SelectSelector(SelectSelectorConfig(
        options=_lamp_options(hass, exclude_entry_id), multiple=True, mode=SelectSelectorMode.LIST))})


def _parse_points(raw: list[dict]) -> list[sch.Point]:
    """Points from the list editor. Raises ScheduleError."""
    try:
        points = [sch.Point.from_dict(d) for d in raw]
    except (KeyError, TypeError, ValueError) as err:
        raise sch.ScheduleError(f"A point is incomplete ({err})") from err
    return sch.validate(points)


def _preview(points: list[sch.Point], follow_moon: bool, floor_pct: float) -> str:
    """A markdown table of the day, and tonight's moon, for the confirm step."""
    rows = ["| Time | Target | Level | Getting there |", "|---|---|---|---|"]
    for i, p in enumerate(points):
        prev = points[i - 1]
        how = ("snap" if p.fade == 0 else f"hold, then {p.fade} min ramp" if p.fade
               else f"ramp from {prev.at:%H:%M}")
        level = "" if p.is_off else f"{p.level} %" + (" of full moon" if p.moon_kind else "")
        rows.append(f"| {p.at:%H:%M} | {p.target} | {level} | {how} |")
    now = dt_util.now()
    night = sch.night_reference(now)
    if follow_moon:
        moon = (f"Tonight: {sch.moon_phase(night).replace('_', ' ')}, moonlight at "
                f"{sch.moon_factor(now, floor_pct / 100) * 100:.0f} % of full moon.")
    else:
        moon = "Moonlight doesn't follow the moon: each moonlight point shows at its own level."
    return "\n".join(rows) + "\n\n" + moon


class AP700ConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return ScheduleOptionsFlow() if _is_schedule(config_entry) else AP700LampOptionsFlow()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="user", menu_options=["lamp", "schedule"])

    async def async_step_lamp(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            host, port = user_input[CONF_HOST].strip(), user_input[CONF_PORT]
            try:
                info = await _probe(host, port)
            except AP700Error:
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("Unexpected error probing %s", host)
                errors["base"] = "unknown"
            else:
                if not info.model.upper().startswith("AP700"):
                    errors["base"] = "not_ap700"
                else:
                    await self.async_set_unique_id(info.serial)
                    self._abort_if_unique_id_configured(updates={CONF_HOST: host, CONF_PORT: port})
                    return self.async_create_entry(
                        title=f"Kessil AP700 {info.serial}", data={CONF_HOST: host, CONF_PORT: port}
                    )
        return self.async_show_form(
            step_id="lamp", data_schema=self.add_suggested_values_to_schema(SCHEMA, user_input), errors=errors
        )

    async def async_step_schedule(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """A schedule: a name and its lamps. It starts with a typical reef day; edit it under Configure."""
        if not _lamp_options(self.hass):
            return self.async_abort(reason="no_lamps")
        errors: dict[str, str] = {}
        if user_input is not None:
            if not user_input.get(CONF_LAMPS):
                errors[CONF_LAMPS] = "no_lamp_selected"
            else:
                return self.async_create_entry(
                    title=user_input[CONF_NAME].strip() or "Reef schedule",
                    data={CONF_KIND: KIND_SCHEDULE},
                    options={CONF_LAMPS: user_input[CONF_LAMPS], CONF_POINTS: DEFAULT_POINTS,
                             CONF_FOLLOW_MOON: True, CONF_MOON_FLOOR: DEFAULT_MOON_FLOOR,
                             CONF_RESUME_FADE: DEFAULT_RESUME_FADE},
                )
        schema = vol.Schema({vol.Required(CONF_NAME, default="Reef schedule"): TextSelector()}).extend(
            _lamps_schema(self.hass).schema)
        return self.async_show_form(step_id="schedule", data_schema=schema, errors=errors)

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Change a lamp's IP. The new address must answer with the same serial."""
        entry = self._get_reconfigure_entry()
        if _is_schedule(entry):
            return self.async_abort(reason="use_configure")
        errors: dict[str, str] = {}
        if user_input is not None:
            host, port = user_input[CONF_HOST].strip(), user_input[CONF_PORT]
            try:
                info = await _probe(host, port)
            except AP700Error:
                errors["base"] = "cannot_connect"
            else:
                await self.async_set_unique_id(info.serial)
                self._abort_if_unique_id_mismatch(reason="wrong_lamp")
                return self.async_update_reload_and_abort(entry, data_updates={CONF_HOST: host, CONF_PORT: port})
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(SCHEMA, user_input or entry.data),
            errors=errors,
        )


class AP700LampOptionsFlow(OptionsFlow):
    """Lamp options: the moonlight kick (docs/PROTOCOL.md: a dark LED doesn't relight at the moonlight floor)."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self.async_step_lamp()

    async def async_step_lamp(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        schema = vol.Schema({vol.Required(CONF_MOON_KICK, default=True): bool})
        return self.async_show_form(
            step_id="lamp", data_schema=self.add_suggested_values_to_schema(schema, self.config_entry.options)
        )


class ScheduleOptionsFlow(OptionsFlow):
    """Configure a schedule: points (list editor + preview), lamps, moon and resume settings."""

    def __init__(self) -> None:
        self._points: list[sch.Point] | None = None

    def _save(self, **changes: Any) -> ConfigFlowResult:
        return self.async_create_entry(data={**self.config_entry.options, **changes})

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="init", menu_options=["points", "lamps", "settings"])

    async def async_step_points(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        problem = ""
        if user_input is not None:
            try:
                self._points = _parse_points(user_input.get(CONF_POINTS) or [])
            except sch.ScheduleError as err:
                errors["base"] = "invalid_schedule"
                problem = str(err)
            else:
                return await self.async_step_preview()
        if user_input is not None:
            current = user_input.get(CONF_POINTS) or []
        else:
            current = []
            for d in self.config_entry.options.get(CONF_POINTS, DEFAULT_POINTS):
                item = {"at": d["at"] if len(d["at"]) > 5 else f"{d['at']}:00",  # the time selector's HH:MM:SS
                        "target": d["target"], "level": d["level"]}
                if d.get("fade") is not None:  # an empty optional field is left out, as the editor does
                    item["fade"] = d["fade"]
                current.append(item)
        schema = vol.Schema({vol.Required(CONF_POINTS, default=current): POINTS_SELECTOR})
        return self.async_show_form(step_id="points", data_schema=schema, errors=errors,
                                    description_placeholders={"problem": problem})

    async def async_step_preview(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        assert self._points is not None
        if user_input is not None:
            return self._save(**{CONF_POINTS: [p.as_dict() for p in self._points]})
        o = self.config_entry.options
        table = _preview(self._points, o.get(CONF_FOLLOW_MOON, True), o.get(CONF_MOON_FLOOR, DEFAULT_MOON_FLOOR))
        return self.async_show_form(step_id="preview", data_schema=vol.Schema({}),
                                    description_placeholders={"preview": table})

    async def async_step_lamps(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if not user_input.get(CONF_LAMPS):
                errors[CONF_LAMPS] = "no_lamp_selected"
            else:
                return self._save(**{CONF_LAMPS: user_input[CONF_LAMPS]})
        schema = self.add_suggested_values_to_schema(
            _lamps_schema(self.hass, self.config_entry.entry_id), self.config_entry.options)
        return self.async_show_form(step_id="lamps", data_schema=schema, errors=errors)

    async def async_step_settings(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self._save(**{CONF_FOLLOW_MOON: user_input[CONF_FOLLOW_MOON],
                                 CONF_MOON_FLOOR: int(user_input[CONF_MOON_FLOOR]),
                                 CONF_RESUME_FADE: int(user_input[CONF_RESUME_FADE])})
        o = self.config_entry.options
        schema = vol.Schema({
            vol.Required(CONF_FOLLOW_MOON, default=o.get(CONF_FOLLOW_MOON, True)): BooleanSelector(),
            vol.Required(CONF_MOON_FLOOR, default=o.get(CONF_MOON_FLOOR, DEFAULT_MOON_FLOOR)): NumberSelector(
                NumberSelectorConfig(min=0, max=100, step=1, unit_of_measurement="%",
                                     mode=NumberSelectorMode.SLIDER)),
            vol.Required(CONF_RESUME_FADE, default=o.get(CONF_RESUME_FADE, DEFAULT_RESUME_FADE)): NumberSelector(
                NumberSelectorConfig(min=0, max=600, step=5, unit_of_measurement="s", mode=NumberSelectorMode.BOX)),
        })
        return self.async_show_form(step_id="settings", data_schema=schema)
