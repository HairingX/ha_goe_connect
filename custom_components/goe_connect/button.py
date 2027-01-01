"""What a charger can be told to do."""

from __future__ import annotations

from dataclasses import dataclass

from goe_connect import ACTIONS, Action, Reading
from homeassistant.components.button import (
    ButtonDeviceClass,
    ButtonEntity,
    ButtonEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import GoeConfigEntry, GoeCoordinator
from .entity import GoeEntity, add_those_found, numbered

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class GoeButtonDescription(ButtonEntityDescription):
    """A button, and what it does."""

    action: Action


BUTTON_DESCRIPTIONS = tuple(
    GoeButtonDescription(
        key=action.name,
        translation_key=numbered(action.name)[0],
        translation_placeholders=numbered(action.name)[1],
        device_class=ButtonDeviceClass.RESTART if action.name == "restart" else None,
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
        action=action,
    )
    for action in ACTIONS
)


INTERNET_TIME = "tse"
"""The charger's value that is whether it sets its clock from a time server."""

SYNC_CLOCK = ButtonEntityDescription(
    key="sync_clock", translation_key="sync_clock", entity_category=EntityCategory.CONFIG,
    entity_registry_enabled_default=False)
"""Lets the charger set its clock from its time server now, as go-e's app does."""


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GoeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the buttons this charger has."""
    add_those_found(entry, async_add_entities, BUTTON_DESCRIPTIONS,
                    lambda each, reading: each.action.exists(reading.values), GoeButton)
    add_those_found(entry, async_add_entities, (SYNC_CLOCK,),
                    lambda _, reading: INTERNET_TIME in reading.values, GoeSyncClockButton)


class GoeSyncClockButton(GoeEntity, ButtonEntity):
    """Sets the charger's clock from the internet."""

    def show(self, reading: Reading) -> None:
        """A button shows nothing of a reading."""

    async def async_press(self) -> None:
        """Let the charger set its clock."""
        await self.coordinator.async_sync_clock()


class GoeButton(GoeEntity, ButtonEntity):
    """One thing the charger can be told to do."""

    def __init__(self, coordinator: GoeCoordinator, description: GoeButtonDescription) -> None:
        """The button `description` tells of."""
        super().__init__(coordinator, description)
        self._action = description.action

    def show(self, reading: Reading) -> None:
        """A button shows nothing of a reading."""

    async def async_press(self) -> None:
        """Tell the charger to do it."""
        await self.coordinator.async_run(self._action)
