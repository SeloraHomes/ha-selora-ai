"""Recipes that let the installer pick which phones get notifications.

A ``kind: notify`` / ``integration: mobile_app`` role lists the home's
Companion app phones in the wizard; ``mobile_app_notify_actions`` maps each
picked phone to its own ``notify.mobile_app_<device>`` action, the only one
that takes ``data`` (tag, ``clear_notification``, tap URL). An empty pick
is valid, and the template sends through ``notify.notify`` instead.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
import yaml

from custom_components.selora_ai.recipes.const import RECIPE_BUNDLE_DIR
from custom_components.selora_ai.recipes.loader import load_manifest
from custom_components.selora_ai.recipes.packager import package_path
from custom_components.selora_ai.recipes.pipeline import async_install
from custom_components.selora_ai.recipes.resolver import resolve
from custom_components.selora_ai.recipes.resolvers import (
    RESOLVERS,
    ResolverContext,
    ResolverError,
    _resolve_mobile_app_notify_actions,
)

_SLUG = "phone-alert"

# The contract the catalog's recipes are written against.
_MANIFEST = """\
slug: phone-alert
version: 1.0.0
title: Phone alert
roles:
  - id: phones
    title: Phones to notify
    kind: notify
    integration: mobile_app
    min_count: 0
    selection: required
inputs:
  - id: phone_notify_actions
    type: mapping
    resolver: mobile_app_notify_actions
    default: {}
package_files:
  - package/alert.yaml.j2
"""

_TEMPLATE = """\
automation:
  - id: selora_recipe_phone_alert
    alias: "Phone alert"
    mode: parallel
    max: 500
    trigger:
      - platform: event
        event_type: phone_alert_test
    action:
{% for phone in (roles.phones or ['']) %}
      - service: {{ inputs.phone_notify_actions[phone] if phone else 'notify.notify' }}
        continue_on_error: true
        data:
          title: "Alert"
          message: "Something happened"
          data:
            tag: "phone-alert"
{% endfor %}
"""


async def _noop(call: ServiceCall) -> None:
    """Stand-in for a notify action."""


def _add_phone(
    hass: HomeAssistant, name: str, *, push: bool = True, action: bool = True
) -> str | None:
    """Register a Companion app phone the way mobile_app leaves it: a config
    entry, its registration in ``hass.data``, and when push is on a notify
    entity and (once the legacy notify platform has loaded) a
    ``notify.mobile_app_<name>`` action. Returns the notify entity id, or
    ``None`` for a phone without push, which core gives no notify entity.
    """
    slug = name.lower().replace(" ", "_")
    webhook_id = f"webhook_{slug}"
    app_data = {"push_token": "token", "push_url": "https://push.example/"} if push else {}
    entry = MockConfigEntry(
        domain="mobile_app",
        title=name,
        data={"webhook_id": webhook_id, "device_name": name, "app_data": app_data},
    )
    entry.add_to_hass(hass)
    hass.config.components.add("mobile_app")
    data = hass.data.setdefault(
        "mobile_app",
        {"config_entries": {}, "notify": SimpleNamespace(registered_targets={})},
    )
    data["config_entries"][webhook_id] = entry
    if not push:
        return None
    registry_entry = er.async_get(hass).async_get_or_create(
        "notify", "mobile_app", f"device_{slug}", config_entry=entry, suggested_object_id=slug
    )
    hass.states.async_set(registry_entry.entity_id, "unknown")
    if action:
        service = f"mobile_app_{slug}"
        data["notify"].registered_targets[service] = webhook_id
        hass.services.async_register("notify", service, _noop)
    return registry_entry.entity_id


def _ctx(*entity_ids: str | None) -> ResolverContext:
    return ResolverContext(bindings={"phones": tuple(e for e in entity_ids if e)})


# ── Resolver ────────────────────────────────────────────────────────


def test_registered_by_name() -> None:
    assert RESOLVERS["mobile_app_notify_actions"] is _resolve_mobile_app_notify_actions


async def test_no_phone(hass: HomeAssistant) -> None:
    assert await _resolve_mobile_app_notify_actions(hass, _ctx()) == {}


async def test_one_phone(hass: HomeAssistant) -> None:
    pixel = _add_phone(hass, "Pixel 7")
    assert await _resolve_mobile_app_notify_actions(hass, _ctx(pixel)) == {
        pixel: "notify.mobile_app_pixel_7"
    }


async def test_two_phones_keep_the_picks_only(hass: HomeAssistant) -> None:
    pixel = _add_phone(hass, "Pixel 7")
    iphone = _add_phone(hass, "Owner iPhone")
    _add_phone(hass, "Installer Phone")
    actions = await _resolve_mobile_app_notify_actions(hass, _ctx(iphone, pixel))
    # In the order the role bound them; the phone left out stays out.
    assert list(actions.items()) == [
        (iphone, "notify.mobile_app_owner_iphone"),
        (pixel, "notify.mobile_app_pixel_7"),
    ]


async def test_renamed_phone_keeps_its_action(hass: HomeAssistant) -> None:
    # Neither the entity id nor the name says what the action is called.
    pixel = _add_phone(hass, "Pixel 7")
    renamed = er.async_get(hass).async_update_entity(
        pixel, new_entity_id="notify.kitchen_tablet", name="Kitchen tablet"
    )
    hass.states.async_set(renamed.entity_id, "unknown")
    assert await _resolve_mobile_app_notify_actions(hass, _ctx(renamed.entity_id)) == {
        "notify.kitchen_tablet": "notify.mobile_app_pixel_7"
    }


async def test_missing_legacy_action_stops_the_install(hass: HomeAssistant) -> None:
    # Two phones registered under one name share one action; the second
    # isn't its target and would otherwise be left silent.
    pixel = _add_phone(hass, "Pixel 7")
    twin = _add_phone(hass, "Pixel Twin", action=False)
    with pytest.raises(ResolverError, match="Pixel Twin has no notification action"):
        await _resolve_mobile_app_notify_actions(hass, _ctx(pixel, twin))


async def test_picked_phone_that_turned_push_off_stops_the_install(
    hass: HomeAssistant,
) -> None:
    # Its entity outlives the registration that had push on.
    pixel = _add_phone(hass, "Pixel 7")
    hass.data["mobile_app"]["config_entries"]["webhook_pixel_7"].data["app_data"].clear()
    with pytest.raises(ResolverError, match="Pixel 7 has no notification action"):
        await _resolve_mobile_app_notify_actions(hass, _ctx(pixel))


async def test_other_roles_entities_are_ignored(hass: HomeAssistant) -> None:
    pixel = _add_phone(hass, "Pixel 7")
    hass.states.async_set("light.kitchen", "on")
    ctx = ResolverContext(bindings={"lights": ("light.kitchen",), "phones": (pixel,)})
    assert await _resolve_mobile_app_notify_actions(hass, ctx) == {
        pixel: "notify.mobile_app_pixel_7"
    }


# ── Role ────────────────────────────────────────────────────────────


def _write_bundle(root: Path) -> Path:
    bundle = root / RECIPE_BUNDLE_DIR / _SLUG
    (bundle / "package").mkdir(parents=True)
    (bundle / "manifest.yaml").write_text(_MANIFEST)
    (bundle / "package" / "alert.yaml.j2").write_text(_TEMPLATE)
    return bundle


async def test_role_offers_only_companion_app_phones_with_push(
    hass: HomeAssistant, tmp_path: Path
) -> None:
    manifest = load_manifest(_write_bundle(tmp_path))
    pixel = _add_phone(hass, "Pixel 7")
    iphone = _add_phone(hass, "Owner iPhone")
    _add_phone(hass, "Old Tablet", push=False)
    # A notify entity another integration provides isn't a phone.
    hass.states.async_set("notify.telegram", "unknown")
    report = resolve(manifest, hass)
    assert report.candidates["phones"] == sorted([iphone, pixel])
    # Picking none is a valid answer: the recipe notifies every phone.
    assert report.ok
    assert report.bindings["phones"] == []


# ── Install ─────────────────────────────────────────────────────────


@pytest.fixture
def phone_bundle(hass: HomeAssistant, tmp_path: Path) -> Path:
    hass.config.config_dir = str(tmp_path)
    hass.services.async_register("notify", "notify", _noop)
    return _write_bundle(tmp_path)


async def _installed_services(
    hass: HomeAssistant, selections: dict[str, list[str]] | None = None
) -> list[str]:
    result = await async_install(hass, slug=_SLUG, inputs={}, selections=selections)
    assert result.ok, result.punch_list
    package = yaml.safe_load(package_path(hass, _SLUG).read_text(encoding="utf-8"))
    return [step["service"] for step in package["automation"][0]["action"]]


async def test_install_notifies_the_picked_phones(hass: HomeAssistant, phone_bundle: Path) -> None:
    pixel = _add_phone(hass, "Pixel 7")
    iphone = _add_phone(hass, "Owner iPhone")
    _add_phone(hass, "Installer Phone")
    assert await _installed_services(hass, {"phones": [iphone, pixel]}) == [
        "notify.mobile_app_owner_iphone",
        "notify.mobile_app_pixel_7",
    ]


async def test_install_with_no_phone_picked_falls_back(
    hass: HomeAssistant, phone_bundle: Path
) -> None:
    _add_phone(hass, "Pixel 7")
    assert await _installed_services(hass, {"phones": []}) == ["notify.notify"]


async def test_install_in_a_home_without_a_phone_falls_back(
    hass: HomeAssistant, phone_bundle: Path
) -> None:
    assert await _installed_services(hass) == ["notify.notify"]


async def test_install_halts_on_a_phone_without_an_action(
    hass: HomeAssistant, phone_bundle: Path
) -> None:
    twin = _add_phone(hass, "Pixel Twin", action=False)
    result = await async_install(hass, slug=_SLUG, inputs={}, selections={"phones": [twin]})
    assert not result.ok
    assert any("Pixel Twin" in item.message for item in result.punch_list)
    assert not package_path(hass, _SLUG).exists()
