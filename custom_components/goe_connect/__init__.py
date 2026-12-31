"""The go-e Connect integration: go-e EV chargers over their local HTTP API and websocket."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, cast

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.typing import ConfigType

from .binary_sensor import BINARY_SENSORS, HTTP
from .button import BUTTON_DESCRIPTIONS, SYNC_CLOCK
from .const import DOMAIN
from .coordinator import GoeConfigEntry, GoeCoordinator
from .entity import offered
from .history import async_remove_history
from .issues import async_remove_issues
from .mapping import async_remove_mapping
from .number import NUMBER_DESCRIPTIONS
from .power import async_send_power
from .select import CAR, SELECT_DESCRIPTIONS
from .sensor import (
    CLOCK_AHEAD,
    CLOCK_SYNCHRONISED,
    CONNECTION,
    PLANNED_SLOTS,
    PRICE_LIST,
    PRICE_LIST_UPDATED,
    SENSORS,
    TARIFF_SENSORS,
)
from .services import async_setup_services
from .switch import SWITCH_DESCRIPTIONS
from .tariffs import async_setup_tariffs
from .text import TEXT_DESCRIPTIONS
from .time import TIME_DESCRIPTIONS
from .update import FIRMWARE

DESCRIBED: dict[Platform, Sequence[EntityDescription]] = {
    Platform.BINARY_SENSOR: (*BINARY_SENSORS, HTTP),
    Platform.BUTTON: (*BUTTON_DESCRIPTIONS, SYNC_CLOCK),
    Platform.NUMBER: NUMBER_DESCRIPTIONS,
    Platform.SELECT: (*SELECT_DESCRIPTIONS, CAR),
    Platform.SENSOR: (*SENSORS, *TARIFF_SENSORS, CONNECTION, PLANNED_SLOTS, PRICE_LIST,
                      PRICE_LIST_UPDATED, CLOCK_SYNCHRONISED, CLOCK_AHEAD),
    Platform.SWITCH: SWITCH_DESCRIPTIONS,
    Platform.TEXT: TEXT_DESCRIPTIONS,
    Platform.TIME: TIME_DESCRIPTIONS,
    Platform.UPDATE: [FIRMWARE],
}
"""All the entities a charger can have."""

PLATFORMS = list(DESCRIBED)

# Home Assistant's own type of a schema is not complete.
CONFIG_SCHEMA: Any = cast(Any, cv).config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Add the integration's actions, and load go-e's list of tariffs."""
    async_setup_services(hass)
    await async_setup_tariffs(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: GoeConfigEntry) -> bool:
    """Read the charger once, and add its entities. With its password it is followed live from
    then on, by a connection that is made beside the reading."""
    coordinator = GoeCoordinator(hass, entry)
    coordinator.async_follow()
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    _remove_unknown_entities(hass, entry)
    entry.async_on_unload(entry.add_update_listener(_reload))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    coordinator.async_keep_checking()
    async_send_power(hass, entry)
    return True


async def _reload(hass: HomeAssistant, entry: GoeConfigEntry) -> None:
    """Set the charger up anew when its settings have changed."""
    await hass.config_entries.async_reload(entry.entry_id)


def _remove_unknown_entities(hass: HomeAssistant, entry: GoeConfigEntry) -> None:
    """Remove the entities that are no longer had, which would stay as unavailable: what this version
    does not know, and what only an electrician is offered."""
    registry = er.async_get(hass)
    for found in er.async_entries_for_config_entry(registry, entry.entry_id):
        key = found.unique_id.removeprefix(f"{entry.runtime_data.serial}_")
        kept = {each.key for each in DESCRIBED[Platform(found.domain)]
                if (setting := getattr(each, "setting", None)) is None or offered(entry, setting)}
        if key not in kept:
            registry.async_remove(found.entity_id)


async def async_unload_entry(hass: HomeAssistant, entry: GoeConfigEntry) -> bool:
    """Take the entities away; the readings and the live connection stop with the entry."""
    async_remove_issues(hass, entry.entry_id)
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: GoeConfigEntry) -> None:
    """Remove what the mapping guide and the diagnostics stored."""
    await async_remove_mapping(hass, entry.entry_id)
    await async_remove_history(hass, entry.entry_id)
