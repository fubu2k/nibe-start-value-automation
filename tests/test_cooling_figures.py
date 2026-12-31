"""Figures for cooling: starts, runs, stops at the limit, energy and dew point."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.nibe_gm.const import DEFAULT_OPTIONS, DOMAIN
from custom_components.nibe_gm.cooling import CoolingRuns, RunEvent, dew_point
from custom_components.nibe_gm.diagnostics import async_get_config_entry_diagnostics
from custom_components.nibe_gm.history import CompressorTracker, StartKind
from custom_components.nibe_gm.logic import Settings
from custom_components.nibe_gm.monitor import CoolingTick, Day, Monitor
from custom_components.nibe_gm.sensor import COOLING_SENSORS

from .conftest import START, HeatPump
from .test_control import entity_id, setup, value
from .test_cooling import (
    COOLING_DAY,
    START_COOLING,
    TARGETS,
    change_options,
    register,
    with_options,
)
from .test_safety import minutes

T0 = datetime(2027, 7, 1, 12, 0, tzinfo=UTC)
MINUTE = timedelta(minutes=1)
METER = "sensor.wp_energy"
COLD = "sensor.wp_cooling_energy"
HUMIDITY = "sensor.bad_feuchte"
ROOM = "sensor.bad_temperatur"
KEYS = {item.key for item in COOLING_SENSORS}


# --- Without Home Assistant ----------------------------------------------------


def run(runs: CoolingRuns, minute: float, **changes: Any) -> RunEvent | None:
    """Report one reading of a cooling run."""
    values: dict[str, Any] = {
        "cooling": True,
        "compressor": True,
        "switched": False,
        "supply": 19.0,
        "supply_min": 18.0,
    }
    return runs.update(T0 + minute * MINUTE, **{**values, **changes})


def test_run_starts_and_ends() -> None:
    """A run lasts until the compressor stops, also if the detection drops out."""
    runs = CoolingRuns()
    assert run(runs, 0, compressor=False) is None
    assert run(runs, 1) is RunEvent.STARTED
    assert run(runs, 2) is None
    assert run(runs, 3, cooling=False) is None
    assert run(runs, 4, cooling=None) is None
    assert runs.running
    assert run(runs, 5, compressor=False) is RunEvent.ENDED
    assert not runs.running
    assert run(runs, 6, compressor=False) is None
    # Without cooling, a running compressor starts no run.
    assert run(runs, 7, cooling=False) is None
    assert run(runs, 8, cooling=None) is None


@pytest.mark.parametrize(
    ("supply", "event"),
    [(18.0, RunEvent.ABORTED), (18.3, RunEvent.ABORTED), (18.4, RunEvent.ENDED)],
)
def test_stop_at_the_limit(supply: float, event: RunEvent) -> None:
    """At most 0.3 K above the minimum supply temperature is a stop at the limit."""
    runs = CoolingRuns()
    run(runs, 0, compressor=False)
    run(runs, 1)
    run(runs, 10, supply=supply)
    # After the stop the supply warms up at once. That reading does not count.
    assert run(runs, 11, compressor=False, supply=21.0) is event


def test_stop_at_the_limit_details() -> None:
    """Only the last minutes count, and a switch to hot water is no stop."""
    runs = CoolingRuns()
    run(runs, 0, compressor=False)
    run(runs, 1, supply=18.1)
    run(runs, 10, supply=19.5)
    assert run(runs, 11, compressor=False) is RunEvent.ENDED

    run(runs, 20, supply=18.1)
    assert run(runs, 21, switched=True) is RunEvent.ENDED
    # While the heat pump makes hot water, no run starts.
    assert run(runs, 22, switched=True) is None

    # Another minimum supply temperature moves the limit.
    run(runs, 30, switched=False, supply=19.2)
    assert run(runs, 31, compressor=False, supply_min=19.0) is RunEvent.ABORTED
    # Without a supply reading nothing can be said.
    run(runs, 40, supply=None)
    assert run(runs, 41, compressor=False, supply=None) is RunEvent.ENDED


def test_run_already_going_has_no_start() -> None:
    """A run that is going at the first look ends, but was not seen to start."""
    runs = CoolingRuns()
    assert run(runs, 0, supply=18.2) is None
    assert runs.running
    assert run(runs, 1, compressor=False) is RunEvent.ABORTED
    assert run(runs, 2) is RunEvent.STARTED


def test_missing_reading_is_no_stop() -> None:
    """While the reading of the compressor is missing, a run neither ends nor starts."""
    runs = CoolingRuns()
    # Unknown at the first look: the run that shows up later was not seen to start.
    assert run(runs, 0, compressor=None) is None
    assert not runs.known
    assert run(runs, 1, supply=18.2) is None
    assert runs.running
    assert run(runs, 2, compressor=None, supply=18.2) is None
    assert run(runs, 3, supply=18.2) is None
    assert runs.running
    assert run(runs, 4, compressor=False) is RunEvent.ABORTED

    # After 30 minutes without a reading, nobody knows what became of the run.
    assert run(runs, 5) is RunEvent.STARTED
    assert run(runs, 6, compressor=None) is None
    assert run(runs, 40) is None
    assert runs.running
    assert run(runs, 41, compressor=False) is RunEvent.ENDED
    assert run(runs, 42) is RunEvent.STARTED


def test_dew_point() -> None:
    """The dew point follows the Magnus formula. Odd readings give nothing."""
    assert dew_point(25.0, 60.0) == pytest.approx(16.7, abs=0.05)
    assert dew_point(20.0, 100.0) == pytest.approx(20.0, abs=0.01)
    assert dew_point(22.0, 40.0) == pytest.approx(7.8, abs=0.05)
    for temperature, humidity in (
        (None, 50.0),
        (22.0, None),
        (22.0, 0.0),
        (22.0, 101.0),
        (80.0, 50.0),
        (-60.0, 50.0),
    ):
        assert dew_point(temperature, humidity) is None


def count(tracker: CompressorTracker, kind: StartKind | None = None) -> int:
    """Return the starts of a kind since the beginning."""
    return tracker.count_starts(T0 - MINUTE, kind)


def test_cooling_starts_are_not_cold_starts() -> None:
    """While the heat pump cools, a cold start is a cooling start."""
    tracker = CompressorTracker()
    tracker.update_count(T0, 100, classify=True)
    tracker.update_count(T0 + MINUTE, 101, classify=True, cooling=True)
    assert count(tracker, StartKind.COOLING) == 1
    assert count(tracker, StartKind.COLD) == 0
    assert count(tracker) == 1
    # Without the evaluation of cooling everything stays a cold start.
    tracker.update_count(T0 + 2 * MINUTE, 102, classify=True)
    assert count(tracker, StartKind.COLD) == 1
    # A start right after a defrost keeps its kind, also while cooling.
    tracker.update_defrost(T0 + 3 * MINUTE, 0.0)
    tracker.update_defrost(T0 + 4 * MINUTE, 1.0)
    tracker.update_count(T0 + 5 * MINUTE, 103, classify=True, cooling=True)
    assert count(tracker, StartKind.AFTER_DEFROST) == 1
    assert count(tracker, StartKind.COOLING) == 1

    restored = CompressorTracker.from_dict(tracker.as_dict())
    assert restored.starts == tracker.starts


def test_start_waits_for_its_kind() -> None:
    """A start that could be cooling waits, so that no counter goes down again."""
    tracker = CompressorTracker()
    tracker.update_count(T0, 100, classify=True)
    for step, minute in enumerate((1, 2, 3), start=1):
        tracker.update_count(
            T0 + minute * MINUTE, 100 + step, classify=True, cooling=False
        )
    assert count(tracker) == 3
    assert count(tracker, StartKind.COLD) == count(tracker, StartKind.COOLING) == 0

    # Nothing has shown up yet.
    assert not tracker.resolve_pending(T0 + 3 * MINUTE, cooling=False, other_mode=False)
    # Hot water after 90 seconds: the two older starts are cold starts.
    assert tracker.resolve_pending(T0 + 3.5 * MINUTE, cooling=False, other_mode=True)
    assert count(tracker, StartKind.COLD) == 2
    assert tracker.pending == [T0 + 3 * MINUTE]
    # A cooling run: the last one belongs to cooling.
    assert tracker.resolve_pending(T0 + 4 * MINUTE, cooling=True, other_mode=False)
    assert count(tracker, StartKind.COOLING) == 1
    assert count(tracker, StartKind.COLD) == 2
    assert not tracker.resolve_pending(T0 + 5 * MINUTE, cooling=True, other_mode=False)

    # Nothing shows up within 10 minutes: a cold start.
    tracker.update_count(T0 + 10 * MINUTE, 104, classify=True, cooling=False)
    assert not tracker.resolve_pending(
        T0 + 19 * MINUTE, cooling=False, other_mode=False
    )
    assert tracker.resolve_pending(T0 + 20 * MINUTE, cooling=False, other_mode=False)
    assert count(tracker, StartKind.COLD) == 3
    # Starts after an outage have no kind and never get one.
    tracker.update_count(T0 + 30 * MINUTE, 105, classify=False, cooling=False)
    tracker.update_count(T0 + 31 * MINUTE, 106, classify=True, cooling=False)
    assert tracker.resolve_pending(T0 + 32 * MINUTE, cooling=True, other_mode=False)
    assert count(tracker, StartKind.COOLING) == 2
    assert count(tracker) == 6
    # Up to "end": only the starts of one day.
    assert tracker.count_starts(T0, StartKind.COLD, T0 + 3 * MINUTE) == 2


def test_unseen_run_in_cooling_mode() -> None:
    """A run that was over before myUplink reported it still is a cooling start."""
    tracker = CompressorTracker()
    tracker.update_count(T0, 100, classify=True)
    tracker.update_count(T0 + MINUTE, 101, classify=True, cooling=False)

    def resolve(minute: float, *, other_mode: bool = False) -> bool:
        return tracker.resolve_pending(
            T0 + minute * MINUTE, cooling=False, other_mode=other_mode, detected=True
        )

    # The readings need 90 seconds to settle.
    assert not resolve(2)
    assert resolve(2.5)
    assert count(tracker, StartKind.COOLING) == 1

    # Hot water wins: such a start stays a cold start.
    tracker.update_count(T0 + 5 * MINUTE, 102, classify=True, cooling=False)
    assert resolve(7, other_mode=True)
    assert count(tracker, StartKind.COLD) == 1
    assert count(tracker, StartKind.COOLING) == 1


def test_new_messages_stay_off_without_a_saved_choice() -> None:
    """A setup from before 1.6 has no saved choice of push messages."""
    old = {key: item for key, item in DEFAULT_OPTIONS.items() if key != "alerts"}
    assert "dew_point" not in Settings.from_options(old).alerts
    assert "defrost" in Settings.from_options(old).alerts
    assert "dew_point" in Settings.from_options(DEFAULT_OPTIONS).alerts
    assert Settings.from_options({**old, "alerts": []}).alerts == frozenset()


SUMMER = {
    "outdoor_raw": 28.0,
    "priority": 60.0,
    "frequency": 40.0,
    "supply_actual": 19.0,
    "return_line": 22.0,
    "flow": 12.0,
    "heat_output": 0.0,
    "room": 24.0,
}


# What the code of version 1.16.0 gives for "summer_day": cooling counts as idle.
EXPECTED_1_16 = {
    "outdoor": 100800.0,
    "outdoor_s": 3600.0,
    "energy": 1.0,
    "energy_s": 3600.0,
    "room": 86400.0,
    "room_s": 3600.0,
    "hw_runtime": 1800.0,
    "hw_energy": 0.5,
    "hw_charges": 1.0,
}
EXPECTED_COP_1_16 = {
    ("2027-07", 27, "idle"): [0.0, 0.5],
    ("2027-07", 27, "hot_water"): [0.0, 0.5],
}


def summer_day(monitor: Monitor, *, cooling: bool) -> None:
    """Feed one warm day: 30 minutes of cooling, then 30 minutes of hot water."""
    monitor.energy_kind = "energy"
    local = T0.astimezone()
    for minute in range(61):
        cools = minute <= 30
        readings: dict[str, float | None] = {
            **SUMMER,
            "priority": 60.0 if cools else 20.0,
            "energy": 1000 + minute / 60,
        }
        tick = CoolingTick(active=cools, running=cools, cold_meter=500 + minute // 15)
        monitor.tick(
            T0 + minute * MINUTE,
            local + minute * MINUTE,
            readings,
            55.0,
            cooling=tick if cooling else None,
        )


def test_monitor_sums_for_cooling() -> None:
    """Runtime, electricity, cooling energy and the means of a cooling run."""
    monitor = Monitor()
    summer_day(monitor, cooling=True)
    (day,) = monitor.days.values()
    assert day.get("cool_runtime") == 30 * 60
    assert day.get("cool_energy") == pytest.approx(0.5)
    assert day.get("hw_energy") == pytest.approx(0.5)
    # The counter counts in whole kWh: 4 steps in an hour.
    assert day.get("cool_cold") == 4
    assert day.get("cool_frequency") / day.get("cool_frequency_s") == 40
    assert day.get("cool_flow") / day.get("cool_flow_s") == 12
    # The spread counts once the run has settled for 5 minutes: return minus supply.
    assert day.get("cool_spread_s") == 24 * 60
    assert day.get("cool_spread") / day.get("cool_spread_s") == pytest.approx(3.0)
    # Cooling is no heating: no spread and no flow for heating, no performance.
    assert day.get("spread_s") == day.get("flow_s") == 0
    assert {key[2] for key in monitor.cop} == {"hot_water"}

    # A gap in the readings starts the settling again. The counter went on, but
    # what it counted in between stays out of the performance factor.
    late = T0 + timedelta(hours=3)
    tick = CoolingTick(active=True, running=True, cold_meter=510)
    monitor.tick(late, late.astimezone(), dict(SUMMER), 55.0, cooling=tick)
    assert monitor.cooling_since is None
    assert day.get("cool_runtime") == 30 * 60
    assert day.get("cool_cold") == 10
    assert day.get("cool_cold_alone") == 6
    # A counter that jumps or runs backwards is ignored.
    for step, meter in enumerate((400.0, 1000.0, None), start=1):
        moment = late + step * MINUTE
        tick = CoolingTick(active=False, running=False, cold_meter=meter)
        monitor.tick(moment, moment.astimezone(), dict(SUMMER), 55.0, cooling=tick)
    assert day.get("cool_cold") == 10


def test_same_values_without_cooling() -> None:
    """The same readings without cooling give what version 1.16 gave."""
    monitor = Monitor()
    summer_day(monitor, cooling=False)
    (day,) = monitor.days.values()
    # These numbers come from the code of version 1.16.0 with the same readings.
    # Added in 1.20: the time in which starts are followed
    new = {"run_s", "run_starts", "hw_starts", "hw_soon"}
    before = {key: item for key, item in day.values.items() if key not in new}
    assert before == pytest.approx(EXPECTED_1_16)
    assert set(monitor.cop) == set(EXPECTED_COP_1_16)
    for key, sums in EXPECTED_COP_1_16.items():
        assert monitor.cop[key] == pytest.approx(sums)
    assert not [key for key in day.values if key.startswith("cool_")]
    assert monitor.last_cold is None

    # With cooling, only the values for cooling are new. The others are equal,
    # except for the performance: cooling makes no heat.
    cooled = Monitor()
    summer_day(cooled, cooling=True)
    (other,) = cooled.days.values()
    assert {
        key: item for key, item in other.values.items() if not key.startswith("cool_")
    } == pytest.approx(day.values)


def full_day(mean: float, **sums: float) -> Day:
    """Return a complete day with a mean outdoor temperature."""
    return Day(
        values={"outdoor": mean * 86400, "outdoor_s": 86400, "energy_s": 86400, **sums}
    )


def test_cooling_degree_days() -> None:
    """Eurostat: the mean minus 21 °C, only on days with a mean of 24 °C or more."""
    assert full_day(26.0).cooling_degree_days == pytest.approx(5.0)
    assert full_day(24.0).cooling_degree_days == pytest.approx(3.0)
    assert full_day(23.9).cooling_degree_days == 0
    assert full_day(5.0).cooling_degree_days == 0
    assert Day().cooling_degree_days is None
    half = Day(values={"outdoor": 26.0 * 40000, "outdoor_s": 40000})
    assert half.cooling_degree_days is None


def test_cooling_electricity_is_no_heating_electricity() -> None:
    """Electricity for cooling no longer counts per heating degree day."""
    monitor = Monitor(
        days={
            "2027-05-01": full_day(10.0, energy=12.0, hw_energy=2.0),
            "2027-05-02": full_day(26.0, energy=6.0, hw_energy=1.0, cool_energy=4.0),
        }
    )
    (row,) = monitor.months(cooling=True)
    assert row["kwh"] == 18.0
    # 18 kWh minus 3 kWh hot water minus 4 kWh cooling, on 10 degree days
    assert row["heating_kwh"] == 11.0
    assert row["kwh_per_kd"] == 1.1
    assert row["cooling_kwh"] == 4.0
    assert row["cooling_degree_days"] == 5.0
    assert row["cold_kwh"] == 0.0
    # Days without readings for most of the day count for nothing, as before.
    monitor.days["2027-05-03"] = Day(values={"energy": 9.0, "cool_cold": 3.0})
    assert monitor.months(cooling=True) == [row]

    # Without cooling the same days give the old columns and the old values.
    monitor.days["2027-05-02"].values.pop("cool_energy")
    (row,) = monitor.months()
    assert row["heating_kwh"] == 15.0
    assert row["kwh_per_kd"] == 1.5
    assert not [key for key in row if "cool" in key or "cold" in key]


def test_cooling_runtime_between() -> None:
    """Of the first day only the share after the start counts."""
    monitor = Monitor(
        days={
            "2027-07-01": Day(values={"cool_runtime": 3600.0}),
            "2027-07-02": Day(values={"cool_runtime": 1800.0}),
        }
    )
    start = datetime(2027, 7, 1, 18, 0, tzinfo=UTC)
    end = datetime(2027, 7, 2, 9, 0, tzinfo=UTC)
    assert monitor.cooling_runtime(start, end) == pytest.approx(900 + 1800)
    assert monitor.cooling_runtime(end, end) == pytest.approx(1800 * 15 / 24)
    assert monitor.cooling_runtime(end + timedelta(days=1), end) == 0

    monitor.cooling_run(start, started=True, ended=True, aborted=False)
    monitor.cooling_run(end, started=False, ended=True, aborted=True)
    assert monitor.days["2027-07-01"].get("cool_runs") == 1
    assert monitor.days["2027-07-01"].get("cool_aborts") == 0
    assert monitor.days["2027-07-02"].get("cool_ends") == 1
    assert monitor.days["2027-07-02"].get("cool_aborts") == 1
    assert Monitor.from_dict(monitor.as_dict()).days == monitor.days


def test_every_figure_has_long_term_statistics() -> None:
    """Each sensor for cooling has a state class and a unique key."""
    assert len(KEYS) == len(COOLING_SENSORS) == 16
    for description in COOLING_SENSORS:
        assert description.state_class is not None, description.key
    settings = Settings.from_options(DEFAULT_OPTIONS)
    assert settings.cooling_runtime_good == 60
    assert settings.cooling_starts_max == 10
    assert settings.cooling_flow_min == 9.0
    assert settings.cooling_supply_min == 18.0


# --- In Home Assistant --------------------------------------------------------


def figures(hass: HomeAssistant, entry: MockConfigEntry) -> dict[str, str]:
    """Return the states of the sensors for cooling that exist."""
    registry = er.async_get(hass)
    result: dict[str, str] = {}
    for key in KEYS:
        entity = registry.async_get_entity_id(
            "sensor", DOMAIN, f"{entry.entry_id}_{key}"
        )
        if entity and (state := hass.states.get(entity)):
            result[key] = state.state
    return result


async def warm_day(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Simulate a start, 40 minutes of cooling and a stop at 18.2 °C supply.

    The compressor uses 1.5 kW and the counter of the cooling energy goes up by
    3 kWh.
    """
    hass.states.async_set(METER, "100.0", {"unit_of_measurement": "kWh"})
    hass.states.async_set(COLD, "5000", {"unit_of_measurement": "kWh"})
    with_options(hass, entry, energy=METER)
    pump.set("nibe_avg", "25.0")
    pump.set("outdoor_raw", "28.0")
    pump.set("flow", "12.0")
    await setup(hass, entry)
    await minutes(hass, freezer, 2)

    pump.set("number_of_starts", "21946.0")
    await hass.async_block_till_done()
    for key, item in COOLING_DAY.items():
        pump.set(key, item)
    await hass.async_block_till_done()
    for minute in range(1, 41):
        freezer.tick(60)
        hass.states.async_set(
            METER, str(100 + 1.5 * minute / 60), {"unit_of_measurement": "kWh"}
        )
        if minute % 10 == 0:
            hass.states.async_set(
                COLD, str(5000 + minute // 10), {"unit_of_measurement": "kWh"}
            )
        if minute == 38:
            pump.set("supply_actual", "18.2")
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
    for key, item in {
        "frequency": "0",
        "compressor_status": "20.0",
        "priority": "10.0",
        "supply_actual": "21.0",
    }.items():
        pump.set(key, item)
    await minutes(hass, freezer, 2)


async def test_figures_of_a_cooling_run(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """One cooling run gives its start, its runtime and a stop at the limit."""
    register(hass, sources={"cooling_start": START_COOLING, "cooling_energy": COLD})
    await warm_day(hass, pump, entry, freezer)
    assert entry.runtime_data.evaluates_cooling

    assert figures(hass, entry) == {
        "cooling_starts_today": "1",
        "cooling_runtime_today": "0.67",
        "cooling_runtime_per_start_today": "40",
        "cooling_runtime_per_start": "40",
        "cooling_aborts_today": "1",
        "cooling_abort_share": "100",
        "cooling_spread_today": "3.1",
        "cooling_flow_today": "12.0",
        "cooling_frequency_today": "40.0",
        "cooling_cold_today": "4.0",
        "cooling_electricity_today": "1.0",
        "cooling_performance": "4.0",
        # The day before was filled from the recorded 28 °C: 28 minus 21.
        "cooling_degree_days": "7.0",
        "cooling_supply_min": "18.0",
    }
    # The start belongs to cooling, not to the cold starts.
    assert value(hass, entry, "starts_today") == "1"
    assert value(hass, entry, "cold_today") == "0"
    assert value(hass, entry, "runtime_per_start_today") == "unknown"
    # The months get their columns for cooling. They only count complete days.
    month = entry.runtime_data.data.monitoring.months[0]
    assert month["cooling_kwh"] == month["cold_kwh"] == 0.0
    assert month["cooling_degree_days"] > 0

    # The targets are our own and shown as attributes.
    def attributes(key: str) -> dict[str, Any]:
        state = hass.states.get(entity_id(hass, entry, "sensor", key))
        assert state is not None
        return dict(state.attributes)

    assert attributes("cooling_starts_today")["own_target_max"] == 10
    assert attributes("cooling_runtime_per_start")["own_target_min"] == 60
    assert attributes("cooling_flow_today")["minimum"] == 9.0
    assert "minimum" not in attributes("cooling_spread_today")
    for key in KEYS & set(figures(hass, entry)):
        assert "state_class" in attributes(key), key

    # A new target from the form arrives at the sensor.
    await change_options(hass, entry, cooling_runtime_good=45)
    assert attributes("cooling_runtime_per_start")["own_target_min"] == 45
    # The figures of the day survive the reload.
    assert figures(hass, entry)["cooling_aborts_today"] == "1"
    assert figures(hass, entry)["cooling_runtime_per_start"] == "40"


@pytest.mark.parametrize("case", ["no_entity", "off"])
async def test_same_readings_without_cooling(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    case: str,
) -> None:
    """Without cooling, the same day counts as before: a cold start, no figures."""
    if case == "off":
        register(hass, sources={"cooling_start": START_COOLING, "cooling_energy": COLD})
        with_options(hass, entry, cooling="off", humidity=HUMIDITY, dew_room=ROOM)
    await warm_day(hass, pump, entry, freezer)
    coordinator = entry.runtime_data
    assert not coordinator.evaluates_cooling
    assert coordinator.dew_sources == {}

    assert figures(hass, entry) == {}
    assert value(hass, entry, "starts_today") == "1"
    assert value(hass, entry, "cold_today") == "1"
    # This sensor shows hours: 40 minutes.
    assert float(value(hass, entry, "runtime_per_start_today")) * 60 == pytest.approx(
        40
    )
    for day in coordinator._monitor.days.values():
        assert not [key for key in day.values if key.startswith("cool_")]
    for month in coordinator.data.monitoring.months:
        assert not [key for key in month if "cool" in key or "cold" in key]
    assert coordinator.data.monitoring.cooling.starts_today is None
    assert coordinator._tracker.pending == []


async def test_short_runs_come_from_the_start_counter(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Runs that are over between two readings still count, by the counter."""
    register(hass)
    pump.set("nibe_avg", "25.0")
    await setup(hass, entry)
    await minutes(hass, freezer, 1)

    # Two starts, but myUplink only shows the second run.
    pump.set("number_of_starts", "21946.0")
    await minutes(hass, freezer, 2)
    pump.set("number_of_starts", "21947.0")
    assert value(hass, entry, "cold_today") == "0"
    for key, item in COOLING_DAY.items():
        pump.set(key, item)
    await minutes(hass, freezer, 4)
    assert figures(hass, entry)["cooling_starts_today"] == "2"
    assert figures(hass, entry)["cooling_runtime_per_start_today"] == "2"
    assert value(hass, entry, "cold_today") == "0"
    assert value(hass, entry, "starts_today") == "2"
    # A start that is counted late, while the run is going, belongs to it.
    pump.set("number_of_starts", "21948.0")
    await hass.async_block_till_done()
    assert figures(hass, entry)["cooling_starts_today"] == "3"
    assert value(hass, entry, "cold_today") == "0"

    # The run goes on into hot water: it ends, but not at the limit.
    pump.set("priority", "20.0")
    await minutes(hass, freezer, 1)
    assert figures(hass, entry)["cooling_aborts_today"] == "0"
    assert figures(hass, entry)["cooling_abort_share"] == "0"

    # A start for hot water on a warm day stays a cold start.
    pump.set("frequency", "0")
    pump.set("compressor_status", "20.0")
    await minutes(hass, freezer, 12)
    pump.set("number_of_starts", "21949.0")
    await minutes(hass, freezer, 2)
    assert value(hass, entry, "cold_today") == "1"
    assert figures(hass, entry)["cooling_starts_today"] == "3"
    # The runtime per cold start leaves the cooling runs out: of 6 minutes of
    # compressor runtime, 1 minute was hot water.
    coordinator = entry.runtime_data
    assert coordinator._tracker.classified_since is not None
    coordinator._tracker.classified_since -= timedelta(days=3)
    coordinator.async_refresh_data()
    await hass.async_block_till_done()
    for key in ("runtime_per_start_today", "runtime_per_start"):
        assert float(value(hass, entry, key)) * 60 == pytest.approx(1), key

    # Without the start counter, the runs that were seen count.
    entry.runtime_data._tracker.starts.clear()
    entry.runtime_data.async_refresh_data()
    await hass.async_block_till_done()
    assert figures(hass, entry)["cooling_starts_today"] == "1"


async def test_dew_point_sensors_and_push(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """With humidity and temperature of a room, the dew point is watched."""
    sent: list[dict[str, Any]] = []
    hass.services.async_register("notify", "phone", lambda call: sent.append(call.data))
    register(hass)
    hass.states.async_set(HUMIDITY, "60", {"unit_of_measurement": "%"})
    hass.states.async_set(ROOM, "77.0", {"unit_of_measurement": "°F"})
    with_options(
        hass,
        entry,
        humidity=HUMIDITY,
        dew_room=ROOM,
        notify_actions=[
            {
                "action": "notify.phone",
                "data": {"title": "{{ title }}", "message": "{{ message }}"},
            }
        ],
    )
    for key, item in {**COOLING_DAY, "supply_actual": "18.0"}.items():
        pump.set(key, item)
    await setup(hass, entry)
    # 77 °F are 25 °C. At 60 % the dew point is 16.7 °C.
    assert figures(hass, entry)["dew_point"] == "16.7"
    assert figures(hass, entry)["dew_point_margin"] == "1.3"

    # New setups get the message. It comes after 10 minutes, once.
    assert "dew_point" in entry.runtime_data.settings.alerts
    await minutes(hass, freezer, 9)
    assert sent == []
    await minutes(hass, freezer, 3)
    assert len(sent) == 1
    assert sent[0]["title"] == "💧 Nibe: Taupunkt zu nah"
    assert "1,3 K" in sent[0]["message"]
    assert "Menü 1.9.3.2" in sent[0]["message"]
    await minutes(hass, freezer, 15)
    assert len(sent) == 1

    # Drier air: fine again. A sensor that fails gives no value and no message.
    hass.states.async_set(HUMIDITY, "40", {"unit_of_measurement": "%"})
    await hass.async_block_till_done()
    assert figures(hass, entry)["dew_point_margin"] == "7.5"
    hass.states.async_set(HUMIDITY, "unavailable")
    await minutes(hass, freezer, 12)
    assert figures(hass, entry)["dew_point"] == "unknown"
    assert figures(hass, entry)["dew_point_margin"] == "unknown"
    assert len(sent) == 1

    # Not while the heat pump does not cool.
    hass.states.async_set(HUMIDITY, "60", {"unit_of_measurement": "%"})
    pump.set("priority", "10.0")
    pump.set("frequency", "0")
    await minutes(hass, freezer, 15)
    assert figures(hass, entry)["dew_point_margin"] == "1.3"
    assert len(sent) == 1


async def test_dew_point_push_is_off_for_existing_setups(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A setup from before 1.17 has its saved choice of messages without it."""
    sent: list[dict[str, Any]] = []
    hass.services.async_register("notify", "phone", lambda call: sent.append(call.data))
    register(hass)
    hass.states.async_set(HUMIDITY, "60")
    hass.states.async_set(ROOM, "25.0")
    before = [alert for alert in entry.options["alerts"] if alert != "dew_point"]
    with_options(
        hass,
        entry,
        humidity=HUMIDITY,
        dew_room=ROOM,
        alerts=before,
        notify_actions=[{"action": "notify.phone", "data": {"message": "x"}}],
    )
    for key, item in {**COOLING_DAY, "supply_actual": "18.0"}.items():
        pump.set(key, item)
    await setup(hass, entry)
    assert figures(hass, entry)["dew_point_margin"] == "1.3"
    await minutes(hass, freezer, 15)
    assert sent == []


async def test_dew_point_needs_both_sensors(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """One sensor alone gives no dew point, and the form says so."""
    register(hass)
    hass.states.async_set(HUMIDITY, "60")
    hass.states.async_set(ROOM, "25.0")
    with_options(hass, entry, humidity=HUMIDITY)
    await setup(hass, entry)
    assert entry.runtime_data.dew_sources == {}
    assert not {"dew_point", "dew_point_margin"} & set(figures(hass, entry))

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "cooling"}
    )
    form = {"cooling": "auto", "cooling_supply_min": 18.0, **TARGETS}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**form, "cooling_start": START_COOLING, "dew_room": ROOM}
    )
    assert result["errors"] == {"base": "dew_point_sources"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            **form,
            "cooling_start": START_COOLING,
            "cooling_starts_max": 8,
            "humidity": HUMIDITY,
            "dew_room": ROOM,
        },
    )
    await hass.async_block_till_done()
    assert entry.options["cooling_starts_max"] == 8
    assert entry.options["cooling_start"] == START_COOLING
    assert entry.runtime_data.dew_sources == {"humidity": HUMIDITY, "dew_room": ROOM}
    assert figures(hass, entry)["dew_point"] == "16.7"

    # Cleared fields are gone, and so are the sensors.
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "cooling"}
    )
    await hass.config_entries.options.async_configure(
        result["flow_id"], {**form, "cooling_start": START_COOLING}
    )
    await hass.async_block_till_done()
    assert entry.options["humidity"] is None
    assert entry.runtime_data.dew_sources == {}
    assert "dew_point" not in figures(hass, entry)


async def test_cooling_energy_source_turned_off(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Without its counter, the sensor for the cooling energy is unavailable."""
    register(hass, sources={"cooling_start": START_COOLING, "cooling_energy": COLD})
    hass.states.async_set(COLD, "5000", {"unit_of_measurement": "MWh"})
    with_options(hass, entry, cooling_energy=COLD)
    coordinator = await setup(hass, entry)
    assert figures(hass, entry)["cooling_cold_today"] == "0.0"
    assert coordinator._cold_meter() == 5_000_000
    # A counter without a unit is taken as kWh, one with a wrong unit is ignored.
    hass.states.async_set(COLD, "5000")
    assert coordinator._cold_meter() == 5000
    hass.states.async_set(COLD, "5000", {"unit_of_measurement": "°C"})
    assert coordinator._cold_meter() is None
    hass.states.async_set(COLD, "unknown")
    assert coordinator._cold_meter() is None

    er.async_get(hass).async_update_entity(
        COLD, disabled_by=er.RegistryEntryDisabler.USER
    )
    hass.states.async_remove(COLD)
    coordinator.async_update_listeners()
    await hass.async_block_till_done()
    assert figures(hass, entry)["cooling_cold_today"] == "unavailable"
    assert figures(hass, entry)["cooling_starts_today"] == "0"


async def test_cooling_permitted_only_in_the_diagnostics(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Parameter 48241 is shown in the diagnostics and used nowhere else."""
    register(hass)
    await setup(hass, entry)
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["cooling_permitted"] is None
    assert diagnostics["dew_sources"] == {}
    assert diagnostics["data"]["monitoring"]["cooling"]["starts_today"] == 0

    registry = er.async_get(hass)
    permitted = registry.async_get_or_create(
        "sensor",
        "myuplink",
        "pump-48241",
        suggested_object_id="wp_cooling_permitted",
        device_id=registry.async_get(START).device_id,
        disabled_by=er.RegistryEntryDisabler.INTEGRATION,
    )
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["cooling_permitted"] == "disabled"
    registry.async_update_entity(permitted.entity_id, disabled_by=None)
    hass.states.async_set(permitted.entity_id, "0")
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["cooling_permitted"] == "0"
    assert permitted.entity_id not in entry.runtime_data.cooling_sources.values()
    assert permitted.entity_id not in entry.runtime_data.cooling_watched


async def test_unseen_run_and_missing_readings(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A run nobody saw is a cooling start, and an outage is no stop."""
    register(hass)
    pump.set("nibe_avg", "25.0")
    pump.set("priority", "60.0")
    await setup(hass, entry)
    await minutes(hass, freezer, 1)

    # Cooling mode, the compressor is off at every reading, the counter moves.
    pump.set("number_of_starts", "21946.0")
    await minutes(hass, freezer, 3)
    assert figures(hass, entry)["cooling_starts_today"] == "1"
    assert value(hass, entry, "cold_today") == "0"
    await minutes(hass, freezer, 12)
    assert value(hass, entry, "cold_today") == "0"

    # A run at the limit. myUplink loses the frequency for a moment.
    pump.set("number_of_starts", "21947.0")
    for key, item in {**COOLING_DAY, "supply_actual": "18.2"}.items():
        pump.set(key, item)
    await minutes(hass, freezer, 5)
    pump.set("frequency", "unavailable")
    await minutes(hass, freezer, 2)
    pump.set("frequency", "40")
    await minutes(hass, freezer, 3)
    assert figures(hass, entry)["cooling_starts_today"] == "2"
    assert figures(hass, entry)["cooling_aborts_today"] == "0"
    assert figures(hass, entry)["cooling_abort_share"] == "unknown"
    # 10 minutes of the run, the 2 minutes without a reading are not counted.
    assert float(figures(hass, entry)["cooling_runtime_today"]) == pytest.approx(
        8 / 60, abs=0.02
    )

    pump.set("frequency", "0")
    await minutes(hass, freezer, 1)
    assert figures(hass, entry)["cooling_aborts_today"] == "1"
    assert figures(hass, entry)["cooling_abort_share"] == "100"
