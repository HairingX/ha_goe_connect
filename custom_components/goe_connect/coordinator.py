"""Reads the charger again and again, for every entity of it."""

from __future__ import annotations

import logging
from collections.abc import Awaitable
from datetime import timedelta

from goe_connect import (
    Action,
    CannotConnectError,
    Car,
    Charger,
    GoeClient,
    GoeError,
    NotPossibleError,
    NotTakenError,
    Reading,
    RefusedError,
    Rule,
    Setting,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .cars import Given, async_load_given, async_save_given, given_now, own_cars
from .const import CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL, DOMAIN
from .history import Events, async_note_firmware

_LOGGER = logging.getLogger(__name__)

NOTE_TRIES = 5
"""How many times every value is asked for after a start or a new firmware: it loads the charger."""

type GoeConfigEntry = ConfigEntry[GoeCoordinator]


def new_charger(hass: HomeAssistant, host: str) -> Charger:
    """A charger reached over Home Assistant's own web session."""
    return Charger(GoeClient(async_get_clientsession(hass), host))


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
    """The latest reading of one charger."""

    config_entry: GoeConfigEntry

    def __init__(self, hass: HomeAssistant, entry: GoeConfigEntry) -> None:
        """A coordinator for the charger of `entry`."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {entry.title}",
            update_interval=timedelta(
                seconds=entry.options.get(CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL)),
        )
        self.charger = new_charger(hass, entry.data[CONF_HOST])
        self.serial = entry.unique_id or ""
        self.events = Events()
        self._firmware: str | None = None
        self._noted: str | None = None
        """The firmware whose values have been noted."""
        self._tries = NOTE_TRIES
        self.given: Given | None = None
        """The car of the owner's own that the charger was given last."""

    async def _async_setup(self) -> None:
        """Take over what is kept of the car, before the first reading."""
        self.given = await async_load_given(self.hass, self.config_entry.entry_id)

    async def _async_update_data(self) -> Reading:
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
        if reading.state.firmware != self._noted and self._tries > 0:
            await self._note_firmware(reading.state.firmware)
        return reading

    async def _note_firmware(self, firmware: str | None) -> None:
        """Keep what the values of a firmware look like, once for each firmware.

        It is only for the diagnostics, so nothing else waits for it to succeed.
        """
        self._tries -= 1
        try:
            await async_note_firmware(self.hass, self.config_entry.entry_id, firmware,
                                      self.charger.read_everything)
            self._noted = firmware
        except GoeError as err:
            self.events.add("read everything", err)

    async def async_set[T](self, setting: Setting[T], value: T) -> None:
        """Set the charger, see that it has taken it, and show what it then says."""
        await self._told(setting.name, self.charger.set(setting, value))

    async def async_set_car(self, wanted: Car, subentry_id: str | None) -> None:
        """Choose the car, with what it needs, and show what the charger then says.

        Args:
            subentry_id: the car, when it is one of the owner's own.
        """
        raw = self.data.values
        # What was given last also when a value of it was changed elsewhere since: the library
        # sees whether the charger can still have that car.
        before = given_now(raw, own_cars(self.config_entry), self.given) or self.given
        given = None if subentry_id is None else Given(subentry_id, wanted)

        async def choose() -> None:
            await self.charger.set_car(wanted, None if before is None else before.car)
            # Kept before the charger is read again, so that reading shows this car.
            self.given = given
            await async_save_given(self.hass, self.config_entry.entry_id, given)

        await self._told("car", choose())

    async def async_run(self, action: Action) -> None:
        """Tell the charger to do something, and show what it then says."""
        await self._told(action.name, self.charger.run(action))

    async def async_install(self, version: str) -> None:
        """Install a firmware, and wait until the charger runs it.

        It is not read meanwhile: others have seen an update disturbed by that.
        """
        interval, self.update_interval = self.update_interval, None
        try:
            await self._told(f"firmware {version}", self.charger.install(version))
        finally:
            self.update_interval = interval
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
