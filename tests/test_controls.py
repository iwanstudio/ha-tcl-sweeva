"""Select, switch and button entity tests."""
import pytest
from homeassistant.components.button import DOMAIN as BUTTON_DOMAIN
from homeassistant.components.select import DOMAIN as SELECT_DOMAIN
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tcl_sweeva.const import CONSUMABLE_LIFETIME_H, DOMAIN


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


async def test_suction_select(hass: HomeAssistant, cloud) -> None:
    await _setup(hass)
    entity_id = _entity_id(hass, SELECT_DOMAIN, "suction")
    assert hass.states.get(entity_id).state == "standard"
    await hass.services.async_call(
        SELECT_DOMAIN,
        "select_option",
        {"entity_id": entity_id, "option": "strong"},
        blocking=True,
    )
    cloud.async_set.assert_awaited_once_with("TESTDEVICE01", {"suctionStrength": 2})


async def test_cleaning_mode_select(hass: HomeAssistant, cloud) -> None:
    await _setup(hass)
    entity_id = _entity_id(hass, SELECT_DOMAIN, "cleaning_mode")
    assert hass.states.get(entity_id).attributes["options"] == ["auto"]
    # The docked fixture is not in automatic cleaning mode.
    assert hass.states.get(entity_id).state == "unknown"
    await hass.services.async_call(
        SELECT_DOMAIN,
        "select_option",
        {"entity_id": entity_id, "option": "auto"},
        blocking=True,
    )
    cloud.async_set.assert_awaited_once_with("TESTDEVICE01", {"cleaningMode": 0})


@pytest.mark.parametrize(("reported_mode", "expected"), [(0, "auto"), (1, "unknown"), (2, "unknown")])
async def test_cleaning_mode_current_option(
    hass: HomeAssistant, cloud, load_fixture, reported_mode: int, expected: str
) -> None:
    shadow = load_fixture("shadow_docked.json")
    shadow["state"]["reported"]["cleaningMode"] = reported_mode
    cloud.async_get_shadow.return_value = shadow
    await _setup(hass)
    assert hass.states.get(_entity_id(hass, SELECT_DOMAIN, "cleaning_mode")).state == expected


@pytest.mark.parametrize("option", ["spot", "edge"])
async def test_unverified_mode_does_not_send_command(
    hass: HomeAssistant, cloud, option: str
) -> None:
    await _setup(hass)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            SELECT_DOMAIN,
            "select_option",
            {"entity_id": _entity_id(hass, SELECT_DOMAIN, "cleaning_mode"), "option": option},
            blocking=True,
        )
    cloud.async_set.assert_not_awaited()


@pytest.mark.parametrize(("domain", "service", "data", "mode"), [
    ("vacuum", "clean_spot", {}, 1),
    (SELECT_DOMAIN, "select_option", {"option": "spot"}, 1),
    (SELECT_DOMAIN, "select_option", {"option": "edge"}, 2),
])
async def test_verified_sweeva_special_cleaning(
    hass: HomeAssistant, cloud, domain, service, data, mode
) -> None:
    cloud.async_get_robots.return_value[0].product_key = "iDMsV9cJBW6dZvZ7"
    await _setup(hass)
    key = "vacuum" if domain == "vacuum" else "cleaning_mode"
    entity_id = _entity_id(hass, domain, key)
    await hass.services.async_call(
        domain, service, {"entity_id": entity_id, **data}, blocking=True
    )
    cloud.async_set.assert_awaited_once_with("TESTDEVICE01", {"cleaningMode": mode})


async def test_button_light_switch(hass: HomeAssistant, cloud) -> None:
    await _setup(hass)
    entity_id = _entity_id(hass, SWITCH_DOMAIN, "button_light")
    assert hass.states.get(entity_id).state == "on"
    await hass.services.async_call(
        SWITCH_DOMAIN, "turn_off", {"entity_id": entity_id}, blocking=True
    )
    cloud.async_set.assert_awaited_with("TESTDEVICE01", {"buttonLight": 0})
    await hass.services.async_call(
        SWITCH_DOMAIN, "turn_on", {"entity_id": entity_id}, blocking=True
    )
    cloud.async_set.assert_awaited_with("TESTDEVICE01", {"buttonLight": 1})


async def test_locate_button(hass: HomeAssistant, cloud) -> None:
    await _setup(hass)
    await hass.services.async_call(
        BUTTON_DOMAIN,
        "press",
        {"entity_id": _entity_id(hass, BUTTON_DOMAIN, "locate")},
        blocking=True,
    )
    cloud.async_set.assert_awaited_once_with("TESTDEVICE01", {"findRobot": 1})


async def test_reset_buttons(hass: HomeAssistant, cloud) -> None:
    entry = await _setup(hass)
    history = entry.runtime_data.coordinators["TESTDEVICE01"].history
    parts = {
        "reset_main_brush": "main",
        "reset_side_brush": "side",
        "reset_filter": "filter",
    }
    for key, part in parts.items():
        await hass.services.async_call(
            BUTTON_DOMAIN,
            "press",
            {"entity_id": _entity_id(hass, BUTTON_DOMAIN, key)},
            blocking=True,
        )
        assert history.remaining_hours(part) == CONSUMABLE_LIFETIME_H[part]


async def test_entity_categories(hass: HomeAssistant, cloud) -> None:
    await _setup(hass)
    registry = er.async_get(hass)
    for domain, key in [
        (SWITCH_DOMAIN, "button_light"),
        (BUTTON_DOMAIN, "reset_main_brush"),
        (BUTTON_DOMAIN, "reset_side_brush"),
        (BUTTON_DOMAIN, "reset_filter"),
    ]:
        assert registry.async_get(_entity_id(hass, domain, key)).entity_category is (
            er.EntityCategory.CONFIG
        )
    assert registry.async_get(_entity_id(hass, BUTTON_DOMAIN, "locate")).entity_category is None
