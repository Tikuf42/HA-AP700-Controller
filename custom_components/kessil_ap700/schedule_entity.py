"""Base entity for a schedule entry: one 'service' device per schedule, updated by its runner."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .schedule_runner import ScheduleRunner


class ScheduleEntity(Entity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, runner: ScheduleRunner, key: str) -> None:
        self.runner = runner
        entry = runner.entry
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Kessil AP700 integration",
            model="Light schedule",
            entry_type=DeviceEntryType.SERVICE,
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.runner.async_add_listener(self.async_write_ha_state))
