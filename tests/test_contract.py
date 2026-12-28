"""The integration against what it is built on: its library, the Home Assistant it is tested
with, its translations, icons and manifest, and what the repository may hold."""

from __future__ import annotations

import hashlib
import importlib.metadata
import ipaddress
import json
import re
import subprocess
from collections.abc import Iterator, Mapping, Sequence
from enum import Enum
from fnmatch import fnmatch
from pathlib import Path
from typing import Any, cast

import goe_connect
import pytest
import yaml
from goe_connect import (
    CHOICES,
    DETAILS,
    PRIVATE_TEXTS,
    ChargerError,
    ChargingStatus,
    Reason,
)
from homeassistant.const import __version__ as HA_VERSION
from homeassistant.helpers.entity import EntityDescription
from packaging.version import Version

from custom_components.goe_connect import PLATFORMS
from custom_components.goe_connect.binary_sensor import BINARY_SENSORS
from custom_components.goe_connect.button import BUTTON_DESCRIPTIONS
from custom_components.goe_connect.number import NUMBER_DESCRIPTIONS
from custom_components.goe_connect.select import SELECT_DESCRIPTIONS
from custom_components.goe_connect.sensor import SENSORS
from custom_components.goe_connect.switch import SWITCH_DESCRIPTIONS
from custom_components.goe_connect.text import TEXT_DESCRIPTIONS
from custom_components.goe_connect.time import TIME_DESCRIPTIONS
from custom_components.goe_connect.update import FIRMWARE

INTEGRATION = Path(__file__).parents[1] / "custom_components" / "goe_connect"
REPOSITORY = INTEGRATION.parents[1]


def _json(path: Path) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return loaded


def _translations(language: str) -> dict[str, Any]:
    return _json(INTEGRATION / "translations" / f"{language}.json")


def _paths(tree: Mapping[str, Any], prefix: str = "") -> Iterator[str]:
    """Every leaf of a JSON tree, as its dotted path."""
    for key, value in tree.items():
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            yield from _paths(cast(dict[str, Any], value), path)
        else:
            yield path


def test_danish_translates_exactly_what_english_does() -> None:
    assert set(_paths(_translations("da"))) == set(_paths(_translations("en")))


def test_the_placeholders_of_each_text_are_the_same_in_danish() -> None:
    english, danish = _translations("en"), _translations("da")
    for path in _paths(english):
        texts: list[str] = []
        for tree in (english, danish):
            node: Any = tree
            for key in path.split("."):
                node = node[key]
            texts.append(str(node))
        assert set(re.findall(r"\{\w+\}", texts[0])) == set(re.findall(r"\{\w+\}", texts[1])), path


def test_every_icon_belongs_to_a_translated_entity() -> None:
    icons = _json(INTEGRATION / "icons.json")
    names = _translations("en")
    for platform, entities in icons["entity"].items():
        for key in entities:
            assert key in names["entity"][platform], f"{platform}.{key}"
    assert set(icons) == {"entity", "services"}


def _manifest() -> dict[str, Any]:
    return _json(INTEGRATION / "manifest.json")


def _from_a_branch(distribution: str) -> bool:
    """Whether `distribution` was installed from a URL, as a library's branch is, rather than
    from an index, as a release is (PEP 610)."""
    return importlib.metadata.distribution(distribution).read_text("direct_url.json") is not None


def test_the_manifest_pins_the_library_version_the_tests_run() -> None:
    installed = importlib.metadata.version("goe_connect")
    if _from_a_branch("goe_connect") or Version(installed).local is not None:
        pytest.skip(f"goe_connect {installed} is built from a branch, so no release pins it yet")
    assert _manifest()["requirements"] == [f"goe_connect=={installed}"]


def test_the_tests_pin_the_library_the_manifest_requires() -> None:
    pins = [line for line in (REPOSITORY / "requirements-test.txt").read_text(
        encoding="utf-8").splitlines() if line.startswith("goe_connect==")]
    assert pins == _manifest()["requirements"]


def test_hacs_requires_no_newer_home_assistant_than_the_tests_run() -> None:
    assert Version(_json(REPOSITORY / "hacs.json")["homeassistant"]) <= Version(HA_VERSION)


def test_the_library_is_imported_from_its_package_not_from_the_integration() -> None:
    import goe_connect

    assert INTEGRATION not in Path(goe_connect.__file__).parents


def test_the_domain_is_the_folder_the_zip_and_the_librarys_name() -> None:
    """Home Assistant finds an integration by its folder, and HACS unpacks the zip into it."""
    from custom_components.goe_connect.const import DOMAIN

    assert _manifest()["domain"] == DOMAIN == INTEGRATION.name == "goe_connect"
    assert _json(REPOSITORY / "hacs.json")["filename"] == f"{DOMAIN}.zip"


def test_a_charger_is_discovered_by_what_it_announces_and_by_its_host_name() -> None:
    """Home Assistant compares both in lower case. The names are those a V4 and a V5 gave."""
    manifest = _manifest()
    [announced], [named] = manifest["zeroconf"], manifest["dhcp"]
    assert announced["type"] == "_http._tcp.local."
    assert fnmatch("go-e", announced["properties"]["manufacturer"])
    assert not fnmatch("another maker", announced["properties"]["manufacturer"])
    assert fnmatch("go-echarger_123456", named["hostname"])


GO_E_ICONS = {
    "icon.png": "04f4a45f71f6e75b4e4fdda842601ddabc276ffa213fd0900902591cebd1183f",
    "icon@2x.png": "cc727585a9307fbfefc5662bb08f595c41f2a2657abeb402c1c67e044cec7926",
}
"""go-e's icon, as Home Assistant's brands repository has it for the other integrations of its
chargers (custom_integrations/goecharger): a brand icon shows the brand or the product."""


@pytest.mark.parametrize(("name", "digest"), GO_E_ICONS.items())
def test_the_brand_icon_is_go_es(name: str, digest: str) -> None:
    assert hashlib.sha256((INTEGRATION / "brand" / name).read_bytes()).hexdigest() == digest


@pytest.mark.parametrize(("platform", "key", "kind"), [
    ("sensor", "status", ChargingStatus), ("sensor", "reason", Reason),
    ("sensor", "error", ChargerError)])
def test_every_state_the_library_knows_is_named(
    platform: str, key: str, kind: type[Enum]
) -> None:
    named = _translations("en")["entity"][platform][key]["state"]
    assert set(named) == {member.name.lower() for member in kind}


def test_every_choice_is_named() -> None:
    names = _translations("en")["entity"]
    for setting in CHOICES:
        assert set(names["select"][setting.name]["state"]) == set(setting.choices), setting.name
    for detail in DETAILS:
        if detail.choices:
            assert set(names["sensor"][detail.name]["state"]) == {
                name for name, _ in detail.choices}, detail.name


DESCRIBED: Mapping[str, Sequence[EntityDescription]] = {
    "binary_sensor": BINARY_SENSORS,
    "button": BUTTON_DESCRIPTIONS,
    "number": NUMBER_DESCRIPTIONS,
    "select": SELECT_DESCRIPTIONS,
    "sensor": SENSORS,
    "switch": SWITCH_DESCRIPTIONS,
    "text": TEXT_DESCRIPTIONS,
    "time": TIME_DESCRIPTIONS,
    "update": [FIRMWARE],
}


def test_every_entity_is_named_and_has_an_icon() -> None:
    names, icons = _translations("en")["entity"], _json(INTEGRATION / "icons.json")["entity"]
    assert set(names) == set(DESCRIBED) == {str(platform) for platform in PLATFORMS}
    for platform, described in DESCRIBED.items():
        keys = {each.translation_key for each in described if each.translation_key is not None}
        assert keys == set(names[platform]), platform
        lacking = {key for key in keys - set(icons[platform]) if not any(
            each.device_class for each in described if each.translation_key == key)}
        assert lacking == set(), platform


def test_the_placeholders_of_an_entitys_name_are_given() -> None:
    names = _translations("en")["entity"]
    for platform, described in DESCRIBED.items():
        for each in described:
            if each.translation_key is not None:
                wanted = set(re.findall(r"\{(\w+)\}", names[platform][each.translation_key]["name"]))
                assert wanted == set(each.translation_placeholders or {}), each.key


def test_every_reason_a_value_is_refused_for_is_explained() -> None:
    source = (Path(goe_connect.__file__).parent / "_settings.py").read_text(encoding="utf-8")
    reasons = set(re.findall(r'NotPossibleError\(\s*self\.name, "(\w+)"', source)) | {"too_long"}
    english = _translations("en")
    assert {"out_of_range", "not_whole", "wrong_form", "not_there"} < reasons
    assert reasons < set(english["exceptions"])
    assert {"wrong_form", "too_long", "refused", "not_taken"} < set(english["options"]["error"])


def test_every_connection_and_field_of_an_action_is_named() -> None:
    english = _translations("en")
    fields = set(english["options"]["step"]["connection"]["data"])
    assert fields == {setting.name for setting in PRIVATE_TEXTS} | {"clear"}
    assert set(english["selector"]["connection"]["options"]) == fields - {"clear"}
    actions = yaml.safe_load((INTEGRATION / "services.yaml").read_text(encoding="utf-8"))
    assert {name: set(action["fields"]) for name, action in actions.items()} == {
        name: set(action["fields"]) for name, action in english["services"].items()}


QUALITY_SCALE_RULES = frozenset({
    # Bronze
    "action-setup", "appropriate-polling", "brands", "common-modules",
    "config-flow-test-coverage", "config-flow", "dependency-transparency", "docs-actions",
    "docs-conditions", "docs-high-level-description", "docs-installation-instructions",
    "docs-removal-instructions", "docs-triggers", "entity-event-setup", "entity-unique-id",
    "has-entity-name", "runtime-data", "test-before-configure", "test-before-setup",
    "unique-config-entry",
    # Silver
    "action-exceptions", "config-entry-unloading", "docs-configuration-parameters",
    "docs-installation-parameters", "entity-unavailable", "integration-owner",
    "log-when-unavailable", "parallel-updates", "reauthentication-flow", "test-coverage",
    # Gold
    "devices", "diagnostics", "discovery-update-info", "discovery", "docs-data-update",
    "docs-examples", "docs-known-limitations", "docs-supported-devices",
    "docs-supported-functions", "docs-troubleshooting", "docs-use-cases", "dynamic-devices",
    "entity-category", "entity-device-class", "entity-disabled-by-default",
    "entity-translations", "exception-translations", "icon-translations",
    "reconfiguration-flow", "repair-issues", "stale-devices",
    # Platinum
    "async-dependency", "inject-websession", "strict-typing",
})
"""The rules of Home Assistant's Integration Quality Scale, as its developer documentation lists
them. hassfest does not check this file for a custom integration, so this test does."""


def test_the_quality_scale_states_every_rule_and_explains_every_exemption() -> None:
    text = (INTEGRATION / "quality_scale.yaml").read_text(encoding="utf-8")
    rules = cast(dict[str, Any], yaml.safe_load(text)["rules"])
    assert set(rules) == QUALITY_SCALE_RULES
    for rule, state in rules.items():
        if state == "done":
            continue
        assert isinstance(state, dict), rule
        entry = cast(dict[str, Any], state)
        assert entry["status"] in ("done", "exempt", "todo"), rule
        if entry["status"] != "done":
            assert entry.get("comment"), f"{rule} is {entry['status']} without a reason"


ALLOWED_NETWORKS = [ipaddress.ip_network(net) for net in (
    "127.0.0.0/8", "0.0.0.0/32", "192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24")]
"""Loopback, and the ranges RFC 5737 sets aside for documentation."""

ALLOWED_EMAILS = {"41898282+github-actions[bot]@users.noreply.github.com"}


def _tracked() -> list[tuple[str, str]]:
    listed = subprocess.run(["git", "ls-files", "-z"], cwd=REPOSITORY, capture_output=True,
                            check=True).stdout.decode().split("\0")
    found: list[tuple[str, str]] = []
    for name in filter(None, listed):
        try:
            found.append((name, (REPOSITORY / name).read_text(encoding="utf-8")))
        except (UnicodeDecodeError, FileNotFoundError):
            continue
    return found


def test_no_real_ip_address_or_email_address_is_tracked() -> None:
    found: list[str] = []
    for name, text in _tracked():
        for match in re.finditer(r"(?<![\w.])(\d{1,3}(?:\.\d{1,3}){3})(?![\w.])", text):
            try:
                address = ipaddress.ip_address(match.group(1))
            except ValueError:
                continue
            if not any(address in network for network in ALLOWED_NETWORKS):
                found.append(f"{name}: {address}")
        found += [f"{name}: {email}" for email in
                  set(re.findall(r"[\w.+-]+@[A-Za-z][\w-]*(?:\.[\w-]+)*\.[A-Za-z]{2,}\b", text)) - ALLOWED_EMAILS]
    assert found == []
