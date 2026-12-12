"""Sensor and binary sensor tests."""
import pytest
from homeassistant.components.binary_sensor import DOMAIN as BINARY_SENSOR_DOMAIN
from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tcl_sweeva.const import DOMAIN

DICT = {
    10012: {"code": "W12", "desc": "Sweeva could not find the charging dock."},
}


async def _setup(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="user@example.com",
        data={"username": "user@example.com", "password": "pw"},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _entity_id(hass: HomeAssistant, domain: str, key: str) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(domain, DOMAIN, f"TESTDEVICE01_{key}")
    assert entity_id is not None
    return entity_id


def _state(hass: HomeAssistant, key: str, domain: str = SENSOR_DOMAIN):
    return hass.states.get(_entity_id(hass, domain, key))


async def test_basic_sensors(hass: HomeAssistant, cloud) -> None:
    await _setup(hass)
    assert _state(hass, "battery").state == "100"
    assert _state(hass, "clean_count").state == "9"
    assert _state(hass, "total_clean_time").state == "1.0"
    assert _state(hass, "last_clean_duration").state == "12.7"
    assert _state(hass, "last_clean_mode").state == "unknown"
    assert _state(hass, "last_clean_suction").state == "unknown"
    assert _state(hass, "last_clean_mode").attributes["options"] == [
        "auto", "spot", "edge", "unknown",
    ]
    start = _state(hass, "last_clean_start").state
    assert start.startswith("2026-")
    assert start.endswith("+00:00")


async def test_consumables(hass: HomeAssistant, cloud) -> None:
    await _setup(hass)
    main = _state(hass, "main_brush_left")
    assert main.attributes["unit_of_measurement"] == "h"
    assert float(main.state) == round(300 - 3696 / 3600, 1)
    assert 0 <= main.attributes["percent"] <= 100
    assert main.attributes["percent"] == round((300 - 3696 / 3600) / 300 * 100, 1)


async def test_consumable_percent_clamped(hass: HomeAssistant, cloud) -> None:
    entry = await _setup(hass)
    coordinator = entry.runtime_data.coordinators["TESTDEVICE01"]
    coordinator.history._baseline["filter"] = -3600 * 1000  # overused -> negative remaining
    coordinator.history._baseline["side"] = 3600 * 1000  # more remaining than the lifetime
    coordinator.async_set_updated_data(coordinator.data)
    await hass.async_block_till_done()
    assert _state(hass, "filter_left").attributes["percent"] == 0
    assert _state(hass, "side_brush_left").attributes["percent"] == 100


@pytest.mark.parametrize(("mode", "expected"), [(1, "spot"), (2, "edge")])
async def test_last_clean_reports_observed_unwritable_modes(
    hass: HomeAssistant, cloud, mode: int, expected: str
) -> None:
    entry = await _setup(hass)
    coordinator = entry.runtime_data.coordinators["TESTDEVICE01"]
    last_clean = coordinator.history.last
    assert last_clean is not None
    last_clean["mode"] = mode
    coordinator.async_set_updated_data(coordinator.data)
    await hass.async_block_till_done()
    assert _state(hass, "last_clean_mode").state == expected
    cloud.async_set.assert_not_awaited()


async def test_last_clean_unknown_without_history(hass: HomeAssistant, cloud) -> None:
    cloud.async_get_run_log.return_value = {}
    await _setup(hass)
    for key in ("last_clean_start", "last_clean_duration", "last_clean_mode", "last_clean_suction"):
        assert _state(hass, key).state == "unknown"


async def test_error_ok_and_binary(hass: HomeAssistant, cloud) -> None:
    await _setup(hass)
    assert _state(hass, "error").state == "ok"
    assert _state(hass, "warning").state == "ok"
    assert _state(hass, "charging", BINARY_SENSOR_DOMAIN).state == "on"
    assert _state(hass, "problem", BINARY_SENSOR_DOMAIN).state == "off"


async def test_error_description(hass: HomeAssistant, cloud, load_fixture) -> None:
    cloud.async_get_error_dict.return_value = DICT
    shadow = load_fixture("shadow_docked.json")
    shadow["state"]["reported"]["errorCode"] = [12]
    cloud.async_get_shadow.return_value = shadow
    await _setup(hass)
    error = _state(hass, "error")
    assert error.state == "Sweeva could not find the charging dock."
    assert error.attributes["code"] == "W12"
    assert _state(hass, "problem", BINARY_SENSOR_DOMAIN).state == "on"


async def test_error_unknown_code(hass: HomeAssistant, cloud, load_fixture) -> None:
    shadow = load_fixture("shadow_docked.json")
    shadow["state"]["reported"]["errorCode"] = [999]
    cloud.async_get_shadow.return_value = shadow
    await _setup(hass)
    assert _state(hass, "error").state == "Code 999"


async def test_warning_low_battery(hass: HomeAssistant, cloud, load_fixture) -> None:
    shadow = load_fixture("shadow_docked.json")
    shadow["state"]["reported"]["warningCode"] = [1]
    cloud.async_get_shadow.return_value = shadow
    await _setup(hass)
    assert _state(hass, "warning").state == "Low battery"


async def test_warning_low_battery_polish(hass: HomeAssistant, cloud, load_fixture) -> None:
    hass.config.language = "pl"
    shadow = load_fixture("shadow_docked.json")
    shadow["state"]["reported"]["warningCode"] = [1]
    cloud.async_get_shadow.return_value = shadow
    await _setup(hass)
    assert _state(hass, "warning").state == "Niski poziom baterii"


async def test_odograph_disabled_by_default(hass: HomeAssistant, cloud) -> None:
    await _setup(hass)
    registry = er.async_get(hass)
    for key in ("odograph_left", "odograph_right"):
        entity_id = _entity_id(hass, SENSOR_DOMAIN, key)
        entry = registry.async_get(entity_id)
        assert entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION
        assert entry.entity_category is er.EntityCategory.DIAGNOSTIC
