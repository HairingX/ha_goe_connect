"""What the charger's owner is told under Repairs in Home Assistant: something that lasts, that no
entity makes plain, and that only the owner can do something about. A wrong password is not among
it, as Home Assistant itself asks for the right one."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN
from .tariffs import tariffs_of

if TYPE_CHECKING:
    from .coordinator import GoeCoordinator

CLOCK_OFF = 60.0
"""Seconds the charger's clock may be wrong: it plans the cheap hours by it."""
LASTS = 10
"""How many checks after one another, a minute apart, have to find the same."""

HTTP_SILENT, CLOCK_WRONG, NOT_FOLLOWED, TARIFF_GONE = (
    "http_silent", "clock_wrong", "not_followed", "tariff_gone")
ISSUES = (HTTP_SILENT, CLOCK_WRONG, NOT_FOLLOWED, TARIFF_GONE)


class Issues:
    """The issues of one charger."""

    def __init__(self, coordinator: GoeCoordinator) -> None:
        """No issue has been found yet."""
        self._coordinator = coordinator
        self._found: dict[str, int] = dict.fromkeys(ISSUES, 0)
        """How many checks after one another have found each."""

    def _now(self) -> dict[str, bool]:
        """Which of them there are at this moment."""
        coordinator = self._coordinator
        charger, ahead = coordinator.charger, coordinator.clock_ahead
        tariff = tariffs_of(coordinator.hass).of(coordinator.data)
        return {
            # A charger that is only asked is unavailable then, which says enough.
            HTTP_SILENT: coordinator.http_answers is False and charger.live,
            CLOCK_WRONG: ahead is not None and abs(ahead) > CLOCK_OFF,
            NOT_FOLLOWED: bool(charger.live_lacks) or charger.live_fault is not None,
            TARIFF_GONE: tariff is not None and not tariffs_of(coordinator.hass).offers(tariff)
            and coordinator.data.values.get("awe") is True,
        }

    @callback
    def async_check(self) -> None:
        """Show the issues that have lasted, and take away those that are over."""
        coordinator = self._coordinator
        for issue, there in self._now().items():
            self._found[issue] = self._found[issue] + 1 if there else 0
            if not there:
                ir.async_delete_issue(coordinator.hass, DOMAIN, self._id(issue))
            elif self._found[issue] >= LASTS:
                ir.async_create_issue(
                    coordinator.hass, DOMAIN, self._id(issue), is_fixable=False,
                    severity=ir.IssueSeverity.WARNING, translation_key=issue,
                    translation_placeholders={
                        "name": coordinator.name_shown,
                        "seconds": f"{abs(coordinator.clock_ahead or 0):.0f}"})

    def _id(self, issue: str) -> str:
        return f"{self._coordinator.config_entry.entry_id}_{issue}"


@callback
def async_remove_issues(hass: HomeAssistant, entry_id: str) -> None:
    """Take away every issue of a charger that is no longer set up."""
    for issue in ISSUES:
        ir.async_delete_issue(hass, DOMAIN, f"{entry_id}_{issue}")
