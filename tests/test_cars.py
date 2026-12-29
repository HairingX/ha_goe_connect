"""Cars an owner describes, and choosing them."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, cast

from goe_connect.testing import SimulatedCharger
import pytest
from homeassistant.config_entries import SOURCE_DHCP, SOURCE_RECONFIGURE, SOURCE_USER
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from pytest_homeassistant.common import MockConfigEntry

from custom_components.goe_connect.const import DOMAIN
from custom_components.goe_connect.coordinator import GoeCoordinator
from custom_components.goe_connect.diagnostics import async_get_config_entry_diagnostics

from .conftest import SERIAL, Later, state

CAR = "select.charger_car"
MINE = {"name": "Enyaq 2027", "lowest_current": 8, "can_pause": True, "pause": 60, "woken": True,
        "one_phase": False}

type Step = dict[str, Any]
type Configure = Callable[[str, dict[str, Any]], Awaitable[Step]]


async def _send(manager: object, at: Step, answer: dict[str, Any]) -> Step:
    """Answer a step. Home Assistant annotates the answer as a bare `dict`, so the method is taken
    by name, with the types it has."""
    return await cast(Configure, getattr(manager, "async_configure"))(at["flow_id"], answer)


async def _form(hass: HomeAssistant, entry: MockConfigEntry, subentry_id: str | None = None) -> Step:
    context = {"source": SOURCE_USER} if subentry_id is None else {
        "source": SOURCE_RECONFIGURE, "subentry_id": subentry_id}
    return cast(Step, await hass.config_entries.subentries.async_init(
        (entry.entry_id, "car"), context=cast(Any, context)))


async def _answer(hass: HomeAssistant, at: Step, answer: dict[str, Any]) -> Step:
    result = await _send(hass.config_entries.subentries, at, answer)
    await hass.async_block_till_done()
    return result


async def test_a_car_of_ones_own_is_a_choice_and_is_set_with_what_it_needs(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    assert "Enyaq 2027" not in state(hass, CAR).attributes["options"]
    added = await _answer(hass, await _form(hass, loaded), MINE)
    assert (added["type"], added["title"]) == (FlowResultType.CREATE_ENTRY, "Enyaq 2027")
    assert state(hass, CAR).attributes["options"][-1] == "Enyaq 2027"
    await hass.services.async_call(
        "select", "select_option", {"entity_id": CAR, "option": "Enyaq 2027"}, blocking=True)
    assert dict(charger.was_set) == {
        "ct": "default", "mca": 8, "acp": True, "su": True, "mcpd": 60_000}
    assert state(hass, CAR).state == "Enyaq 2027"


async def test_a_car_of_ones_own_is_told_from_the_chargers_values(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    """Its name is never given to the charger: go-e's app stops working with one it does not know."""
    await _answer(hass, await _form(hass, loaded), MINE)
    await _answer(hass, await _form(hass, loaded), MINE | {"name": "Same values"})
    await hass.services.async_call(
        "select", "select_option", {"entity_id": CAR, "option": "Same values"}, blocking=True)
    assert state(hass, CAR).state == "Same values"
    # Home Assistant starts again: the first of those that fit is shown.
    await hass.config_entries.async_reload(loaded.entry_id)
    await hass.async_block_till_done()
    assert state(hass, CAR).state == "Enyaq 2027"
    # Someone changes a value in go-e's app, where it is the standard car.
    charger.values["mcpd"] = 0
    await later()
    assert state(hass, CAR).state == "standard"
    await hass.services.async_call(
        "select", "select_option", {"entity_id": CAR, "option": "skoda_enyaq"}, blocking=True)
    assert charger.values["ct"] == "SkodaEnyaq"
    assert state(hass, CAR).state == "skoda_enyaq"


async def test_a_car_of_ones_own_with_the_standard_values_is_shown_while_it_is_chosen(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    plain = MINE | {"name": "Plain", "lowest_current": 6, "pause": 0, "woken": False}
    await _answer(hass, await _form(hass, loaded), plain)
    assert state(hass, CAR).state == "standard"
    await hass.services.async_call(
        "select", "select_option", {"entity_id": CAR, "option": "Plain"}, blocking=True)
    assert state(hass, CAR).state == "Plain"


async def test_a_car_is_changed_and_taken_away(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    await _answer(hass, await _form(hass, loaded), MINE)
    [subentry] = loaded.subentries.values()
    shown = await _form(hass, loaded, subentry.subentry_id)
    changed = await _answer(hass, shown, MINE | {"name": "Enyaq 85x", "pause": 120})
    assert (changed["type"], changed["reason"]) == (FlowResultType.ABORT, "reconfigure_successful")
    [subentry] = loaded.subentries.values()
    assert (subentry.title, subentry.unique_id, subentry.data["pause"]) == (
        "Enyaq 85x", "enyaq 85x", 120)
    assert state(hass, CAR).attributes["options"][-1] == "Enyaq 85x"
    await hass.services.async_call(
        "select", "select_option", {"entity_id": CAR, "option": "Enyaq 85x"}, blocking=True)
    assert state(hass, CAR).state == "Enyaq 85x"
    hass.config_entries.async_remove_subentry(loaded, subentry.subentry_id)
    await hass.async_block_till_done()
    assert "Enyaq 85x" not in state(hass, CAR).attributes["options"]
    assert state(hass, CAR).state == "standard"
    charger.values["ct"] = "a name from elsewhere"
    await hass.config_entries.async_reload(loaded.entry_id)
    await hass.async_block_till_done()
    assert state(hass, CAR).state == "unknown"


async def test_a_car_that_cannot_be_is_told_at_its_field(
    hass: HomeAssistant, loaded: MockConfigEntry
) -> None:
    form = await _form(hass, loaded)
    for name, reason in (("SkodaEnyaq", "name_taken"), ("n" * 65, "too_long"), ("  ", "wrong_form")):
        form = await _answer(hass, form, MINE | {"name": name})
        assert form["errors"] == {"name": reason}, name
    await _answer(hass, form, MINE)
    again = await _answer(hass, await _form(hass, loaded), MINE | {"name": "enyaq 2027"})
    assert again["errors"] == {"name": "name_taken"}
    [subentry] = loaded.subentries.values()
    same = await _answer(hass, await _form(hass, loaded, subentry.subentry_id), MINE)
    assert same["reason"] == "reconfigure_successful"


@pytest.fixture
def setups(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The address of each time a charger is set up."""
    made: list[str] = []

    def counted(hass: HomeAssistant, entry: MockConfigEntry) -> GoeCoordinator:
        made.append(entry.data[CONF_HOST])
        return GoeCoordinator(hass, entry)

    monkeypatch.setattr("custom_components.goe_connect.GoeCoordinator", counted)
    return made


@pytest.fixture
async def written_otherwise(
    hass: HomeAssistant, charger: SimulatedCharger, setups: list[str]
) -> MockConfigEntry:
    """A charger that runs, with its address written in another way than the flows write it."""
    entry = MockConfigEntry(domain=DOMAIN, title="Charger", unique_id=SERIAL,
                            data={CONF_HOST: f"{charger.host}/"})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_the_address_of_a_charger_that_runs_is_changed_with_one_reload(
    hass: HomeAssistant, written_otherwise: MockConfigEntry, charger: SimulatedCharger,
    setups: list[str],
) -> None:
    shown = cast(Step, await written_otherwise.start_reconfigure_flow(hass))
    result = await _send(hass.config_entries.flow, shown, {CONF_HOST: charger.host})
    await hass.async_block_till_done()
    assert result["reason"] == "reconfigure_successful"
    assert setups == [f"{charger.host}/", charger.host]


async def test_a_charger_that_runs_and_is_found_elsewhere_is_moved_with_one_reload(
    hass: HomeAssistant, written_otherwise: MockConfigEntry, charger: SimulatedCharger,
    setups: list[str],
) -> None:
    info = DhcpServiceInfo(ip=charger.host, hostname="go-echarger_123456", macaddress="00005e005301")
    result = cast(Step, await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=info))
    await hass.async_block_till_done()
    assert result["reason"] == "already_configured"
    assert setups == [f"{charger.host}/", charger.host]


async def test_a_one_phase_car_of_ones_own_sets_the_phases_free_again(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    await _answer(hass, await _form(hass, loaded), MINE | {"one_phase": True})
    for option in ("Enyaq 2027", "skoda_enyaq"):
        await hass.services.async_call(
            "select", "select_option", {"entity_id": CAR, "option": option}, blocking=True)
    assert [value for key, value in charger.was_set if key == "psm"] == [1, 0]


async def test_the_name_of_a_car_of_ones_own_is_not_in_the_diagnostics(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    charger.values["ct"] = "Inas Zoe"
    found = await async_get_config_entry_diagnostics(hass, loaded)
    assert "Inas Zoe" not in str(found)
