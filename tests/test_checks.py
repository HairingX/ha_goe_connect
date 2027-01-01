"""What is seen of the charger beside its values: whether it answers over HTTP, what time it has,
what it is called, what is told under Repairs, and the house's power that is sent to it."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest
from freezegun.api import FrozenDateTimeFactory
from goe_connect.testing import SimulatedCharger
from homeassistant.const import CONF_HOST, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.restore_state import async_get
from pytest_homeassistant.common import MockConfigEntry, mock_restore_cache_with_extra_data

from custom_components.goe_connect.const import DOMAIN
from custom_components.goe_connect.coordinator import GoeCoordinator
from custom_components.goe_connect.issues import LASTS
from custom_components.goe_connect.power import PowerSender
from custom_components.goe_connect.tariffs import tariffs_of

from .conftest import SERIAL, TITLE, Later, state, until

HTTP = "binary_sensor.charger_http"
AHEAD = "sensor.charger_clock_deviation"
SYNCED = "sensor.charger_clock_last_synchronised"
SYNC = "button.charger_sync_clock_from_the_internet"
UPDATED = "sensor.charger_price_list_updated"
FIRST = 1798653600


@pytest.fixture(autouse=True)
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    """The charger answers at once here."""
    for name, seconds in {"LOOK_AGAIN": 0.001, "LOOK_FOR_SYNC": 0.001, "TAKES": 0.05,
                          "SYNCHRONISES": 0.05}.items():
        monkeypatch.setattr(f"goe_connect._charger.{name}", seconds)


def _coordinator(entry: MockConfigEntry) -> GoeCoordinator:
    return cast(GoeCoordinator, entry.runtime_data)


def _clock(charger: SimulatedCharger, ahead: float) -> None:
    there = datetime.now(UTC) + timedelta(seconds=ahead)
    charger.values["utc"] = there.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3]


async def _checked(hass: HomeAssistant, entry: MockConfigEntry, times: int = 1) -> None:
    for _ in range(times):
        await _coordinator(entry).async_check()
    await hass.async_block_till_done(wait_background_tasks=True)


def _issues(hass: HomeAssistant) -> set[str]:
    return {str(issue.translation_key) for (domain, _), issue in ir.async_get(hass).issues.items()
            if domain == DOMAIN}


# ------------------------------------------------------------------------------ HTTP and the clock


@pytest.mark.usefixtures("every_entity_enabled")
async def test_a_charger_that_does_not_answer_is_shown_as_that(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    _clock(charger, 0)
    await _checked(hass, loaded)
    assert state(hass, HTTP).state == "on"
    assert abs(float(state(hass, AHEAD).state)) <= 1
    charger.answer = (503, "")
    await later()
    await _checked(hass, loaded, 2)
    # Everything else is unavailable, and this is what tells why.
    assert (state(hass, HTTP).state, state(hass, AHEAD).state) == ("off", STATE_UNAVAILABLE)
    charger.answer = None
    await later()
    await _checked(hass, loaded)
    assert state(hass, HTTP).state == "on"
    assert [each["what"] for each in _coordinator(loaded).events.all()].count("http") == 2


@pytest.mark.usefixtures("every_entity_enabled")
async def test_how_far_the_clock_is_off(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    _clock(charger, -12.3)
    await _checked(hass, loaded)
    assert abs(float(state(hass, AHEAD).state) + 12.3) <= 1
    charger.values["utc"] = None
    await _checked(hass, loaded)
    assert state(hass, AHEAD).state == STATE_UNKNOWN


async def test_nothing_is_checked_while_a_firmware_is_installed(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    asked = len(charger.asked)
    _coordinator(loaded).installing = True
    await _checked(hass, loaded)
    assert len(charger.asked) == asked


@pytest.mark.usefixtures("every_entity_enabled")
async def test_the_clock_is_set_from_the_internet_and_the_moment_is_shown(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    charger.values["tse"] = True
    assert state(hass, SYNCED).state == STATE_UNKNOWN
    now = datetime.now(UTC).replace(microsecond=0)
    await hass.services.async_call("button", "press", {"entity_id": SYNC}, blocking=True)
    assert charger.was_set == [("tse", False), ("tse", True)]
    assert datetime.fromisoformat(state(hass, SYNCED).state) == now


@pytest.mark.usefixtures("every_entity_enabled")
async def test_a_clock_that_was_not_seen_to_be_set_shows_no_moment(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    charger.values["tse"], charger.synchronises = True, False
    await hass.services.async_call("button", "press", {"entity_id": SYNC}, blocking=True)
    assert state(hass, SYNCED).state == STATE_UNKNOWN


@pytest.mark.usefixtures("every_entity_enabled")
async def test_a_charger_that_refuses_to_set_its_clock_is_told(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    charger.refuses["tse"] = "no"
    with pytest.raises(HomeAssistantError) as raised:
        await hass.services.async_call("button", "press", {"entity_id": SYNC}, blocking=True)
    assert raised.value.translation_key == "refused"


# ---------------------------------------------------------------------------------------- the name


async def test_the_device_is_called_what_the_charger_is_called_in_the_app(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    def device() -> dr.DeviceEntry:
        [found] = dr.async_entries_for_config_entry(dr.async_get(hass), loaded.entry_id)
        return found

    charger.values["fna"] = "Garage"
    await later()
    assert device().name == "Garage"
    # An empty one is no name.
    charger.values["fna"] = " "
    await later()
    assert device().name == "Garage"
    # What the owner calls it in Home Assistant is still what is shown.
    dr.async_get(hass).async_update_device(device().id, name_by_user="My charger")
    charger.values["fna"] = "Carport"
    await later()
    assert (device().name, device().name_by_user) == ("Carport", "My charger")
    # The entities keep their ids.
    assert state(hass, "sensor.charger_status")


async def test_a_charger_without_a_name_is_called_as_its_entry(
    hass: HomeAssistant, config_entry: MockConfigEntry, charger: SimulatedCharger
) -> None:
    charger.values["fna"] = ""
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    [device] = dr.async_entries_for_config_entry(dr.async_get(hass), config_entry.entry_id)
    assert device.name == TITLE


# ----------------------------------------------------------------------------------------- repairs


async def test_a_clock_that_stays_wrong_is_told_until_it_is_right(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    _clock(charger, 0)
    await _checked(hass, loaded)
    _clock(charger, 200)
    await _checked(hass, loaded, LASTS - 1)
    assert _issues(hass) == set()
    await _checked(hass, loaded)
    assert _issues(hass) == {"clock_wrong"}
    issue = ir.async_get(hass).async_get_issue(DOMAIN, f"{loaded.entry_id}_clock_wrong")
    assert issue is not None
    assert issue.translation_placeholders == {"name": "Charger", "seconds": "200"}
    _clock(charger, 1)
    await _checked(hass, loaded)
    assert _issues(hass) == set()


async def test_a_followed_charger_that_does_not_answer_over_http_is_told(
    hass: HomeAssistant, followed: MockConfigEntry, charger: SimulatedCharger
) -> None:
    _clock(charger, 0)
    charger.answer = (503, "")
    await _checked(hass, followed, LASTS)
    assert _issues(hass) == {"http_silent"}
    # It goes with the charger.
    assert await hass.config_entries.async_unload(followed.entry_id)
    assert _issues(hass) == set()


async def test_a_connection_that_cannot_be_used_is_told(
    hass: HomeAssistant, followed: MockConfigEntry, charger: SimulatedCharger
) -> None:
    _clock(charger, 0)
    _coordinator(followed).charger.distrust_live("a test")
    await _checked(hass, followed, LASTS)
    assert _issues(hass) == {"not_followed"}


async def test_a_tariff_go_e_has_taken_away_is_told_and_no_longer_offered(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    _clock(charger, 0)
    tariffs = tariffs_of(hass)
    now = tariffs.of(_coordinator(loaded).data)
    assert now is not None
    assert now in tariffs.to_choose()
    tariffs.present = frozenset(each.id for each in tariffs.known if each != now)
    assert now not in tariffs.to_choose() and now in tariffs.known
    assert tariffs.told()["taken_off_by_go_e"] == 1
    charger.values["awe"] = True
    await _coordinator(loaded).async_refresh()
    await _checked(hass, loaded, LASTS)
    assert _issues(hass) == {"tariff_gone"}


# --------------------------------------------------------------------------------- the house's power


def _sensors(hass: HomeAssistant, **watts: tuple[str, str]) -> None:
    for name, (value, unit) in watts.items():
        hass.states.async_set(f"sensor.{name}", value, {
            "unit_of_measurement": unit, "device_class": "power"})


async def _choose_power(
    hass: HomeAssistant, entry: MockConfigEntry, answer: dict[str, Any]
) -> None:
    """Choose the sensors under Configure."""
    options = hass.config_entries.options
    # Home Assistant's own type of this is not complete.
    configure = getattr(options, "async_configure")
    shown = cast(dict[str, Any], await options.async_init(entry.entry_id))
    shown = await configure(shown["flow_id"], {"next_step_id": "power"})
    assert shown["step_id"] == "power"
    await configure(shown["flow_id"], answer)


def _sent(charger: SimulatedCharger) -> list[object]:
    return [value for key, value in charger.was_set if key == "ids"]


async def test_the_power_is_sent_by_itself(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    _sensors(hass, grid=("1.5", "kW"), solar=("2000", "W"), battery=("300", "W"))
    await _choose_power(hass, loaded, {
        "grid_power": "sensor.grid", "grid_reversed": True, "solar_power": "sensor.solar",
        "battery_power": "sensor.battery", "battery_reversed": True})
    await hass.async_block_till_done(wait_background_tasks=True)
    await later(6)
    assert _sent(charger) == [{"pGrid": -1500.0, "pPv": 2000.0, "pAkku": -300.0}]
    # A sensor that says nothing is left out, and without the grid 0 is sent once.
    _sensors(hass, solar=(STATE_UNAVAILABLE, "W"), battery=("5", "°C"))
    await later(6)
    _sensors(hass, grid=(STATE_UNKNOWN, "kW"))
    await later(6)
    await later(6)
    assert _sent(charger)[1:] == [{"pGrid": -1500.0}, {"pGrid": 0.0}]
    # The charger is told that no more comes when it is no longer chosen.
    _sensors(hass, grid=("1", "kW"))
    await later(6)
    await _choose_power(hass, loaded, {})
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _sent(charger)[3:] == [{"pGrid": -1000.0}, {"pGrid": 0.0}]
    assert loaded.options == {}
    await later(6)
    assert len(_sent(charger)) == 5


async def test_a_charger_that_does_not_take_the_power_is_noted_once(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    coordinator = _coordinator(loaded)
    sender = PowerSender(coordinator, {"grid_power": "sensor.grid"})
    await sender.async_send()  # The sensor is not there.
    assert _sent(charger) == []
    _sensors(hass, grid=("100", "W"))
    coordinator.installing = True
    await sender.async_send()
    assert _sent(charger) == []
    coordinator.installing = False
    await sender.async_send()
    charger.answer = (503, "")
    await sender.async_send()
    await sender.async_send()
    await sender.async_stop()
    await sender.async_stop()
    noted = [each["what"] for each in coordinator.events.all()].count("send power")
    # The same error again is not noted anew, also when it cannot be told that no more comes.
    assert noted == 1


# ----------------------------------------------------------------- when the prices came, unseen


def _prices(count: int) -> list[dict[str, float]]:
    return [{"start": FIRST + hour * 3600, "end": FIRST + (hour + 1) * 3600,
             "marketprice": 50.5 + hour} for hour in range(count)]


async def _priced(hass: HomeAssistant, entry: MockConfigEntry, charger: SimulatedCharger,
                  count: int) -> None:
    await charger.send(json.dumps({"type": "deltaStatus", "status": {"awpl": _prices(count)}}))
    await until(lambda: entry.runtime_data.data.values.get("awpl") == _prices(count))
    await hass.async_block_till_done(wait_background_tasks=True)


@pytest.fixture
def time_set_first(freezer: FrozenDateTimeFactory) -> None:
    """The time is set before the charger is followed: setting it moves the loop's clock."""


@pytest.mark.usefixtures("every_entity_enabled", "time_set_first")
async def test_prices_that_came_while_the_connection_was_away_came_at_no_known_moment(
    hass: HomeAssistant, followed: MockConfigEntry, charger: SimulatedCharger,
    freezer: FrozenDateTimeFactory,
) -> None:
    await _priced(hass, followed, charger, 2)
    freezer.tick(1)
    await _priced(hass, followed, charger, 3)
    assert state(hass, UPDATED).state != STATE_UNKNOWN
    live = _coordinator(followed).live
    assert live is not None
    live.connections += 1  # As after a connection that was made anew.
    _coordinator(followed).charger._judged += 1  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
    await _priced(hass, followed, charger, 5)
    assert state(hass, UPDATED).state == STATE_UNKNOWN


@pytest.mark.usefixtures("every_entity_enabled")
@pytest.mark.parametrize(("count", "kept"), [(3, True), (5, False)])
async def test_prices_that_came_while_home_assistant_was_stopped(
    hass: HomeAssistant, followed_entry: MockConfigEntry, charger: SimulatedCharger,
    count: int, kept: bool,
) -> None:
    came = datetime(2026, 12, 30, 14, 2, 38, tzinfo=UTC)
    ends = datetime.fromtimestamp(FIRST + 3 * 3600, UTC)
    mock_restore_cache_with_extra_data(hass, [(State(UPDATED, came.isoformat()), {
        "native_value": {"__type": "<class 'datetime.datetime'>", "isoformat": came.isoformat()},
        "native_unit_of_measurement": None, "prices_end": ends.isoformat()})])
    followed_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(followed_entry.entry_id)
    await until(lambda: followed_entry.runtime_data.charger.live)
    await hass.async_block_till_done(wait_background_tasks=True)
    await _priced(hass, followed_entry, charger, count)
    shown = state(hass, UPDATED).state
    assert shown == (came.isoformat() if kept else STATE_UNKNOWN)
    # What is kept for the next time is when these end.
    data = async_get(hass)
    [kept_now] = [each for each in data.async_get_stored_states()
                  if each.state.entity_id == UPDATED]
    assert kept_now.extra_data is not None
    assert kept_now.extra_data.as_dict()["prices_end"] == datetime.fromtimestamp(
        FIRST + count * 3600, UTC).isoformat()


async def test_an_entry_can_be_set_up_with_sensors_of_the_power(
    hass: HomeAssistant, charger: SimulatedCharger, later: Later
) -> None:
    _sensors(hass, grid=("10", "W"))
    entry = MockConfigEntry(domain=DOMAIN, title=TITLE, unique_id=SERIAL,
                            data={CONF_HOST: charger.host}, options={"grid_power": "sensor.grid"})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    await later(6)
    assert _sent(charger) == [{"pGrid": 10.0}]
