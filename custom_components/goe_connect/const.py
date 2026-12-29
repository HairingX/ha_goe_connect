"""Constants for the go-e Connect integration."""

from typing import Final

DOMAIN: Final = "goe_connect"
MANUFACTURER: Final = "go-e"

CONF_UPDATE_INTERVAL: Final = "update_interval"
DEFAULT_UPDATE_INTERVAL: Final = 10
"""Seconds between two readings."""
MIN_UPDATE_INTERVAL: Final = 5
MAX_UPDATE_INTERVAL: Final = 300

NOTES_KEPT: Final = 50
"""How many values written down and tests a mapping keeps; the oldest give way."""

EVENTS_KEPT: Final = 50
"""How many changes and errors are kept until Home Assistant restarts."""
FIRMWARES_KEPT: Final = 10
"""How many new firmwares are kept with what they changed."""

CONF_INSTALLER: Final = "installer"
"""Whether what is for the electrician only can be set."""

LIVE: Final = "live"
"""The charger is followed: it sends each change by itself."""
POLLING: Final = "polling"
"""The charger is read at the interval."""

LIVE_RETRY_FIRST: Final = 10
"""Seconds until a live connection that could not be made is tried again; twice as long after
each try, as the charger is read meanwhile and needs no hurry."""
LIVE_RETRY_LONGEST: Final = 300
"""Seconds between two tries at most."""
