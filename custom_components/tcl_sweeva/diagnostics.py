"""Diagnostics for TCL Sweeva."""
from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from . import SweevaConfigEntry

TO_REDACT = {"username", "password", "device_id", "product_key", "name"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: SweevaConfigEntry
) -> dict[str, Any]:
    """Return diagnostics; robots are a list so device ids are never keys."""
    robots = []
    for coordinator in entry.runtime_data.coordinators.values():
        snapshot = coordinator.data
        robots.append(
            {
                "robot": async_redact_data(asdict(coordinator.robot), TO_REDACT),
                "online": snapshot.online if snapshot else None,
                "shadow_reported": (
                    asdict(snapshot.state) if snapshot and snapshot.state else None
                ),
                "history": coordinator.history.to_dict(),
            }
        )
    return {
        "entry": async_redact_data(dict(entry.data), TO_REDACT),
        "options": dict(entry.options),
        "error_dictionary_size": len(entry.runtime_data.errors),
        "robots": robots,
    }
