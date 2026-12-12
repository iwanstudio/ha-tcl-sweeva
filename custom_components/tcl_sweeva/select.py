"""Select entities for TCL Sweeva."""
from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import SweevaConfigEntry
from .const import CleaningMode
from .coordinator import SweevaCoordinator
from .entity import SweevaEntity

SUCTION_OPTIONS = ["quiet", "standard", "strong"]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SweevaConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    entities: list[SweevaEntity] = []
    for coordinator in entry.runtime_data.coordinators.values():
        entities.append(SuctionSelect(coordinator))
        entities.append(CleaningModeSelect(coordinator))
    async_add_entities(entities)


class SuctionSelect(SweevaEntity, SelectEntity):
    """Suction strength."""

    _attr_translation_key = "suction"
    _attr_options = SUCTION_OPTIONS

    def __init__(self, coordinator: SweevaCoordinator) -> None:
        super().__init__(coordinator, "suction")

    @property
    def current_option(self) -> str | None:
        suction = self.coordinator.data.state.suction
        if suction is None or not 0 <= suction < len(SUCTION_OPTIONS):
            return None
        return SUCTION_OPTIONS[suction]

    async def async_select_option(self, option: str) -> None:
        await self.coordinator.async_command(
            {"suctionStrength": SUCTION_OPTIONS.index(option)}
        )


class CleaningModeSelect(SweevaEntity, SelectEntity):
    """Start automatic cleaning via the existing mode entity."""

    _attr_translation_key = "cleaning_mode"
    _attr_options = ["auto"]

    def __init__(self, coordinator: SweevaCoordinator) -> None:
        super().__init__(coordinator, "cleaning_mode")

    @property
    def current_option(self) -> str | None:
        mode = self.coordinator.data.state.cleaning_mode
        return "auto" if mode == CleaningMode.AUTO else None

    async def async_select_option(self, option: str) -> None:
        if option != "auto":
            raise ServiceValidationError(f"Unsupported cleaning mode: {option!r}")
        await self.coordinator.async_command({"cleaningMode": int(CleaningMode.AUTO)})
