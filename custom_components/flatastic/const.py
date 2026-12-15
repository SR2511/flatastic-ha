"""Constants for the Flatastic integration."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "flatastic"

BASE_URL: Final = "https://api.flatastic-app.com/index.php/api"

# Headers copied from the Flatastic web client. The API is unofficial and only
# answers requests that look like the web client. If Flatastic raises the
# minimum client version, the client version can be changed in the options
# without waiting for a new release of this integration.
DEFAULT_CLIENT_VERSION: Final = "2.3.20"
API_VERSION: Final = "2.0.0"

# ---- config entry options ------------------------------------------------
CONF_SCAN_INTERVAL: Final = "scan_interval"  # minutes, chores + shopping list
CONF_CASH_INTERVAL: Final = "cash_interval"  # minutes, expenses
CONF_REMIND_COOLDOWN: Final = "remind_cooldown"  # minutes, 0 = off
CONF_CLIENT_VERSION: Final = "client_version"
CONF_PERSONS: Final = "persons"  # {flatastic user id: person entity id}

DEFAULT_SCAN_INTERVAL: Final = 3
MIN_SCAN_INTERVAL: Final = 1
MAX_SCAN_INTERVAL: Final = 60

DEFAULT_CASH_INTERVAL: Final = 30
MIN_CASH_INTERVAL: Final = 5
MAX_CASH_INTERVAL: Final = 720

DEFAULT_REMIND_COOLDOWN: Final = 30
MAX_REMIND_COOLDOWN: Final = 1440

# ---- actions ------------------------------------------------------------
SERVICE_COMPLETE_CHORE: Final = "complete_chore"
SERVICE_REMIND_CHORE: Final = "remind_chore"

ATTR_CHORE_ID: Final = "chore_id"
ATTR_COMPLETED_BY: Final = "completed_by"

# ---- chore states -------------------------------------------------------
STATE_OVERDUE: Final = "overdue"
STATE_UPCOMING: Final = "upcoming"
STATE_IF_NEEDED: Final = "if_needed"
STATE_UNSCHEDULED: Final = "unscheduled"
CHORE_STATES: Final = [STATE_OVERDUE, STATE_UPCOMING, STATE_IF_NEEDED, STATE_UNSCHEDULED]

# rotationTime of -1 marks a chore that is done "if needed" (no schedule).
ROTATION_IF_NEEDED: Final = -1
ROTATION_ONCE: Final = -2

# ---- events -------------------------------------------------------------
EVENT_TYPE_COMPLETED: Final = "completed"

# Source of the "who did it" information in a completion event.
SOURCE_HISTORY: Final = "history"  # read from /chores/history
SOURCE_HOME_ASSISTANT: Final = "home_assistant"
SOURCE_UNKNOWN: Final = "unknown"

# ---- repairs ------------------------------------------------------------
ISSUE_CLIENT_REJECTED: Final = "client_rejected"


def scan_interval(options: dict) -> timedelta:
    """Polling interval for chores and the shopping list."""
    return timedelta(minutes=int(options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)))


def cash_interval(options: dict) -> timedelta:
    """Polling interval for expenses and balances."""
    return timedelta(minutes=int(options.get(CONF_CASH_INTERVAL, DEFAULT_CASH_INTERVAL)))
