"""Base entity: one HA device per lamp."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER
from .coordinator import AP700Coordinator


class AP700Entity(CoordinatorEntity[AP700Coordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: AP700Coordinator, key: str) -> None:
        super().__init__(coordinator)
        info = coordinator.info
        self._attr_unique_id = f"{info.serial}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, info.serial)},
            manufacturer=MANUFACTURER,
            model=info.model,
            serial_number=info.serial,
            sw_version=info.firmware,
            name=f"Kessil {info.model}",
        )
