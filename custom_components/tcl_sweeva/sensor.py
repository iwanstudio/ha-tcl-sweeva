"""Sensors for TCL Sweeva."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from . import SweevaConfigEntry
from .const import CONSUMABLE_LIFETIME_H
from .coordinator import SweevaCoordinator, SweevaSnapshot
from .entity import SweevaEntity

MODE_OPTIONS = ["auto", "spot", "edge", "unknown"]
SUCTION_OPTIONS = ["quiet", "standard", "strong", "unknown"]

# Free-text sensor values cannot use entity state translations, so the two
# fixed phrases are localised here (TCL descriptions stay as delivered).
_OK = {"en": "ok", "pl": "OK"}
_LOW_BATTERY = {"en": "Low battery", "pl": "Niski poziom baterii"}
_WARNING_LOW_BATTERY = 1


@dataclass(frozen=True, kw_only=True)
class SweevaSensorDescription(SensorEntityDescription):
    """Sensor description with a value getter over the coordinator snapshot."""

    value_fn: Callable[[SweevaSnapshot], Any]
    attrs_fn: Callable[[SweevaSnapshot], dict[str, Any]] | None = None


def _last(snap: SweevaSnapshot, key: str) -> Any:
    last = snap.history.last
    return None if last is None else last.get(key)


def _last_start(snap: SweevaSnapshot) -> datetime | None:
    start = _last(snap, "start")
    return None if start is None else dt_util.utc_from_timestamp(start)


def _last_duration(snap: SweevaSnapshot) -> float | None:
    duration = _last(snap, "duration_s")
    return None if duration is None else round(duration / 60, 1)


def _last_enum(snap: SweevaSnapshot, key: str, options: list[str]) -> str | None:
    if snap.history.last is None:
        return None
    value = snap.history.last.get(key)
    if isinstance(value, int) and 0 <= value < len(options) - 1:
        return options[value]
    return "unknown"


def _remaining_attrs(part: str) -> Callable[[SweevaSnapshot], dict[str, Any]]:
    def attrs(snap: SweevaSnapshot) -> dict[str, Any]:
        percent = snap.history.remaining_hours(part) / CONSUMABLE_LIFETIME_H[part] * 100
        return {"percent": round(min(100.0, max(0.0, percent)), 1)}

    return attrs


def _consumable(part: str, key: str) -> SweevaSensorDescription:
    return SweevaSensorDescription(
        key=key,
        translation_key=key,
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.HOURS,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: round(s.history.remaining_hours(part), 1),
        attrs_fn=_remaining_attrs(part),
    )


SENSORS: tuple[SweevaSensorDescription, ...] = (
    SweevaSensorDescription(
        key="battery",
        device_class=SensorDeviceClass.BATTERY,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: s.state.battery,
    ),
    SweevaSensorDescription(
        key="last_clean_start",
        translation_key="last_clean_start",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=_last_start,
    ),
    SweevaSensorDescription(
        key="last_clean_duration",
        translation_key="last_clean_duration",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        value_fn=_last_duration,
    ),
    SweevaSensorDescription(
        key="last_clean_mode",
        translation_key="last_clean_mode",
        device_class=SensorDeviceClass.ENUM,
        options=MODE_OPTIONS,
        value_fn=lambda s: _last_enum(s, "mode", MODE_OPTIONS),
    ),
    SweevaSensorDescription(
        key="last_clean_suction",
        translation_key="last_clean_suction",
        device_class=SensorDeviceClass.ENUM,
        options=SUCTION_OPTIONS,
        value_fn=lambda s: _last_enum(s, "suction", SUCTION_OPTIONS),
    ),
    SweevaSensorDescription(
        key="clean_count",
        translation_key="clean_count",
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda s: s.history.times,
    ),
    SweevaSensorDescription(
        key="total_clean_time",
        translation_key="total_clean_time",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.HOURS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda s: round(s.history.total_seconds / 3600, 1),
    ),
    _consumable("main", "main_brush_left"),
    _consumable("side", "side_brush_left"),
    _consumable("filter", "filter_left"),
    SweevaSensorDescription(
        key="odograph_left",
        translation_key="odograph_left",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: s.state.odograph_left,
    ),
    SweevaSensorDescription(
        key="odograph_right",
        translation_key="odograph_right",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: s.state.odograph_right,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SweevaConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    errors = entry.runtime_data.errors
    entities: list[SweevaEntity] = []
    for coordinator in entry.runtime_data.coordinators.values():
        entities.extend(SweevaSensor(coordinator, d) for d in SENSORS)
        entities.append(SweevaIssueSensor(coordinator, errors, "error"))
        entities.append(SweevaIssueSensor(coordinator, errors, "warning"))
    async_add_entities(entities)


class SweevaSensor(SweevaEntity, SensorEntity):
    """A sensor driven by an entity description."""

    entity_description: SweevaSensorDescription

    def __init__(
        self, coordinator: SweevaCoordinator, description: SweevaSensorDescription
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        fn = self.entity_description.attrs_fn
        return None if fn is None else fn(self.coordinator.data)


class SweevaIssueSensor(SweevaEntity, SensorEntity):
    """Description of the first active error or warning code."""

    def __init__(
        self, coordinator: SweevaCoordinator, errors: dict[int, dict], kind: str
    ) -> None:
        super().__init__(coordinator, kind)
        self._errors = errors
        self._kind = kind
        self._attr_translation_key = kind

    def _first_code(self) -> int | None:
        state = self.coordinator.data.state
        codes = state.error_codes if self._kind == "error" else state.warning_codes
        return codes[0] if codes else None

    def _lookup(self, value: int) -> dict | None:
        for candidate in (value, 10000 + value, 1000 + value):
            if candidate in self._errors:
                return self._errors[candidate]
        return None

    @property
    def native_value(self) -> str:
        lang = self.hass.config.language.split("-")[0]
        value = self._first_code()
        if value is None:
            return _OK.get(lang, _OK["en"])
        if self._kind == "warning" and value == _WARNING_LOW_BATTERY:
            # The TCL dictionary only lists errors; warning 1 would clash with error 1.
            return _LOW_BATTERY.get(lang, _LOW_BATTERY["en"])
        entry = self._lookup(value)
        if entry and entry.get("desc"):
            return entry["desc"]
        return f"Code {value}"

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        value = self._first_code()
        if value is None or (self._kind == "warning" and value == _WARNING_LOW_BATTERY):
            return None
        entry = self._lookup(value)
        if entry and entry.get("code"):
            return {"code": entry["code"]}
        return None
