"""What can be switched on and off at a charger."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from goe_connect import SWITCHES, Reading, SwitchSetting
from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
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
class GoeSwitchDescription(SwitchEntityDescription):
    """A switch, and the setting it is."""

    setting: SwitchSetting


SWITCH_DESCRIPTIONS = tuple(
    GoeSwitchDescription(
        key=setting.name,
        translation_key=setting.name,
        entity_category=setting_category(setting.everyday),
        entity_registry_enabled_default=enabled_at_first(setting),
        setting=setting,
    )
    for setting in SWITCHES
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GoeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the switches this charger has."""
    add_those_found(entry, async_add_entities, SWITCH_DESCRIPTIONS,
                    lambda each, reading: offered(entry, each.setting)
                    and each.setting.exists(reading.values), GoeSwitch)


class GoeSwitch(GoeEntity, SwitchEntity):
    """One switch of the charger."""

    def __init__(self, coordinator: GoeCoordinator, description: GoeSwitchDescription) -> None:
        """The switch `description` tells of."""
        super().__init__(coordinator, description)
        self._setting = description.setting
        self.show(coordinator.data)

    def show(self, reading: Reading) -> None:
        """Take over what `reading` says of this switch."""
        self._attr_is_on = self._setting.read(reading.values)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Switch it on."""
        await self.coordinator.async_set(self._setting, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Switch it off."""
        await self.coordinator.async_set(self._setting, False)
