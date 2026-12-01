"""Coordinator, availability and setup tests."""
import copy
from datetime import timedelta
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.tcl_sweeva.api import TclApiError, TclAuthError, TclSessionError
from custom_components.tcl_sweeva.const import DOMAIN
from custom_components.tcl_sweeva.entity import SweevaEntity
from custom_components.tcl_sweeva.models import RobotInfo

CREDS = {"username": "user@example.com", "password": "pw"}
DEV = "TESTDEVICE01"
FAR_FUTURE = 10**10  # patched "now": things and run-log intervals have elapsed


async def _setup(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, unique_id="user@example.com", data=CREDS)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _shadow(base: dict, **reported) -> dict:
    shadow = copy.deepcopy(base)
    shadow["state"]["reported"].update(reported)
    return shadow


class _Probe(SweevaEntity):
    """Minimal entity used to test availability without a platform."""


async def test_coordinator_update_ok(hass: HomeAssistant, cloud) -> None:
    entry = await _setup(hass)
    coord = entry.runtime_data.coordinators[DEV]
    assert coord.data.state.activity == "docked"
    assert coord.data.online is True
    assert entry.runtime_data.errors == {1: {"code": "E1", "desc": "x"}}
    cloud.async_get_run_log.assert_awaited_once()  # seeded at setup
    assert coord.history.times == 9
    await hass.config_entries.async_unload(entry.entry_id)


async def test_coordinator_api_error_keeps_data(hass: HomeAssistant, cloud) -> None:
    entry = await _setup(hass)
    coord = entry.runtime_data.coordinators[DEV]
    first = coord.data
    cloud.async_get_shadow.side_effect = TclApiError("boom")
    await coord.async_refresh()
    assert coord.last_update_success is False
    assert coord.data is first
    await hass.config_entries.async_unload(entry.entry_id)


async def test_update_failed_on_api_error(hass: HomeAssistant, cloud) -> None:
    entry = await _setup(hass)
    coord = entry.runtime_data.coordinators[DEV]
    cloud.async_get_shadow.side_effect = TclApiError("x")
    with pytest.raises(UpdateFailed):
        await coord._async_update_data()
    await hass.config_entries.async_unload(entry.entry_id)


async def test_coordinator_auth_error_triggers_reauth(hass: HomeAssistant, cloud) -> None:
    entry = await _setup(hass)
    coord = entry.runtime_data.coordinators[DEV]
    cloud.async_get_shadow.side_effect = TclAuthError("no")
    with pytest.raises(ConfigEntryAuthFailed):
        await coord._async_update_data()
    await coord.async_refresh()
    await hass.async_block_till_done()
    assert any(
        f["context"]["source"] == "reauth" for f in hass.config_entries.flow.async_progress()
    )
    await hass.config_entries.async_unload(entry.entry_id)


async def test_offline_robot_unavailable(hass: HomeAssistant, cloud, load_fixture) -> None:
    things = load_fixture("things.json")["data"]
    things[0]["isOnline"] = "0"
    cloud.async_get_robots.return_value = [
        RobotInfo.from_thing(t) for t in things if t["category"] == "RV"
    ]
    entry = await _setup(hass)
    coord = entry.runtime_data.coordinators[DEV]
    assert coord.data.online is False
    probe = _Probe(coord, "probe")
    assert probe.unique_id == f"{DEV}_probe"
    assert probe.device_info["identifiers"] == {(DOMAIN, DEV)}
    assert probe.available is False

    cloud.async_get_robots.return_value = [RobotInfo.from_thing({**things[0], "isOnline": "1"})]
    with patch("custom_components.tcl_sweeva.coordinator.time.time", return_value=FAR_FUTURE):
        await coord.async_refresh()
    assert probe.available is True
    await hass.config_entries.async_unload(entry.entry_id)


async def test_missing_robot_in_things_marks_offline(hass: HomeAssistant, cloud) -> None:
    entry = await _setup(hass)
    coord = entry.runtime_data.coordinators[DEV]
    probe = _Probe(coord, "probe")
    assert probe.available is True
    cloud.async_get_robots.return_value = []
    with patch("custom_components.tcl_sweeva.coordinator.time.time", return_value=FAR_FUTURE):
        await coord.async_refresh()
    assert coord.last_update_success is True
    assert coord.data.online is False
    assert probe.available is False
    await hass.config_entries.async_unload(entry.entry_id)


async def test_cleaning_end_fetches_run_log(hass: HomeAssistant, cloud, load_fixture) -> None:
    entry = await _setup(hass)
    coord = entry.runtime_data.coordinators[DEV]
    base = load_fixture("shadow_docked.json")
    assert cloud.async_get_run_log.await_count == 1

    cloud.async_get_shadow.return_value = _shadow(base, cleaningMode=0, onCharging=0)
    await coord.async_refresh()
    assert coord.data.state.activity == "cleaning"
    assert cloud.async_get_run_log.await_count == 1  # still running: no fetch

    cloud.async_get_shadow.return_value = base
    await coord.async_refresh()
    assert coord.data.state.activity == "docked"
    assert cloud.async_get_run_log.await_count == 2
    await hass.config_entries.async_unload(entry.entry_id)


async def test_periodic_run_log_after_hour(hass: HomeAssistant, cloud) -> None:
    entry = await _setup(hass)
    coord = entry.runtime_data.coordinators[DEV]
    await coord.async_refresh()
    assert cloud.async_get_run_log.await_count == 1  # nothing due yet
    with patch("custom_components.tcl_sweeva.coordinator.time.time", return_value=FAR_FUTURE):
        await coord.async_refresh()
    assert cloud.async_get_run_log.await_count == 2
    await hass.config_entries.async_unload(entry.entry_id)


async def test_history_saved_and_restored(hass: HomeAssistant, cloud, hass_storage) -> None:
    entry = await _setup(hass)
    coord = entry.runtime_data.coordinators[DEV]
    key = f"{DOMAIN}.history.{DEV}"
    assert hass_storage[key]["data"]["total_seconds"] == 3696

    await coord.async_reset_consumable("main")
    assert hass_storage[key]["data"]["baseline"]["main"] == 3696
    assert coord.history.remaining_hours("main") == 300
    await hass.config_entries.async_unload(entry.entry_id)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.coordinators[DEV].history.remaining_hours("main") == 300
    await hass.config_entries.async_unload(entry.entry_id)


async def test_command_refreshes_at_3s_and_8s(hass: HomeAssistant, cloud) -> None:
    entry = await _setup(hass)
    coord = entry.runtime_data.coordinators[DEV]
    calls = cloud.async_get_shadow.await_count
    now = dt_util.utcnow()
    await coord.async_command({"cleaningMode": 0})
    cloud.async_set.assert_awaited_once_with(DEV, {"cleaningMode": 0})
    assert cloud.async_get_shadow.await_count == calls
    async_fire_time_changed(hass, now + timedelta(seconds=2))
    await hass.async_block_till_done()
    assert cloud.async_get_shadow.await_count == calls  # too early: robot not reported yet
    async_fire_time_changed(hass, now + timedelta(seconds=4))
    await hass.async_block_till_done()
    assert cloud.async_get_shadow.await_count == calls + 1
    async_fire_time_changed(hass, now + timedelta(seconds=9))
    await hass.async_block_till_done()
    assert cloud.async_get_shadow.await_count == calls + 2
    await hass.config_entries.async_unload(entry.entry_id)


async def test_new_command_replaces_pending_refreshes(hass: HomeAssistant, cloud) -> None:
    entry = await _setup(hass)
    coord = entry.runtime_data.coordinators[DEV]
    await coord.async_command({"cleaningMode": 0})
    first = list(coord._refresh_cancels)
    assert len(first) == 2
    await coord.async_command({"cleaningMode": 4})
    assert len(coord._refresh_cancels) == 2
    await hass.config_entries.async_unload(entry.entry_id)
    assert coord._refresh_cancels == []


async def test_session_rejected_sets_retry_after(hass: HomeAssistant, cloud) -> None:
    entry = await _setup(hass)
    coord = entry.runtime_data.coordinators[DEV]
    cloud.async_get_shadow.side_effect = TclSessionError("rejected")
    with pytest.raises(UpdateFailed) as exc:
        await coord._async_update_data()
    assert exc.value.retry_after == 300
    await hass.config_entries.async_unload(entry.entry_id)


async def test_coordinator_name_has_no_device_id(hass: HomeAssistant, cloud) -> None:
    entry = await _setup(hass)
    coord = entry.runtime_data.coordinators[DEV]
    assert DEV not in coord.name
    assert coord.name == f"{DOMAIN} {coord.robot.name}"
    await hass.config_entries.async_unload(entry.entry_id)


async def test_command_api_error_becomes_ha_error(hass: HomeAssistant, cloud) -> None:
    entry = await _setup(hass)
    coord = entry.runtime_data.coordinators[DEV]
    cloud.async_set.side_effect = TclApiError("down")
    with pytest.raises(HomeAssistantError):
        await coord.async_command({"cleaningMode": 0})
    assert not hass.config_entries.flow.async_progress()
    await hass.config_entries.async_unload(entry.entry_id)


async def test_command_auth_error_starts_reauth(hass: HomeAssistant, cloud) -> None:
    entry = await _setup(hass)
    coord = entry.runtime_data.coordinators[DEV]
    cloud.async_set.side_effect = TclAuthError("no")
    with pytest.raises(HomeAssistantError):
        await coord.async_command({"cleaningMode": 0})
    await hass.async_block_till_done()
    assert any(
        f["context"]["source"] == "reauth" for f in hass.config_entries.flow.async_progress()
    )
    await hass.config_entries.async_unload(entry.entry_id)


async def test_setup_errors(hass: HomeAssistant, cloud) -> None:
    cloud.async_login.side_effect = TclAuthError("x")
    entry = MockConfigEntry(domain=DOMAIN, unique_id="user@example.com", data=CREDS)
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR

    cloud.async_login.side_effect = TclApiError("x")
    entry2 = MockConfigEntry(domain=DOMAIN, unique_id="b@example.com", data=CREDS)
    entry2.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry2.entry_id)
    assert entry2.state is ConfigEntryState.SETUP_RETRY


async def test_error_dict_failure_not_fatal(hass: HomeAssistant, cloud, caplog) -> None:
    cloud.async_get_error_dict.side_effect = TclApiError("x")
    entry = await _setup(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data.errors == {}
    assert "error dictionary" in caplog.text
    await hass.config_entries.async_unload(entry.entry_id)
