"""The go-e Connect integration: go-e EV chargers over their local HTTP API."""

from __future__ import annotations

from typing import Any, cast

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import DOMAIN
from .coordinator import GoeConfigEntry, GoeCoordinator
from .history import async_remove_history
from .mapping import async_remove_mapping
from .services import async_setup_services

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.TEXT,
    Platform.TIME,
    Platform.UPDATE,
]

# Home Assistant's own type of a schema is not complete.
CONFIG_SCHEMA: Any = cast(Any, cv).config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Add the integration's actions."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: GoeConfigEntry) -> bool:
    """Read the charger once, and add its entities."""
    coordinator = GoeCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: GoeConfigEntry) -> bool:
    """Take the entities away; the readings stop with the entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: GoeConfigEntry) -> None:
    """Remove what the mapping guide and the diagnostics stored."""
    await async_remove_mapping(hass, entry.entry_id)
    await async_remove_history(hass, entry.entry_id)
