"""Buttons: find me (the lamp blinks, cmd 0x76), sync the lamp's clock (0x6E) and reload its calibration (0x03)."""

from __future__ import annotations

from homeassistant.components.button import ButtonDeviceClass, ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .coordinator import AP700ConfigEntry, AP700Coordinator
from .entity import AP700Entity
from .protocol import AP700Error
from .schedule_entity import ScheduleEntity
from .schedule_runner import ScheduleRunner


async def async_setup_entry(
    hass: HomeAssistant, entry: AP700ConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    if isinstance(entry.runtime_data, ScheduleRunner):
        async_add_entities([ScheduleResumeButton(entry.runtime_data)])
        return
    c = entry.runtime_data
    async_add_entities([AP700FindMeButton(c), AP700SyncClockButton(c), AP700ReloadCalibrationButton(c)])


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


class AP700SyncClockButton(AP700Entity, ButtonEntity):
    _attr_entity_category = EntityCategory.CONFIG
    _attr_translation_key = "sync_clock"

    def __init__(self, coordinator: AP700Coordinator) -> None:
        super().__init__(coordinator, "sync_clock")

    async def async_press(self) -> None:
        try:
            await self.coordinator.client.set_clock(dt_util.now().replace(tzinfo=None))
        except AP700Error as err:
            raise HomeAssistantError(f"Kessil AP700 did not confirm the clock: {err}") from err


class AP700ReloadCalibrationButton(AP700Entity, ButtonEntity):
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_translation_key = "reload_calibration"
    _attr_entity_registry_enabled_default = False  # rarely needed: the calibration is read once and cached

    def __init__(self, coordinator: AP700Coordinator) -> None:
        super().__init__(coordinator, "reload_calibration")

    async def async_press(self) -> None:
        from . import async_read_calibration  # avoid a circular import at module load

        c = self.coordinator
        try:
            c.calibration = await async_read_calibration(self.hass, c.client, c.info.serial)
        except AP700Error as err:
            raise HomeAssistantError(f"Could not read the calibration: {err}") from err


class ScheduleResumeButton(ScheduleEntity, ButtonEntity):
    """Resume now: every lamp fades back to where the schedule is (after a manual change or turning off)."""

    _attr_translation_key = "resume"

    def __init__(self, runner: ScheduleRunner) -> None:
        super().__init__(runner, "resume")

    async def async_press(self) -> None:
        await self.runner.async_resume()
