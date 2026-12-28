"""What happened to a charger, kept for its diagnostics: new firmware, changes made and errors."""

from __future__ import annotations

import logging
from collections import deque
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from goe_connect import compare_forms, forms, not_understood
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN, EVENTS_KEPT, FIRMWARES_KEPT

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1

type Plain = dict[str, Any]


def _store(hass: HomeAssistant, entry_id: str) -> Store[Plain]:
    return Store[Plain](hass, STORAGE_VERSION, f"{DOMAIN}.firmware.{entry_id}")


async def async_load_firmwares(hass: HomeAssistant, entry_id: str) -> list[Plain]:
    """Each new firmware the charger got, with what it changed, the oldest first."""
    stored = await _store(hass, entry_id).async_load()
    return [] if stored is None else list(stored["changes"])


async def async_note_firmware(
    hass: HomeAssistant, entry_id: str, firmware: str | None,
    read: Callable[[], Awaitable[Mapping[str, object]]],
) -> None:
    """Keep the form of every value `read` gives, and what is different from the firmware before.

    No value is kept, only whether it is a number, a text and so on. A firmware that has been noted
    is not read again.
    """
    store = _store(hass, entry_id)
    stored = await store.async_load()
    if stored is not None and stored["firmware"] == firmware:
        return
    raw = await read()
    now = forms(raw)
    changes: list[Plain] = []
    if stored is not None:
        change = {"at": dt_util.utcnow().isoformat(), "from": stored["firmware"], "to": firmware,
                  **compare_forms(stored["forms"], now)}
        changes = [*stored["changes"], change][-FIRMWARES_KEPT:]
    await store.async_save({"firmware": firmware, "forms": now, "changes": changes})
    if unknown := not_understood(raw):
        _LOGGER.warning(
            "With firmware %s these values of the charger are not understood: %s. Please send its "
            "diagnostics in an issue", firmware, ", ".join(sorted(unknown.values())))


async def async_remove_history(hass: HomeAssistant, entry_id: str) -> None:
    """Remove all that is kept."""
    await _store(hass, entry_id).async_remove()


class Events:
    """The latest things that were asked of the charger, and the latest errors."""

    def __init__(self) -> None:
        """Nothing has happened yet."""
        self._kept: deque[Plain] = deque(maxlen=EVENTS_KEPT)

    def add(self, what: str, error: Exception | None = None) -> None:
        """Keep that `what` was done, or the error it ended with."""
        event: Plain = {"at": dt_util.utcnow().isoformat(), "what": what}
        if error is not None:
            # The charger ends what it says with the value it was sent, which can be private.
            event["error"] = f"{type(error).__name__}: {str(error).split(' (')[0]}"
        last = self._kept[-1] if self._kept else None
        if last is not None and error is not None and (last["what"], last.get("error")) == (
                event["what"], event["error"]):
            # The same error again and again would push out what went before it.
            last["times"], last["last_at"] = last.get("times", 1) + 1, event["at"]
            return
        self._kept.append(event)

    def all(self) -> list[Plain]:
        """Each of them, the oldest first."""
        return [dict(event) for event in self._kept]
