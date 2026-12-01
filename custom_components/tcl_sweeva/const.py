"""Constants for the TCL Sweeva integration."""
from enum import IntEnum

DOMAIN = "tcl_sweeva"

LOGIN_URL = "https://pa.account.tcl.com/account/login?clientId=54148614"
CLOUD_URLS_URL = "https://prod-center.aws.tcljd.com/v3/global/cloud_url_get"
APP_ID = "wx6e1af3fa84fbe523"

CONF_SCAN_INTERVAL = "scan_interval"
DEFAULT_SCAN_INTERVAL = 30
MIN_SCAN_INTERVAL = 15

# Rated lifetime of consumables, in hours.
CONSUMABLE_LIFETIME_H = {"main": 300, "side": 200, "filter": 150}


class CleaningMode(IntEnum):
    """Values of the shadow `cleaningMode` field."""

    AUTO = 0
    SPOT = 1
    EDGE = 2
    DOCK = 3  # return to dock
    IDLE = 4  # pause / standby


class Suction(IntEnum):
    """Values of the shadow `suctionStrength` field."""

    QUIET = 0
    STANDARD = 1
    STRONG = 2
