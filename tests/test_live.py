"""Following a charger live, and reading it while that cannot be done."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from typing import Any, cast

import pytest
from freezegun.api import FrozenDateTimeFactory
from goe_connect import GoeClient, LiveClient, ResponseError
from goe_connect.testing import SimulatedCharger
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry

from custom_components.goe_connect import coordinator as module
from custom_components.goe_connect.const import DOMAIN

from .conftest import CONNECTION, PASSWORD, SERIAL, Later, real_seconds, state, until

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
    # It was asked while it was set up, and to see that the connection has what it answers.
    asked = list(charger.asked)
    await charger.push({"eto": 2_000_000})
    await until(lambda: state(hass, ENERGY).state == "2000.0")
    await later()
    assert (charger.connections, charger.asked) == (1, asked)
    assert PASSWORD not in caplog.text


async def test_every_kind_of_entity_follows_what_the_charger_sends(
    hass: HomeAssistant, followed: MockConfigEntry, charger: SimulatedCharger
) -> None:
    asked = list(charger.asked)
    await charger.push({"car": 2, "modelStatus": 10, "alw": True, "amp": 10, "lmo": 4, "nrg": [
        230, 231, 229, 1, 15, 15, 15, 3450, 3465, 3435, 0, 10350, 100, 100, 100, 0]})
    await until(lambda: state(hass, STATUS).state == "charging")
    assert [state(hass, entity_id).state for entity_id in (
        "sensor.charger_power", "binary_sensor.charger_charging", "binary_sensor.charger_car",
        "number.charger_charging_current", "select.charger_charging_mode")] == [
        "10.35", "on", "on", "10.0", "price"]
    assert charger.asked == asked


async def test_a_followed_charger_is_set_and_shows_what_it_then_sends(
    hass: HomeAssistant, followed: MockConfigEntry, charger: SimulatedCharger
) -> None:
    asked = list(charger.asked)
    await hass.services.async_call(
        "number", "set_value", {"entity_id": "number.charger_charging_current", "value": 10},
        blocking=True)
    assert charger.was_set == [("amp", 10)]
    assert state(hass, "number.charger_charging_current").state == "10.0"
    # Only what the setting is checked against is asked for; what it then is, the charger sends.
    assert charger.asked == [*asked, ("var", "ama", "rbt")]
    assert state(hass, CONNECTION).state == "live"


async def test_a_setting_the_charger_does_not_send_is_shown_as_it_is(
    hass: HomeAssistant, followed: MockConfigEntry, charger: SimulatedCharger,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The time stands still here, so nothing can be slept through.
    monkeypatch.setattr("goe_connect._charger.LOOK_AGAIN", 0.0)
    monkeypatch.setattr("goe_connect._charger.TAKES", 0.01)
    # The tests ask for the seldom values each time; here it matters that it is every half minute.
    monkeypatch.setattr("goe_connect._charger.MORE_EVERY", 30.0)
    charger.tells_changes = False
    await hass.services.async_call(
        "number", "set_value", {"entity_id": "number.charger_charging_current", "value": 10},
        blocking=True)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert state(hass, "number.charger_charging_current").state == "10.0"
    # That value is asked for from now on. The rest is still what the charger sends.
    assert state(hass, CONNECTION).state == "live"
    assert followed.runtime_data.charger.live_differs == ("amp",)
    assert followed.runtime_data.not_live_because is None
    asked = list(charger.asked)
    charger.tells_changes = True
    await charger.push({"eto": 2_000_000})
    await until(lambda: state(hass, ENERGY).state == "2000.0")
    assert state(hass, "number.charger_charging_current").state == "10.0"
    assert charger.asked == asked


async def test_a_change_the_charger_did_not_send_is_found_and_that_value_is_asked_for(
    hass: HomeAssistant, followed_entry: MockConfigEntry, charger: SimulatedCharger,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The library compares with HTTP every five minutes, and once more when a value differs;
    here each time the charger sends something."""
    monkeypatch.setattr("goe_connect._charger.CROSS_CHECK_EVERY", 0.0)
    monkeypatch.setattr("goe_connect._charger.CHECK_AGAIN", 0.0)
    followed_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(followed_entry.entry_id)
    coordinator = followed_entry.runtime_data
    await until(lambda: coordinator.charger.live)
    await hass.async_block_till_done(wait_background_tasks=True)
    charger.values["eto"] = 2_000_000
    await charger.push({"amp": 7})
    await until(lambda: state(hass, "number.charger_charging_current").state == "7.0")
    assert (state(hass, ENERGY).state, state(hass, CONNECTION).state) == ("3041.04", "live")
    await charger.push({"amp": 8})
    await until(lambda: state(hass, ENERGY).state == "2000.0")
    assert state(hass, CONNECTION).state == "live"
    assert coordinator.charger.live_differs == ("eto",)
    assert coordinator.not_live_because is None


async def test_a_connection_that_leaves_out_many_changes_is_not_read_from(
    hass: HomeAssistant, followed_entry: MockConfigEntry, charger: SimulatedCharger,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("goe_connect._charger.CROSS_CHECK_EVERY", 0.0)
    monkeypatch.setattr("goe_connect._charger.CHECK_AGAIN", 0.0)
    monkeypatch.setattr("goe_connect._charger.NOT_PUSHED_AT_MOST", 0)
    followed_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(followed_entry.entry_id)
    coordinator = followed_entry.runtime_data
    await until(lambda: coordinator.charger.live)
    await hass.async_block_till_done(wait_background_tasks=True)
    charger.values["eto"] = 2_000_000
    await charger.push({"amp": 7})
    await until(lambda: state(hass, "number.charger_charging_current").state == "7.0")
    await charger.push({"amp": 8})
    await until(lambda: state(hass, ENERGY).state == "2000.0")
    assert state(hass, CONNECTION).state == "polling"
    assert coordinator.not_live_because == "it is not read from: did not have a change of: eto"


async def test_a_connection_that_is_not_read_from_does_not_make_each_message_a_request(
    hass: HomeAssistant, followed_entry: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    """The charger sends a message a second. Seen 2026-12-30: each of them asked the charger over
    HTTP, for 20 minutes, until its web server reset every connection."""
    charger.live_lacks = {"acs"}
    followed_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(followed_entry.entry_id)
    coordinator = followed_entry.runtime_data
    await until(lambda: coordinator.charger.live_lacks == ("acs",))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert state(hass, CONNECTION).state == "polling"
    asked = list(charger.asked)
    for energy in range(2_000_000, 2_000_020):
        await charger.push({"eto": energy})
    await until(lambda: coordinator.live._values["eto"] == 2_000_019)
    await hass.async_block_till_done(wait_background_tasks=True)
    # None of them was shown, and none of them asked the charger.
    assert (charger.asked, state(hass, ENERGY).state) == (asked, "3041.04")
    # It is read at the interval.
    await later()
    assert state(hass, ENERGY).state == "2000.019"
    assert len(charger.asked) > len(asked)
    # A connection that is made anew is compared again, and read from when it is fit.
    charger.live_lacks = set()
    await charger.drop()
    # The pause before it connects anew starts when it has seen the connection end.
    await until(lambda: not coordinator.live.ready)
    await later()
    await until(lambda: coordinator.charger.live)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert state(hass, CONNECTION).state == "live"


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
    await hass.async_block_till_done(wait_background_tasks=True)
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
    await hass.async_block_till_done(wait_background_tasks=True)
    assert followed_entry.state is ConfigEntryState.LOADED
    assert _asked_for_the_password(hass, followed_entry)
    assert state(hass, CONNECTION).state == "polling"
    assert followed_entry.runtime_data.not_live_because == "the charger did not take the password"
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
    ends = real_seconds() + 5
    while not _asked_for_the_password(hass, followed):
        assert real_seconds() < ends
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
    await hass.async_block_till_done(wait_background_tasks=True)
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
    asked = list(charger.asked)
    assert await hass.config_entries.async_unload(followed.entry_id)
    assert not live.ready
    await later()
    await later()
    assert (charger.connections, charger.asked) == (1, asked)


async def test_a_charger_that_cannot_be_set_up_is_not_followed_meanwhile(
    hass: HomeAssistant, followed_entry: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    """Another charger at the address ends the setup, and the connection with it."""
    charger.values["sse"] = "000002"
    followed_entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(followed_entry.entry_id)
    assert followed_entry.state is ConfigEntryState.SETUP_RETRY
    await hass.async_block_till_done(wait_background_tasks=True)
    # The connection that was being made beside the reading is ended, or was never made.
    await until(lambda: charger.open_connections == 0)
    assert charger.connections <= 1


# What the live connection is trusted with, and what happens beside it


async def _read_without_it(
    hass: HomeAssistant, entry: MockConfigEntry, charger: SimulatedCharger
) -> None:
    """Set up the entry of a charger that takes no live connection yet, and then does."""
    charger.takes_connections = False
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert state(hass, CONNECTION).state == "polling"
    charger.takes_connections = True


async def test_setting_up_does_not_wait_for_the_live_connection(
    hass: HomeAssistant, followed_entry: MockConfigEntry, charger: SimulatedCharger,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    start, go_on = LiveClient.start, asyncio.Event()
    waited_out: list[None] = []

    async def slowly(self: LiveClient) -> None:
        # Not for ever: a setup that waits for it is to fail this test, not to hang it.
        ends = real_seconds() + 3
        while not go_on.is_set():
            if real_seconds() >= ends:
                waited_out.append(None)
                break
            await asyncio.sleep(0)
        await start(self)

    monkeypatch.setattr(LiveClient, "start", slowly)
    followed_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(followed_entry.entry_id)
    await hass.async_block_till_done()
    assert not waited_out
    assert followed_entry.state is ConfigEntryState.LOADED
    assert (state(hass, CONNECTION).state, state(hass, ENERGY).state) == ("polling", "3041.04")
    assert followed_entry.runtime_data.not_live_because is None
    go_on.set()
    await until(lambda: state(hass, CONNECTION).state == "live")


async def test_what_was_asked_for_is_not_shown_once_the_charger_has_sent_something_newer(
    hass: HomeAssistant, followed_entry: MockConfigEntry, charger: SimulatedCharger,
    later: Later, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A reading is under way when the live connection comes."""
    await _read_without_it(hass, followed_entry, charger)
    answered, go_on = asyncio.Event(), asyncio.Event()
    read = GoeClient.read

    async def held(self: GoeClient, keys: Any = None) -> Mapping[str, object]:
        found = await read(self, keys)
        answered.set()
        await go_on.wait()
        return found

    monkeypatch.setattr(GoeClient, "read", held)
    waiting = asyncio.ensure_future(later())
    coordinator = followed_entry.runtime_data
    try:
        await until(answered.is_set)
        await until(lambda: coordinator.live.ready)
        assert coordinator.not_live_because == "it is not yet compared with what HTTP gives"
        await charger.push({"eto": 4_000_000})
        ends = real_seconds() + 5
        while (await coordinator.live.read())["eto"] != 4_000_000:
            assert real_seconds() < ends
            await asyncio.sleep(0)
    finally:
        # Home Assistant waits for it when the test ends.
        go_on.set()
    await waiting
    await until(lambda: state(hass, CONNECTION).state == "live")
    await hass.async_block_till_done(wait_background_tasks=True)
    assert state(hass, ENERGY).state == "4000.0"


async def test_a_reading_that_ends_after_a_newer_one_the_charger_sent_is_dropped(
    hass: HomeAssistant, followed_entry: MockConfigEntry, charger: SimulatedCharger,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A firmware is noted with every value, which takes a while; here it only works the last
    time."""
    noted = module.async_note_firmware
    noting, go_on = asyncio.Event(), asyncio.Event()
    held = False

    async def slowly(*told: Any) -> None:
        if not held:
            raise ResponseError("not now")
        noting.set()
        await go_on.wait()
        await noted(*told)

    monkeypatch.setattr(module, "async_note_firmware", slowly)
    monkeypatch.setattr(module, "NOTE_TRIES", 100)
    followed_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(followed_entry.entry_id)
    await until(lambda: state(hass, CONNECTION).state == "live")
    await hass.async_block_till_done(wait_background_tasks=True)
    held = True
    reading = hass.async_create_task(followed_entry.runtime_data.async_refresh())
    try:
        # The reading has its values, and is not yet shown.
        await until(noting.is_set)
        await charger.push({"eto": 4_000_000})
        await until(lambda: state(hass, ENERGY).state == "4000.0")
    finally:
        # Home Assistant waits for it when the test ends.
        go_on.set()
    await reading
    assert state(hass, ENERGY).state == "4000.0"


async def test_a_live_connection_that_lacks_a_value_is_not_read_from(
    hass: HomeAssistant, followed_entry: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    charger.live_lacks = {"acs"}
    followed_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(followed_entry.entry_id)
    coordinator = followed_entry.runtime_data
    await until(lambda: coordinator.charger.live_lacks == ("acs",))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert followed_entry.state is ConfigEntryState.LOADED
    assert (coordinator.live.ready, state(hass, CONNECTION).state) == (True, "polling")
    charger.values["eto"] = 2_000_000
    await later()
    assert state(hass, ENERGY).state == "2000.0"
    assert coordinator.not_live_because == "it lacks values that HTTP gives: acs"
    assert not _asked_for_the_password(hass, followed_entry)


async def test_a_live_reading_that_fails_gives_way_to_asking_the_charger(
    hass: HomeAssistant, followed: MockConfigEntry, charger: SimulatedCharger, later: Later,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    coordinator = followed.runtime_data
    read = coordinator.live.read

    async def without_a_serial(keys: object = None) -> Mapping[str, object]:
        return {**await read(), "sse": None}

    monkeypatch.setattr(coordinator.live, "read", without_a_serial)
    await charger.push({"eto": 2_000_000})
    await until(lambda: state(hass, ENERGY).state == "2000.0")
    assert state(hass, CONNECTION).state == "polling"
    assert coordinator.not_live_because == (
        "it is not read from: NotAChargerError: the answer has no serial number, sse")
    assert _tries(followed)[-1]["error"] == coordinator.not_live_because
    charger.values["eto"] = 3_000_000
    await later()
    assert state(hass, ENERGY).state == "3000.0"


async def test_a_followed_charger_whose_reading_fails_is_tried_again_at_the_interval(
    hass: HomeAssistant, followed: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    """It may have nothing new to send, and what it sent is not trusted until it is connected
    to anew."""
    asked = len(charger.asked)
    await charger.push({"sse": "000002"})
    await until(lambda: state(hass, ENERGY).state == STATE_UNAVAILABLE)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert state(hass, CONNECTION).state == STATE_UNAVAILABLE
    # It was asked at once, and is asked again at the interval.
    at_once = len(charger.asked)
    assert at_once > asked
    await later()
    assert len(charger.asked) > at_once
    assert state(hass, ENERGY).state == STATE_UNAVAILABLE
    assert followed.runtime_data.not_live_because == "it is not read from: a live reading failed"
    charger.values["sse"] = SERIAL
    await later()
    assert (state(hass, ENERGY).state, state(hass, CONNECTION).state) == ("3041.04", "polling")
    await charger.drop()
    # The pause before it connects anew starts when it has seen the connection end.
    await until(lambda: not followed.runtime_data.live.ready)
    await later()
    await until(lambda: state(hass, CONNECTION).state == "live")
    assert followed.runtime_data.update_interval is None


async def test_a_live_reading_and_an_answer_that_both_fail_are_tried_again_at_the_interval(
    hass: HomeAssistant, followed: MockConfigEntry, charger: SimulatedCharger, later: Later,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    coordinator = followed.runtime_data
    read = coordinator.live.read

    async def without_a_serial(keys: object = None) -> Mapping[str, object]:
        return {**await read(), "sse": None}

    monkeypatch.setattr(coordinator.live, "read", without_a_serial)
    charger.answer = (503, "")
    await charger.push({"eto": 2_000_000})
    await until(lambda: state(hass, ENERGY).state == STATE_UNAVAILABLE)
    await hass.async_block_till_done(wait_background_tasks=True)
    # The library's own reason is kept.
    assert coordinator.not_live_because == (
        "it is not read from: NotAChargerError: the answer has no serial number, sse")
    charger.answer = None
    await later()
    assert (state(hass, ENERGY).state, state(hass, CONNECTION).state) == ("2000.0", "polling")


async def test_an_unexpected_fault_of_a_live_reading_is_logged_once_and_the_charger_asked(
    hass: HomeAssistant, followed: MockConfigEntry, charger: SimulatedCharger, later: Later,
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    coordinator = followed.runtime_data

    async def faulty(keys: object = None) -> Mapping[str, object]:
        raise RuntimeError(f"it says {PASSWORD}")

    def errors() -> list[logging.LogRecord]:
        # Only the integration's own: others log by the clock, which the test moves.
        return [record for record in caplog.records if record.levelno == logging.ERROR
                and record.name.startswith("custom_components.goe_connect")]

    place = "RuntimeError in faulty, line " + str(faulty.__code__.co_firstlineno + 1)
    for energy, shown in ((2_000_000, "2000.0"), (3_000_000, "3000.0")):
        asked = len(charger.asked)
        with monkeypatch.context() as patched:
            patched.setattr(coordinator.live, "read", faulty)
            await charger.push({"eto": energy})
            # Not what it sent before: it is asked at once.
            await until(lambda: state(hass, ENERGY).state == shown)
            await hass.async_block_till_done(wait_background_tasks=True)
        assert len(charger.asked) > asked
        assert state(hass, CONNECTION).state == "polling"
        assert coordinator.not_live_because == f"it is not read from: unexpected: {place}"
        assert coordinator.update_interval is not None
        # Once for each kind of fault, and never its text.
        assert len(errors()) == 1 and place in errors()[0].getMessage()
        assert PASSWORD not in caplog.text
        await charger.drop()
        # The pause before it connects anew starts when it has seen the connection end.
        await until(lambda: not coordinator.live.ready)
        await later()
        await until(lambda: state(hass, CONNECTION).state == "live")
        await hass.async_block_till_done(wait_background_tasks=True)
    assert [event["error"] for event in coordinator.events.all()
            if event["what"] == "live reading"] == 2 * [f"unexpected: {place}"]


async def test_what_is_shown_is_not_given_as_new_after_a_reading_that_failed(
    hass: HomeAssistant, followed_entry: MockConfigEntry, charger: SimulatedCharger,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A reading is under way while the charger sends a newer one, and then one that fails."""
    noted = module.async_note_firmware
    noting, go_on = asyncio.Event(), asyncio.Event()
    held = False

    async def slowly(*told: Any) -> None:
        if not held:
            raise ResponseError("not now")
        noting.set()
        await go_on.wait()
        await noted(*told)

    monkeypatch.setattr(module, "async_note_firmware", slowly)
    monkeypatch.setattr(module, "NOTE_TRIES", 100)
    followed_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(followed_entry.entry_id)
    await until(lambda: state(hass, CONNECTION).state == "live")
    await hass.async_block_till_done(wait_background_tasks=True)
    coordinator = followed_entry.runtime_data
    held = True
    reading = hass.async_create_task(coordinator.async_refresh())
    succeeded: list[bool] = []
    try:
        await until(noting.is_set)
        await charger.push({"eto": 4_000_000})
        await until(lambda: state(hass, ENERGY).state == "4000.0")
        await charger.push({"sse": "000002"})
        await until(lambda: not coordinator.charger.live)
        followed_entry.async_on_unload(coordinator.async_add_listener(
            lambda: succeeded.append(coordinator.last_update_success)))
    finally:
        # Home Assistant waits for it when the test ends.
        go_on.set()
    await reading
    await hass.async_block_till_done(wait_background_tasks=True)
    assert succeeded == [False]
    assert state(hass, ENERGY).state == STATE_UNAVAILABLE


async def test_the_seldom_values_are_asked_for_anew_after_the_charger_was_followed(
    hass: HomeAssistant, followed: MockConfigEntry, charger: SimulatedCharger,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """What was read before it was followed is older than what it sent meanwhile."""
    monkeypatch.setattr("goe_connect._charger.MORE_EVERY", 30.0)
    coordinator = followed.runtime_data
    before = charger.values["acs"]
    await charger.push({"acs": 1 - cast(int, before)})
    await until(lambda: coordinator.data.values["acs"] != before)
    charger.takes_connections = False
    await charger.drop()
    await until(lambda: state(hass, CONNECTION).state == "polling")
    await hass.async_block_till_done(wait_background_tasks=True)
    assert coordinator.data.values["acs"] == charger.values["acs"]


async def test_an_unexpected_fault_of_the_live_connection_is_logged_once_and_the_charger_read(
    hass: HomeAssistant, followed_entry: MockConfigEntry, charger: SimulatedCharger, later: Later,
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    start = LiveClient.start

    async def faulty(self: LiveClient) -> None:
        raise RuntimeError(f"it says {PASSWORD}")

    monkeypatch.setattr(LiveClient, "start", faulty)
    followed_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(followed_entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert followed_entry.state is ConfigEntryState.LOADED
    assert (state(hass, CONNECTION).state, state(hass, ENERGY).state) == ("polling", "3041.04")
    await later()
    assert [event.get("times", 1) for event in _tries(followed_entry)] == [2]
    assert _tries(followed_entry)[-1]["error"] == "unexpected: RuntimeError in faulty, line " + str(
        faulty.__code__.co_firstlineno + 1)
    # Only the integration's own: others log by the clock, which the test moves.
    errors = [record for record in caplog.records if record.levelno == logging.ERROR
              and record.name.startswith("custom_components.goe_connect")]
    assert len(errors) == 1 and "RuntimeError in faulty" in errors[0].getMessage()
    assert PASSWORD not in caplog.text
    monkeypatch.setattr(LiveClient, "start", start)
    await later()
    await later()
    await until(lambda: state(hass, CONNECTION).state == "live")
    assert not _asked_for_the_password(hass, followed_entry)
