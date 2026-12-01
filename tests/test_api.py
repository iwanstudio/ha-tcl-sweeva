"""Tests for the TCL Home cloud client (HTTP mocked with respx, fake boto3)."""
from __future__ import annotations

import hashlib
import io
import json
import time

import httpx
import pytest
import respx
from botocore.exceptions import ClientError

from custom_components.tcl_sweeva.api import TclApiError, TclAuthError, TclCloud
from custom_components.tcl_sweeva.const import APP_ID, CLOUD_URLS_URL, LOGIN_URL

CLOUD = "https://eu-api-prod.aws.tcljd.com"
COGNITO = "https://cognito-identity.eu-central-1.amazonaws.com/"


async def run_sync(fn, *args):
    return fn(*args)


class FakeIot:
    """Mimics the boto3 iot-data client methods the integration uses."""

    def __init__(self, shadow: dict | None = None) -> None:
        self.shadow = shadow or {"state": {"reported": {"charge": 80}}}
        self.published: list[dict] = []
        self.shadow_calls = 0
        self.fail_first_shadow_with: str | None = None
        self.always_fail_with: str | None = None

    def get_thing_shadow(self, thingName: str):
        self.shadow_calls += 1
        code = self.always_fail_with or (
            self.fail_first_shadow_with if self.shadow_calls == 1 else None
        )
        if code:
            raise ClientError({"Error": {"Code": code, "Message": "x"}}, "GetThingShadow")
        return {"payload": io.BytesIO(json.dumps(self.shadow).encode())}

    def publish(self, topic: str, qos: int, payload: str):
        self.published.append({"topic": topic, "qos": qos, "payload": payload})


@pytest.fixture
def iot():
    return FakeIot()


@pytest.fixture
def mock(load_fixture, make_jwt):
    """respx router with the whole login chain mocked."""
    with respx.mock(assert_all_called=False) as router:
        login = load_fixture("login_ok.json")
        login["token"] = make_jwt()
        login["refresh_token"] = make_jwt()
        refresh = load_fixture("refresh_tokens.json")
        refresh["data"]["saasToken"] = make_jwt(expiredDate=int(time.time() * 1000) + 3_600_000)
        refresh["data"]["cognitoToken"] = make_jwt(sub="eu-central-1:test-identity")
        cognito = load_fixture("cognito.json")
        cognito["Credentials"]["Expiration"] = int(time.time()) + 3600

        router.login = router.post(LOGIN_URL).respond(json=login)
        router.urls = router.post(CLOUD_URLS_URL).respond(json=load_fixture("cloud_urls.json"))
        router.refresh = router.post(f"{CLOUD}/v3/auth/refresh_tokens").respond(json=refresh)
        router.cognito = router.post(COGNITO).respond(json=cognito)
        router.things = router.post(f"{CLOUD}/v3/user/get_things").respond(
            json=load_fixture("things.json")
        )
        router.run_log = router.get(f"{CLOUD}/v3/device/run-log/get").respond(
            json=load_fixture("run_log.json")
        )
        router.errors = router.post(f"{CLOUD}/v3/thing/error-list").respond(
            json=load_fixture("error_list.json")
        )
        router.saas = refresh["data"]["saasToken"]
        yield router


@pytest.fixture
async def cloud(iot):
    async with httpx.AsyncClient() as http:
        yield TclCloud(
            http, "me@example.com", "secret", run_sync, iot_factory=lambda region, creds: iot
        )


def age_login(cloud) -> None:
    """Pretend the last full login happened long ago (past the cooldown)."""
    cloud._last_login_attempt -= 301


async def test_login_chain_ok(mock, cloud):
    await cloud.async_login()
    body = json.loads(mock.login.calls.last.request.content)
    assert body["password"] == hashlib.md5(b"secret").hexdigest()
    assert body["channel"] == "app"
    assert body["username"] == "me@example.com"
    assert json.loads(mock.refresh.calls.last.request.content)["appId"] == APP_ID
    assert cloud.username == "me@example.com"


async def test_login_bad_password(mock, cloud, load_fixture):
    mock.login.respond(json=load_fixture("login_bad.json"))
    with pytest.raises(TclAuthError):
        await cloud.async_login()


async def test_get_robots_filters_rv(mock, cloud):
    robots = await cloud.async_get_robots()
    assert [r.device_id for r in robots] == ["TESTDEVICE01"]
    assert robots[0].product_key == "TESTPRODUCTKEY01"
    assert robots[0].online is True


async def test_signed_headers(mock, cloud):
    await cloud.async_get_robots()
    h = mock.things.calls.last.request.headers
    assert h["accesstoken"] == mock.saas
    assert h["sign"] == hashlib.md5((h["timestamp"] + h["nonce"] + mock.saas).encode()).hexdigest()
    assert h["appversion"] == "5.4.1"
    assert h["thomeversion"] == "4.8.1"


async def test_get_shadow(mock, cloud):
    shadow = await cloud.async_get_shadow("TESTDEVICE01")
    assert shadow["state"]["reported"]["charge"] == 80


async def test_set_publishes_desired(mock, cloud, iot):
    await cloud.async_set("TESTDEVICE01", {"cleaningMode": 0})
    assert len(iot.published) == 1
    pub = iot.published[0]
    assert pub["topic"] == "$aws/things/TESTDEVICE01/shadow/update"
    assert pub["qos"] == 1
    assert json.loads(pub["payload"]) == {"state": {"desired": {"cleaningMode": 0}}}


async def test_expired_aws_creds_relogin_once(mock, cloud, iot):
    iot.fail_first_shadow_with = "ExpiredToken"
    await cloud.async_login()
    age_login(cloud)
    shadow = await cloud.async_get_shadow("TESTDEVICE01")
    assert shadow["state"]["reported"]["charge"] == 80
    assert mock.login.call_count == 2


async def test_persistent_aws_failure_raises_api_error(mock, cloud, iot):
    iot.always_fail_with = "ExpiredTokenException"
    await cloud.async_login()
    age_login(cloud)
    with pytest.raises(TclApiError):
        await cloud.async_get_shadow("TESTDEVICE01")
    assert mock.login.call_count == 2


async def test_http_401_relogin_once(mock, cloud, load_fixture):
    mock.things.side_effect = [
        httpx.Response(401, json={"code": 401}),
        httpx.Response(200, json=load_fixture("things.json")),
    ]
    await cloud.async_login()
    age_login(cloud)
    robots = await cloud.async_get_robots()
    assert len(robots) == 1
    assert mock.login.call_count == 2


async def test_near_expiry_saas_refreshes_without_login(mock, cloud):
    await cloud.async_login()
    cloud._saas_exp = time.time() + 10  # inside the 60 s margin
    await cloud.async_get_robots()
    assert mock.login.call_count == 1
    assert mock.refresh.call_count == 2


async def test_run_log_and_error_dict(mock, cloud):
    log = await cloud.async_get_run_log("TESTDEVICE01", "TESTPRODUCTKEY01")
    assert log["times"] == 9
    assert log["totalTime"] == 3696
    params = mock.run_log.calls.last.request.url.params
    assert params["device_id"] == "TESTDEVICE01"
    assert params["size"] == "20"
    errors = await cloud.async_get_error_dict("TESTPRODUCTKEY01")
    assert errors[10012]["code"] == "W12"
    assert "charging dock" in errors[10012]["desc"]


async def test_timeout_raises_api_error(mock, cloud):
    mock.things.side_effect = httpx.ReadTimeout("slow")
    with pytest.raises(TclApiError):
        await cloud.async_get_robots()


async def test_server_error_raises_api_error(mock, cloud):
    mock.things.respond(500, text="boom")
    with pytest.raises(TclApiError):
        await cloud.async_get_robots()


async def test_rejected_refresh_falls_back_to_login(mock, cloud):
    await cloud.async_login()
    cloud._saas_exp = time.time() + 10
    age_login(cloud)
    # second refresh call (inside the re-login) falls through to the default response
    mock.refresh.side_effect = [httpx.Response(401), mock.refresh.return_value]
    robots = await cloud.async_get_robots()
    assert len(robots) == 1
    assert mock.login.call_count == 2


async def test_rejected_cognito_falls_back_to_login(mock, cloud):
    await cloud.async_login()
    cloud._creds_exp = time.time() + 10
    age_login(cloud)
    mock.cognito.side_effect = [httpx.Response(403), mock.cognito.return_value]
    robots = await cloud.async_get_robots()
    assert len(robots) == 1
    assert mock.login.call_count == 2


async def test_permanent_access_denied_logs_in_once_per_cooldown(mock, cloud, iot):
    iot.always_fail_with = "AccessDeniedException"
    for _ in range(3):
        with pytest.raises(TclApiError):
            await cloud.async_get_shadow("TESTDEVICE01")
    assert mock.login.call_count == 1  # re-login blocked by the cooldown
    age_login(cloud)
    with pytest.raises(TclApiError):
        await cloud.async_get_shadow("TESTDEVICE01")
    assert mock.login.call_count == 2  # cooldown expired


async def test_failed_login_does_not_flood(mock, cloud):
    mock.urls.respond(500, text="boom")
    for _ in range(3):
        with pytest.raises(TclApiError):
            await cloud.async_get_robots()
    assert mock.login.call_count == 1


async def test_login_http_401_is_api_error_not_auth(mock, cloud):
    mock.login.respond(401, json={})
    with pytest.raises(TclApiError) as exc:
        await cloud.async_login()
    assert not isinstance(exc.value, TclAuthError)


async def test_malformed_login_response_is_api_error(mock, cloud):
    mock.login.respond(json={"status": 1, "user": {"username": "x"}})  # no token
    with pytest.raises(TclApiError):
        await cloud.async_login()


async def test_malformed_cloud_urls_is_api_error(mock, cloud):
    mock.urls.respond(json={"data": ["not", "a", "dict"]})
    with pytest.raises(TclApiError):
        await cloud.async_login()


async def test_malformed_shadow_is_api_error(mock, cloud, iot):
    iot.shadow = None
    iot.get_thing_shadow = lambda thingName: {"payload": io.BytesIO(b"not json")}
    with pytest.raises(TclApiError):
        await cloud.async_get_shadow("TESTDEVICE01")


def test_missing_or_zero_exp_uses_fallback_ttl():
    from custom_components.tcl_sweeva.api import _exp_or_default

    assert _exp_or_default({}, "exp") > time.time() + 3000
    assert _exp_or_default({"exp": 0}, "exp") > time.time() + 3000
    assert _exp_or_default({"exp": 5000000000}, "exp") == 5000000000


async def test_sso_token_without_exp_does_not_relogin_every_call(mock, cloud, load_fixture):
    import jwt as pyjwt

    login = load_fixture("login_ok.json")
    login["token"] = pyjwt.encode({"sub": "x"}, "test-key-not-secret-0123456789abcdef", "HS256")
    mock.login.respond(json=login)
    await cloud.async_login()
    await cloud.async_get_robots()
    await cloud.async_get_robots()
    assert mock.login.call_count == 1


def test_default_iot_factory_sets_timeouts(monkeypatch):
    import boto3

    from custom_components.tcl_sweeva import api

    captured = {}

    class _Sess:
        def __init__(self, **kw):
            pass

        def client(self, name, config=None):
            captured["config"] = config
            return object()

    monkeypatch.setattr(boto3.session, "Session", _Sess)
    api._default_iot_factory(
        "eu-central-1", {"AccessKeyId": "a", "SecretKey": "b", "SessionToken": "c"}
    )
    cfg = captured["config"]
    assert cfg.connect_timeout == 5
    assert cfg.read_timeout == 10
    assert cfg.retries["max_attempts"] == 2
