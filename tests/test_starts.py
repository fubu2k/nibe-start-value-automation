"""Cold and warm starts, defrosts, run length and the history view."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from freezegun.api import FrozenDateTimeFactory
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from homeassistant.components.recorder import Recorder
from homeassistant.core import HomeAssistant

from custom_components.nibe_gm.dashboard_config import async_build_dashboard
from custom_components.nibe_gm.history import CompressorTracker, StartKind

from .conftest import ENTITIES, HeatPump
from .test_control import setup, value

T0 = datetime(2026, 12, 1, tzinfo=UTC)


def at(hours: float) -> datetime:
    """Return a point in time."""
    return T0 + timedelta(hours=hours)


def run_day(tracker: CompressorTracker, day: int, count: int) -> int:
    """Simulate a day: two 3-hour runs, each with a defrost in the middle."""
    for run in (0, 12):
        start = day * 24 + run
        tracker.update_status(at(start), 20)
        count += 1
        tracker.update_count(at(start), count, classify=True)
        tracker.update_status(at(start + 0.01), 60)
        tracker.update_defrost(at(start + 1.5), 1)
        tracker.update_defrost(at(start + 1.6), 0)
        count += 1
        tracker.update_count(at(start + 1.62), count, classify=True)
        tracker.update_status(at(start + 3), 20)
    return count


def test_kinds_per_day() -> None:
    """A start right after a defrost is warm and continues the run."""
    tracker = CompressorTracker()
    tracker.update_defrost(T0, 0)
    tracker.update_count(T0, 100, classify=True)
    assert tracker.classified_since == T0
    count = 100
    for day in range(3):
        count = run_day(tracker, day, count)
    now = at(72)
    assert tracker.per_day(now, StartKind.COLD) == 2.0
    assert tracker.per_day(now, StartKind.AFTER_DEFROST) == 2.0
    assert tracker.per_day(now, defrosts=True) == 2.0
    assert tracker.per_day(at(12)) is None
    restored = CompressorTracker.from_dict(tracker.as_dict())
    assert restored.classified_since == T0


async def test_run_length_and_overview(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The run length counts cold starts only, warm starts continue a run."""
    await setup(hass, entry)
    coordinator = entry.runtime_data
    coordinator._tracker.classified_since = coordinator._tracker.since

    async def at_minute(minutes: float, **readings: float) -> None:
        freezer.tick(timedelta(minutes=minutes))
        for key, reading in readings.items():
            pump.set(key, reading)
        await hass.async_block_till_done()

    count = 21945
    for _ in range(2):
        # One cold start, 3 hours of runtime with a defrost and a warm start.
        count += 1
        await at_minute(60, number_of_starts=count, frequency=40, compressor_status=60)
        await at_minute(90, defrost=1)
        await at_minute(6, defrost=0)
        count += 1
        await at_minute(1, number_of_starts=count)
        await at_minute(83, frequency=0, compressor_status=20)
    await at_minute(24 * 60 - 480)
    coordinator.async_refresh_data()
    await hass.async_block_till_done()
    assert value(hass, entry, "runtime_per_start") == "3.0"
    assert value(hass, entry, "cold_per_day") == "2.0"
    assert value(hass, entry, "after_defrost_per_day") == "2.0"
    assert value(hass, entry, "defrosts_per_day") == "2.0"
    rows = {row["name"]: row for row in coordinator.data.checks}
    assert rows["Laufzeit pro Kaltstart (Ø 14 Tage)"]["icon"] == "✅"
    assert rows["Laufzeit pro Kaltstart (Ø 14 Tage)"]["value"] == "3 h"


async def test_history_view(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Day and long-term charts with set and actual values are there."""
    await setup(hass, entry)
    view = async_build_dashboard(hass, entry)["views"][2]
    assert view["title"] == "Verlauf"
    cards = {
        card["title"]: card
        for section in view["sections"]
        for card in section["cards"]
        if "title" in card
    }
    supply = cards["Vorlauf Ist und Soll, Rücklauf (24 h)"]
    assert [row["entity"] for row in supply["entities"]] == [
        ENTITIES["supply_actual"],
        ENTITIES["supply_calc"],
        ENTITIES["return_line"],
    ]
    frequency = cards["Verdichterfrequenz Ist und Soll (24 h)"]
    assert len(frequency["entities"]) == 2
    for unit, days in (("Tag", 30), ("Monat", 365)):
        chart = cards[f"Verdichterfrequenz (Ø und Max pro {unit})"]
        assert chart["type"] == "statistics-graph"
        assert chart["days_to_show"] == days
        assert chart["stat_types"] == ["mean", "max"]
        kinds = cards[f"Starts nach Art (pro {unit})"]
        assert [row["name"] for row in kinds["entities"]] == [
            "Kalt",
            "Nach Abtauung",
            "Umschaltung",
        ]
        assert f"Vorlauf Ist und Soll, Rücklauf (Ø pro {unit})" in cards
    entities = {
        row["entity"] if isinstance(row, dict) else row
        for card in cards.values()
        for row in card.get("entities", [])
    }
    assert all(hass.states.get(entity) for entity in entities)


async def test_recorded_starts_get_their_kind(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    now: datetime,
    freezer: FrozenDateTimeFactory,
    entry: MockConfigEntry,
) -> None:
    """Starts from the recorder are classified at the first setup."""
    start = now - timedelta(days=3)
    freezer.move_to(start)
    pump = HeatPump(hass)
    count = 21945
    for day in range(3):
        base = start + timedelta(days=day)
        for minutes, key, given in (
            (60, "compressor_status", 20),
            (61, "number_of_starts", 1),
            (62, "compressor_status", 60),
            (120, "defrost", 1),
            (126, "defrost", 0),
            (127, "number_of_starts", 1),
            (240, "compressor_status", 20),
        ):
            freezer.move_to(base + timedelta(minutes=minutes))
            reading = given
            if key == "number_of_starts":
                count += given
                reading = count
            pump.set(key, reading)
            await hass.async_block_till_done()
    await async_wait_recording_done(hass)
    freezer.move_to(now)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    tracker = entry.runtime_data._tracker
    assert tracker.count_starts(start, StartKind.COLD) == 3
    assert tracker.count_starts(start, StartKind.AFTER_DEFROST) == 3
    assert tracker.count_defrosts(start) == 3
