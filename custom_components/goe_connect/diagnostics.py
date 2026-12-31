"""All a charger tells, without what is private."""

from __future__ import annotations

from asyncio import sleep
from collections.abc import Mapping
from dataclasses import asdict
from datetime import datetime, timedelta
from enum import Enum
from typing import Any, cast

import goe_connect
from goe_connect import (
    Charger,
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
from homeassistant.const import CONF_HOST, CONF_PASSWORD
from homeassistant.core import HomeAssistant

from .const import LIVE, POLLING
from .coordinator import GoeConfigEntry, GoeCoordinator, new_charger
from .history import async_changed_since, async_load_firmwares
from .mapping import async_load_mapping
from .tariffs import tariffs_of

REDACTED = "**REDACTED**"
COMPARE_AGAIN = 3.0
"""Seconds between the two times the live connection's values are compared with those asked for:
a value that differs both times was not sent when it changed."""
SHOWN_LIVE = ("cy", "ule", "ula", "ulu", "tssi")
"""The country, its limit for an uneven load of the phases, and how often the clock is set."""

PRICE_LIST = "awpl"
"""The charger's own list of prices, which it plans by. It only sends it, and does not answer with
it over HTTP. Prices of a public tariff, so nothing private."""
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


def _connection(coordinator: GoeCoordinator) -> dict[str, Any]:
    """How the charger is followed, and what its live connection was seen to do: counts, seconds
    and the names of values, never a value."""
    live = coordinator.live
    told: dict[str, Any] = {
        "kind": LIVE if coordinator.charger.live else POLLING,
        "password_given": live is not None,
        "not_live_because": coordinator.not_live_because,
    }
    if live is not None:
        told |= {
            "password_refused": coordinator.password_refused,
            "connected": live.ready,
            "connections": live.connections,
            "lacks": list(coordinator.charger.live_lacks),
            "did_not_send": list(coordinator.charger.live_differs),
            "sent_late": list(coordinator.charger.live_behind),
            "longest_silence": round(live.longest_silence, 3),
            "frames_not_understood": live.not_understood,
            "writes_answered": live.writes_answered,
            "writes_answered_around": live.writes_answered_around,
            "writes_unanswered": live.writes_unanswered,
            "full_status": list(live.full_status_keys),
        }
    return told


def _differing(asked: Mapping[str, object], followed: Mapping[str, object]) -> set[str]:
    """The names of the values both connections have, and not the same."""
    return {name for name, value in asked.items() if name in followed and followed[name] != value}


async def _compared(
    coordinator: GoeCoordinator, asked: Charger, raw: Mapping[str, object]
) -> dict[str, Any]:
    """What the two connections do not agree on, when both are up: names, never a value, but
    for the list of prices the charger only sends.

    A value that changes all the time differs once by chance. One that differs twice, some
    seconds apart, is taken to be one whose changes the charger does not send.
    """
    live = coordinator.live
    if live is None or not live.ready:
        return {}
    followed = await live.read()
    names = set(followed)
    told: dict[str, Any] = {
        "only_over_http": sorted(set(raw) - names),
        "only_live": sorted(names - set(raw)),
        "live_but_not_in_the_full_status": sorted(names - set(live.full_status_keys)),
    }
    # What only comes live and is not private. Every other name is told without its value.
    told["values_only_live"] = {
        name: _plain(followed[name]) for name in SHOWN_LIVE if name in followed}
    if PRICE_LIST in followed:
        # As the charger sent it: when it ends tells whether it has the next day's prices yet.
        told["price_list"] = _plain(followed[PRICE_LIST])
    differing = _differing(raw, followed)
    await sleep(COMPARE_AGAIN)
    try:
        again = await asked.read_everything()
        followed = await live.read()
    except GoeError as err:
        return told | {"differs_from_http_both_times": f"{type(err).__name__}: {err}"}
    differing &= _differing(again, followed)
    return told | {
        "differs_from_http_both_times": sorted(differing),
        "how_they_differ": {name: _how(again[name], followed[name]) for name in sorted(differing)},
    }


def _how(asked: object, followed: object, where: str = "") -> str:
    """Where and in what way two values differ: kinds and sizes, never a value or a name in it."""
    kind, other = type(asked).__name__, type(followed).__name__
    if kind != other:
        return f"{where}{kind} over HTTP, {other} live"
    if isinstance(asked, dict) and isinstance(followed, dict):
        ours, theirs = cast(dict[str, object], asked), cast(dict[str, object], followed)
        if set(ours) != set(theirs):
            return (f"{where}{len(set(ours) - set(theirs))} names only over HTTP, "
                    f"{len(set(theirs) - set(ours))} only live")
        place, name = next((place, name) for place, name in enumerate(ours)
                           if ours[name] != theirs[name])
        return _how(ours[name], theirs[name], f"{where}name {place} of {len(ours)}, ")
    if isinstance(asked, list) and isinstance(followed, list):
        ours_, theirs_ = cast(list[object], asked), cast(list[object], followed)
        if len(ours_) != len(theirs_):
            return f"{where}{len(ours_)} items over HTTP, {len(theirs_)} live"
        place = next(place for place, each in enumerate(ours_) if each != theirs_[place])
        return _how(ours_[place], theirs_[place], f"{where}item {place} of {len(ours_)}, ")
    return f"{where}{kind}, another value"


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
            "data": {key: REDACTED if key in (CONF_HOST, CONF_PASSWORD) else value
                     for key, value in entry.data.items()},
            "options": dict(entry.options),
        },
        "mapping": await async_load_mapping(hass, entry.entry_id),
        "firmware_changes": await async_load_firmwares(hass, entry.entry_id),
        "tariffs": tariffs_of(hass).told(),
    }
    coordinator: GoeCoordinator | None = None
    if entry.state is ConfigEntryState.LOADED:
        coordinator = entry.runtime_data
        reading = coordinator.data
        found |= {
            "connection": _connection(coordinator),
            "last_update_success": coordinator.last_update_success,
            "tariff_known": tariffs_of(hass).of(reading) is not None,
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
    if coordinator is not None and now:
        found["connection"] |= await _compared(coordinator, charger, raw)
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
