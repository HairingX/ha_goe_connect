"""What is either so or not so at the charger."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from goe_connect import ChargingStatus, Reading
from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import GoeConfigEntry, GoeCoordinator
from .entity import GoeEntity

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class GoeBinarySensorDescription(BinarySensorEntityDescription):
    """A binary sensor, and how it is read."""

    value: Callable[[Reading], bool | None]


BINARY_SENSORS = (
    GoeBinarySensorDescription(
        key="car_connected",
        translation_key="car_connected",
        device_class=BinarySensorDeviceClass.PLUG,
        value=lambda reading: reading.car_connected,
    ),
    GoeBinarySensorDescription(
        key="charging",
        device_class=BinarySensorDeviceClass.BATTERY_CHARGING,
        value=lambda reading: None if reading.status is None
        else reading.status is ChargingStatus.CHARGING,
    ),
    GoeBinarySensorDescription(
        key="problem",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda reading: None if reading.status is None
        else reading.status is ChargingStatus.ERROR,
    ),
    GoeBinarySensorDescription(
        key="offers_power",
        translation_key="offers_power",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value=lambda reading: reading.state.offers_power,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GoeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the charger's binary sensors."""
    async_add_entities(GoeBinarySensor(entry.runtime_data, each) for each in BINARY_SENSORS)


class GoeBinarySensor(GoeEntity, BinarySensorEntity):
    """One thing that is so or not so."""

    def __init__(self, coordinator: GoeCoordinator, description: GoeBinarySensorDescription) -> None:
        """The binary sensor `description` tells of."""
        super().__init__(coordinator, description)
        self._value = description.value
        self.show(coordinator.data)

    def show(self, reading: Reading) -> None:
        """Take over what `reading` says of this binary sensor."""
        self._attr_is_on = self._value(reading)
