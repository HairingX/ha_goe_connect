"""Follows the charger for every entity of it: as it sends its values, or by reading it again and
again."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable
from datetime import datetime, timedelta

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
        self._installing = False
        self.serial = entry.unique_id or ""
        self.events = Events()
        self._firmware: str | None = None
        self._noted: str | None = None
        """The firmware whose values have been noted."""
        self._tries = NOTE_TRIES
        self._noting = False

    async def async_follow(self) -> None:
        """Make the live connection, when the charger's password is known, and follow it.

        A charger that cannot be followed now is read instead, and followed as soon as it can be.
        """
        if self.live is None:
            return
        self.config_entry.async_on_unload(self.charger.listen(self._changed))
        self.config_entry.async_on_unload(self._async_unfollow)
        await self._connect(self.live)

    async def _async_unfollow(self) -> None:
        """End the live connection, and what waits for it."""
        for task in (self._connecting, self._heard):
            if task is not None:
                task.cancel()
        if self.live is not None:
            await self.live.stop()

    async def _connect(self, live: LiveClient) -> None:
        """Try the live connection once. It keeps itself up once it is made."""
        try:
            await live.start()
        except WrongPasswordError as err:
            self.events.add("live connection", err)
            self.password_refused = True
            # The charger is read meanwhile, and its owner is asked for the password.
            self.config_entry.async_start_reauth(self.hass)
        except GoeError as err:
            self.events.add("live connection", err)
            self._live_at = dt_util.utcnow() + timedelta(seconds=self._live_pause)
            self._live_pause = min(self._live_pause * 2, LIVE_RETRY_LONGEST)
        else:
            self._live_pause, self._live_at = LIVE_RETRY_FIRST, None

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
            self._pace()
            if self.charger.live != self._was_live:
                self._was_live = self.charger.live
                self.events.add("live connection", None if self._was_live else "lost")
            if self.charger.live:
                # Not asked for: it is what the charger has sent.
                try:
                    reading = await self._read()
                except UpdateFailed as err:
                    self.async_set_update_error(err)
                else:
                    self.async_set_updated_data(reading)
            elif not self._installing:
                # Read it now, and from then on at the interval.
                await self.async_refresh()
            again = self._again

    def _pace(self) -> None:
        """Read the charger at the interval only while it is not followed live."""
        paused = self.charger.live or self._installing
        self.update_interval = None if paused else self._interval

    async def _async_update_data(self) -> Reading:
        live = self.live
        if (live is not None and not live.ready and not self.password_refused
                and (self._connecting is None or self._connecting.done())
                and (self._live_at is None or dt_util.utcnow() >= self._live_at)):
            # Not waited for: the reading does not need it. The library makes a connection it has
            # lost again by itself; this is for one it has given up or never had.
            self._connecting = self.config_entry.async_create_background_task(
                self.hass, self._connect(live), f"{self.name} live connection")
        return await self._read()

    async def _read(self) -> Reading:
        """The charger as it is now, seen to be this charger; its errors as the coordinator's."""
        placeholders = {"host": self.charger.host}
        try:
            reading = await self.charger.update()
        except CannotConnectError as err:
            self.events.add("read", err)
            raise UpdateFailed(translation_domain=DOMAIN, translation_key="cannot_connect",
                               translation_placeholders=placeholders) from err
        except GoeError as err:
            self.events.add("read", err)
            raise UpdateFailed(translation_domain=DOMAIN, translation_key="no_values",
                               translation_placeholders=placeholders) from err
        if reading.state.serial != self.serial:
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

        It is not read meanwhile: others have seen an update disturbed by that.
        """
        self._installing = True
        self._pace()
        try:
            await self._told(f"firmware {version}", self.charger.install(version))
        finally:
            self._installing = False
            self._pace()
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
