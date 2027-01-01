"""What is either so or not so at the charger."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from goe_connect import DETAILS, ChargingStatus, Detail, Kind, Reading
from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import GoeConfigEntry, GoeCoordinator
from .entity import GoeEntity, add_those_found, numbered

PARALLEL_UPDATES = 0

CONNECTIONS = frozenset({"mqtt_connected", "ocpp_connected"})


@dataclass(frozen=True, kw_only=True)
class GoeBinarySensorDescription(BinarySensorEntityDescription):
    """A binary sensor, and how it is read."""

    value: Callable[[Reading], bool | None]
    exists: Callable[[Reading], bool] = lambda _: True
    """Whether this charger has it at all."""


def _detail(detail: Detail) -> GoeBinarySensorDescription:
    """One of the charger's less used values."""
    key, placeholders = numbered(detail.name)

    def value(reading: Reading) -> bool | None:
        found = detail.read(reading.values)
        return found if isinstance(found, bool) else None

    return GoeBinarySensorDescription(
        key=detail.name,
        translation_key=key,
        translation_placeholders=placeholders,
        device_class=BinarySensorDeviceClass.CONNECTIVITY if detail.name in CONNECTIONS else None,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        exists=lambda reading: detail.exists(reading.values),
        value=value,
    )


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
    *(_detail(detail) for detail in DETAILS if detail.kind is Kind.YES_NO),
)


HTTP = BinarySensorEntityDescription(
    key="http",
    translation_key="http",
    device_class=BinarySensorDeviceClass.CONNECTIVITY,
    entity_category=EntityCategory.DIAGNOSTIC,
    entity_registry_enabled_default=False,
)
"""Whether the charger's web server answers, which it is set through and read by when it is not
followed live."""


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GoeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the binary sensors this charger has."""
    add_those_found(entry, async_add_entities, BINARY_SENSORS,
                    lambda sensor, reading: sensor.exists(reading), GoeBinarySensor)
    async_add_entities([GoeHttpSensor(entry.runtime_data, HTTP)])


class GoeHttpSensor(GoeEntity, BinarySensorEntity):
    """Whether the charger answers over HTTP. Shown also when nothing else can be."""

    always_shown = True
    follows_checks = True

    def __init__(
        self, coordinator: GoeCoordinator, description: BinarySensorEntityDescription
    ) -> None:
        """The sensor of the coordinator's charger."""
        super().__init__(coordinator, description)
        self.show(coordinator.data)

    def show(self, reading: Reading) -> None:
        """Take over whether it answered when it was last asked for that."""
        self._attr_is_on = self.coordinator.http_answers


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
