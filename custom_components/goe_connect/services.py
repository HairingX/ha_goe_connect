"""The integration's actions."""

from __future__ import annotations

from typing import Any, cast

import probatio
from homeassistant.const import ATTR_CONFIG_ENTRY_ID
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import service

from .const import DOMAIN
from .coordinator import GoeConfigEntry, GoeCoordinator, asked

SEND_POWER = "send_power"
GRID, SOLAR, BATTERY = "grid", "solar", "battery"

SEND_POWER_SCHEMA = probatio.Schema({
    probatio.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
    probatio.Required(GRID): probatio.Coerce(float),
    probatio.Optional(SOLAR): probatio.Coerce(float),
    probatio.Optional(BATTERY): probatio.Coerce(float),
})


def _coordinator(call: ServiceCall) -> GoeCoordinator:
    entry = cast(GoeConfigEntry, service.async_get_config_entry(
        call.hass, DOMAIN, call.data.get(ATTR_CONFIG_ENTRY_ID)))
    return entry.runtime_data


async def _send_power(call: ServiceCall) -> None:
    charger = _coordinator(call).charger
    await asked(charger.send_power(
        grid=call.data[GRID], solar=call.data.get(SOLAR), battery=call.data.get(BATTERY)),
        charger.host)


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Add the integration's actions."""
    # Home Assistant's own type of a schema is not complete.
    services = cast(Any, hass.services)
    services.async_register(DOMAIN, SEND_POWER, _send_power, schema=SEND_POWER_SCHEMA)
