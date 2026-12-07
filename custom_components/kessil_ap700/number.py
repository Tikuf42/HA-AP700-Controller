"""Red and green overrides (the app's R/G sliders, +0 to +100): replace channel 11 / 5 on the blue side of the wheel.

The app's +N sends the raw channel value N % of 4095 (checked by eye on the lamps at +50 and +100, 2026-12-06).
"""

from __future__ import annotations

from dataclasses import replace

from homeassistant.components.number import NumberMode, RestoreNumber
from homeassistant.const import PERCENTAGE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import MODE_MANUAL
from .coordinator import AP700ConfigEntry, AP700Coordinator
from .entity import AP700Entity
from .protocol import AP700Error

CHANNEL_MAX = 4095


def raw_from_percent(pct: float) -> int:
    return round(min(max(pct, 0.0), 100.0) * CHANNEL_MAX / 100)


def percent_from_raw(raw: int) -> float:
    return round(raw * 100 / CHANNEL_MAX, 1)


async def async_setup_entry(
    hass: HomeAssistant, entry: AP700ConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    c = entry.runtime_data
    async_add_entities([AP700Override(c, "red"), AP700Override(c, "green")])


class AP700Override(AP700Entity, RestoreNumber):
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_mode = NumberMode.SLIDER

    def __init__(self, coordinator: AP700Coordinator, which: str) -> None:
        super().__init__(coordinator, f"{which}_override")
        self._which = which
        self._attr_translation_key = f"{which}_override"

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last := await self.async_get_last_number_data()) and last.native_value is not None:
            v = last.native_value
            # v0.2.0 stored raw channel values (0-4095); from v0.2.1 the entity is in app percent.
            raw = int(v) if last.native_unit_of_measurement != PERCENTAGE else raw_from_percent(v)
            setattr(self.coordinator.color, self._which, raw)

    @property
    def native_value(self) -> float:
        return percent_from_raw(getattr(self.coordinator.color, self._which))

    async def async_set_native_value(self, value: float) -> None:
        new = replace(self.coordinator.color, **{self._which: raw_from_percent(value)})
        d = self.coordinator.data
        if d and d.power and d.mode == MODE_MANUAL and new.overrides_apply:
            self.coordinator.signal_override("changed")
            try:
                await self.coordinator.async_send_color(new, power_on=False)
            except AP700Error as err:
                raise HomeAssistantError(f"Kessil AP700 did not confirm the color: {err}") from err
        else:
            # Not showing a blue manual color right now: keep the value for the next color HA sends.
            self.coordinator.color = new
            self.coordinator.async_update_listeners()
