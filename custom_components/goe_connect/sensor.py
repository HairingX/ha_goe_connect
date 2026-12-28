"""What the charger is doing, when it means to charge, and what it measures."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import IntEnum

from goe_connect import ChargerError, ChargingPlan, ChargingStatus, Mode, Reading, Reason
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfFrequency,
    UnitOfPower,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.typing import StateType

from .coordinator import GoeConfigEntry, GoeCoordinator
from .entity import GoeEntity

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class GoeSensorDescription(SensorEntityDescription):
    """A sensor, and how it is read."""

    value: Callable[[Reading], StateType | datetime]
    exists: Callable[[Reading], bool] = lambda _: True
    """Whether this charger has it at all."""


def _slug(member: IntEnum | None) -> str | None:
    return None if member is None else member.name.lower()


def _slugs(kind: type[IntEnum]) -> list[str]:
    return [member.name.lower() for member in kind]


def _planned[T](read: Callable[[ChargingPlan], T | None]) -> Callable[[Reading], T | None]:
    """What `read` finds in the charger's plan; None without one."""
    return lambda reading: None if (plan := reading.plan) is None else read(plan)


def _minutes(length: timedelta) -> float:
    return length / timedelta(minutes=1)


STATUS_AND_PLAN = (
    GoeSensorDescription(
        key="status",
        translation_key="status",
        device_class=SensorDeviceClass.ENUM,
        options=[str(status) for status in ChargingStatus],
        value=lambda reading: reading.status,
    ),
    GoeSensorDescription(
        key="planned_start",
        translation_key="planned_start",
        device_class=SensorDeviceClass.TIMESTAMP,
        value=_planned(lambda plan: plan.start),
    ),
    GoeSensorDescription(
        key="planned_end",
        translation_key="planned_end",
        device_class=SensorDeviceClass.TIMESTAMP,
        value=_planned(lambda plan: plan.end),
    ),
    GoeSensorDescription(
        key="planned_charging_time",
        translation_key="planned_charging_time",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        suggested_display_precision=0,
        value=_planned(lambda plan: _minutes(plan.charging_time)),
    ),
    GoeSensorDescription(
        key="ready_by",
        translation_key="ready_by",
        device_class=SensorDeviceClass.TIMESTAMP,
        value=_planned(lambda plan: plan.deadline),
    ),
    GoeSensorDescription(
        key="mode",
        translation_key="mode",
        device_class=SensorDeviceClass.ENUM,
        options=_slugs(Mode),
        value=lambda reading: _slug(reading.state.mode),
    ),
    GoeSensorDescription(
        key="reason",
        translation_key="reason",
        device_class=SensorDeviceClass.ENUM,
        entity_category=EntityCategory.DIAGNOSTIC,
        options=_slugs(Reason),
        value=lambda reading: _slug(reading.state.reason),
    ),
    GoeSensorDescription(
        key="error",
        translation_key="error",
        device_class=SensorDeviceClass.ENUM,
        entity_category=EntityCategory.DIAGNOSTIC,
        options=_slugs(ChargerError),
        value=lambda reading: _slug(reading.state.error),
    ),
)

MEASURED = (
    GoeSensorDescription(
        key="power",
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT,
        suggested_unit_of_measurement=UnitOfPower.KILO_WATT,
        suggested_display_precision=1,
        value=lambda reading: reading.state.power,
    ),
    GoeSensorDescription(
        key="session_energy",
        translation_key="session_energy",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.WATT_HOUR,
        suggested_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
        value=lambda reading: reading.state.session_energy,
    ),
    GoeSensorDescription(
        key="total_energy",
        translation_key="total_energy",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.WATT_HOUR,
        suggested_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=1,
        value=lambda reading: reading.state.total_energy,
    ),
    GoeSensorDescription(
        key="wanted_energy",
        translation_key="wanted_energy",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.WATT_HOUR,
        suggested_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=1,
        value=lambda reading: reading.state.wanted_energy,
    ),
    GoeSensorDescription(
        key="requested_current",
        translation_key="requested_current",
        device_class=SensorDeviceClass.CURRENT,
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        value=lambda reading: reading.state.requested_current,
    ),
    GoeSensorDescription(
        key="allowed_current",
        translation_key="allowed_current",
        device_class=SensorDeviceClass.CURRENT,
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value=lambda reading: reading.state.allowed_current,
    ),
    GoeSensorDescription(
        key="cable_current",
        translation_key="cable_current",
        device_class=SensorDeviceClass.CURRENT,
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value=lambda reading: reading.state.cable_current,
    ),
    GoeSensorDescription(
        key="frequency",
        device_class=SensorDeviceClass.FREQUENCY,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfFrequency.HERTZ,
        suggested_display_precision=2,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value=lambda reading: reading.state.frequency,
    ),
    GoeSensorDescription(
        key="signal_strength",
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value=lambda reading: reading.state.signal_strength,
    ),
    GoeSensorDescription(
        key="restarts",
        translation_key="restarts",
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value=lambda reading: reading.state.restarts,
    ),
)


def _phase(index: int) -> tuple[GoeSensorDescription, ...]:
    """What is measured on one phase, counted from 0."""
    phase = str(index + 1)
    return (
        GoeSensorDescription(
            key=f"power_l{phase}",
            translation_key="phase_power",
            translation_placeholders={"phase": phase},
            device_class=SensorDeviceClass.POWER,
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement=UnitOfPower.WATT,
            suggested_unit_of_measurement=UnitOfPower.KILO_WATT,
            suggested_display_precision=1,
            entity_category=EntityCategory.DIAGNOSTIC,
            entity_registry_enabled_default=False,
            value=lambda reading: reading.state.phase_powers[index],
        ),
        GoeSensorDescription(
            key=f"voltage_l{phase}",
            translation_key="phase_voltage",
            translation_placeholders={"phase": phase},
            device_class=SensorDeviceClass.VOLTAGE,
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement=UnitOfElectricPotential.VOLT,
            suggested_display_precision=0,
            entity_category=EntityCategory.DIAGNOSTIC,
            entity_registry_enabled_default=False,
            value=lambda reading: reading.state.voltages[index],
        ),
        GoeSensorDescription(
            key=f"current_l{phase}",
            translation_key="phase_current",
            translation_placeholders={"phase": phase},
            device_class=SensorDeviceClass.CURRENT,
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
            suggested_display_precision=1,
            entity_category=EntityCategory.DIAGNOSTIC,
            entity_registry_enabled_default=False,
            value=lambda reading: reading.state.currents[index],
        ),
    )


def _temperature(index: int) -> GoeSensorDescription:
    """One of the charger's temperature sensors, counted from 0."""

    def value(reading: Reading) -> float | None:
        found = reading.state.temperatures
        return found[index] if index < len(found) else None

    return GoeSensorDescription(
        key=f"temperature_{index + 1}",
        translation_key="temperature",
        translation_placeholders={"number": str(index + 1)},
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=0,
        entity_category=EntityCategory.DIAGNOSTIC,
        exists=lambda reading: index < len(reading.state.temperatures),
        value=value,
    )


TEMPERATURES = 6
"""The most temperature sensors a charger is known to have, and some to spare."""

SENSORS = (
    *STATUS_AND_PLAN,
    *MEASURED,
    *(sensor for index in range(3) for sensor in _phase(index)),
    *(_temperature(index) for index in range(TEMPERATURES)),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GoeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors this charger has, and later those it turns out to have."""
    coordinator = entry.runtime_data
    missing = list(SENSORS)

    @callback
    def add_found() -> None:
        found = [each for each in missing if each.exists(coordinator.data)]
        if found:
            missing[:] = [each for each in missing if each not in found]
            async_add_entities(GoeSensor(coordinator, each) for each in found)

    add_found()
    entry.async_on_unload(coordinator.async_add_listener(add_found))


class GoeSensor(GoeEntity, SensorEntity):
    """One value of the charger."""

    def __init__(self, coordinator: GoeCoordinator, description: GoeSensorDescription) -> None:
        """The sensor `description` tells of."""
        super().__init__(coordinator, description)
        self._value = description.value
        self.show(coordinator.data)

    def show(self, reading: Reading) -> None:
        """Take over what `reading` says of this sensor."""
        self._attr_native_value = self._value(reading)
