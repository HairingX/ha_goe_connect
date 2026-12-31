"""go-e's list of electricity tariffs: what a charger's price area is, how the list is kept up,
and choosing a tariff."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any, cast

import pytest
from goe_connect import bundled_tariffs
from goe_connect.testing import SimulatedCharger
from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry

from custom_components.goe_connect.diagnostics import async_get_config_entry_diagnostics
from custom_components.goe_connect.entity import price_unit
from custom_components.goe_connect.tariffs import FETCH_EVERY, LOOK_EVERY, tariffs_of

from .conftest import ASKED, Later, state

KEPT = "goe_connect.tariffs"
COUNTRY, SUPPLIER, TARIFF = (
    "sensor.charger_price_country", "sensor.charger_electricity_supplier",
    "sensor.charger_electricity_tariff")
LIMIT, PRICE = "number.charger_price_limit", "sensor.charger_present_price"

NEW: dict[str, object] = {"id": 9999, "country": "DK", "companyname": "A new supplier", "name": "A new tariff",
       "unit": "kr/kWh"}
"""A tariff go-e has, which the library's copy of the list does not."""
OTHER: dict[str, object] = {"id": 9998, "country": "DK", "companyname": "A new supplier", "name": "A new tariff",
         "unit": "kr/kWh"}

type Step = dict[str, Any]
type Configure = Callable[[str, dict[str, Any]], Awaitable[Step]]


def _kept(hass_storage: dict[str, Any], tariffs: list[dict[str, object]], age: timedelta) -> None:
    """A file with go-e's list as it was read `age` ago."""
    hass_storage[KEPT] = {"version": 1, "minor_version": 1, "key": KEPT, "data": {
        "fetched_at": (dt_util.utcnow() - age).isoformat(), "tariffs": tariffs}}


async def _set_up(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


def _shown(hass: HomeAssistant) -> tuple[str, str, str]:
    return state(hass, COUNTRY).state, state(hass, SUPPLIER).state, state(hass, TARIFF).state


class TestWhatThePriceAreaIs:
    async def test_the_country_the_supplier_and_the_tariff_are_shown(
        self, hass: HomeAssistant, loaded: MockConfigEntry
    ) -> None:
        assert _shown(hass) == ("dk", "Modstrøm Danmark", "spotEL Vest")

    async def test_a_tariff_that_is_not_in_the_list_is_unknown(
        self, hass: HomeAssistant, charger: SimulatedCharger, config_entry: MockConfigEntry
    ) -> None:
        charger.values["awc"] = 9999
        await _set_up(hass, config_entry)
        assert _shown(hass) == (STATE_UNKNOWN, STATE_UNKNOWN, STATE_UNKNOWN)

    async def test_a_charger_without_a_price_area_has_none_of_them(
        self, hass: HomeAssistant, charger: SimulatedCharger, config_entry: MockConfigEntry
    ) -> None:
        del charger.values["awc"]
        await _set_up(hass, config_entry)
        assert hass.states.get(TARIFF) is None

    @pytest.mark.usefixtures("every_entity_enabled")
    async def test_the_prices_have_the_unit_of_the_tariff(
        self, hass: HomeAssistant, loaded: MockConfigEntry
    ) -> None:
        assert bundled_tariffs().get(240) is not None
        for entity_id in (LIMIT, PRICE):
            assert state(hass, entity_id).attributes["unit_of_measurement"] == "øre/kWh"

    @pytest.mark.usefixtures("every_entity_enabled")
    async def test_the_unit_follows_the_tariff_the_charger_is_set_to(
        self, hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger, later: Later
    ) -> None:
        charger.values["awc"] = 0
        await later()
        assert _shown(hass) == ("at", "aWATTar", "HOURLY AT")
        for entity_id in (LIMIT, PRICE):
            assert state(hass, entity_id).attributes["unit_of_measurement"] == "ct/kWh"

    @pytest.mark.parametrize(("currency", "unit"), [
        ("DKK", "øre/kWh"), ("SEK", "öre/kWh"), ("EUR", "ct/kWh"), ("USD", "0.01 USD/kWh")])
    async def test_a_price_of_an_unknown_tariff_is_in_hundredths_of_home_assistants_currency(
        self, hass: HomeAssistant, charger: SimulatedCharger, config_entry: MockConfigEntry,
        currency: str, unit: str,
    ) -> None:
        hass.config.currency = currency
        charger.values["awc"] = 9999
        await _set_up(hass, config_entry)
        assert price_unit(hass, config_entry.runtime_data.data) == unit
        assert state(hass, LIMIT).attributes["unit_of_measurement"] == unit


class TestKeepingUpWithGoEsList:
    async def test_without_the_internet_the_list_of_the_library_is_used(
        self, hass: HomeAssistant, loaded: MockConfigEntry, hass_storage: dict[str, Any]
    ) -> None:
        await hass.async_block_till_done(wait_background_tasks=True)
        told = tariffs_of(hass).told()
        assert ASKED == [1] and KEPT not in hass_storage
        assert told["known"] == told["came_with_the_library"] == len(bundled_tariffs())
        assert (told["read_from_go_e"], told["read_at"]) == (0, None)
        assert told["not_read_because"] == "CannotConnectError: no internet in a test"
        assert _shown(hass)[2] == "spotEL Vest"

    async def test_go_es_list_is_read_at_the_start_and_kept(
        self, hass: HomeAssistant, charger: SimulatedCharger, config_entry: MockConfigEntry,
        go_es_list: list[object], hass_storage: dict[str, Any],
    ) -> None:
        charger.values["awc"] = 9999
        go_es_list.append([NEW])
        await _set_up(hass, config_entry)
        assert _shown(hass) == ("dk", "A new supplier", "A new tariff")
        assert state(hass, LIMIT).attributes["unit_of_measurement"] == "kr/kWh"
        assert hass_storage[KEPT]["data"]["tariffs"] == [NEW]
        told = tariffs_of(hass).told()
        assert (told["read_from_go_e"], told["not_read_because"]) == (1, None)
        assert told["known"] == told["came_with_the_library"] + 1

    async def test_what_was_kept_is_there_after_a_restart_without_the_internet(
        self, hass: HomeAssistant, charger: SimulatedCharger, config_entry: MockConfigEntry,
        hass_storage: dict[str, Any],
    ) -> None:
        _kept(hass_storage, [NEW], timedelta(days=30))
        charger.values["awc"] = 9999
        await _set_up(hass, config_entry)
        assert ASKED == [1]
        assert _shown(hass)[2] == "A new tariff"

    async def test_a_list_that_is_new_enough_is_not_read_again(
        self, hass: HomeAssistant, loaded: MockConfigEntry, hass_storage: dict[str, Any],
    ) -> None:
        assert ASKED == [1]

    async def test_a_list_read_this_week_is_not_read_at_the_start(
        self, hass: HomeAssistant, config_entry: MockConfigEntry, hass_storage: dict[str, Any],
    ) -> None:
        _kept(hass_storage, [NEW], FETCH_EVERY - timedelta(hours=1))
        await _set_up(hass, config_entry)
        assert ASKED == []

    async def test_it_is_read_again_when_it_is_a_week_old(
        self, hass: HomeAssistant, charger: SimulatedCharger, config_entry: MockConfigEntry,
        go_es_list: list[object], hass_storage: dict[str, Any], later: Later,
    ) -> None:
        _kept(hass_storage, [OTHER], timedelta(0))
        charger.values["awc"] = 9999
        await _set_up(hass, config_entry)
        go_es_list.append([NEW])
        await later(LOOK_EVERY.total_seconds() + 1)
        assert ASKED == [] and _shown(hass)[2] == STATE_UNKNOWN
        await later(FETCH_EVERY.total_seconds())
        assert ASKED == [1]
        # The entities show it without the charger having said anything new.
        assert _shown(hass)[2] == "A new tariff"

    async def test_a_reading_that_failed_is_tried_again_soon(
        self, hass: HomeAssistant, loaded: MockConfigEntry, go_es_list: list[object], later: Later,
    ) -> None:
        await hass.async_block_till_done(wait_background_tasks=True)
        assert tariffs_of(hass).told()["not_read_because"] is not None
        go_es_list.append([NEW])
        asked = len(ASKED)
        await later(LOOK_EVERY.total_seconds() + 1)
        # Once: it is then new enough.
        assert len(ASKED) == asked + 1
        assert tariffs_of(hass).told()["not_read_because"] is None
        assert tariffs_of(hass).known.get(9999) is not None

    async def test_a_tariff_go_e_takes_off_its_list_stays_known_and_kept(
        self, hass: HomeAssistant, charger: SimulatedCharger, config_entry: MockConfigEntry,
        go_es_list: list[object], hass_storage: dict[str, Any],
    ) -> None:
        _kept(hass_storage, [NEW], timedelta(days=30))
        charger.values["awc"] = 9999
        go_es_list.append([OTHER])
        await _set_up(hass, config_entry)
        assert _shown(hass)[2] == "A new tariff"
        assert hass_storage[KEPT]["data"]["tariffs"] == [OTHER, NEW]

    @pytest.mark.parametrize("answer", [[], {}, "<html>Sign in</html>", [{"id": "no tariff"}]])
    async def test_what_is_not_go_es_list_changes_nothing(
        self, hass: HomeAssistant, config_entry: MockConfigEntry, go_es_list: list[object],
        hass_storage: dict[str, Any], answer: object,
    ) -> None:
        _kept(hass_storage, [NEW], timedelta(days=30))
        before = dict(hass_storage[KEPT]["data"])
        go_es_list.append(answer)
        await _set_up(hass, config_entry)
        told = tariffs_of(hass).told()
        assert ASKED == [1] and hass_storage[KEPT]["data"] == before
        assert told["known"] == told["came_with_the_library"] + 1
        assert told["not_read_because"].startswith("NotATariffListError")
        assert _shown(hass)[2] == "spotEL Vest"

    @pytest.mark.parametrize("data", [{}, {"tariffs": []}, {"tariffs": "none", "fetched_at": 5}])
    async def test_a_file_that_cannot_be_used_is_as_no_file(
        self, hass: HomeAssistant, config_entry: MockConfigEntry, hass_storage: dict[str, Any],
        data: dict[str, object],
    ) -> None:
        hass_storage[KEPT] = {"version": 1, "minor_version": 1, "key": KEPT, "data": data}
        await _set_up(hass, config_entry)
        assert ASKED == [1] and _shown(hass)[2] == "spotEL Vest"
        assert tariffs_of(hass).told()["read_from_go_e"] == 0

    async def test_a_file_without_its_time_is_read_and_go_es_list_is_read_anew(
        self, hass: HomeAssistant, charger: SimulatedCharger, config_entry: MockConfigEntry,
        hass_storage: dict[str, Any],
    ) -> None:
        hass_storage[KEPT] = {"version": 1, "minor_version": 1, "key": KEPT,
                              "data": {"tariffs": [NEW]}}
        charger.values["awc"] = 9999
        await _set_up(hass, config_entry)
        assert ASKED == [1] and _shown(hass)[2] == "A new tariff"

    async def test_an_entity_that_is_taken_away_is_no_longer_told(
        self, hass: HomeAssistant, loaded: MockConfigEntry, go_es_list: list[object], later: Later,
    ) -> None:
        assert await hass.config_entries.async_unload(loaded.entry_id)
        go_es_list.append([NEW])
        await later(LOOK_EVERY.total_seconds() + 1)
        assert tariffs_of(hass).known.get(9999) is not None

    async def test_the_diagnostics_tell_of_the_list(
        self, hass: HomeAssistant, loaded: MockConfigEntry
    ) -> None:
        found = await async_get_config_entry_diagnostics(hass, loaded)
        assert found["tariffs"] == tariffs_of(hass).told()
        assert found["tariff_known"] is True


async def _options(hass: HomeAssistant, entry: MockConfigEntry) -> Step:
    """The first step of choosing a tariff."""
    menu = await hass.config_entries.options.async_init(entry.entry_id)
    return await _answer(hass, cast(Step, menu), {"next_step_id": "tariff"})


async def _answer(hass: HomeAssistant, at: Step, answer: dict[str, Any]) -> Step:
    # Home Assistant annotates the answer as a bare `dict`, so the method is taken by name.
    configure = cast(Configure, getattr(hass.config_entries.options, "async_configure"))
    return await configure(at["flow_id"], answer)


def _field(shown: Step) -> Any:
    [field] = shown["data_schema"].schema
    return field


def _offered(shown: Step) -> Any:
    return shown["data_schema"].schema[_field(shown)].config


def _suggested(shown: Step) -> object:
    described = cast(dict[str, object], _field(shown).description or {})
    return described.get("suggested_value")


class TestChoosingATariff:
    async def test_it_is_chosen_in_three_steps_as_in_go_es_app(
        self, hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
    ) -> None:
        country = await _options(hass, loaded)
        assert (country["step_id"], _suggested(country)) == ("tariff", "DK")
        assert _offered(country)["countries"] == tariffs_of(hass).known.countries()
        supplier = await _answer(hass, country, {"country": "DK"})
        assert (supplier["step_id"], _suggested(supplier)) == ("tariff_supplier", "Modstrøm Danmark")
        assert "Norlys" in _offered(supplier)["options"]
        tariff = await _answer(hass, supplier, {"supplier": "Modstrøm Danmark"})
        assert (tariff["step_id"], _suggested(tariff)) == ("tariff_name", "240")
        assert _offered(tariff)["options"] == [
            {"value": "241", "label": "spotEL Ost"}, {"value": "240", "label": "spotEL Vest"}]
        end = await _answer(hass, tariff, {"tariff": "241"})
        assert (end["type"], end["reason"]) == (FlowResultType.ABORT, "tariff_set")
        assert charger.was_set == [("awc", 241)]
        assert _shown(hass) == ("dk", "Modstrøm Danmark", "spotEL Ost")
        assert loaded.options == {}

    async def test_another_country_and_supplier_have_nothing_filled_in(
        self, hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
    ) -> None:
        supplier = await _answer(hass, await _options(hass, loaded), {"country": "AT"})
        assert _suggested(supplier) is None
        tariff = await _answer(hass, supplier, {"supplier": "aWATTar"})
        assert _suggested(tariff) is None
        await _answer(hass, tariff, {"tariff": "0"})
        assert charger.was_set == [("awc", 0)]

    async def test_an_unknown_tariff_has_nothing_filled_in(
        self, hass: HomeAssistant, charger: SimulatedCharger, config_entry: MockConfigEntry
    ) -> None:
        charger.values["awc"] = 9999
        await _set_up(hass, config_entry)
        country = await _options(hass, config_entry)
        assert _suggested(country) is None
        supplier = await _answer(hass, country, {"country": "DK"})
        assert _suggested(supplier) is None
        assert _suggested(await _answer(hass, supplier, {"supplier": "Norlys"})) is None

    async def test_two_tariffs_of_the_same_name_are_told_apart_by_their_number(
        self, hass: HomeAssistant, config_entry: MockConfigEntry, go_es_list: list[object]
    ) -> None:
        go_es_list.append([NEW, OTHER])
        await _set_up(hass, config_entry)
        supplier = await _answer(hass, await _options(hass, config_entry), {"country": "DK"})
        tariff = await _answer(hass, supplier, {"supplier": "A new supplier"})
        assert _offered(tariff)["options"] == [
            {"value": "9998", "label": "A new tariff (9998)"},
            {"value": "9999", "label": "A new tariff (9999)"}]

    async def test_a_charger_that_does_not_answer_is_asked_again(
        self, hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
    ) -> None:
        supplier = await _answer(hass, await _options(hass, loaded), {"country": "DK"})
        tariff = await _answer(hass, supplier, {"supplier": "Modstrøm Danmark"})
        await charger.stop()
        again = await _answer(hass, tariff, {"tariff": "241"})
        assert (again["step_id"], again["errors"]) == ("tariff_name", {"base": "cannot_connect"})

    async def test_a_charger_without_a_price_area_has_no_tariff_to_choose(
        self, hass: HomeAssistant, charger: SimulatedCharger, config_entry: MockConfigEntry
    ) -> None:
        del charger.values["awc"]
        await _set_up(hass, config_entry)
        end = await _options(hass, config_entry)
        assert (end["type"], end["reason"]) == (FlowResultType.ABORT, "no_tariff")


async def test_what_go_e_has_now_is_kept_over_a_restart(
    hass: HomeAssistant, config_entry: MockConfigEntry, hass_storage: dict[str, Any]
) -> None:
    _kept(hass_storage, [NEW, OTHER], timedelta(days=1))
    hass_storage[KEPT]["data"]["present"] = [9999]
    await _set_up(hass, config_entry)
    tariffs = tariffs_of(hass)
    assert [each.id for each in tariffs.to_choose()] == [9999]
    assert tariffs.known.get(9998) is not None
