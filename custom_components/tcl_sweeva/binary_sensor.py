"""Binary sensors for TCL Sweeva."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import SweevaConfigEntry
from .coordinator import SweevaCoordinator
from .entity import SweevaEntity
from .models import RobotState


@dataclass(frozen=True, kw_only=True)
class SweevaBinarySensorDescription(BinarySensorEntityDescription):
    """Binary sensor description with a value getter."""

    value_fn: Callable[[RobotState], bool]


BINARY_SENSORS: tuple[SweevaBinarySensorDescription, ...] = (
    SweevaBinarySensorDescription(
        key="charging",
        device_class=BinarySensorDeviceClass.BATTERY_CHARGING,
        value_fn=lambda s: s.charging,
    ),
    SweevaBinarySensorDescription(
        key="problem",
        device_class=BinarySensorDeviceClass.PROBLEM,
        value_fn=lambda s: bool(s.error_codes),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SweevaConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities(
        SweevaBinarySensor(coordinator, description)
        for coordinator in entry.runtime_data.coordinators.values()
        for description in BINARY_SENSORS
    )


class SweevaBinarySensor(SweevaEntity, BinarySensorEntity):
    """A binary sensor driven by an entity description."""

    entity_description: SweevaBinarySensorDescription

    def __init__(
        self, coordinator: SweevaCoordinator, description: SweevaBinarySensorDescription
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool:
        return self.entity_description.value_fn(self.coordinator.data.state)
