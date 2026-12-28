"""Read-only test of the integration against a real go-e charger.

    set GOE_HOST=<charger-ip>, or GOE_HOST = "<charger-ip>" in tests/mysecrets.py (gitignored)
    pytest tests/test_live_charger.py -v -s

NOTHING HERE CHANGES THE CHARGER.
"""

from __future__ import annotations

import importlib
import os

import pytest
import pytest_socket
from goe_connect import ChargingStatus
from homeassistant.const import CONF_HOST, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.goe_connect.const import DOMAIN
from custom_components.goe_connect.coordinator import new_charger
from custom_components.goe_connect.diagnostics import async_get_config_entry_diagnostics

from .conftest import state


def _host() -> str | None:
    if found := os.environ.get("GOE_HOST"):
        return found
    try:
        return str(importlib.import_module("tests.mysecrets").GOE_HOST)
    except (ImportError, AttributeError):
        return None


HOST = _host()
pytestmark = [pytest.mark.live, pytest.mark.skipif(HOST is None, reason="No GOE_HOST configured")]


@pytest.mark.usefixtures("every_entity_enabled", "socket_enabled")
async def test_a_real_charger(hass: HomeAssistant) -> None:
    assert HOST is not None
    pytest_socket.socket_allow_hosts([HOST.split(":")[0], "127.0.0.1"])
    reading = await new_charger(hass, HOST).update()
    entry = MockConfigEntry(domain=DOMAIN, title="Charger", unique_id=reading.state.serial,
                            data={CONF_HOST: HOST})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    found = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    for each in found:
        shown = state(hass, each.entity_id)
        print(f"  {each.entity_id:45} {shown.state} {shown.attributes.get('unit_of_measurement', '')}")
        assert shown.state != STATE_UNAVAILABLE
    assert state(hass, "sensor.charger_status").state in [str(status) for status in ChargingStatus]
    file = str(await async_get_config_entry_diagnostics(hass, entry))
    assert reading.state.serial is not None
    assert HOST not in file and reading.state.serial not in file
