"""Adding a charger, changing it, and the guide to its values."""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable
from ipaddress import ip_address
from pathlib import Path
from typing import Any, cast

import pytest
from goe_connect import LiveClient
from goe_connect.testing import SimulatedCharger
from homeassistant.config_entries import SOURCE_DHCP, SOURCE_USER, SOURCE_ZEROCONF
from homeassistant.const import CONF_HOST, CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from pytest_homeassistant.common import MockConfigEntry

from custom_components.goe_connect.config_flow import REMOVE_PASSWORD
from custom_components.goe_connect.const import CONF_UPDATE_INTERVAL, DOMAIN
from custom_components.goe_connect.coordinator import GoeCoordinator
from custom_components.goe_connect.mapping import NOTES_KEPT, async_add_note, async_load_mapping

from .conftest import CONNECTION, PASSWORD, SERIAL, TITLE, state, until

TRANSLATIONS = Path(__file__).parent.parent / "custom_components" / DOMAIN / "translations"

type Step = dict[str, Any]
"""What a flow shows; which keys it has depends on the kind of step."""


type Configure = Callable[[str, dict[str, Any]], Awaitable[Step]]


async def _send(manager: object, at: Step, answer: dict[str, Any]) -> Step:
    """Answer a step. Home Assistant annotates the answer as a bare `dict`, so the method is taken
    by name, with the types it has."""
    return await cast(Configure, getattr(manager, "async_configure"))(at["flow_id"], answer)


async def _enter(hass: HomeAssistant, at: Step, host: str) -> Step:
    return await _send(hass.config_entries.flow, at, {CONF_HOST: host})


async def _add(hass: HomeAssistant, host: str) -> Step:
    shown = cast(Step, await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}))
    assert (shown["type"], shown["errors"]) == (FlowResultType.FORM, {})
    return await _enter(hass, shown, host)


async def test_a_charger_is_added_by_its_address(
    hass: HomeAssistant, charger: SimulatedCharger
) -> None:
    result = await _add(hass, f" http://{charger.host}/ ")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert (result["title"], result["data"]) == (TITLE, {CONF_HOST: charger.host})
    assert result["result"].unique_id == SERIAL
    await hass.async_block_till_done()
    assert state(hass, "sensor.charger_status").state == "waiting_for_cheaper_power"


@pytest.mark.parametrize(("name", "model", "title"), [
    ("", "go-eCharger_V5", "go-eCharger_V5"), ("", "", "go-e")])
async def test_a_charger_without_a_name(
    hass: HomeAssistant, charger: SimulatedCharger, name: str, model: str, title: str
) -> None:
    charger.values |= {"fna": name, "typ": model}
    assert (await _add(hass, charger.host))["title"] == title


async def test_a_problem_is_told_and_can_be_mended(
    hass: HomeAssistant, charger: SimulatedCharger
) -> None:
    result = await _add(hass, "  ")
    assert result["errors"] == {"base": "invalid_host"}
    charger.answer = (404, "")
    result = await _enter(hass, result, charger.host)
    assert result["errors"] == {"base": "no_values"}
    result = await _enter(hass, result, "127.0.0.1:1")
    assert result["errors"] == {"base": "cannot_connect"}
    charger.answer = (200, '{"sse": "000009", "typ": "controller"}')
    result = await _enter(hass, result, charger.host)
    assert result["errors"] == {"base": "not_a_charger"}
    charger.answer = None
    result = await _enter(hass, result, charger.host)
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_the_same_charger_at_a_new_address_is_moved(
    hass: HomeAssistant, charger: SimulatedCharger
) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id=SERIAL, data={CONF_HOST: "192.0.2.1"})
    entry.add_to_hass(hass)
    result = await _add(hass, charger.host)
    assert (result["type"], result["reason"]) == (FlowResultType.ABORT, "already_configured")
    assert entry.data == {CONF_HOST: charger.host}


async def test_the_address_is_changed(
    hass: HomeAssistant, charger: SimulatedCharger
) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id=SERIAL, data={CONF_HOST: "192.0.2.1"})
    entry.add_to_hass(hass)
    shown = cast(Step, await entry.start_reconfigure_flow(hass))
    charger.answer = (404, "")
    result = await _enter(hass, shown, charger.host)
    assert result["errors"] == {"base": "no_values"}
    charger.answer = None
    result = await _enter(hass, shown, charger.host)
    assert result["reason"] == "reconfigure_successful"
    assert entry.data == {CONF_HOST: charger.host}
    await hass.async_block_till_done()


async def test_the_address_of_another_charger_is_refused(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    shown = cast(Step, await loaded.start_reconfigure_flow(hass))
    charger.values["sse"] = "000002"
    result = await _enter(hass, shown, charger.host)
    assert result["reason"] == "other_charger"


# ---------------------------------------------------------------------------------- discovery


def _announced(monkeypatch: pytest.MonkeyPatch, charger: SimulatedCharger) -> ZeroconfServiceInfo:
    """An announcement of the simulated charger, which cannot answer at a port of its own."""
    monkeypatch.setattr(ZeroconfServiceInfo, "host", property(lambda _: charger.host))
    return ZeroconfServiceInfo(
        ip_address=ip_address("127.0.0.1"), ip_addresses=[ip_address("127.0.0.1")],
        hostname="charger.local.", name="charger", port=80, type="_http._tcp.local.", properties={})


async def _discover(hass: HomeAssistant, info: ZeroconfServiceInfo) -> Step:
    return cast(Step, await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_ZEROCONF}, data=info))


# ----------------------------------------------------------------------------------- password


def _fields(shown: Step) -> list[str]:
    """The names of the fields of a form."""
    return [str(field) for field in shown["data_schema"].schema]


def _suggested(shown: Step) -> dict[str, Any]:
    """What a form's fields are filled in with when it is shown."""
    return {str(field): field.description["suggested_value"]
            for field in shown["data_schema"].schema
            if field.description and "suggested_value" in field.description}


def _asking(hass: HomeAssistant) -> Step:
    """The form in which Home Assistant asks for the password again."""
    [flow] = cast(list[Step], hass.config_entries.flow.async_progress_by_handler(DOMAIN))
    assert flow["step_id"] == "reauth_confirm"
    return flow


async def _set_up(hass: HomeAssistant, charger: SimulatedCharger, password: str) -> MockConfigEntry:
    """An entry with `password` for the charger, set up."""
    entry = MockConfigEntry(domain=DOMAIN, title=TITLE, unique_id=SERIAL,
                            data={CONF_HOST: charger.host, CONF_PASSWORD: password})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    # The live connection is tried beside the setup.
    await hass.async_block_till_done(wait_background_tasks=True)
    return entry


async def test_a_charger_is_added_with_its_password_and_followed(
    hass: HomeAssistant, charger: SimulatedCharger, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    charger.password = PASSWORD
    shown = cast(Step, await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}))
    assert shown["description_placeholders"] == {"interval": "10"}
    result = await _send(hass.config_entries.flow, shown,
                         {CONF_HOST: charger.host, CONF_PASSWORD: "a guess"})
    assert (result["type"], result["errors"]) == (
        FlowResultType.FORM, {CONF_PASSWORD: "wrong_password"})
    # What was typed is shown again, but for the password, which is not sent back.
    assert _suggested(result) == {CONF_HOST: charger.host}
    assert "a guess" not in str(result)
    result = await _send(hass.config_entries.flow, shown,
                         {CONF_HOST: charger.host, CONF_PASSWORD: PASSWORD})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_HOST: charger.host, CONF_PASSWORD: PASSWORD}
    await until(lambda: state(hass, CONNECTION).state == "live")
    assert PASSWORD not in caplog.text
    assert "a guess" not in caplog.text


async def test_a_charger_that_takes_no_live_connection_is_added_without_the_password(
    hass: HomeAssistant, charger: SimulatedCharger
) -> None:
    charger.takes_connections = False
    shown = cast(Step, await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}))
    result = await _send(hass.config_entries.flow, shown,
                         {CONF_HOST: charger.host, CONF_PASSWORD: PASSWORD})
    assert (result["type"], result["errors"]) == (
        FlowResultType.FORM, {"base": "live_cannot_connect"})
    result = await _send(hass.config_entries.flow, shown, {CONF_HOST: charger.host})
    assert result["data"] == {CONF_HOST: charger.host}
    await hass.async_block_till_done()
    assert state(hass, CONNECTION).state == "polling"


async def test_a_discovered_charger_is_added_with_its_password(
    hass: HomeAssistant, charger: SimulatedCharger, monkeypatch: pytest.MonkeyPatch
) -> None:
    charger.password = PASSWORD
    shown = await _discover(hass, _announced(monkeypatch, charger))
    result = await _send(hass.config_entries.flow, shown, {CONF_PASSWORD: "a guess"})
    assert (result["step_id"], result["errors"]) == (
        "discovery_confirm", {CONF_PASSWORD: "wrong_password"})
    assert _suggested(result) == {}
    result = await _send(hass.config_entries.flow, shown, {CONF_PASSWORD: PASSWORD})
    assert result["data"] == {CONF_HOST: charger.host, CONF_PASSWORD: PASSWORD}
    await until(lambda: state(hass, CONNECTION).state == "live")


async def test_the_password_is_added_changed_and_taken_away(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    charger.password = PASSWORD
    shown = cast(Step, await loaded.start_reconfigure_flow(hass))
    assert shown["description_placeholders"] == {"interval": "10"}
    result = await _send(hass.config_entries.flow, shown,
                         {CONF_HOST: charger.host, CONF_PASSWORD: "a guess"})
    assert result["errors"] == {CONF_PASSWORD: "wrong_password"}
    assert _suggested(result) == {CONF_HOST: charger.host}
    assert "a guess" not in str(result)
    result = await _send(hass.config_entries.flow, shown,
                         {CONF_HOST: charger.host, CONF_PASSWORD: PASSWORD})
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert loaded.data == {CONF_HOST: charger.host, CONF_PASSWORD: PASSWORD}
    await until(lambda: state(hass, CONNECTION).state == "live")

    # The stored password is not sent to the form, and a field left empty keeps it.
    shown = cast(Step, await loaded.start_reconfigure_flow(hass))
    assert _suggested(shown) == {CONF_HOST: charger.host}
    assert PASSWORD not in str(shown)
    connections = charger.connections
    result = await _send(hass.config_entries.flow, shown, {CONF_HOST: charger.host})
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert loaded.data == {CONF_HOST: charger.host, CONF_PASSWORD: PASSWORD}
    assert (charger.connections, state(hass, CONNECTION).state) == (connections, "live")

    shown = cast(Step, await loaded.start_reconfigure_flow(hass))
    result = await _send(hass.config_entries.flow, shown, {
        CONF_HOST: charger.host, CONF_PASSWORD: "another", REMOVE_PASSWORD: True})
    assert result["errors"] == {CONF_PASSWORD: "password_and_remove"}
    result = await _send(hass.config_entries.flow, shown,
                         {CONF_HOST: charger.host, REMOVE_PASSWORD: True})
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert loaded.data == {CONF_HOST: charger.host}
    assert state(hass, CONNECTION).state == "polling"
    # Without a stored password there is none to remove.
    shown = cast(Step, await loaded.start_reconfigure_flow(hass))
    assert REMOVE_PASSWORD not in _fields(shown)


async def test_a_password_the_charger_is_followed_with_is_not_tried_again(
    hass: HomeAssistant, followed: MockConfigEntry, charger: SimulatedCharger
) -> None:
    """A second connection is reported to trouble a charger."""
    shown = cast(Step, await followed.start_reconfigure_flow(hass))
    result = await _send(hass.config_entries.flow, shown,
                         {CONF_HOST: charger.host, CONF_PASSWORD: PASSWORD})
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert charger.connections == 1
    assert state(hass, CONNECTION).state == "live"


async def test_the_address_alone_is_changed_while_the_charger_cannot_be_followed(
    hass: HomeAssistant, charger: SimulatedCharger
) -> None:
    """The password that is stored was proven when it was given."""
    charger.password = PASSWORD
    charger.takes_connections = False
    entry = await _set_up(hass, charger, PASSWORD)
    assert state(hass, CONNECTION).state == "polling"
    shown = cast(Step, await entry.start_reconfigure_flow(hass))
    for answer in ({CONF_HOST: f"http://{charger.host}/"},
                   {CONF_HOST: charger.host, CONF_PASSWORD: PASSWORD}):
        result = await _send(hass.config_entries.flow, shown, answer)
        assert result["reason"] == "reconfigure_successful"
        await hass.async_block_till_done(wait_background_tasks=True)
        assert entry.data == {CONF_HOST: charger.host, CONF_PASSWORD: PASSWORD}
        shown = cast(Step, await entry.start_reconfigure_flow(hass))
    # Another password is still tried, and what to do then is told for a stored one too.
    result = await _send(hass.config_entries.flow, shown,
                         {CONF_HOST: charger.host, CONF_PASSWORD: "another"})
    assert result["errors"] == {"base": "live_cannot_connect"}
    for language in ("en", "da"):
        told = json.loads((TRANSLATIONS / f"{language}.json").read_text())
        stored = told["config"]["step"]["reconfigure"]["data"][REMOVE_PASSWORD]
        for error in ("live_cannot_connect", "live_unexpected"):
            assert f'"{stored}"' in told["config"]["error"][error]


async def test_a_password_that_is_no_longer_taken_is_asked_for_and_given(
    hass: HomeAssistant, charger: SimulatedCharger
) -> None:
    charger.password = PASSWORD
    entry = await _set_up(hass, charger, "the one before")
    assert state(hass, CONNECTION).state == "polling"
    shown = _asking(hass)
    result = await _send(hass.config_entries.flow, shown, {CONF_PASSWORD: "a guess"})
    assert (result["step_id"], result["errors"]) == (
        "reauth_confirm", {CONF_PASSWORD: "wrong_password"})
    assert _suggested(result) == {REMOVE_PASSWORD: False}
    assert result["description_placeholders"]["interval"] == "10"
    result = await _send(hass.config_entries.flow, shown, {CONF_PASSWORD: PASSWORD})
    assert (result["type"], result["reason"]) == (FlowResultType.ABORT, "reauth_successful")
    await hass.async_block_till_done()
    assert entry.data == {CONF_HOST: charger.host, CONF_PASSWORD: PASSWORD}
    await until(lambda: state(hass, CONNECTION).state == "live")
    assert hass.config_entries.flow.async_progress_by_handler(DOMAIN) == []


async def test_a_charger_can_go_on_without_the_password_it_no_longer_takes(
    hass: HomeAssistant, charger: SimulatedCharger
) -> None:
    charger.password = PASSWORD
    entry = await _set_up(hass, charger, "the one before")
    shown = _asking(hass)
    result = await _send(hass.config_entries.flow, shown, {
        CONF_PASSWORD: PASSWORD, REMOVE_PASSWORD: True})
    assert result["errors"] == {CONF_PASSWORD: "password_and_remove"}
    result = await _send(hass.config_entries.flow, shown, {REMOVE_PASSWORD: True})
    assert (result["type"], result["reason"]) == (FlowResultType.ABORT, "reauth_successful")
    await hass.async_block_till_done()
    assert entry.data == {CONF_HOST: charger.host}
    assert state(hass, CONNECTION).state == "polling"
    assert hass.config_entries.flow.async_progress_by_handler(DOMAIN) == []


async def test_the_same_password_that_is_taken_again_is_followed_with(
    hass: HomeAssistant, charger: SimulatedCharger
) -> None:
    """Nothing of the entry changes, so nothing would start it again by itself."""
    charger.password = "another"
    entry = await _set_up(hass, charger, PASSWORD)
    charger.password = PASSWORD
    # A field left empty tries the stored one, which is not sent to the form.
    shown = _asking(hass)
    assert PASSWORD not in str(await _send(hass.config_entries.flow, shown, {
        CONF_PASSWORD: "a guess"}))
    result = await _send(hass.config_entries.flow, shown, {})
    assert result["reason"] == "reauth_successful"
    await hass.async_block_till_done()
    assert entry.data == {CONF_HOST: charger.host, CONF_PASSWORD: PASSWORD}
    await until(lambda: state(hass, CONNECTION).state == "live")


async def test_a_password_for_a_charger_that_asks_for_none_is_not_kept(
    hass: HomeAssistant, charger: SimulatedCharger
) -> None:
    """Any text would seem to be taken."""
    shown = cast(Step, await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}))
    result = await _send(hass.config_entries.flow, shown,
                         {CONF_HOST: charger.host, CONF_PASSWORD: "anything"})
    assert (result["type"], result["errors"]) == (
        FlowResultType.FORM, {CONF_PASSWORD: "no_password_asked"})
    result = await _send(hass.config_entries.flow, shown, {CONF_HOST: charger.host})
    assert result["data"] == {CONF_HOST: charger.host}


async def test_an_unexpected_fault_of_the_live_connection_is_told_and_not_its_text(
    hass: HomeAssistant, charger: SimulatedCharger, monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    charger.password = PASSWORD

    async def faulty(self: LiveClient) -> None:
        raise RuntimeError(f"it says {PASSWORD}")

    shown = cast(Step, await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}))
    with monkeypatch.context() as patched:
        patched.setattr(LiveClient, "start", faulty)
        result = await _send(hass.config_entries.flow, shown,
                             {CONF_HOST: charger.host, CONF_PASSWORD: PASSWORD})
    assert (result["type"], result["errors"]) == (FlowResultType.FORM, {"base": "live_unexpected"})
    assert "RuntimeError" in caplog.text
    assert PASSWORD not in caplog.text
    result = await _send(hass.config_entries.flow, shown,
                         {CONF_HOST: charger.host, CONF_PASSWORD: PASSWORD})
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_the_password_of_a_charger_that_is_not_set_up_is_given(
    hass: HomeAssistant, charger: SimulatedCharger
) -> None:
    charger.password = PASSWORD
    entry = MockConfigEntry(domain=DOMAIN, title=TITLE, unique_id=SERIAL,
                            data={CONF_HOST: charger.host, CONF_PASSWORD: "the one before"})
    entry.add_to_hass(hass)
    shown = cast(Step, await entry.start_reauth_flow(hass))
    charger.takes_connections = False
    result = await _send(hass.config_entries.flow, shown, {CONF_PASSWORD: PASSWORD})
    assert result["errors"] == {"base": "live_cannot_connect"}
    charger.takes_connections = True
    result = await _send(hass.config_entries.flow, shown, {CONF_PASSWORD: PASSWORD})
    assert result["reason"] == "reauth_successful"
    await hass.async_block_till_done()
    assert entry.data == {CONF_HOST: charger.host, CONF_PASSWORD: PASSWORD}
    await until(lambda: state(hass, CONNECTION).state == "live")


async def test_a_discovered_charger_is_added_when_its_owner_agrees(
    hass: HomeAssistant, charger: SimulatedCharger, monkeypatch: pytest.MonkeyPatch
) -> None:
    shown = await _discover(hass, _announced(monkeypatch, charger))
    assert (shown["type"], shown["step_id"]) == (FlowResultType.FORM, "discovery_confirm")
    result = await _send(hass.config_entries.flow, shown, {})
    assert (result["type"], result["title"]) == (FlowResultType.CREATE_ENTRY, TITLE)
    await hass.async_block_till_done()


async def test_a_charger_the_network_gave_an_address_is_offered(
    hass: HomeAssistant, charger: SimulatedCharger
) -> None:
    info = DhcpServiceInfo(ip=charger.host, hostname="go-echarger_123456", macaddress="00005e005301")
    shown = cast(Step, await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=info))
    assert shown["description_placeholders"] == {
        "name": TITLE, "host": charger.host, "interval": "10"}


async def test_a_discovered_charger_that_moved_has_its_entry_moved(
    hass: HomeAssistant, charger: SimulatedCharger, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id=SERIAL, data={CONF_HOST: "192.0.2.1"})
    entry.add_to_hass(hass)
    result = await _discover(hass, _announced(monkeypatch, charger))
    assert result["reason"] == "already_configured"
    assert entry.data == {CONF_HOST: charger.host}


async def test_a_charger_waiting_as_discovered_can_be_added_by_its_address(
    hass: HomeAssistant, charger: SimulatedCharger, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _discover(hass, _announced(monkeypatch, charger))
    assert (await _add(hass, charger.host))["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert not hass.config_entries.flow.async_progress()


async def test_another_charger_waiting_as_discovered_is_refused_as_this_one(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    charger.values["sse"] = "000002"
    await _discover(hass, _announced(monkeypatch, charger))
    shown = cast(Step, await loaded.start_reconfigure_flow(hass))
    assert (await _enter(hass, shown, charger.host))["reason"] == "other_charger"


async def test_two_chargers_that_changed_addresses_are_told_apart(
    hass: HomeAssistant, charger: SimulatedCharger, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The address announced is one that another entry has."""
    this = MockConfigEntry(domain=DOMAIN, unique_id=SERIAL, data={CONF_HOST: "192.0.2.1"})
    other = MockConfigEntry(domain=DOMAIN, unique_id="000002", data={CONF_HOST: charger.host})
    this.add_to_hass(hass)
    other.add_to_hass(hass)
    await _discover(hass, _announced(monkeypatch, charger))
    assert this.data == {CONF_HOST: charger.host}


async def test_a_discovered_device_that_gives_no_values_is_not_offered(
    hass: HomeAssistant, charger: SimulatedCharger, monkeypatch: pytest.MonkeyPatch
) -> None:
    charger.answer = (404, "")
    result = await _discover(hass, _announced(monkeypatch, charger))
    assert (result["type"], result["reason"]) == (FlowResultType.ABORT, "no_values")


# ----------------------------------------------------------------------- settings and the guide


async def _options(hass: HomeAssistant, entry: MockConfigEntry, *steps: str) -> Step:
    """Open the options and choose `steps` one after another."""
    result = cast(Step, await hass.config_entries.options.async_init(entry.entry_id))
    for step in steps:
        result = await _choose(hass, result, step)
    return result


async def _choose(hass: HomeAssistant, at: Step, step: str) -> Step:
    return await _answer(hass, at, {"next_step_id": step})


async def _answer(
    hass: HomeAssistant, at: Step, answer: dict[str, Any]
) -> Step:
    return await _send(hass.config_entries.options, at, answer)


async def test_the_reading_interval_is_set(hass: HomeAssistant, loaded: MockConfigEntry) -> None:
    shown = await _options(hass, loaded, "settings")
    result = await _answer(hass, shown, {CONF_UPDATE_INTERVAL: 30})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert loaded.options == {CONF_UPDATE_INTERVAL: 30}
    assert loaded.runtime_data.update_interval.total_seconds() == 30


async def test_the_servers_are_sent_and_kept_nowhere(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    form = await _options(hass, loaded, "connection")
    end = await _answer(hass, form, {
        "mqtt_server": "mqtt://me:hidden@192.0.2.1:1883", "clear": ["mqtt_topic", "ocpp_server"]})
    assert (end["type"], end["reason"]) == (FlowResultType.ABORT, "connection_set")
    assert charger.was_set == [
        ("mcu", "mqtt://me:hidden@192.0.2.1:1883"), ("mtp", None), ("ocppu", "")]
    assert loaded.options == {}
    assert not any("hidden" in str(shown.as_dict()) for shown in hass.states.async_all())


async def test_an_empty_form_sets_nothing(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    form = await _options(hass, loaded, "connection")
    again = await _answer(hass, form, {})
    assert again["errors"] == {"base": "nothing_to_set"}
    assert charger.was_set == []


async def test_only_who_says_to_be_an_electrician_can_set_what_protects_lives(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    check, voltage = "switch.charger_ground_check", "number.charger_reconnection_highest_voltage"
    assert hass.states.get(check) is None and hass.states.get(voltage) is None
    form = await _options(hass, loaded, "installer")
    again = await _answer(hass, form, {"who": "installer", "confirm": False})
    assert again["errors"] == {"confirm": "not_confirmed"}
    assert hass.states.get(check) is None
    end = await _answer(hass, again, {"who": "installer", "confirm": True})
    assert end["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert state(hass, check).state == "on" and state(hass, voltage).state == "250.7"
    await hass.services.async_call("switch", "turn_off", {"entity_id": check}, blocking=True)
    assert charger.was_set == [("nmo", True)]
    assert state(hass, check).state == "off"

    back = await _options(hass, loaded, "installer")
    await _answer(hass, back, {"who": "consumer", "confirm": False})
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    assert registry.async_get(check) is None and registry.async_get(voltage) is None
    # It can still be seen how it is set.
    assert registry.async_get("binary_sensor.charger_ground_check_off") is not None


async def test_one_choice_leaves_the_others(hass: HomeAssistant, loaded: MockConfigEntry) -> None:
    await _answer(hass, await _options(hass, loaded, "installer"),
                  {"who": "installer", "confirm": True})
    await hass.async_block_till_done()
    await _answer(hass, await _options(hass, loaded, "settings"), {CONF_UPDATE_INTERVAL: 30})
    await hass.async_block_till_done()
    assert loaded.options == {CONF_UPDATE_INTERVAL: 30, "installer": True}


async def test_a_network_is_given_and_forgotten(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    form = await _options(hass, loaded, "network")
    assert "1: Example network" in str(form["data_schema"].schema["place"].config)
    wrong = await _answer(hass, form, {"place": "2", "name": "n" * 300, "password": "hidden"})
    assert wrong["errors"] == {"name": "too_long"}
    end = await _answer(hass, wrong, {"place": "2", "name": "Garage", "password": "hidden"})
    assert (end["type"], end["reason"]) == (FlowResultType.ABORT, "network_set")
    await _answer(hass, await _options(hass, loaded, "network"), {"place": "2"})
    assert charger.was_set == [("wifis", [{}, {"ssid": "Garage", "key": "hidden"}]), ("delw", 1)]
    assert loaded.options == {}
    await charger.stop()
    lost = await _options(hass, loaded, "network")
    assert (lost["type"], lost["reason"]) == (FlowResultType.ABORT, "cannot_connect")


async def test_a_card_is_given_its_number(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    form = await _options(hass, loaded, "card")
    wrong = await _answer(hass, form, {"place": "2", "card_number": "mine"})
    assert wrong["errors"] == {"card_number": "wrong_form"}
    end = await _answer(hass, wrong, {"place": "2", "card_number": "04A1B2C3"})
    assert (end["type"], end["reason"]) == (FlowResultType.ABORT, "card_set")
    assert charger.was_set == [("cards", [{}, {"rfid": "04A1B2C3"}])]


async def test_what_is_both_written_and_emptied_is_not_guessed_at(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    form = await _options(hass, loaded, "connection")
    again = await _answer(hass, form, {"mqtt_topic": "garage/", "clear": ["mqtt_topic"]})
    assert again["errors"] == {"mqtt_topic": "set_and_cleared"}
    assert charger.was_set == []


async def test_a_server_that_goes_wrong_is_told_at_its_field(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("goe_connect._charger.TAKES", 0.0)
    charger.refuses["ocppu"] = "no"
    charger.ignores.add("ocppd")
    form = await _options(hass, loaded, "connection")
    again = await _answer(hass, form, {
        "mqtt_server": "not an address", "ocpp_server": "wss://example.com/x", "ocpp_card": "1"})
    assert again["errors"] == {
        "mqtt_server": "wrong_form", "ocpp_server": "refused", "ocpp_card": "not_taken"}
    await charger.stop()
    lost = await _answer(hass, again, {"ocpp_card": "1"})
    assert lost["errors"] == {"base": "cannot_connect"}


async def test_a_value_the_app_shows_is_written_down(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    shown = await _options(hass, loaded, "map")
    assert shown["description_placeholders"] == {"count": str(len(charger.values)), "new": "-"}
    form = await _choose(hass, shown, "shown")
    saved = await _answer(hass, form, {"what": "Energy", "value": "8.1 kWh"})
    assert saved["step_id"] == "saved"
    assert "`ate` = 8084 (÷ 1000)" in saved["description_placeholders"]["matches"]
    [note] = await async_load_mapping(hass, loaded.entry_id)
    assert (note["kind"], note["what"], note["value"]) == ("shown", "Energy", "8.1 kWh")
    assert note["values"].keys() == charger.values.keys()
    assert SERIAL not in str(note)
    end = await _choose(hass, saved, "finish")
    assert (end["type"], end["reason"]) == (FlowResultType.ABORT, "mapping_saved")
    assert loaded.options == {}


async def test_a_test_shows_what_a_change_in_the_app_did(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    menu = await _options(hass, loaded, "map")
    charger.values["rbt"] = 6900752833
    form = await _choose(hass, menu, "test")
    wait = await _answer(hass, form, {"what": "Current 16 to 10 A"})
    assert wait["step_id"] == "change"
    charger.values |= {"rbt": 6900762833, "amp": 10}
    changed = await _answer(hass, wait, {})
    assert changed["description_placeholders"] == {
        "what": "Current 16 to 10 A", "changes": "- `amp`: 16 → 10"}
    saved = await _answer(hass, changed, {"comment": "worked"})
    assert saved["step_id"] == "saved"
    [note] = await async_load_mapping(hass, loaded.entry_id)
    assert note["changes"] == [{"path": "amp", "before": 16, "after": 10}]
    assert (note["kind"], note["comment"]) == ("test", "worked")


async def test_nothing_private_that_is_written_is_kept(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    charger.values["wifis"] = [{"ssid": "HomeNet", "key": "pass-word"}]
    form = await _options(hass, loaded, "map", "shown")
    saved = await _answer(hass, form, {"what": "WiFi homenet", "value": SERIAL})
    assert "homenet" not in str(saved["description_placeholders"]).casefold()
    form = await _choose(hass, saved, "test")
    wait = await _answer(hass, form, {"what": "Join HomeNet"})
    await _answer(hass, await _answer(hass, wait, {}), {"comment": "with pass-word"})
    text = str(await async_load_mapping(hass, loaded.entry_id)).casefold()
    for private in ("homenet", "pass-word", SERIAL):
        assert private not in text, private


async def test_a_test_that_changed_nothing_is_kept_too(
    hass: HomeAssistant, loaded: MockConfigEntry
) -> None:
    form = await _options(hass, loaded, "map", "test")
    changed = await _answer(hass, await _answer(hass, form, {"what": "Light"}), {})
    assert changed["description_placeholders"] == {"what": "Light", "changes": "-"}
    await _answer(hass, changed, {})
    [note] = await async_load_mapping(hass, loaded.entry_id)
    assert (note["changes"], note["comment"]) == ([], "")


async def test_a_long_list_is_cut(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    form = await _options(hass, loaded, "map", "test")
    wait = await _answer(hass, form, {"what": "Everything"})
    charger.values["zzz"] = list(range(40))
    changed = await _answer(hass, wait, {})
    lines = changed["description_placeholders"]["changes"].splitlines()
    assert (len(lines), lines[-1]) == (26, "- … (+15)")


async def test_the_guide_says_when_the_charger_does_not_answer(
    hass: HomeAssistant, loaded: MockConfigEntry, charger: SimulatedCharger
) -> None:
    menu = await _options(hass, loaded, "map")
    shown = await _choose(hass, menu, "shown")
    charger.answer = (503, "")
    shown = await _answer(hass, shown, {"what": "a", "value": "1"})
    assert (shown["step_id"], shown["errors"]) == ("shown", {"base": "cannot_connect"})
    form = await _options(hass, loaded)
    assert (await _choose(hass, form, "map"))["reason"] == "cannot_connect"
    charger.answer = None
    form = await _options(hass, loaded, "map", "test")
    charger.answer = (503, "")
    form = await _answer(hass, form, {"what": "a"})
    assert (form["step_id"], form["errors"]) == ("test", {"base": "cannot_connect"})
    charger.answer = None
    wait = await _answer(hass, form, {"what": "a"})
    charger.answer = (503, "")
    wait = await _answer(hass, wait, {})
    assert (wait["step_id"], wait["errors"]) == ("change", {"base": "cannot_connect"})
    assert await async_load_mapping(hass, loaded.entry_id) == []


async def test_only_the_latest_notes_are_kept_and_they_go_with_the_entry(
    hass: HomeAssistant, loaded: MockConfigEntry
) -> None:
    for number in range(NOTES_KEPT + 1):
        await async_add_note(hass, loaded.entry_id, {"number": number})
    notes = await async_load_mapping(hass, loaded.entry_id)
    assert (len(notes), notes[0]["number"]) == (NOTES_KEPT, 1)
    await hass.config_entries.async_remove(loaded.entry_id)
    assert await async_load_mapping(hass, loaded.entry_id) == []


@pytest.fixture
def setups(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The address of each time a charger is set up."""
    made: list[str] = []

    def counted(hass: HomeAssistant, entry: MockConfigEntry) -> GoeCoordinator:
        made.append(entry.data[CONF_HOST])
        return GoeCoordinator(hass, entry)

    monkeypatch.setattr("custom_components.goe_connect.GoeCoordinator", counted)
    return made


@pytest.fixture
async def written_otherwise(
    hass: HomeAssistant, charger: SimulatedCharger, setups: list[str]
) -> MockConfigEntry:
    """A charger that runs, with its address written in another way than the flows write it."""
    entry = MockConfigEntry(domain=DOMAIN, title="Charger", unique_id=SERIAL,
                            data={CONF_HOST: f"{charger.host}/"})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_the_address_of_a_charger_that_runs_is_changed_with_one_reload(
    hass: HomeAssistant, written_otherwise: MockConfigEntry, charger: SimulatedCharger,
    setups: list[str],
) -> None:
    shown = cast(Step, await written_otherwise.start_reconfigure_flow(hass))
    result = await _send(hass.config_entries.flow, shown, {CONF_HOST: charger.host})
    await hass.async_block_till_done()
    assert result["reason"] == "reconfigure_successful"
    assert setups == [f"{charger.host}/", charger.host]


async def test_a_charger_that_runs_and_is_found_elsewhere_is_moved_with_one_reload(
    hass: HomeAssistant, written_otherwise: MockConfigEntry, charger: SimulatedCharger,
    setups: list[str],
) -> None:
    info = DhcpServiceInfo(ip=charger.host, hostname="go-echarger_123456", macaddress="00005e005301")
    result = cast(Step, await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=info))
    await hass.async_block_till_done()
    assert result["reason"] == "already_configured"
    assert setups == [f"{charger.host}/", charger.host]
