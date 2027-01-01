"""Older findings of the review of the whole code."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from homeassistant.components.automation import DOMAIN as AUTOMATION_DOMAIN
from homeassistant.core import HomeAssistant

from custom_components.nibe_gm.compare import CompareZone, Comparison
from custom_components.nibe_gm.cooling import CoolingRuns, RunEvent
from custom_components.nibe_gm.dashboard_config import async_build_dashboard
from custom_components.nibe_gm.history import CompressorTracker, StartKind
from custom_components.nibe_gm.logic import CheckResult
from custom_components.nibe_gm.migration import async_import_settings
from custom_components.nibe_gm.monitor import HEATING, Day, Defrost, Monitor, _cop
from custom_components.nibe_gm.ratings import Level, Values, checks, summary
from custom_components.nibe_gm.zones import replay

from .conftest import START, HeatPump
from .test_config_flow import suggested
from .test_control import press, setup, switch, value

T0 = datetime(2026, 12, 1, 8, tzinfo=UTC)


def light(**changes: Any) -> tuple[Level, str]:
    """Return the traffic light for a status."""
    values: dict[str, Any] = {
        "now": T0,
        "enabled": True,
        "status": CheckResult.NO_CHANGE,
        "last_result": None,
        "paused_until": None,
        "mean": 3.0,
        "heating_stop": 15.0,
        "current": -220,
        "stages": (-300, -220, -150),
        "next_change": None,
        "rows": [],
    }
    return summary(**{**values, **changes})


def test_traffic_light_without_readings_while_off() -> None:
    """A heat pump that says nothing is news, also while the automation is off."""
    level, text = light(enabled=False, status=CheckResult.OFFLINE)
    assert level is Level.PROBLEM
    assert "Die Automatik ist aus." in text
    assert "heizt normal" not in text
    level, text = light(enabled=False)
    assert level is Level.GOOD
    assert "heizt normal" in text
    # Warm weather with the automation off: no sentence about waiting.
    _level, text = light(enabled=False, mean=18.0)
    assert "wartet auf kältere Tage" not in text
    _level, text = light(mean=18.0)
    assert "wartet auf kältere Tage" in text


def test_target_that_the_heat_pump_does_not_allow() -> None:
    """The overview says what is wrong and what to do."""
    level, text = light(status=CheckResult.OUT_OF_RANGE, next_change=T0)
    assert level is Level.NOTICE
    assert "erlaubt" in text
    assert "Einstellungen" in text
    assert "sobald die Wärmepumpe bereit ist" not in text


def test_ratings_at_their_limits() -> None:
    """A number is rated as it is shown."""

    def row(part: str, **values: Any) -> Any:
        rows = checks(Values(**values))
        return next(item for item in rows if part in item.name)

    for now, level in ((3.8, Level.GOOD), (3.4, Level.NOTICE), (3.3, Level.PROBLEM)):
        rated = row("Arbeitszahl Heizen", cop_month=now, cop_earlier=4.0, cop_band=3)
        assert rated.level is level
    heater = row("Heizstab (heute)", add_heat_hours=0.03)
    assert heater.value == "unter 0,1 h"
    assert heater.level is Level.NOTICE
    assert row("Heizstab (heute)", add_heat_hours=0.0).value == "0,0 h"
    assert row("Abstand zum Heizstab", add_heat_margin_min=299.6).level is Level.GOOD
    assert row("Abstand zum Heizstab", add_heat_margin_min=99.7).level is Level.NOTICE


async def minutes(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, count: int
) -> None:
    """Let minutes pass, minute by minute."""
    for _ in range(count):
        freezer.tick(60)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()


async def test_overview_while_off(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The automation is off after the setup. An outage still turns the light red."""
    await setup(hass, entry)
    assert value(hass, entry, "summary") == "good"
    pump.set("connectivity", "off")
    await minutes(hass, freezer, 15)
    assert value(hass, entry, "summary") == "problem"
    # A single reading that is missing or does not fit is no news while off,
    # for example right after the setup or on a hot afternoon.
    pump.set("connectivity", "on")
    pump.set("nibe_avg", "unavailable")
    await minutes(hass, freezer, 2)
    assert value(hass, entry, "summary") == "good"


async def test_no_cold_starts_without_the_counter(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Nobody counts the starts then, so there is nothing to rate."""
    data = {key: item for key, item in entry.data.items() if key != "number_of_starts"}
    hass.config_entries.async_update_entry(entry, data=data)
    await setup(hass, entry)
    coordinator = entry.runtime_data
    coordinator._tracker.classified_since = T0 - timedelta(days=3)
    coordinator.async_refresh_data()
    assert not any("Kaltstarts" in row["name"] for row in coordinator.data.checks)


async def test_failed_save_is_news_again(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Once the write is not needed any more, the next failure is reported."""
    pump.set("start_value", -220.0)
    await setup(hass, entry)
    coordinator = entry.runtime_data
    now = coordinator.data.now if hasattr(coordinator.data, "now") else None
    coordinator.last_result = CheckResult.NOT_SAVED
    coordinator._not_before = T0
    coordinator._async_follow_target(now or datetime.now(UTC))
    assert coordinator._not_before is None


async def test_reload_while_the_lock_is_saved(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Nothing was sent, so nothing is counted and nothing waits afterwards."""
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    coordinator = entry.runtime_data

    async def cancelled() -> bool:
        raise asyncio.CancelledError

    coordinator._async_lock_saved = cancelled  # type: ignore[method-assign]
    await press(hass, entry)
    assert pump.writes == []
    assert coordinator.last_attempt is None
    assert coordinator.writes == 18
    assert coordinator.last_result is None
    assert coordinator._monitor.changes == []


async def test_waiting_comparison_keeps_the_zone_of_the_last_one(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """A new comparison that still waits changes nothing yet."""
    await setup(hass, entry)
    coordinator = entry.runtime_data
    now = datetime.now(UTC)
    coordinator._compared = Comparison(
        CompareZone.TRANSITION, -220, -250, now - timedelta(days=20)
    )
    coordinator._comparison = Comparison(CompareZone.MILD, -300, -280, None)
    assert coordinator._active_settings(now).resting == (-250, 1)


def test_defrosts_per_day_after_a_pause() -> None:
    """Only the days of the defrosts count, not older ones with readings."""
    monitor = Monitor()
    today = T0.date()
    old = (today - timedelta(days=30)).isoformat()
    monitor.days[old] = Day(bands={0: 86400.0})
    monitor.days[today.isoformat()] = Day(bands={0: 43200.0})
    monitor.defrosts = [Defrost(T0, 300.0, 1.0) for _ in range(6)]
    rows = monitor.defrost_bands(T0, today)
    assert [row["per_day"] for row in rows] == [12.0]
    # Without a pause the value is the same all day: 8 defrosts on each day.
    monitor = Monitor()
    for back in range(20):
        day = today - timedelta(days=back)
        midnight = datetime.combine(day, datetime.min.time(), tzinfo=UTC)
        monitor.days[day.isoformat()] = Day(bands={0: 86400.0 if back else 3600.0})
        count = 8 if back else 0
        monitor.defrosts += [
            Defrost(midnight + timedelta(hours=item), 300.0, 1.0)
            for item in range(count)
        ]
    early = datetime.combine(today, datetime.min.time(), tzinfo=UTC)
    rows = monitor.defrost_bands(early + timedelta(hours=1), today)
    assert [row["per_day"] for row in rows] == [8.0]


def tick(monitor: Monitor, minute: float, readings: dict[str, Any]) -> None:
    """Let the monitor look at the readings."""
    now = T0 + timedelta(minutes=minute)
    monitor.tick(now, now, readings, 60.0)


def test_short_outage_of_the_meter_stays_out_of_the_performance_factor() -> None:
    """Electricity of three minutes is not set against the heat of one."""
    monitor = Monitor(energy_kind="energy")
    base = {"priority": 30, "frequency": 40, "heat_output": 4.0, "outdoor_raw": 3.0}
    tick(monitor, 0, {**base, "energy": 100.0})
    tick(monitor, 1, {**base, "energy": 100.1})
    tick(monitor, 2, {**base, "energy": None})
    tick(monitor, 3, {**base, "energy": None})
    tick(monitor, 4, {**base, "energy": 100.4})
    electricity = sum(item[1] for item in monitor.cop.values())
    assert round(electricity, 3) == 0.1
    assert round(next(iter(monitor.days.values())).get("energy"), 3) == 0.4


def test_run_keeps_its_kind_without_a_reading() -> None:
    """A run that began with hot water does not become a heating run."""
    monitor = Monitor()
    hot_water = {
        "priority": 20,
        "frequency": 40,
        "supply_actual": 50,
        "supply_calc": 30,
    }
    for minute in range(3):
        tick(monitor, minute, hot_water)
    assert monitor.pure_heating is False
    tick(monitor, 3, {**hot_water, "frequency": None, "priority": 30})
    tick(monitor, 4, {**hot_water, "priority": 30})
    assert monitor.pure_heating is False


def test_performance_factor_needs_some_electricity() -> None:
    """The first hours of a month say nothing yet."""
    assert _cop({"heat_heating": 2.0, "el_heating": 0.1}, HEATING) is None
    assert _cop({"heat_heating": 8.0, "el_heating": 2.0}, HEATING) == 4.0


def test_compressor_status_survives_a_restart() -> None:
    """Otherwise a mode switch right after a restart looks like a cold start."""
    tracker = CompressorTracker()
    tracker.update_status(T0, 60)
    restored = CompressorTracker.from_dict(tracker.as_dict())
    assert (restored.status, restored.status_changed) == (60, T0)
    # The same status at the start keeps its older time.
    restored.update_status(T0 + timedelta(hours=1), 60)
    later = T0 + timedelta(hours=1, minutes=3)
    assert restored._classify(later) is StartKind.MODE_SWITCH
    assert CompressorTracker()._classify(later) is StartKind.COLD
    # Damaged data is like no data.
    damaged = {**tracker.as_dict(), "status": "x"}
    assert CompressorTracker.from_dict(damaged).status is None


def test_cooling_run_that_ends_during_an_outage() -> None:
    """Nobody knows how cold the supply got or how long the run was."""
    runs = CoolingRuns()

    def look(minute: float, compressor: bool | None, supply: float) -> RunEvent | None:
        return runs.update(
            T0 + timedelta(minutes=minute),
            cooling=True,
            compressor=compressor,
            switched=False,
            supply=supply,
            supply_min=18.0,
        )

    look(0, False, 23.0)
    assert look(1, True, 18.2) is RunEvent.STARTED
    look(2, True, 18.2)
    assert look(27, False, 23.0) is RunEvent.ENDED
    assert runs.length is None
    # Without an outage, the same run stopped at the limit.
    assert look(30, True, 18.2) is RunEvent.STARTED
    assert look(31, False, 18.2) is RunEvent.ABORTED


async def test_changed_unit_of_a_source(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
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
    assert reload.called
    # The start value in a message has no decimals.
    assert coordinator._reported_start_value() == "-300"


async def test_dashboard_without_second_sources(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Tiles, tables and sentences need all of their sources."""
    heat = "sensor.wp_heat"
    hass.states.async_set(heat, "4", {"unit_of_measurement": "kW"})
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "heat_output": heat}
    )
    await setup(hass, entry)
    details = str(async_build_dashboard(hass, entry)["views"][1])
    for missing in (
        "AZ heute",
        "AZ Heizen",
        "Heizstrom pro Heizgradtag",
        "Arbeitszahl je Monat",
        "Heizgradtage messen",
        "kommt eine Warnung",
        "Gewünscht sind",
        "Davon heute",
    ):
        assert missing not in details
    assert "Starts nach Abtauung heute" in details
    # With US units the sliders show °F, then the saved value counts.
    assert "unit_of_measurement" in str(async_build_dashboard(hass, entry))


async def test_dashboard_without_counter_and_frequency(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Runtime per start needs the counter, spread and flow the frequency."""
    await setup(hass, entry)
    details = str(async_build_dashboard(hass, entry)["views"][1])
    names = (
        "Laufzeit je Kaltstart (Ø 14 Tage)",
        "Laufzeit je Kaltstart heute",
        "Spreizung beim Heizen heute (Ø)",
        "Durchfluss beim Heizen heute (Ø)",
    )
    assert all(name in details for name in names)
    assert await hass.config_entries.async_unload(entry.entry_id)
    gone = ("number_of_starts", "frequency")
    data = {key: item for key, item in entry.data.items() if key not in gone}
    hass.config_entries.async_update_entry(entry, data=data)
    await setup(hass, entry)
    details = str(async_build_dashboard(hass, entry)["views"][1])
    assert not any(name in details for name in names)


async def test_dashboard_with_a_meter_but_without_heat(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The table per month has no column for a performance factor then."""
    meter = "sensor.wp_energy"
    hass.states.async_set(meter, "100", {"unit_of_measurement": "kWh"})
    hass.states.async_set("sensor.wp_bt7", "45", {"unit_of_measurement": "°C"})
    options = {**entry.options, "energy": meter, "hot_water_top": "sensor.wp_bt7"}
    hass.config_entries.async_update_entry(entry, options=options)
    await setup(hass, entry)
    details = str(async_build_dashboard(hass, entry)["views"][1])
    assert "Heizstrom pro Heizgradtag" in details
    assert "Arbeitszahl je Monat" not in details
    assert "kommt eine Warnung" in details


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


async def test_old_setup_keeps_the_dew_point_message_off(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Opening and saving the form must not turn on a message added later."""
    options = {key: item for key, item in entry.options.items() if key != "alerts"}
    hass.config_entries.async_update_entry(entry, options=options)
    assert await hass.config_entries.async_setup(entry.entry_id)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "monitoring"}
    )
    shown = suggested(result)["alerts"]
    assert "dew_point" not in shown
    assert "alarm" in shown


async def test_shown_cooling_sources_are_missing_too(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Since version 1.30, the dashboard shows them."""
    await setup(hass, entry)
    coordinator = entry.runtime_data
    coordinator.cooling_sources = {
        "cooling_curve": "sensor.gone",
        "cooling_start": "number.gone",
    }
    assert coordinator.cooling_missing() == coordinator.cooling_sources


def test_first_evaluation_invents_no_defrost_after_an_outage() -> None:
    """A start counted right after the readings are back says nothing."""

    def at(minute: float) -> datetime:
        return T0 + timedelta(minutes=minute)

    events: list[tuple[datetime, str, float | None]] = [
        (at(0), key, reading)
        for key, reading in {
            "start_value": -300,
            "heating_stop": 11,
            "outdoor_raw": 3.0,
            "nibe_avg": 3.0,
            "defrost": 0,
            "compressor_status": 60,
            "frequency": 40,
            "priority": 30,
            "number_of_starts": 100,
        }.items()
    ]
    # No readings for 30 minutes, then the counter moves 3 minutes later.
    events += [(at(60), "priority", None), (at(90), "priority", 30)]
    events += [(at(93), "number_of_starts", 101)]
    monitor = Monitor()
    replay(events, T0, at(120), monitor=monitor, time_zone=UTC)
    assert monitor.defrosts == []
