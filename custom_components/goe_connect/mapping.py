"""What the owner of a charger found out about its values, kept for its diagnostics."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any

from goe_connect import ValueChange, changes, matches, redact, scrub, secrets
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN, NOTES_KEPT

STORAGE_VERSION = 1

type Plain = dict[str, Any]
type Values = Mapping[str, object]


def _store(hass: HomeAssistant, entry_id: str) -> Store[Plain]:
    return Store[Plain](hass, STORAGE_VERSION, f"{DOMAIN}.mapping.{entry_id}")


async def async_load_mapping(hass: HomeAssistant, entry_id: str) -> list[Plain]:
    """Each value written down and each test, the oldest first."""
    stored = await _store(hass, entry_id).async_load()
    return [] if stored is None else list(stored["notes"])


async def async_add_note(hass: HomeAssistant, entry_id: str, note: Plain) -> None:
    """Keep `note`, saved at once; the oldest gives way beyond the most kept."""
    notes = [*await async_load_mapping(hass, entry_id), note][-NOTES_KEPT:]
    await _store(hass, entry_id).async_save({"notes": notes})


async def async_remove_mapping(hass: HomeAssistant, entry_id: str) -> None:
    """Remove all that is kept."""
    await _store(hass, entry_id).async_remove()


def shown_value(at: datetime, what: str, value: str, raw: Values) -> Plain:
    """A value go-e's app shows, with the charger's values that can be it and all it had then.

    Nothing private the charger has is in it, also when it was written down.
    """
    shared, private = redact(raw), secrets(raw)
    return {
        "kind": "shown", "at": at.isoformat(), "what": scrub(what, private),
        "value": scrub(value, private),
        "matches": [{"path": match.path, "value": match.value, "scale": match.scale}
                    for match in matches(shared, value)],
        "values": shared,
    }


def found_changes(
    first: Values, before: Values, after: Values
) -> tuple[ValueChange, ...]:
    """What a change in the app did, without what changes by itself and without what is private.

    Args:
        first: a reading from some time before the change.
        before: the reading right before it.
        after: the reading after it.
    """
    drifting = frozenset(change.path for change in changes(redact(first), redact(before)))
    return changes(redact(before), redact(after), drifting)


def made_test(
    at: datetime, what: str, found: Iterable[ValueChange], comment: str, raw: Values
) -> Plain:
    """One thing changed in go-e's app, and which values changed with it.

    Nothing private the charger has, as `raw` shows it, is in it.
    """
    private = secrets(raw)
    return {
        "kind": "test", "at": at.isoformat(), "what": scrub(what, private),
        "comment": scrub(comment, private),
        "changes": [{"path": change.path, "before": change.before, "after": change.after}
                    for change in found],
    }
