"""Starts of the compressor for hot water, and which could be avoided."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.core import HomeAssistant

from custom_components.nibe_gm.monitor import Day, HotWaterStarts, Monitor
from custom_components.nibe_gm.ratings import Values, checks
from custom_components.nibe_gm.texts import ENGLISH

from .conftest import HeatPump
from .test_control import setup, value
from .test_safety import minutes

T0 = datetime(2026, 12, 1, tzinfo=UTC)
SOON = "Warmwasser kurz nach einem Lauf (7 Tage)"

# Length in minutes, frequency, priority and defrost signal
type Step = tuple[int, float | None, int, int]


def play(*steps: Step) -> dict[str, float]:
    """Run through the steps and return the sums of the day."""
    monitor = Monitor()
    moment = T0
    for length, frequency, priority, defrost in steps:
        for _ in range(length):
            readings = {
                "frequency": frequency,
                "priority": priority,
                "defrost": defrost,
            }
            monitor.tick(moment, moment, readings, 55.0)
            moment += timedelta(minutes=1)
    values = monitor.days[T0.date().isoformat()].values
    return {key: values.get(key, 0) for key in ("run_starts", "hw_starts", "hw_soon")}


@pytest.mark.parametrize(
    ("steps", "starts", "hot_water", "soon"),
    [
        # Hot water 20 minutes after heating
        (((9, 0, 10, 0), (60, 30, 30, 0), (20, 0, 10, 0), (30, 60, 20, 0)), 2, 1, 1),
        # Two hours later
        (((9, 0, 10, 0), (60, 30, 30, 0), (120, 0, 10, 0), (30, 60, 20, 0)), 2, 1, 0),
        # In the same run
        (((9, 0, 10, 0), (60, 30, 30, 0), (30, 60, 20, 0)), 1, 0, 0),
        # The mode is reported a few minutes after the start.
        (((9, 0, 10, 0), (4, 40, 10, 0), (30, 60, 20, 0)), 1, 1, 0),
        # It never is
        (((9, 0, 10, 0), (60, 40, 10, 0)), 0, 0, 0),
        # A defrost interrupts hot water
        (((9, 0, 10, 0), (30, 60, 20, 0), (5, 0, 20, 1), (30, 60, 20, 0)), 1, 1, 0),
        # The signal is over before the compressor stops.
        (
            (
                (9, 0, 10, 0),
                (30, 60, 20, 0),
                (6, 50, 20, 1),
                (2, 0, 10, 0),
                (30, 60, 20, 0),
            ),
            *(1, 1, 0),
        ),
        # The run does not go on after the defrost, hot water comes much later.
        (
            (
                (9, 0, 10, 0),
                (60, 30, 30, 0),
                (5, 0, 30, 1),
                (240, 0, 10, 0),
                (30, 60, 20, 0),
            ),
            *(2, 1, 0),
        ),
        # Directly from heating to hot water, with a moment of standstill
        (((9, 0, 10, 0), (60, 30, 30, 0), (3, 0, 20, 0), (30, 60, 20, 0)), 1, 0, 0),
        # An outage: nobody knows whether it ran in between.
        (((9, 0, 10, 0), (60, 30, 30, 0), (9, None, 30, 0), (30, 60, 20, 0)), 1, 0, 0),
        # Running from the beginning
        (((60, 30, 20, 0),), 0, 0, 0),
    ],
)
def test_counting(
    steps: tuple[Step, ...], starts: int, hot_water: int, soon: int
) -> None:
    """Only starts from standstill count, with the mode they were for."""
    assert play(*steps) == {
        "run_starts": starts,
        "hw_starts": hot_water,
        "hw_soon": soon,
    }


def test_average_of_seven_days() -> None:
    """Older days and too short records do not count."""
    monitor = Monitor()
    today = T0.date()
    assert monitor.hot_water_starts(today) is None
    for day in range(10):
        moment = T0 - timedelta(days=day)
        monitor.days[moment.date().isoformat()] = Day(
            values={"run_s": 86400, "run_starts": 4, "hw_starts": 2, "hw_soon": 1}
        )
    assert monitor.hot_water_starts(today) == HotWaterStarts(4.0, 2.0, 7)


@pytest.mark.parametrize(("soon", "icon"), [(0, "ℹ️"), (2, "ℹ️"), (3, "⚠️")])
def test_hint(soon: int, icon: str) -> None:
    """A hint appears from 3 times in 7 days on."""
    rows = {
        row.name: row.as_dict()
        for row in checks(Values(hot_water_starts=HotWaterStarts(3.6, 1.9, soon)))
    }
    assert rows["Starts nur für Warmwasser (Ø 7 Tage)"]["value"] == "1,9 von 3,6 am Tag"
    assert rows[SOON]["value"] == f"{soon}-mal"
    assert rows[SOON]["icon"] == icon
    assert "Menü 2.3" in rows[SOON]["hint"]
    english = checks(Values(hot_water_starts=HotWaterStarts(3.6, 1.9, soon)), ENGLISH)
    assert english[0].value == "1.9 of 3.6 a day"
    english = checks(Values(hot_water_starts=HotWaterStarts(3.6, 1.9, 1)), ENGLISH)
    assert english[1].value == "once"


async def test_in_home_assistant(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The sensors count, and the hint does not change the traffic light."""
    await setup(hass, entry)
    await minutes(hass, freezer, 3)
    for _ in range(3):
        for priority, frequency in ((30, 30), (10, 0), (20, 60), (10, 0)):
            pump.set("priority", priority)
            pump.set("frequency", frequency)
            await minutes(hass, freezer, 5)
    assert value(hass, entry, "hot_water_starts_today") == "3"
    assert value(hass, entry, "hot_water_soon_today") == "3"
    monitor = entry.runtime_data._monitor
    next(iter(monitor.days.values())).add("run_s", 86400)
    entry.runtime_data.async_refresh_data()
    rows = {row["name"]: row for row in entry.runtime_data.data.checks}
    assert rows[SOON]["icon"] == "⚠️"
    assert entry.runtime_data.data.summary == "good"
