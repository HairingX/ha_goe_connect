"""The charger's firmware."""

from __future__ import annotations

from typing import Any

from goe_connect import Reading, newest, offered
from homeassistant.components.update import (
    UpdateDeviceClass,
    UpdateEntity,
    UpdateEntityDescription,
    UpdateEntityFeature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import GoeConfigEntry, GoeCoordinator
from .entity import GoeEntity, add_those_found

PARALLEL_UPDATES = 1

FIRMWARE = UpdateEntityDescription(
    key="firmware", translation_key="firmware", device_class=UpdateDeviceClass.FIRMWARE)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GoeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the firmware of a charger that says which it can install."""
    add_those_found(entry, async_add_entities, [FIRMWARE],
                    lambda _, reading: bool(offered(reading.values)), GoeFirmware)


class GoeFirmware(GoeEntity, UpdateEntity):
    """The firmware the charger runs, and the newest finished one it offers."""

    _attr_supported_features = UpdateEntityFeature.INSTALL | UpdateEntityFeature.SPECIFIC_VERSION
    # It is what shows that the firmware is being installed.
    shown_while_installing = True

    def __init__(self, coordinator: GoeCoordinator, description: UpdateEntityDescription) -> None:
        """The firmware of the coordinator's charger."""
        super().__init__(coordinator, description)
        self.show(coordinator.data)

    def show(self, reading: Reading) -> None:
        """Take over what `reading` says runs and is offered."""
        self._attr_installed_version = reading.state.firmware
        self._attr_latest_version = newest(reading.values) or reading.state.firmware

    async def async_install(self, version: str | None, backup: bool, **kwargs: Any) -> None:
        """Install `version`, or the newest finished one, and wait until the charger runs it."""
        await self.coordinator.async_install(version or self.latest_version or "")
