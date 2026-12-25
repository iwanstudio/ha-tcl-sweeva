"""Data models for devices and their shadow state."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .const import CleaningMode

_CLEANING_MODES = (CleaningMode.AUTO, CleaningMode.SPOT, CleaningMode.EDGE)


def _get(d: dict, *keys: str, default: Any = None) -> Any:
    """Return the first present key (lets camelCase and snake_case both work)."""
    for key in keys:
        if key in d and d[key] is not None:
            return d[key]
    return default


def _to_bool(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes")
    return bool(value)


@dataclass
class RobotInfo:
    """A robot as listed by the cloud (get_things)."""

    device_id: str
    product_key: str
    name: str
    firmware: str | None
    online: bool

    @property
    def supports_special_cleaning(self) -> bool:
        """Whether Spot and Edge are supported on this verified Sweeva 2000."""
        return (
            self.product_key == "iDMsV9cJBW6dZvZ7"
            and self.firmware == "V8-R82CT08-WFMV025.3.0.5"
        )

    @classmethod
    def from_thing(cls, d: dict) -> RobotInfo:
        device_id = _get(d, "deviceId", "device_id", default="")
        return cls(
            device_id=device_id,
            product_key=_get(d, "productKey", "product_key", default=""),
            name=_get(d, "nickName", "nick_name", "deviceName", "device_name", default=device_id),
            firmware=_get(d, "firmwareVersion", "firmware_version"),
            online=_to_bool(_get(d, "isOnline", "is_online", default=False)),
        )


@dataclass
class RobotState:
    """Reported shadow state of a robot."""

    cleaning_mode: int | None
    suction: int | None
    charging: bool
    battery: int | None
    clean_time_min: int | None
    error_codes: list[int] = field(default_factory=list)
    warning_codes: list[int] = field(default_factory=list)
    button_light: bool | None = None
    find_robot: bool = False
    odograph_left: int | None = None
    odograph_right: int | None = None
    brush_status: dict | None = None
    brush_status_ts: int | None = None

    @classmethod
    def from_shadow(cls, shadow: dict) -> RobotState:
        reported = (shadow.get("state") or {}).get("reported") or {}
        odo = reported.get("odographNum") or {}
        button_light = reported.get("buttonLight")

        brush_ts = None
        brush_meta = ((shadow.get("metadata") or {}).get("reported") or {}).get("brushStatus")
        if isinstance(brush_meta, dict):
            stamps = [
                v["timestamp"]
                for v in brush_meta.values()
                if isinstance(v, dict) and "timestamp" in v
            ]
            brush_ts = max(stamps) if stamps else None

        return cls(
            cleaning_mode=reported.get("cleaningMode"),
            suction=reported.get("suctionStrength"),
            charging=_to_bool(reported.get("onCharging", 0)),
            battery=reported.get("charge"),
            clean_time_min=reported.get("cleanTime"),
            error_codes=list(reported.get("errorCode") or []),
            warning_codes=list(reported.get("warningCode") or []),
            button_light=None if button_light is None else _to_bool(button_light),
            find_robot=_to_bool(reported.get("findRobot", 0)),
            odograph_left=odo.get("left"),
            odograph_right=odo.get("right"),
            brush_status=reported.get("brushStatus"),
            brush_status_ts=brush_ts,
        )

    @property
    def activity(self) -> str:
        """cleaning | returning | docked | paused | idle | error (error wins)."""
        if self.error_codes:
            return "error"
        if self.cleaning_mode in _CLEANING_MODES:
            return "cleaning"
        if self.charging:
            return "docked"
        if self.cleaning_mode == CleaningMode.DOCK:
            return "returning"
        if self.cleaning_mode == CleaningMode.IDLE:
            return "paused"
        return "idle"
