"""Settings taken over from the old automation, times and lock in the dashboard."""

from __future__ import annotations

from datetime import time, timedelta
from types import SimpleNamespace
from typing import Any

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from homeassistant.components.automation import DOMAIN as AUTOMATION_DOMAIN
from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.setup import async_setup_component

from custom_components.nibe_gm.const import DEFAULT_OPTIONS, DOMAIN
from custom_components.nibe_gm.migration import (
    _clean,
    _from_inline,
    async_import_settings,
)

from .conftest import ENTITIES, START, HeatPump
from .test_control import entity_id, setup, switch
from .test_number import move

# Shortened copy of the hand-written automation the blueprint came from
OLD_AUTOMATION: dict[str, Any] = {
    "id": "1794674694918",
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
    "time_1": "00:00:00",
    "time_1_retry": "01:00:00",
    "time_2": "12:00:00",
    "time_2_retry": "13:00:00",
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
    assert {key: DEFAULT_OPTIONS[key] for key in TAKEN_OVER} == TAKEN_OVER
    assert DEFAULT_OPTIONS["max_errors"] == 2


def test_unusable_values_are_dropped() -> None:
    """Values out of range or that do not fit together fall back to defaults."""
    assert _clean({"lock_hours": 99, "time_1": "25:00", "t_low": 9, "t_high": 5}) == {}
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
    required = {key: ENTITIES[key] for key in list(ENTITIES)[:10]}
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
    assert result["data"]["initial_writes"] == 23


async def test_change_times_and_lock(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Times and lock change in the dashboard, the checks follow at once."""
    await setup(hass, entry)
    await hass.services.async_call(
        "time",
        "set_value",
        {"entity_id": entity_id(hass, entry, "time", "time_1"), "time": "10:45:00"},
        blocking=True,
    )
    # The simulated heat pump answers number.set_value: move the slider directly.
    await move(hass, entry, "lock_hours", 5)
    assert entry.options["time_1"] == "10:45:00"
    assert entry.options["lock_hours"] == 5
    assert entry.runtime_data.settings.check_times[0] == time(1)
    assert time(10, 45) in entry.runtime_data.settings.check_times
    state = hass.states.get(entity_id(hass, entry, "time", "time_1"))
    assert state is not None
    assert state.state == "10:45:00"

    # The new time triggers a check, the old one no longer does.
    await switch(hass, entry, "turn_on")
    # 10:45 in Berlin
    freezer.move_to("2026-12-16T09:45:00+00:00")
    pump.poll()
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert pump.writes == [-220]
    assert entry.runtime_data.settings.lock == timedelta(hours=5)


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
