"""Cars an owner describes, and choosing them."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import Any, cast

from goe_connect import GoeClient
from goe_connect.testing import SimulatedCharger
import pytest
from homeassistant.config_entries import SOURCE_DHCP, SOURCE_RECONFIGURE, SOURCE_USER
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from pytest_homeassistant.common import MockConfigEntry

from custom_components.goe_connect.cars import async_remove_given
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


async def _choose(hass: HomeAssistant, option: str) -> None:
    await hass.services.async_call(
        "select", "select_option", {"entity_id": CAR, "option": option}, blocking=True)


async def _restart(hass: HomeAssistant, entry: MockConfigEntry, *, forgotten: bool = False) -> None:
    """Set the charger up anew, as when Home Assistant starts; `forgotten` without what was kept."""
    if forgotten:
        await async_remove_given(hass, entry.entry_id)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()


async def test_which_car_of_ones_own_is_chosen_is_kept_over_a_restart(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    """Its name is never given to the charger: go-e's app stops working with one it does not know."""
    await _answer(hass, await _form(hass, loaded), MINE)
    await _answer(hass, await _form(hass, loaded), MINE | {"name": "Same values"})
    await _choose(hass, "Same values")
    assert state(hass, CAR).state == "Same values"
    await _restart(hass, loaded)
    assert state(hass, CAR).state == "Same values"
    # Without what was kept, the first of those that fit the charger's values is shown.
    await _restart(hass, loaded, forgotten=True)
    assert state(hass, CAR).state == "Enyaq 2027"
    # Someone changes a value in go-e's app, where it is the standard car.
    charger.values["mcpd"] = 0
    await later()
    assert state(hass, CAR).state == "standard"
    await _choose(hass, "skoda_enyaq")
    assert charger.values["ct"] == "SkodaEnyaq"
    assert state(hass, CAR).state == "skoda_enyaq"
    await _restart(hass, loaded)
    assert state(hass, CAR).state == "skoda_enyaq"


async def test_a_car_of_ones_own_with_the_standard_values_is_shown_while_it_is_chosen(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    plain = MINE | {"name": "Plain", "lowest_current": 6, "pause": 0, "woken": False}
    await _answer(hass, await _form(hass, loaded), plain)
    await _choose(hass, "standard")
    assert state(hass, CAR).state == "standard"
    await _choose(hass, "Plain")
    assert state(hass, CAR).state == "Plain"
    await _restart(hass, loaded)
    assert state(hass, CAR).state == "Plain"
    # Without what was kept it cannot be told from the standard car, which then comes first.
    await _restart(hass, loaded, forgotten=True)
    assert state(hass, CAR).state == "standard"


async def test_which_car_is_chosen_is_not_lost_to_a_reading_while_it_is_set(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _answer(hass, await _form(hass, loaded), MINE)
    await _answer(hass, await _form(hass, loaded), MINE | {"name": "Same values"})
    await _choose(hass, "Enyaq 2027")
    coordinator: GoeCoordinator = loaded.runtime_data
    write = GoeClient.write

    async def read_meanwhile(client: GoeClient, values: Mapping[str, object]) -> None:
        await coordinator.async_refresh()
        await write(client, values)
        await coordinator.async_refresh()

    monkeypatch.setattr(GoeClient, "write", read_meanwhile)
    await _choose(hass, "Same values")
    assert state(hass, CAR).state == "Same values"


ONE_PHASE = MINE | {"name": "Twizy", "one_phase": True}
PLAIN_ONE_PHASE = ONE_PHASE | {"lowest_current": 6, "pause": 0, "woken": False}
"""As the form is at first, so only its one phase tells it from the standard car."""


@pytest.mark.parametrize("forgotten", [False, True])
@pytest.mark.parametrize("car", [ONE_PHASE, PLAIN_ONE_PHASE])
async def test_the_phases_are_set_free_after_a_one_phase_car_also_after_a_restart(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger,
    car: dict[str, Any], forgotten: bool,
) -> None:
    # One with three phases and the same values otherwise comes before it.
    await _answer(hass, await _form(hass, loaded), car | {"name": "Three", "one_phase": False})
    await _answer(hass, await _form(hass, loaded), car)
    await _choose(hass, "Twizy")
    assert charger.values["psm"] == 1
    await _restart(hass, loaded, forgotten=forgotten)
    assert state(hass, CAR).state == "Twizy"
    await _choose(hass, "skoda_enyaq")
    assert charger.values["psm"] == 0


@pytest.mark.parametrize("taken_away", [False, True])
async def test_the_phases_are_set_free_after_a_one_phase_car_that_was_changed_or_taken_away(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger, taken_away: bool
) -> None:
    await _answer(hass, await _form(hass, loaded), ONE_PHASE)
    await _choose(hass, "Twizy")
    [subentry] = loaded.subentries.values()
    if taken_away:
        hass.config_entries.async_remove_subentry(loaded, subentry.subentry_id)
        await hass.async_block_till_done()
        assert state(hass, CAR).state == "standard"
    else:
        await _answer(hass, await _form(hass, loaded, subentry.subentry_id),
                      ONE_PHASE | {"name": "Twizy 45", "lowest_current": 10})
        # It is still the car that is chosen; the charger gets its new values when it is chosen again.
        assert state(hass, CAR).state == "Twizy 45"
        assert charger.values["mca"] == 8
    await _choose(hass, "skoda_enyaq")
    assert charger.values["psm"] == 0


async def test_a_changed_car_gives_the_charger_its_new_values_when_it_is_chosen_again(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    await _answer(hass, await _form(hass, loaded), ONE_PHASE)
    await _choose(hass, "Twizy")
    [subentry] = loaded.subentries.values()
    await _answer(hass, await _form(hass, loaded, subentry.subentry_id),
                  ONE_PHASE | {"lowest_current": 10, "one_phase": False})
    await _choose(hass, "Twizy")
    assert (charger.values["mca"], charger.values["psm"]) == (10, 0)
    assert state(hass, CAR).state == "Twizy"


async def test_the_phases_are_set_free_after_a_value_of_a_one_phase_car_was_changed_elsewhere(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    await _answer(hass, await _form(hass, loaded), ONE_PHASE)
    await _choose(hass, "Twizy")
    charger.values["mcpd"] = 0
    await later()
    assert state(hass, CAR).state == "standard"
    await _choose(hass, "skoda_enyaq")
    assert charger.values["psm"] == 0


async def test_the_owners_own_choice_of_phases_is_left_after_another_car_was_chosen_elsewhere(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    await _answer(hass, await _form(hass, loaded), ONE_PHASE)
    await _choose(hass, "Twizy")
    charger.values |= {"ct": "kiaSoul", "su": True, "mcpd": 0}
    await later()
    assert state(hass, CAR).state == "kia_soul"
    charger.was_set.clear()
    await _choose(hass, "skoda_enyaq")
    assert "psm" not in dict(charger.was_set)


async def test_what_is_kept_of_the_car_goes_with_the_charger(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger,
    hass_storage: dict[str, Any],
) -> None:
    await _answer(hass, await _form(hass, loaded), MINE)
    await _choose(hass, "Enyaq 2027")
    kept = f"{DOMAIN}.car.{loaded.entry_id}"
    assert hass_storage[kept]["data"]["car"]["lowest_current"] == 8
    await hass.config_entries.async_remove(loaded.entry_id)
    await hass.async_block_till_done()
    assert kept not in hass_storage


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
        await _choose(hass, option)
    assert [value for key, value in charger.was_set if key == "psm"] == [1, 0]


async def test_the_name_of_a_car_of_ones_own_is_not_in_the_diagnostics(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    charger.values["ct"] = "Inas Zoe"
    found = await async_get_config_entry_diagnostics(hass, loaded)
    assert "Inas Zoe" not in str(found)
