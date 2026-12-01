"""Constants for the SWBNO water integration."""

from __future__ import annotations

from datetime import timedelta
import hashlib
import re

DOMAIN = "swbno"
CONF_ACCOUNT_NUMBER = "account_number"

UPDATE_INTERVAL = timedelta(hours=1)
# Each refresh re-imports this many days before the newest statistic so
# late or corrected readings replace earlier values.
REFRESH_DAYS = 7

DEVICE_NAME = "SWBNO water"
MANUFACTURER = "Sewerage & Water Board of New Orleans"
STATISTIC_NAME = "SWBNO water consumption"

ACCOUNT_NUMBER_RE = re.compile(r"^\d+(?:-\d+)*$")


def account_key(account_number: str) -> str:
    """Return a stable identifier that does not expose the account number."""
    return hashlib.sha256(account_number.encode()).hexdigest()[:12]


def consumption_statistic_id(account_number: str) -> str:
    """Return the external statistic ID used for the Energy dashboard."""
    return f"{DOMAIN}:water_consumption_{account_key(account_number)}"
