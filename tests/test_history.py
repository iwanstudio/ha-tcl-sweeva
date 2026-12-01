"""Tests for the history and consumables tracker (pure logic, no hass)."""
import copy

import pytest

from custom_components.tcl_sweeva.history import HistoryTracker
from custom_components.tcl_sweeva.models import RobotState


def _state(mode=4, suction=1, charging=False, errors=None) -> RobotState:
    return RobotState(
        cleaning_mode=mode,
        suction=suction,
        charging=charging,
        battery=80,
        clean_time_min=0,
        error_codes=errors or [],
    )


CLEANING = _state(mode=2, suction=0)
RETURNING = _state(mode=3)
DOCKED = _state(mode=4, charging=True)
PAUSED = _state(mode=4)
IDLE = _state(mode=None)


@pytest.fixture
def run_log(load_fixture):
    return load_fixture("run_log.json")["data"]


def test_first_run_log_uses_cloud_total(run_log):
    t = HistoryTracker()
    t.on_run_log(run_log)
    assert t.total_seconds == 3696
    assert t.times == 9
    assert t.last["duration_s"] == 763
    assert t.last["start"] == 1796151146
    assert t.last["mode"] is None
    assert t.last["suction"] is None


def test_new_entry_accumulates(run_log):
    t = HistoryTracker()
    t.on_run_log(run_log)
    newer = copy.deepcopy(run_log)
    newer["times"] = 10
    newer["logs"].insert(
        0, {"startTime": 1796160000, "durationTime": 600, "id": "log99", "params": {}}
    )
    t.on_run_log(newer)
    assert t.total_seconds == 4296
    assert t.times == 10
    assert t.last["duration_s"] == 600
    t.on_run_log(newer)
    assert t.total_seconds == 4296


def test_last_unchanged_when_newest_id_same(run_log):
    t = HistoryTracker()
    t.on_run_log(run_log)
    t.on_state(DOCKED, CLEANING, 1796151140)  # pending start, never matched
    t.on_run_log(run_log)
    assert t.last["mode"] is None


def test_mode_attributed_when_start_observed(run_log):
    t = HistoryTracker()
    T = 1796160000
    t.on_run_log(run_log)
    assert t.on_state(DOCKED, CLEANING, T) is False
    newer = copy.deepcopy(run_log)
    newer["logs"].insert(0, {"startTime": T + 5, "durationTime": 300, "id": "log99"})
    t.on_run_log(newer)
    assert t.last["mode"] == 2
    assert t.last["suction"] == 0
    # pending start consumed: a later unmatched log is unknown
    later = copy.deepcopy(newer)
    later["logs"].insert(0, {"startTime": T + 5000, "durationTime": 60, "id": "log100"})
    t.on_run_log(later)
    assert t.last["mode"] is None


def test_mode_unknown_when_start_too_far(run_log):
    t = HistoryTracker()
    t.on_run_log(run_log)
    t.on_state(DOCKED, CLEANING, 1796160000)
    newer = copy.deepcopy(run_log)
    newer["logs"].insert(0, {"startTime": 1796160000 + 500, "durationTime": 5, "id": "x"})
    t.on_run_log(newer)
    assert t.last["mode"] is None


def test_mode_unknown_after_restart(run_log):
    t = HistoryTracker()
    t.on_run_log(run_log)
    assert t.on_state(None, CLEANING, 1796160000) is False
    newer = copy.deepcopy(run_log)
    newer["logs"].insert(0, {"startTime": 1796160002, "durationTime": 300, "id": "log99"})
    t.on_run_log(newer)
    assert t.last["mode"] is None


def test_cleaning_end_returns_true():
    t = HistoryTracker()
    assert t.on_state(CLEANING, RETURNING, 1) is False
    assert t.on_state(RETURNING, DOCKED, 2) is True
    assert t.on_state(CLEANING, PAUSED, 3) is True
    assert t.on_state(CLEANING, IDLE, 4) is True
    assert t.on_state(CLEANING, _state(mode=2, errors=[5]), 5) is False
    assert t.on_state(DOCKED, PAUSED, 6) is False


def test_remaining_and_reset(run_log):
    t = HistoryTracker()
    t.on_run_log(run_log)
    assert t.remaining_hours("main") == pytest.approx(300 - 3696 / 3600)
    assert t.remaining_hours("side") == pytest.approx(200 - 3696 / 3600)
    t.reset("main")
    assert t.remaining_hours("main") == pytest.approx(300.0)
    assert t.remaining_hours("filter") == pytest.approx(150 - 3696 / 3600)


def test_remaining_goes_negative():
    t = HistoryTracker()
    t.on_run_log({"times": 1, "totalTime": 151 * 3600, "logs": []})
    assert t.remaining_hours("filter") == pytest.approx(-1.0)


def test_brush_status_adopted(run_log):
    t = HistoryTracker()
    t.on_run_log(run_log)
    brush = {"main": 250, "side": 200, "straine": 150}
    t.on_brush_status(brush, ts=100)
    assert t.remaining_hours("main") == pytest.approx(250)
    assert t.remaining_hours("filter") == pytest.approx(150)
    newer = copy.deepcopy(run_log)
    newer["logs"].insert(0, {"startTime": 1796160000, "durationTime": 3600, "id": "log99"})
    t.on_run_log(newer)
    assert t.remaining_hours("main") == pytest.approx(249)
    t.on_brush_status(brush, ts=100)  # same ts: ignored
    assert t.remaining_hours("main") == pytest.approx(249)
    t.on_brush_status({"main": 100}, ts=200)  # newer ts: adopted, others kept
    assert t.remaining_hours("main") == pytest.approx(100)
    assert t.remaining_hours("side") == pytest.approx(199)


def test_brush_status_none_is_ignored():
    t = HistoryTracker()
    t.on_brush_status(None, ts=None)
    t.on_brush_status({"main": 10}, ts=None)
    assert t.remaining_hours("main") == pytest.approx(300)


def test_from_dict_none_is_fresh():
    t = HistoryTracker.from_dict(None)
    assert t.total_seconds == 0
    assert t.last is None
    assert t.times is None


def test_roundtrip_dict(run_log):
    t = HistoryTracker()
    t.on_run_log(run_log)
    t.on_state(DOCKED, CLEANING, 1796160000)
    t.on_brush_status({"main": 250}, ts=100)
    t.reset("side")
    t2 = HistoryTracker.from_dict(t.to_dict())
    assert t2.to_dict() == t.to_dict()
    assert t2.total_seconds == 3696
    assert t2.last == t.last
    assert t2.times == 9
    for part in ("main", "side", "filter"):
        assert t2.remaining_hours(part) == pytest.approx(t.remaining_hours(part))
    t2.on_run_log(run_log)  # seen ids survive: no double count
    assert t2.total_seconds == 3696
    t2.on_brush_status({"main": 1}, ts=100)  # brush_ts_seen survives
    assert t2.remaining_hours("main") == pytest.approx(t.remaining_hours("main"))
    newer = copy.deepcopy(run_log)
    newer["logs"].insert(0, {"startTime": 1796160003, "durationTime": 10, "id": "n"})
    t2.on_run_log(newer)  # pending start survives
    assert t2.last["mode"] == 2
    assert t2.last["suction"] == 0


def test_brush_before_first_seed_preserved(run_log):
    t = HistoryTracker()
    t.on_brush_status({"main": 250, "side": 180}, ts=100)
    t.on_run_log(run_log)
    assert t.total_seconds == 3696
    assert t.remaining_hours("main") == pytest.approx(250)
    assert t.remaining_hours("side") == pytest.approx(180)
    # untouched part counts the whole cloud total as wear
    assert t.remaining_hours("filter") == pytest.approx(150 - 3696 / 3600)


def test_empty_first_payload_seeds_once():
    t = HistoryTracker()
    t.on_run_log({"times": 0, "totalTime": 100, "logs": []})
    assert t.total_seconds == 100
    t.on_run_log(
        {
            "times": 2,
            "totalTime": 3696,
            "logs": [
                {"startTime": 2, "durationTime": 40, "id": "b"},
                {"startTime": 1, "durationTime": 60, "id": "a"},
            ],
        }
    )
    assert t.total_seconds == 200
    t2 = HistoryTracker.from_dict(t.to_dict())
    t2.on_run_log({"times": 2, "totalTime": 9999, "logs": []})
    assert t2.total_seconds == 200


def test_reset_before_first_seed_preserved(run_log):
    t = HistoryTracker()
    t.reset("main")
    t.on_run_log(run_log)
    assert t.remaining_hours("main") == pytest.approx(300.0)
    t2 = HistoryTracker.from_dict(t.to_dict())
    assert t2.remaining_hours("main") == pytest.approx(300.0)


def test_start_match_window_scales_with_scan_interval(run_log):
    def build():
        t = HistoryTracker()
        t.on_run_log(run_log)
        t.on_state(DOCKED, CLEANING, 1796160000)
        newer = copy.deepcopy(run_log)
        newer["logs"].insert(0, {"startTime": 1796160000 + 150, "durationTime": 5, "id": "w"})
        return t, newer

    t, newer = build()
    t.on_run_log(newer)  # default window 120 s: 150 s apart is unmatched
    assert t.last["mode"] is None
    t, newer = build()
    t.on_run_log(newer, scan_interval=120)  # window 180 s
    assert t.last["mode"] is not None


def _seg(start, dur, id_):
    return {"startTime": start, "durationTime": dur, "id": id_}


def _pause_split_tracker(run_log):
    t = HistoryTracker()
    t.on_run_log(run_log)
    T = 1796160000
    t.on_state(DOCKED, CLEANING_0_1, T)
    return t, T


CLEANING_0_1 = _state(mode=0, suction=1)


def test_pause_split_merged_incremental(run_log):
    t, T = _pause_split_tracker(run_log)
    a, b = _seg(T + 2, 25, "A"), _seg(T + 41, 46, "B")
    p1 = copy.deepcopy(run_log)
    p1["logs"].insert(0, a)
    t.on_run_log(p1)
    p2 = copy.deepcopy(p1)
    p2["logs"].insert(0, b)
    t.on_run_log(p2)
    assert t.last["start"] == T + 2
    assert t.last["duration_s"] == 71
    assert t.last["mode"] == 0
    assert t.last["suction"] == 1
    assert t.last["ids"] == ["A", "B"]


def test_pause_split_merged_batch(run_log):
    t, T = _pause_split_tracker(run_log)
    p = copy.deepcopy(run_log)
    p["logs"].insert(0, _seg(T + 2, 25, "A"))
    p["logs"].insert(0, _seg(T + 41, 46, "B"))
    t.on_run_log(p)
    assert t.last["start"] == T + 2
    assert t.last["duration_s"] == 71
    assert t.last["mode"] == 0
    assert t.last["suction"] == 1


def test_gap_over_300s_starts_new_session(run_log):
    t = HistoryTracker()
    t.on_run_log(run_log)
    T = 1796160000
    p = copy.deepcopy(run_log)
    p["logs"].insert(0, _seg(T, 25, "A"))
    p["logs"].insert(0, _seg(T + 25 + 301, 46, "B"))
    t.on_run_log(p)
    assert t.last["start"] == T + 326
    assert t.last["duration_s"] == 46
    assert t.last["mode"] is None


def test_old_last_dict_without_ids_loads(run_log):
    t = HistoryTracker()
    t.on_run_log(run_log)
    d = t.to_dict()
    d["last"] = {"start": 1796160000, "duration_s": 100, "mode": 2, "suction": 0}
    t2 = HistoryTracker.from_dict(d)
    p = copy.deepcopy(run_log)
    p["logs"].insert(0, _seg(1796160150, 20, "N"))
    t2.on_run_log(p)
    assert t2.last["start"] == 1796160000
    assert t2.last["duration_s"] == 120
    assert t2.last["mode"] == 2


def test_older_unseen_segment_does_not_modify_last(run_log):
    t = HistoryTracker()
    t.on_run_log(run_log)
    T = 1796160000
    p = copy.deepcopy(run_log)
    p["logs"].insert(0, _seg(T, 60, "A"))
    t.on_run_log(p)
    before = copy.deepcopy(t.last)
    total = t.total_seconds
    p2 = copy.deepcopy(p)
    p2["logs"].append(_seg(T - 1000, 30, "OLD"))
    t.on_run_log(p2)
    assert t.last == before
    assert t.total_seconds == total + 30
