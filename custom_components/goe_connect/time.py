"""The times of day a charger can be set to."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import time

from goe_connect import TIMES, Reading, TimeSetting
from homeassistant.components.time import TimeEntity, TimeEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import GoeConfigEntry, GoeCoordinator
from .entity import (
    GoeEntity,
    add_those_found,
    enabled_at_first,
    offered,
    setting_category,
)

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class GoeTimeDescription(TimeEntityDescription):
    """A time, and the setting it is."""

    setting: TimeSetting


TIME_DESCRIPTIONS = tuple(
    GoeTimeDescription(
        key=setting.name,
        translation_key=setting.name,
        entity_category=setting_category(setting.everyday),
        entity_registry_enabled_default=enabled_at_first(setting),
        setting=setting,
    )
    for setting in TIMES
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GoeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the times this charger has."""
    add_those_found(entry, async_add_entities, TIME_DESCRIPTIONS,
                    lambda each, reading: offered(entry, each.setting)
                    and each.setting.exists(reading.values), GoeTime)


class GoeTime(GoeEntity, TimeEntity):
    """One time of the charger."""

    def __init__(self, coordinator: GoeCoordinator, description: GoeTimeDescription) -> None:
        """The time `description` tells of."""
        super().__init__(coordinator, description)
        self._setting = description.setting
        self.show(coordinator.data)

    def show(self, reading: Reading) -> None:
        """Take over what `reading` says of this time."""
        self._attr_native_value = self._setting.read(reading.values)

    async def async_set_value(self, value: time) -> None:
        """Set the charger to `value`."""
        await self.coordinator.async_set(self._setting, value)
