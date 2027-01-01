"""Choosing the sources, what they have to look like, and their units."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.recorder.common import (
    async_wait_recording_done,
)

from homeassistant.components.recorder import Recorder
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import (
    device_registry as dr,
    entity_registry as er,
    issue_registry as ir,
)
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.nibe_gm.config_flow import (
    async_detect_entities,
    async_suggest_extras,
)
from custom_components.nibe_gm.const import (
    DOMAIN,
    PARAMETER_IDS,
    REQUIRED_ENTITIES,
    UNIT_SETTLE,
)
from custom_components.nibe_gm.coordinator import NibeGmCoordinator
from custom_components.nibe_gm.coordinator_data import plausible_reading
from custom_components.nibe_gm.coordinator_messages import ALERT_DELAYS
from custom_components.nibe_gm.zones import Bucket

from .conftest import ENTITIES, HeatPump
from .helpers import pass_hours, record_starts, registered_pump
from .test_config_flow import OPTIONAL, REQUIRED, STAGES, suggested
from .test_control import press, setup, switch
from .test_robustness import with_options

EXTRAS = {"pump_type": "air_water", "evaluate_zones": True, "forecast_hours": 12}
DAY = timedelta(days=1)
HOUR = timedelta(hours=1)


def degree_minutes(hass: HomeAssistant, **attributes: float) -> str:
    """Register the running degree minutes as myUplink does: they can be written."""
    entity_id = "number.wp_gradminuten"
    er.async_get(hass).async_get_or_create(
        "number", "myuplink", "x-40940", suggested_object_id="wp_gradminuten"
    )
    hass.states.async_set(entity_id, "-120", attributes)
    return entity_id


def registered(hass: HomeAssistant, states: dict[str, str]) -> None:
    """Register entities of myUplink by the end of their unique ID."""
    for suffix, state in states.items():
        domain = "number" if suffix == "47206" else "sensor"
        entry = er.async_get(hass).async_get_or_create(
            domain, "myuplink", f"x-{suffix}"
        )
        hass.states.async_set(entry.entity_id, state)


async def test_form_refuses_the_degree_minutes(hass: HomeAssistant) -> None:
    """The running degree minutes are no start value, whatever the model."""
    HeatPump(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )

    async def errors(entity_id: str) -> Any:
        shown = await hass.config_entries.flow.async_configure(
            result["flow_id"], {**REQUIRED, "start_value": entity_id}
        )
        return shown["errors"]

    refused = {"start_value": "degree_minutes_selected"}
    assert await errors(degree_minutes(hass)) == refused
    # Another model with another ID: the range speaks against it, but nobody knows.
    hass.states.async_set("number.other", "-120", {"min": -3000, "max": 3000})
    assert await errors("number.other") == {"start_value": "start_value_above_zero"}


async def test_setup_refuses_the_degree_minutes(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """A setup from before the check does not start, so nothing is written."""
    data = {**entry.data, "start_value": degree_minutes(hass)}
    hass.config_entries.async_update_entry(entry, data=data)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR


async def test_start_value_without_a_range(
    hass: HomeAssistant, now: datetime, entry: MockConfigEntry
) -> None:
    """MyUplink shows up to 30000 if the heat pump names no range."""
    registry = er.async_get(hass)
    domain, name = ENTITIES["start_value"].split(".")
    registry.async_get_or_create(
        domain, "myuplink", "x-47206", suggested_object_id=name
    )
    await async_setup_component(hass, "number", {})
    pump = HeatPump(hass)
    hass.states.async_set(
        ENTITIES["start_value"], "-300", {"min": -30000.0, "max": 30000.0}
    )
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await press(hass, entry)
    assert pump.writes == [-220]


async def test_start_value_of_an_unknown_model(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The message does not claim that it is the degree minutes."""
    er.async_get(hass).async_get_or_create(
        "number", "myuplink", "x-12345", suggested_object_id="anderes_modell"
    )
    other = "number.anderes_modell"
    hass.states.async_set(other, "-300", {"min": -30000, "max": 30000})
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "start_value": other}
    )
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert entry.error_reason_translation_key == "start_value_above_zero"


async def test_sources_that_come_later_are_suggested(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Saving the form once does not turn off the suggestions for good."""
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("myuplink", "x")}
    )
    registry = er.async_get(hass)
    # The state of the simulated heat pump exists already, so it moves along.
    hass.states.async_remove(ENTITIES["start_value"])
    registry.async_get_or_create(
        "number",
        "myuplink",
        "x-47206",
        suggested_object_id="wp_start_compressor",
        device_id=device.id,
    )
    pump.set("start_value", -300.0)
    registry.async_get_or_create(
        "sensor",
        "myuplink",
        "x-40033",
        suggested_object_id="bt50",
        device_id=device.id,
    )
    hass.states.async_set("sensor.bt50", "21", {"unit_of_measurement": "°C"})
    await setup(hass, entry)
    options = hass.config_entries.options

    async def form() -> dict[str, Any]:
        result = await options.async_init(entry.entry_id)
        return await options.async_configure(
            result["flow_id"], {"next_step_id": "extras"}
        )

    result = await form()
    assert suggested(result)["room"] == "sensor.bt50"
    # The room is cleared on purpose, the tank is not there yet.
    await options.async_configure(result["flow_id"], EXTRAS)
    await hass.async_block_till_done()
    assert entry.options["room"] is None
    assert "hot_water_top" not in entry.options
    registry.async_get_or_create(
        "sensor",
        "myuplink",
        "x-40013",
        suggested_object_id="bt7",
        device_id=device.id,
    )
    hass.states.async_set("sensor.bt7", "45", {"unit_of_measurement": "°C"})
    shown = suggested(await form())
    assert shown["hot_water_top"] == "sensor.bt7"
    assert shown.get("room") is None


async def test_cleared_field_stays_empty_after_an_error(hass: HomeAssistant) -> None:
    """Only the first look at a form suggests what was found."""
    await registered_pump(hass)
    flow = hass.config_entries.flow
    result = await flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await flow.async_configure(result["flow_id"], REQUIRED)
    assert "flow" in suggested(result)
    data = {key: item for key, item in OPTIONAL.items() if key != "flow"}
    result = await flow.async_configure(
        result["flow_id"], {**data, "frequency": "sensor.gibt_es_nicht"}
    )
    assert result["errors"] == {"frequency": "entity_missing"}
    assert "flow" not in suggested(result)


async def test_options_refuse_sources_that_do_not_fit(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The same checks as at the setup, but a saved source may be gone for now."""
    hass.states.async_set("sensor.text", "Heizen")
    with_options(hass, entry, room="sensor.war_mal_da")
    await setup(hass, entry)
    options = hass.config_entries.options
    result = await options.async_init(entry.entry_id)
    result = await options.async_configure(
        result["flow_id"], {"next_step_id": "extras"}
    )
    result = await options.async_configure(
        result["flow_id"],
        {
            **EXTRAS,
            "alarm": "binary_sensor.fehlt",
            "room": "sensor.war_mal_da",
            "alarm_count": "sensor.text",
        },
    )
    assert result["errors"] == {
        "alarm": "entity_missing",
        "alarm_count": "entity_not_a_number",
    }
    result = await options.async_configure(
        result["flow_id"], {**EXTRAS, "room": "sensor.war_mal_da"}
    )
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()

    result = await options.async_init(entry.entry_id)
    result = await options.async_configure(
        result["flow_id"], {"next_step_id": "cooling"}
    )
    data = {
        key: item
        for key, item in suggested(result).items()
        if key in {str(marker) for marker in result["data_schema"].schema}
    }
    result = await options.async_configure(
        result["flow_id"],
        {
            **data,
            "cooling_supply_calc": "sensor.fehlt",
            "cooling_energy": "sensor.text",
            # Only listed in the diagnostics
            "cooling_curve": "sensor.text",
        },
    )
    assert result["errors"] == {
        "cooling_supply_calc": "entity_missing",
        "cooling_energy": "entity_not_a_number",
    }


async def test_the_device_with_the_most_matches_wins(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """With two heat pumps, the entities of both are never mixed."""
    devices = dr.async_get(hass)
    registry = er.async_get(hass)
    for name, keys in (
        ("klein", ["outdoor_raw", "nibe_avg"]),
        ("gross", ["outdoor_raw", "start_value", "defrost"]),
        ("mittel", ["nibe_avg", "outdoor_raw"]),
    ):
        device = devices.async_get_or_create(
            config_entry_id=entry.entry_id, identifiers={("myuplink", name)}
        )
        for key in keys:
            registry.async_get_or_create(
                REQUIRED_ENTITIES[key],
                "myuplink",
                f"{name}-{PARAMETER_IDS[key]}",
                suggested_object_id=f"{name}_{key}",
                device_id=device.id,
            )
    found, disabled = async_detect_entities(hass)
    assert found == {
        "outdoor_raw": "sensor.gross_outdoor_raw",
        "start_value": "number.gross_start_value",
        "defrost": "sensor.gross_defrost",
    }
    assert disabled == []


async def test_disabled_sources_are_not_suggested(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """An entity that is turned off has no readings."""
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("myuplink", "x")}
    )
    for parameter, disabled in (
        ("40033", None),
        ("40013", er.RegistryEntryDisabler.INTEGRATION),
    ):
        er.async_get(hass).async_get_or_create(
            "sensor",
            "myuplink",
            f"x-{parameter}",
            suggested_object_id=f"p{parameter}",
            device_id=device.id,
            disabled_by=disabled,
        )
    assert async_suggest_extras(hass, device.id) == {"room": "sensor.p40033"}


async def test_missing_source_is_named_under_repairs(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The message goes away with the source back or with the integration."""
    surplus = "sensor.pv_ueberschuss"
    hass.states.async_set(surplus, "0", {"unit_of_measurement": "W"})
    with_options(hass, entry, cooling="on", pv_surplus=surplus)
    await setup(hass, entry)
    issues = ir.async_get(hass)
    assert issues.async_get_issue(DOMAIN, "source_missing") is None
    hass.states.async_remove(ENTITIES["flow"])
    await pass_hours(hass, freezer, 1 / 12, pump.poll)
    issue = issues.async_get_issue(DOMAIN, "source_missing")
    assert issue is not None
    assert issue.translation_placeholders == {
        "app": "myUplink",
        "entities": f"- `{ENTITIES['flow']}`",
    }
    pump.set("flow", "5.7")
    hass.states.async_remove(surplus)
    await pass_hours(hass, freezer, 1 / 12, pump.poll)
    issue = issues.async_get_issue(DOMAIN, "source_missing")
    assert issue is not None
    assert issue.translation_placeholders == {
        "app": "myUplink",
        "entities": f"- `{surplus}`",
    }
    hass.states.async_set(surplus, "0", {"unit_of_measurement": "W"})
    await pass_hours(hass, freezer, 1 / 12, pump.poll)
    assert issues.async_get_issue(DOMAIN, "source_missing") is None
    hass.states.async_remove(ENTITIES["flow"])
    await pass_hours(hass, freezer, 1 / 12, pump.poll)
    await hass.config_entries.async_remove(entry.entry_id)
    assert issues.async_get_issue(DOMAIN, "source_missing") is None


async def test_source_the_evaluation_does_not_read(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Adding it keeps the days counted so far, also those of version 1.22.2."""
    alarm, top = "binary_sensor.wp_alarm", "sensor.wp_bt7"
    hass.states.async_set(alarm, "off")
    hass.states.async_set(top, "45", {"unit_of_measurement": "°C"})
    coordinator = await setup(hass, entry)
    coordinator._zones.buckets[-300, 3] = Bucket(seconds=60 * 86400.0, starts=200)
    # Up to version 1.22.2, every source was part of it.
    coordinator._zones.sources += f",hot_water_top={top}"
    assert await hass.config_entries.async_unload(entry.entry_id)
    with_options(hass, entry, alarm=alarm)
    coordinator = await setup(hass, entry)
    assert coordinator._zones.buckets[-300, 3].starts == 200
    assert coordinator._zones.sources == f"degree_minutes={ENTITIES['degree_minutes']}"
    # A room sensor is read, so everything is evaluated again.
    hass.states.async_set("sensor.raum", "21", {"unit_of_measurement": "°C"})
    assert await hass.config_entries.async_unload(entry.entry_id)
    with_options(hass, entry, room="sensor.raum")
    coordinator = await setup(hass, entry)
    assert (-300, 3) not in coordinator._zones.buckets


async def test_new_sensor_for_the_alarm_number(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    now: datetime,
    freezer: FrozenDateTimeFactory,
    entry: MockConfigEntry,
) -> None:
    """A sensor without a past says nothing about the defrosts of that time."""
    freezer.move_to(now - 9 * DAY)
    await record_starts(hass, freezer, now, HeatPump(hass))
    hass.states.async_set("sensor.wp_alarm", "0")
    with_options(hass, entry, alarm_count="sensor.wp_alarm")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    data = entry.runtime_data.data
    assert data.cold_per_day > 9
    assert data.defrosts_per_day > 2
    assert data.zones[0]["starts_per_day"] > 9


async def test_text_in_the_options(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The form for the sources refuses a text as well."""
    await setup(hass, entry)
    hass.states.async_set("sensor.alarm_text", "No alarm")
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "extras"}
    )
    values = {key: item for key, item in suggested(result).items() if item is not None}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {**values, "alarm_count": "sensor.alarm_text", "forecast_hours": 13},
    )
    assert result["errors"] == {"alarm_count": "entity_not_a_number"}
    assert suggested(result)["forecast_hours"] == 13
    assert "alarm_count" not in entry.options
    # The alarm and the utility lock are on or off, that is no wrong text.
    hass.states.async_set("binary_sensor.lock", "off")
    values.pop("alarm_count", None)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**values, "block": "binary_sensor.lock"}
    )
    assert result["type"] == "create_entry"


async def test_every_state_has_its_own_unit(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    now: datetime,
    freezer: FrozenDateTimeFactory,
    entry: MockConfigEntry,
) -> None:
    """A changed unit does not make 0.8 kW out of 800 kW, or the other way round."""
    power = "sensor.wp_power"
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    freezer.move_to(now - DAY)
    pump = HeatPump(hass)
    hass.states.async_set(power, "800", {"unit_of_measurement": "W"})
    freezer.move_to(now - HOUR)
    hass.states.async_set(power, "0.8", {"unit_of_measurement": "kW"})
    await async_wait_recording_done(hass)
    freezer.move_to(now)
    with_options(hass, entry, energy=power)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data
    hours = (now - midnight) / HOUR + 1  # local midnight is an hour earlier
    assert coordinator.data.energy_today == pytest.approx(0.8 * hours, abs=0.05)
    # The same while Home Assistant runs, from the first moment on.
    hass.states.async_set(power, "800", {"unit_of_measurement": "W"})
    await hass.async_block_till_done()
    await pass_hours(hass, freezer, 1, pump.poll)
    assert coordinator.data.energy_today == pytest.approx(0.8 * (hours + 1), abs=0.05)


@pytest.mark.parametrize(
    ("reading", "unit"),
    [
        ("0.6", "m³/h"),
        ("600", "L/h"),
        ("600", "l/h"),
        ("2.6417", "gal/min"),
        ("10", "L/min"),
        ("10", "l/m"),
        ("10", None),
    ],
)
def test_unit_of_the_flow(reading: str, unit: str | None) -> None:
    """The guide value is in l/min, whatever the sensor reports."""
    state = State("sensor.flow", reading, {"unit_of_measurement": unit} if unit else {})
    assert plausible_reading("flow", state) == pytest.approx(10, abs=0.01)


async def test_operating_mode_as_text(hass: HomeAssistant) -> None:
    """The form suggests the number next to the text and explains the text."""
    HeatPump(hass)
    registered(hass, {"47206": "-300", "49994": "Heating", "49994-raw": "30"})
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    registry = er.async_get(hass)
    raw = registry.async_get_entity_id("sensor", "myuplink", "x-49994-raw")
    text = registry.async_get_entity_id("sensor", "myuplink", "x-49994")
    assert suggested(result)["priority"] == raw
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**REQUIRED, "priority": text}
    )
    assert result["errors"] == {"priority": "entity_not_a_number"}


@pytest.mark.parametrize(
    ("reading", "unit", "used"),
    [("70", "°F", True), ("21", "°C", True), ("70", "°C", False)],
)
async def test_room_sensor_in_fahrenheit(
    hass: HomeAssistant, reading: str, unit: str, used: bool
) -> None:
    """The setup takes over the room sensor of the heat pump in both units."""
    HeatPump(hass)
    hass.states.async_set("sensor.wp_room", reading, {"unit_of_measurement": unit})
    with patch(
        "custom_components.nibe_gm.config_flow.async_suggest_extras",
        return_value={"room": "sensor.wp_room"},
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        for values in (REQUIRED, OPTIONAL, {**STAGES, "initial_writes": 0}):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], values
            )
    assert ("room" in result["result"].options) is used


def test_fahrenheit_is_converted() -> None:
    """Home Assistant with US units reports temperatures in °F."""

    def reading(key: str, number: str, unit: str) -> float | None:
        state = State("sensor.x", number, {"unit_of_measurement": unit})
        return NibeGmCoordinator._plausible(key, state)

    for key in ("outdoor_raw", "nibe_avg", "supply_actual", "room", "hot_water_top"):
        assert reading(key, "9", "°F") == pytest.approx(-12.78, abs=0.01)
        assert reading(key, "9", "°C") == 9
    # The heat pump counts in other units, they stay as they are.
    assert reading("degree_minutes", "-300", "°F") == -300
    assert reading("frequency", "40", "Hz") == 40


async def test_fahrenheit_from_the_recorder(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Recorded temperatures keep their unit, so the mean never mixes °F and °C."""
    unit = {"unit_of_measurement": "°F", "state_class": "measurement"}
    for _ in range(4):
        hass.states.async_set(ENTITIES["outdoor_raw"], "28.4", unit)
        freezer.tick(timedelta(hours=1))
        hass.states.async_set(ENTITIES["outdoor_raw"], "28.5", unit)
    await async_wait_recording_done(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    snapshot = entry.runtime_data._snapshot(dt_util.utcnow())
    assert snapshot.outdoor == pytest.approx(-1.94, abs=0.01)
    assert snapshot.mean == pytest.approx(-2.0, abs=0.1)


async def test_changed_unit_of_a_source(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A sensor switched from kW to W is not read a thousand times too high."""
    heater = "sensor.wp_add_heat"
    hass.states.async_set(heater, "3", {"unit_of_measurement": "kW"})
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "add_heat": heater}
    )
    await setup(hass, entry)
    coordinator = entry.runtime_data
    assert coordinator.value("add_heat") == 3
    hass.states.async_set(heater, "3000", {"unit_of_measurement": "W"})
    coordinator._follow_changed_units()
    assert coordinator.value("add_heat") == 3
    # A meter that became a power sensor needs a reload, also from kWh to kW.
    coordinator._factors["energy"] = 1.0
    coordinator.energy_kind = "energy"
    coordinator.entities["energy"] = heater
    hass.states.async_set(heater, "3", {"unit_of_measurement": "kW"})
    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        coordinator._follow_changed_units()
        assert not reload.called
        # A unit that goes back and forth never reloads the integration.
        for unit in ("kWh", "kW") * 10:
            freezer.tick(UNIT_SETTLE / 2)
            hass.states.async_set(heater, "3", {"unit_of_measurement": unit})
            coordinator._follow_changed_units()
        assert not reload.called
        freezer.tick(UNIT_SETTLE)
        coordinator._follow_changed_units()
    assert reload.called
    # Otherwise reloads could hold back a message for ever.
    assert max(ALERT_DELAYS.values()) < UNIT_SETTLE
    # The start value in a message has no decimals.
    assert coordinator._reported_start_value() == "-300"


async def test_own_legionella_sensor_is_no_source(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The own sensor repeats the source, so it must not read itself."""
    hass.states.async_set("number.legionella", "57")
    with_options(hass, entry, legionella="number.legionella")
    await setup(hass, entry)
    own = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{entry.entry_id}_legionella_target"
    )
    assert own is not None
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "extras"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**EXTRAS, "legionella": own}
    )
    assert result["errors"] == {"legionella": "own_entity"}
