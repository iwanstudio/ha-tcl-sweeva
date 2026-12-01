"""Tests for the shadow / device models."""
import json
from pathlib import Path

import pytest

from custom_components.tcl_sweeva.models import RobotInfo, RobotState

FIXTURES = Path(__file__).parent / "fixtures"


def test_from_shadow_docked():
    shadow = json.loads((FIXTURES / "shadow_docked.json").read_text())
    state = RobotState.from_shadow(shadow)
    assert state.cleaning_mode == 4
    assert state.charging is True
    assert state.battery == 100
    assert state.suction == 1
    assert state.odograph_left == 9
    assert state.brush_status is None
    assert state.activity == "docked"


def _state(mode, charging, errors):
    return RobotState.from_shadow(
        {
            "state": {
                "reported": {
                    "cleaningMode": mode,
                    "onCharging": int(charging),
                    "errorCode": errors,
                }
            }
        }
    )


@pytest.mark.parametrize(
    ("mode", "charging", "errors", "expected"),
    [
        (0, False, [], "cleaning"),
        (1, False, [], "cleaning"),
        (2, False, [], "cleaning"),
        (3, False, [], "returning"),
        (4, True, [], "docked"),
        (4, False, [], "paused"),
        (0, False, [10], "error"),
        (7, False, [], "idle"),
        (None, False, [], "idle"),
    ],
)
def test_activity_table(mode, charging, errors, expected):
    assert _state(mode, charging, errors).activity == expected


def test_from_shadow_brush_status():
    shadow = {
        "state": {
            "reported": {"brushStatus": {"main": 280, "side": 190, "straine": 140}}
        },
        "metadata": {
            "reported": {
                "brushStatus": {
                    "main": {"timestamp": 100},
                    "side": {"timestamp": 300},
                    "straine": {"timestamp": 200},
                }
            }
        },
    }
    state = RobotState.from_shadow(shadow)
    assert state.brush_status == {"main": 280, "side": 190, "straine": 140}
    assert state.brush_status_ts == 300


def test_from_thing_snake_and_camel():
    camel = RobotInfo.from_thing(
        {
            "deviceId": "TESTDEVICE01",
            "productKey": "TESTPRODUCTKEY01",
            "nickName": "Sweeva",
            "firmwareVersion": "1.2.3",
            "isOnline": "1",
        }
    )
    assert camel.device_id == "TESTDEVICE01"
    assert camel.product_key == "TESTPRODUCTKEY01"
    assert camel.name == "Sweeva"
    assert camel.firmware == "1.2.3"
    assert camel.online is True

    snake = RobotInfo.from_thing(
        {"device_id": "TESTDEVICE01", "product_key": "TESTPRODUCTKEY01", "is_online": 0}
    )
    assert snake.device_id == "TESTDEVICE01"
    assert snake.online is False
    assert isinstance(snake.online, bool)
