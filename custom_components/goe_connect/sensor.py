"""What the charger is doing, when it means to charge, and what it measures."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import IntEnum
from typing import Any

from goe_connect import (
    DETAILS,
    ChargerError,
    ChargingPlan,
    ChargingStatus,
    Detail,
    Kind,
    Price,
    Reading,
    Reason,
    Tariff,
)
from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorExtraStoredData,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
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
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.typing import StateType
from homeassistant.util import dt as dt_util

from .const import LIVE, POLLING
from .coordinator import GoeConfigEntry, GoeCoordinator
from .entity import GoeEntity, add_those_found, numbered, price_unit
from .tariffs import PRICE_AREA, tariffs_of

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
        key="planned_deadline",
        translation_key="planned_deadline",
        device_class=SensorDeviceClass.TIMESTAMP,
        value=_planned(lambda plan: plan.deadline),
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
    GoeSensorDescription(
        key="last_started",
        translation_key="last_started",
        # Home Assistant holds the moment still while it only drifts, as two clocks do.
        device_class=SensorDeviceClass.UPTIME,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value=lambda reading: None if (uptime := reading.state.uptime) is None
        else dt_util.utcnow() - uptime,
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
        entity_registry_enabled_default=False,
        exists=lambda reading: index < len(reading.state.temperatures),
        value=value,
    )


TEMPERATURES = 6
"""The most temperature sensors a charger is known to have, and some to spare."""

DEVICE_CLASSES: dict[str, SensorDeviceClass] = {
    UnitOfElectricCurrent.AMPERE: SensorDeviceClass.CURRENT,
    UnitOfElectricPotential.VOLT: SensorDeviceClass.VOLTAGE,
    UnitOfEnergy.KILO_WATT_HOUR: SensorDeviceClass.ENERGY,
    UnitOfFrequency.HERTZ: SensorDeviceClass.FREQUENCY,
    UnitOfPower.WATT: SensorDeviceClass.POWER,
    UnitOfTime.SECONDS: SensorDeviceClass.DURATION,
    UnitOfTime.MILLISECONDS: SensorDeviceClass.DURATION,
    PERCENTAGE: SensorDeviceClass.POWER_FACTOR,
}
"""What a detail measures, by its unit."""

MEASUREMENTS = frozenset({
    "average_battery_power", "average_grid_power", "average_power", "average_solar_power",
    "battery_power", "grid_power", "load_balancing_current", "phases_in_use", "power_factor_l1",
    "power_factor_l2", "power_factor_l3", "power_factor_n", "power_n", "present_price",
    "solar_current_change", "solar_current_limit", "solar_power", "solar_power_change",
    "voltage_n",
})
"""The details that go up and down. The other numbers are limits, or count energy or errors."""

EVERYDAY = frozenset({"present_price"})
"""The details that are enabled when they are first added: the price now belongs with the price
limit."""

LONGEST_STATE = 255

SAME_MOMENT = timedelta(seconds=5)
"""How far apart two answers can place the same moment, by how long each was on its way."""

def _state_class(detail: Detail) -> SensorStateClass | None:
    if detail.name in MEASUREMENTS:
        return SensorStateClass.MEASUREMENT
    if detail.unit == UnitOfEnergy.KILO_WATT_HOUR:
        return SensorStateClass.TOTAL_INCREASING
    return None


def _moment(detail: Detail) -> Callable[[Reading], datetime | None]:
    """When something happened."""

    def value(reading: Reading) -> datetime | None:
        ago = detail.read(reading.values)
        return None if ago is None else dt_util.utcnow() - timedelta(seconds=float(ago))

    return value


def _detail(detail: Detail) -> GoeSensorDescription:
    """One of the charger's less used values."""
    key, placeholders = numbered(detail.name)
    device_class = DEVICE_CLASSES.get(detail.unit or "")
    options = None
    value: Callable[[Reading], StateType | datetime] = lambda reading: detail.read(reading.values)
    if detail.kind is Kind.TEXT:
        # Home Assistant takes no state longer than this.
        value = lambda reading: None if (text := detail.read(reading.values)) is None else str(
            text)[:LONGEST_STATE]
    if detail.kind is Kind.SINCE_START:
        device_class, value = SensorDeviceClass.TIMESTAMP, _moment(detail)
    elif detail.kind is Kind.CHOICE:
        device_class, options = SensorDeviceClass.ENUM, [name for name, _ in detail.choices]
    return GoeSensorDescription(
        key=detail.name,
        translation_key=key,
        translation_placeholders=placeholders,
        device_class=device_class,
        state_class=_state_class(detail),
        native_unit_of_measurement=detail.unit,
        options=options,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=detail.name in EVERYDAY,
        exists=lambda reading: detail.exists(reading.values),
        value=value,
    )


CONNECTION = SensorEntityDescription(
    key="connection",
    translation_key="connection",
    device_class=SensorDeviceClass.ENUM,
    options=[LIVE, POLLING],
    entity_category=EntityCategory.DIAGNOSTIC,
)
"""How the charger is followed now: as it sends its values, or by asking it."""

@dataclass(frozen=True, kw_only=True)
class GoeTariffDescription(SensorEntityDescription):
    """A sensor of the tariff the charger is set to, and what of the tariff it shows."""

    value: Callable[[Tariff], str]


TARIFF_SENSORS = (
    GoeTariffDescription(
        key="tariff_country",
        translation_key="tariff_country",
        entity_category=EntityCategory.DIAGNOSTIC,
        # In small letters, as a state that is named in the user's language has to be.
        value=lambda tariff: tariff.country.lower(),
    ),
    GoeTariffDescription(
        key="tariff_supplier",
        translation_key="tariff_supplier",
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda tariff: tariff.supplier,
    ),
    GoeTariffDescription(
        key="tariff",
        translation_key="tariff",
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda tariff: tariff.name,
    ),
)
"""The country, the supplier and the tariff the charger takes its prices from, as go-e's app
shows them. The charger has only a number for them; the rest is in go-e's list of tariffs."""

PRICE_LIST_UNTIL = GoeSensorDescription(
    key="price_list_until",
    translation_key="price_list_until",
    device_class=SensorDeviceClass.TIMESTAMP,
    entity_category=EntityCategory.DIAGNOSTIC,
    value=lambda reading: prices[-1].end if (prices := reading.prices) else None,
    exists=lambda reading: reading.prices is not None,
)
"""When the last price the charger has ends: it moves a day ahead when the charger gets the next
day's prices."""

PLANNED_SLOTS = SensorEntityDescription(
    key="planned_slots",
    translation_key="planned_slots",
)
"""How many hours or quarters the charger has chosen, with each of them as an attribute: the
planned start and end do not tell which ones between them."""

PRICE_LIST = SensorEntityDescription(
    key="price_list",
    translation_key="price_list",
    entity_category=EntityCategory.DIAGNOSTIC,
)
"""How many prices the charger has, with the prices themselves as an attribute."""

ENDS = "prices_end"
"""What the end of the last price is kept as over a restart."""

PRICE_LIST_UPDATED = SensorEntityDescription(
    key="price_list_updated",
    translation_key="price_list_updated",
    device_class=SensorDeviceClass.TIMESTAMP,
    entity_category=EntityCategory.DIAGNOSTIC,
    entity_registry_enabled_default=False,
)
"""When the charger last sent other prices than it had, apart from those that were over."""

TIME_SYNC = "tsss"
"""The charger's value that tells of its setting the clock from a time server."""
SYNCHRONISED = 1
"""What it is for about a second each time the clock has been set, once an hour on a
go-eCharger_V5 with firmware 59.4; else it is 0 (seen 2026-12-31)."""

CLOCK_SYNCHRONISED = SensorEntityDescription(
    key="clock_synchronised",
    translation_key="clock_synchronised",
    device_class=SensorDeviceClass.TIMESTAMP,
    entity_category=EntityCategory.DIAGNOSTIC,
    entity_registry_enabled_default=False,
)
"""When the charger was last seen to have set its clock from a time server."""

CLOCK_AHEAD = SensorEntityDescription(
    key="clock_ahead",
    translation_key="clock_ahead",
    device_class=SensorDeviceClass.DURATION,
    state_class=SensorStateClass.MEASUREMENT,
    native_unit_of_measurement=UnitOfTime.SECONDS,
    suggested_display_precision=1,
    entity_category=EntityCategory.DIAGNOSTIC,
    entity_registry_enabled_default=False,
)
"""How many seconds the charger's clock is ahead of Home Assistant's; below 0 when it is behind."""

SENSORS = (
    *STATUS_AND_PLAN,
    PRICE_LIST_UNTIL,
    *MEASURED,
    *(sensor for index in range(3) for sensor in _phase(index)),
    *(_temperature(index) for index in range(TEMPERATURES)),
    *(_detail(detail) for detail in DETAILS if detail.kind is not Kind.YES_NO),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GoeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors this charger has."""
    add_those_found(entry, async_add_entities, SENSORS,
                    lambda sensor, reading: sensor.exists(reading), GoeSensor)
    add_those_found(entry, async_add_entities, TARIFF_SENSORS,
                    lambda _, reading: PRICE_AREA in reading.values, GoeTariffSensor)
    async_add_entities([GoePlannedSlotsSensor(entry.runtime_data, PLANNED_SLOTS)])
    add_those_found(entry, async_add_entities, (PRICE_LIST,),
                    lambda _, reading: reading.prices is not None, GoePriceListSensor)
    add_those_found(entry, async_add_entities, (PRICE_LIST_UPDATED,),
                    lambda _, reading: reading.prices is not None, GoePriceListUpdatedSensor)
    add_those_found(entry, async_add_entities, (CLOCK_SYNCHRONISED,),
                    lambda _, reading: TIME_SYNC in reading.values, GoeClockSynchronisedSensor)
    async_add_entities([GoeConnectionSensor(entry.runtime_data),
                        GoeClockAheadSensor(entry.runtime_data, CLOCK_AHEAD)])


class GoeClockAheadSensor(GoeEntity, SensorEntity):
    """How far the charger's clock is off."""

    follows_checks = True

    def __init__(self, coordinator: GoeCoordinator, description: SensorEntityDescription) -> None:
        """The sensor of the coordinator's charger."""
        super().__init__(coordinator, description)
        self.show(coordinator.data)

    def show(self, reading: Reading) -> None:
        """Take over how far it was off when the charger was last asked for its time."""
        ahead = self.coordinator.clock_ahead
        self._attr_native_value = None if ahead is None else round(ahead, 1)


class GoeClockSynchronisedSensor(GoeEntity, RestoreSensor):
    """When the charger was last seen to set its clock from a time server. It only says so for part
    of a second, so it is seen while the charger is followed live, and seldom while it is asked.
    Kept over a restart of Home Assistant."""

    def __init__(self, coordinator: GoeCoordinator, description: SensorEntityDescription) -> None:
        """The sensor of the coordinator's charger."""
        super().__init__(coordinator, description)
        self._before = coordinator.data.values.get(TIME_SYNC)

    async def async_added_to_hass(self) -> None:
        """Take over the moment that was shown before Home Assistant restarted."""
        await super().async_added_to_hass()
        last = await self.async_get_last_sensor_data()
        if last is not None and isinstance(last.native_value, datetime):
            self._attr_native_value = last.native_value

    def show(self, reading: Reading) -> None:
        """Note the moment the charger says that its clock has been set."""
        before, self._before = self._before, reading.values.get(TIME_SYNC)
        if self._before == SYNCHRONISED != before:
            self._attr_native_value = dt_util.utcnow()
        # One that was asked for is looked for over HTTP, and can be missing in what is sent.
        asked, shown = self.coordinator.clock_synchronised_at, self._attr_native_value
        if asked is not None and (not isinstance(shown, datetime) or asked > shown):
            self._attr_native_value = asked


class GoePlannedSlotsSensor(GoeEntity, SensorEntity):
    """The hours or quarters the charger has chosen to charge in."""

    def __init__(self, coordinator: GoeCoordinator, description: SensorEntityDescription) -> None:
        """The sensor of the coordinator's charger."""
        super().__init__(coordinator, description)
        self.show(coordinator.data)

    def show(self, reading: Reading) -> None:
        """Take over the plan in `reading`; unknown without one."""
        plan = reading.plan
        self._attr_native_value = None if plan is None else len(plan.slots)
        self._attr_extra_state_attributes = {} if plan is None else {
            "slot_minutes": _minutes(plan.slot_length),
            "slots": [slot.isoformat() for slot in plan.slots],
        }


class GoePriceListSensor(GoeEntity, SensorEntity):
    """The prices the charger has now and plans by. It only sends them over the live connection,
    so they are unknown while it is asked."""

    follows_tariffs = True

    def __init__(self, coordinator: GoeCoordinator, description: SensorEntityDescription) -> None:
        """The sensor of the coordinator's charger."""
        super().__init__(coordinator, description)
        self.show(coordinator.data)

    def show(self, reading: Reading) -> None:
        """Take over the prices in `reading`."""
        prices = reading.prices
        self._attr_native_value = None if prices is None else len(prices)
        self._attr_extra_state_attributes = {} if prices is None else {
            "unit": price_unit(self.coordinator.hass, reading),
            # Kept in the history, to see afterwards what the charger planned by. Without the
            # end of each, two days of quarters stay below what the history keeps of one state.
            "prices": [{"start": price.start.isoformat(), "price": price.price}
                       for price in prices],
        }


@dataclass
class PricesExtraData(SensorExtraStoredData):
    """The moment the prices came, with when the last of them ends."""

    prices_end: str | None

    def as_dict(self) -> dict[str, Any]:
        """What is written to the file."""
        return {**super().as_dict(), ENDS: self.prices_end}


class GoePriceListUpdatedSensor(GoeEntity, RestoreSensor):
    """When the charger last sent other prices than it had. Kept over a restart of Home Assistant,
    as the charger does not say it itself.

    Prices that came while the charger was not followed came at a moment nobody saw: it is then
    unknown, and not the moment they were first seen."""

    def __init__(self, coordinator: GoeCoordinator, description: SensorEntityDescription) -> None:
        """The sensor of the coordinator's charger."""
        super().__init__(coordinator, description)
        # It is added when the charger first has a list, which can be empty.
        self._before: tuple[Price, ...] = coordinator.data.prices or ()
        self._connection = self._connections()
        """The live connection the prices before came over."""

    def _connections(self) -> int:
        live = self.coordinator.live
        return 0 if live is None else live.connections

    @property
    def extra_restore_state_data(self) -> PricesExtraData:
        """What is kept over a restart: the moment, and when the prices it is of end."""
        return PricesExtraData(
            self.native_value, self.native_unit_of_measurement,
            self._before[-1].end.isoformat() if self._before else None)

    async def async_added_to_hass(self) -> None:
        """Take over the moment that was shown before Home Assistant restarted."""
        await super().async_added_to_hass()
        last, extra = await self.async_get_last_sensor_data(), await self.async_get_last_extra_data()
        if last is not None and isinstance(last.native_value, datetime):
            self._attr_native_value = last.native_value
        ended = None if extra is None else extra.as_dict().get(ENDS)
        if ended is not None and self._before and ended != self._before[-1].end.isoformat():
            # Other prices came while Home Assistant was not running.
            self._attr_native_value = None

    def show(self, reading: Reading) -> None:
        """Note the moment when the prices are others than before. A price that is over and so
        left out is no change."""
        prices = reading.prices
        if not prices:
            return
        before, self._before = self._before, prices
        connection, self._connection = self._connection, self._connections()
        if prices != tuple(price for price in before if price.start >= prices[0].start):
            self._attr_native_value = dt_util.utcnow() if connection == self._connection else None


class GoeTariffSensor(GoeEntity, SensorEntity):
    """One thing about the tariff the charger is set to."""

    follows_tariffs = True

    def __init__(self, coordinator: GoeCoordinator, description: GoeTariffDescription) -> None:
        """The sensor `description` tells of."""
        super().__init__(coordinator, description)
        self._value = description.value
        self.show(coordinator.data)

    def show(self, reading: Reading) -> None:
        """Take over what go-e's list says of the charger's price area; unknown for a tariff that
        is not in the list, whose number the price area itself shows."""
        tariff = tariffs_of(self.coordinator.hass).of(reading)
        self._attr_native_value = None if tariff is None else self._value(tariff)[:LONGEST_STATE]


class GoeConnectionSensor(GoeEntity, SensorEntity):
    """How the charger is followed now."""

    def __init__(self, coordinator: GoeCoordinator) -> None:
        """The sensor of the coordinator's connection."""
        super().__init__(coordinator, CONNECTION)
        self.show(coordinator.data)

    def show(self, reading: Reading) -> None:
        """Take over how the reading came."""
        self._attr_native_value = LIVE if self.coordinator.charger.live else POLLING


class GoeSensor(GoeEntity, SensorEntity):
    """One value of the charger."""

    def __init__(self, coordinator: GoeCoordinator, description: GoeSensorDescription) -> None:
        """The sensor `description` tells of."""
        super().__init__(coordinator, description)
        self._value = description.value
        self.follows_tariffs = description.key == "present_price"
        self.show(coordinator.data)

    def show(self, reading: Reading) -> None:
        """Take over what `reading` says of this sensor."""
        value, shown = self._value(reading), self._attr_native_value
        if self.follows_tariffs:
            self._attr_native_unit_of_measurement = price_unit(self.coordinator.hass, reading)
        # A moment is held still while the charger speaks of the same one.
        if not (isinstance(value, datetime) and isinstance(shown, datetime)
                and abs(value - shown) <= SAME_MOMENT):
            self._attr_native_value = value
