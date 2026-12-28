"""A simulated go-e charger behind the integration, and a config entry for it."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from datetime import timedelta

import pytest
from freezegun.api import FrozenDateTimeFactory
from goe_connect.testing import SimulatedCharger
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant, State
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.goe_connect.const import DEFAULT_UPDATE_INTERVAL, DOMAIN

SERIAL = "123456"
"""The simulated charger's serial number, which is the entry's unique id."""
TITLE = "Charger"

type Later = Callable[..., Awaitable[None]]


def state(hass: HomeAssistant, entity_id: str) -> State:
    """The state of `entity_id`, which must exist."""
    found = hass.states.get(entity_id)
    assert found is not None, entity_id
    return found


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
    """The library reads the seldom values each time: its clock is not the tests' frozen one."""
    monkeypatch.setattr("goe_connect._charger.MORE_EVERY", 0.0)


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
def later(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> Later:
    """Let time pass, by default until the next reading."""

    async def pass_time(seconds: float = DEFAULT_UPDATE_INTERVAL + 1) -> None:
        freezer.tick(timedelta(seconds=seconds))
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)

    return pass_time
