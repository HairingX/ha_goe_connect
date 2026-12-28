"""All a charger tells, without what is private."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict
from datetime import datetime, timedelta
from enum import Enum
from typing import Any, cast

import goe_connect
from goe_connect import (
    GoeError,
    forms,
    lacking,
    not_understood,
    redact,
    scrub,
    secrets,
    unnamed,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant

from .coordinator import GoeConfigEntry, new_charger
from .history import async_changed_since, async_load_firmwares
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
    events: list[dict[str, Any]] = []
    last: Mapping[str, object] | None = None
    found: dict[str, Any] = {
        "library": goe_connect.__version__,
        "entry": {
            "version": entry.version,
            "minor_version": entry.minor_version,
            "state": entry.state.value,
            "reason": entry.error_reason_translation_key,
            "data": {key: REDACTED if key == CONF_HOST else value for key, value in entry.data.items()},
            "options": dict(entry.options),
        },
        "mapping": await async_load_mapping(hass, entry.entry_id),
        "firmware_changes": await async_load_firmwares(hass, entry.entry_id),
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
        events, last = coordinator.events.all(), reading.values
    charger = new_charger(hass, entry.data[CONF_HOST])
    problems: dict[str, str] = {}
    try:
        await charger.update()
    except GoeError as err:
        problems["reading"] = f"{type(err).__name__}: {err}"
    try:
        raw, now = await charger.read_everything(), True
    except GoeError as err:
        problems["reading_everything"] = f"{type(err).__name__}: {err}"
        raw, now = last, False
    found["problems_now"] = problems
    if raw is None:
        return found | {"values": None}
    # A firmware that no longer gives the serial number where it was must not give it away elsewhere.
    known = {"sse": entry.unique_id, **raw}
    private, shared, shapes = secrets(known), redact(known), forms(raw)
    return found | {
        "events": [event | ({"error": scrub(event["error"], private)} if "error" in event else {})
                   for event in events],
        "values_from": "now" if now else "the last reading, which has only what is used",
        "values": {key: shared[key] for key in raw},
        "forms_of_what_is_private": {
            key: shapes[key] for key in raw if shared[key] == REDACTED},
        "changed_since_the_firmware_before": await async_changed_since(
            hass, entry.entry_id, raw) if now else None,
        "not_named_by_go_e": list(unnamed(raw)),
        "not_understood": not_understood(raw),
        "not_on_this_charger": list(lacking(raw)),
    }
