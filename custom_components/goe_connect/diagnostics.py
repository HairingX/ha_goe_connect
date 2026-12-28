"""All a charger tells, without what is private."""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timedelta
from enum import Enum
from typing import Any, cast

import goe_connect
from goe_connect import GoeError, redact, unnamed
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant

from .coordinator import GoeConfigEntry, new_charger
from .mapping import async_load_mapping

REDACTED = "**REDACTED**"
IDENTITY = ("serial", "name")
"""What of the state names the charger or its owner."""


def _plain(value: object) -> object:
    """`value` as JSON can hold it, an enumeration by its name."""
    match value:
        case Enum():
            return value.name.lower()
        case datetime():
            return value.isoformat()
        case timedelta():
            return value.total_seconds()
        case dict():
            return {key: _plain(item) for key, item in cast(dict[str, object], value).items()}
        case tuple() | list():
            return [_plain(item) for item in cast(list[object], value)]
        case _:
            return value


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: GoeConfigEntry
) -> dict[str, Any]:
    """Every value the charger has now, how it is understood, and what its owner found out.

    The unique id is left out: it is the charger's serial number. A charger that could not be set
    up is asked too, as that is when the file is needed most.
    """
    found: dict[str, Any] = {
        "library": goe_connect.__version__,
        "entry": {
            "version": entry.version,
            "minor_version": entry.minor_version,
            "state": entry.state.value,
            "data": {key: REDACTED if key == CONF_HOST else value for key, value in entry.data.items()},
            "options": dict(entry.options),
        },
        "mapping": await async_load_mapping(hass, entry.entry_id),
    }
    if entry.state is ConfigEntryState.LOADED:
        coordinator = entry.runtime_data
        reading = coordinator.data
        found |= {
            "last_update_success": coordinator.last_update_success,
            "status": _plain(reading.status),
            "car_connected": reading.car_connected,
            "state": {key: REDACTED if key in IDENTITY and value is not None else _plain(value)
                      for key, value in asdict(reading.state).items()},
        }
    try:
        raw = await new_charger(hass, entry.data[CONF_HOST]).read_everything()
    except GoeError as err:
        return found | {"values": None, "error": type(err).__name__}
    return found | {"values": redact(raw), "not_named_by_go_e": list(unnamed(raw))}
