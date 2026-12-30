"""Follows the charger for every entity of it: as it sends its values, or by reading it again and
again."""

from __future__ import annotations

import asyncio
import logging
import traceback
from collections.abc import Awaitable
from datetime import datetime, timedelta
from functools import partial

from goe_connect import (
    Action,
    CannotConnectError,
    Car,
    Charger,
    GoeClient,
    GoeError,
    LiveClient,
    NotPossibleError,
    NotTakenError,
    Reading,
    RefusedError,
    Rule,
    Setting,
    WrongPasswordError,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PASSWORD
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    CONF_UPDATE_INTERVAL,
    DEFAULT_UPDATE_INTERVAL,
    DOMAIN,
    LIVE_RETRY_FIRST,
    LIVE_RETRY_LONGEST,
)
from .history import Events, async_note_firmware

_LOGGER = logging.getLogger(__name__)

NOTE_TRIES = 5
"""How many times every value is asked for after a start or a new firmware: it loads the charger."""

type GoeConfigEntry = ConfigEntry[GoeCoordinator]


def new_charger(hass: HomeAssistant, host: str, live: LiveClient | None = None) -> Charger:
    """A charger reached over Home Assistant's own web session, and followed by `live`."""
    return Charger(GoeClient(async_get_clientsession(hass), host), live=live)


def new_live(hass: HomeAssistant, host: str, password: str) -> LiveClient:
    """A live connection to a charger over Home Assistant's own web session, not yet started."""
    return LiveClient(async_get_clientsession(hass), host, password)


def _place(err: Exception) -> str:
    """The kind of an unexpected error and where it was raised. Not its text, which is not known
    to be free of the password or of what the charger sent."""
    last = traceback.extract_tb(err.__traceback__)[-1]
    return f"{type(err).__name__} in {last.name}, line {last.lineno}"


async def asked[T](telling: Awaitable[T], host: str) -> T:
    """Wait for the charger at `host` to do as it is told, with its errors as Home Assistant's."""
    try:
        return await telling
    except NotPossibleError as err:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key=err.reason,
            translation_placeholders={name: f"{limit:g}" for name, limit in err.limits.items()},
        ) from err
    except GoeError as err:
        match err:
            case CannotConnectError():
                key, why = "cannot_connect", ""
            case RefusedError():
                key, why = "refused", str(err)
            case NotTakenError():
                key, why = "not_taken", ""
            case _:
                key, why = "no_values", ""
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key=key,
            translation_placeholders={"host": host, "why": why}) from err


class GoeCoordinator(DataUpdateCoordinator[Reading]):
    """The latest reading of one charger.

    With the charger's password it is followed live: each change it sends is a reading at once, and
    it is not asked. While that connection is down, and without a password, it is read at the
    interval that is set.
    """

    config_entry: GoeConfigEntry

    def __init__(self, hass: HomeAssistant, entry: GoeConfigEntry) -> None:
        """A coordinator for the charger of `entry`."""
        self._interval = timedelta(
            seconds=entry.options.get(CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL))
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {entry.title}",
            update_interval=self._interval,
        )
        password: str | None = entry.data.get(CONF_PASSWORD)
        self.live = new_live(hass, entry.data[CONF_HOST], password) if password else None
        """The live connection, for a charger whose password is known."""
        self.charger = new_charger(hass, entry.data[CONF_HOST], self.live)
        self.password_refused = False
        """Whether the charger did not take the password, so that the connection is not tried."""
        self._connecting: asyncio.Task[None] | None = None
        self._live_pause = LIVE_RETRY_FIRST
        self._live_at: datetime | None = None
        self._heard: asyncio.Task[None] | None = None
        self._again = False
        """Whether the charger changed while the change before it was being shown."""
        self._was_live = False
        self._asked_for: tuple[bool, int] | None = None
        """The live connection, as `_connection` tells it, that the charger was last asked for:
        it is asked once when the connection comes or goes, not for each message of it."""
        self._shown = 0
        """How many readings the live connection has given: one of them is newer than what was
        asked for before it came."""
        self._fault: str | None = None
        """The unexpected error of the live connection that was logged last."""
        self._read_faults: set[str] = set()
        """The unexpected errors of a live reading that were logged."""
        self.installing = False
        """Whether a firmware is being installed: the charger is then neither read nor followed."""
        self.serial = entry.unique_id or ""
        self.events = Events()
        self._firmware: str | None = None
        self._noted: str | None = None
        """The firmware whose values have been noted."""
        self._tries = NOTE_TRIES
        self._noting = False

    @callback
    def async_follow(self) -> None:
        """Hear what the live connection sends, when the charger's password is known.

        The connection is made beside the first reading, which does not wait for it: a charger
        that cannot be followed now is read instead, and followed as soon as it can be.
        """
        if self.live is None:
            return
        self.config_entry.async_on_unload(self.charger.listen(self._changed))
        self.config_entry.async_on_unload(partial(self._async_unfollow, self.live))

    async def _async_unfollow(self, live: LiveClient) -> None:
        """End the live connection, and what waits for it."""
        for task in (self._connecting, self._heard):
            if task is not None:
                task.cancel()
        await live.stop()

    async def _connect(self, live: LiveClient) -> None:
        """Try the live connection once. It keeps itself up once it is made."""
        if self.installing:
            # It was asked for just before the installing began; the reading afterwards asks anew.
            return
        try:
            await live.start()
        except WrongPasswordError as err:
            self.events.add("live connection", err)
            self.password_refused = True
            # The charger is read meanwhile, and its owner is asked for the password.
            self.config_entry.async_start_reauth(self.hass)
        except GoeError as err:
            self.events.add("live connection", err)
            self._try_later()
        except Exception as err:  # noqa: BLE001
            # Whatever it is, the charger is read meanwhile.
            fault = _place(err)
            self.events.add("live connection", f"unexpected: {fault}")
            if fault != self._fault:
                self._fault = fault
                _LOGGER.error(
                    "Unexpected error while connecting live to %s: %s. The charger is read "
                    "every %d seconds meanwhile, and the connection is tried again",
                    self.name, fault, self._interval.total_seconds())
            self._try_later()
        else:
            self._live_pause, self._live_at, self._fault = LIVE_RETRY_FIRST, None, None

    def _try_later(self) -> None:
        """Try the live connection again after a pause that grows."""
        self._live_at = dt_util.utcnow() + timedelta(seconds=self._live_pause)
        self._live_pause = min(self._live_pause * 2, LIVE_RETRY_LONGEST)

    @callback
    def _changed(self) -> None:
        """The charger sent a change, or the live connection came or went."""
        if self._heard is None or self._heard.done():
            self._heard = self.config_entry.async_create_background_task(
                self.hass, self._show_change(), f"{self.name} change", eager_start=True)
        else:
            # The reading under way was made before this change.
            self._again = True

    async def _show_change(self) -> None:
        again = True
        while again:
            self._again = False
            if self.installing:
                pass
            elif self.charger.live:
                # Not asked for: it is what the charger has sent.
                try:
                    reading = await self._read()
                except UpdateFailed:
                    await self._ask_instead("a live reading failed")
                except Exception as err:  # noqa: BLE001
                    fault = _place(err)
                    self.events.add("live reading", f"unexpected: {fault}")
                    if fault not in self._read_faults:
                        self._read_faults.add(fault)
                        _LOGGER.error(
                            "Unexpected error while reading what %s sent: %s. The charger is "
                            "read every %d seconds instead, until it is connected to anew",
                            self.name, fault, self._interval.total_seconds())
                    await self._ask_instead(f"unexpected: {fault}")
                else:
                    self._shown += 1
                    self.async_set_updated_data(reading)
            elif (seen := self._connection()) != self._asked_for:
                # The connection came or went. Read the charger now, which also finds out
                # whether a new connection can be read from, and from then on at the interval.
                self._asked_for = seen
                await self.async_refresh()
            # Else it is a message of a connection that is not read from. The charger sends one
            # a second, and is not asked that often: it is read at the interval.
            again = self._again

    def _connection(self) -> tuple[bool, int]:
        """Whether the live connection has every value now, and which connection it is."""
        live = self.live
        assert live is not None  # Only a live connection is heard.
        return live.ready, live.connections

    async def _ask_instead(self, why: str) -> None:
        """After a live reading that failed: ask the charger now, and from then on at the
        interval.

        What it sent last is not shown as what it is now: the reading that is asked for shows
        the charger, or that it cannot be read.
        """
        if self.charger.live:
            # The library found nothing wrong with the connection; it is not read from until it
            # is made anew.
            self.charger.distrust_live(why)
        self._pace(failed=True)
        await self.async_refresh()

    def _pace(self, *, failed: bool = False) -> None:
        """Read the charger at the interval only while it is not followed live, and note when
        that changes.

        After a reading that failed it is read at the interval too: a followed charger that has
        nothing new to send would else never be tried again.
        """
        live = self.charger.live
        if live != self._was_live:
            self._was_live = live
            self.events.add("live connection", None if live else self.not_live_because or "lost")
        paused = (live and not failed) or self.installing
        self.update_interval = None if paused else self._interval

    @property
    def not_live_because(self) -> str | None:
        """Why the charger is read and not followed, for the diagnostics; None when it is followed
        or the connection is only not there now."""
        charger = self.charger
        if self.live is None:
            return "no password is given"
        if self.password_refused:
            return "the charger did not take the password"
        if self.installing:
            return "a firmware is being installed"
        if not self.live.ready or charger.live:
            return None
        if charger.live_lacks:
            return "it lacks values that HTTP gives: " + ", ".join(charger.live_lacks)
        if charger.live_fault is not None:
            return f"it is not read from: {charger.live_fault}"
        return "it is not yet compared with what HTTP gives"

    async def _async_update_data(self) -> Reading:
        live = self.live
        if (live is not None and not live.ready and not self.password_refused
                and not self.installing
                and (self._connecting is None or self._connecting.done())
                and (self._live_at is None or dt_util.utcnow() >= self._live_at)):
            # Not waited for: the reading does not need it. The library makes a connection it has
            # lost again by itself; this is for one it has given up or never had.
            self._connecting = self.config_entry.async_create_background_task(
                self.hass, self._connect(live), f"{self.name} live connection")
        while True:
            shown = self._shown
            reading = await self._read()
            if shown == self._shown:
                return reading
            # The charger has sent a reading meanwhile, which is newer than this one. It is read
            # anew and not taken from what is shown: a reading may have failed since.

    async def _read(self) -> Reading:
        """The charger as it is now, seen to be this charger; its errors as the coordinator's."""
        placeholders = {"host": self.charger.host}
        try:
            reading = await self.charger.update()
        except CannotConnectError as err:
            self._pace(failed=True)
            self.events.add("read", err)
            raise UpdateFailed(translation_domain=DOMAIN, translation_key="cannot_connect",
                               translation_placeholders=placeholders) from err
        except GoeError as err:
            self._pace(failed=True)
            self.events.add("read", err)
            raise UpdateFailed(translation_domain=DOMAIN, translation_key="no_values",
                               translation_placeholders=placeholders) from err
        if reading.state.serial != self.serial:
            self._pace(failed=True)
            self.events.add("read", "another charger answers")
            # The address now belongs to another charger, whose meter must not be taken for this one's.
            raise UpdateFailed(translation_domain=DOMAIN, translation_key="other_charger",
                               translation_placeholders=placeholders)
        if reading.state.firmware != self._firmware:
            self._firmware = reading.state.firmware
            self._show_firmware()
            self._tries = NOTE_TRIES
        # A change the charger sends can be read while a reading is still being noted.
        if reading.state.firmware != self._noted and self._tries > 0 and not self._noting:
            await self._note_firmware(reading.state.firmware)
        # A reading over HTTP is also what finds a new live connection fit to be read from.
        self._pace()
        return reading

    async def _note_firmware(self, firmware: str | None) -> None:
        """Keep what the values of a firmware look like, once for each firmware.

        It is only for the diagnostics, so nothing else waits for it to succeed.
        """
        self._tries -= 1
        self._noting = True
        try:
            await async_note_firmware(self.hass, self.config_entry.entry_id, firmware,
                                      self.charger.read_everything)
            self._noted = firmware
        except GoeError as err:
            self.events.add("read everything", err)
        finally:
            self._noting = False

    async def async_set[T](self, setting: Setting[T], value: T) -> None:
        """Set the charger, see that it has taken it, and show what it then says."""
        await self._told(setting.name, self.charger.set(setting, value))

    async def async_set_car(self, wanted: Car) -> None:
        """Choose the car, with what it needs, and show what the charger then says."""
        await self._told("car", self.charger.set_car(wanted))

    async def async_run(self, action: Action) -> None:
        """Tell the charger to do something, and show what it then says."""
        await self._told(action.name, self.charger.run(action))

    async def async_install(self, version: str) -> None:
        """Install a firmware, and wait until the charger runs it.

        It is neither read nor followed meanwhile: others have seen an update disturbed by that.
        Its entities are unavailable until it is read again, as what it sent last is not what it
        is while it installs.
        """
        self.installing = True
        self._pace()
        try:
            if self._connecting is not None and not self._connecting.done():
                # A connection that is being made would be made while it installs.
                self._connecting.cancel()
                await asyncio.wait([self._connecting])
            if self.live is not None:
                await self.live.stop()
            self.async_update_listeners()
            await self._told(f"firmware {version}", self.charger.install(version))
        finally:
            self.installing = False
            # The reading starts the live connection again.
            self._live_at = None
            await self.async_refresh()

    async def async_set_rule(self, number: int, rule: Rule | None) -> None:
        """Set or take away one rule of the scheduler of firmware 60."""
        await self._told(f"schedule {number}", self.charger.set_rule(number, rule))

    async def _told(self, what: str, telling: Awaitable[None]) -> None:
        try:
            await asked(telling, self.charger.host)
            self.events.add(what)
        except HomeAssistantError as err:
            cause = err.__cause__
            self.events.add(what, cause if isinstance(cause, Exception) else err)
            raise
        finally:
            # Also after an error, as the charger may have changed all the same. Not a requested
            # refresh, which waits up to 10 seconds after the last one.
            await self.async_refresh()

    def _show_firmware(self) -> None:
        """Show the charger's firmware on its device, once it has one."""
        registry = dr.async_get(self.hass)
        for device in dr.async_entries_for_config_entry(registry, self.config_entry.entry_id):
            registry.async_update_device(device.id, sw_version=self._firmware)
