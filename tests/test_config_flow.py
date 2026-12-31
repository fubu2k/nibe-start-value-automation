"""Setup, reconfiguration, options and translations."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr, entity_registry as er

from custom_components.nibe_gm.binary_sensor import BINARY_SENSORS, COOLING_SENSORS
from custom_components.nibe_gm.compare import CompareZone
from custom_components.nibe_gm.const import (
    COOLING_MODES,
    DEFAULT_OPTIONS,
    DOMAIN,
    PARAMETER_IDS,
    VIEWS,
)
from custom_components.nibe_gm.logic import CheckResult
from custom_components.nibe_gm.number import NUMBERS
from custom_components.nibe_gm.select import DETAILS, SPANS
from custom_components.nibe_gm.sensor import (
    CHANGES_SENSOR,
    COOLING_SENSORS as COOLING_FIGURES,
    FORECAST_SENSORS,
    LOG_SENSOR,
    MONITORING_SENSORS,
    SCHEDULE_SENSOR,
    SENSORS,
    SUMMARY_SENSOR,
    TARGET_SENSOR,
    ZONE_SENSOR,
)

from .conftest import ENTITIES, HeatPump

REQUIRED = dict(list(ENTITIES.items())[:10])
OPTIONAL = dict(list(ENTITIES.items())[10:])
STAGES = {
    key: DEFAULT_OPTIONS[key]
    for key in ("stage_warm", "stage_mild", "stage_cold", "t_high", "hysteresis")
} | {"t_low": 2.0}


def suggested(result: dict[str, Any]) -> dict[str, Any]:
    """Return the prefilled values of a form."""
    return {
        str(marker): marker.description["suggested_value"]
        for marker in result["data_schema"].schema
        if marker.description and "suggested_value" in marker.description
    }


async def test_setup_with_detection(hass: HomeAssistant) -> None:
    """Entities are detected by parameter ID, disabled ones are listed."""
    registry = er.async_get(hass)
    for key, entity_id in ENTITIES.items():
        domain, object_id = entity_id.split(".")
        registry.async_get_or_create(
            domain,
            "myuplink",
            f"emmy-r-123-{PARAMETER_IDS[key]}",
            suggested_object_id=object_id,
            disabled_by=(
                er.RegistryEntryDisabler.INTEGRATION if key == "heating_stop" else None
            ),
        )
    HeatPump(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["step_id"] == "user"
    expected = {k: v for k, v in REQUIRED.items() if k != "heating_stop"}
    assert suggested(result) == expected
    assert ENTITIES["heating_stop"] in result["description_placeholders"]["disabled"]

    async def submit(data: dict[str, Any]) -> dict[str, Any]:
        """Submit the current form."""
        return await hass.config_entries.flow.async_configure(result["flow_id"], data)

    result = await submit({**REQUIRED, "defrost": "sensor.gibt_es_nicht"})
    assert result["errors"] == {"defrost": "entity_missing"}
    result = await submit(REQUIRED)
    assert result["step_id"] == "statistics"
    assert suggested(result) == OPTIONAL
    result = await submit(OPTIONAL)
    assert result["step_id"] == "stages"
    assert result["description_placeholders"] == {"current": "-300.0", "imported": "–"}
    result = await submit({**STAGES, "stage_cold": -400, "initial_writes": 18})
    assert result["errors"] == {"base": "stages_not_ascending"}
    result = await submit({**STAGES, "initial_writes": 18})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {**ENTITIES, "initial_writes": 18}
    assert result["options"] == {**DEFAULT_OPTIONS, **STAGES}
    await hass.async_block_till_done()

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["reason"] == "single_instance_allowed"


@pytest.mark.parametrize(
    ("reading", "used"), [("22.3", True), ("-32768", False), ("unknown", False)]
)
async def test_room_sensor_of_the_heat_pump_is_the_default(
    hass: HomeAssistant, reading: str, used: bool
) -> None:
    """A new setup takes over BT50, but only if a sensor is connected."""
    config = MockConfigEntry(domain="myuplink")
    config.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=config.entry_id, identifiers={("myuplink", "x")}
    )
    for key, number in (("start_value", PARAMETER_IDS["start_value"]), ("", "40033")):
        entity_id = ENTITIES.get(key, "sensor.bt50")
        domain, object_id = entity_id.split(".")
        er.async_get(hass).async_get_or_create(
            domain,
            "myuplink",
            f"emmy-r-123-{number}",
            suggested_object_id=object_id,
            device_id=device.id,
        )
    hass.states.async_set("sensor.bt50", reading)
    HeatPump(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    for data in (REQUIRED, OPTIONAL, {**STAGES, "initial_writes": 0}):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], data)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["options"].get("room") == ("sensor.bt50" if used else None)
    await hass.async_block_till_done()


async def test_reconfigure_removes_cleared_fields(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """A cleared optional entity is really gone."""
    assert await hass.config_entries.async_setup(entry.entry_id)
    result = await entry.start_reconfigure_flow(hass)
    assert suggested(result) == REQUIRED
    result = await hass.config_entries.flow.async_configure(result["flow_id"], REQUIRED)
    optional = {key: item for key, item in OPTIONAL.items() if key != "flow"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], optional)
    assert result["reason"] == "reconfigure_successful"
    assert "flow" not in entry.data
    assert entry.data["initial_writes"] == 18
    await hass.async_block_till_done()


async def test_reconfigure_keeps_cleared_fields_empty(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """A field that was cleared is not suggested again, although it is detected."""
    registry = er.async_get(hass)
    for key, entity_id in ENTITIES.items():
        domain, object_id = entity_id.split(".")
        registry.async_get_or_create(
            domain,
            "myuplink",
            f"emmy-r-123-{PARAMETER_IDS[key]}",
            suggested_object_id=object_id,
        )
    HeatPump(hass)
    data = {key: item for key, item in entry.data.items() if key != "flow"}
    hass.config_entries.async_update_entry(entry, data=data)
    assert await hass.config_entries.async_setup(entry.entry_id)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], REQUIRED)
    assert result["step_id"] == "reconfigure_statistics"
    assert "flow" not in suggested(result)
    assert suggested(result)["return_line"] == ENTITIES["return_line"]
    await hass.async_block_till_done()


async def test_options(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Every menu item saves its own settings only."""
    assert await hass.config_entries.async_setup(entry.entry_id)

    async def change(step: str, data: dict[str, Any]) -> dict[str, Any]:
        """Open a menu item and submit the form."""
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": step}
        )
        assert result["step_id"] == step
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], data
        )
        await hass.async_block_till_done()
        return result

    timing = {
        key: DEFAULT_OPTIONS[key]
        for key in (
            *("settle_hours", "lock_hours"),
            *("max_errors", "confirm_minutes", "max_deviation", "supply_tolerance"),
        )
    }
    await change("stages", STAGES)
    await change("timing", {**timing, "settle_hours": 8})
    result = await change("notify", {"notify_actions": [{"action": 5, "x": 1}]})
    assert result["errors"] == {"base": "invalid_actions"}
    actions = [{"action": "notify.test", "data": {"message": "{{ nachricht_text }}"}}]
    await change("notify", {"notify_actions": actions})
    limits = {
        "flow_min": 9.0,
        "defrost_flow_min": 12.0,
        "high_output_from": 60,
        "mild_defrost_limit": 11.5,
    }
    guide = {"runtime_min": 90, "runtime_good": 60, **limits}
    base = {"show_dashboard": False, "language": "en", "series": "s"}
    result = await change("dashboard", {**base, **guide})
    assert result["errors"] == {"base": "runtime_order"}
    guide = {"runtime_min": 100, "runtime_good": 150, **limits}
    await change("dashboard", {**base, **guide})
    monitoring = {
        "add_heat_diff": 600,
        "room_target": 20.5,
        "reference_room_target": 23.0,
        "hot_water_min": 40,
        "legionella_temp": 57,
        "legionella_days": 7,
        "alerts": ["alarm", "stale"],
    }
    await change("monitoring", monitoring)
    assert entry.options == {
        **DEFAULT_OPTIONS,
        **STAGES,
        "settle_hours": 8,
        "notify_actions": actions,
        "show_dashboard": False,
        "language": "en",
        "series": "s",
        **monitoring,
        "runtime_min": 100,
        "runtime_good": 150,
        **limits,
    }
    assert entry.runtime_data.settings.thresholds == (5.0, 2.0)
    assert entry.runtime_data.settings.flow_min == 9.0
    assert entry.runtime_data.settings.high_output_from == 60.0
    assert entry.runtime_data.settings.mild_defrost_limit == 11.5
    assert entry.runtime_data.settings.alerts == {"alarm", "stale"}
    # Switching every push message off leaves an empty list.
    await change("monitoring", {key: monitoring[key] for key in list(monitoring)[:6]})
    assert entry.options["alerts"] == []
    await change("notify", {})
    assert entry.options["notify_actions"] == []


def test_translations_are_complete() -> None:
    """Both languages cover all entities and states."""
    folder = Path("custom_components/nibe_gm/translations")
    languages = {
        path.stem: json.loads(path.read_text(encoding="utf-8"))
        for path in folder.glob("*.json")
    }

    def keys(node: Any, prefix: str = "") -> set[str]:
        """Return all paths of a nested dictionary."""
        if not isinstance(node, dict):
            return {prefix}
        return {
            path for key, item in node.items() for path in keys(item, f"{prefix}/{key}")
        }

    assert keys(languages["de"]) == keys(languages["en"])
    entities = languages["de"]["entity"]
    assert set(entities["sensor"]) == {
        item.key
        for item in (
            *SENSORS,
            SCHEDULE_SENSOR,
            *FORECAST_SENSORS,
            *MONITORING_SENSORS,
            *COOLING_FIGURES,
            ZONE_SENSOR,
            SUMMARY_SENSOR,
            TARGET_SENSOR,
            LOG_SENSOR,
            CHANGES_SENSOR,
        )
    }
    assert set(entities["number"]) == {item.key for item in NUMBERS}
    assert set(entities["binary_sensor"]) == {
        item.key for item in (*BINARY_SENSORS, *COOLING_SENSORS)
    }
    assert set(entities["select"]) == {
        "compare",
        "pause",
        "view",
        "history_span",
        "history_detail",
    }
    assert set(entities["select"]["history_span"]["state"]) == set(SPANS)
    assert set(entities["select"]["history_detail"]["state"]) == set(DETAILS)
    assert set(entities["select"]["compare"]["state"]) == set(CompareZone)
    assert set(entities["select"]["view"]["state"]) == set(VIEWS)
    assert set(languages["de"]["selector"]["cooling"]["options"]) == set(COOLING_MODES)
    assert set(entities["sensor"]["status"]["state"]) == set(CheckResult)
