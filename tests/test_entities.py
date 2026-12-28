"""What each entity shows."""

from __future__ import annotations

import json
import math
from typing import cast

import pytest
from goe_connect.testing import SimulatedCharger
from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry

from .conftest import Later, state


@pytest.mark.usefixtures("every_entity_enabled")
async def test_everything_a_waiting_charger_shows(
    hass: HomeAssistant, config_entry: MockConfigEntry, loaded: MockConfigEntry
) -> None:
    shown = {found.entity_id.removeprefix("sensor.charger_"): state(hass, found.entity_id).state
             for found in er.async_entries_for_config_entry(er.async_get(hass), loaded.entry_id)
             if found.domain == "sensor"}
    assert shown == {
        "status": "waiting_for_cheaper_power",
        "planned_start": "2026-12-29T02:00:00+00:00",
        "planned_end": "2026-12-29T02:46:36+00:00",
        "planned_charging_time": "46.6",
        "ready_by": "2026-12-29T05:00:00+00:00",
        "charging_mode": "ready_by",
        "reason": "ready_by_waiting",
        "error": "none",
        "power": "0.0",
        "energy_since_connected": "0.08737626868",
        "total_energy": "3041.04",
        "energy_to_charge": "8.084",
        "charging_current": "16",
        "allowed_current": STATE_UNKNOWN,
        "cable_limit": "32",
        "frequency": "50.00899887",
        "signal_strength": "-47",
        "restarts": "21",
        "power_l1": "0.0", "power_l2": "0.0", "power_l3": "0.0",
        "voltage_l1": "228.4700012", "voltage_l2": "228.7799988", "voltage_l3": "228.7799988",
        "current_l1": "0.0", "current_l2": "0.0", "current_l3": "0.0",
        "temperature_1": "29.5", "temperature_2": "24.5",
    }


async def test_a_charging_car(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    charger.values |= {"car": 2, "modelStatus": 10, "alw": True, "nrg": [
        230, 231, 229, 1, 15, 15, 15, 3450, 3465, 3435, 0, 10350, 100, 100, 100, 0]}
    await later()
    assert state(hass, "sensor.charger_status").state == "charging"
    assert state(hass, "sensor.charger_power").state == "10.35"
    assert state(hass, "binary_sensor.charger_charging").state == "on"
    assert state(hass, "binary_sensor.charger_car").state == "on"


async def test_the_planned_end_stays_while_the_car_charges(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    end = state(hass, "sensor.charger_planned_end").state
    plan = cast(dict[str, object], charger.values["atp"])
    charger.values |= {"car": 2, "modelStatus": 10, "alw": True, "atp": plan | {
        "neededTime": "00:04:36", "remainingTime": "02:18:00"}}
    await later()
    assert state(hass, "sensor.charger_planned_end").state == end
    assert state(hass, "sensor.charger_planned_charging_time").state == "4.6"


async def test_a_car_that_is_done_has_no_plan(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    charger.values["wh"] = 8084
    await later()
    assert state(hass, "sensor.charger_status").state == "done"
    assert state(hass, "sensor.charger_planned_start").state == STATE_UNKNOWN


async def test_temperatures_the_charger_gives_later_get_their_sensors(
    hass: HomeAssistant, config_entry: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    charger.values["tma"] = None
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.charger_temperature_1") is None
    charger.values["tma"] = [20.5]
    await later()
    assert state(hass, "sensor.charger_temperature_1").state == "20.5"
    assert hass.states.get("sensor.charger_temperature_2") is None


async def test_a_number_that_is_no_measurement_is_unknown_and_never_the_old_one(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    charger.answer = (200, json.dumps(charger.values | {"nrg": [math.nan] * 16, "rbt": math.inf}))
    await later()
    assert state(hass, "sensor.charger_power").state == STATE_UNKNOWN
    assert state(hass, "sensor.charger_status").state == "waiting_for_cheaper_power"


async def test_the_charger_is_read_at_once_when_asked(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    assert await async_setup_component(hass, "homeassistant", {})
    charger.values["amp"] = 10
    await hass.services.async_call(
        "homeassistant", "update_entity", {"entity_id": ["sensor.charger_charging_current"]},
        blocking=True)
    await hass.async_block_till_done()
    assert state(hass, "sensor.charger_charging_current").state == "10"


async def test_no_car(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    charger.values["car"] = 1
    await later()
    assert state(hass, "sensor.charger_status").state == "not_connected"
    assert state(hass, "binary_sensor.charger_car").state == "off"
    for name in ("planned_start", "planned_end", "planned_charging_time", "ready_by"):
        assert state(hass, f"sensor.charger_{name}").state == STATE_UNKNOWN


async def test_a_fault(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    assert state(hass, "binary_sensor.charger_problem").state == "off"
    charger.values |= {"err": 8, "car": 5}
    await later()
    assert state(hass, "binary_sensor.charger_problem").state == "on"
    assert state(hass, "sensor.charger_error").state == "ground_invalid"
    assert state(hass, "binary_sensor.charger_car").state == STATE_UNKNOWN


async def test_a_charger_that_does_not_tell_its_car(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    charger.values |= {"car": None, "tma": [], "modelStatus": 99, "lmo": 9}
    await later()
    for entity_id in ("sensor.charger_status", "sensor.charger_reason",
                      "sensor.charger_charging_mode", "sensor.charger_temperature_1",
                      "binary_sensor.charger_car", "binary_sensor.charger_charging",
                      "binary_sensor.charger_problem"):
        assert state(hass, entity_id).state == STATE_UNKNOWN, entity_id


async def test_the_statistics_of_the_meter_never_see_a_value_the_charger_left_out(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    del charger.values["eto"]
    await later()
    assert state(hass, "sensor.charger_total_energy").state == STATE_UNKNOWN


async def test_what_is_seldom_needed_is_disabled(
    hass: HomeAssistant, loaded: MockConfigEntry
) -> None:
    disabled = {found.entity_id for found in er.async_entries_for_config_entry(
        er.async_get(hass), loaded.entry_id) if found.disabled}
    assert "sensor.charger_voltage_l1" in disabled
    assert "binary_sensor.charger_offers_power" in disabled
    assert "sensor.charger_planned_start" not in disabled
