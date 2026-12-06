"""Red and green overrides (the app's R/G sliders): replace channel 11 / 5 on the blue side of the wheel."""

from __future__ import annotations

from dataclasses import replace

from homeassistant.components.number import NumberMode, RestoreNumber
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import MODE_MANUAL
from .coordinator import AP700ConfigEntry, AP700Coordinator
from .entity import AP700Entity
from .protocol import AP700Error

CHANNEL_MAX = 4095


async def async_setup_entry(
    hass: HomeAssistant, entry: AP700ConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    c = entry.runtime_data
    async_add_entities([AP700Override(c, "red"), AP700Override(c, "green")])


class AP700Override(AP700Entity, RestoreNumber):
    _attr_native_min_value = 0
    _attr_native_max_value = CHANNEL_MAX
    _attr_native_step = 1
    _attr_mode = NumberMode.SLIDER

    def __init__(self, coordinator: AP700Coordinator, which: str) -> None:
        super().__init__(coordinator, f"{which}_override")
        self._which = which
        self._attr_translation_key = f"{which}_override"

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last := await self.async_get_last_number_data()) and last.native_value is not None:
            setattr(self.coordinator.color, self._which, int(last.native_value))

    @property
    def native_value(self) -> int:
        return getattr(self.coordinator.color, self._which)

    async def async_set_native_value(self, value: float) -> None:
        new = replace(self.coordinator.color, **{self._which: int(value)})
        d = self.coordinator.data
        if d and d.power and d.mode == MODE_MANUAL and new.overrides_apply:
            try:
                await self.coordinator.async_send_color(new, power_on=False)
            except AP700Error as err:
                raise HomeAssistantError(f"Kessil AP700 did not confirm the color: {err}") from err
        else:
            # Not showing a blue manual color right now: keep the value for the next color HA sends.
            self.coordinator.color = new
            self.coordinator.async_update_listeners()
