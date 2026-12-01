"""Run history and consumables tracking (pure logic, serializable)."""
from __future__ import annotations

from typing import Any

from .const import CONSUMABLE_LIFETIME_H
from .models import RobotState

_START_MATCH_MIN_WINDOW_S = 120
_DEFAULT_SCAN_INTERVAL_S = 30
_MAX_SEEN_IDS = 200
MERGE_GAP_S = 300
_ACTIVE = ("cleaning", "returning")
_ENDED = ("docked", "paused", "idle")
# brushStatus key -> consumable part
_BRUSH_KEYS = {"main": "main", "side": "side", "straine": "filter"}


class HistoryTracker:
    """Accumulates cleaning time from the cloud run log and tracks consumables."""

    def __init__(self) -> None:
        self._total_seconds = 0
        self._times: int | None = None
        self._last: dict | None = None
        self._seen_ids: list[str] = []
        self._newest_id: str | None = None
        self._pending_start: dict | None = None
        self._baseline: dict[str, float] = {part: 0 for part in CONSUMABLE_LIFETIME_H}
        self._brush_ts_seen: int | None = None
        self._seeded = False
        self._explicit: set[str] = set()

    @property
    def last(self) -> dict | None:
        return self._last

    @property
    def times(self) -> int | None:
        return self._times

    @property
    def total_seconds(self) -> int:
        return self._total_seconds

    @classmethod
    def from_dict(cls, d: dict | None) -> HistoryTracker:
        tracker = cls()
        if not d:
            return tracker
        tracker._total_seconds = int(d.get("total_seconds", 0))
        tracker._times = d.get("times")
        last = d.get("last")
        if last is not None:
            last = dict(last)
            last.setdefault("ids", [])
            if "end" not in last:
                start = last.get("start")
                last["end"] = (
                    start + int(last.get("duration_s") or 0) if start is not None else None
                )
        tracker._last = last
        tracker._seen_ids = list(d.get("seen_ids", []))
        tracker._newest_id = d.get("newest_id")
        tracker._pending_start = d.get("pending_start")
        tracker._baseline.update(d.get("baseline") or {})
        tracker._brush_ts_seen = d.get("brush_ts_seen")
        tracker._seeded = bool(
            d.get("seeded", tracker._newest_id is not None or tracker._seen_ids)
        )
        tracker._explicit = set(d.get("explicit") or [])
        return tracker

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_seconds": self._total_seconds,
            "times": self._times,
            "last": self._last,
            "seen_ids": list(self._seen_ids),
            "newest_id": self._newest_id,
            "pending_start": self._pending_start,
            "baseline": dict(self._baseline),
            "brush_ts_seen": self._brush_ts_seen,
            "seeded": self._seeded,
            "explicit": sorted(self._explicit),
        }

    def on_state(self, prev: RobotState | None, cur: RobotState, now: int) -> bool:
        """Track state changes; True when a cleaning has just ended."""
        if prev is None:
            return False
        prev_act, cur_act = prev.activity, cur.activity
        if cur_act == "cleaning" and prev_act != "cleaning":
            self._pending_start = {"ts": now, "mode": cur.cleaning_mode, "suction": cur.suction}
        return prev_act in _ACTIVE and cur_act in _ENDED

    def on_run_log(self, data: dict, scan_interval: int = _DEFAULT_SCAN_INTERVAL_S) -> None:
        """Ingest the run-log payload (newest entry first).

        scan_interval (seconds) widens the window for matching a logged start to the
        state change we saw, since that change is only noticed once per poll.
        """
        logs = data.get("logs") or []
        new_logs: list[dict] = []
        if not self._seeded and data.get("totalTime") is not None:
            # Seed from the cloud total; keep explicitly-set baselines' remaining hours.
            new_total = int(data["totalTime"])
            delta = new_total - self._total_seconds
            for part in self._explicit:
                self._baseline[part] += delta
            self._total_seconds = new_total
            self._seeded = True
            self._seen_ids = [log["id"] for log in reversed(logs) if "id" in log]
            new_logs = [log for log in reversed(logs) if log.get("id") is not None]
        else:
            for log in reversed(logs):
                log_id = log.get("id")
                if log_id is None or log_id in self._seen_ids:
                    continue
                self._seen_ids.append(log_id)
                self._total_seconds += int(log.get("durationTime") or 0)
                new_logs.append(log)
        del self._seen_ids[:-_MAX_SEEN_IDS]

        if data.get("times") is not None:
            self._times = data["times"]

        if logs and logs[0].get("id") is not None:
            self._newest_id = logs[0]["id"]
        for log in new_logs:  # oldest -> newest
            self._add_segment(log, scan_interval)

    def _add_segment(self, log: dict, scan_interval: int) -> None:
        """Extend the current session with a segment, or start a new session."""
        start = log.get("startTime")
        duration = int(log.get("durationTime") or 0)
        end = start + duration if start is not None else None
        last = self._last
        if (
            last is not None
            and start is not None
            and last.get("start") is not None
            and start < last["start"]
        ):
            return  # older than the current session: counts in totals only
        if (
            last is not None
            and start is not None
            and last.get("end") is not None
            and start <= last["end"] + MERGE_GAP_S
        ):
            last["duration_s"] = int(last.get("duration_s") or 0) + duration
            last["ids"] = [*last.get("ids", []), log["id"]]
            last["end"] = max(end, last["end"])
            return
        mode = suction = None
        pending = self._pending_start
        if (
            pending is not None
            and start is not None
            and abs(pending["ts"] - start) <= max(_START_MATCH_MIN_WINDOW_S, scan_interval + 60)
        ):
            mode, suction = pending.get("mode"), pending.get("suction")
            self._pending_start = None
        self._last = {
            "start": start,
            "duration_s": log.get("durationTime"),
            "mode": mode,
            "suction": suction,
            "ids": [log["id"]],
            "end": end,
        }

    def remaining_hours(self, part: str) -> float:
        used_h = (self._total_seconds - self._baseline[part]) / 3600
        return CONSUMABLE_LIFETIME_H[part] - used_h

    def reset(self, part: str) -> None:
        self._baseline[part] = self._total_seconds
        self._explicit.add(part)

    def on_brush_status(self, brush: dict | None, ts: int | None) -> None:
        """Adopt the robot's own consumable counters when they are newer."""
        if not brush or ts is None:
            return
        if self._brush_ts_seen is not None and ts <= self._brush_ts_seen:
            return
        for key, part in _BRUSH_KEYS.items():
            value = brush.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                self._baseline[part] = (
                    self._total_seconds - (CONSUMABLE_LIFETIME_H[part] - value) * 3600
                )
                self._explicit.add(part)
        self._brush_ts_seen = ts
