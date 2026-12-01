"""Setup / unload tests."""
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tcl_sweeva.const import DOMAIN


async def test_setup_and_unload(hass: HomeAssistant, cloud) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="user@example.com",
        data={"username": "user@example.com", "password": "pw"},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert list(entry.runtime_data.coordinators) == ["TESTDEVICE01"]  # TV filtered out

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_remove_entry_deletes_stores(hass: HomeAssistant, cloud, hass_storage) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="user@example.com",
        data={"username": "user@example.com", "password": "pw"},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    history_key = f"{DOMAIN}.history.TESTDEVICE01"
    devices_key = f"{DOMAIN}.devices.{entry.entry_id}"
    assert history_key in hass_storage
    assert hass_storage[devices_key]["data"]["device_ids"] == ["TESTDEVICE01"]

    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert history_key not in hass_storage
    assert devices_key not in hass_storage
