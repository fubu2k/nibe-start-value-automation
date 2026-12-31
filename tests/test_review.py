"""Findings of the review of the whole code that touch a write."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.recorder.common import (
    async_wait_recording_done,
)

from homeassistant.components.recorder import Recorder
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.nibe_gm import const
from custom_components.nibe_gm.compare import CompareZone, Comparison
from custom_components.nibe_gm.const import DOMAIN, STALE_AFTER
from custom_components.nibe_gm.coordinator import NibeGmCoordinator
from custom_components.nibe_gm.dashboard_texts import METER_MONTHS_TABLE
from custom_components.nibe_gm.history import (
    StartKind,
    StepHistory,
    split_runs,
    stored_time,
)
from custom_components.nibe_gm.logic import CheckResult, compute_target
from custom_components.nibe_gm.monitor import CoolingTick, Day, Monitor

from .conftest import ENTITIES, HeatPump
from .test_control import press, setup, switch, value

T0 = datetime(2026, 12, 1, tzinfo=UTC)


@pytest.mark.parametrize(
    ("key", "reading", "result"),
    [
        ("defrost", 1, CheckResult.DEFROST),
        ("priority", 20, CheckResult.HOT_WATER),
        ("connectivity", "off", CheckResult.OFFLINE),
        ("compressor_status", 40, CheckResult.COMPRESSOR_STARTING),
    ],
)
async def test_no_write_if_something_begins_while_the_lock_is_saved(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    hass_storage: dict[str, Any],
    key: str,
    reading: object,
    result: CheckResult,
) -> None:
    """The checks are repeated right before the command goes out."""
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    coordinator = entry.runtime_data
    original = coordinator._async_lock_saved

    async def saved() -> bool:
        """Save, and let the heat pump report something in that moment."""
        pump.set(key, reading)
        return await original()

    coordinator._async_lock_saved = saved  # type: ignore[method-assign]
    await press(hass, entry)
    assert pump.writes == []
    assert value(hass, entry, "last_result") == result
    # Neither a lock nor a counted write is left.
    assert coordinator.last_attempt is None
    assert value(hass, entry, "writes") == "18"
    assert coordinator._monitor.changes == []
    # Also not on the disk: a restart in this moment must not wait for a
    # confirmation of a command that was never sent.
    stored = hass_storage[DOMAIN]["data"]
    assert stored["writes"] == 18
    assert stored["last_attempt"] is None
    # Without anything in between, the same check writes.
    coordinator._async_lock_saved = original  # type: ignore[method-assign]
    pump.set(key, {"connectivity": "on", "compressor_status": 20}.get(key, 10))
    if key == "defrost":
        pump.set(key, 0)
    await press(hass, entry)
    assert pump.writes == [-220]


async def test_no_write_if_the_target_changes_while_the_lock_is_saved(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """A slider moved in that moment: the old target is not written."""
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    coordinator = entry.runtime_data
    original = coordinator._async_lock_saved

    async def saved() -> bool:
        coordinator.async_change_setting("stage_mild", -230.0)
        return await original()

    coordinator._async_lock_saved = saved  # type: ignore[method-assign]
    await press(hass, entry)
    assert pump.writes == []
    assert value(hass, entry, "last_result") == CheckResult.SETTLING
    assert coordinator.last_attempt is None


async def test_hot_water_share_stays_below_the_whole(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Electricity of an outage is added to the day, also for the share."""
    meter = "sensor.wp_energy"
    hass.states.async_set(meter, "100", {"unit_of_measurement": "kWh"})
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "energy": meter}
    )
    await setup(hass, entry)
    coordinator = entry.runtime_data
    now = dt_util.utcnow()
    coordinator._energy.clear()
    coordinator._energy.add(now - timedelta(hours=1), 100.0)
    coordinator._energy.add(now, 101.2)
    today = dt_util.now().date().isoformat()
    coordinator._monitor.days[today] = Day({"energy": 5.0, "hw_energy": 4.0})
    coordinator.async_refresh_data()
    assert coordinator.data.monitoring.hw_share_today == 0.8


async def test_second_value_keeps_its_zone_after_the_comparison(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Back to the normal value with the buffer, never to another zone."""
    await setup(hass, entry)
    coordinator = entry.runtime_data
    now = dt_util.utcnow()
    assert compute_target(5.2, -250, coordinator._active_settings(now)) == -300
    ended = Comparison(CompareZone.TRANSITION, -220, -250, now - timedelta(days=20))
    coordinator._compared = ended
    settings = coordinator._active_settings(now)
    # 5.2 °C is within the buffer of the threshold of 5 °C.
    assert compute_target(5.2, -250, settings) == -220
    assert compute_target(1.8, -250, settings) == -220
    # Clearly mild: one stage, as from the normal value.
    assert compute_target(9.0, -250, settings) == -300
    # Other values are not affected.
    assert compute_target(5.2, -260, settings) == -300
    # A second value that does not fit the stages any more is like any other.
    coordinator.async_change_setting("stage_warm", -240.0)
    assert coordinator._active_settings(now).resting is None


async def test_comparison_that_never_began_leaves_no_result(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Choosing a zone and ending it before the weather fits compares nothing."""
    await setup(hass, entry)
    coordinator = entry.runtime_data
    earlier = Comparison(CompareZone.MILD, -300, -250, T0)
    coordinator._compared = earlier
    coordinator._comparison = Comparison(CompareZone.TRANSITION, -220, -250, None)
    coordinator._end_comparison(finished=False)
    assert coordinator._comparison is None
    assert coordinator._compared is earlier


async def test_foreign_outdoor_sensor_does_not_hide_old_readings(
    hass: HomeAssistant, entry: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    """A stuck myUplink is noticed, although another sensor goes on reporting."""
    registry = er.async_get(hass)
    for key in ("start_value", "supply_actual", "degree_minutes", "outdoor_raw"):
        domain, object_id = ENTITIES[key].split(".")
        registry.async_get_or_create(
            domain,
            "weather_station" if key == "outdoor_raw" else "myuplink",
            f"x-{key}",
            suggested_object_id=object_id,
        )
    pump = HeatPump(hass)
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    coordinator = entry.runtime_data
    freezer.tick(STALE_AFTER + timedelta(minutes=15))
    # Only the outdoor sensor of the other integration reports.
    pump.set("outdoor_raw", "0.1")
    await hass.async_block_till_done()
    assert coordinator._data_age(dt_util.utcnow()) > STALE_AFTER
    assert coordinator._snapshot(dt_util.utcnow()).stale
    await press(hass, entry)
    assert pump.writes == []
    assert value(hass, entry, "last_result") == CheckResult.STALE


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


def test_readings_count_again_after_a_clock_that_was_ahead() -> None:
    """A reading from the future must not keep out the real ones."""
    history = StepHistory(timedelta(hours=7))
    history.add(T0, 5.0)
    history.add(T0 + timedelta(days=2), 5.5)
    for minute in range(1, 400):
        history.add(T0 + timedelta(minutes=minute), -10.0)
    now = T0 + timedelta(minutes=400)
    assert history.last_valid(now) == -10.0
    mean = history.mean(now - timedelta(hours=6), now, timedelta(hours=3))
    assert mean == pytest.approx(-10.0)
    # A reading that is only a moment older is still ignored.
    history.add(now, -11.0)
    history.add(now - timedelta(minutes=2), 3.0)
    assert history.last_valid(now) == -11.0


def reading(meter: float | None, priority: int = 30) -> dict[str, float | None]:
    """Return the readings of one look."""
    return {"energy": meter, "priority": priority, "frequency": 40}


def look(
    monitor: Monitor,
    minute: float,
    readings: dict[str, float | None],
    cooling: CoolingTick | None = None,
) -> None:
    """Let the monitor look at the readings. The day begins at 00:00 UTC."""
    now = T0 + timedelta(minutes=minute)
    monitor.tick(now, now, readings, 60.0, cooling=cooling)


def test_outage_over_midnight_is_shared_between_the_days() -> None:
    """Each day gets its part of the electricity and of the time."""
    monitor = Monitor(energy_kind="energy")
    look(monitor, -111, reading(100.0, 20))
    look(monitor, -110, reading(100.1, 20))
    # The meter is back at 01:30, after 200 minutes. 90 of them are today.
    look(monitor, 90, reading(102.1, 20))
    before, today = (monitor.days[key] for key in sorted(monitor.days))
    assert today.get("energy") == pytest.approx(2.0 * 90 / 200)
    assert today.get("hw_energy") == pytest.approx(2.0 * 90 / 200)
    assert today.get("energy_s") == pytest.approx(90 * 60)
    assert before.get("energy") == pytest.approx(0.1 + 2.0 * 110 / 200)
    assert before.get("energy_s") == pytest.approx(60 + 110 * 60)
    # So a whole day worked out from it does not count the outage twice.
    assert today.get("hw_energy") <= today.get("energy")


def test_outage_while_cooling_counts_as_cooling() -> None:
    """Electricity for cooling is no heating electricity."""
    cooling = CoolingTick(active=True, running=True)
    monitor = Monitor(energy_kind="energy")
    look(monitor, 0, reading(100.0, 10), cooling)
    look(monitor, 1, reading(100.1, 10), cooling)
    look(monitor, 61, reading(101.1, 10), cooling)
    day = next(iter(monitor.days.values()))
    assert day.get("cool_energy") == pytest.approx(1.1)
    assert day.get("energy") == pytest.approx(1.1)


def test_runs_with_starts_that_wait_or_come_late() -> None:
    """Neither a start that waits for its kind nor a late one cuts a run."""

    def history(*readings: tuple[float, float | None]) -> StepHistory:
        result = StepHistory(timedelta(days=15))
        for hours, item in readings:
            result.add(T0 + timedelta(hours=hours), item)
        return result

    def at(hours: float) -> datetime:
        return T0 + timedelta(hours=hours)

    mode = history((0, 30))
    # The compressor has been running for an hour when the counter moves.
    frequency = history((0, 0), (6, 40), (8, 0))
    starts = [(at(6), 1, StartKind.COLD), (at(7), 1, None)]
    cut = split_runs(frequency, mode, starts, T0, at(24))
    assert cut is not None
    assert cut.heating.minutes == 60
    whole = split_runs(frequency, mode, starts, T0, at(24), waiting=[at(7)])
    assert whole is not None
    assert whole.heating.minutes == 120
    # A run of 4 minutes whose start is counted a minute after its end.
    frequency = history((0, 0), (6, 40), (6 + 4 / 60, 0), (9, 40), (10, 0))
    starts = [(at(6 + 5 / 60), 1, StartKind.COLD), (at(9), 1, StartKind.COLD)]
    short = split_runs(frequency, mode, starts, T0, at(24))
    assert short is not None
    assert short.heating.minutes == round((4 + 60) / 2)
    # Two starts never share the beginning of one block.
    starts = [(at(6), 1, StartKind.COLD), (at(6 + 5 / 60), 1, StartKind.COLD)]
    # One start is left without a run, so nothing can be said.
    two = split_runs(frequency, mode, starts, T0, at(7))
    assert two is None


async def test_readings_are_unknown_while_home_assistant_was_off(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The last reading before a stop does not count for the time after it."""
    await setup(hass, entry)
    coordinator = entry.runtime_data
    now = dt_util.utcnow()
    assert stored_time(coordinator._stored_data()["saved"]) == now
    entity_id = ENTITIES["frequency"]

    def running(target: StepHistory) -> list[float]:
        """Return the minutes of every block in which the compressor ran."""
        return [
            (last - first) / timedelta(minutes=1)
            for first, last, item in target.segments(now - timedelta(hours=5), now)
            if item > 0
        ]

    def fill(saved: float, restart: float | None, *hours: float) -> StepHistory:
        """Fill a history. Everything in hours before now."""
        coordinator._saved_at = now - timedelta(hours=saved)
        coordinator._downtimes = ()
        states = [
            State(entity_id, "45", last_updated=now - timedelta(hours=item))
            for item in hours
        ]
        states.append(State(entity_id, "0", last_updated=now - timedelta(minutes=1)))
        target = StepHistory(timedelta(days=1))
        moment = None if restart is None else now - timedelta(hours=restart)
        with patch.object(type(coordinator), "_restarted_at", return_value=moment):
            coordinator._note_downtime()
        coordinator._fill("frequency", target, states)
        return target

    # A clean stop 3 hours ago: one hour until the stop, not four.
    assert running(fill(3, 0.1, 4)) == [60]
    # The time is stored, so a reload or another restart marks it again.
    downtimes = coordinator._stored_data()["downtimes"]
    assert len(downtimes) == 1
    coordinator._restore({**coordinator._stored_data(), "saved": now.isoformat()})
    with patch.object(type(coordinator), "_restarted_at", return_value=now):
        coordinator._note_downtime()
    assert len(coordinator._downtimes) == 1
    target = StepHistory(timedelta(days=1))
    coordinator._fill(
        "frequency",
        target,
        [State(entity_id, "45", last_updated=now - timedelta(hours=4))],
    )
    assert running(target) == [60]
    # A crash: the data was saved 15 minutes before the last reading.
    # That reading is real, so it stays and counts for its minute.
    assert running(fill(3.25, 0.1, 4, 3)) == [61]
    # Off for longer than the window: the recorder reports the old reading for
    # the beginning of the window. Nobody knows whether it still held.
    assert running(fill(9, 0.1, 5)) == []
    # A short restart, a reload without a restart and no recorder mark nothing.
    assert running(fill(0.05, 0.02, 4)) == [239]
    assert running(fill(3, 4.5, 4)) == [239]
    assert running(fill(3, None, 4)) == [239]
    # Old ones are dropped, damaged data is like no data.
    old = now - timedelta(days=20)
    coordinator._downtimes = ((old, old + timedelta(hours=1)),)
    coordinator._note_downtime()
    assert coordinator._downtimes == ()
    stored = coordinator._stored_data()
    coordinator._restore({**stored, "saved": 5, "downtimes": [["x", "y"], 7]})
    assert coordinator._saved_at is None
    assert coordinator._downtimes == ()
    coordinator._restore({**stored, "downtimes": "x"})
    assert coordinator._downtimes == ()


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


async def test_messages_wait_while_a_source_says_nothing(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Nobody knows then whether the heater helps the legionella protection."""
    heater, charging = "sensor.wp_add_heat", "sensor.wp_bt6"
    hass.states.async_set(heater, "3", {"unit_of_measurement": "kW"})
    hass.states.async_set(charging, "58", {"unit_of_measurement": "°C"})
    hass.config_entries.async_update_entry(
        entry,
        options={**entry.options, "add_heat": heater, "hot_water_charging": charging},
    )
    await setup(hass, entry)
    coordinator = entry.runtime_data

    def condition(name: str) -> bool | None:
        return coordinator._alert_conditions(dt_util.utcnow())[name][0]

    pump.set("priority", 30)
    assert condition("add_heat") is True
    pump.set("priority", 20)
    assert condition("add_heat") is False
    pump.set("priority", "unavailable")
    assert condition("add_heat") is None
    pump.set("priority", 20)
    hass.states.async_set(charging, "unavailable")
    assert condition("add_heat") is None
    # The same for the dew point while nobody knows whether the heat pump cools.
    assert condition("dew_point") is False
    coordinator._cooling_unknown = True
    assert condition("dew_point") is None


async def test_small_things_from_the_review(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Late units, a removed start counter and three texts."""
    await setup(hass, entry)
    coordinator = entry.runtime_data
    coordinator._meter_read = dt_util.utcnow()
    await coordinator._async_add_late_sources({})
    assert coordinator._meter_read is None
    # Without the start counter, runs are not sorted with old starts.
    coordinator._tracker.classified_since = dt_util.utcnow() - timedelta(days=3)
    del coordinator.entities["number_of_starts"]
    assert coordinator._run_split(dt_util.utcnow()) is None
    assert "alles, was der Zähler misst" in METER_MONTHS_TABLE
    for language in ("de", "en"):
        path = Path(const.__file__).parent / "translations" / f"{language}.json"
        steps = json.loads(path.read_text(encoding="utf-8"))["config"]["step"]
        for step in ("reconfigure", "reconfigure_statistics"):
            text = steps[step]["description"]
            assert "schon eingetragen" not in text
            assert "already filled in" not in text
