"""The file an owner sends."""

from __future__ import annotations

import json
from typing import Any, cast

from goe_connect.testing import SimulatedCharger
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry

from custom_components.goe_connect.diagnostics import async_get_config_entry_diagnostics
from custom_components.goe_connect.mapping import async_add_note

from .conftest import SERIAL, Later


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


async def test_nothing_private_is_in_it(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    charger.values |= {"wifis": [{"ssid": "my-network", "key": "my-password"}],
                       "cards": [{"name": "my-card", "cardId": "my-card-id"}]}
    text = json.dumps(await _file(hass, loaded))
    for private in (SERIAL, charger.host, "my-network", "my-password", "my-card", "Example",
                    "00:00:5E"):
        assert private not in text, private


async def test_a_lost_charger_still_gives_a_file(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    charger.answer = (503, "")
    await later()
    found = await _file(hass, loaded)
    assert (found["values"], found["error"], found["last_update_success"]) == (
        None, "ResponseError", False)
    assert found["state"]["firmware"] == "59.4"


async def test_a_charger_that_could_not_be_set_up_gives_a_file(
    hass: HomeAssistant, config_entry: MockConfigEntry, charger: SimulatedCharger
) -> None:
    """The file is needed most when the charger does not work, and the mapping is kept in it."""
    await async_add_note(hass, config_entry.entry_id, {"what": "kept"})
    charger.answer = (404, "Not found")
    config_entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(config_entry.entry_id)
    found = await _file(hass, config_entry)
    assert (found["entry"]["state"], found["error"]) == ("setup_retry", "ResponseError")
    assert found["mapping"] == [{"what": "kept"}]
    assert "state" not in found


async def test_an_unloaded_charger_gives_its_values(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    assert await hass.config_entries.async_unload(loaded.entry_id)
    assert (await _file(hass, loaded))["values"].keys() == charger.values.keys()
