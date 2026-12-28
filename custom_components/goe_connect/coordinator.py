"""Reads the charger again and again, for every entity of it."""

from __future__ import annotations

import logging
from datetime import timedelta

from goe_connect import CannotConnectError, Charger, GoeClient, GoeError, Reading
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL, DOMAIN

_LOGGER = logging.getLogger(__name__)

type GoeConfigEntry = ConfigEntry[GoeCoordinator]


def new_charger(hass: HomeAssistant, host: str) -> Charger:
    """A charger reached over Home Assistant's own web session."""
    return Charger(GoeClient(async_get_clientsession(hass), host))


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
        self._firmware: str | None = None

    async def _async_update_data(self) -> Reading:
        placeholders = {"host": self.charger.host}
        try:
            reading = await self.charger.update()
        except CannotConnectError as err:
            raise UpdateFailed(translation_domain=DOMAIN, translation_key="cannot_connect",
                               translation_placeholders=placeholders) from err
        except GoeError as err:
            raise UpdateFailed(translation_domain=DOMAIN, translation_key="no_values",
                               translation_placeholders=placeholders) from err
        if reading.state.serial != self.serial:
            # The address now belongs to another charger, whose meter must not be taken for this one's.
            raise UpdateFailed(translation_domain=DOMAIN, translation_key="other_charger",
                               translation_placeholders=placeholders)
        if reading.state.firmware != self._firmware:
            self._firmware = reading.state.firmware
            self._show_firmware()
        return reading

    def _show_firmware(self) -> None:
        """Show the charger's firmware on its device, once it has one."""
        registry = dr.async_get(self.hass)
        for device in dr.async_entries_for_config_entry(registry, self.config_entry.entry_id):
            registry.async_update_device(device.id, sw_version=self._firmware)
