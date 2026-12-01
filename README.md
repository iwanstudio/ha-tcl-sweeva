# TCL Sweeva for Home Assistant

Unofficial Home Assistant integration for the **TCL Sweeva** robot vacuum, using the TCL Home cloud (the same backend as the TCL Home app).

## Features

- Vacuum entity: start, pause, stop, return to dock, spot cleaning (unverified), locate, fan speed (quiet / standard / strong).
- Battery, charging and problem status.
- Cleaning mode (auto / spot / edge; spot and edge are unverified) and suction selectors, button light switch.
- Last cleaning details, cleaning counters and totals from the cloud run log.
- Consumable tracking (main brush, side brush, filter) with reset buttons.
- Error and warning descriptions from the TCL error dictionary.
- Re-authentication flow, adjustable update interval, diagnostics download (secrets redacted).
- English and Polish translations.

## Supported devices

Tested only on the **Sweeva 2000 (RV2014B)**. Other Sweeva models that appear as robot vacuums in the TCL Home app may work, but this is unverified.

## Installation

### HACS (custom repository)

1. In HACS open the three-dot menu, then **Custom repositories**.
2. Add `https://github.com/iwanstudio/ha-tcl-sweeva` with category **Integration**.
3. Install **TCL Sweeva** and restart Home Assistant.

### Manual

Copy the `custom_components/tcl_sweeva` folder into the `custom_components` directory of your Home Assistant configuration and restart.

## Configuration

Go to **Settings -> Devices & services -> Add integration -> TCL Sweeva** and enter the e-mail and password of your TCL Home account.

Accounts created with Google or Apple sign-in must first set a TCL password (for example via the password reset flow in the TCL Home app) and then use that password here.

The update interval can be changed in the integration options (default 30 s, minimum 15 s).

## Entities

| Platform | Entity | Notes |
| --- | --- | --- |
| vacuum | The device itself (named after the robot) | Start, pause, stop, return to dock, spot, locate, fan speed |
| select | Suction | Quiet / Standard / Strong |
| select | Cleaning mode | Auto / Spot / Edge |
| switch | Button light | |
| button | Locate | Makes the robot announce itself |
| button | Reset main brush / side brush / filter | Config category |
| sensor | Battery | % |
| sensor | Last clean start / duration / mode / suction | From the cloud run log |
| sensor | Clean count, Total clean time | Total in hours |
| sensor | Main brush / Side brush / Filter remaining | Hours, with a `percent` attribute |
| sensor | Error, Warning | Description of the first active code |
| sensor | Left / Right wheel odometer | Diagnostic, disabled by default |
| binary_sensor | Charging | |
| binary_sensor | Problem | On while an error code is active |

## How consumables are calculated

The robot does not report wear. The integration assumes rated lifetimes of **300 h** (main brush), **200 h** (side brush) and **150 h** (filter) and subtracts the cleaning time recorded in the TCL cloud since the last reset. The reset buttons start a new period. If the robot reports its consumable counters (not all firmware does), resets made in the TCL Home app are adopted automatically.

## Known limitations

- Cloud polling (30 s by default); the integration does not work without internet access or when the TCL cloud is down.
- Spot and edge cleaning modes are not yet verified on a real robot.
- The meaning of the wheel odometer values is unknown.
- No map support.

## Privacy

Your TCL Home e-mail and password are stored in the Home Assistant config entry. The integration talks only to TCL and AWS endpoints used by the TCL Home app. Diagnostics never contain your password, tokens, AWS keys or e-mail. The integration itself never logs credentials, tokens or device IDs; Home Assistant may show the config entry title (your e-mail) in its own messages.

## Credits

The login flow is adapted from [nemesa/ha-tcl-home-unofficial-integration](https://github.com/nemesa/ha-tcl-home-unofficial-integration) (MIT).

## Disclaimer

This project is not affiliated with, endorsed by or supported by TCL. Use at your own risk.

## License

MIT, see [LICENSE](LICENSE).

## Publishing checklist

For the maintainer:

- Set the GitHub repository description and topics: `home-assistant`, `hacs`, `tcl`, `robot-vacuum`, `sweeva`.
- Provide a brand icon according to the current HACS / Home Assistant brands requirements (neutral artwork, no TCL logo), then remove `ignore: brands` from `.github/workflows/validate.yml`.
- Create the first GitHub release `v0.1.0`, matching the version in `manifest.json`.
- Open a PR to `hacs/default` to list the integration.
