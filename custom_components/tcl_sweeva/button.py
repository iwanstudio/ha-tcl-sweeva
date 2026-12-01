"""Button entities for TCL Sweeva."""
from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import SweevaConfigEntry
from .coordinator import SweevaCoordinator
from .entity import SweevaEntity

RESET_PARTS = {
    "reset_main_brush": "main",
    "reset_side_brush": "side",
    "reset_filter": "filter",
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SweevaConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    entities: list[SweevaEntity] = []
    for coordinator in entry.runtime_data.coordinators.values():
        entities.append(LocateButton(coordinator))
        entities.extend(
            ResetConsumableButton(coordinator, key, part)
            for key, part in RESET_PARTS.items()
        )
    async_add_entities(entities)


class LocateButton(SweevaEntity, ButtonEntity):
    """Make the robot announce itself."""

    _attr_translation_key = "locate"

    def __init__(self, coordinator: SweevaCoordinator) -> None:
        super().__init__(coordinator, "locate")

    async def async_press(self) -> None:
        await self.coordinator.async_command({"findRobot": 1})


class ResetConsumableButton(SweevaEntity, ButtonEntity):
    """Reset the wear counter of a consumable."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: SweevaCoordinator, key: str, part: str) -> None:
        super().__init__(coordinator, key)
        self._attr_translation_key = key
        self._part = part

    async def async_press(self) -> None:
        await self.coordinator.async_reset_consumable(self._part)
