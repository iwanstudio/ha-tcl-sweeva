"""Data update coordinator for a single TCL Sweeva robot."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import TclApiError, TclAuthError, TclCloud
from .const import CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL, DOMAIN
from .history import HistoryTracker
from .models import RobotInfo, RobotState

_LOGGER = logging.getLogger(__name__)

THINGS_INTERVAL = 600  # seconds between get_things refreshes
RUN_LOG_INTERVAL = 3600  # seconds between periodic run-log fetches
COMMAND_REFRESH_DELAY = 2  # seconds


@dataclass
class SweevaSnapshot:
    """What entities read from the coordinator."""

    state: RobotState | None
    online: bool
    history: HistoryTracker


class SweevaCoordinator(DataUpdateCoordinator[SweevaSnapshot]):
    """Polls the shadow of one robot and maintains its history."""

    config_entry: ConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        cloud: TclCloud,
        robot: RobotInfo,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {robot.device_id}",
            update_interval=timedelta(
                seconds=entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
            ),
        )
        self.cloud = cloud
        self.robot = robot
        self.history = HistoryTracker()
        self._store: Store = Store(hass, 1, f"{DOMAIN}.history.{robot.device_id}")
        self._saved: dict | None = None
        self._state: RobotState | None = None
        self._last_things = time.time()  # robot info was just fetched at setup
        self._last_run_log: float | None = None
        self._refresh_cancel: CALLBACK_TYPE | None = None

    async def _async_setup(self) -> None:
        stored = await self._store.async_load()
        self.history = HistoryTracker.from_dict(stored)
        self._saved = self.history.to_dict()

    async def _async_save_if_changed(self) -> None:
        current = self.history.to_dict()
        if current != self._saved:
            await self._store.async_save(current)
            self._saved = current

    async def _async_refresh_robot(self, now: float) -> None:
        robots = await self.cloud.async_get_robots()
        self._last_things = now
        found = next((r for r in robots if r.device_id == self.robot.device_id), None)
        if found is None:
            self.robot = replace(self.robot, online=False)
        else:
            self.robot = found

    async def _async_fetch_run_log(self, now: float) -> None:
        data = await self.cloud.async_get_run_log(
            self.robot.device_id, self.robot.product_key
        )
        self.history.on_run_log(data)
        self._last_run_log = now

    async def _async_update_data(self) -> SweevaSnapshot:
        now = time.time()
        first = self._last_run_log is None
        try:
            if not first and now - self._last_things >= THINGS_INTERVAL:
                await self._async_refresh_robot(now)
            shadow = await self.cloud.async_get_shadow(self.robot.device_id)
            state = RobotState.from_shadow(shadow)
            prev = self._state

            if first:  # seed the tracker before adopting the robot's own counters
                await self._async_fetch_run_log(now)
            self.history.on_brush_status(state.brush_status, state.brush_status_ts)
            ended = self.history.on_state(prev, state, int(now))
            if not first and (
                ended or now - (self._last_run_log or 0) >= RUN_LOG_INTERVAL
            ):
                await self._async_fetch_run_log(now)
            await self._async_save_if_changed()
        except TclAuthError as err:
            raise ConfigEntryAuthFailed("TCL credentials were rejected") from err
        except TclApiError as err:
            raise UpdateFailed(f"TCL cloud error: {err}") from err

        self._state = state
        return SweevaSnapshot(state=state, online=self.robot.online, history=self.history)

    async def async_command(self, desired: dict) -> None:
        """Send a desired state, then refresh shortly after."""
        try:
            await self.cloud.async_set(self.robot.device_id, desired)
        except TclAuthError as err:
            # Reauth only starts automatically from setup/refresh paths.
            self.config_entry.async_start_reauth(self.hass)
            raise HomeAssistantError("TCL credentials were rejected") from err
        except TclApiError as err:
            raise HomeAssistantError(f"Command failed: {err}") from err
        if self._refresh_cancel is not None:
            self._refresh_cancel()
        self._refresh_cancel = async_call_later(
            self.hass, COMMAND_REFRESH_DELAY, self._async_delayed_refresh
        )

    @callback
    def _async_delayed_refresh(self, _now: datetime) -> None:
        self._refresh_cancel = None
        self.hass.async_create_task(self.async_request_refresh())

    async def async_reset_consumable(self, part: str) -> None:
        self.history.reset(part)
        await self._async_save_if_changed()
        self.async_set_updated_data(
            SweevaSnapshot(
                state=self._state, online=self.robot.online, history=self.history
            )
        )

    async def async_shutdown(self) -> None:
        if self._refresh_cancel is not None:
            self._refresh_cancel()
            self._refresh_cancel = None
        await super().async_shutdown()
