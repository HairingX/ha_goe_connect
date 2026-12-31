"""A simulated go-e charger behind the integration, and a config entry for it."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from datetime import timedelta

import pytest
from freezegun.api import FrozenDateTimeFactory
from goe_connect import CannotConnectError, Tariffs, parse_tariffs
from goe_connect.testing import SimulatedCharger
from homeassistant.const import CONF_HOST, CONF_PASSWORD
from homeassistant.core import HomeAssistant, State
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.goe_connect.const import DEFAULT_UPDATE_INTERVAL, DOMAIN

SERIAL = "123456"
"""The simulated charger's serial number, which is the entry's unique id."""
TITLE = "Charger"
PASSWORD = "the charger's own"
CONNECTION = "sensor.charger_connection"

ASKED: list[int] = []
"""Each time go-e's list of tariffs was asked for in the test under way."""

type Later = Callable[..., Awaitable[None]]


def state(hass: HomeAssistant, entity_id: str) -> State:
    """The state of `entity_id`, which must exist."""
    found = hass.states.get(entity_id)
    assert found is not None, entity_id
    return found


def real_seconds() -> float:
    """Seconds on a clock that no test sets.

    Not the loop's clock, which stands still in a test that sets the time, and not freezegun's
    `real_monotonic`, which was seen to stand still with it here.
    """
    return time.clock_gettime(time.CLOCK_MONOTONIC)


async def until(done: Callable[[], bool]) -> None:
    """Wait for what the charger and the library do between them, which Home Assistant does not
    wait for."""
    ends = real_seconds() + 5
    while not done():
        assert real_seconds() < ends, "waited 5 seconds for it"
        await asyncio.sleep(0)


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> Iterator[None]:
    yield


@pytest.fixture(autouse=True)
def no_deprecated_usage(caplog: pytest.LogCaptureFixture) -> Iterator[None]:
    """Fail a test in which Home Assistant reports this integration using something deprecated."""
    yield
    reports = [
        record.getMessage()
        for phase in ("setup", "call")
        for record in caplog.get_records(phase)
        if "custom integration 'goe_connect'" in record.getMessage()
    ]
    assert reports == []


@pytest.fixture(autouse=True)
def every_value_each_time(monkeypatch: pytest.MonkeyPatch) -> None:
    """The library reads the seldom values each time: its clock is not the tests' frozen one.

    A test of when they are read sets it back.
    """
    monkeypatch.setattr("goe_connect._charger.MORE_EVERY", 0.0)


@pytest.fixture(autouse=True)
def no_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    """The charger is only checked once when it is set up, so that what else is asked for can be
    counted. A test of the checks makes them itself."""
    monkeypatch.setattr("custom_components.goe_connect.coordinator.CHECK_EVERY", timedelta(days=9))


@pytest.fixture(autouse=True)
def go_es_list(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    """What go-e's server answers when its list of tariffs is asked for; no test reaches the real
    one. Empty, it does not answer. Each reading is noted in `ASKED`."""
    answers: list[object] = []
    ASKED.clear()

    async def fetch(_: object) -> Tariffs:
        ASKED.append(len(ASKED) + 1)
        if not answers:
            raise CannotConnectError("no internet in a test")
        return parse_tariffs(answers[-1])

    monkeypatch.setattr("custom_components.goe_connect.tariffs.fetch_tariffs", fetch)
    return answers


@pytest.fixture
async def charger(socket_enabled: None) -> AsyncIterator[SimulatedCharger]:
    """The simulated charger, waiting for its cheapest hour.

    It and the integration talk over 127.0.0.1, the only host the tests may reach.
    """
    async with SimulatedCharger() as simulated:
        yield simulated


@pytest.fixture
def every_entity_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every entity is enabled when it is first added, those disabled by default too."""
    monkeypatch.setattr(
        "homeassistant.helpers.entity.Entity.entity_registry_enabled_default",
        property(lambda _: True),
    )


@pytest.fixture
def config_entry(charger: SimulatedCharger) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN, title=TITLE, unique_id=SERIAL, data={CONF_HOST: charger.host})


@pytest.fixture
async def loaded(hass: HomeAssistant, config_entry: MockConfigEntry) -> MockConfigEntry:
    """The config entry, set up."""
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    return config_entry


@pytest.fixture
def followed_entry(charger: SimulatedCharger) -> MockConfigEntry:
    """A config entry with the password of the charger, which now asks for it."""
    charger.password = PASSWORD
    return MockConfigEntry(
        domain=DOMAIN, title=TITLE, unique_id=SERIAL,
        data={CONF_HOST: charger.host, CONF_PASSWORD: PASSWORD})


@pytest.fixture
async def followed(hass: HomeAssistant, followed_entry: MockConfigEntry) -> MockConfigEntry:
    """The config entry with the charger's password, set up: the charger is followed live."""
    followed_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(followed_entry.entry_id)
    # The connection is made beside the setup, and read from once it is compared with HTTP.
    await until(lambda: followed_entry.runtime_data.charger.live)
    await hass.async_block_till_done(wait_background_tasks=True)
    return followed_entry


@pytest.fixture
def later(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> Later:
    """Let time pass, by default until the next reading."""

    async def pass_time(seconds: float = DEFAULT_UPDATE_INTERVAL + 1) -> None:
        freezer.tick(timedelta(seconds=seconds))
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)

    return pass_time
