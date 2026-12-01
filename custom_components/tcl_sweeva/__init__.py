"""TCL Sweeva robot vacuum integration."""
from __future__ import annotations

import logging
from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers.httpx_client import get_async_client
from homeassistant.helpers.storage import Store

from .api import TclApiError, TclAuthError, TclCloud
from .const import DOMAIN
from .coordinator import SweevaCoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.VACUUM,
    Platform.SELECT,
    Platform.SWITCH,
    Platform.BUTTON,
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
]


@dataclass
class SweevaData:
    """Runtime data of a config entry."""

    cloud: TclCloud
    coordinators: dict[str, SweevaCoordinator]
    errors: dict[int, dict]


type SweevaConfigEntry = ConfigEntry[SweevaData]


async def async_setup_entry(hass: HomeAssistant, entry: SweevaConfigEntry) -> bool:
    cloud = TclCloud(
        get_async_client(hass),
        entry.data[CONF_USERNAME],
        entry.data[CONF_PASSWORD],
        hass.async_add_executor_job,
    )
    try:
        await cloud.async_login()
        robots = await cloud.async_get_robots()
    except TclAuthError as err:
        raise ConfigEntryAuthFailed("TCL credentials were rejected") from err
    except TclApiError as err:
        raise ConfigEntryNotReady(f"TCL cloud unavailable: {err}") from err

    errors: dict[int, dict] = {}
    if robots:
        try:
            errors = await cloud.async_get_error_dict(robots[0].product_key)
        except (TclApiError, TclAuthError) as err:
            _LOGGER.warning("Could not load the error dictionary: %s", err)

    coordinators = {r.device_id: SweevaCoordinator(hass, entry, cloud, r) for r in robots}
    for coordinator in coordinators.values():
        await coordinator.async_config_entry_first_refresh()

    # Remember the device ids so async_remove_entry can delete their history stores.
    await Store(hass, 1, f"{DOMAIN}.devices.{entry.entry_id}").async_save(
        {"device_ids": list(coordinators)}
    )

    entry.runtime_data = SweevaData(cloud=cloud, coordinators=coordinators, errors=errors)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_options_updated(hass: HomeAssistant, entry: SweevaConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: SweevaConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: SweevaConfigEntry) -> None:
    """Delete the per-device history stores when the entry is removed."""
    devices = Store(hass, 1, f"{DOMAIN}.devices.{entry.entry_id}")
    data = await devices.async_load() or {}
    for device_id in data.get("device_ids", []):
        await Store(hass, 1, f"{DOMAIN}.history.{device_id}").async_remove()
    await devices.async_remove()
