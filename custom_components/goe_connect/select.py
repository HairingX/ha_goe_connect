"""What can be chosen at a charger."""

from __future__ import annotations

from dataclasses import dataclass

from goe_connect import CARS, CHOICES, Car, ChoiceSetting, Reading, car, fits
from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .cars import own_cars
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


STANDARD = CARS[0]
"""What a car that is not in go-e's list is to the charger."""

CAR = SelectEntityDescription(
    key="car", translation_key="car", options=[each.name for each in CARS])
"""The car, which sets what that car needs along with it."""


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GoeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the selects this charger has."""
    add_those_found(entry, async_add_entities, SELECT_DESCRIPTIONS,
                    lambda each, reading: offered(entry, each.setting)
                    and each.setting.exists(reading.values), GoeSelect)
    add_those_found(entry, async_add_entities, [CAR],
                    lambda _, reading: "ct" in reading.values, GoeCar)


class GoeCar(GoeEntity, SelectEntity):
    """The car that charges here.

    A car of the owner's own is the standard car to the charger, with other values: go-e's app
    stops working with a name it does not know. Which of them it is, is told from those values.
    """

    def __init__(self, coordinator: GoeCoordinator, description: SelectEntityDescription) -> None:
        """The car of the coordinator's charger, from go-e's list and its owner's own."""
        super().__init__(coordinator, description)
        self._own = own_cars(coordinator.config_entry)
        self._chosen: Car | None = None
        """The car of the owner's own that was chosen here, as two of them can have the same values."""
        self._attr_options = [each.name for each in (*CARS, *self._own)]
        self.show(coordinator.data)

    def show(self, reading: Reading) -> None:
        """Take over which car `reading` says is chosen; unknown for a name that is not in the list."""
        found = car(reading.values)
        if found is STANDARD:
            fitting = [each for each in self._own if fits(each, reading.values)]
            if self._chosen not in fitting:
                # The standard car itself comes first when the charger has its values.
                first = None if fits(STANDARD, reading.values) or not fitting else fitting[0]
                self._chosen = first
            found = self._chosen or found
        else:
            self._chosen = None
        self._attr_current_option = None if found is None else found.name

    async def async_select_option(self, option: str) -> None:
        """Choose the car `option`."""
        wanted = next(each for each in (*CARS, *self._own) if each.name == option)
        before, self._chosen = self._chosen, wanted if wanted in self._own else None
        await self.coordinator.async_set_car(wanted, before)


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
