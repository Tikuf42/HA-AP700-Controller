"""The schedule's on/off switch, and the resume action. Off: the schedule leaves the lamps as they are."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_platform
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .schedule_entity import ScheduleEntity
from .schedule_runner import ScheduleRunner

SERVICE_RESUME = "resume_schedule"


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    if not isinstance(entry.runtime_data, ScheduleRunner):
        return
    async_add_entities([ScheduleSwitch(entry.runtime_data)])
    entity_platform.async_get_current_platform().async_register_entity_service(SERVICE_RESUME, None, "async_resume")


class ScheduleSwitch(ScheduleEntity, SwitchEntity):
    _attr_name = None  # the schedule device's main entity: switch.<schedule name>
    _attr_translation_key = "schedule"

    def __init__(self, runner: ScheduleRunner) -> None:
        super().__init__(runner, "enabled")

    @property
    def is_on(self) -> bool:
        return self.runner.enabled

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.runner.async_set_enabled(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.runner.async_set_enabled(False)

    async def async_resume(self) -> None:
        await self.runner.async_resume()
