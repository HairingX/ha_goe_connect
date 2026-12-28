"""The go-e Connect integration: go-e EV chargers over their local HTTP API."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .coordinator import GoeConfigEntry, GoeCoordinator
from .mapping import async_remove_mapping

PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR, Platform.SENSOR]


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
    """Remove what the mapping guide stored."""
    await async_remove_mapping(hass, entry.entry_id)
