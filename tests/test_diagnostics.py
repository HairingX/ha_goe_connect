"""The file an owner sends."""

from __future__ import annotations

import json
from typing import Any, cast

from goe_connect.testing import SimulatedCharger
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry

from custom_components.goe_connect.diagnostics import async_get_config_entry_diagnostics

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
    assert found["values"]["zzz"] == {"new": "text of 4 characters"}
    assert found["not_named_by_go_e"] == ["zzz"]
    assert found["status"] == "waiting_for_cheaper_power"
    assert found["state"]["reason"] == "ready_by_waiting"
    assert found["state"]["plan"] == {
        "deadline": "2026-12-29T05:00:00+00:00", "charging_time": 2796.0, "enough_time": True,
        "slots": ["2026-12-29T02:00:00+00:00"]}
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
