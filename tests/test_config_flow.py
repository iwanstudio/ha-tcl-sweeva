"""Config, reauth and options flow tests."""
import pytest
from homeassistant import data_entry_flow
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tcl_sweeva.api import TclApiError, TclAuthError
from custom_components.tcl_sweeva.const import DOMAIN

CREDS = {"username": "User@Example.com", "password": "pw"}


async def _start(hass: HomeAssistant):
    return await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})


def _assert_password_selector(result) -> None:
    selector = next(
        validator
        for key, validator in result["data_schema"].schema.items()
        if key.schema == "password"
    )
    assert selector.serialize()["selector"]["text"]["type"] == "password"


async def test_flow_user_ok(hass: HomeAssistant, cloud) -> None:
    result = await _start(hass)
    assert result["type"] is data_entry_flow.FlowResultType.FORM
    _assert_password_selector(result)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], CREDS)
    assert result["type"] is data_entry_flow.FlowResultType.CREATE_ENTRY
    assert result["title"] == "User@Example.com"
    assert result["data"] == CREDS
    assert result["result"].unique_id == "user@example.com"
    await hass.async_block_till_done()
    await hass.config_entries.async_unload(result["result"].entry_id)


@pytest.mark.parametrize(
    ("exc", "error"),
    [(TclAuthError("x"), "invalid_auth"), (TclApiError("x"), "cannot_connect")],
)
async def test_flow_errors(hass: HomeAssistant, cloud, exc, error) -> None:
    cloud.async_login.side_effect = exc
    result = await hass.config_entries.flow.async_configure(
        (await _start(hass))["flow_id"], CREDS
    )
    assert result["type"] is data_entry_flow.FlowResultType.FORM
    assert result["errors"] == {"base": error}

    cloud.async_login.side_effect = None  # recoverable
    result = await hass.config_entries.flow.async_configure(result["flow_id"], CREDS)
    assert result["type"] is data_entry_flow.FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    await hass.config_entries.async_unload(result["result"].entry_id)


async def test_flow_no_devices(hass: HomeAssistant, cloud) -> None:
    cloud.async_get_robots.return_value = []
    result = await hass.config_entries.flow.async_configure(
        (await _start(hass))["flow_id"], CREDS
    )
    assert result["type"] is data_entry_flow.FlowResultType.ABORT
    assert result["reason"] == "no_devices"


async def test_flow_duplicate_aborts(hass: HomeAssistant, cloud) -> None:
    MockConfigEntry(domain=DOMAIN, unique_id="user@example.com", data=CREDS).add_to_hass(hass)
    result = await hass.config_entries.flow.async_configure(
        (await _start(hass))["flow_id"], {"username": "USER@example.com", "password": "pw"}
    )
    assert result["type"] is data_entry_flow.FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reauth_updates_password(hass: HomeAssistant, cloud) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id="user@example.com", data=CREDS)
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    _assert_password_selector(result)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"password": "new-pw"}
    )
    assert result["type"] is data_entry_flow.FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data["password"] == "new-pw"
    assert entry.data["username"] == "User@Example.com"
    await hass.async_block_till_done()
    await hass.config_entries.async_unload(entry.entry_id)


async def test_reauth_invalid_auth(hass: HomeAssistant, cloud) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id="user@example.com", data=CREDS)
    entry.add_to_hass(hass)
    cloud.async_login.side_effect = TclAuthError("x")
    result = await entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"password": "bad"}
    )
    assert result["errors"] == {"base": "invalid_auth"}
    assert entry.data["password"] == "pw"


async def test_options_scan_interval_min_15(hass: HomeAssistant, cloud) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id="user@example.com", data=CREDS)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is data_entry_flow.FlowResultType.FORM
    with pytest.raises(data_entry_flow.InvalidData):
        await hass.config_entries.options.async_configure(
            result["flow_id"], {"scan_interval": 10}
        )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"scan_interval": 45}
    )
    assert result["type"] is data_entry_flow.FlowResultType.CREATE_ENTRY
    assert entry.options == {"scan_interval": 45}
    await hass.async_block_till_done()
    coord = entry.runtime_data.coordinators["TESTDEVICE01"]
    assert coord.update_interval.total_seconds() == 45
    await hass.config_entries.async_unload(entry.entry_id)
