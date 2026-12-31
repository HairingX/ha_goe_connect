"""go-e's list of electricity tariffs, kept for every charger: what a charger's price area is.

A copy of the list comes with the library, so everything works without the internet. About once a
week go-e's present list is read and put on top of it, and kept in a file, so it is there after a
restart too. What is read is only looked up in, and takes nothing away: a tariff go-e removes
from its list stays known, and what is not go-e's list is never used.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, cast

from goe_connect import (
    GoeError,
    NotATariffListError,
    Reading,
    Tariff,
    Tariffs,
    bundled_tariffs,
    fetch_tariffs,
    parse_tariffs,
)
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1
PRICE_AREA = "awc"
"""The charger's value that is the number of its tariff."""

FETCH_EVERY = timedelta(days=7)
"""How old go-e's list may get before it is read again."""
LOOK_EVERY = timedelta(hours=6)
"""How often it is looked at whether the list is that old. A reading that failed is tried again
then."""

type Plain = dict[str, Any]

KEPT: HassKey[TariffList] = HassKey(f"{DOMAIN}.tariffs")


class TariffList:
    """The tariffs that are known: those that came with the library, with those read from go-e on
    top."""

    def __init__(self, hass: HomeAssistant) -> None:
        """A list that is not loaded yet."""
        self.hass = hass
        self.known = Tariffs(by_id={})
        self.bundled = 0
        """How many tariffs came with the library."""
        self.fetched: Tariffs | None = None
        """Those read from go-e over time, as they are kept in the file."""
        self.present: frozenset[int] | None = None
        """The numbers of the tariffs in go-e's list as it was last read; None before it was."""
        self.fetched_at: datetime | None = None
        """When go-e's list was last read."""
        self.fetch_error: str | None = None
        """Why go-e's list could not be read the last time it was tried."""
        self._store = Store[Plain](hass, STORAGE_VERSION, f"{DOMAIN}.tariffs")
        self._listeners: list[CALLBACK_TYPE] = []
        self._fetching = False

    async def async_load(self) -> None:
        """Take the tariffs of the library, and on top those that were read from go-e earlier."""
        # The library reads them from a file.
        bundled = await self.hass.async_add_executor_job(bundled_tariffs)
        self.known, self.bundled = bundled, len(bundled)
        stored = await self._store.async_load()
        if stored is None:
            return
        try:
            self.fetched = parse_tariffs(stored.get("tariffs"))
        except NotATariffListError:
            # A file that cannot be read is as no file: go-e's list is read anew.
            return
        present: Any = stored.get("present")
        if isinstance(present, list):
            self.present = frozenset(cast(list[int], present))
        self.fetched_at = dt_util.parse_datetime(str(stored.get("fetched_at")))
        self.known = bundled.with_newer(self.fetched)

    @property
    def due(self) -> bool:
        """Whether it is time to read go-e's list."""
        return self.fetched_at is None or dt_util.utcnow() - self.fetched_at >= FETCH_EVERY

    async def async_fetch(self) -> None:
        """Read go-e's present list, put it on top of what is known, and keep it.

        When it cannot be read, what is known stays as it is.
        """
        try:
            newer = await fetch_tariffs(async_get_clientsession(self.hass))
        except GoeError as err:
            self.fetch_error = f"{type(err).__name__}: {err}"
            _LOGGER.debug("go-e's list of tariffs was not read: %s", self.fetch_error)
            return
        self.fetch_error = None
        self.fetched = newer if self.fetched is None else self.fetched.with_newer(newer)
        self.present = frozenset(newer.by_id)
        self.fetched_at = dt_util.utcnow()
        self.known = self.known.with_newer(newer)
        await self._store.async_save(
            {"fetched_at": self.fetched_at.isoformat(), "tariffs": self.fetched.stored(),
             "present": sorted(self.present)})
        for listener in list(self._listeners):
            listener()

    async def async_fetch_if_due(self, _: datetime | None = None) -> None:
        """Read go-e's list when the one that is kept is old enough, and it is not being read."""
        if not self.due or self._fetching:
            return
        self._fetching = True
        try:
            await self.async_fetch()
        finally:
            self._fetching = False

    @callback
    def async_add_listener(self, listener: CALLBACK_TYPE) -> CALLBACK_TYPE:
        """Call `listener` each time go-e's list has been read. Returns what stops that."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    def of(self, reading: Reading) -> Tariff | None:
        """The tariff the charger is set to; None for one that is not known."""
        return self.known.get(reading.values.get(PRICE_AREA))

    def offers(self, tariff: Tariff) -> bool:
        """Whether go-e still has a tariff in its list, as far as is known."""
        return self.present is None or tariff.id in self.present

    def to_choose(self) -> Tariffs:
        """The tariffs a charger can be set to: not those go-e has taken off its list, which stay
        known for a charger that is set to one of them."""
        return Tariffs(by_id={each.id: each for each in self.known if self.offers(each)})

    def told(self) -> Plain:
        """What the diagnostics tell of the list."""
        return {
            "known": len(self.known),
            "came_with_the_library": self.bundled,
            "read_from_go_e": 0 if self.fetched is None else len(self.fetched),
            "taken_off_by_go_e": len(self.known) - len(self.to_choose()),
            "read_at": None if self.fetched_at is None else self.fetched_at.isoformat(),
            "not_read_because": self.fetch_error,
        }


async def async_setup_tariffs(hass: HomeAssistant) -> None:
    """Load the list, and keep it up with go-e's from now on."""
    tariffs = hass.data[KEPT] = TariffList(hass)
    await tariffs.async_load()
    # Beside the start, which does not wait for the internet.
    hass.async_create_background_task(tariffs.async_fetch_if_due(), f"{DOMAIN} tariffs")
    stop = async_track_time_interval(hass, tariffs.async_fetch_if_due, LOOK_EVERY)

    @callback
    def stopped(_: Event) -> None:
        stop()

    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, stopped)


def tariffs_of(hass: HomeAssistant) -> TariffList:
    """The list of tariffs of this Home Assistant."""
    return hass.data[KEPT]

