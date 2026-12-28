"""The integration's actions."""

from __future__ import annotations

from datetime import time
from typing import Any, cast

import probatio
from goe_connect import WEEKDAYS, Rule
from homeassistant.const import ATTR_CONFIG_ENTRY_ID
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import service

from .const import DOMAIN
from .coordinator import GoeConfigEntry, GoeCoordinator, asked

SEND_POWER = "send_power"
GRID, SOLAR, BATTERY = "grid", "solar", "battery"
GET_SCHEDULE, SET_SCHEDULE, DELETE_SCHEDULE = "get_schedule", "set_schedule", "delete_schedule"
NUMBER, ENABLED, DAYS, BEGIN, END, CHARGING = "number", "enabled", "days", "begin", "end", "charging"
CHARGING_CHOICES = ["allow", "block", "allow_from_grid", "block_from_grid"]

CHARGER: dict[Any, Any] = {probatio.Optional(ATTR_CONFIG_ENTRY_ID): cv.string}
RULE_NUMBER: dict[Any, Any] = {probatio.Required(NUMBER): probatio.Coerce(int)}

SCHEMAS = {
    SEND_POWER: probatio.Schema({
        **CHARGER,
        probatio.Required(GRID): probatio.Coerce(float),
        probatio.Optional(SOLAR): probatio.Coerce(float),
        probatio.Optional(BATTERY): probatio.Coerce(float),
    }),
    GET_SCHEDULE: probatio.Schema(CHARGER),
    SET_SCHEDULE: probatio.Schema({
        **CHARGER, **RULE_NUMBER,
        probatio.Optional(ENABLED, default=True): cv.boolean,
        probatio.Required(DAYS): probatio.All(cv.ensure_list, [probatio.In(list(WEEKDAYS))]),
        probatio.Required(BEGIN): cv.time,
        probatio.Required(END): cv.time,
        probatio.Required(CHARGING): probatio.In(CHARGING_CHOICES),
    }),
    DELETE_SCHEDULE: probatio.Schema({**CHARGER, **RULE_NUMBER}),
}


def _coordinator(call: ServiceCall) -> GoeCoordinator:
    entry = cast(GoeConfigEntry, service.async_get_config_entry(
        call.hass, DOMAIN, call.data.get(ATTR_CONFIG_ENTRY_ID)))
    return entry.runtime_data


async def _send_power(call: ServiceCall) -> None:
    charger = _coordinator(call).charger
    await asked(charger.send_power(
        grid=call.data[GRID], solar=call.data.get(SOLAR), battery=call.data.get(BATTERY)),
        charger.host)


async def _get_schedule(call: ServiceCall) -> ServiceResponse:
    charger = _coordinator(call).charger
    # As it is now, since a rule is set and deleted by its number.
    found = await asked(charger.read_rules(), charger.host)
    if found is None:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="not_there")
    return {"rules": [None if rule is None else {
        NUMBER: number, ENABLED: rule.enabled, DAYS: [day for day in WEEKDAYS if day in rule.days],
        BEGIN: rule.begin.isoformat(), END: rule.end.isoformat(), CHARGING: rule.control,
    } for number, rule in enumerate(found, 1)]}


async def _set_schedule(call: ServiceCall) -> None:
    begin: time = call.data[BEGIN]
    end: time = call.data[END]
    await _coordinator(call).async_set_rule(call.data[NUMBER], Rule(
        enabled=call.data[ENABLED], days=frozenset(call.data[DAYS]), begin=begin, end=end,
        control=call.data[CHARGING]))


async def _delete_schedule(call: ServiceCall) -> None:
    await _coordinator(call).async_set_rule(call.data[NUMBER], None)


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Add the integration's actions."""
    # Home Assistant's own type of a schema is not complete.
    services = cast(Any, hass.services)
    for name, action in {SEND_POWER: _send_power, SET_SCHEDULE: _set_schedule,
                         DELETE_SCHEDULE: _delete_schedule}.items():
        services.async_register(DOMAIN, name, action, schema=SCHEMAS[name])
    services.async_register(DOMAIN, GET_SCHEDULE, _get_schedule, schema=SCHEMAS[GET_SCHEDULE],
                            supports_response=SupportsResponse.ONLY)
