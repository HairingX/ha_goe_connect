"""What can be chosen at a charger."""

from __future__ import annotations

from dataclasses import dataclass

from goe_connect import CHOICES, ChoiceSetting, Reading
from homeassistant.components.select import SelectEntity, SelectEntityDescription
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
class GoeSelectDescription(SelectEntityDescription):
    """A select, and the setting it is."""

    setting: ChoiceSetting


SELECT_DESCRIPTIONS = tuple(
    GoeSelectDescription(
        key=setting.name,
        translation_key=setting.name,
        options=list(setting.choices),
        entity_category=setting_category(setting.everyday),
        entity_registry_enabled_default=enabled_at_first(setting),
        setting=setting,
    )
    for setting in CHOICES
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GoeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the selects this charger has."""
    add_those_found(entry, async_add_entities, SELECT_DESCRIPTIONS,
                    lambda each, reading: offered(entry, each.setting)
                    and each.setting.exists(reading.values), GoeSelect)


class GoeSelect(GoeEntity, SelectEntity):
    """One choice of the charger."""

    def __init__(self, coordinator: GoeCoordinator, description: GoeSelectDescription) -> None:
        """The select `description` tells of."""
        super().__init__(coordinator, description)
        self._setting = description.setting
        self.show(coordinator.data)

    def show(self, reading: Reading) -> None:
        """Take over what `reading` says of this choice."""
        self._attr_current_option = self._setting.read(reading.values)

    async def async_select_option(self, option: str) -> None:
        """Choose `option`."""
        await self.coordinator.async_set(self._setting, option)
