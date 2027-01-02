"""What each entity shows."""

from __future__ import annotations

import json
import math
from datetime import datetime, timedelta
from typing import cast

import pytest
from goe_connect import ACTIONS, CHOICES, DETAILS, NUMBERS, SWITCHES, TEXTS, TIMES
from goe_connect.testing import SimulatedCharger
from homeassistant.const import CONF_HOST, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry

from custom_components.goe_connect.const import DEFAULT_UPDATE_INTERVAL, DOMAIN

from .conftest import SERIAL, Later, state


def shown_clock(hass: HomeAssistant) -> str:
    """How far the simulated charger's clock is off: it stands still, so it is only a number."""
    shown = state(hass, "sensor.charger_clock_deviation").state
    assert float(shown) < 0
    return shown


def shown_start(hass: HomeAssistant, charger: SimulatedCharger) -> str:
    """When the simulated charger started, by its own count of how long it has run."""
    shown = state(hass, "sensor.charger_last_started").state
    ran = timedelta(milliseconds=cast(int, charger.values["rbt"]))
    assert abs(dt_util.utcnow() - ran - datetime.fromisoformat(shown)) <= timedelta(seconds=5)
    return shown



@pytest.mark.usefixtures("every_entity_enabled")
async def test_everything_a_waiting_charger_shows(
    hass: HomeAssistant, config_entry: MockConfigEntry, loaded: MockConfigEntry,
    charger: SimulatedCharger,
) -> None:
    details = {f"{SERIAL}_{detail.name}" for detail in DETAILS}
    shown = {found.entity_id.removeprefix("sensor.charger_"): state(hass, found.entity_id).state
             for found in er.async_entries_for_config_entry(er.async_get(hass), loaded.entry_id)
             if found.domain == "sensor" and found.unique_id not in details}
    assert dict(state(hass, "sensor.charger_planned_slots").attributes) | {"icon": 0} == {
        "slot_minutes": 60.0, "slots": ["2026-12-29T02:00:00+00:00"], "icon": 0,
        "friendly_name": "Charger Planned slots"}
    assert shown == {
        "status": "waiting_for_cheaper_power",
        "planned_start": "2026-12-29T02:00:00+00:00",
        "planned_end": "2026-12-29T02:46:36+00:00",
        "planned_charging_time": "46.6",
        "planned_deadline": "2026-12-29T05:00:00+00:00",
        "planned_slots": "1",
        "reason": "ready_by_waiting",
        "error": "none",
        "power": "0.0",
        "energy_since_connected": "0.08737626868",
        "total_energy": "3041.04",
        "allowed_current": STATE_UNKNOWN,
        "cable_limit": "32",
        "frequency": "50.00899887",
        "signal_strength": "-47",
        "restarts": "21",
        "last_started": shown_start(hass, charger),
        "connection": "polling",
        "clock_last_synchronised": STATE_UNKNOWN,
        "clock_deviation": shown_clock(hass),
        "power_l1": "0.0", "power_l2": "0.0", "power_l3": "0.0",
        "voltage_l1": "228.4700012", "voltage_l2": "228.7799988", "voltage_l3": "228.7799988",
        "current_l1": "0.0", "current_l2": "0.0", "current_l3": "0.0",
        "temperature_1": "29.5", "temperature_2": "24.5",
        "price_country": "dk", "electricity_supplier": "Modstrøm Danmark",
        "electricity_tariff": "spotEL Vest",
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


@pytest.mark.usefixtures("every_entity_enabled")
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
        "homeassistant", "update_entity", {"entity_id": ["number.charger_charging_current"]},
        blocking=True)
    await hass.async_block_till_done()
    assert state(hass, "number.charger_charging_current").state == "10.0"


async def test_no_car(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    charger.values["car"] = 1
    await later()
    assert state(hass, "sensor.charger_status").state == "not_connected"
    assert state(hass, "binary_sensor.charger_car").state == "off"
    for name in ("planned_start", "planned_end", "planned_charging_time", "planned_deadline",
                 "planned_slots"):
        assert state(hass, f"sensor.charger_{name}").state == STATE_UNKNOWN
    assert "slots" not in state(hass, "sensor.charger_planned_slots").attributes


async def test_a_fault(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    assert state(hass, "binary_sensor.charger_problem").state == "off"
    charger.values |= {"err": 8, "car": 5}
    await later()
    assert state(hass, "binary_sensor.charger_problem").state == "on"
    assert state(hass, "sensor.charger_error").state == "ground_invalid"
    assert state(hass, "binary_sensor.charger_car").state == STATE_UNKNOWN


@pytest.mark.usefixtures("every_entity_enabled")
async def test_a_charger_that_does_not_tell_its_car(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    charger.values |= {"car": None, "tma": [], "modelStatus": 99, "lmo": 9}
    await later()
    for entity_id in ("sensor.charger_status", "sensor.charger_reason",
                      "select.charger_charging_mode", "sensor.charger_temperature_1",
                      "binary_sensor.charger_car", "binary_sensor.charger_charging",
                      "binary_sensor.charger_problem"):
        assert state(hass, entity_id).state == STATE_UNKNOWN, entity_id


async def test_the_statistics_of_the_meter_never_see_a_value_the_charger_left_out(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    del charger.values["eto"]
    await later()
    assert state(hass, "sensor.charger_total_energy").state == STATE_UNKNOWN


async def test_only_the_sensors_most_owners_read_are_enabled(
    hass: HomeAssistant, loaded: MockConfigEntry
) -> None:
    """The price list is not among them here: a charger that is asked does not give it."""
    enabled = {found.entity_id.partition(".charger_")[2]
               for found in er.async_entries_for_config_entry(er.async_get(hass), loaded.entry_id)
               if not found.disabled and found.domain in ("sensor", "binary_sensor")}
    assert enabled == {
        "status", "reason", "error", "problem", "charging", "car",
        "power", "energy_since_connected", "total_energy",
        "planned_start", "planned_end", "planned_charging_time", "planned_deadline",
        "planned_slots", "price_country", "electricity_supplier", "electricity_tariff",
        "present_price", "connection"}


@pytest.mark.usefixtures("every_entity_enabled")
async def test_a_moment_stays_the_same_while_the_charger_speaks_of_the_same(
    hass: HomeAssistant, config_entry: MockConfigEntry, loaded: MockConfigEntry,
    charger: SimulatedCharger, later: Later,
) -> None:
    pressed = "sensor.charger_button_last_pressed"
    first = state(hass, pressed).state
    now = cast(int, charger.values["rbt"])
    charger.values["rbt"] = now + 11_400
    await later()
    assert state(hass, pressed).state == first
    charger.values |= {"rbt": now + 60_000, "lbp": now + 55_000}
    await later(48.6)
    assert state(hass, pressed).state > first
    charger.values["lbp"] = None
    await later()
    assert state(hass, pressed).state == STATE_UNKNOWN


@pytest.mark.usefixtures("every_entity_enabled")
async def test_the_last_start_stays_until_the_charger_starts_again(
    hass: HomeAssistant, config_entry: MockConfigEntry, loaded: MockConfigEntry,
    charger: SimulatedCharger, later: Later,
) -> None:
    started = "sensor.charger_last_started"
    first = state(hass, started)
    assert first.attributes["device_class"] == "uptime"
    passed = (DEFAULT_UPDATE_INTERVAL + 1) * 1000
    # The charger's clock runs apart from Home Assistant's, to both sides.
    for drift in (900, -2_000, 20_000, -25_000):
        charger.values["rbt"] = cast(int, charger.values["rbt"]) + passed + drift
        await later()
        assert state(hass, started).state == first.state
    charger.values["rbt"] = 4_000
    await later()
    again = datetime.fromisoformat(state(hass, started).state)
    assert abs((dt_util.utcnow() - again).total_seconds() - 4) <= 1
    charger.values["rbt"] = None
    await later()
    assert state(hass, started).state == STATE_UNKNOWN


@pytest.mark.usefixtures("every_entity_enabled")
async def test_a_long_text_from_the_charger_is_cut_to_what_home_assistant_takes(
    hass: HomeAssistant, config_entry: MockConfigEntry, loaded: MockConfigEntry,
    charger: SimulatedCharger, later: Later,
) -> None:
    charger.values["cle"] = "e" * 400
    await later()
    assert state(hass, "sensor.charger_cloud_error").state == "e" * 255


@pytest.mark.usefixtures("every_entity_enabled")
async def test_each_charger_has_its_own_moments(
    hass: HomeAssistant, config_entry: MockConfigEntry, loaded: MockConfigEntry,
    charger: SimulatedCharger,
) -> None:
    async with SimulatedCharger() as other:
        other.values |= {"sse": "123457", "fna": "Other", "lbp": cast(int, charger.values["lbp"]) + 3000}
        entry = MockConfigEntry(domain=DOMAIN, title="Other", unique_id="123457",
                                data={CONF_HOST: other.host})
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        one, two = (datetime.fromisoformat(state(hass, f"sensor.{name}_button_last_pressed").state)
                    for name in ("charger", "other"))
        assert abs((two - one).total_seconds() - 3) <= 1
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.usefixtures("every_entity_enabled")
async def test_every_value_the_charger_has_has_an_entity(
    hass: HomeAssistant, config_entry: MockConfigEntry, loaded: MockConfigEntry,
    charger: SimulatedCharger,
) -> None:
    found = {each.unique_id.removeprefix(f"{SERIAL}_") for each in
             er.async_entries_for_config_entry(er.async_get(hass), loaded.entry_id)}
    described = {each.name for each in (
        *NUMBERS, *SWITCHES, *CHOICES, *TIMES, *TEXTS, *ACTIONS, *DETAILS)
        if each.exists(charger.values) and not getattr(each, "installer", False)}
    assert described - found == set()
    # One for each firmware version and scheduler this charger does not have.
    assert "tamper_protection" not in found and "activation_timeout" not in found


async def test_what_the_charger_gets_with_a_new_firmware_gets_its_entity(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    registry = er.async_get(hass)
    assert registry.async_get_entity_id("switch", DOMAIN, f"{SERIAL}_tamper_protection") is None
    charger.values["ten"] = True
    await later()
    assert registry.async_get_entity_id("switch", DOMAIN, f"{SERIAL}_tamper_protection")
