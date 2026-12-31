"""Sends the house's power to the charger by itself, from the sensors its owner has chosen, so that
it can charge with surplus solar power."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any

from goe_connect import GoeError
from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT, UnitOfPower
from homeassistant.core import CALLBACK_TYPE, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util.unit_conversion import PowerConverter

from .const import (
    CONF_BATTERY_POWER,
    CONF_BATTERY_REVERSED,
    CONF_GRID_POWER,
    CONF_GRID_REVERSED,
    CONF_SOLAR_POWER,
)
from .coordinator import GoeConfigEntry, GoeCoordinator

SEND_EVERY = timedelta(seconds=5)
"""How often a charger wants to be told, according to go-e."""


def _watts(hass: HomeAssistant, entity_id: str | None) -> float | None:
    """What a sensor of power says now, in W; None when it says nothing that can be used."""
    if entity_id is None or (state := hass.states.get(entity_id)) is None:
        return None
    try:
        return PowerConverter.convert(
            float(state.state), state.attributes.get(ATTR_UNIT_OF_MEASUREMENT), UnitOfPower.WATT)
    except (ValueError, HomeAssistantError):
        return None


def _turned(value: float | None, reverse: bool) -> float | None:
    return -value if value is not None and reverse else value


class PowerSender:
    """Tells one charger the house's power every 5 seconds."""

    def __init__(self, coordinator: GoeCoordinator, options: Mapping[str, Any]) -> None:
        """For the sensors in `options`."""
        self._coordinator = coordinator
        self._options = options
        self._sending = False
        self._told = False
        """Whether the charger was last told a power that is not 0, and may go on with it."""
        self._error: str | None = None
        """What was wrong the last time, so that it is noted once."""

    async def async_send(self, _: datetime | None = None) -> None:
        """Send what the sensors say now. Without the grid's power 0 is sent, once: the charger
        would go on with the last one."""
        coordinator = self._coordinator
        if self._sending or coordinator.installing:
            return
        hass, options = coordinator.hass, self._options
        grid = _turned(_watts(hass, options.get(CONF_GRID_POWER)),
                       options.get(CONF_GRID_REVERSED, False))
        if grid is None and not self._told:
            return
        self._sending = True
        try:
            if grid is None:
                await coordinator.charger.send_power(grid=0)
            else:
                await coordinator.charger.send_power(
                    grid=grid, solar=_watts(hass, options.get(CONF_SOLAR_POWER)),
                    battery=_turned(_watts(hass, options.get(CONF_BATTERY_POWER)),
                                    options.get(CONF_BATTERY_REVERSED, False)))
            self._told, self._error = grid is not None, None
        except GoeError as err:
            if (kind := type(err).__name__) != self._error:
                self._error = kind
                coordinator.events.add("send power", err)
        finally:
            self._sending = False

    async def async_stop(self) -> None:
        """Tell the charger that no more comes, when it was told a power."""
        if self._told:
            self._told = False
            try:
                await self._coordinator.charger.send_power(grid=0)
            except GoeError as err:
                self._coordinator.events.add("send power", err)


def async_send_power(hass: HomeAssistant, entry: GoeConfigEntry) -> None:
    """Send the house's power from now until the entry is unloaded, when its sensors are chosen."""
    if not entry.options.get(CONF_GRID_POWER):
        return
    sender = PowerSender(entry.runtime_data, entry.options)
    stop: CALLBACK_TYPE = async_track_time_interval(hass, sender.async_send, SEND_EVERY)
    entry.async_on_unload(sender.async_stop)
    entry.async_on_unload(stop)
