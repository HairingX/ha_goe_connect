"""Setting up, following and removing a charger."""

from __future__ import annotations

import logging

import pytest
from goe_connect.testing import SimulatedCharger
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.goe_connect.const import CONF_UPDATE_INTERVAL, DOMAIN

from .conftest import SERIAL, Later, state

STATUS = "sensor.charger_status"


async def test_the_charger_is_a_device(hass: HomeAssistant, loaded: MockConfigEntry) -> None:
    assert loaded.state is ConfigEntryState.LOADED
    [device] = dr.async_entries_for_config_entry(dr.async_get(hass), loaded.entry_id)
    assert device.identifiers == {(DOMAIN, SERIAL)}
    assert (device.name, device.manufacturer, device.model, device.sw_version,
            device.serial_number) == ("Charger", "go-e", "go-eCharger_V5", "59.4", SERIAL)


async def test_a_firmware_update_is_shown(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    charger.values["fwv"] = "60.6"
    await later()
    [device] = dr.async_entries_for_config_entry(dr.async_get(hass), loaded.entry_id)
    assert device.sw_version == "60.6"


@pytest.mark.parametrize("answer", [(404, "Not found"), (200, "no values")])
async def test_setup_is_tried_again_when_the_charger_gives_no_values(
    hass: HomeAssistant, config_entry: MockConfigEntry, charger: SimulatedCharger,
    answer: tuple[int, str],
) -> None:
    charger.answer = answer
    config_entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.SETUP_RETRY
    assert config_entry.error_reason_translation_key == "no_values"


async def test_a_lost_charger_is_unavailable_and_logged_once(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger, later: Later,
    caplog: pytest.LogCaptureFixture,
) -> None:
    charger.answer = (503, "")
    for _ in range(3):
        await later()
    assert state(hass, STATUS).state == STATE_UNAVAILABLE
    assert state(hass, "sensor.charger_total_energy").state == STATE_UNAVAILABLE
    # Only the integration's own: others log by the clock, which the test moves.
    errors = [r for r in caplog.records
              if r.levelno == logging.ERROR and r.name.startswith("custom_components.goe_connect")]
    assert len(errors) == 1 and "gives no values" in errors[0].getMessage()
    charger.answer = None
    await later()
    assert state(hass, STATUS).state == "waiting_for_cheaper_power"


async def test_a_charger_off_the_network_is_unavailable(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    await charger.stop()
    await later()
    assert state(hass, STATUS).state == STATE_UNAVAILABLE


async def test_another_charger_at_the_address_is_not_taken_for_this_one(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    """Its meter would else become this one's in the energy statistics."""
    charger.values |= {"sse": "000002", "eto": 12}
    await later()
    assert state(hass, "sensor.charger_total_energy").state == STATE_UNAVAILABLE
    charger.values["sse"] = SERIAL
    await later()
    assert state(hass, "sensor.charger_total_energy").state != STATE_UNAVAILABLE


async def test_the_reading_interval_is_followed(
    hass: HomeAssistant, charger: SimulatedCharger, later: Later
) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id=SERIAL, data={CONF_HOST: charger.host},
                            options={CONF_UPDATE_INTERVAL: 60})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    def readings() -> int:
        return sum(keys is not None and "sse" in keys for keys in charger.asked)

    before = readings()
    await later(30)
    assert readings() == before
    await later(31)
    assert readings() == before + 1


async def test_unloading_stops_the_readings(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    assert await hass.config_entries.async_unload(loaded.entry_id)
    assert loaded.state is ConfigEntryState.NOT_LOADED
    asked = len(charger.asked)
    await later()
    assert len(charger.asked) == asked


async def test_an_entity_this_version_does_not_have_is_removed(
    hass: HomeAssistant, config_entry: MockConfigEntry, charger: SimulatedCharger
) -> None:
    config_entry.add_to_hass(hass)
    registry = er.async_get(hass)
    old = registry.async_get_or_create(
        "sensor", DOMAIN, f"{SERIAL}_wanted_energy", config_entry=config_entry)
    kept = registry.async_get_or_create(
        "sensor", DOMAIN, f"{SERIAL}_total_energy", config_entry=config_entry)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert registry.async_get(old.entity_id) is None
    assert registry.async_get(kept.entity_id) is not None


async def test_only_the_values_needed_are_read(
    loaded: MockConfigEntry, charger: SimulatedCharger, later: Later
) -> None:
    """Reading every value at each interval loads the charger, as go-e warns."""
    everything = charger.asked.count(None)
    await later()
    assert charger.asked.count(None) == everything == 1
