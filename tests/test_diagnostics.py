"""The file an owner sends."""

from __future__ import annotations

import json
from typing import Any, cast

import pytest
from goe_connect import Charger, ResponseError
from goe_connect.testing import SimulatedCharger
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.goe_connect import diagnostics
from custom_components.goe_connect.const import DOMAIN
from custom_components.goe_connect.diagnostics import async_get_config_entry_diagnostics
from custom_components.goe_connect.history import Events, async_remove_history
from custom_components.goe_connect.mapping import async_add_note

from .conftest import PASSWORD, SERIAL, Later, until


@pytest.fixture(autouse=True)
def compared_again_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """The two connections are compared twice without the seconds between."""
    monkeypatch.setattr(diagnostics, "COMPARE_AGAIN", 0)


async def _file(hass: HomeAssistant, entry: MockConfigEntry) -> dict[str, Any]:
    """The diagnostics as they are written to a file."""
    return cast(dict[str, Any], json.loads(json.dumps(
        await async_get_config_entry_diagnostics(hass, entry))))


async def test_it_holds_every_value_and_how_it_is_understood(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    charger.values["zzz"] = {"new": "text"}
    found = await _file(hass, loaded)
    assert found["values"].keys() == charger.values.keys()
    assert found["values"]["zzz"] == {"key 1 of 3 characters": "text of 4 characters"}
    assert found["not_named_by_go_e"] == ["zzz"]
    assert found["status"] == "waiting_for_cheaper_power"
    assert found["state"]["reason"] == "ready_by_waiting"
    assert found["state"]["plan"] == {
        "deadline": "2026-12-29T05:00:00+00:00", "charging_time": 2796.0, "enough_time": True,
        "slots": ["2026-12-29T02:00:00+00:00"],
        "slot_length": 3600.0, "made_at": "2026-12-28T19:12:24+00:00"}
    assert found["mapping"] == []


async def test_it_tells_how_a_charger_that_is_asked_is_followed(
    hass: HomeAssistant, loaded: MockConfigEntry
) -> None:
    assert (await _file(hass, loaded))["connection"] == {
        "kind": "polling", "password_given": False, "not_live_because": "no password is given"}


async def test_it_tells_what_the_live_connection_does_and_never_the_password(
    hass: HomeAssistant, followed: MockConfigEntry, charger: SimulatedCharger
) -> None:
    live = followed.runtime_data.live
    await charger.push({"zzz": 1})
    await charger.send(json.dumps({"type": "deltaStatus", "status": {"only_sent": 1}}))
    await charger.send("no json")
    await until(lambda: live.not_understood == 1)
    charger.values["only_answered"] = 1
    found = await _file(hass, followed)
    assert found["entry"]["data"] == {"host": "**REDACTED**", "password": "**REDACTED**"}
    assert PASSWORD not in json.dumps(found)
    told = found["connection"]
    assert told.pop("longest_silence") >= 0
    assert told == {
        "kind": "live", "password_given": True, "password_refused": False,
        "not_live_because": None, "connected": True, "connections": 1, "lacks": [],
        "did_not_send": [], "sent_late": [],
        "frames_not_understood": 1,
        "writes_answered": 0, "writes_answered_around": 0, "writes_unanswered": 0,
        "full_status": sorted(set(charger.values) - {"zzz", "only_answered"}),
        "only_over_http": ["only_answered"],
        "only_live": ["only_sent"],
        "values_only_live": {},
        "live_but_not_in_the_full_status": ["only_sent", "zzz"],
        "differs_from_http_both_times": [],
        "how_they_differ": {},
    }


async def test_it_tells_the_list_of_prices_the_charger_only_sends(
    hass: HomeAssistant, followed: MockConfigEntry, charger: SimulatedCharger
) -> None:
    assert "price_list" not in (await _file(hass, followed))["connection"]
    prices = [{"start": 1798639200, "end": 1798642800, "marketprice": 97.2365036}]
    await charger.send(json.dumps({"type": "deltaStatus", "status": {"awpl": prices}}))
    await until(lambda: "awpl" in followed.runtime_data.live._values)
    told = (await _file(hass, followed))["connection"]
    assert told["price_list"] == prices and "awpl" in told["only_live"]


async def test_it_names_the_values_the_live_connection_was_not_told_of(
    hass: HomeAssistant, followed: MockConfigEntry, charger: SimulatedCharger,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Not their values. One that differs once changed between the two readings."""
    charger.values |= {"eto": 5, "amp": 7}
    waited: list[float] = []

    async def meanwhile(seconds: float) -> None:
        waited.append(seconds)
        await charger.push({"amp": 7})
        await until(lambda: followed.runtime_data.data.values["amp"] == 7)

    monkeypatch.setattr(diagnostics, "COMPARE_AGAIN", 3.0)
    monkeypatch.setattr(diagnostics, "sleep", meanwhile)
    told = (await _file(hass, followed))["connection"]
    assert told["differs_from_http_both_times"] == ["eto"]
    assert told["how_they_differ"] == {"eto": "int, another value"}
    assert waited == [3.0]


async def test_it_says_so_when_the_charger_cannot_be_compared_again(
    hass: HomeAssistant, followed: MockConfigEntry, charger: SimulatedCharger,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def meanwhile(seconds: float) -> None:
        charger.answer = (503, "")

    monkeypatch.setattr(diagnostics, "sleep", meanwhile)
    told = (await _file(hass, followed))["connection"]
    assert told["differs_from_http_both_times"].startswith("ResponseError")
    assert told["only_over_http"] == []


async def test_it_tells_why_a_live_connection_is_not_read_from(
    hass: HomeAssistant, followed_entry: MockConfigEntry, charger: SimulatedCharger
) -> None:
    charger.live_lacks = {"eto", "acs"}
    followed_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(followed_entry.entry_id)
    await until(lambda: followed_entry.runtime_data.charger.live_lacks != ())
    await hass.async_block_till_done(wait_background_tasks=True)
    told = (await _file(hass, followed_entry))["connection"]
    assert (told["kind"], told["connected"], told["lacks"]) == ("polling", True, ["acs", "eto"])
    assert told["not_live_because"] == "it lacks values that HTTP gives: acs, eto"
    assert told["only_over_http"] == ["acs", "eto"]


async def test_it_compares_nothing_while_the_live_connection_is_down(
    hass: HomeAssistant, followed: MockConfigEntry, charger: SimulatedCharger
) -> None:
    charger.takes_connections = False
    await charger.drop()
    await until(lambda: not followed.runtime_data.live.ready)
    await hass.async_block_till_done(wait_background_tasks=True)
    told = (await _file(hass, followed))["connection"]
    assert (told["kind"], told["password_given"]) == ("polling", True)
    assert "only_over_http" not in told
    assert followed.runtime_data.events.all()[-1]["what"] == "live connection"


async def test_nothing_private_is_in_it(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    charger.values |= {"wifis": [{"ssid": "my-network", "key": "my-password"}],
                       "cards": [{"name": "my-card", "cardId": "my-card-id"}]}
    text = json.dumps(await _file(hass, loaded))
    for private in (SERIAL, charger.host, "my-network", "my-password", "my-card", "Example",
                    "00:00:5E"):
        assert private not in text, private


async def test_a_charger_that_stopped_answering_gives_its_last_reading(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    """Some firmware stops answering, and then the file is needed."""
    charger.answer = (503, "")
    await later()
    found = await _file(hass, loaded)
    assert (found["values_from"][:16], found["last_update_success"]) == ("the last reading", False)
    assert found["problems_now"] == {
        "reading": "ResponseError: HTTP 503, not JSON",
        "reading_everything": "ResponseError: HTTP 503, not JSON"}
    assert found["values"]["amp"] == 16 and len(found["values"]) > 150
    assert "tamper_protection" in found["not_on_this_charger"]
    assert SERIAL not in json.dumps(found)


async def test_a_charger_that_could_not_be_set_up_gives_a_file(
    hass: HomeAssistant, config_entry: MockConfigEntry, charger: SimulatedCharger
) -> None:
    """The file is needed most when the charger does not work, and the mapping is kept in it."""
    await async_add_note(hass, config_entry.entry_id, {"what": "kept"})
    charger.answer = (404, "Not found")
    config_entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(config_entry.entry_id)
    found = await _file(hass, config_entry)
    assert (found["entry"]["state"], found["entry"]["reason"]) == ("setup_retry", "no_values")
    assert found["problems_now"]["reading"] == "ResponseError: HTTP 404, not JSON"
    assert found["values"] is None
    assert found["mapping"] == [{"what": "kept"}]
    assert "state" not in found


async def test_an_unloaded_charger_gives_its_values(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    assert await hass.config_entries.async_unload(loaded.entry_id)
    assert (await _file(hass, loaded))["values"].keys() == charger.values.keys()


async def test_a_new_firmware_tells_what_it_changed(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger,
    caplog: pytest.LogCaptureFixture,
) -> None:
    assert (await _file(hass, loaded))["firmware_changes"] == []
    del charger.values["hla"]
    charger.values |= {"fwv": "61.0", "ten": True, "amp": "16", "lmo": 7}
    await loaded.runtime_data.async_refresh()
    found = await _file(hass, loaded)
    [change] = found["firmware_changes"]
    assert (change["from"], change["to"]) == ("59.4", "61.0")
    assert (change["new"], change["gone"]) == (["ten"], ["hla"])
    assert change["changed"] == {"amp": "number -> text"}
    assert found["not_understood"] == {"charging_current": "amp", "mode": "lmo"}
    assert "are not understood: amp, lmo" in caplog.text
    asked = charger.asked.count(None)
    await hass.config_entries.async_reload(loaded.entry_id)
    await hass.async_block_till_done()
    assert charger.asked.count(None) == asked
    assert len((await _file(hass, loaded))["firmware_changes"]) == 1


async def test_what_went_wrong_is_in_the_file_without_what_was_sent(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    charger.refuses["awe"] = "awe: tried to set api key (my-secret)"
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "switch", "turn_off", {"entity_id": "switch.charger_flexible_prices"}, blocking=True)
    charger.refuses.clear()
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": "switch.charger_flexible_prices"}, blocking=True)
    charger.answer = (503, "")
    for _ in range(3):
        await later()
    charger.answer = None
    refused, done, read = (await _file(hass, loaded))["events"]
    assert refused["error"] == "RefusedError: awe: awe: tried to set api key"
    assert (done["what"], "error" in done) == ("flexible_prices", False)
    assert (read["what"], read["error"], read["times"]) == ("read", "ResponseError: HTTP 503, not JSON", 3)


async def test_a_charger_that_does_not_give_everything_works_all_the_same(
    hass: HomeAssistant, config_entry: MockConfigEntry, charger: SimulatedCharger,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fails(_: Charger) -> None:
        raise ResponseError("too much")

    monkeypatch.setattr(Charger, "read_everything", fails)
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    for _ in range(7):
        await config_entry.runtime_data.async_refresh()
    event = config_entry.runtime_data.events.all()[0]
    assert (event["what"], event["times"]) == ("read everything", 5)


async def test_what_was_kept_goes_with_the_charger(
    hass: HomeAssistant, loaded: MockConfigEntry, hass_storage: dict[str, Any]
) -> None:
    await hass.async_block_till_done()
    kept = f"{DOMAIN}.firmware.{loaded.entry_id}"
    assert "228.4" not in json.dumps(hass_storage[kept])
    await hass.config_entries.async_remove(loaded.entry_id)
    await hass.async_block_till_done()
    assert kept not in hass_storage


async def test_a_firmware_that_breaks_the_reading_tells_what_it_changed(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    """The serial number and the cards have new names, so nothing can be read any more."""
    charger.values["serial_no"] = charger.values.pop("sse")
    charger.values |= {"fwv": "61.0", "eto": None, "cards": [{"n": "Ann", "e": 5}],
                       "ocm": f"charger {SERIAL} updated"}
    await loaded.runtime_data.async_refresh()
    await hass.config_entries.async_reload(loaded.entry_id)
    found = await _file(hass, loaded)
    assert (found["entry"]["state"], found["entry"]["reason"]) == ("setup_retry", "no_values")
    assert "no serial number" in found["problems_now"]["reading"]
    change = found["changed_since_the_firmware_before"]
    assert (change["from"], change["to"]) == ("59.4", "61.0")
    assert (change["new"], change["gone"]) == (["ocm", "serial_no"], ["sse"])
    assert change["changed"] == {
        "cards": "list of object of cardId, energy, name -> list of object of e, n"}
    assert change["no_value_now"] == ["eto"]
    assert found["forms_of_what_is_private"]["cards"] == "list of object of e, n"
    assert SERIAL not in json.dumps(found) and "Ann" not in json.dumps(found)
    assert "sse" not in found["values"]


async def test_a_value_that_comes_some_time_after_the_update_is_told_too(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    charger.values |= {"fwv": "61.0", "amp": None}
    await loaded.runtime_data.async_refresh()
    charger.values["amp"] = "16"
    found = await _file(hass, loaded)
    assert found["firmware_changes"][0]["no_value_now"] == ["amp"]
    assert found["changed_since_the_firmware_before"]["changed"] == {"amp": "number -> text"}


async def test_nothing_is_said_of_a_firmware_before_when_none_was_seen(
    hass: HomeAssistant, loaded: MockConfigEntry, config_entry: MockConfigEntry
) -> None:
    assert (await _file(hass, loaded))["changed_since_the_firmware_before"] is None
    await async_remove_history(hass, loaded.entry_id)
    assert (await _file(hass, loaded))["changed_since_the_firmware_before"] is None


@pytest.mark.parametrize(("said", "kept"), [
    ("fna: failed: my-secret (my-secret)", "fna: failed: ..."),
    ('fna: failed ("my-secret")', "fna: failed"), ("fna: failed ()", "fna: failed"),
    ("fna: failed", "fna: failed")])
def test_what_was_sent_is_taken_out_of_what_the_charger_said(said: str, kept: str) -> None:
    events = Events()
    events.add("name", said)
    assert events.all()[0]["error"] == kept


async def test_a_car_name_that_is_not_in_the_list_is_not_in_the_file(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    """Another program can give the charger any name for the car."""
    charger.values["ct"] = "Inas Zoe"
    assert "Inas Zoe" not in str(await _file(hass, loaded))


@pytest.mark.parametrize(("asked", "followed", "how"), [
    (1, 1.5, "int over HTTP, float live"),
    ("a", "b", "str, another value"),
    ([1, 2], [1], "2 items over HTTP, 1 live"),
    ([1, [2, "x"]], [1, [2, "y"]], "item 1 of 2, item 1 of 2, str, another value"),
    ({"a": 1, "b": 2}, {"a": 1, "c": 2, "d": 3}, "1 names only over HTTP, 2 only live"),
    ({"a": 1, "b": [1]}, {"a": 1, "b": [2]}, "name 1 of 2, item 0 of 1, int, another value"),
])
def test_how_two_values_differ_is_told_without_them(
    asked: object, followed: object, how: str
) -> None:
    assert diagnostics._how(asked, followed) == how  # pyright: ignore[reportPrivateUsage]
