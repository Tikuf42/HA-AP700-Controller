"""Schedule events for automations and the logbook: point reached, paused, resumed, lamp recovered."""

from __future__ import annotations

from homeassistant.components.event import EventEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .schedule_entity import ScheduleEntity
from .schedule_runner import EVENT_TYPES, ScheduleRunner


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    if isinstance(entry.runtime_data, ScheduleRunner):
        async_add_entities([ScheduleEvent(entry.runtime_data)])


class ScheduleEvent(ScheduleEntity, EventEntity):
    _attr_translation_key = "schedule_event"
    _attr_event_types = EVENT_TYPES

    def __init__(self, runner: ScheduleRunner) -> None:
        super().__init__(runner, "event")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.runner.async_add_event_listener(self._on_event))

    @callback
    def _on_event(self, event_type: str, data: dict) -> None:
        self._trigger_event(event_type, data)
        self.async_write_ha_state()
