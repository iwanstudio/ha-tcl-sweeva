"""Shared pytest fixtures."""
import json
import sys
import time
from pathlib import Path

if sys.platform == "win32":  # Windows dev only: Proactor loop needs socketpair
    import pytest_socket

    pytest_socket.disable_socket = lambda *a, **k: None
    pytest_socket.socket_allow_hosts = lambda *a, **k: None

import jwt as pyjwt
import pytest

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Enable loading of custom integrations in all tests."""
    yield


@pytest.fixture
def load_fixture():
    """Return a loader for JSON files from tests/fixtures."""

    def _load(name: str):
        return json.loads((FIXTURES / name).read_text(encoding="utf-8"))

    return _load


@pytest.fixture
def make_jwt():
    """Return a builder of synthetic JWTs (dummy HS256 key, exp in the future)."""

    def _make(expires_in: int = 3600, **claims) -> str:
        claims.setdefault("exp", int(time.time()) + expires_in)
        return pyjwt.encode(claims, "test-key-not-secret-0123456789abcdef", algorithm="HS256")

    return _make


@pytest.fixture
def cloud(load_fixture):
    """Patch TclCloud everywhere with one AsyncMock-backed instance (no network)."""
    from unittest.mock import AsyncMock, MagicMock, patch

    from custom_components.tcl_sweeva.models import RobotInfo

    things = load_fixture("things.json")["data"]
    instance = MagicMock()
    instance.async_login = AsyncMock()
    instance.async_get_robots = AsyncMock(
        return_value=[RobotInfo.from_thing(t) for t in things if t["category"] == "RV"]
    )
    instance.async_get_shadow = AsyncMock(return_value=load_fixture("shadow_docked.json"))
    instance.async_get_run_log = AsyncMock(return_value=load_fixture("run_log.json")["data"])
    instance.async_get_error_dict = AsyncMock(return_value={1: {"code": "E1", "desc": "x"}})
    instance.async_set = AsyncMock()
    cls = MagicMock(return_value=instance)
    with (
        patch("custom_components.tcl_sweeva.TclCloud", cls),
        patch("custom_components.tcl_sweeva.config_flow.TclCloud", cls),
    ):
        yield instance
