"""Base entity for TCL Sweeva."""
from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import SweevaCoordinator


class SweevaEntity(CoordinatorEntity[SweevaCoordinator]):
    """An entity belonging to one robot."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: SweevaCoordinator, key: str) -> None:
        super().__init__(coordinator)
        robot = coordinator.robot
        self._key = key
        self._attr_unique_id = f"{robot.device_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, robot.device_id)},
            manufacturer="TCL",
            model="Sweeva",
            name=robot.name,
            sw_version=robot.firmware,
        )

    @property
    def available(self) -> bool:
        data = self.coordinator.data
        return (
            super().available
            and data is not None
            and data.online
            and data.state is not None
        )
