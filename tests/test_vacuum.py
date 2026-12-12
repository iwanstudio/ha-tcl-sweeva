"""Vacuum entity tests."""
import pytest
from homeassistant.components.vacuum import DOMAIN as VACUUM_DOMAIN
from homeassistant.components.vacuum import VacuumEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tcl_sweeva.const import DOMAIN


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


async def test_state_and_attributes(hass: HomeAssistant, cloud) -> None:
    await _setup(hass)
    state = hass.states.get(_entity_id(hass, VACUUM_DOMAIN, "vacuum"))
    assert state.state == "docked"
    assert not (state.attributes["supported_features"] & VacuumEntityFeature.CLEAN_SPOT)
    assert state.attributes["fan_speed"] == "standard"
    assert state.attributes["fan_speed_list"] == ["quiet", "standard", "strong"]


@pytest.mark.parametrize(
    ("service", "data", "expected"),
    [
        ("start", {}, {"cleaningMode": 0}),
        ("pause", {}, {"cleaningMode": 4}),
        ("stop", {}, {"cleaningMode": 4}),
        ("return_to_base", {}, {"cleaningMode": 3}),
        ("set_fan_speed", {"fan_speed": "quiet"}, {"suctionStrength": 0}),
        ("set_fan_speed", {"fan_speed": "strong"}, {"suctionStrength": 2}),
        ("locate", {}, {"findRobot": 1}),
    ],
)
async def test_commands(hass: HomeAssistant, cloud, service, data, expected) -> None:
    await _setup(hass)
    entity_id = _entity_id(hass, VACUUM_DOMAIN, "vacuum")
    await hass.services.async_call(
        VACUUM_DOMAIN, service, {"entity_id": entity_id, **data}, blocking=True
    )
    cloud.async_set.assert_awaited_once_with("TESTDEVICE01", expected)


@pytest.mark.parametrize(
    ("mode", "charging", "errors", "expected"),
    [
        (0, 0, [], "cleaning"),
        (3, 0, [], "returning"),
        (4, 0, [], "paused"),
        (None, 0, [], "idle"),
        (4, 1, [], "docked"),
        (0, 0, [7], "error"),
    ],
)
async def test_activity_mapping(
    hass: HomeAssistant, cloud, load_fixture, mode, charging, errors, expected
) -> None:
    shadow = load_fixture("shadow_docked.json")
    reported = shadow["state"]["reported"]
    reported["onCharging"] = charging
    reported["errorCode"] = errors
    if mode is None:
        reported.pop("cleaningMode", None)
    else:
        reported["cleaningMode"] = mode
    cloud.async_get_shadow.return_value = shadow
    await _setup(hass)
    assert hass.states.get(_entity_id(hass, VACUUM_DOMAIN, "vacuum")).state == expected


async def test_unknown_fan_speed_is_validation_error(hass: HomeAssistant, cloud) -> None:
    await _setup(hass)
    entity_id = _entity_id(hass, VACUUM_DOMAIN, "vacuum")
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            VACUUM_DOMAIN,
            "set_fan_speed",
            {"entity_id": entity_id, "fan_speed": "turbo"},
            blocking=True,
        )
    cloud.async_set.assert_not_awaited()
