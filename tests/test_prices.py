"""The charger's own list of prices, which it only sends over the live connection."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from freezegun.api import FrozenDateTimeFactory
from goe_connect.testing import SimulatedCharger
from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import HomeAssistant, State
from pytest_homeassistant.common import MockConfigEntry, mock_restore_cache_with_extra_data

from .conftest import Later, state, until

UNTIL = "sensor.charger_price_list_until"
LIST = "sensor.charger_price_list"
UPDATED = "sensor.charger_price_list_updated"
CONNECTION = "sensor.charger_connection"

@pytest.fixture(autouse=True)
def time_set_first(freezer: FrozenDateTimeFactory) -> None:
    """The time is set before the charger is followed: setting it moves the loop's clock, which
    the library takes for a charger that went silent."""


FIRST = 1798653600
"""2026-12-30 18:00 UTC."""


def _prices(first: int, count: int) -> list[dict[str, float]]:
    """`count` hours of prices from the hour number `first`, each hour with its own price."""
    return [{"start": FIRST + hour * 3600, "end": FIRST + (hour + 1) * 3600,
             "marketprice": 50.5 + hour} for hour in range(first, first + count)]


def _iso(hour: int) -> str:
    return datetime.fromtimestamp(FIRST + hour * 3600, UTC).isoformat()


async def _sent(hass: HomeAssistant, entry: MockConfigEntry, charger: SimulatedCharger,
                prices: list[dict[str, float]]) -> None:
    """The charger sends its prices, as it does: it does not answer with them over HTTP."""
    await charger.send(json.dumps({"type": "deltaStatus", "status": {"awpl": prices}}))
    await until(lambda: entry.runtime_data.data.values.get("awpl") == prices)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_a_charger_that_is_asked_has_no_price_list(
    hass: HomeAssistant, loaded: MockConfigEntry
) -> None:
    assert all(hass.states.get(entity_id) is None for entity_id in (UNTIL, LIST, UPDATED))


@pytest.mark.usefixtures("every_entity_enabled")
async def test_the_prices_the_charger_sends_are_shown(
    hass: HomeAssistant, followed: MockConfigEntry, charger: SimulatedCharger,
    freezer: FrozenDateTimeFactory,
) -> None:
    assert hass.states.get(UNTIL) is None
    await _sent(hass, followed, charger, _prices(0, 3))
    assert state(hass, UNTIL).state == _iso(3)
    shown = state(hass, LIST)
    assert shown.state == "3"
    assert shown.attributes["unit"] == "øre/kWh"
    assert shown.attributes["prices"] == [
        {"start": _iso(hour), "price": 50.5 + hour} for hour in range(3)]
    # Nothing is known of when the charger got them.
    assert state(hass, UPDATED).state == STATE_UNKNOWN
    # An hour that is over is left out: the prices are the same.
    freezer.tick(1)
    await _sent(hass, followed, charger, _prices(1, 2))
    assert (state(hass, UNTIL).state, state(hass, LIST).state) == (_iso(3), "2")
    assert state(hass, UPDATED).state == STATE_UNKNOWN
    # The next day's prices come.
    freezer.tick(1)
    now = datetime.now(UTC).replace(microsecond=0)
    await _sent(hass, followed, charger, _prices(1, 26))
    assert (state(hass, UNTIL).state, state(hass, LIST).state) == (_iso(27), "26")
    assert datetime.fromisoformat(state(hass, UPDATED).state) == now
    # A price that is changed is a change too.
    freezer.tick(1)
    changed = _prices(1, 26)
    changed[5]["marketprice"] = 1.0
    await _sent(hass, followed, charger, changed)
    assert datetime.fromisoformat(state(hass, UPDATED).state) > now


@pytest.mark.usefixtures("every_entity_enabled")
async def test_the_prices_are_unknown_while_the_charger_is_asked_and_when_it_has_none(
    hass: HomeAssistant, followed: MockConfigEntry, charger: SimulatedCharger, later: Later,
    freezer: FrozenDateTimeFactory,
) -> None:
    await _sent(hass, followed, charger, _prices(0, 3))
    freezer.tick(1)
    await _sent(hass, followed, charger, _prices(0, 4))
    updated = state(hass, UPDATED).state
    assert updated != STATE_UNKNOWN
    # A charger with no prices says so, and that is not a moment they came.
    await _sent(hass, followed, charger, [])
    assert (state(hass, UNTIL).state, state(hass, LIST).state) == (STATE_UNKNOWN, "0")
    assert state(hass, LIST).attributes["prices"] == []
    assert state(hass, UPDATED).state == updated
    charger.takes_connections = False
    await charger.drop()
    await until(lambda: state(hass, CONNECTION).state == "polling")
    await later()
    assert (state(hass, UNTIL).state, state(hass, LIST).state) == (STATE_UNKNOWN, STATE_UNKNOWN)
    assert "prices" not in state(hass, LIST).attributes
    assert state(hass, UPDATED).state == updated


@pytest.mark.usefixtures("every_entity_enabled")
async def test_when_the_prices_came_is_kept_over_a_restart(
    hass: HomeAssistant, followed_entry: MockConfigEntry, charger: SimulatedCharger
) -> None:
    came = datetime(2026, 12, 30, 14, 2, 38, tzinfo=UTC)
    mock_restore_cache_with_extra_data(hass, [(
        State(UPDATED, came.isoformat()),
        {"native_value": {"__type": "<class 'datetime.datetime'>", "isoformat": came.isoformat()},
         "native_unit_of_measurement": None})])
    followed_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(followed_entry.entry_id)
    await until(lambda: followed_entry.runtime_data.charger.live)
    await hass.async_block_till_done(wait_background_tasks=True)
    await _sent(hass, followed_entry, charger, _prices(0, 3))
    assert datetime.fromisoformat(state(hass, UPDATED).state) == came


CLOCK = "sensor.charger_clock_last_synchronised"


async def _status(hass: HomeAssistant, entry: MockConfigEntry, charger: SimulatedCharger,
                  status: int) -> None:
    await charger.push({"tsss": status})
    await until(lambda: entry.runtime_data.data.values.get("tsss") == status)
    await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.usefixtures("every_entity_enabled")
async def test_when_the_charger_set_its_clock_is_noted_the_second_it_says_so(
    hass: HomeAssistant, followed: MockConfigEntry, charger: SimulatedCharger,
    freezer: FrozenDateTimeFactory,
) -> None:
    assert state(hass, CLOCK).state == STATE_UNKNOWN
    freezer.tick(1)
    now = datetime.now(UTC).replace(microsecond=0)
    await _status(hass, followed, charger, 1)
    assert datetime.fromisoformat(state(hass, CLOCK).state) == now
    # It says so for a second only: that it no longer does changes nothing.
    freezer.tick(1)
    await _status(hass, followed, charger, 0)
    assert datetime.fromisoformat(state(hass, CLOCK).state) == now
    freezer.tick(1)
    await _status(hass, followed, charger, 1)
    assert datetime.fromisoformat(state(hass, CLOCK).state) > now


@pytest.mark.usefixtures("every_entity_enabled")
async def test_when_the_charger_set_its_clock_is_kept_over_a_restart(
    hass: HomeAssistant, followed_entry: MockConfigEntry, charger: SimulatedCharger
) -> None:
    was = datetime(2026, 12, 31, 10, 19, 2, tzinfo=UTC)
    mock_restore_cache_with_extra_data(hass, [(
        State(CLOCK, was.isoformat()),
        {"native_value": {"__type": "<class 'datetime.datetime'>", "isoformat": was.isoformat()},
         "native_unit_of_measurement": None})])
    followed_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(followed_entry.entry_id)
    await until(lambda: followed_entry.runtime_data.charger.live)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert datetime.fromisoformat(state(hass, CLOCK).state) == was
