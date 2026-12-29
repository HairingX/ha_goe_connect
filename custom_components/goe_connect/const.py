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
