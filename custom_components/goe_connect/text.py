"""The texts a charger can be set to."""

from __future__ import annotations

import re
from dataclasses import dataclass

from goe_connect import TEXTS, Reading, TextSetting
from homeassistant.components.text import TextEntity, TextEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import GoeConfigEntry, GoeCoordinator
from .entity import (
    GoeEntity,
    add_those_found,
    enabled_at_first,
    numbered,
    offered,
    setting_category,
)

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class GoeTextDescription(TextEntityDescription):
    """A text, and the setting it is."""

    setting: TextSetting


TEXT_DESCRIPTIONS = tuple(
    GoeTextDescription(
        key=setting.name,
        translation_key=numbered(setting.name)[0],
        translation_placeholders=numbered(setting.name)[1],
        entity_category=setting_category(setting.everyday),
        entity_registry_enabled_default=enabled_at_first(setting),
        setting=setting,
    )
    for setting in TEXTS
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GoeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the texts this charger has."""
    add_those_found(entry, async_add_entities, TEXT_DESCRIPTIONS,
                    lambda each, reading: offered(entry, each.setting)
                    and each.setting.exists(reading.values), GoeText)


class GoeText(GoeEntity, TextEntity):
    """One text of the charger."""

    def __init__(self, coordinator: GoeCoordinator, description: GoeTextDescription) -> None:
        """The text `description` tells of."""
        super().__init__(coordinator, description)
        self._setting = description.setting
        self.show(coordinator.data)

    def show(self, reading: Reading) -> None:
        """Take over what `reading` says of this text."""
        value = self._setting.read(reading.values)
        self._attr_native_value = value
        # Home Assistant refuses to show a text outside its limits, so one the charger already has
        # widens them.
        fits = value is None or re.fullmatch(self._setting.pattern, value) is not None
        self._attr_pattern = self._setting.pattern if fits else None
        self._attr_native_max = max(self._setting.longest, len(value or ""))

    async def async_set_value(self, value: str) -> None:
        """Set the charger to `value`."""
        await self.coordinator.async_set(self._setting, value)
