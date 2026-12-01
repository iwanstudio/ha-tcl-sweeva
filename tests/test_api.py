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


async def test_login_chain_ok(mock, cloud):
    await cloud.async_login()
    body = json.loads(mock.login.calls.last.request.content)
    assert body["password"] == hashlib.md5(b"secret").hexdigest()
    assert body["channel"] == "app"
    assert body["username"] == "me@example.com"
    assert json.loads(mock.refresh.calls.last.request.content)["appId"] == APP_ID
    assert cloud.country == "PL"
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
    shadow = await cloud.async_get_shadow("TESTDEVICE01")
    assert shadow["state"]["reported"]["charge"] == 80
    assert mock.login.call_count == 2


async def test_persistent_aws_failure_raises_api_error(mock, cloud, iot):
    iot.always_fail_with = "ExpiredTokenException"
    with pytest.raises(TclApiError):
        await cloud.async_get_shadow("TESTDEVICE01")
    assert mock.login.call_count == 2


async def test_http_401_relogin_once(mock, cloud, load_fixture):
    mock.things.side_effect = [
        httpx.Response(401, json={"code": 401}),
        httpx.Response(200, json=load_fixture("things.json")),
    ]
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
    # second refresh call (inside the re-login) falls through to the default response
    mock.refresh.side_effect = [httpx.Response(401), mock.refresh.return_value]
    robots = await cloud.async_get_robots()
    assert len(robots) == 1
    assert mock.login.call_count == 2


async def test_rejected_cognito_falls_back_to_login(mock, cloud):
    await cloud.async_login()
    cloud._creds_exp = time.time() + 10
    mock.cognito.side_effect = [httpx.Response(403), mock.cognito.return_value]
    robots = await cloud.async_get_robots()
    assert len(robots) == 1
    assert mock.login.call_count == 2
