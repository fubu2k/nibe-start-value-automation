"""Settings taken over from the old automation, times and lock in the dashboard."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from homeassistant.components.automation import DOMAIN as AUTOMATION_DOMAIN
from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.setup import async_setup_component

from custom_components.nibe_gm.const import (
    DEFAULT_OPTIONS,
    DOMAIN,
    REQUIRED_ENTITIES,
)
from custom_components.nibe_gm.logic import Settings
from custom_components.nibe_gm.migration import (
    _clean,
    _from_inline,
    async_import_settings,
)

from .conftest import ENTITIES, START, HeatPump

# Shortened copy of the hand-written automation the blueprint came from
OLD_AUTOMATION: dict[str, Any] = {
    "id": "1700000000000",
    "alias": "Nibe – GM-Startwert Verdichter nach Außentemperatur",
    "triggers": [
        {"trigger": "time", "at": "00:00:00"},
        {"trigger": "time", "at": "01:00:00"},
        {"trigger": "time", "at": "12:00:00"},
        {"trigger": "time", "at": "13:00:00"},
    ],
    "conditions": [
        {
            "condition": "template",
            "value_template": "{% set avg = 1 %}{{ (temp - avg) | abs < 6 }}",
        },
        {
            "condition": "template",
            "value_template": "{{ not laeuft or (ist - soll) | abs <= 5 }}",
        },
        {
            "condition": "template",
            "value_template": "{{ letzte is none or now() - letzte "
            "> timedelta(hours=11) }}",
        },
    ],
    "actions": [
        {
            "action": "number.set_value",
            "data": {"value": "{{ ziel }}"},
            "target": {"entity_id": START},
        },
        {
            "action": "counter.increment",
            "target": {"entity_id": "counter.nibe_gm_schreibzugriffe_eeprom"},
        },
        {"wait_template": "{{ true }}", "timeout": "00:05:00"},
    ],
    "variables": {"stufen": [-300, -220, -150], "schwellen": [5, 2], "hyst": 0.75},
}
TAKEN_OVER = {
    "stage_warm": -300,
    "stage_mild": -220,
    "stage_cold": -150,
    "t_high": 5,
    "t_low": 2,
    "hysteresis": 0.75,
    "lock_hours": 11,
    "max_deviation": 6,
    "supply_tolerance": 5,
    "confirm_minutes": 5,
}


def test_read_inline_automation() -> None:
    """All values of the old automation are found."""
    assert _clean(_from_inline(OLD_AUTOMATION)) == TAKEN_OVER


def test_defaults_match_old_automation() -> None:
    """Without anything to take over the same values apply."""
    kept = {key: value for key, value in TAKEN_OVER.items() if key != "lock_hours"}
    assert {key: DEFAULT_OPTIONS[key] for key in kept} == kept
    assert DEFAULT_OPTIONS["max_errors"] == 2


def test_unusable_values_are_dropped() -> None:
    """Values out of range or that do not fit together fall back to defaults."""
    assert _clean({"lock_hours": 99, "t_low": 9, "t_high": 5}) == {}
    assert _clean({"stage_warm": -100, "stage_mild": -220, "stage_cold": -150}) == {}


# The time triggers of the automation stay planned until the end of the test.
@pytest.mark.parametrize("expected_lingering_timers", [True])
async def test_setup_takes_over_old_automation(hass: HomeAssistant) -> None:
    """The setup suggests the values of the running automation."""
    HeatPump(hass)
    hass.states.async_set("counter.nibe_gm_schreibzugriffe_eeprom", "23")
    assert await async_setup_component(
        hass, "automation", {"automation": [OLD_AUTOMATION]}
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    required = {key: ENTITIES[key] for key in REQUIRED_ENTITIES}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], required)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "stages"
    assert result["description_placeholders"]["imported"] == (
        "`automation.nibe_gm_startwert_verdichter_nach_aussentemperatur`"
    )
    suggested = {
        str(key): key.description["suggested_value"]
        for key in result["data_schema"].schema
    }
    assert suggested["t_low"] == 2
    assert suggested["initial_writes"] == 23
    stages = {key: suggested[key] for key in list(TAKEN_OVER)[:6]}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**stages, "initial_writes": 23}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["options"] == {**DEFAULT_OPTIONS, **TAKEN_OVER}
    # The old lock of 11 hours was meant for two fixed checks a day.
    assert Settings.from_options(result["options"]).lock == timedelta(hours=12)
    assert result["data"]["initial_writes"] == 23


@pytest.mark.parametrize("counter", ["inf", "nan", "1e30", "-1", "text"])
async def test_broken_write_counter(
    hass: HomeAssistant, pump: HeatPump, counter: str
) -> None:
    """The settings are taken over, only the counter is left out."""
    hass.states.async_set("counter.writes", counter)
    old = SimpleNamespace(
        entity_id="automation.old",
        raw_config=None,
        raw_blueprint_inputs={
            "use_blueprint": {
                "input": {
                    "start_value": START,
                    "write_counter": "counter.writes",
                    "lock_hours": 12,
                }
            }
        },
    )
    hass.data[AUTOMATION_DOMAIN] = SimpleNamespace(entities=[old])
    imported = async_import_settings(hass, START)
    assert imported is not None
    assert imported.options["lock_hours"] == 12
    assert imported.writes is None
