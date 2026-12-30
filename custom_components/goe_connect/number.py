"""The numbers a charger can be set to."""

from __future__ import annotations

from dataclasses import dataclass

from goe_connect import NUMBERS, NumberSetting, Reading
from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberEntityDescription,
)
from homeassistant.const import (
    UnitOfElectricCurrent,
    UnitOfEnergy,
    UnitOfEnergyDistance,
    UnitOfPower,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import GoeConfigEntry, GoeCoordinator
from .entity import (
    GoeEntity,
    add_those_found,
    enabled_at_first,
    numbered,
    offered,
    price_unit,
    setting_category,
)

PARALLEL_UPDATES = 1

DEVICE_CLASSES: dict[str, NumberDeviceClass] = {
    UnitOfElectricCurrent.AMPERE: NumberDeviceClass.CURRENT,
    UnitOfEnergy.KILO_WATT_HOUR: NumberDeviceClass.ENERGY,
    UnitOfEnergyDistance.KILO_WATT_HOUR_PER_100_KM: NumberDeviceClass.ENERGY_DISTANCE,
    UnitOfPower.WATT: NumberDeviceClass.POWER,
    UnitOfTime.MINUTES: NumberDeviceClass.DURATION,
    UnitOfTime.SECONDS: NumberDeviceClass.DURATION,
}
"""What a setting is a number of, by its unit."""


@dataclass(frozen=True, kw_only=True)
class GoeNumberDescription(NumberEntityDescription):
    """A number, and the setting it is."""

    setting: NumberSetting


def _number(setting: NumberSetting) -> GoeNumberDescription:
    key, placeholders = numbered(setting.name)
    return GoeNumberDescription(
        key=setting.name,
        translation_key=key,
        translation_placeholders=placeholders,
        device_class=DEVICE_CLASSES.get(setting.unit or ""),
        native_unit_of_measurement=setting.unit,
        native_min_value=setting.low,
        native_step=setting.step,
        entity_category=setting_category(setting),
        entity_registry_enabled_default=enabled_at_first(setting),
        setting=setting,
    )


NUMBER_DESCRIPTIONS = tuple(_number(setting) for setting in NUMBERS)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GoeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the numbers this charger has."""
    add_those_found(entry, async_add_entities, NUMBER_DESCRIPTIONS,
                    lambda number, reading: offered(entry, number.setting)
                    and number.setting.exists(reading.values), GoeNumber)


class GoeNumber(GoeEntity, NumberEntity):
    """One number of the charger."""

    def __init__(self, coordinator: GoeCoordinator, description: GoeNumberDescription) -> None:
        """The number `description` tells of."""
        super().__init__(coordinator, description)
        self._setting = description.setting
        self.follows_tariffs = description.key == "price_limit"
        self.show(coordinator.data)

    def show(self, reading: Reading) -> None:
        """Take over what `reading` says of this number, and how high it can now be."""
        self._attr_native_value = self._setting.read(reading.values)
        self._attr_native_max_value = self._setting.highest(reading.values)
        if self.follows_tariffs:
            self._attr_native_unit_of_measurement = price_unit(self.coordinator.hass, reading)

    async def async_set_native_value(self, value: float) -> None:
        """Set the charger to `value`."""
        await self.coordinator.async_set(self._setting, value)
