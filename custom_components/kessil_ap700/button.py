"""Find-me button: the lamp blinks (cmd 0x76)."""

from __future__ import annotations

from homeassistant.components.button import ButtonDeviceClass, ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import AP700ConfigEntry, AP700Coordinator
from .entity import AP700Entity
from .protocol import AP700Error


async def async_setup_entry(
    hass: HomeAssistant, entry: AP700ConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities([AP700FindMeButton(entry.runtime_data)])


class AP700FindMeButton(AP700Entity, ButtonEntity):
    _attr_device_class = ButtonDeviceClass.IDENTIFY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_translation_key = "find_me"

    def __init__(self, coordinator: AP700Coordinator) -> None:
        super().__init__(coordinator, "find_me")

    async def async_press(self) -> None:
        try:
            await self.coordinator.client.find_me()
        except AP700Error as err:
            raise HomeAssistantError(f"Kessil AP700 did not confirm find-me: {err}") from err
