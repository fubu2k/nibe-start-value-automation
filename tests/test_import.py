"""The import from an old automation."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from homeassistant.components.automation import DOMAIN as AUTOMATION_DOMAIN
from homeassistant.core import HomeAssistant

from custom_components.nibe_gm.migration import async_import_settings

from .conftest import START


def automations(hass: HomeAssistant, *items: Any) -> None:
    """Pretend these automations exist."""
    hass.data[AUTOMATION_DOMAIN] = SimpleNamespace(entities=list(items))


def test_import_from_a_blueprint_with_default_values(hass: HomeAssistant) -> None:
    """Only the entities and the counter were saved. The counter is taken over."""
    hass.states.async_set("counter.writes", "57")
    inputs = {"start_entity": START, "write_counter": "counter.writes"}
    automations(
        hass,
        SimpleNamespace(
            entity_id="automation.old",
            raw_blueprint_inputs={"use_blueprint": {"input": inputs}},
            raw_config={},
        ),
    )
    imported = async_import_settings(hass, START)
    assert imported is not None
    assert imported.writes == 57


def test_import_only_from_the_automation_that_writes(hass: HomeAssistant) -> None:
    """Neither a message about the start value nor a second heat pump counts."""
    message = {
        "triggers": [{"trigger": "state", "entity_id": START}],
        "actions": [{"wait_template": "{{ true }}", "timeout": "00:10:00"}],
    }
    other = {
        "actions": [
            {"action": "number.set_value", "target": {"entity_id": f"{START}_2"}},
            {"wait_template": "{{ true }}", "timeout": "00:10:00"},
        ]
    }
    automations(
        hass,
        SimpleNamespace(entity_id="automation.message", raw_config=message),
        SimpleNamespace(entity_id="automation.other", raw_config=other),
    )
    assert async_import_settings(hass, START) is None
