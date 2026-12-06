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
from homeassistant.const import PERCENTAGE
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import MODE_NAMES, mode_name
from .coordinator import AP700ConfigEntry, AP700Coordinator, AP700State
from .entity import AP700Entity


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
