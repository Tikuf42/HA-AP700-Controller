"""Read-only sensors from the 0x29 status: what the lamp is doing, and its intensity in use."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from datetime import datetime
from typing import Any

from homeassistant.const import PERCENTAGE
from homeassistant.util import dt as dt_util
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import MODE_NAMES, mode_name
from .coordinator import AP700ConfigEntry, AP700Coordinator, AP700State
from .entity import AP700Entity
from .protocol import schedule as sch
from .schedule_entity import ScheduleEntity
from .schedule_runner import ScheduleRunner


@dataclass(frozen=True, kw_only=True)
class AP700SensorDescription(SensorEntityDescription):
    value_fn: Callable[[AP700State], str | int | None]


SENSORS: tuple[AP700SensorDescription, ...] = (
    AP700SensorDescription(
        key="mode",
        translation_key="mode",
        device_class=SensorDeviceClass.ENUM,
        options=sorted(set(MODE_NAMES.values())),
        value_fn=lambda s: mode_name(s.mode) if s.mode in MODE_NAMES else None,
    ),
    AP700SensorDescription(
        key="intensity",
        translation_key="intensity",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: s.intensity,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: AP700ConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    if isinstance(entry.runtime_data, ScheduleRunner):
        r = entry.runtime_data
        async_add_entities([ScheduleStatusSensor(r), ScheduleNextChangeSensor(r), MoonlightTonightSensor(r)])
        return
    async_add_entities(AP700Sensor(entry.runtime_data, d) for d in SENSORS)


class AP700Sensor(AP700Entity, SensorEntity):
    entity_description: AP700SensorDescription

    def __init__(self, coordinator: AP700Coordinator, description: AP700SensorDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> str | int | None:
        d = self.coordinator.data
        return self.entity_description.value_fn(d) if d else None


# ------------------------------------------------------------------ schedule sensors

class ScheduleStatusSensor(ScheduleEntity, SensorEntity):
    """running / paused / partly_paused / waiting / off, with what's showing, what's next and why it paused."""

    _attr_translation_key = "schedule_status"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [sch.RUNNING, sch.PAUSED, sch.PARTLY_PAUSED, sch.WAITING, sch.DISABLED]
    _unrecorded_attributes = frozenset({"points", "lamps"})

    def __init__(self, runner: ScheduleRunner) -> None:
        super().__init__(runner, "status")

    @property
    def native_value(self) -> str:
        return self.runner.status()

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self.runner.attributes()


class ScheduleNextChangeSensor(ScheduleEntity, SensorEntity):
    _attr_translation_key = "schedule_next_change"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, runner: ScheduleRunner) -> None:
        super().__init__(runner, "next_change")

    @property
    def native_value(self) -> datetime:
        return self.runner.next_change()


class MoonlightTonightSensor(ScheduleEntity, SensorEntity):
    """Tonight's moonlight as a percent of full moon: the moon's illumination (with the new-moon floor)."""

    _attr_translation_key = "moonlight_tonight"
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_suggested_display_precision = 0

    def __init__(self, runner: ScheduleRunner) -> None:
        super().__init__(runner, "moonlight_tonight")

    @property
    def native_value(self) -> float:
        return round(self.runner.moon() * 100, 1)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        night = sch.night_reference(dt_util.now())
        return {"phase": sch.moon_phase(night), "illumination": round(sch.moon_illumination(night) * 100, 1),
                "follows_moon": self.runner.follow_moon}
