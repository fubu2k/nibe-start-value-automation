"""Starts, runs and defrosts that nobody saw, after an outage or a restart."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry
from sqlalchemy.exc import OperationalError

from homeassistant.components.recorder import Recorder
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import (
    entity_registry as er,
)
from homeassistant.util import dt as dt_util

from custom_components.nibe_gm.cooling import CoolingRuns, RunEvent
from custom_components.nibe_gm.coordinator import NibeGmCoordinator
from custom_components.nibe_gm.history import (
    CompressorTracker,
    StartKind,
    StepHistory,
    cut,
    split_runs,
    stored_time,
    unseen_time,
    without_downtimes,
)
from custom_components.nibe_gm.monitor import (
    CoolingTick,
    Day,
    Defrost,
    Monitor,
)
from custom_components.nibe_gm.zones import _event_order, replay

from .conftest import ENTITIES, HeatPump
from .helpers import pass_hours, reading, record_starts, tick
from .test_control import setup
from .test_cooling_figures import COLD as METER, COOLING_DAY, START_COOLING, register
from .test_robustness import with_options

DAY = timedelta(days=1)
HOUR = timedelta(hours=1)
COLD = StartKind.COLD
T0 = datetime(2026, 12, 1, tzinfo=UTC)
MORNING = datetime(2026, 12, 1, 8, tzinfo=UTC)


def look(
    monitor: Monitor,
    minute: float,
    readings: dict[str, float | None],
    cooling: CoolingTick | None = None,
) -> None:
    """Let the monitor look at the readings. The day begins at 00:00 UTC."""
    now = T0 + timedelta(minutes=minute)
    monitor.tick(now, now, readings, 60.0, cooling=cooling)


async def test_new_evaluation_knows_the_downtime(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    now: datetime,
    freezer: FrozenDateTimeFactory,
    entry: MockConfigEntry,
) -> None:
    """The time without Home Assistant does not count when a source is added."""
    freezer.move_to(now - 9 * DAY)
    await record_starts(hass, freezer, now, HeatPump(hass), off=(26, 98))
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    entry.runtime_data._downtimes = ((now - 98 * HOUR, now - 26 * HOUR),)
    hass.states.async_set("sensor.room", "21", {"unit_of_measurement": "°C"})
    with_options(hass, entry, room="sensor.room")
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert 5.5 < entry.runtime_data.data.zone_days < 6.5


async def test_failed_first_setup_is_filled_later(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    now: datetime,
    freezer: FrozenDateTimeFactory,
    entry: MockConfigEntry,
) -> None:
    """An error of the database at the first start does not cost the history."""
    freezer.move_to(now - 9 * DAY)
    await record_starts(hass, freezer, now, HeatPump(hass))
    with patch(
        "custom_components.nibe_gm.coordinator_base.history"
        ".state_changes_during_period",
        side_effect=OperationalError("x", None, Exception("locked")),
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data
    assert len(coordinator._monitor.days) >= 8
    assert coordinator.data.cold_per_day > 9
    assert {"monitor", "zones", "tracker"} <= set(coordinator._stored_data())


@pytest.mark.parametrize("damaged", [[[]], [["2026-12-16T01:00:00+00:00"]], [""]])
async def test_damaged_downtimes(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    hass_storage: dict[str, Any],
    damaged: list[Any],
) -> None:
    """A damaged entry is left out and does not stop the integration."""
    coordinator = await setup(hass, entry)
    await hass.config_entries.async_unload(entry.entry_id)
    hass_storage[coordinator._store.key]["data"]["downtimes"] = damaged
    await setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data._downtimes == ()


def test_averages_leave_out_what_nobody_saw() -> None:
    """14 days with 12 cold starts a day, nobody saw 5 of them."""
    tracker = CompressorTracker()
    seen, frequency = StepHistory(20 * DAY), StepHistory(20 * DAY)
    seen.add(T0, 30)
    tracker.update_count(T0, 100, classify=True)
    count = 100
    for index in range(1, 14 * 12):
        moment = T0 + index * 2 * HOUR
        count += 1
        if 5 * DAY <= moment - T0 < 10 * DAY:
            seen.add(moment, None)
            frequency.add(moment, None)
            continue
        first = moment - T0 == 10 * DAY
        seen.add(moment, 30)
        frequency.add(moment, 40)
        frequency.add(moment + HOUR, 0)
        tracker.update_count(moment, count, classify=not first)
    now = T0 + 14 * DAY
    unseen = unseen_time(seen, T0, now)
    assert unseen == 5 * DAY
    assert tracker.per_day(now, COLD) == 7.6
    assert tracker.per_day(now, COLD, unseen=unseen) == pytest.approx(11.9, abs=0.1)
    split = split_runs(frequency, seen, tracker.starts, T0, now)
    assert split is not None
    assert split.heating.per_day == pytest.approx(11.9, abs=0.2)
    # Short gaps count, and what was before the first reading is no gap.
    assert unseen_time(StepHistory(DAY), T0, now) == timedelta(0)
    # Hardly anything seen: no average.
    assert tracker.per_day(now, COLD, unseen=13.8 * DAY) is None


def test_recorded_start_during_an_outage() -> None:
    """A start after a standstill is a cold start, as in the live evaluation."""
    base = {
        "start_value": -300,
        "heating_stop": 17,
        "outdoor_raw": 5,
        "nibe_avg": 5,
        "priority": 30,
        "compressor_status": 20,
        "defrost": 0,
        "frequency": 0,
        "number_of_starts": 100,
    }
    events: list[Any] = [(T0, key, float(item)) for key, item in base.items()]
    out, back = T0 + HOUR, T0 + 1.5 * HOUR
    events += [(out, key, None) for key in ("frequency", "number_of_starts")]
    events += [(back, "number_of_starts", 101.0), (back, "frequency", 40.0)]
    result = replay(events, T0, T0 + 3 * HOUR)
    assert sum(item.starts for item in result.buckets.values()) == 1


@pytest.mark.parametrize(
    ("priority", "kind"), [(60, StartKind.COOLING), (20, StartKind.COLD)]
)
async def test_recorded_starts_in_summer(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    priority: int,
    kind: StartKind,
) -> None:
    """While cooling is evaluated, recorded cooling starts are no cold starts."""
    coordinator = await setup(hass, entry)
    states = {
        "nibe_avg": [(0, 25.0)],
        "heating_stop": [(0, 17.0)],
        "priority": [(0, 10.0), (121, float(priority)), (150, 10.0)],
        "number_of_starts": [(0, 100.0), (120, 101.0)],
    }

    async def recorded(key: str, _span: timedelta) -> list[State]:
        return [
            State(ENTITIES[key], str(item), last_updated=T0 + timedelta(minutes=minute))
            for minute, item in states.get(key, [])
        ]

    coordinator.evaluates_cooling = True
    with patch.object(coordinator, "_async_recorded", recorded):
        await coordinator._async_seed_tracker()
    assert [item[2] for item in coordinator._tracker.starts] == [kind]


def test_marks_in_recorded_readings() -> None:
    """Standstill and downtime leave a gap, and the last value comes back."""
    readings = [(T0, 1.0), (T0 + HOUR, 2.0), (T0 + 5 * HOUR, 3.0)]
    begin, end = T0 + 2 * HOUR, T0 + 4 * HOUR
    assert cut(list(readings), begin, end) == [
        *readings[:2],
        (begin, None),
        (end, 2.0),
        readings[2],
    ]
    # Still going on: what comes later is no reading either.
    assert cut(list(readings), begin, None) == [*readings[:2], (begin, None)]
    # A new reading at the very end, and nothing known before.
    assert cut(list(readings), begin, T0 + 5 * HOUR)[-2:] == [
        (begin, None),
        readings[2],
    ]
    assert cut(list(readings), T0 - DAY, T0 - HOUR) == readings
    minutes = timedelta(minutes=5)
    assert without_downtimes(readings, [(begin, end)], minutes) == [
        *readings[:2],
        (begin, None),
        readings[2],
    ]


async def test_starts_counted_after_an_outage(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """MyUplink kept the old counter, so nobody knows the kind of these starts."""
    await setup(hass, entry)
    coordinator = entry.runtime_data
    await pass_hours(hass, freezer, 0.5, pump.poll)
    pump.set("connectivity", "off")
    await pass_hours(hass, freezer, 4, pump.poll)
    # The connection is back first, the counter follows a minute later.
    pump.set("connectivity", "on")
    await pass_hours(hass, freezer, 1 / 12, pump.poll)
    pump.set("number_of_starts", "21948.0")
    await hass.async_block_till_done()
    assert coordinator._tracker.starts[-1][1:] == (3, None)
    await pass_hours(hass, freezer, 1, pump.poll)
    pump.set("number_of_starts", "21949.0")
    await hass.async_block_till_done()
    assert coordinator._tracker.starts[-1][1:] == (1, COLD)


async def test_averages_in_the_running_integration(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
) -> None:
    """The entities use the time in which somebody saw the heat pump."""
    await setup(hass, entry)
    coordinator = entry.runtime_data
    now = dt_util.utcnow()
    tracker = coordinator._tracker
    tracker.since = tracker.classified_since = now - 10 * DAY
    tracker.starts = [(now - index * HOUR, 1, COLD) for index in range(1, 61)]
    tracker.defrosts = [now - index * HOUR for index in range(30, 0, -1)]
    priority = coordinator._priority
    priority.clear()
    priority.add(now - 10 * DAY, 30)
    priority.add(now - 8 * DAY, None)
    priority.add(now - 4 * DAY, 30)
    coordinator.async_refresh_data()
    data = coordinator.data
    assert (data.cold_per_day, data.defrosts_per_day) == (10.0, 5.0)
    assert data.monitoring.cold_per_year == 3650
    names = {row["name"]: row["value"] for row in data.checks}
    assert any("10" in text for name, text in names.items() if "Kaltstarts" in name)


async def test_cooling_stands_still_with_the_heat_pump(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The last values of an offline heat pump are no cooling."""
    register(hass, sources={"cooling_start": START_COOLING, "cooling_energy": METER})
    registry = er.async_get(hass)
    for key, entity_id in ENTITIES.items():
        if key != "start_value":
            state = hass.states.get(entity_id)
            assert state is not None
            hass.states.async_remove(entity_id)
            domain, name = entity_id.split(".")
            registry.async_get_or_create(
                domain, "myuplink", f"x-{key}", suggested_object_id=name
            )
            hass.states.async_set(entity_id, state.state, state.attributes)
    hass.states.async_set(METER, "100", {"unit_of_measurement": "kWh"})
    for key, number in {
        "nibe_avg": "25.0",
        "outdoor_raw": "28.0",
        **COOLING_DAY,
    }.items():
        pump.set(key, number)
    await setup(hass, entry)
    coordinator = entry.runtime_data
    assert coordinator._monitor.cold_source == METER
    await pass_hours(hass, freezer, 0.5, pump.poll)
    assert coordinator._cooling_tick.active
    assert coordinator._cooling_tick.cold_meter == 100
    pump.set("connectivity", "off")
    await pass_hours(hass, freezer, 1, pump.poll)
    assert not coordinator._cooling_tick.active
    assert coordinator._cooling_tick.cold_meter is None
    coordinator.async_source_renamed(METER, "sensor.new_name")
    assert coordinator._monitor.cold_source == "sensor.new_name"


async def test_recorded_details(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Recorded readings keep their unit, their kind and the standstill."""
    coordinator = await setup(hass, entry)
    states = {
        "frequency": [(0, 0.0), (60, None), (90, 40.0)],
        "compressor_status": [(0, 20.0)],
        "priority": [(0, 30.0)],
        "number_of_starts": [(0, 100.0), (60, None), (90, 101.0)],
    }

    async def recorded(key: str, _span: timedelta) -> list[State]:
        return [
            State(
                ENTITIES[key],
                "unavailable" if item is None else str(item),
                last_updated=T0 + timedelta(minutes=minute),
            )
            for minute, item in states.get(key, [])
        ]

    coordinator._frequency.clear()
    coordinator._fill(
        "frequency", coordinator._frequency, await recorded("frequency", DAY)
    )
    with patch.object(coordinator, "_async_recorded", recorded):
        await coordinator._async_seed_tracker()
    assert [item[2] for item in coordinator._tracker.starts] == [COLD]
    # A meter is no power sensor, whatever its number is.
    coordinator.entities["energy"] = "sensor.any"
    coordinator._factors["energy"] = 1.0
    coordinator.energy_kind = "power"
    meter = State("sensor.any", "5", {"unit_of_measurement": "kWh"})
    assert coordinator._reading("energy", meter) is None
    with patch(
        "custom_components.nibe_gm.coordinator_base.history"
        ".state_changes_during_period",
        return_value={},
    ) as read:
        hass.config.components.add("recorder")
        executor = AsyncMock(side_effect=lambda job, *args: job(*args))
        with patch(
            "custom_components.nibe_gm.coordinator_base.get_instance",
            return_value=SimpleNamespace(async_add_executor_job=executor),
        ):
            for key in ("flow", "energy", "outdoor_raw", "priority"):
                await coordinator._async_recorded(key, DAY)
        hass.config.components.remove("recorder")
    without_attributes = [call.args[4] for call in read.call_args_list]
    assert without_attributes == [False, False, False, True]


def test_recorded_unseen_start_is_known_to_the_monitor() -> None:
    """So a start for hot water after an outage is not rated as one from standstill."""
    monitor = Monitor()
    base = {"priority": 30, "compressor_status": 20, "frequency": 0}
    events: list[Any] = [(T0, key, float(item)) for key, item in base.items()]
    out, back = T0 + HOUR, T0 + 1.5 * HOUR
    events += [(T0, "number_of_starts", 100.0)]
    events += [(out, key, None) for key in ("number_of_starts", "frequency")]
    events += [(back, "number_of_starts", 101.0), (back, "frequency", 40.0)]
    replay(events, T0, back + HOUR, monitor=monitor, time_zone=UTC)
    (day,) = monitor.days.values()
    assert day.get("run_starts") == 1


def test_last_reading_before_a_silence_stays() -> None:
    """The compressor stopped in the very last report. That is still known."""
    history = StepHistory(15 * DAY)
    history.add(T0, 45)
    history.add(T0 + HOUR, 0)
    history.interrupt(T0 + HOUR)
    later = T0 + 2 * HOUR
    assert history.last_valid(later) == 0
    assert list(history.segments(T0 + 1.1 * HOUR, later)) == []
    # The same when the history is filled from the recorder after a reload.
    filled = StepHistory(15 * DAY)
    for moment, item in cut([(T0, 45.0), (T0 + HOUR, 0.0)], T0 + HOUR, None):
        filled.add(moment, item)
    assert filled.last_valid(later) == 0
    assert list(filled.segments(T0 + 1.1 * HOUR, later)) == []


def test_damaged_part_starts_again() -> None:
    """A list that is too short is damaged data like any other."""
    result = NibeGmCoordinator._restore_part([], lambda data: data[0], lambda: "new")
    assert result == "new"


async def test_starts_of_an_outage_with_kept_values_have_no_kind(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Their time does not count for the averages, so they must not either."""
    coordinator = await setup(hass, entry)
    pump.set("connectivity", "off")
    await pass_hours(hass, freezer, 5, pump.poll)
    pump.set("connectivity", "on")
    pump.set("number_of_starts", 21950)
    await pass_hours(hass, freezer, 1, pump.poll)
    assert [item[1:] for item in coordinator._tracker.starts] == [(5, None)]


async def test_late_source_during_an_outage(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The last value from before the outage does not count as a reading."""
    with_options(hass, entry, heat_output="sensor.heat")
    coordinator = await setup(hass, entry)
    pump.set("connectivity", "off")
    await pass_hours(hass, freezer, 1, pump.poll)
    hass.states.async_set("sensor.heat", "8", {"unit_of_measurement": "kW"})
    await pass_hours(hass, freezer, 1, pump.poll)
    assert "heat_output" in coordinator._factors
    assert coordinator._heat.last_valid(dt_util.utcnow()) is None


def test_recorded_starts_reported_after_an_outage() -> None:
    """The counter kept its value, so the starts after it have no kind."""
    base = {
        "start_value": -300,
        "heating_stop": 17,
        "outdoor_raw": 5,
        "nibe_avg": 5,
        "priority": 30,
        "compressor_status": 20,
        "defrost": 0,
        "frequency": 40,
        "number_of_starts": 100,
    }
    events: list[Any] = [(T0, key, float(item)) for key, item in base.items()]
    out, back = T0 + HOUR, T0 + 9 * HOUR
    for key, item in base.items():
        events += [(out, key, None), (back, key, float(item))]
    minute = timedelta(minutes=1)
    late = [(back + minute, "number_of_starts", 103.0)]
    result = replay(events + late, T0, back + 3 * HOUR)
    assert sum(item.starts for item in result.buckets.values()) == 0
    # A start that is reported later is a normal one.
    late = [(back + 20 * minute, "number_of_starts", 101.0)]
    result = replay(events + late, T0, back + 3 * HOUR)
    assert sum(item.starts for item in result.buckets.values()) == 1


async def test_clock_that_was_ahead(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """An outage from the future does not concern the starts of now."""
    coordinator = await setup(hass, entry)
    now = dt_util.utcnow()
    coordinator._silences = (("pump", now + DAY, now + 2 * DAY),)
    assert not coordinator.was_silent("number_of_starts", now)
    coordinator._silences = (("pump", now - DAY, now - HOUR / 12),)
    assert coordinator.was_silent("number_of_starts", now)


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


async def test_defrost_that_began_while_nobody_saw_it(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """It counts, but without a length."""
    coordinator = await setup(hass, entry)
    pump.set("defrost", "unavailable")
    await pass_hours(hass, freezer, 0.1, pump.poll)
    pump.set("defrost", "1")
    freezer.tick(120)
    pump.set("defrost", "0")
    await hass.async_block_till_done()
    assert len(coordinator._monitor.defrosts) == 1
    assert coordinator._monitor.defrost_stats(dt_util.utcnow())["longest_min"] is None


async def test_defrost_right_after_an_outage_with_old_values(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The sensor said "0" all the time, but nobody saw the heat pump."""
    coordinator = await setup(hass, entry)
    pump.set("connectivity", "off")
    await pass_hours(hass, freezer, 0.5, pump.poll)
    pump.set("connectivity", "on")
    pump.set("defrost", "1")
    freezer.tick(120)
    pump.set("defrost", "0")
    await hass.async_block_till_done()
    assert len(coordinator._monitor.defrosts) == 1
    assert coordinator._monitor.defrost_stats(dt_util.utcnow())["longest_min"] is None


def test_recorded_defrost_that_began_unseen() -> None:
    """The recorded days are evaluated the same way."""
    minute = timedelta(minutes=1)
    monitor = Monitor()
    readings = ((0, 0.0), (5, None), (10, 1.0), (12, 0.0), (60, 1.0), (66, 0.0))
    events = [(T0 + k * minute, "defrost", item) for k, item in readings]
    replay(events, T0, T0 + 90 * minute, monitor=monitor)
    assert len(monitor.defrosts) == 2
    # The first one took at least two minutes, but nobody knows how many.
    assert monitor.defrost_stats(T0 + 90 * minute)["duration_min"] == 6


async def test_starts_after_a_short_loss_of_the_counter(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The counter first shows the old number again, then the missed starts."""
    coordinator = await setup(hass, entry)
    pump.set("number_of_starts", "unavailable")
    await pass_hours(hass, freezer, 0.1, pump.poll)
    pump.set("number_of_starts", "21945.0")
    freezer.tick(60)
    pump.set("number_of_starts", "21947.0")
    await hass.async_block_till_done()
    assert [item[2] for item in coordinator._tracker.starts] == [None]
    # A while later, a start is seen again.
    await pass_hours(hass, freezer, 0.5, pump.poll)
    pump.set("number_of_starts", "21948.0")
    await hass.async_block_till_done()
    assert coordinator._tracker.starts[-1][2] is StartKind.COLD


def test_waiting_start_in_an_outage() -> None:
    """Nobody saw whether it was for cooling, so it gets no kind."""
    tracker = CompressorTracker()
    tracker.starts = [(T0, 1, None)]
    tracker.pending = [T0]
    late = T0 + timedelta(minutes=9)
    assert not tracker.resolve_pending(
        late, cooling=False, other_mode=False, unseen=True
    )
    assert tracker.pending == [T0]
    late += timedelta(minutes=2)
    assert tracker.resolve_pending(late, cooling=False, other_mode=False, unseen=True)
    assert tracker.pending == []
    assert tracker.starts == [(T0, 1, None)]


def test_recorded_readings_of_the_same_moment() -> None:
    """Their order does not depend on the order in which they were read."""
    keys = ["supply_actual", "defrost", "alarm_count", "priority", "number_of_starts"]
    events = [(T0, key, 1.0) for key in keys]
    mixed = [events[k] for k in (4, 0, 3, 1, 2)]
    assert sorted(mixed, key=_event_order) == events
    later = (T0 + timedelta(seconds=1), "outdoor_raw", 1.0)
    assert sorted([later, *events], key=_event_order) == [*events, later]


def test_defrosts_per_day_after_a_pause() -> None:
    """Only the days of the defrosts count, not older ones with readings."""
    monitor = Monitor()
    today = MORNING.date()
    old = (today - timedelta(days=30)).isoformat()
    monitor.days[old] = Day(bands={0: 86400.0})
    monitor.days[today.isoformat()] = Day(bands={0: 43200.0})
    monitor.defrosts = [Defrost(MORNING, 300.0, 1.0) for _ in range(6)]
    rows = monitor.defrost_bands(MORNING, today)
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


def test_compressor_status_survives_a_restart() -> None:
    """Otherwise a mode switch right after a restart looks like a cold start."""
    tracker = CompressorTracker()
    tracker.update_status(MORNING, 60)
    restored = CompressorTracker.from_dict(tracker.as_dict())
    assert (restored.status, restored.status_changed) == (60, MORNING)
    # The same status at the start keeps its older time.
    restored.update_status(MORNING + timedelta(hours=1), 60)
    later = MORNING + timedelta(hours=1, minutes=3)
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
            MORNING + timedelta(minutes=minute),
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


def test_first_evaluation_invents_no_defrost_after_an_outage() -> None:
    """A start counted right after the readings are back says nothing."""

    def at(minute: float) -> datetime:
        return MORNING + timedelta(minutes=minute)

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
    replay(events, MORNING, at(120), monitor=monitor, time_zone=UTC)
    assert monitor.defrosts == []


def test_last_reading_before_a_crash_stays() -> None:
    """Without it, a start right before the crash would be missing."""
    crash = T0 + timedelta(hours=1)
    marked = without_downtimes(
        iter([(T0, 0.0), (crash, 45.0)]),
        [(T0 + timedelta(minutes=50), T0 + timedelta(hours=3))],
        timedelta(minutes=5),
    )
    assert marked == [(T0, 0.0), (crash, 45.0), (crash + timedelta(minutes=1), None)]


def test_only_days_with_readings_count() -> None:
    """The recorder may know nothing about most of the last days."""
    monitor = Monitor()
    monitor.days = {"d1": Day(), "d2": Day({"run_s": 60.0}), "d3": Day(gm_min=-60.0)}
    assert monitor.days_recorded == 2


def test_history_window_with_a_local_start() -> None:
    """Only the window counts, also if it begins at a local midnight."""
    history = StepHistory(timedelta(days=15))
    base = datetime(2026, 12, 1, tzinfo=UTC)
    for hour in range(240):
        history.add(base + timedelta(hours=hour), None if hour % 7 == 0 else hour)
    start = datetime(2026, 12, 5, tzinfo=ZoneInfo("Europe/Berlin"))
    end = base + timedelta(hours=98, minutes=30)
    # 23:00 UTC of the day before is hour 95.
    assert list(history.segments(start, end)) == [
        (base + timedelta(hours=95), base + timedelta(hours=96), 95),
        (base + timedelta(hours=96), base + timedelta(hours=97), 96),
        (base + timedelta(hours=97), base + timedelta(hours=98), 97),
    ]
    assert history.values(start, end) == [95, 96, 97]
