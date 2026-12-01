# TCL Sweeva Integration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** HACS custom integration `tcl_sweeva` that exposes TCL Sweeva robot vacuums from the TCL Home cloud in Home Assistant: control, last-cleaning history, consumables, errors.

**Architecture:** HA-independent cloud client (`api.py`: TCL login chain → AWS Cognito creds → AWS IoT shadow via boto3 in executor + signed REST) and pure-logic history/consumables tracker (`history.py`); one `DataUpdateCoordinator` per robot polls shadow every 30 s and run-log on cleaning end / hourly; entity platforms read coordinator data and send commands by publishing `{"state":{"desired":{…}}}`.

**Tech Stack:** Python 3.13, Home Assistant custom integration, httpx (HA client), boto3, PyJWT, pytest + pytest-homeassistant-custom-component + respx.

**Spec:** `docs/superpowers/specs/2026-12-01-tcl-sweeva-design.md` (read it; the API reference and live-test results there are authoritative).

## Global Constraints

- Domain `tcl_sweeva`; repo `iwanstudio/ha-tcl-sweeva`; `iot_class: cloud_polling`; `config_flow: true`; `codeowners: ["@iwanstudio"]`.
- `manifest.json` requirements: `boto3>=1.34`, `PyJWT>=2.8`. `hacs.json`: `{"name": "TCL Sweeva", "homeassistant": "2025.1.0", "render_readme": true}`.
- Login constants verbatim: `LOGIN_URL = "https://pa.account.tcl.com/account/login?clientId=54148614"`, `CLOUD_URLS_URL = "https://prod-center.aws.tcljd.com/v3/global/cloud_url_get"`, `APP_ID = "wx6e1af3fa84fbe523"`; login headers/body exactly as `spike/spike.py` (`clientVersion "4.8.1"`, `th_appbulid "830"`); signed headers `appversion "5.4.1"`, `thomeversion "4.8.1"`, `sign = md5(timestamp_ms + nonce16 + saasToken)`.
- Only devices with `category == "RV"` are handled.
- `cleaningMode`: 0 auto, 1 spot, 2 edge, 3 return to dock, 4 pause/idle. `suctionStrength`: 0 quiet, 1 standard, 2 strong.
- Consumable lifetimes (hours): main brush 300, side brush 200, filter 150.
- Polling: state default 30 s (option, min 15 s); things list every 10 min; run-log on cleaning→not-cleaning transition, at setup, and every 60 min; error dictionary once per setup. Refresh 2 s after each command.
- All boto3 calls via `hass.async_add_executor_job`; never block the loop.
- Diagnostics and logs never contain password, tokens, AWS keys, e-mail; device IDs redacted in diagnostics.
- Translations: `en` primary, `pl` complete. README in English, MIT `LICENSE` with attribution line for nemesa/ha-tcl-home-unofficial-integration.
- Test fixtures anonymized: device id `TESTDEVICE01`, product key `TESTPRODUCTKEY01`.
- Commits end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Nothing is pushed or published without the owner's confirmation.

## Review Focus

- Robot offline (`isOnline == 0`) or shadow missing → entities `unavailable`, no exception spam. Test in Task 4.
- Tokens / AWS credentials expire during a long uptime → transparent re-login once, then `ConfigEntryAuthFailed` only on real auth failure. Test in Task 2 and Task 4.
- TCL cloud timeout / 5xx → `UpdateFailed`, last data kept, recovers next cycle. Test in Task 4.
- Unknown `cleaningMode`, `errorCode`, `warningCode` values → activity `idle`/"Code N", never KeyError. Test in Task 1 and Task 3.
- HA restarted mid-cleaning → last-cleaning program reported as `unknown`, never attributed to a wrong log entry. Test in Task 3.

---

### Task 1: Repo scaffold and shadow model

**Files:**
- Create: `custom_components/tcl_sweeva/__init__.py` (empty stub for now), `manifest.json`, `const.py`, `models.py`
- Create: `hacs.json`, `LICENSE`, `.gitignore`, `requirements_test.txt` (`pytest-homeassistant-custom-component`, `respx`, `boto3`, `PyJWT`), `pyproject.toml` (`[tool.pytest.ini_options] asyncio_mode = "auto"`, `testpaths = ["tests"]`)
- Create: `tests/__init__.py`, `tests/conftest.py` (enable custom integrations fixture), `tests/fixtures/shadow_docked.json` (copy of `spike/out/shadow_*.json` with id replaced), `tests/test_models.py`

**Interfaces:**
- Produces: `const.py`: `DOMAIN`, URLs, `APP_ID`, `CleaningMode(IntEnum)` {AUTO=0, SPOT=1, EDGE=2, DOCK=3, IDLE=4}, `Suction(IntEnum)` {QUIET=0, STANDARD=1, STRONG=2}, `CONSUMABLE_LIFETIME_H = {"main": 300, "side": 200, "filter": 150}`, `DEFAULT_SCAN_INTERVAL = 30`, `MIN_SCAN_INTERVAL = 15`.
- Produces: `models.py`:
  - `@dataclass RobotInfo(device_id: str, product_key: str, name: str, firmware: str | None, online: bool)`; `RobotInfo.from_thing(d: dict) -> RobotInfo` (accepts camelCase and snake_case keys like the spike's `g()`).
  - `@dataclass RobotState(cleaning_mode: int | None, suction: int | None, charging: bool, battery: int | None, clean_time_min: int | None, error_codes: list[int], warning_codes: list[int], button_light: bool | None, find_robot: bool, odograph_left: int | None, odograph_right: int | None, brush_status: dict | None, brush_status_ts: int | None)`; `RobotState.from_shadow(shadow: dict) -> RobotState` (reads `state.reported`, `brush_status_ts` from `metadata.reported.brushStatus.*.timestamp` max).
  - `RobotState.activity -> str` returning one of `"cleaning" | "returning" | "docked" | "paused" | "idle" | "error"`.

- [ ] **Step 1: Write failing tests** in `tests/test_models.py`:
  - `test_from_shadow_docked`: fixture → `cleaning_mode == 4`, `charging is True`, `battery == 100`, `suction == 1`, `odograph_left == 9`, `brush_status is None`, `activity == "docked"`.
  - `test_activity_table` (parametrized): (mode 0, charging False, errors []) → cleaning; (1,…)→cleaning; (2,…)→cleaning; (3,False,[])→returning; (4,True,[])→docked; (4,False,[])→paused; (0,False,[10])→error; (7,False,[])→idle; (None,False,[])→idle.
  - `test_from_thing_snake_and_camel`: both `{"deviceId":…, "isOnline":"1"}` and `{"device_id":…, "is_online":0}` parse; online is bool.
- [ ] **Step 2:** `pytest tests/test_models.py -v` → FAIL (ImportError).
- [ ] **Step 3:** Implement `const.py`, `models.py`, `manifest.json` (version `0.1.0`), scaffold files. Error wins over every other activity.
- [ ] **Step 4:** `pytest tests/test_models.py -v` → PASS.
- [ ] **Step 5:** Commit `feat: scaffold and shadow model`.

### Task 2: Cloud client

**Files:**
- Create: `custom_components/tcl_sweeva/api.py`, `tests/test_api.py`, `tests/fixtures/{login_ok.json, login_bad.json, cloud_urls.json, refresh_tokens.json, cognito.json, things.json, run_log.json, error_list.json}` (anonymized from `spike/out/`; JWTs in fixtures are synthetic, generated in conftest with PyJWT, `exp` in the future).

**Interfaces:**
- Consumes: `models.RobotInfo`, const URLs.
- Produces: `api.py`:
  - `class TclAuthError(Exception)`, `class TclApiError(Exception)`.
  - `class TclCloud(http: httpx.AsyncClient, username: str, password: str, run_sync: Callable[..., Awaitable[Any]], iot_factory: Callable[[str, dict], Any] | None = None)`. `run_sync(fn, *args)` is `hass.async_add_executor_job` in HA. `iot_factory(region, creds) -> boto3 iot-data client` (default builds boto3 session; tests inject a fake).
  - `async def async_login() -> None` – full chain steps 1–4; raises `TclAuthError` when login `status != 1`.
  - `async def async_get_robots() -> list[RobotInfo]` – `get_things`, filtered to `category == "RV"`.
  - `async def async_get_shadow(device_id: str) -> dict`
  - `async def async_set(device_id: str, desired: dict) -> None` – publish to `$aws/things/{id}/shadow/update`, qos 1.
  - `async def async_get_run_log(device_id: str, product_key: str, size: int = 20) -> dict` – returns `data` (`times`, `totalTime`, `logs`).
  - `async def async_get_error_dict(product_key: str) -> dict[int, dict]` – keyed by `errorNum`, value `{"code": "E1", "desc": …}`.
  - `country: str | None` property; `username` (account e-mail) used as unique id by config flow.
  - Token handling: before each call ensure tokens valid (JWT `exp` / saas `expiredDate`, AWS `Expiration`, with 60 s margin), refresh from the lowest needed step; on HTTP 401/signature error or boto3 `ExpiredToken`/`AccessDenied` → one full re-login and retry; second failure → `TclAuthError` if login failed, else `TclApiError`. Timeouts and non-200 → `TclApiError`.

- [ ] **Step 1: Write failing tests** (respx for HTTP, fake iot client recording calls):
  - `test_login_chain_ok`: all four endpoints mocked → `async_login()` succeeds; login request body has `password == md5("secret")` hex and `channel == "app"`; refresh request has `appId == APP_ID`.
  - `test_login_bad_password`: login returns `{"status": 0}` → `TclAuthError`.
  - `test_get_robots_filters_rv`: things fixture with one RV + one TV → one `RobotInfo(device_id="TESTDEVICE01")`.
  - `test_signed_headers`: captured request to `/v3/user/get_things` has `sign == md5(timestamp + nonce + saas)` and `accesstoken == saas`.
  - `test_set_publishes_desired`: `async_set("TESTDEVICE01", {"cleaningMode": 0})` → fake iot got `topic="$aws/things/TESTDEVICE01/shadow/update"`, `qos=1`, payload JSON `{"state":{"desired":{"cleaningMode":0}}}`.
  - `test_expired_aws_creds_relogin_once`: fake iot raises an `ExpiredToken` ClientError on first `get_thing_shadow` → client re-logs in and the retry succeeds; login endpoint called twice in total.
  - `test_run_log_and_error_dict`: run log returns `times == 9`, `totalTime == 3696`; error dict maps `10012 → {"code": "W12", …}`.
  - `test_timeout_raises_api_error`: respx side_effect `httpx.ReadTimeout` → `TclApiError`.
- [ ] **Step 2:** `pytest tests/test_api.py -v` → FAIL.
- [ ] **Step 3:** Implement `api.py` (port of `spike/spike.py` made async; MD5 via `hashlib`, JWT via `jwt.decode(..., options={"verify_signature": False})`).
- [ ] **Step 4:** `pytest tests/test_api.py -v` → PASS.
- [ ] **Step 5:** Commit `feat: TCL cloud client`.

### Task 3: History and consumables tracker

**Files:**
- Create: `custom_components/tcl_sweeva/history.py`, `tests/test_history.py`

**Interfaces:**
- Consumes: `const.CONSUMABLE_LIFETIME_H`, `models.RobotState`.
- Produces: `class HistoryTracker` (pure, serializable):
  - `HistoryTracker.from_dict(d: dict | None) -> HistoryTracker`, `to_dict() -> dict`.
  - `on_state(prev: RobotState | None, cur: RobotState, now: int) -> bool` – detects cleaning start (activity becomes `cleaning` from non-cleaning, with prev not None) and stores `pending_start = {"ts": now, "mode": cur.cleaning_mode, "suction": cur.suction}`; returns True when a cleaning just ended (activity left `cleaning`/`returning` to docked/paused/idle) → caller fetches run-log.
  - `on_run_log(data: dict) -> None` – adds `durationTime` of log ids not yet seen to `total_seconds` (first call ever: `total_seconds = data["totalTime"]`, all current ids marked seen); updates `last` = newest log `{"start": startTime, "duration_s": durationTime, "mode": …, "suction": …}`; mode/suction come from `pending_start` only if `abs(pending_start.ts - startTime) <= 120`, else `None` (unknown); `pending_start` cleared when matched. Also stores `times`.
  - `remaining_hours(part: str) -> float` (`part` in `"main" | "side" | "filter"`): `lifetime - (total_seconds - baseline[part]) / 3600`, may go negative (not clamped; sensor shows real overdue).
  - `reset(part: str) -> None` – `baseline[part] = total_seconds`.
  - `on_brush_status(brush: dict | None, ts: int | None) -> None` – if `ts` newer than `brush_ts_seen`: for each of `main`, `side`, `straine`→`filter` present, set `baseline[part] = total_seconds - (lifetime - value) * 3600`; remember `ts`.
  - Properties: `last: dict | None`, `times: int | None`, `total_seconds: int`.

- [ ] **Step 1: Write failing tests:**
  - `test_first_run_log_uses_cloud_total`: run_log fixture → `total_seconds == 3696`, `last["duration_s"] == 763`, `last["mode"] is None`.
  - `test_new_entry_accumulates`: then a log with new id, duration 600 → `total_seconds == 4296`; repeating the same payload does not double-count.
  - `test_mode_attributed_when_start_observed`: `on_state` docked→cleaning(mode 2, suction 0) at ts T; run-log newest `startTime == T+5` → `last["mode"] == 2`, `last["suction"] == 0`.
  - `test_mode_unknown_after_restart`: `on_state(None, cleaning, …)` returns False and sets no pending start; next new log → `last["mode"] is None`.
  - `test_cleaning_end_returns_true`: cleaning→returning → False; returning→docked → True; cleaning→paused → True.
  - `test_remaining_and_reset`: total 3696 → `remaining_hours("main") == pytest.approx(300 - 3696/3600)`; `reset("main")` → `300.0`.
  - `test_brush_status_adopted`: `on_brush_status({"main": 250, "side": 200, "straine": 150}, ts=100)` → `remaining_hours("main") == pytest.approx(250)`; same ts again → no change after accumulating 3600 s (remaining 249).
  - `test_roundtrip_dict`: `from_dict(t.to_dict())` equals behaviour.
- [ ] **Step 2:** run → FAIL. **Step 3:** implement. **Step 4:** run → PASS.
- [ ] **Step 5:** Commit `feat: history and consumables tracker`.

### Task 4: Setup, config flow, coordinator

**Files:**
- Create/modify: `custom_components/tcl_sweeva/__init__.py`, `config_flow.py`, `coordinator.py`, `entity.py`, `strings.json`, `translations/en.json`, `translations/pl.json`
- Test: `tests/test_config_flow.py`, `tests/test_coordinator.py`, `tests/test_init.py`

**Interfaces:**
- Consumes: `TclCloud`, `HistoryTracker`, `RobotState`, `RobotInfo`.
- Produces:
  - Config entry data `{"username", "password"}`, unique id = lowercase username; options `{"scan_interval": int}`.
  - `entry.runtime_data: SweevaData` dataclass `(cloud: TclCloud, coordinators: dict[str, SweevaCoordinator], errors: dict[int, dict])`.
  - `class SweevaCoordinator(DataUpdateCoordinator[SweevaSnapshot])` with `robot: RobotInfo`, `history: HistoryTracker`, `async def async_command(desired: dict) -> None` (calls `cloud.async_set`, then `async_request_refresh` after 2 s via `async_call_later`), `async def async_reset_consumable(part: str) -> None` (tracker reset + save).
  - `@dataclass SweevaSnapshot(state: RobotState | None, online: bool, history: HistoryTracker)`.
  - Store: `Store(hass, 1, f"{DOMAIN}.history.{device_id}")`, saved after every tracker change.
  - `class SweevaEntity(CoordinatorEntity[SweevaCoordinator])`: `has_entity_name = True`, `unique_id = f"{device_id}_{key}"`, `DeviceInfo(identifiers={(DOMAIN, device_id)}, manufacturer="TCL", model="Sweeva", name=robot.name, sw_version=firmware)`, `available` = coordinator success and `snapshot.online` and `snapshot.state is not None`.
  - Platforms: `vacuum, sensor, binary_sensor, button, switch, select`.

- [ ] **Step 1: Write failing tests:**
  - `test_flow_user_ok`: mocked `TclCloud.async_login` + `async_get_robots` (1 robot) → entry created, title = username.
  - `test_flow_invalid_auth`: `TclAuthError` → form error `invalid_auth`; `TclApiError` → `cannot_connect`; zero RV robots → abort `no_devices`.
  - `test_flow_duplicate_aborts`: same username twice → abort `already_configured`.
  - `test_reauth_updates_password`.
  - `test_options_scan_interval_min_15`: 10 → validation error.
  - `test_coordinator_update_ok`: shadow fixture → `snapshot.state.activity == "docked"`.
  - `test_coordinator_api_error_keeps_data`: second refresh raises `TclApiError` → `last_update_success is False`, `data` still the first snapshot.
  - `test_coordinator_auth_error_triggers_reauth`: `TclAuthError` → `ConfigEntryAuthFailed`.
  - `test_offline_robot_unavailable`: things `isOnline 0` → entity `available is False`.
  - `test_cleaning_end_fetches_run_log`: state sequence cleaning→docked → `async_get_run_log` called once more than at setup.
- [ ] **Step 2:** run → FAIL. **Step 3:** implement (things refreshed when `now - last_things >= 600`; run-log when tracker says ended or `>= 3600` s since last). **Step 4:** run → PASS.
- [ ] **Step 5:** Commit `feat: config flow and coordinator`.

### Task 5: Control entities (vacuum, select, switch, button)

**Files:**
- Create: `custom_components/tcl_sweeva/vacuum.py`, `select.py`, `switch.py`, `button.py`; add translation keys.
- Test: `tests/test_vacuum.py`, `tests/test_controls.py`

**Interfaces:**
- Consumes: `SweevaEntity`, `SweevaCoordinator.async_command`, `async_reset_consumable`.
- Produces entity keys (used in unique ids / translations): vacuum `vacuum`; select `suction`, `cleaning_mode`; switch `button_light`; buttons `locate`, `reset_main_brush`, `reset_side_brush`, `reset_filter`.

Behaviour (`StateVacuumEntity`, `VacuumActivity`): features START, PAUSE, STOP, RETURN_HOME, CLEAN_SPOT, FAN_SPEED, LOCATE, STATE. Fan speeds `["quiet", "standard", "strong"]`. Activity map from `RobotState.activity` (`idle`→IDLE). Commands: start → `{"cleaningMode": 0}`, pause/stop → `{"cleaningMode": 4}`, return_to_base → `{"cleaningMode": 3}`, clean_spot → `{"cleaningMode": 1}`, set_fan_speed → `{"suctionStrength": i}`, locate → `{"findRobot": 1}`. Select `cleaning_mode` options `["auto", "spot", "edge"]`: selecting starts that mode (`0/1/2`); current option = mode name when mode in 0–2 else `None`. Switch → `{"buttonLight": 0|1}`.

- [ ] **Step 1: Write failing tests** (parametrized service → expected `async_set` payload for every command above; vacuum state `docked` for fixture; fan_speed `standard`; select edge → `{"cleaningMode": 2}`; reset button → tracker remaining back to lifetime).
- [ ] **Step 2:** run → FAIL. **Step 3:** implement. **Step 4:** run → PASS.
- [ ] **Step 5:** Commit `feat: control entities`.

### Task 6: Sensors, binary sensors, diagnostics

**Files:**
- Create: `custom_components/tcl_sweeva/sensor.py`, `binary_sensor.py`, `diagnostics.py`; translations.
- Test: `tests/test_sensor.py`, `tests/test_diagnostics.py`

**Interfaces:** consumes `SweevaSnapshot`, `SweevaData.errors`.

Sensors (key → value, unit/class):
`battery` → `state.battery`, %, BATTERY · `last_clean_start` → `datetime` from `history.last.start`, TIMESTAMP · `last_clean_duration` → `duration_s/60` rounded 1, min, DURATION · `last_clean_mode` → ENUM `["auto","spot","edge","unknown"]` · `last_clean_suction` → ENUM `["quiet","standard","strong","unknown"]` · `clean_count` → `history.times`, TOTAL_INCREASING · `total_clean_time` → `total_seconds/3600` rounded 1, h, DURATION, TOTAL_INCREASING · `main_brush_left` / `side_brush_left` / `filter_left` → `remaining_hours` rounded 1, h, attribute `percent` (0–100 clamped) · `error` → description of first `error_codes` item, else `"ok"` · `warning` → same for `warning_codes` (value 1 → "Low battery"/"Niski poziom baterii"), else `"ok"` · `odograph_left`, `odograph_right` → diagnostic, disabled by default.
Error lookup order for value `v`: `errors[v]`, `errors[10000+v]`, `errors[1000+v]`, else `f"Code {v}"`; attribute `code` = TCL code like `"W12"`.
Binary sensors: `charging` (BATTERY_CHARGING) ← `state.charging`; `problem` (PROBLEM) ← `bool(error_codes)`.
Diagnostics: `async_redact_data` of entry data (`username`, `password`) + per robot shadow `reported`, tracker dict, robot info with `device_id` redacted.

- [ ] **Step 1: Write failing tests:** fixture snapshot → battery 100, clean_count 9, total_clean_time 1.0, last_clean_duration 12.7, last_clean_mode `unknown`; error 10012 → "Sweeva could not find the charging dock." with code W12; error 999 → "Code 999"; warning [1] → "Low battery"; odograph entities disabled by default; diagnostics output contains no `TESTDEVICE01`, no password, no token string.
- [ ] **Step 2:** run → FAIL. **Step 3:** implement. **Step 4:** run → PASS.
- [ ] **Step 5:** Commit `feat: sensors and diagnostics`.

### Task 7: Packaging, CI, docs, local install

**Files:**
- Create: `README.md`, `.github/workflows/validate.yml` (jobs: `home-assistant/actions/hassfest@master`, `hacs/action@main` with `category: integration`), `.github/workflows/tests.yml` (Python 3.13, `pip install -r requirements_test.txt`, `pytest`), `brand/icon.png` placeholder note in README if brands entry is required.

- [ ] **Step 1:** Write README (EN): what it is, tested only on Sweeva 2000 (RV2014B), install via HACS custom repository, configuration (TCL Home e-mail + password, Google/Apple sign-in unsupported), entity list, consumables logic, spot/edge untested, odograph meaning unknown, privacy (cloud polling), attribution to nemesa (MIT).
- [ ] **Step 2:** Run full suite `pytest -q` → all pass; run `python -m script.hassfest`-equivalent not available locally – rely on CI; locally verify `manifest.json` keys sorted (`domain`, `name` first, rest alphabetical) as hassfest requires.
- [ ] **Step 3:** Commit `chore: packaging, CI and README`.
- [ ] **Step 4 (owner decision, blocking):** ask owner how to install on their HA for the acceptance test (Samba/SSH copy of `custom_components/tcl_sweeva`, or make the repo public and add as HACS custom repository). Do it, restart HA, add the integration, then verify with the owner: vacuum state docked, battery, last cleaning sensors populated, start/pause/dock from HA move the robot.
- [ ] **Step 5 (owner confirmation, blocking):** only after the owner confirms the acceptance test: create GitHub repo, push, tag `v0.1.0`, `gh release create`, then prepare the `hacs/default` submission checklist (brands entry, topics, description) and ask before opening that PR.
