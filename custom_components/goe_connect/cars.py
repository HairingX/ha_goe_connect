"""The cars an owner has described, each kept as a subentry of the charger's entry."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from goe_connect import Car, own_car

from .coordinator import GoeConfigEntry

SUBENTRY_CAR: Final = "car"

NAME: Final = "name"
LOWEST_CURRENT: Final = "lowest_current"
CAN_PAUSE: Final = "can_pause"
PAUSE: Final = "pause"
WOKEN: Final = "woken"
ONE_PHASE: Final = "one_phase"


def described(data: Mapping[str, Any]) -> Car:
    """The car a form or a subentry describes.

    Raises:
        NotPossibleError: it is no car a charger can be given; its name is the form's field.
    """
    return own_car(
        str(data[NAME]), lowest_current=int(data[LOWEST_CURRENT]), can_pause=bool(data[CAN_PAUSE]),
        woken=bool(data[WOKEN]), pause=int(data[PAUSE]), one_phase=bool(data[ONE_PHASE]))


def own_cars(entry: GoeConfigEntry) -> tuple[Car, ...]:
    """The cars the owner of this charger has described."""
    return tuple(described(subentry.data) for subentry in entry.get_subentries_of_type(SUBENTRY_CAR))
