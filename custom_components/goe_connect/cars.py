"""The cars an owner has described, each kept as a subentry of the charger's entry."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from goe_connect import CARS, Car, fits, own_car
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN

SUBENTRY_CAR: Final = "car"

NAME: Final = "name"
LOWEST_CURRENT: Final = "lowest_current"
CAN_PAUSE: Final = "can_pause"
PAUSE: Final = "pause"
WOKEN: Final = "woken"
ONE_PHASE: Final = "one_phase"

STANDARD: Final = CARS[0]
"""What a car that is not in go-e's list is to the charger."""

STORAGE_VERSION = 1


def described(data: Mapping[str, Any]) -> Car:
    """The car a form or a subentry describes.

    Raises:
        NotPossibleError: it is no car a charger can be given; its name is the form's field.
    """
    return own_car(
        str(data[NAME]), lowest_current=int(data[LOWEST_CURRENT]), can_pause=bool(data[CAN_PAUSE]),
        woken=bool(data[WOKEN]), pause=int(data[PAUSE]), one_phase=bool(data[ONE_PHASE]))


def own_cars(entry: ConfigEntry[Any]) -> dict[str, Car]:
    """The cars the owner of this charger has described, each by its subentry."""
    return {subentry.subentry_id: described(subentry.data)
            for subentry in entry.get_subentries_of_type(SUBENTRY_CAR)}


@dataclass(frozen=True)
class Given:
    """A car of the owner's own, as the charger was given it.

    The charger has it as the standard car with other values: go-e's app stops working with a name
    it does not know. So which car it is, is kept here.
    """

    subentry_id: str
    """The car, which may have been changed or taken away since."""
    car: Car
    """What the charger was given."""


def given_now(
    raw: Mapping[str, object], own: Mapping[str, Car], given: Given | None
) -> Given | None:
    """The car of the owner's own that the charger has; None for a car of go-e's list.

    It is the one that was given last, while the charger still has all of it. Without that it is
    told from the charger's values: a car with one phase first, as the phases must be set free
    again after it, then the standard car itself, then the first of the owner's that fits.
    """
    if given is not None and fits(given.car, raw):
        return given
    fitting = [Given(subentry_id, each) for subentry_id, each in own.items() if fits(each, raw)]
    if one_phase := [each for each in fitting if each.car.one_phase]:
        return one_phase[0]
    return None if fits(STANDARD, raw) or not fitting else fitting[0]


def _store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    return Store[dict[str, Any]](hass, STORAGE_VERSION, f"{DOMAIN}.car.{entry_id}")


async def async_load_given(hass: HomeAssistant, entry_id: str) -> Given | None:
    """The car of the owner's own that the charger was given last; None when it was another."""
    stored = await _store(hass, entry_id).async_load()
    if stored is None or stored["car"] is None:
        return None
    return Given(stored["subentry_id"], described(stored["car"]))


async def async_save_given(hass: HomeAssistant, entry_id: str, given: Given | None) -> None:
    """Keep which car of the owner's own the charger was given, over a restart."""
    each = None if given is None else given.car
    await _store(hass, entry_id).async_save({
        "subentry_id": None if given is None else given.subentry_id,
        "car": None if each is None else {
            NAME: each.name, LOWEST_CURRENT: each.lowest_current, CAN_PAUSE: each.can_pause,
            WOKEN: each.woken, PAUSE: each.pause, ONE_PHASE: each.one_phase}})


async def async_remove_given(hass: HomeAssistant, entry_id: str) -> None:
    """Remove what is kept."""
    await _store(hass, entry_id).async_remove()
