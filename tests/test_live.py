"""Following a charger live, and reading it while that cannot be done."""

from __future__ import annotations

import logging
from typing import Any, cast

import pytest
from freezegun.api import FrozenDateTimeFactory, real_monotonic
from goe_connect.testing import SimulatedCharger
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry

from custom_components.goe_connect import coordinator as module
from custom_components.goe_connect.const import DOMAIN

from .conftest import CONNECTION, PASSWORD, Later, state, until

ENERGY = "sensor.charger_total_energy"
STATUS = "sensor.charger_status"


@pytest.fixture(autouse=True)
def time_set_first(freezer: FrozenDateTimeFactory) -> None:
    """The time is set before the charger is followed: setting it moves the loop's clock, which
    the library takes for a charger that went silent."""


def _asked_for_the_password(hass: HomeAssistant, entry: MockConfigEntry) -> bool:
    """Whether Home Assistant asks its user for the password of the entry's charger."""
    flows = cast(list[dict[str, Any]], hass.config_entries.flow.async_progress_by_handler(DOMAIN))
    return any(flow["context"].get("entry_id") == entry.entry_id
               and flow["context"]["source"] == SOURCE_REAUTH for flow in flows)


def _tries(entry: MockConfigEntry) -> list[dict[str, Any]]:
    """What became of the live connection, as the diagnostics tell it."""
    return [event for event in entry.runtime_data.events.all()
            if event["what"] == "live connection"]


async def test_a_change_the_charger_sends_is_shown_at_once_and_it_is_not_asked(
    hass: HomeAssistant, followed: MockConfigEntry, charger: SimulatedCharger, later: Later,
    caplog: pytest.LogCaptureFixture,
) -> None:
    assert state(hass, CONNECTION).state == "live"
    assert (charger.connections, charger.asked) == (1, [])
    await charger.push({"eto": 2_000_000})
    await until(lambda: state(hass, ENERGY).state == "2000.0")
    await later()
    assert (charger.connections, charger.asked) == (1, [])
    assert PASSWORD not in caplog.text


async def test_every_kind_of_entity_follows_what_the_charger_sends(
    hass: HomeAssistant, followed: MockConfigEntry, charger: SimulatedCharger
) -> None:
    await charger.push({"car": 2, "modelStatus": 10, "alw": True, "amp": 10, "lmo": 4, "nrg": [
        230, 231, 229, 1, 15, 15, 15, 3450, 3465, 3435, 0, 10350, 100, 100, 100, 0]})
    await until(lambda: state(hass, STATUS).state == "charging")
    assert [state(hass, entity_id).state for entity_id in (
        "sensor.charger_power", "binary_sensor.charger_charging", "binary_sensor.charger_car",
        "number.charger_charging_current", "select.charger_charging_mode")] == [
        "10.35", "on", "on", "10.0", "price"]
    assert charger.asked == []


async def test_a_followed_charger_is_set_and_shows_what_it_then_sends(
    hass: HomeAssistant, followed: MockConfigEntry, charger: SimulatedCharger
) -> None:
    await hass.services.async_call(
        "number", "set_value", {"entity_id": "number.charger_charging_current", "value": 10},
        blocking=True)
    assert charger.was_set == [("amp", 10)]
    assert state(hass, "number.charger_charging_current").state == "10.0"
    assert charger.asked == []


async def test_changes_that_come_while_one_is_being_shown_are_not_lost(
    hass: HomeAssistant, followed: MockConfigEntry, charger: SimulatedCharger,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A new firmware is noted with every value, which takes a while."""
    noted = module.async_note_firmware
    first = hass.loop.create_future()
    heard: list[None] = []
    followed.async_on_unload(followed.runtime_data.charger.listen(lambda: heard.append(None)))

    async def slowly(*told: Any) -> None:
        if not first.done():
            first.set_result(None)
            await until(lambda: len(heard) == 3)
        await noted(*told)

    monkeypatch.setattr(module, "async_note_firmware", slowly)
    await charger.push({"fwv": "60.6"})
    await first
    await charger.push({"eto": 2_000_000})
    await charger.push({"eto": 3_000_000})
    await until(lambda: state(hass, ENERGY).state == "3000.0")
    assert state(hass, "update.charger_firmware").attributes["installed_version"] == "60.6"


async def test_a_change_writes_only_the_entities_it_is_about(
    hass: HomeAssistant, followed: MockConfigEntry, charger: SimulatedCharger,
    freezer: FrozenDateTimeFactory,
) -> None:
    reported = state(hass, STATUS).last_reported
    freezer.tick(1)
    await charger.push({"eto": 2_000_000})
    await until(lambda: state(hass, ENERGY).state == "2000.0")
    assert state(hass, STATUS).last_reported == reported
    assert state(hass, ENERGY).last_reported > reported


async def test_a_charger_that_is_asked_reports_every_entity_each_time(
    hass: HomeAssistant, loaded: MockConfigEntry, later: Later
) -> None:
    assert state(hass, CONNECTION).state == "polling"
    reported = state(hass, STATUS).last_reported
    await later()
    assert state(hass, STATUS).last_reported > reported


async def test_the_charger_is_read_while_the_live_connection_is_down(
    hass: HomeAssistant, followed: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    charger.takes_connections = False
    charger.values["eto"] = 2_000_000
    await charger.drop()
    # At once, as what was sent can no longer be trusted.
    await until(lambda: state(hass, ENERGY).state == "2000.0")
    assert state(hass, CONNECTION).state == "polling"
    charger.values["eto"] = 3_000_000
    await later()
    assert state(hass, ENERGY).state == "3000.0"
    assert _tries(followed)[-1]["error"] == "lost"

    charger.takes_connections = True
    await later()
    await until(lambda: state(hass, CONNECTION).state == "live")
    await hass.async_block_till_done(wait_background_tasks=True)
    asked = len(charger.asked)
    await charger.push({"eto": 4_000_000})
    await until(lambda: state(hass, ENERGY).state == "4000.0")
    await later()
    assert len(charger.asked) == asked
    assert "error" not in _tries(followed)[-1]


async def test_an_old_value_is_not_shown_when_nothing_answers(
    hass: HomeAssistant, followed: MockConfigEntry, charger: SimulatedCharger
) -> None:
    await charger.stop()
    await until(lambda: state(hass, ENERGY).state == "unavailable")
    assert state(hass, CONNECTION).state == "unavailable"


async def test_a_charger_that_cannot_be_followed_at_first_is_read_and_tried_ever_less_often(
    hass: HomeAssistant, followed_entry: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    charger.takes_connections = False
    followed_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(followed_entry.entry_id)
    await hass.async_block_till_done()
    assert state(hass, CONNECTION).state == "polling"
    assert state(hass, ENERGY).state == "3041.04"
    assert [event.get("times", 1) for event in _tries(followed_entry)] == [1]

    await later()
    assert [event.get("times", 1) for event in _tries(followed_entry)] == [2]
    charger.takes_connections = True
    await later()
    # The second pause is twice the first.
    assert (state(hass, CONNECTION).state, charger.connections) == ("polling", 0)
    await later()
    assert (state(hass, CONNECTION).state, charger.connections) == ("live", 1)
    assert not _asked_for_the_password(hass, followed_entry)


async def test_a_charger_that_does_not_take_the_password_is_read_and_its_owner_asked(
    hass: HomeAssistant, followed_entry: MockConfigEntry, charger: SimulatedCharger, later: Later,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    charger.password = "another"
    followed_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(followed_entry.entry_id)
    await hass.async_block_till_done()
    assert followed_entry.state is ConfigEntryState.LOADED
    assert _asked_for_the_password(hass, followed_entry)
    assert state(hass, CONNECTION).state == "polling"
    charger.values["eto"] = 2_000_000
    await later()
    assert state(hass, ENERGY).state == "2000.0"
    # It is not tried again with a password that is known to be wrong.
    assert charger.connections == 1
    assert len(hass.config_entries.flow.async_progress_by_handler(DOMAIN)) == 1
    assert PASSWORD not in caplog.text


async def test_a_password_changed_on_the_charger_is_asked_for(
    hass: HomeAssistant, followed: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    charger.password = "another"
    await charger.drop()
    await until(lambda: state(hass, CONNECTION).state == "polling")
    # The library tries once more by itself, and gives up.
    await later()
    await until(lambda: charger.connections == 2)
    # The reading after that finds out. Time does not pass meanwhile: a connection that is being
    # made while it does is taken to have timed out.
    ends = real_monotonic() + 5
    while not _asked_for_the_password(hass, followed):
        assert real_monotonic() < ends
        await followed.runtime_data.async_refresh()
        await hass.async_block_till_done(wait_background_tasks=True)
    assert charger.connections == 3
    assert followed.state is ConfigEntryState.LOADED
    assert state(hass, ENERGY).state == "3041.04"


async def test_a_password_that_is_refused_when_tried_again_is_asked_for(
    hass: HomeAssistant, followed_entry: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    charger.takes_connections = False
    followed_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(followed_entry.entry_id)
    await hass.async_block_till_done()
    assert not _asked_for_the_password(hass, followed_entry)
    charger.takes_connections, charger.password = True, "another"
    await later()
    assert _asked_for_the_password(hass, followed_entry)
    assert state(hass, CONNECTION).state == "polling"


async def test_unloading_ends_the_live_connection(
    hass: HomeAssistant, followed: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    live = followed.runtime_data.live
    assert live.ready
    assert await hass.config_entries.async_unload(followed.entry_id)
    assert not live.ready
    await later()
    await later()
    assert (charger.connections, charger.asked) == (1, [])


async def test_a_charger_that_cannot_be_set_up_is_not_followed_meanwhile(
    hass: HomeAssistant, followed_entry: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    """Another charger at the address ends the setup, and the connection with it."""
    charger.values["sse"] = "000002"
    followed_entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(followed_entry.entry_id)
    assert followed_entry.state is ConfigEntryState.SETUP_RETRY
    await charger.push({"eto": 2_000_000})
    assert charger.connections == 1
