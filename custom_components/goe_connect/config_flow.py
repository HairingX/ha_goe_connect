"""Add a charger, find one on the network, change its address and password, and find out what its
values mean."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, cast

import probatio
from goe_connect import (
    NUMBERS,
    PRIVATE_TEXTS,
    CannotConnectError,
    Charger,
    GoeError,
    NotAChargerError,
    NotPossibleError,
    NotTakenError,
    RefusedError,
    ValueChange,
    WrongPasswordError,
    unnamed,
)
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.config_entries import (
    SOURCE_REAUTH,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_HOST, CONF_PASSWORD
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import selector
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from homeassistant.util import dt as dt_util

from .const import (
    CONF_BATTERY_POWER,
    CONF_BATTERY_REVERSED,
    CONF_GRID_POWER,
    CONF_GRID_REVERSED,
    CONF_SOLAR_POWER,
    CONF_INSTALLER,
    CONF_UPDATE_INTERVAL,
    DEFAULT_UPDATE_INTERVAL,
    DOMAIN,
    MAX_UPDATE_INTERVAL,
    MIN_UPDATE_INTERVAL,
)
from .coordinator import GoeConfigEntry, new_charger, new_live
from .tariffs import PRICE_AREA, tariffs_of
from .mapping import Values, async_add_note, found_changes, made_test, shown_value

_LOGGER = logging.getLogger(__name__)

# Home Assistant's own type of a selector is not complete.
HIDDEN: Any = cast(Any, selector).TextSelector(
    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD))

POWER_SENSOR: Any = cast(Any, selector).EntitySelector(selector.EntitySelectorConfig(
    filter=selector.EntityWithDeviceFilterSelectorConfig(
        domain="sensor", device_class=SensorDeviceClass.POWER)))

POWER_SCHEMA = probatio.Schema({
    probatio.Optional(CONF_GRID_POWER): POWER_SENSOR,
    probatio.Optional(CONF_GRID_REVERSED, default=False): bool,
    probatio.Optional(CONF_SOLAR_POWER): POWER_SENSOR,
    probatio.Optional(CONF_BATTERY_POWER): POWER_SENSOR,
    probatio.Optional(CONF_BATTERY_REVERSED, default=False): bool,
})
POWER_OPTIONS = frozenset({CONF_GRID_POWER, CONF_GRID_REVERSED, CONF_SOLAR_POWER, CONF_BATTERY_POWER,
                           CONF_BATTERY_REVERSED})

PASSWORD_SCHEMA = probatio.Schema({probatio.Optional(CONF_PASSWORD): HIDDEN})
"""The charger's own password, with which it is followed live. Without it the charger is read."""
SCHEMA = probatio.Schema({probatio.Required(CONF_HOST): str}).extend(PASSWORD_SCHEMA.schema)

REMOVE_PASSWORD: Final = "remove_password"
"""Take the stored password away. A stored password is never sent to the form, so a field left
empty cannot mean it."""

CLEAR: Final = "clear"
"""The connections to empty: a form cannot tell an emptied field from one left alone."""

CONNECTION_SCHEMA = probatio.Schema({
    **{probatio.Optional(setting.name): str if "topic" in setting.name else HIDDEN
       for setting in PRIVATE_TEXTS},
    probatio.Optional(CLEAR, default=list): cast(Any, selector).SelectSelector(
        selector.SelectSelectorConfig(
            options=[setting.name for setting in PRIVATE_TEXTS], multiple=True,
            translation_key="connection")),
})

WHO: Final = "who"
CONSUMER: Final = "consumer"
INSTALLER: Final = "installer"
CONFIRM: Final = "confirm"
NAME: Final = "name"
PLACE: Final = "place"
PASSWORD: Final = "password"
CARD_NUMBER: Final = "card_number"
CARDS: Final = 10

COUNTRY: Final = "country"
SUPPLIER: Final = "supplier"
TARIFF: Final = "tariff"
PRICE_AREA_SETTING: Final = next(each for each in NUMBERS if each.key == PRICE_AREA)
"""The charger's setting that a tariff's number is."""

WHAT: Final = "what"
VALUE: Final = "value"
COMMENT: Final = "comment"
LINES_SHOWN: Final = 25
"""How many values a form lists; the diagnostics have them all."""


@dataclass(frozen=True)
class FoundCharger:
    """What the flow learns from a charger."""

    host: str
    serial: str
    title: str


async def _identify(hass: HomeAssistant, host: str) -> FoundCharger | str:
    """The charger at `host`, or the translation key of why there is none."""
    if not host:
        return "invalid_host"
    charger = new_charger(hass, host)
    try:
        state = (await charger.update()).state
    except CannotConnectError as err:
        _LOGGER.debug("No charger answers at %s: %s", charger.host, err)
        return "cannot_connect"
    except NotAChargerError as err:
        _LOGGER.debug("No charger at %s: %s", charger.host, err)
        return "not_a_charger"
    except GoeError as err:
        _LOGGER.debug("No charger's values at %s: %s", charger.host, err)
        return "no_values"
    # The library gives no reading without a serial number.
    return FoundCharger(charger.host, state.serial or "", state.name or state.model or "go-e")


async def _not_followed(hass: HomeAssistant, host: str, password: str | None) -> dict[str, str]:
    """Why the charger at `host` cannot be followed live with `password`, by the form's field;
    nothing when it can, or when no password is given.

    The connection is made and ended again: a password is only kept once it is seen to be taken.
    """
    if password is None:
        return {}
    live = new_live(hass, host, password)
    try:
        await live.start()
    except WrongPasswordError:
        return {CONF_PASSWORD: "wrong_password"}
    except GoeError as err:
        _LOGGER.debug("The charger at %s cannot be followed live: %s", live.host, err)
        return {"base": "live_cannot_connect"}
    except Exception as err:  # noqa: BLE001
        # Not its text, which is not known to be free of the password.
        _LOGGER.error("Unexpected error while connecting live to the charger at %s: %s",
                      live.host, type(err).__name__)
        return {"base": "live_unexpected"}
    finally:
        await live.stop()
    if not live.password_asked:
        # Any text would seem to be taken, and a wrong one be kept.
        return {CONF_PASSWORD: "no_password_asked"}
    return {}


def _entry_data(host: str, password: str | None) -> dict[str, str]:
    """What an entry keeps of a charger: a password only when there is one."""
    return {CONF_HOST: host} | ({CONF_PASSWORD: password} if password else {})


def _asked_every(entry: GoeConfigEntry | None = None) -> dict[str, str]:
    """For a form: how many seconds pass between two readings of a charger that is not followed."""
    seconds: int = DEFAULT_UPDATE_INTERVAL
    if entry is not None:
        seconds = entry.options.get(CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL)
    return {"interval": str(seconds)}


def _with_removal(schema: probatio.Schema, entry: GoeConfigEntry) -> probatio.Schema:
    """`schema` for an entry that is changed: one with a password can have it taken away."""
    if CONF_PASSWORD not in entry.data:
        return schema
    return schema.extend({probatio.Optional(REMOVE_PASSWORD, default=False): bool})


def _wanted(
    entry: GoeConfigEntry, user_input: Mapping[str, Any]
) -> tuple[str | None, dict[str, str]]:
    """The password an entry that is changed is to have, and what is wrong with the form.

    A field left empty keeps the stored one.
    """
    typed: str | None = user_input.get(CONF_PASSWORD) or None
    if user_input.get(REMOVE_PASSWORD):
        return None, {CONF_PASSWORD: "password_and_remove"} if typed else {}
    return typed or entry.data.get(CONF_PASSWORD), {}


def _typed(user_input: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """What a form that is shown again is filled in with: what was typed, without the password,
    which is not sent back to the browser."""
    if user_input is None:
        return None
    return {name: value for name, value in user_input.items() if name != CONF_PASSWORD}


def choice(options: Sequence[str] | Sequence[dict[str, str]], names: str | None = None) -> Any:
    """A list to choose one of `options` from, named in the user's language under `names`."""
    config: dict[str, Any] = {"options": options}
    if names is not None:
        config["translation_key"] = names
    return cast(Any, selector).SelectSelector(selector.SelectSelectorConfig(**config))


def dropdown(options: Sequence[str] | Sequence[dict[str, str]]) -> Any:
    """A list to choose one of `options` from, which can be long and is shown as they are named."""
    return cast(Any, selector).SelectSelector(selector.SelectSelectorConfig(
        options=cast(Any, options), mode=selector.SelectSelectorMode.DROPDOWN))


async def _told(telling: Awaitable[None], field: str) -> dict[str, str]:
    """Wait for the charger to do as it is told; what went wrong, by the form's field."""
    try:
        await telling
    except NotPossibleError as err:
        return {field: err.reason}
    except RefusedError:
        return {field: "refused"}
    except NotTakenError:
        return {field: "not_taken"}
    except GoeError:
        return {"base": "cannot_connect"}
    return {}


class GoeConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up a charger, recognised by its serial number."""

    VERSION = 1
    MINOR_VERSION = 1

    _discovered: FoundCharger

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the charger's address, and add it."""
        errors: dict[str, str] = {}
        if user_input is not None:
            found = await _identify(self.hass, str(user_input[CONF_HOST]).strip())
            if isinstance(found, FoundCharger):
                # The same charger can also wait to be added as discovered.
                await self.async_set_unique_id(found.serial, raise_on_progress=False)
                # The same charger at a new address: move the entry there.
                self._moved_to(found)
                password: str | None = user_input.get(CONF_PASSWORD) or None
                errors = await _not_followed(self.hass, found.host, password)
                if not errors:
                    return self.async_create_entry(
                        title=found.title, data=_entry_data(found.host, password))
            else:
                errors["base"] = found
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(SCHEMA, _typed(user_input)),
            errors=errors,
            description_placeholders=_asked_every(),
        )

    async def async_step_zeroconf(self, discovery_info: ZeroconfServiceInfo) -> ConfigFlowResult:
        """A charger announced itself on the network."""
        return await self._discovered_at(discovery_info.host)

    async def async_step_dhcp(self, discovery_info: DhcpServiceInfo) -> ConfigFlowResult:
        """A charger was given an address by the network."""
        return await self._discovered_at(discovery_info.ip)

    async def _discovered_at(self, host: str) -> ConfigFlowResult:
        """Offer to add the charger at `host`, or move the entry it already has there.

        The charger is always asked who it is: two can have changed addresses.
        """
        found = await _identify(self.hass, host)
        if not isinstance(found, FoundCharger):
            return self.async_abort(reason=found)
        await self.async_set_unique_id(found.serial)
        self._moved_to(found)
        self._discovered = found
        self.context["title_placeholders"] = {"name": found.title}
        return await self.async_step_discovery_confirm()

    async def async_step_discovery_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask before adding a discovered charger, and for its password."""
        errors: dict[str, str] = {}
        if user_input is not None:
            password: str | None = user_input.get(CONF_PASSWORD) or None
            errors = await _not_followed(self.hass, self._discovered.host, password)
            if not errors:
                return self.async_create_entry(
                    title=self._discovered.title,
                    data=_entry_data(self._discovered.host, password))
        return self.async_show_form(
            step_id="discovery_confirm",
            data_schema=self.add_suggested_values_to_schema(
                PASSWORD_SCHEMA, _typed(user_input)),
            errors=errors,
            description_placeholders={
                "name": self._discovered.title, "host": self._discovered.host} | _asked_every(),
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the charger's address or its password; it must be the same charger.

        The stored password is not shown: a field left empty keeps it, and a box takes it away,
        after which the charger is read, not followed.
        """
        entry: GoeConfigEntry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            found = await _identify(self.hass, str(user_input[CONF_HOST]).strip())
            if isinstance(found, FoundCharger):
                await self.async_set_unique_id(found.serial, raise_on_progress=False)
                self._abort_if_unique_id_mismatch(reason="other_charger")
                password, errors = _wanted(entry, user_input)
                # The password the entry has was proven when it was given, and a second
                # connection is reported to trouble a charger. The address alone can so be
                # changed while the charger cannot be followed.
                if not errors and password != entry.data.get(CONF_PASSWORD):
                    errors = await _not_followed(self.hass, found.host, password)
                if not errors:
                    return self._saved(entry, _entry_data(found.host, password))
            else:
                errors["base"] = found
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                _with_removal(SCHEMA, entry),
                _typed(user_input) or {CONF_HOST: entry.data[CONF_HOST]}),
            errors=errors,
            description_placeholders=_asked_every(entry),
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """The charger did not take the password it is followed with."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the password again. A field left empty tries the stored one once more, and a
        box takes it away: the charger is then read, not followed."""
        entry: GoeConfigEntry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            host: str = entry.data[CONF_HOST]
            password, errors = _wanted(entry, user_input)
            if not errors:
                errors = await _not_followed(self.hass, host, password)
            if not errors:
                return self._saved(entry, _entry_data(host, password))
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=self.add_suggested_values_to_schema(
                _with_removal(PASSWORD_SCHEMA, entry), _typed(user_input)),
            errors=errors,
            description_placeholders=_asked_every(entry),
        )

    def _saved(self, entry: GoeConfigEntry, data: dict[str, str]) -> ConfigFlowResult:
        """Keep `data` as what the entry knows of its charger, and end the flow."""
        if not entry.update_listeners:
            return self.async_update_reload_and_abort(entry, data=data)
        if self.source == SOURCE_REAUTH and data == dict(entry.data):
            # A charger that is set up reloads itself when its entry changes. A password that is
            # taken after all changes nothing, and the charger is still to be followed with it.
            self.hass.config_entries.async_schedule_reload(entry.entry_id)
        return self.async_update_and_abort(entry, data=data)

    def _moved_to(self, found: FoundCharger) -> None:
        """Abort when this charger is set up already, with its entry moved to where it is now."""
        entry = self.hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, found.serial)
        # A charger that is set up reloads itself when its entry changes.
        self._abort_if_unique_id_configured(
            updates={CONF_HOST: found.host},
            reload_on_update=entry is None or not entry.update_listeners)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: GoeConfigEntry) -> GoeOptionsFlow:
        """The settings of a configured charger, and the guide to its values."""
        return GoeOptionsFlow()


def _lines(texts: list[str]) -> str:
    """A list for a form, cut where it gets too long to read."""
    shown = [f"- {text}" for text in texts[:LINES_SHOWN]]
    if len(texts) > LINES_SHOWN:
        shown.append(f"- … (+{len(texts) - LINES_SHOWN})")
    return "\n".join(shown) or "-"


class GoeOptionsFlow(OptionsFlow):
    """The settings, the charger's connections, and a guide that finds out what its values mean.
    The guide only reads the charger."""

    def __init__(self) -> None:
        """A flow in which nothing has been read yet."""
        self._first: Values = {}
        """The reading the guide started with."""
        self._before: Values = {}
        """The reading right before the change of the test under way."""
        self._what = ""
        self._found: tuple[ValueChange, ...] = ()
        self._fitting: list[str] = []
        """The values that go with what was kept last, as shown."""
        self._country = ""
        """The country whose tariffs are chosen among."""
        self._supplier = ""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Choose what to do."""
        return self.async_show_menu(
            step_id="init", menu_options=[
                "settings", "tariff", "power", "installer", "connection", "network", "card", "map"])

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """How often the charger is read."""
        if user_input is not None:
            return self.async_create_entry(data={**self.config_entry.options, **user_input})
        schema = probatio.Schema({
            probatio.Required(CONF_UPDATE_INTERVAL, default=DEFAULT_UPDATE_INTERVAL): probatio.All(
                probatio.Coerce(int),
                probatio.Range(min=MIN_UPDATE_INTERVAL, max=MAX_UPDATE_INTERVAL)),
        })
        return self.async_show_form(
            step_id="settings",
            data_schema=self.add_suggested_values_to_schema(schema, self.config_entry.options),
        )

    async def async_step_power(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Choose the sensors of the house's power that are sent to the charger."""
        if user_input is not None:
            # A field that was emptied is not in the answer, and is no longer sent.
            kept = {key: value for key, value in self.config_entry.options.items()
                    if key not in POWER_OPTIONS}
            chosen = user_input if CONF_GRID_POWER in user_input else {}
            return self.async_create_entry(data={**kept, **chosen})
        return self.async_show_form(
            step_id="power",
            data_schema=self.add_suggested_values_to_schema(POWER_SCHEMA, self.config_entry.options))

    async def async_step_installer(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose whether the ground check and the limits of the grid can be set."""
        errors: dict[str, str] = {}
        if user_input is not None:
            installer = user_input[WHO] == INSTALLER
            if not installer or user_input[CONFIRM]:
                return self.async_create_entry(
                    data={**self.config_entry.options, CONF_INSTALLER: installer})
            errors[CONFIRM] = "not_confirmed"
        now = INSTALLER if self.config_entry.options.get(CONF_INSTALLER) else CONSUMER
        schema = probatio.Schema({
            probatio.Required(WHO, default=now): choice([CONSUMER, INSTALLER], "who"),
            probatio.Optional(CONFIRM, default=False): bool,
        })
        return self.async_show_form(
            step_id="installer",
            data_schema=self.add_suggested_values_to_schema(schema, user_input), errors=errors)

    async def async_step_network(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Give the charger a Wi-Fi network, or let it forget one."""
        charger, errors = self._charger(), dict[str, str]()
        if user_input is not None:
            errors = await _told(charger.set_network(
                int(user_input[PLACE]), user_input.get(NAME, ""), user_input.get(PASSWORD, "")), NAME)
            if not errors:
                return self.async_abort(reason="network_set")
        try:
            networks = await charger.read_networks()
        except GoeError:
            return self.async_abort(reason="cannot_connect")
        places = [{"value": str(place), "label": f"{place}: {name or '-'}"}
                  for place, name in enumerate(networks, 1)]
        return self.async_show_form(step_id="network", errors=errors, data_schema=probatio.Schema({
            probatio.Required(PLACE): choice(places),
            probatio.Optional(NAME): str,
            probatio.Optional(PASSWORD): HIDDEN,
        }))

    async def async_step_card(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Give a card its number."""
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = await _told(self._charger().set_card_number(
                int(user_input[PLACE]), user_input[CARD_NUMBER]), CARD_NUMBER)
            if not errors:
                return self.async_abort(reason="card_set")
        return self.async_show_form(step_id="card", errors=errors, data_schema=probatio.Schema({
            probatio.Required(PLACE): choice([str(card) for card in range(1, CARDS + 1)]),
            probatio.Required(CARD_NUMBER): HIDDEN,
        }))

    async def async_step_tariff(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Choose the country of the electricity tariff, as the first of the three steps go-e's
        app has: country, supplier, tariff."""
        known = tariffs_of(self.hass).to_choose()
        if user_input is not None:
            self._country = user_input[COUNTRY]
            return await self.async_step_tariff_supplier()
        entry: GoeConfigEntry = self.config_entry
        reading = entry.runtime_data.data
        if PRICE_AREA not in reading.values:
            return self.async_abort(reason="no_tariff")
        now = tariffs_of(self.hass).of(reading)
        schema = probatio.Schema({
            probatio.Required(COUNTRY): cast(Any, selector).CountrySelector(
                selector.CountrySelectorConfig(countries=known.countries())),
        })
        return self.async_show_form(
            step_id="tariff", data_schema=self.add_suggested_values_to_schema(
                schema, {COUNTRY: now.country}
                if now is not None and now.country in known.countries() else {}))

    async def async_step_tariff_supplier(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the supplier, among those of the country."""
        if user_input is not None:
            self._supplier = user_input[SUPPLIER]
            return await self.async_step_tariff_name()
        entry: GoeConfigEntry = self.config_entry
        now = tariffs_of(self.hass).of(entry.runtime_data.data)
        suppliers = tariffs_of(self.hass).to_choose().suppliers(self._country)
        suggested = {SUPPLIER: now.supplier} if now is not None and now.supplier in suppliers else {}
        schema = probatio.Schema({probatio.Required(SUPPLIER): dropdown(suppliers)})
        return self.async_show_form(
            step_id="tariff_supplier",
            data_schema=self.add_suggested_values_to_schema(schema, suggested))

    async def async_step_tariff_name(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the tariff, among those of the supplier, and set the charger to it."""
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = await _told(
                self._charger().set(PRICE_AREA_SETTING, int(user_input[TARIFF])), TARIFF)
            if not errors:
                entry: GoeConfigEntry = self.config_entry
                await entry.runtime_data.async_refresh()
                return self.async_abort(reason="tariff_set")
        offered = tariffs_of(self.hass).to_choose().of(self._country, self._supplier)
        names = [each.name for each in offered]
        # Two tariffs of a supplier can have the same name; their numbers tell them apart.
        options = [{"value": str(each.id),
                    "label": each.name if names.count(each.name) == 1 else f"{each.name} ({each.id})"}
                   for each in offered]
        entry = self.config_entry
        now = tariffs_of(self.hass).of(entry.runtime_data.data)
        suggested = {TARIFF: str(now.id)} if now is not None and now in offered else {}
        schema = probatio.Schema({probatio.Required(TARIFF): dropdown(options)})
        return self.async_show_form(
            step_id="tariff_name", errors=errors,
            data_schema=self.add_suggested_values_to_schema(schema, suggested))

    def _charger(self) -> Charger:
        entry: GoeConfigEntry = self.config_entry
        return new_charger(self.hass, entry.data[CONF_HOST])

    async def async_step_connection(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Set the charger's servers and groups, which can hold passwords.

        They are sent to the charger and kept nowhere else: an entity's state and an action's
        fields would both be stored by the recorder.
        """
        errors: dict[str, str] = {}
        if user_input is not None:
            cleared: list[str] = user_input.pop(CLEAR)
            errors = {name: "set_and_cleared" for name in cleared if name in user_input}
            wanted = user_input | dict.fromkeys(cleared, "")
            if not wanted:
                errors = {"base": "nothing_to_set"}
            if not errors:
                errors = await self._set_connection(wanted)
            if not errors:
                return self.async_abort(reason="connection_set")
        return self.async_show_form(
            step_id="connection", data_schema=CONNECTION_SCHEMA, errors=errors)

    async def _set_connection(self, wanted: dict[str, str]) -> dict[str, str]:
        """Set each of `wanted`; what went wrong, by the field it went wrong for."""
        charger = self._charger()
        errors: dict[str, str] = {}
        for setting in PRIVATE_TEXTS:
            if setting.name in wanted:
                errors |= await _told(charger.set(setting, wanted[setting.name]), setting.name)
            if "base" in errors:
                break
        return errors

    # ------------------------------------------------------------------------------- the guide

    async def _read(self) -> Values | None:
        """Every value the charger has now; None when it does not answer."""
        entry: GoeConfigEntry = self.config_entry
        charger = new_charger(self.hass, entry.data[CONF_HOST])
        try:
            return await charger.read_everything()
        except GoeError as err:
            _LOGGER.info("The guide could not read %s: %s", entry.title, err)
            return None

    async def async_step_map(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Read every value once, tell which are new, and offer the two ways to find out more."""
        raw = await self._read()
        if raw is None:
            return self.async_abort(reason="cannot_connect")
        self._first = raw
        new = unnamed(raw)
        return self.async_show_menu(
            step_id="map",
            menu_options=["shown", "test", "finish"],
            description_placeholders={
                "count": str(len(raw)), "new": ", ".join(f"`{key}`" for key in new) or "-"},
        )

    async def async_step_shown(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Write down a value go-e's app shows, and see which of the charger's can be it."""
        errors: dict[str, str] = {}
        if user_input is not None:
            raw = await self._read()
            if raw is None:
                errors["base"] = "cannot_connect"
            else:
                note = shown_value(dt_util.utcnow(), user_input[WHAT], user_input[VALUE], raw)
                await async_add_note(self.hass, self.config_entry.entry_id, note)
                self._what = f"{note['what']}: {note['value']}"
                self._fitting = [
                    f"`{match['path']}` = {match['value']}"
                    + (f" (÷ {match['scale']:g})" if match["scale"] != 1 else "")
                    for match in note["matches"]]
                return await self.async_step_saved()
        return self.async_show_form(
            step_id="shown",
            data_schema=self.add_suggested_values_to_schema(probatio.Schema({
                probatio.Required(WHAT): str, probatio.Required(VALUE): str}), user_input),
            errors=errors,
        )

    async def async_step_saved(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show what was kept, and offer the next one."""
        return self.async_show_menu(
            step_id="saved",
            menu_options=["shown", "test", "finish"],
            description_placeholders={"what": self._what, "matches": _lines(self._fitting)},
        )

    async def async_step_test(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Say what will be changed in go-e's app, and read the charger right before it."""
        errors: dict[str, str] = {}
        if user_input is not None:
            raw = await self._read()
            if raw is None:
                errors["base"] = "cannot_connect"
            else:
                self._what, self._before = user_input[WHAT], raw
                return await self.async_step_change()
        return self.async_show_form(
            step_id="test",
            data_schema=self.add_suggested_values_to_schema(
                probatio.Schema({probatio.Required(WHAT): str}), user_input),
            errors=errors,
        )

    async def async_step_change(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Wait while the change is made in go-e's app, then read the charger again."""
        errors: dict[str, str] = {}
        if user_input is not None:
            raw = await self._read()
            if raw is None:
                errors["base"] = "cannot_connect"
            else:
                self._found = found_changes(self._first, self._before, raw)
                return await self.async_step_changed()
        return self.async_show_form(
            step_id="change", data_schema=probatio.Schema({}), errors=errors,
            description_placeholders={"what": self._what})

    async def async_step_changed(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show what changed, and keep it with what the owner says of it."""
        if user_input is not None:
            await async_add_note(self.hass, self.config_entry.entry_id, made_test(
                dt_util.utcnow(), self._what, self._found, user_input.get(COMMENT, ""),
                self._before))
            self._fitting = [f"`{change.path}`" for change in self._found]
            return await self.async_step_saved()
        return self.async_show_form(
            step_id="changed",
            data_schema=probatio.Schema({probatio.Optional(COMMENT): str}),
            description_placeholders={"what": self._what, "changes": _lines([
                f"`{change.path}`: {change.before} → {change.after}" for change in self._found])},
        )

    async def async_step_finish(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Say how the result is sent; the settings are left as they are."""
        return self.async_abort(reason="mapping_saved")
