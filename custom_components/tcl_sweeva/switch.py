"""Switch entities for TCL Sweeva."""
from __future__ import annotations

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import SweevaConfigEntry
from .coordinator import SweevaCoordinator
from .entity import SweevaEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SweevaConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities(
        ButtonLightSwitch(c) for c in entry.runtime_data.coordinators.values()
    )


class ButtonLightSwitch(SweevaEntity, SwitchEntity):
    """Light of the buttons on the robot."""

    _attr_translation_key = "button_light"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: SweevaCoordinator) -> None:
        super().__init__(coordinator, "button_light")

    @property
    def is_on(self) -> bool | None:
        return self.coordinator.data.state.button_light

    async def async_turn_on(self, **kwargs) -> None:
        await self.coordinator.async_command({"buttonLight": 1})

    async def async_turn_off(self, **kwargs) -> None:
        await self.coordinator.async_command({"buttonLight": 0})
