"""Setting the charger from Home Assistant."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from goe_connect import CARS, LiveClient
from goe_connect.testing import SimulatedCharger
from homeassistant.const import STATE_UNAVAILABLE, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.goe_connect.const import DOMAIN
from custom_components.goe_connect.entity import price_unit

from .conftest import CONNECTION, Later, state, until


@pytest.fixture(autouse=True)
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    """The charger answers at once here, so nothing is waited for long."""
    for name, seconds in {"LOOK_AGAIN": 0.001, "TAKES": 0.05, "LOOK_AFTER_START": 0.001,
                          "INSTALLS": 0.05, "RESTARTS": 0.05}.items():
        monkeypatch.setattr(f"goe_connect._charger.{name}", seconds)


async def _call(hass: HomeAssistant, action: str, entity_id: str, **data: Any) -> None:
    domain, name = action.split(".")
    await hass.services.async_call(domain, name, {"entity_id": entity_id, **data}, blocking=True)


@pytest.mark.parametrize(("action", "entity_id", "data", "sent", "shown"), [
    ("number.set_value", "number.charger_charging_current", {"value": 10}, ("amp", 10), "10.0"),
    ("number.set_value", "number.charger_energy_to_charge", {"value": 12.5}, ("ate", 12500.0), "12.5"),
    ("number.set_value", "number.charger_energy_limit", {"value": 0}, ("dwo", None), "0"),
    ("switch.turn_off", "switch.charger_flexible_prices", {}, ("awe", False), "off"),
    ("select.select_option", "select.charger_charging_mode", {"option": "price"}, ("lmo", 4), "price"),
    ("select.select_option", "select.charger_start_or_stop_by_hand", {"option": "off"}, ("frc", 1),
     "off"),
    ("time.set_value", "time.charger_ready_by", {"time": "07:30:00"}, ("att", 27000), "07:30:00"),
])
async def test_what_is_set_is_shown_at_once(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger,
    action: str, entity_id: str, data: dict[str, Any], sent: tuple[str, object], shown: str,
) -> None:
    await _call(hass, action, entity_id, **data)
    assert charger.was_set == [sent]
    assert state(hass, entity_id).state == shown


@pytest.mark.usefixtures("every_entity_enabled")
@pytest.mark.parametrize(("action", "entity_id", "data", "sent"), [
    ("switch.turn_on", "switch.charger_solar_surplus", {}, ("fup", True)),
    ("text.set_value", "text.charger_light_while_charging", {"value": "#00FF00"}, ("cch", "#00FF00")),
    ("text.set_value", "text.charger_card_2_name", {"value": "Guest"},
     ("cards", [{}, {"name": "Guest"}])),
    ("button.press", "button.charger_end_the_pause", {}, ("mcpea", None)),
    ("select.select_option", "select.charger_order_of_the_phases", {"option": "2_3_1"},
     ("map", [2, 3, 1])),
    ("button.press", "button.charger_learn_the_last_read_card_as_card_3", {}, ("lrn", 2)),
])
async def test_what_is_disabled_by_default_works_when_it_is_enabled(
    hass: HomeAssistant, config_entry: MockConfigEntry, loaded: MockConfigEntry,
    charger: SimulatedCharger, action: str, entity_id: str, data: dict[str, Any],
    sent: tuple[str, object],
) -> None:
    await _call(hass, action, entity_id, **data)
    assert charger.was_set == [sent]


async def test_the_highest_current_is_the_chargers_own(
    hass: HomeAssistant, loaded: MockConfigEntry
) -> None:
    """The simulated charger is made for 32 A and set to allow 16."""
    assert state(hass, "number.charger_charging_current").attributes["max"] == 16
    with pytest.raises(ServiceValidationError):
        await _call(hass, "number.set_value", "number.charger_charging_current", value=20)


@pytest.mark.usefixtures("every_entity_enabled")
async def test_what_the_charger_cannot_have_is_explained_and_not_sent(
    hass: HomeAssistant, config_entry: MockConfigEntry, loaded: MockConfigEntry,
    charger: SimulatedCharger,
) -> None:
    with pytest.raises(ServiceValidationError) as raised:
        await _call(hass, "text.set_value", "text.charger_light_while_charging", value="green")
    assert raised.value.translation_key == "value_pattern_mismatch"
    assert charger.was_set == []


async def test_a_half_ampere_is_neither_sent_nor_rounded(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    """Home Assistant does not hold an action to the number's step."""
    with pytest.raises(ServiceValidationError) as raised:
        await _call(hass, "number.set_value", "number.charger_charging_current", value=10.5)
    assert raised.value.translation_key == "not_whole"
    assert charger.was_set == []


@pytest.mark.usefixtures("every_entity_enabled")
async def test_a_text_the_charger_already_has_is_shown_whatever_its_form(
    hass: HomeAssistant, config_entry: MockConfigEntry, loaded: MockConfigEntry,
    charger: SimulatedCharger, later: Later,
) -> None:
    colour = "text.charger_light_while_charging"
    assert state(hass, colour).attributes["pattern"] == "#[0-9A-Fa-f]{6}"
    assert state(hass, colour).attributes["max"] == 7
    charger.values |= {"cch": "a colour of its own", "cfi": None}
    await later()
    assert state(hass, colour).state == "a colour of its own"
    assert state(hass, "text.charger_light_when_finished").state == "unknown"


@pytest.mark.usefixtures("every_entity_enabled")
async def test_a_restart_is_waited_for(
    hass: HomeAssistant, config_entry: MockConfigEntry, loaded: MockConfigEntry,
    charger: SimulatedCharger,
) -> None:
    with pytest.raises(HomeAssistantError) as raised:
        await _call(hass, "button.press", "button.charger_restart_the_charger")
    assert raised.value.translation_key == "not_taken"
    assert charger.was_set == [("rst", True)]


@pytest.mark.parametrize(("change", "key"), [
    ({"refuses": {"awe": "not now"}}, "refused"), ({"ignores": {"awe"}}, "not_taken"),
    ({"answer": (404, "Not found")}, "no_values")])
async def test_what_goes_wrong_is_an_error_and_the_truth_is_shown(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger,
    change: dict[str, Any], key: str,
) -> None:
    for name, value in change.items():
        setattr(charger, name, value)
    with pytest.raises(HomeAssistantError) as raised:
        await _call(hass, "switch.turn_off", "switch.charger_flexible_prices")
    assert (raised.value.translation_domain, raised.value.translation_key) == (DOMAIN, key)
    assert state(hass, "switch.charger_flexible_prices").state == (
        "unavailable" if key == "no_values" else "on")


async def test_a_charger_that_is_gone_is_an_error(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    await charger.stop()
    with pytest.raises(HomeAssistantError) as raised:
        await _call(hass, "switch.turn_off", "switch.charger_flexible_prices")
    assert raised.value.translation_key == "cannot_connect"


@pytest.mark.usefixtures("every_entity_enabled")
async def test_the_local_api_can_be_switched_off_and_then_nothing_is_known(
    hass: HomeAssistant, config_entry: MockConfigEntry, loaded: MockConfigEntry,
    charger: SimulatedCharger,
) -> None:
    api = "switch.charger_local_api_home_assistant_s_connection"
    await _call(hass, "switch.turn_off", api)
    assert charger.was_set == [("hai", False)]
    assert state(hass, api).state == "unavailable"


async def test_the_car_is_chosen_with_what_it_needs(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    car = "select.charger_car"
    assert state(hass, car).state == "standard"
    # Only go-e's own: its app stops working with a name it does not know.
    assert state(hass, car).attributes["options"] == [each.name for each in CARS]
    await _call(hass, "select.select_option", car, option="renault_zoe")
    assert dict(charger.was_set) == {
        "ct": "renaultZoe", "mca": 10, "acp": True, "su": True, "mcpd": 0}
    assert state(hass, car).state == "renault_zoe"
    charger.values["ct"] = "a car from the future"
    await later()
    assert state(hass, car).state == "unknown"
    await _call(hass, "select.select_option", car, option="skoda_enyaq")
    assert (charger.values["ct"], state(hass, car).state) == ("SkodaEnyaq", "skoda_enyaq")


async def test_a_charger_that_does_not_know_cars_has_no_car_to_choose(
    hass: HomeAssistant, config_entry: MockConfigEntry, charger: SimulatedCharger
) -> None:
    del charger.values["ct"]
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("select.charger_car") is None
    assert hass.states.get("select.charger_charging_mode") is not None


async def test_the_phases_are_set_free_again_after_a_car_that_has_one(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    for option in ("dacia_spring", "skoda_enyaq", "renault_zoe"):
        await _call(hass, "select.select_option", "select.charger_car", option=option)
    assert [value for key, value in charger.was_set if key == "psm"] == [1, 0]


async def test_only_what_most_owners_use_is_enabled(
    hass: HomeAssistant, loaded: MockConfigEntry
) -> None:
    """Neither solar panels, servers nor a second charger are taken for granted."""
    enabled = {found.entity_id for found in er.async_entries_for_config_entry(
        er.async_get(hass), loaded.entry_id)
        if not found.disabled and found.domain not in ("sensor", "binary_sensor")}
    assert enabled == {
        "number.charger_charging_current", "number.charger_energy_to_charge",
        "number.charger_energy_limit", "number.charger_price_limit",
        "switch.charger_flexible_prices", "switch.charger_go_on_below_the_price_limit",
        "select.charger_charging_mode", "select.charger_start_or_stop_by_hand",
        "select.charger_phases", "select.charger_cable_lock", "select.charger_car",
        "time.charger_ready_by",
        "update.charger_firmware"}


async def test_a_beta_is_not_proposed_and_can_be_asked_for(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shown = state(hass, "update.charger_firmware")
    assert (shown.state, shown.attributes["latest_version"]) == ("off", "59.4")
    with pytest.raises(HomeAssistantError) as raised:
        await _call(hass, "update.install", "update.charger_firmware", version="60.6")
    assert raised.value.translation_key == "not_taken"
    assert charger.was_set == [("oct", "60.6 BETA")]


async def test_a_finished_firmware_is_installed(
    hass: HomeAssistant, config_entry: MockConfigEntry, charger: SimulatedCharger,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    charger.values["fwv"] = "57.1"
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert state(hass, "update.charger_firmware").state == "on"
    real = charger.was_set.append

    class Installs(list[tuple[str, object]]):
        """The charger runs the firmware as soon as it is told."""

        def append(self, item: tuple[str, object]) -> None:
            real(item)
            charger.values["fwv"] = item[1]

    charger.was_set = Installs()
    interval = config_entry.runtime_data.update_interval
    await _call(hass, "update.install", "update.charger_firmware")
    assert config_entry.runtime_data.update_interval == interval
    assert state(hass, "update.charger_firmware").state == "off"


async def test_a_charger_is_not_followed_while_it_installs_a_firmware(
    hass: HomeAssistant, followed_entry: MockConfigEntry, charger: SimulatedCharger
) -> None:
    """What it sent last is not what it is meanwhile."""
    charger.values["fwv"] = "57.1"
    followed_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(followed_entry.entry_id)
    await until(lambda: state(hass, CONNECTION).state == "live")
    coordinator = followed_entry.runtime_data
    seen: list[tuple[str, str, bool, int]] = []
    real = charger.was_set.append

    class Installs(list[tuple[str, object]]):
        """The charger runs the firmware as soon as it is told."""

        def append(self, item: tuple[str, object]) -> None:
            real(item)
            seen.append((state(hass, "sensor.charger_total_energy").state, state(hass, "update.charger_firmware").state,
                         coordinator.live.ready, charger.open_connections))
            charger.values["fwv"] = item[1]

    charger.was_set = Installs()
    await hass.services.async_call(
        "update", "install", {"entity_id": "update.charger_firmware"}, blocking=True)
    assert seen == [(STATE_UNAVAILABLE, "on", False, 0)]
    await until(lambda: state(hass, CONNECTION).state == "live")
    assert state(hass, "sensor.charger_total_energy").state == "3041.04"
    assert state(hass, "update.charger_firmware").state == "off"
    assert charger.connections == 2
    assert "a firmware is being installed" in [
        event.get("error") for event in coordinator.events.all()]


@pytest.mark.parametrize("how", ["not_taken", "refused"])
async def test_a_charger_is_followed_again_after_an_install_that_fails(
    hass: HomeAssistant, followed_entry: MockConfigEntry, charger: SimulatedCharger,
    monkeypatch: pytest.MonkeyPatch, how: str,
) -> None:
    charger.values["fwv"] = "57.1"
    followed_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(followed_entry.entry_id)
    await until(lambda: state(hass, CONNECTION).state == "live")
    coordinator = followed_entry.runtime_data
    if how == "refused":
        charger.refuses = {"oct": "not now"}
    else:
        # It says yes, and goes on running the firmware it has.
        charger.ignores = {"oct"}
    with pytest.raises(HomeAssistantError) as raised:
        await hass.services.async_call(
            "update", "install", {"entity_id": "update.charger_firmware"}, blocking=True)
    assert raised.value.translation_key == how
    assert not coordinator.installing
    await until(lambda: state(hass, CONNECTION).state == "live")
    assert state(hass, "sensor.charger_total_energy").state == "3041.04"
    assert state(hass, "update.charger_firmware").state == "on"
    assert (charger.connections, charger.open_connections) == (2, 1)
    assert coordinator.update_interval is None


async def test_a_connection_that_is_being_made_is_not_made_while_a_firmware_installs(
    hass: HomeAssistant, followed_entry: MockConfigEntry, charger: SimulatedCharger,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    charger.values["fwv"] = "57.1"
    start, go_on = LiveClient.start, asyncio.Event()
    started: list[None] = []

    async def slowly(self: LiveClient) -> None:
        if not go_on.is_set():
            started.append(None)
            await go_on.wait()
        await start(self)

    monkeypatch.setattr(LiveClient, "start", slowly)
    followed_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(followed_entry.entry_id)
    await until(lambda: started == [None])
    coordinator = followed_entry.runtime_data
    connecting = coordinator._connecting
    assert connecting is not None and not connecting.done()
    seen: list[tuple[bool, int]] = []
    real = charger.was_set.append

    class Installs(list[tuple[str, object]]):
        """The charger runs the firmware once the connection that was being made could have
        been made."""

        def append(self, item: tuple[str, object]) -> None:
            real(item)
            seen.append((connecting.cancelled(), charger.connections))
            charger.values["fwv"] = item[1]

    charger.was_set = Installs()

    async def meanwhile() -> None:
        # One that was asked for just before the installing began does nothing either.
        await until(lambda: coordinator.installing)
        go_on.set()
        await coordinator._connect(coordinator.live)

    beside = hass.async_create_task(meanwhile())
    await hass.services.async_call(
        "update", "install", {"entity_id": "update.charger_firmware"}, blocking=True)
    await beside
    assert seen == [(True, 0)]
    await until(lambda: state(hass, CONNECTION).state == "live")
    assert charger.connections == 1


RULE = {"number": 1, "days": ["sunday", "monday"], "begin": "22:00", "end": "05:30:00",
        "charging": "allow"}


async def test_the_rules_of_the_new_scheduler(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    charger.values["sch_rules"] = []
    await later()
    await hass.services.async_call(DOMAIN, "set_schedule", RULE, blocking=True)
    found = await hass.services.async_call(
        DOMAIN, "get_schedule", {}, blocking=True, return_response=True)
    assert found == {"rules": [{"number": 1, "enabled": True, "days": ["sunday", "monday"],
                                "begin": "22:00:00", "end": "05:30:00", "charging": "allow"}]}
    await hass.services.async_call(DOMAIN, "delete_schedule", {"number": 1}, blocking=True)
    assert charger.values["sch_rules"] == []
    with pytest.raises(ServiceValidationError) as raised:
        await hass.services.async_call(DOMAIN, "delete_schedule", {"number": 1}, blocking=True)
    assert raised.value.translation_key == "out_of_range"


async def test_a_charger_without_the_new_scheduler(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    for action, data in {"set_schedule": RULE, "get_schedule": {}}.items():
        with pytest.raises(ServiceValidationError) as raised:
            await hass.services.async_call(
                DOMAIN, action, data, blocking=True, return_response=action == "get_schedule")
        assert raised.value.translation_key == "not_there"
    assert charger.was_set == []


async def test_the_houses_power_is_sent(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    await hass.services.async_call(DOMAIN, "send_power", {"grid": -1500, "solar": 4000}, blocking=True)
    await hass.services.async_call(
        DOMAIN, "send_power", {"config_entry_id": loaded.entry_id, "grid": 200}, blocking=True)
    assert charger.was_set == [
        ("ids", {"pGrid": -1500.0, "pPv": 4000.0}), ("ids", {"pGrid": 200.0})]


async def test_the_houses_power_needs_a_charger(
    hass: HomeAssistant, loaded: MockConfigEntry
) -> None:
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "send_power", {"config_entry_id": "none", "grid": 0}, blocking=True)


async def test_what_is_set_once_is_shown_with_the_configuration(
    hass: HomeAssistant, loaded: MockConfigEntry
) -> None:
    """Controls are what changes from day to day; the rest is configuration."""
    controls = {found.entity_id for found in er.async_entries_for_config_entry(
        er.async_get(hass), loaded.entry_id)
        if not found.disabled and found.entity_category is None
        and found.domain in ("number", "select", "switch", "time")}
    assert controls == {
        "number.charger_charging_current", "number.charger_energy_to_charge",
        "number.charger_price_limit",
        "switch.charger_flexible_prices", "switch.charger_go_on_below_the_price_limit",
        "select.charger_charging_mode", "select.charger_start_or_stop_by_hand",
        "time.charger_ready_by"}
    registry = er.async_get(hass)
    for entity_id in ("number.charger_energy_limit", "select.charger_phases",
                      "select.charger_cable_lock", "select.charger_car"):
        found = registry.async_get(entity_id)
        assert found is not None
        assert (found.entity_category, found.disabled) == (EntityCategory.CONFIG, False)


@pytest.mark.parametrize(("currency", "unit"), [
    ("DKK", "øre/kWh"), ("SEK", "öre/kWh"), ("EUR", "ct/kWh"), ("USD", "0.01 USD/kWh")])
def test_a_price_is_in_hundredths_of_home_assistants_currency(
    hass: HomeAssistant, currency: str, unit: str
) -> None:
    hass.config.currency = currency
    assert price_unit(hass) == unit


async def test_the_price_limit_has_the_unit_of_the_prices(
    hass: HomeAssistant, loaded: MockConfigEntry
) -> None:
    assert state(hass, "number.charger_price_limit").attributes["unit_of_measurement"] == (
        price_unit(hass))
