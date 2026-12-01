"""HA-independent client for the TCL Home cloud (login chain, REST, AWS IoT shadow)."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import random
import string
import time
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
import jwt
from botocore.exceptions import BotoCoreError, ClientError

from .const import APP_ID, CLOUD_URLS_URL, LOGIN_URL
from .models import RobotInfo

_LOGGER = logging.getLogger(__name__)

REQUEST_TIMEOUT = 15
TOKEN_MARGIN = 60  # seconds before expiry at which tokens are renewed
_EXPIRED_AWS_CODES = {
    "ExpiredTokenException",
    "ExpiredToken",
    "UnrecognizedClientException",
    "AccessDeniedException",
    "ForbiddenException",
}
_JSON_HEADERS = {"user-agent": "Android", "content-type": "application/json; charset=UTF-8"}


class TclAuthError(Exception):
    """Credentials were rejected by the TCL cloud."""


class TclApiError(Exception):
    """The TCL cloud (or AWS IoT) could not be reached or returned an error."""


class _Expired(Exception):
    """Internal: a token was rejected; a full re-login may help."""


def _get(d: dict, *keys: str) -> Any:
    for key in keys:
        if d.get(key) is not None:
            return d[key]
    return None


def signed_headers(saas_token: str) -> dict[str, str]:
    """Headers for authenticated REST calls (sign = md5(timestamp + nonce + saas))."""
    ts = str(int(time.time() * 1000))
    nonce = "".join(random.choices(string.ascii_lowercase + string.digits, k=16))
    return {
        "platform": "android",
        "appversion": "5.4.1",
        "thomeversion": "4.8.1",
        "accesstoken": saas_token,
        "accept-language": "en",
        "timestamp": ts,
        "nonce": nonce,
        "sign": hashlib.md5((ts + nonce + saas_token).encode()).hexdigest(),
        **_JSON_HEADERS,
    }


def _claims(token: str) -> dict:
    try:
        return jwt.decode(token, options={"verify_signature": False})
    except jwt.PyJWTError as err:
        raise TclApiError("Malformed token received from TCL cloud") from err


def _epoch_seconds(value: Any) -> float:
    """Normalise epoch seconds or milliseconds to seconds."""
    value = float(value)
    return value / 1000 if value > 1e11 else value


def _default_iot_factory(region: str, creds: dict) -> Any:
    import boto3  # lazy: heavy import, runs in the executor

    return boto3.session.Session(
        region_name=region,
        aws_access_key_id=creds["AccessKeyId"],
        aws_secret_access_key=creds["SecretKey"],
        aws_session_token=creds["SessionToken"],
    ).client("iot-data")


class TclCloud:
    """Async TCL Home cloud client. Never logs credentials or tokens."""

    def __init__(
        self,
        http: httpx.AsyncClient,
        username: str,
        password: str,
        run_sync: Callable[..., Awaitable[Any]],
        iot_factory: Callable[[str, dict], Any] | None = None,
    ) -> None:
        self._http = http
        self.username = username
        self._password = password
        self._run_sync = run_sync
        self._iot_factory = iot_factory or _default_iot_factory
        self._lock = asyncio.Lock()
        self._reset()

    def _reset(self) -> None:
        self._user: dict = {}
        self._sso_token: str | None = None
        self._sso_exp = 0.0
        self._urls: dict = {}
        self._saas: str | None = None
        self._saas_exp = 0.0
        self._cognito: str | None = None
        self._cognito_exp = 0.0
        self._creds_exp = 0.0
        self._iot: Any = None

    @property
    def country(self) -> str | None:
        return _get(self._user, "countryAbbr", "country_abbr")

    # ------------------------------------------------------------------ HTTP

    async def _request(self, method: str, url: str, **kwargs: Any) -> Any:
        try:
            resp = await self._http.request(method, url, timeout=REQUEST_TIMEOUT, **kwargs)
        except httpx.HTTPError as err:
            raise TclApiError(f"Request to {httpx.URL(url).host} failed: {type(err).__name__}") from err
        if resp.status_code in (401, 403):
            raise _Expired
        if resp.status_code != 200:
            raise TclApiError(f"HTTP {resp.status_code} from {httpx.URL(url).host}")
        try:
            return resp.json()
        except ValueError as err:
            raise TclApiError("Invalid JSON from TCL cloud") from err

    # ----------------------------------------------------------------- login

    async def async_login(self) -> None:
        """Run the full login chain (steps 1-4)."""
        async with self._lock:
            await self._login()

    async def _login(self) -> None:
        self._reset()
        try:
            auth = await self._request(
                "POST",
                LOGIN_URL,
                json={
                    "equipment": 2,
                    "password": hashlib.md5(self._password.encode()).hexdigest(),
                    "osType": 1,
                    "username": self.username,
                    "clientVersion": "4.8.1",
                    "osVersion": "6.0",
                    "deviceModel": "AndroidAndroid SDK built for x86",
                    "captchaRule": 2,
                    "channel": "app",
                },
                headers={
                    "th_platform": "android",
                    "th_version": "4.8.1",
                    "th_appbulid": "830",
                    **_JSON_HEADERS,
                },
            )
        except _Expired as err:
            raise TclAuthError("Login rejected") from err
        if not isinstance(auth, dict) or auth.get("status") != 1:
            raise TclAuthError("Invalid username or password")
        self._user = auth.get("user") or {}
        self._sso_token = auth["token"]
        self._sso_exp = float(_claims(self._sso_token).get("exp", 0))

        try:
            urls = await self._request(
                "POST",
                CLOUD_URLS_URL,
                json={"ssoId": self._user["username"], "ssoToken": self._sso_token},
                headers=_JSON_HEADERS,
            )
        except _Expired as err:
            raise TclApiError("Cloud URL lookup rejected") from err
        self._urls = (urls or {}).get("data") or {}
        if not self._urls.get("cloud_url") or not self._urls.get("cloud_region"):
            raise TclApiError("Cloud URL lookup returned no endpoints")
        try:
            await self._refresh_tokens()
        except _Expired as err:
            raise TclApiError("Token refresh rejected right after login") from err

    async def _refresh_tokens(self) -> None:
        """Steps 3 + 4: saas/cognito tokens, then AWS credentials."""
        resp = await self._request(  # _Expired propagates to the caller
            "POST",
            f"{self._urls['cloud_url']}/v3/auth/refresh_tokens",
            json={
                "userId": self._user["username"],
                "ssoToken": self._sso_token,
                "appId": APP_ID,
            },
            headers=_JSON_HEADERS,
        )
        data = (resp or {}).get("data") or {}
        self._saas = _get(data, "saasToken", "saas_token")
        self._cognito = _get(data, "cognitoToken", "cognito_token")
        if not self._saas or not self._cognito:
            raise TclApiError("Token refresh returned no tokens")
        saas_claims = _claims(self._saas)
        self._saas_exp = _epoch_seconds(
            _get(saas_claims, "expiredDate", "exp") or time.time() + 3600
        )
        self._cognito_exp = _epoch_seconds(_claims(self._cognito).get("exp", 0))
        await self._refresh_credentials()

    async def _refresh_credentials(self) -> None:
        region = self._urls["cloud_region"]
        resp = await self._request(  # _Expired propagates to the caller
            "POST",
            f"https://cognito-identity.{region}.amazonaws.com/",
            json={
                "IdentityId": _claims(self._cognito)["sub"],
                "Logins": {"cognito-identity.amazonaws.com": self._cognito},
            },
            headers={
                "X-Amz-Target": "AWSCognitoIdentityService.GetCredentialsForIdentity",
                "content-type": "application/x-amz-json-1.1",
            },
        )
        creds = (resp or {}).get("Credentials")
        if not creds:
            raise TclApiError("AWS credential request returned no credentials")
        self._creds_exp = _epoch_seconds(creds["Expiration"])
        try:
            self._iot = await self._run_sync(self._iot_factory, region, creds)
        except (BotoCoreError, ClientError) as err:
            raise TclApiError("Could not create AWS IoT client") from err

    async def _ensure_tokens(self) -> None:
        """Make sure every token is valid, refreshing from the lowest needed step."""
        async with self._lock:
            horizon = time.time() + TOKEN_MARGIN
            if not self._saas or self._sso_exp < horizon:
                await self._login()
            else:
                try:
                    if self._saas_exp < horizon or self._cognito_exp < horizon:
                        await self._refresh_tokens()
                    elif self._creds_exp < horizon:
                        await self._refresh_credentials()
                except _Expired:
                    _LOGGER.debug("Token refresh rejected, logging in again")
                    await self._login()

    async def _call(self, op: Callable[[], Awaitable[Any]]) -> Any:
        """Run op with valid tokens; on a rejected token re-login once and retry."""
        await self._ensure_tokens()
        try:
            return await op()
        except _Expired:
            _LOGGER.debug("TCL cloud rejected a token, logging in again")
        async with self._lock:
            await self._login()
        try:
            return await op()
        except _Expired as err:
            raise TclApiError("TCL cloud rejected the session after re-login") from err

    # ------------------------------------------------------------ REST calls

    async def _rest(self, method: str, base: str, path: str, **kwargs: Any) -> Any:
        resp = await self._request(
            method,
            f"{self._urls[base]}{path}",
            headers=signed_headers(self._saas),
            **kwargs,
        )
        code = resp.get("code") if isinstance(resp, dict) else None
        if code in (401, 403):
            raise _Expired
        if code != 0:
            raise TclApiError(f"TCL cloud returned code {code} for {path}")
        return resp.get("data")

    async def async_get_robots(self) -> list[RobotInfo]:
        data = await self._call(
            lambda: self._rest("POST", "device_url", "/v3/user/get_things", json={})
        )
        return [
            RobotInfo.from_thing(t) for t in data or [] if t.get("category") == "RV"
        ]

    async def async_get_run_log(self, device_id: str, product_key: str, size: int = 20) -> dict:
        data = await self._call(
            lambda: self._rest(
                "GET",
                "device_url",
                "/v3/device/run-log/get",
                params={
                    "device_id": device_id,
                    "product_key": product_key,
                    "offset": 0,
                    "size": size,
                },
            )
        )
        return data or {}

    async def async_get_error_dict(self, product_key: str) -> dict[int, dict]:
        data = await self._call(
            lambda: self._rest(
                "POST", "device_url", "/v3/thing/error-list", json={"productKey": product_key}
            )
        )
        return {
            int(e["errorNum"]): {"code": e.get("errorCode"), "desc": e.get("errorDesc")}
            for e in data or []
            if "errorNum" in e
        }

    # ------------------------------------------------------------- AWS shadow

    async def _iot_call(self, fn: Callable[..., Any], *args: Any) -> Any:
        try:
            return await self._run_sync(fn, self._iot, *args)
        except ClientError as err:
            if err.response.get("Error", {}).get("Code") in _EXPIRED_AWS_CODES:
                raise _Expired from err
            raise TclApiError(f"AWS IoT error: {err.response.get('Error', {}).get('Code')}") from err
        except BotoCoreError as err:
            raise TclApiError(f"AWS IoT error: {type(err).__name__}") from err

    async def async_get_shadow(self, device_id: str) -> dict:
        def _read(iot: Any, thing: str) -> dict:
            resp = iot.get_thing_shadow(thingName=thing)
            return json.loads(resp["payload"].read().decode())

        return await self._call(lambda: self._iot_call(_read, device_id))

    async def async_set(self, device_id: str, desired: dict) -> None:
        def _publish(iot: Any, thing: str, payload: str) -> None:
            iot.publish(topic=f"$aws/things/{thing}/shadow/update", qos=1, payload=payload)

        payload = json.dumps({"state": {"desired": desired}})
        await self._call(lambda: self._iot_call(_publish, device_id, payload))
