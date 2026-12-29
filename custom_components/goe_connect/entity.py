"""What every entity of a charger builds on."""

from __future__ import annotations

import re
from abc import abstractmethod
from collections.abc import Callable, Iterable

from goe_connect import Reading, Setting
from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity, EntityDescription
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CONF_INSTALLER, DOMAIN, MANUFACTURER
from .coordinator import GoeConfigEntry, GoeCoordinator


NUMBERED = re.compile(r"(card|phase|phase_mapping|power_factor|button_current)_(\d+|l\d|n)(_\w+)?")


def numbered(name: str) -> tuple[str, dict[str, str]]:
    """The translation key of one of several alike, and which of them it is."""
    if (found := NUMBERED.fullmatch(name)) is None:
        return name, {}
    return f"{found[1]}{found[3] or ''}", {"number": found[2].upper()}


def setting_category(everyday: bool) -> EntityCategory | None:
    """Where a setting is shown: with the controls when most owners use it."""
    return None if everyday else EntityCategory.CONFIG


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
            name=coordinator.config_entry.title,
            serial_number=coordinator.serial,
            sw_version=state.firmware,
            configuration_url=f"http://{coordinator.charger.host}",
        )

    @abstractmethod
    def show(self, reading: Reading) -> None:
        """Take over what `reading` says of this entity."""

    async def async_added_to_hass(self) -> None:
        """Follow the coordinator from now on."""
        self.async_on_remove(self.coordinator.async_add_listener(self._updated))

    async def async_update(self) -> None:
        """Read the charger now, when a person or an automation asks for it."""
        await self.coordinator.async_request_refresh()

    @callback
    def _updated(self) -> None:
        # An old reading is never shown as the charger's present one.
        self._attr_available = self.coordinator.last_update_success
        if self._attr_available:
            self.show(self.coordinator.data)
        self.async_write_ha_state()
