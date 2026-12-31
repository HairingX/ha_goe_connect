"""What every entity of a charger builds on."""

from __future__ import annotations

import re
from abc import abstractmethod
from collections.abc import Callable, Iterable
from functools import cache

from goe_connect import Reading, Setting
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity, EntityDescription
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CONF_INSTALLER, DOMAIN, MANUFACTURER
from .coordinator import GoeConfigEntry, GoeCoordinator
from .tariffs import tariffs_of


NUMBERED = re.compile(r"(card|phase|phase_mapping|power_factor|button_current)_(\d+|l\d|n)(_\w+)?")


SHOWN = "_attr_"
"""What the name of a value starts with that Home Assistant reads from an entity."""


@cache
def _declared(kind: type[Entity]) -> frozenset[str]:
    """The names of the values an entity of this kind can show."""
    return frozenset(name for name in dir(kind) if name.startswith(SHOWN))


def numbered(name: str) -> tuple[str, dict[str, str]]:
    """The translation key of one of several alike, and which of them it is."""
    if (found := NUMBERED.fullmatch(name)) is None:
        return name, {}
    return f"{found[1]}{found[3] or ''}", {"number": found[2].upper()}


SET_ONCE = frozenset({"energy_limit", "phases", "cable_lock"})
"""What most owners use and set once: enabled like the everyday ones, shown with the configuration
(the owner's decision, 2026-12-30). The car is one of them too."""


def setting_category[T](setting: Setting[T]) -> EntityCategory | None:
    """Where a setting is shown: with the controls when it is changed from day to day."""
    everyday = setting.everyday and setting.name not in SET_ONCE
    return None if everyday else EntityCategory.CONFIG


SUBUNITS = {"DKK": "øre", "NOK": "øre", "SEK": "öre", "EUR": "ct"}
"""What a hundredth of a currency is called."""


def price_unit(hass: HomeAssistant, reading: Reading) -> str:
    """The unit of the charger's prices.

    go-e's list of tariffs has it for the tariff the charger is set to, as go-e's app shows it.
    For a tariff that is not in the list it is a hundredth of Home Assistant's own currency: the
    charger counts in hundredths (go-e says ct; measured as øre in Denmark) and does not say of
    which currency.
    """
    if (tariff := tariffs_of(hass).of(reading)) is not None:
        return tariff.unit
    currency = hass.config.currency
    return f"{SUBUNITS.get(currency, f'0.01 {currency}')}/kWh"


def enabled_at_first[T](setting: Setting[T]) -> bool:
    """Whether a setting is enabled when it is first added. Who has asked for the electrician's
    wants to use them."""
    return setting.everyday or setting.installer


def offered[T](entry: GoeConfigEntry, setting: Setting[T]) -> bool:
    """Whether a setting is for the one who uses this charger."""
    return not setting.installer or entry.options.get(CONF_INSTALLER, False)


def add_those_found[D](
    entry: GoeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
    described: Iterable[D],
    exists: Callable[[D, Reading], bool],
    create: Callable[[GoeCoordinator, D], Entity],
) -> None:
    """Add an entity for each of `described` the charger has, and later for those it turns out to
    have, as after an update of its firmware."""
    coordinator = entry.runtime_data
    missing = list(described)

    @callback
    def add_found() -> None:
        found = [each for each in missing if exists(each, coordinator.data)]
        if found:
            missing[:] = [each for each in missing if each not in found]
            async_add_entities(create(coordinator, each) for each in found)

    add_found()
    entry.async_on_unload(coordinator.async_add_listener(add_found))


class GoeEntity(Entity):
    """An entity on the charger's device, kept as the coordinator's latest reading says."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    shown_while_installing = False
    """Whether the entity stays available while a firmware is installed, when the charger is
    neither read nor followed."""

    always_shown = False
    """Whether the entity stays available when the charger cannot be read, as it tells of that."""

    def __init__(self, coordinator: GoeCoordinator, description: EntityDescription) -> None:
        """The entity `description` tells of, named by its translation key."""
        self.coordinator = coordinator
        self.entity_description = description
        state = coordinator.data.state
        self._attr_unique_id = f"{coordinator.serial}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.serial)},
            manufacturer=MANUFACTURER,
            model=state.model,
            name=coordinator.name_shown,
            serial_number=coordinator.serial,
            sw_version=state.firmware,
            configuration_url=f"http://{coordinator.charger.host}",
        )

    @abstractmethod
    def show(self, reading: Reading) -> None:
        """Take over what `reading` says of this entity."""

    follows_tariffs = False
    """Whether the entity shows something of go-e's list of tariffs, and is shown anew when that
    has been read."""

    follows_checks = False
    """Whether the entity shows what the check of every minute finds."""

    async def async_added_to_hass(self) -> None:
        """Follow the coordinator from now on."""
        if self.follows_checks:
            self.async_on_remove(self.coordinator.async_add_check_listener(self._updated))
        self.async_on_remove(self.coordinator.async_add_listener(self._updated))
        if self.follows_tariffs:
            self.async_on_remove(tariffs_of(self.hass).async_add_listener(self._updated))

    async def async_update(self) -> None:
        """Read the charger now, when a person or an automation asks for it."""
        await self.coordinator.async_request_refresh()

    @callback
    def _updated(self) -> None:
        before = self._shown()
        # An old reading is never shown as the charger's present one.
        self._attr_available = self.always_shown or (self.coordinator.last_update_success and (
            self.shown_while_installing or not self.coordinator.installing))
        if self._attr_available:
            self.show(self.coordinator.data)
        # A followed charger sends each change by itself, so most of them are not about this
        # entity. A charger that was asked has answered for every one of them.
        if self.coordinator.charger.live and self._shown() == before:
            return
        self.async_write_ha_state()

    def _shown(self) -> dict[str, object]:
        """Every value of this entity that Home Assistant reads when its state is written."""
        # Some are kept on the entity itself, the others where its kind declares them.
        names = _declared(type(self)) | {name for name in vars(self) if name.startswith(SHOWN)}
        return {name: getattr(self, name, None) for name in names}
