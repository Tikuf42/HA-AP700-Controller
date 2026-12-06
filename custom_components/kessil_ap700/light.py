"""Light entity. Stage 1: on/off only; color and brightness arrive in Stage 2."""

from __future__ import annotations

from typing import Any

from homeassistant.components.light import ColorMode, LightEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import mode_name
from .coordinator import AP700ConfigEntry, AP700Coordinator
from .entity import AP700Entity
from .protocol import AP700Error


async def async_setup_entry(
    hass: HomeAssistant, entry: AP700ConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities([AP700Light(entry.runtime_data)])


class AP700Light(AP700Entity, LightEntity):
    _attr_name = None  # the device's main entity
    _attr_color_mode = ColorMode.ONOFF
    _attr_supported_color_modes = {ColorMode.ONOFF}

    def __init__(self, coordinator: AP700Coordinator) -> None:
        super().__init__(coordinator, "light")

    @property
    def is_on(self) -> bool | None:
        return self.coordinator.data.power if self.coordinator.data else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        d = self.coordinator.data
        return {"mode": mode_name(d.mode), "intensity": d.intensity} if d else {}

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set_power(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set_power(False)

    async def _set_power(self, on: bool) -> None:
        try:
            await self.coordinator.client.set_power(on)
        except AP700Error as err:
            raise HomeAssistantError(f"Kessil AP700 did not confirm power {'on' if on else 'off'}: {err}") from err
        await self.coordinator.async_request_refresh()
