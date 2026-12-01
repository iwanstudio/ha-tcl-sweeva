"""Diagnostics tests."""
import json

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tcl_sweeva.const import DOMAIN
from custom_components.tcl_sweeva.diagnostics import async_get_config_entry_diagnostics


async def test_diagnostics_redacted(hass: HomeAssistant, cloud) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="user@example.com",
        data={"username": "user@example.com", "password": "s3cretpw"},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result = await async_get_config_entry_diagnostics(hass, entry)
    dumped = json.dumps(result, default=str)
    assert "TESTDEVICE01" not in dumped
    assert "s3cretpw" not in dumped
    assert "user@example.com" not in dumped
    robot = result["robots"][0]
    assert robot["shadow_reported"]["battery"] == 100
    assert robot["history"]["times"] == 9
    assert robot["robot"]["device_id"] == "**REDACTED**"
