"""Light entity: power, color (HA hue = the app's wheel angle), brightness (the app's intensity slider), effects
and transitions."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import voluptuous as vol

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_EFFECT,
    ATTR_HS_COLOR,
    ATTR_TRANSITION,
    EFFECT_OFF,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_platform
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .const import MODE_MANUAL, MOONLIGHT_EFFECTS, PRESET_EFFECTS, PRESET_MODES, mode_name
from .coordinator import AP700ConfigEntry, AP700Coordinator
from .entity import AP700Entity
from .protocol import AP700Error
from .protocol import color as colormodel


async def async_setup_entry(
    hass: HomeAssistant, entry: AP700ConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities([AP700Light(entry.runtime_data)])
    # light.turn_on caps `transition` at 6553 s; schedules need fades of hours. Same targets, any duration up to 24 h.
    entity_platform.async_get_current_platform().async_register_entity_service(
        SERVICE_FADE,
        {
            vol.Required(ATTR_DURATION): vol.All(vol.Coerce(float), vol.Range(min=0, max=MAX_FADE)),
            vol.Optional(ATTR_EFFECT): cv.string,
            vol.Optional(ATTR_HUE): vol.All(vol.Coerce(float), vol.Range(min=0, max=360)),
            vol.Optional(ATTR_BRIGHTNESS_PCT): vol.All(vol.Coerce(float), vol.Range(min=0, max=100)),
            vol.Optional(ATTR_TURN_OFF, default=False): cv.boolean,
        },
        "async_fade",
    )


def moon_from_brightness(brightness: int) -> int:
    """HA brightness 1-255 -> moon level 0-100."""
    return min(100, max(0, round((int(brightness) - 1) * 100 / 254)))


def brightness_from_moon(level: int) -> int:
    return min(255, max(1, 1 + round(level * 254 / 100)))


SERVICE_FADE = "fade"
ATTR_DURATION = "duration"
ATTR_HUE = "hue"
ATTR_BRIGHTNESS_PCT = "brightness_pct"
ATTR_TURN_OFF = "turn_off"
MAX_FADE = 86400.0


class AP700Light(AP700Entity, LightEntity, RestoreEntity):
    _attr_name = None  # the device's main entity
    _attr_color_mode = ColorMode.HS
    _attr_supported_color_modes = {ColorMode.HS}
    _attr_supported_features = LightEntityFeature.EFFECT | LightEntityFeature.TRANSITION
    _attr_effect_list = [EFFECT_OFF, *MOONLIGHT_EFFECTS, *PRESET_EFFECTS, *colormodel.NAMED_COLORS]

    def __init__(self, coordinator: AP700Coordinator) -> None:
        super().__init__(coordinator, "light")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        # The lamp can't report its channels: restore the color HA last sent.
        if (last := await self.async_get_last_state()) is None:
            return
        c = self.coordinator.color
        a = last.attributes
        if (hue := a.get("wheel_angle")) is not None:
            c.hue = float(hue)
        if (pct := a.get("set_intensity")) is not None:
            c.percent = int(pct)
        if (moon := a.get("moon_level")) is not None:
            c.moon_level = int(moon)
        restorable = (*colormodel.NAMED_COLORS, *MOONLIGHT_EFFECTS)
        c.effect = a.get(ATTR_EFFECT) if a.get(ATTR_EFFECT) in restorable else None

    @property
    def _manual(self) -> bool:
        d = self.coordinator.data
        return bool(d and d.mode == MODE_MANUAL)

    @property
    def is_on(self) -> bool | None:
        return self.coordinator.data.power if self.coordinator.data else None

    @property
    def _moonlight(self) -> bool:
        return self._manual and self.coordinator.color.is_moonlight

    @property
    def brightness(self) -> int | None:
        d = self.coordinator.data
        if not d:
            return None
        if self._moonlight:  # the status byte is 0 in moonlight: report the moon level (1 = floor, 255 = full)
            return brightness_from_moon(self.coordinator.color.moon_level)
        return colormodel.brightness_from_percent(d.intensity)

    @property
    def hs_color(self) -> tuple[float, float] | None:
        # Only known while the lamp shows the manual color HA sent (not its program, an effect or moonlight).
        c = self.coordinator.color
        return (c.hue, 100.0) if self._manual and not c.is_moonlight else None

    @property
    def effect(self) -> str | None:
        d = self.coordinator.data
        if d and d.mode in PRESET_MODES:
            return PRESET_MODES[d.mode]
        return (self.coordinator.color.effect or EFFECT_OFF) if self._manual else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        d, c = self.coordinator.data, self.coordinator.color
        attrs: dict[str, Any] = {"wheel_angle": c.hue, "set_intensity": c.percent, "moon_level": c.moon_level}
        if d:
            attrs |= {"mode": mode_name(d.mode), "intensity": d.intensity}
        return attrs

    async def async_turn_on(self, **kwargs: Any) -> None:
        d = self.coordinator.data
        is_off = not (d and d.power)
        transition = float(kwargs.get(ATTR_TRANSITION) or 0)
        if not any(k in kwargs for k in (ATTR_HS_COLOR, ATTR_BRIGHTNESS, ATTR_EFFECT)):
            # Plain "turn on": power only, so the lamp resumes what it showed, as with the app's power button.
            if is_off:
                await self._call(self.coordinator.async_power_on(transition), "power on")
            return

        effect = kwargs.get(ATTR_EFFECT)
        if effect in PRESET_EFFECTS:
            await self._call(self.coordinator.async_run_preset(PRESET_EFFECTS[effect], power_on=is_off), effect)
            return
        if effect == EFFECT_OFF and d and d.mode in PRESET_MODES and len(kwargs) == 1:
            await self._call(self.coordinator.async_stop_preset(), "stopping the effect")
            return

        new = replace(self.coordinator.color)
        if effect == EFFECT_OFF:
            new.effect = None  # back to the wheel angle
        elif effect in MOONLIGHT_EFFECTS:
            new.effect = effect
        elif effect is not None:
            if effect not in colormodel.NAMED_COLORS:
                raise ServiceValidationError(f"Unknown effect {effect!r}")
            new.effect = effect
            new.hue = colormodel.NAMED_COLOR_HUE[effect]
        if ATTR_HS_COLOR in kwargs:
            new.hue = float(kwargs[ATTR_HS_COLOR][0]) % 360.0
            new.effect = None
        if ATTR_BRIGHTNESS in kwargs and new.is_moonlight:
            # In moonlight, brightness is the moon level: 1 = the app's moonlight (the LEDs' floor), 255 = full moon.
            new.moon_level = moon_from_brightness(kwargs[ATTR_BRIGHTNESS])
        elif ATTR_BRIGHTNESS in kwargs:
            new.percent = colormodel.percent_from_brightness(kwargs[ATTR_BRIGHTNESS])
        elif d and d.power and d.intensity and d.mode == MODE_MANUAL and not self.coordinator.color.is_moonlight:
            new.percent = d.intensity  # color change only: keep the brightness the lamp shows now
        await self._call(self.coordinator.async_send_color(new, power_on=is_off, transition=transition), "the color")

    async def async_fade(self, duration: float, turn_off: bool = False, effect: str | None = None,
                         hue: float | None = None, brightness_pct: float | None = None) -> None:
        """kessil_ap700.fade: like light.turn_on / turn_off with a transition, but for up to 24 hours."""
        if turn_off:
            await self.async_turn_off(**{ATTR_TRANSITION: duration})
            return
        if brightness_pct == 0:
            raise ServiceValidationError("Use turn_off: true to fade to off")
        kwargs: dict[str, Any] = {ATTR_TRANSITION: duration}
        if effect is not None:
            kwargs[ATTR_EFFECT] = effect
        if hue is not None:
            kwargs[ATTR_HS_COLOR] = (hue, 100.0)
        if brightness_pct is not None:
            kwargs[ATTR_BRIGHTNESS] = round(brightness_pct * 255 / 100)
        await self.async_turn_on(**kwargs)

    async def async_turn_off(self, **kwargs: Any) -> None:
        transition = float(kwargs.get(ATTR_TRANSITION) or 0)
        await self._call(self.coordinator.async_power_off(transition), "power off")

    async def _call(self, aw, what: str) -> None:
        # Someone changed the lamp through HA: a schedule steps aside (before the first write goes out).
        self.coordinator.signal_override("turned_off" if what == "power off" else "changed")
        try:
            await aw
        except AP700Error as err:
            raise HomeAssistantError(f"Kessil AP700 did not confirm {what}: {err}") from err
