"""Performance factors and electricity, also after outages."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from time import process_time

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.nibe_gm.history import (
    StepHistory,
    heat_and_electricity,
)
from custom_components.nibe_gm.monitor import HEATING, CoolingTick, Day, Monitor, _cop
from custom_components.nibe_gm.ratings import Level, Values, checks

from .conftest import HeatPump
from .helpers import tick
from .test_control import setup, value
from .test_cooling_figures import COLD, START_COOLING, register, warm_day, with_options

SUMMER = datetime(2026, 7, 1, 8, tzinfo=UTC)
WEEK = timedelta(days=7)
MORNING = datetime(2026, 12, 1, 8, tzinfo=UTC)


def cool(
    monitor: Monitor,
    minute: int,
    *,
    energy: bool = True,
    cold: bool = True,
    start: datetime = SUMMER,
) -> None:
    """Cool with a performance factor of 4: 0.1 kWh of electricity a minute."""
    now = start + timedelta(minutes=minute)
    monitor.tick(
        now,
        now,
        {
            "priority": 60,
            "frequency": 40.0,
            "outdoor_raw": 28.0,
            "energy": 100 + minute * 0.1 if energy else None,
        },
        60.0,
        cooling=CoolingTick(
            active=True,
            running=True,
            cold_meter=500 + minute * 0.4 if cold else None,
        ),
    )


def total(monitor: Monitor, key: str) -> float:
    """Return a sum over all days."""
    return sum(day.get(key) for day in monitor.days.values())


def factor(monitor: Monitor) -> float:
    """Return the cooling performance factor as the coordinator works it out."""
    cold = total(monitor, "cool_cold") - total(monitor, "cool_cold_alone")
    used = total(monitor, "cool_energy") - total(monitor, "cool_energy_alone")
    return cold / used


@pytest.mark.parametrize(
    ("energy", "cold"), [(False, False), (True, False), (False, True)]
)
def test_cooling_performance_after_an_outage(energy: bool, cold: bool) -> None:
    """An outage of one or both meters does not change the factor."""
    monitor = Monitor(energy_kind="energy")
    for minute in range(241):
        out = 60 <= minute < 120
        cool(monitor, minute, energy=energy or not out, cold=cold or not out)
    assert factor(monitor) == pytest.approx(4.0)
    # Nothing is lost for the day.
    assert total(monitor, "cool_energy") == pytest.approx(24.0)
    assert total(monitor, "cool_cold") == pytest.approx(96.0)


def test_cooling_performance_after_a_restart() -> None:
    """The last reading of both meters is stored. Midnight shares the outage."""
    evening = SUMMER.replace(hour=22)
    monitor = Monitor(energy_kind="energy")
    monitor.set_energy_source("sensor.energy")
    monitor.set_cold_source("sensor.cold")
    for minute in range(61):
        cool(monitor, minute, start=evening)
    monitor = Monitor.from_dict(monitor.as_dict())
    monitor.energy_kind = "energy"
    monitor.set_energy_source("sensor.energy")
    monitor.set_cold_source("sensor.cold")
    for minute in range(180, 241):
        cool(monitor, minute, start=evening)
    assert factor(monitor) == pytest.approx(4.0)
    first, second = (monitor.days[key] for key in ("2026-07-01", "2026-07-02"))
    assert first.get("cool_cold") == pytest.approx(48.0)
    assert second.get("cool_cold") == pytest.approx(48.0)


def test_another_counter_for_the_cooling_energy() -> None:
    """The difference between two counters is no cooling energy."""
    monitor = Monitor(energy_kind="energy")
    monitor.set_cold_source("sensor.cold")
    cool(monitor, 0)
    monitor = Monitor.from_dict(monitor.as_dict())
    monitor.set_cold_source("sensor.other")
    cool(monitor, 10)
    assert total(monitor, "cool_cold") == 0
    # A damaged reading is left out.
    stored = monitor.as_dict() | {"last_cold": ["x"], "cold_source": 3}
    assert Monitor.from_dict(stored).last_cold is None


@pytest.mark.parametrize("kind", ["energy", "power"])
def test_performance_today_leaves_an_outage_out(kind: str) -> None:
    """The meter goes on counting, but nobody knows the heat of that time."""
    heat, energy = StepHistory(WEEK), StepHistory(WEEK)
    for minute in range(481):
        now = SUMMER + timedelta(minutes=minute)
        out = 120 <= minute < 300
        heat.add(now, None if out else 3.5)
        # The meter is back a moment later than the heat.
        late = now + timedelta(seconds=1)
        reading = 1.0 if kind == "power" else 100 + minute / 60
        energy.add(late, None if out else reading)
    end = SUMMER + timedelta(minutes=480)
    made, used = heat_and_electricity(heat, energy, kind, SUMMER, end)
    assert used == pytest.approx(5.0, abs=0.05)
    assert made / used == pytest.approx(3.5, abs=0.05)
    # Without a source there is nothing to compare.
    assert heat_and_electricity(heat, StepHistory(WEEK), None, SUMMER, end) == (0, 0)


@pytest.mark.parametrize("kind", ["energy", "power"])
def test_performance_today_with_a_source_that_drops_out_all_the_time(kind: str) -> None:
    """The work grows with the readings, not with its square."""
    heat, energy = StepHistory(timedelta(hours=26)), StepHistory(timedelta(hours=26))
    for number in range(8000):
        now = SUMMER + timedelta(seconds=10 * number)
        heat.add(now, 3.6 if number % 2 else None)
        energy.add(now, 1.0 + number % 2 if kind == "power" else 100 + number / 360)
    end = SUMMER + timedelta(seconds=80_000)
    began = process_time()
    made, used = heat_and_electricity(heat, energy, kind, SUMMER, end)
    # Reading everything again for each of the 4000 gaps takes many times longer.
    assert process_time() - began < 2
    assert made == pytest.approx(40.0)
    assert used == pytest.approx(22.2 if kind == "power" else 11.1, abs=0.1)


def test_performance_today_with_a_gap_in_the_meter_alone() -> None:
    """The heat is known all along, so the later step of the meter fits to it."""
    heat, energy = StepHistory(WEEK), StepHistory(WEEK)
    for minute in range(0, 241, 5):
        now = SUMMER + timedelta(minutes=minute)
        heat.add(now, 3.5)
        energy.add(now, None if 60 <= minute < 120 else 100 + minute / 60)
    made, used = heat_and_electricity(
        heat, energy, "energy", SUMMER, SUMMER + timedelta(minutes=240)
    )
    assert (made, used) == pytest.approx((14.0, 4.0))


def test_seven_days_are_the_last_seven_days() -> None:
    """After a pause, days from before it do not count any more."""
    today = date(2026, 10, 10)
    monitor = Monitor()
    for back in range(160, 167):
        key = (today - timedelta(days=back)).isoformat()
        monitor.days[key] = Day(
            values={"room": 23.0 * 86400, "room_s": 86400, "above": 9e5, "above_s": 9e4}
        )
    assert monitor.mean_of(today, 7, "room") is None
    assert monitor.supply_above_target(today) is None
    for back in (1, 7):
        key = (today - timedelta(days=back)).isoformat()
        monitor.days[key] = Day(values={"room": 21.0 * 86400, "room_s": 86400})
    assert monitor.mean_of(today, 7, "room") == 21.0
    assert len(monitor.recent(today, 7)) == 2


async def test_last_month_is_the_month_before(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """A month from before a pause is not called the last month."""
    await setup(hass, entry)
    coordinator = entry.runtime_data
    today = datetime.now(UTC).date()

    def month(first: date, energy: float) -> None:
        coordinator._monitor.days[first.isoformat()] = Day(
            values={
                "energy": energy,
                "energy_s": 86400,
                "outdoor": 5.0 * 86400,
                "outdoor_s": 86400,
            }
        )

    last = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
    older = (last - timedelta(days=40)).replace(day=1)
    month(older, 30.0)
    coordinator.async_refresh_data()
    assert coordinator.data.monitoring.kwh_per_kd_previous is None
    month(last, 15.0)
    coordinator.async_refresh_data()
    assert coordinator.data.monitoring.kwh_per_kd_previous == 1.0


async def test_additional_heat_without_a_reading_today(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Without any reading today, the hours are unknown and not zero."""
    heater = "sensor.additional_heat"
    hass.states.async_set(heater, "0", {"unit_of_measurement": "kW"})
    with_options(hass, entry, add_heat=heater)
    await setup(hass, entry)
    coordinator = entry.runtime_data
    freezer.tick(timedelta(minutes=5))
    coordinator.async_refresh_data()
    assert coordinator.data.add_heat_today == 0
    hass.states.async_set(heater, "unavailable")
    await hass.async_block_till_done()
    freezer.tick(timedelta(days=1))
    coordinator.async_refresh_data()
    assert coordinator.data.add_heat_today is None
    assert value(hass, entry, "summary") is not None


async def test_figures_after_an_outage(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The shown factors only use times with a reading of both sides."""
    register(hass, sources={"cooling_start": START_COOLING, "cooling_energy": COLD})
    await warm_day(hass, pump, entry, freezer)
    coordinator = entry.runtime_data
    day = coordinator._monitor.days[dt_util.now().date().isoformat()]
    day.add("cool_energy", 5.0)
    day.add("cool_energy_alone", 5.0)
    coordinator.async_refresh_data()
    assert value(hass, entry, "cooling_performance") == "4.0"
    # The same for heating: 3.5 kW of heat, a meter that counts 1 kWh an hour.
    coordinator._heat.clear()
    coordinator._energy.clear()
    begin = dt_util.start_of_local_day()
    for minute in range(481):
        now = begin + timedelta(minutes=minute)
        out = 120 <= minute < 300
        coordinator._heat.add(now, None if out else 3.5)
        coordinator._energy.add(now, None if out else 100 + minute / 60)
    freezer.move_to(begin + timedelta(minutes=480))
    coordinator.async_refresh_data()
    assert coordinator.data.cop_today == 3.5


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


def test_performance_factor_needs_some_electricity() -> None:
    """The first hours of a month say nothing yet."""
    assert _cop({"heat_heating": 2.0, "el_heating": 0.1}, HEATING) is None
    assert _cop({"heat_heating": 8.0, "el_heating": 2.0}, HEATING) == 4.0


def test_performance_is_compared_before_rounding() -> None:
    """A difference of 3.3 % is no notice, also if the shown numbers say 5.7 %."""
    monitor = Monitor()
    monitor.cop["2026-12", 0, "heating"] = [334.6, 100.0]
    monitor.cop["2026-11", 0, "heating"] = [345.1, 100.0]
    month, earlier = monitor.cop_compared("2026-12", 0)
    values = Values(cop_month=month, cop_earlier=earlier, cop_band=0)
    row = next(row for row in checks(values) if row.name.startswith("Arbeitszahl"))
    assert row.level is Level.GOOD
    assert (row.value, row.guide) == ("3,3", "frühere Monate 3,5")


def test_runtime_without_an_outdoor_mean() -> None:
    """After an outage, nobody knows whether the weather is mild."""

    def level(mean: float | None) -> Level | None:
        return checks(Values(run_length=35, outdoor_mean=mean))[0].level

    assert level(8.0) is Level.NOTICE
    assert level(-5.0) is Level.PROBLEM
    assert level(None) is Level.NOTICE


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
