"""Runs sorted by what they began with, starts during a restart and electricity."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from time import process_time
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.recorder.common import (
    async_wait_recording_done,
)
from sqlalchemy.exc import OperationalError

from homeassistant.components.recorder import Recorder
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import async_import_statistics
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.template import Template
from homeassistant.util import dt as dt_util

from custom_components.nibe_gm.dashboard_config import async_build_dashboard
from custom_components.nibe_gm.history import (
    CompressorTracker,
    Runs,
    RunSplit,
    StartKind,
    StepHistory,
    split_runs,
)
from custom_components.nibe_gm.monitor import Day, HotWaterStarts, Monitor, UsualEnergy
from custom_components.nibe_gm.ratings import Level, Values, checks
from custom_components.nibe_gm.texts import ENGLISH

from .conftest import START, HeatPump
from .test_continuous import pass_time
from .test_control import entity_id, setup, value

T0 = datetime(2026, 12, 1, tzinfo=UTC)
METER = "sensor.wp_energy"
KWH = {"unit_of_measurement": "kWh"}


def at(hours: float) -> datetime:
    """Return a time after the beginning."""
    return T0 + timedelta(hours=hours)


def history(*readings: tuple[float, float | None]) -> StepHistory:
    """Return readings as (hours, value)."""
    result = StepHistory(timedelta(days=15))
    for hours, reading in readings:
        result.add(at(hours), reading)
    return result


COLD = StartKind.COLD


def test_runs_are_sorted_by_their_beginning() -> None:
    """A run belongs to what it began with, also if the mode changes later."""
    frequency = history(
        (0, 0),
        # Heating for 100 minutes with a defrost in between
        *((6, 30), (6.5, 0), (6.6, 30), (7.75, 0)),
        # Hot water for 30 minutes, then heating for 30
        *((12, 60), (13, 0)),
        *((20, 30), (22, 0)),
        # Still running
        (47, 30),
    )
    mode = history((0, 10), (6, 30), (12, 20), (12.5, 30), (20, 30), (47, 20))
    starts = [
        # The counter was reported 5 minutes late.
        (at(6 + 5 / 60), 1, COLD),
        (at(6.6), 1, StartKind.AFTER_DEFROST),
        (at(12), 1, COLD),
        (at(12.5), 1, StartKind.MODE_SWITCH),
        (at(20), 1, COLD),
        (at(47), 1, COLD),
    ]
    split = split_runs(frequency, mode, starts, T0, at(48))
    assert split is not None
    assert split.days == 2
    assert split.heating == Runs(1.0, round((99 + 120) / 2))
    assert split.hot_water == Runs(1.0, 60)


def test_runs_with_gaps_have_no_length() -> None:
    """Without readings, nobody knows how long a run was."""
    frequency = history((0, 0), (6, 30), (6.5, None), (7.5, 30), (8, 0))
    split = split_runs(frequency, history((0, 30)), [(at(6), 1, COLD)], T0, at(24))
    assert split is not None
    assert split.heating == Runs(1.0, None)
    # An unknown start ends the run before it, but counts nowhere.
    frequency = history((0, 0), (6, 30), (7, 0), (8, 30), (9, 0))
    starts = [(at(6), 1, COLD), (at(8), 1, None)]
    split = split_runs(frequency, history((0, 30)), starts, T0, at(24))
    assert split is not None
    assert split.heating == Runs(1.0, 60)


def test_run_that_began_unseen_has_no_length() -> None:
    """Nobody knows when a run began that started during an outage or a restart."""
    # No readings from 10:00 to 12:00, the compressor runs when they are back.
    frequency = history((0, 0), (10, None), (12, 60), (12.25, 0))
    starts = [(at(12), 1, COLD)]
    mode = history((0, 30))
    seen = split_runs(frequency, mode, starts, T0, at(24))
    assert seen is not None
    assert seen.heating == Runs(1.0, 15)
    split = split_runs(frequency, mode, starts, T0, at(24), unseen=[at(12)])
    assert split is not None
    assert split.heating == Runs(1.0, None)


def test_unseen_starts_are_remembered() -> None:
    """The tracker keeps them over a restart and drops them with the starts."""
    tracker = CompressorTracker()
    tracker.update_count(at(0), 100, classify=True)
    tracker.update_count(at(1), 101, classify=True)
    tracker.update_count(at(5), 102, classify=False, standstill=True)
    # Two missed starts have no kind, so there is nothing to remember.
    tracker.update_count(at(9), 104, classify=False, standstill=True)
    assert tracker.unseen == [at(5)]
    stored = tracker.as_dict()
    assert CompressorTracker.from_dict(stored).unseen == [at(5)]
    # Data from before version 1.21 has no such key.
    del stored["unseen"]
    assert CompressorTracker.from_dict(stored).unseen == []
    tracker.update_count(at(24 * 400), 105, classify=True)
    assert tracker.unseen == []


def test_runs_with_sources_that_flicker() -> None:
    """The work grows with the readings, not with readings times starts."""
    frequency, mode = history(), history()
    for number in range(35_000):
        now = T0 + timedelta(seconds=33 * number)
        frequency.add(now, 30.0 if number % 2 else 0.0)
        mode.add(now, 30.0 if number % 2 else 20.0)
    starts = [(T0 + timedelta(minutes=5 * number), 1, COLD) for number in range(3800)]
    began = process_time()
    split = split_runs(frequency, mode, starts, T0, at(320))
    assert process_time() - began < 2
    assert split is not None
    assert split.heating.per_day + split.hot_water.per_day == pytest.approx(285, abs=2)


def test_unseen_start_that_waits_for_its_kind() -> None:
    """While cooling is evaluated, a start gets its kind later. It stays unseen."""
    tracker = CompressorTracker()
    tracker.update_count(at(0), 100, classify=True)
    tracker.update_count(at(12), 101, classify=False, cooling=False, standstill=True)
    assert tracker.starts[-1] == (at(12), 1, None)
    assert tracker.resolve_pending(at(12.5), cooling=False, other_mode=True)
    assert tracker.starts[-1] == (at(12), 1, COLD)
    frequency = history((0, 0), (10, None), (12, 60), (12.25, 0))
    split = split_runs(
        frequency, history((0, 20)), tracker.starts, T0, at(24), unseen=tracker.unseen
    )
    assert split is not None
    assert split.hot_water == Runs(1.0, None)


def test_runs_need_a_full_day() -> None:
    """Less than a day or a missing source gives nothing."""
    ready = history((0, 30))
    assert split_runs(ready, ready, [], T0, at(23)) is None
    assert split_runs(ready, history(), [], T0, at(48)) is None


def test_only_heating_runs_are_rated() -> None:
    """Short runs for hot water say nothing about the start value."""
    split = RunSplit(Runs(1.8, 100), Runs(1.7, 40), 9.98)
    rows = {row.name: row for row in checks(Values(run_length=30, run_split=split))}
    heating = rows["Laufzeit beim Heizen (Ø 9 Tage)"]
    assert heating.level is Level.GOOD
    assert heating.core
    assert heating.value == "1,7 h"
    assert rows["Starts für Warmwasser (Ø 9 Tage)"].value == "1,7 von 3,5 am Tag"
    first = rows["Laufzeit je Lauf für Warmwasser (Ø 9 Tage)"]
    assert first.level is None
    assert first.value == "40 min"
    # In summer there are only runs for hot water. They are never rated.
    split = RunSplit(Runs(0.0, None), Runs(1.0, None), 1.2)
    rows = {row.name: row for row in checks(Values(run_length=30, run_split=split))}
    assert not [name for name in rows if name.startswith("Laufzeit")]
    # If nobody knows what the runs began with, all of them count as before.
    split = RunSplit(Runs(0.0, None), Runs(0.0, None), 1.2)
    rows = {row.name: row for row in checks(Values(run_length=30, run_split=split))}
    assert "Laufzeit pro Kaltstart (Ø 14 Tage)" in rows
    split = RunSplit(Runs(0.0, None), Runs(1.0, None), 1.2)
    english = checks(Values(run_split=split), ENGLISH)
    assert english[0].name == "Starts for hot water (Ø 1 day)"


def test_the_name_says_how_many_days_count() -> None:
    """An average of two days is not called an average of seven."""
    monitor = Monitor()
    for days in range(2):
        key = (T0 - timedelta(days=days)).date().isoformat()
        monitor.days[key] = Day(values={"run_s": 86400, "run_starts": 3})
    starts = monitor.hot_water_starts(T0.date())
    assert starts == HotWaterStarts(3.0, 0.0, 0, 2)
    names = [row.name for row in checks(Values(hot_water_starts=starts))]
    assert names == [
        "Starts für Warmwasser (Ø 2 Tage)",
        "Vermeidbare Starts für Warmwasser (2 Tage)",
    ]


def test_usual_electricity() -> None:
    """Only full earlier days with similar weather count."""
    monitor = Monitor()

    def day(ago: int, outdoor: float, energy: float, seconds: float = 86400) -> None:
        monitor.days[(T0 - timedelta(days=ago)).date().isoformat()] = Day(
            values={
                "outdoor": outdoor * seconds,
                "outdoor_s": seconds,
                "energy": energy,
                "energy_s": seconds,
            }
        )

    today = T0.date()
    assert monitor.usual_energy(today) is None
    day(0, 9.2, 1.0, 3600)
    day(1, 8.0, 5.0)
    day(2, 10.0, 4.0)
    day(3, 0.0, 14.0)
    day(4, 9.0, 0.5, 7200)
    assert monitor.usual_energy(today) is None
    day(5, 9.0, 6.0)
    assert monitor.usual_energy(today) == UsualEnergy(5.0, 9, 3)
    row = checks(Values(energy_today=4.14, usual_energy=monitor.usual_energy(today)))[0]
    assert (row.name, row.value) == ("Strom heute bisher", "4,1 kWh")
    assert row.guide == "ganzer Tag bei 9 °C: rund 5,0 kWh"
    assert row.level is None
    assert checks(Values(energy_today=0.0))[0].guide == "noch kein Vergleich"


@pytest.mark.parametrize(
    ("standstill", "defrost", "increment", "kind"),
    [
        (True, False, 1, COLD),
        (False, False, 1, None),
        (True, False, 2, None),
        (True, True, 1, StartKind.AFTER_DEFROST),
    ],
)
def test_kind_of_an_unseen_start(
    standstill: bool, defrost: bool, increment: int, kind: StartKind | None
) -> None:
    """Only a single start from standstill is surely a cold start."""
    tracker = CompressorTracker(last_count=5, status=60, status_changed=T0)
    tracker.defrost_active = defrost
    tracker.update_count(at(1), 5 + increment, classify=False, standstill=standstill)
    assert tracker.starts == [(at(1), increment, kind)]


async def start_unseen(hass: HomeAssistant, pump: HeatPump) -> None:
    """Report that the compressor started for hot water."""
    for key, reading in (
        ("compressor_status", 60),
        ("number_of_starts", 21946),
        ("frequency", 40),
        ("priority", 20),
    ):
        pump.set(key, reading)
    await hass.async_block_till_done()


async def test_start_during_a_restart(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """It counts as a cold start and as a start for hot water, exactly once."""
    freezer.tick(timedelta(hours=1))
    pump.set("frequency", 0)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await pass_time(hass, freezer, 0.1, step=1)
    assert await hass.config_entries.async_unload(entry.entry_id)
    freezer.tick(timedelta(minutes=2))
    await start_unseen(hass, pump)
    await async_wait_recording_done(hass)
    freezer.tick(1)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert value(hass, entry, "starts_today") == "1"
    assert value(hass, entry, "cold_today") == "1"
    await pass_time(hass, freezer, 0.1, step=1)
    assert value(hass, entry, "cold_today") == "1"
    assert value(hass, entry, "hot_water_starts_today") == "1"
    assert not entry.runtime_data._zones.pending


async def test_start_during_an_outage(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The same if only myUplink was gone."""
    await setup(hass, entry)
    await pass_time(hass, freezer, 0.1, step=1)
    keys = ("compressor_status", "number_of_starts", "frequency", "priority")
    for key in keys:
        pump.set(key, "unavailable")
    await pass_time(hass, freezer, 0.05, step=1)
    await start_unseen(hass, pump)
    assert value(hass, entry, "cold_today") == "1"
    assert len(entry.runtime_data._tracker.unseen) == 1
    await pass_time(hass, freezer, 0.1, step=1)
    assert value(hass, entry, "hot_water_starts_today") == "1"
    # A start in the middle of a run stays unknown.
    for key in keys:
        pump.set(key, "unavailable")
    await pass_time(hass, freezer, 0.05, step=1)
    await start_unseen(hass, pump)
    pump.set("number_of_starts", 21947)
    await hass.async_block_till_done()
    pump.set("number_of_starts", "unavailable")
    await hass.async_block_till_done()
    pump.set("number_of_starts", 21948)
    await hass.async_block_till_done()
    assert value(hass, entry, "starts_today") == "3"
    assert value(hass, entry, "cold_today") == "1"


async def test_overview_shows_the_core(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The overview is short, "Details" has everything."""
    await setup(hass, entry)
    rows = [row.as_dict() for row in checks(Values(cold_per_day=4.0))]
    coordinator = entry.runtime_data
    hass.states.async_set(
        entity_id(hass, entry, "sensor", "summary"), "good", {"checks": rows}
    )

    def table(view: int, section: int) -> str:
        card = async_build_dashboard(hass, entry)["views"][view]["sections"][section]
        return str(Template(card["cards"][1]["content"], hass).async_render())

    short, everything = table(0, 2), table(1, 0)
    assert "Kaltstarts pro Tag" in short
    assert "Kaltstarts pro Jahr" not in short
    assert "Alle 2 Werte findest du unter „Details“" in short
    assert "Kaltstarts pro Jahr" in everything
    assert "findest du unter" not in everything
    # What is off is always there.
    rows[1]["icon"] = "⚠️"
    hass.states.async_set(
        entity_id(hass, entry, "sensor", "summary"), "good", {"checks": rows}
    )
    assert "Kaltstarts pro Jahr" in table(0, 2)
    assert "findest du unter" not in table(0, 2)
    assert coordinator.data.checks is not None


@pytest.mark.parametrize(
    ("state", "expected"),
    [("600.0", -900), ("unavailable", -1000), ("5", -1000), (None, -1000)],
)
async def test_start_difference_of_the_heat_pump(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    state: str | None,
    expected: int,
) -> None:
    """The value of the heat pump beats the setting, if it is there."""
    myuplink = MockConfigEntry(domain="myuplink")
    myuplink.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=myuplink.entry_id, identifiers={("myuplink", "pump")}
    )
    registry = er.async_get(hass)
    known = hass.states.get(START)
    assert known is not None
    hass.states.async_remove(START)
    for unique_id, name in (("47206", "wp_start_compressor"), ("48072", "wp_diff")):
        registry.async_get_or_create(
            "number",
            "myuplink",
            f"pump-{unique_id}",
            suggested_object_id=name,
            config_entry=myuplink,
            device_id=device.id,
        )
    hass.states.async_set(START, known.state, known.attributes)
    if state is not None:
        hass.states.async_set("number.wp_diff", state)
    await setup(hass, entry)
    assert float(value(hass, entry, "add_heat_threshold")) == expected
    dashboard = str(async_build_dashboard(hass, entry))
    assert f"{-300 - expected} GM unter dem Startwert" in dashboard
    # Turning it on or off reloads the integration.
    before = entry.runtime_data
    registry.async_update_entity(
        "number.wp_diff", disabled_by=er.RegistryEntryDisabler.USER
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.runtime_data is not before


async def test_electricity_per_month(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    now: datetime,
    freezer: FrozenDateTimeFactory,
    entry: MockConfigEntry,
) -> None:
    """The statistics of Home Assistant also know the time before the setup."""
    HeatPump(hass)
    hass.states.async_set(METER, "100", KWH)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "energy": METER}
    )
    first = dt_util.as_utc(
        datetime(2026, 11, 28, tzinfo=dt_util.get_default_time_zone())
    )
    async_import_statistics(
        hass,
        StatisticMetaData(
            mean_type=StatisticMeanType.NONE,
            has_sum=True,
            name=None,
            source="recorder",
            statistic_id=METER,
            unit_class="energy",
            unit_of_measurement="kWh",
        ),
        [
            StatisticData(start=first + timedelta(hours=hour), sum=hour / 4)
            for hour in range(24 * 10)
        ],
    )
    await async_wait_recording_done(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data
    assert coordinator.data.monitoring.meter_months == []
    coordinator._async_tick(now)
    await hass.async_block_till_done(wait_background_tasks=True)
    coordinator.async_refresh_data()
    months = coordinator.data.monitoring.meter_months
    assert [(row["month"], row["days"]) for row in months] == [
        ("2026-12", 7),
        ("2026-11", 3),
    ]
    assert months[0]["kwh"] == 42.0
    assert not coordinator._meter_due(now)
    assert coordinator._meter_due(now + timedelta(hours=1))
    # An error of the database keeps the last figures.
    with patch(
        "custom_components.nibe_gm.coordinator_base.statistics_during_period",
        side_effect=OperationalError("", {}, Exception()),
    ):
        await coordinator._async_read_meter_months()
    assert coordinator._meter_months == months
    assert "meter_months" in str(async_build_dashboard(hass, entry))
    # A sensor for the power has no such statistics, so the table is left out.
    coordinator.energy_kind = "power"
    await coordinator._async_read_meter_months()
    assert coordinator._meter_months == []
    assert "meter_months" not in str(async_build_dashboard(hass, entry))
