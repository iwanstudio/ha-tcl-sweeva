"""Vacuum entity for TCL Sweeva."""
from __future__ import annotations

from homeassistant.components.vacuum import (
    StateVacuumEntity,
    VacuumActivity,
    VacuumEntityFeature,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import SweevaConfigEntry
from .const import CleaningMode
from .coordinator import SweevaCoordinator
from .entity import SweevaEntity

FAN_SPEEDS = ["quiet", "standard", "strong"]

_ACTIVITY = {
    "cleaning": VacuumActivity.CLEANING,
    "returning": VacuumActivity.RETURNING,
    "docked": VacuumActivity.DOCKED,
    "paused": VacuumActivity.PAUSED,
    "idle": VacuumActivity.IDLE,
    "error": VacuumActivity.ERROR,
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SweevaConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities(
        SweevaVacuum(c) for c in entry.runtime_data.coordinators.values()
    )


class SweevaVacuum(SweevaEntity, StateVacuumEntity):
    """The robot as a vacuum."""

    _attr_name = None
    _attr_supported_features = (
        VacuumEntityFeature.START
        | VacuumEntityFeature.PAUSE
        | VacuumEntityFeature.STOP
        | VacuumEntityFeature.RETURN_HOME
        | VacuumEntityFeature.FAN_SPEED
        | VacuumEntityFeature.LOCATE
        | VacuumEntityFeature.STATE
    )
    _attr_fan_speed_list = FAN_SPEEDS

    def __init__(self, coordinator: SweevaCoordinator) -> None:
        super().__init__(coordinator, "vacuum")
        if coordinator.robot.supports_special_cleaning:
            self._attr_supported_features |= VacuumEntityFeature.CLEAN_SPOT

    @property
    def activity(self) -> VacuumActivity | None:
        return _ACTIVITY[self.coordinator.data.state.activity]

    @property
    def fan_speed(self) -> str | None:
        suction = self.coordinator.data.state.suction
        if suction is None or not 0 <= suction < len(FAN_SPEEDS):
            return None
        return FAN_SPEEDS[suction]

    async def async_start(self) -> None:
        await self.coordinator.async_command({"cleaningMode": int(CleaningMode.AUTO)})

    async def async_pause(self) -> None:
        await self.coordinator.async_command({"cleaningMode": int(CleaningMode.IDLE)})

    async def async_stop(self, **kwargs) -> None:
        await self.coordinator.async_command({"cleaningMode": int(CleaningMode.IDLE)})

    async def async_return_to_base(self, **kwargs) -> None:
        await self.coordinator.async_command({"cleaningMode": int(CleaningMode.DOCK)})

    async def async_clean_spot(self, **kwargs) -> None:
        if not self.coordinator.robot.supports_special_cleaning:
            raise ServiceValidationError("Spot cleaning is not supported on this robot")
        await self.coordinator.async_command({"cleaningMode": int(CleaningMode.SPOT)})

    async def async_set_fan_speed(self, fan_speed: str, **kwargs) -> None:
        if fan_speed not in FAN_SPEEDS:
            raise ServiceValidationError(
                f"Unknown fan speed {fan_speed!r}; use one of {', '.join(FAN_SPEEDS)}"
            )
        await self.coordinator.async_command(
            {"suctionStrength": FAN_SPEEDS.index(fan_speed)}
        )

    async def async_locate(self, **kwargs) -> None:
        await self.coordinator.async_command({"findRobot": 1})
