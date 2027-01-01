"""Cold and warm starts, defrosts, run length and the history view."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import re
from typing import Any

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.recorder.common import (
    async_wait_recording_done,
)

from homeassistant.components.recorder import Recorder
from homeassistant.core import HomeAssistant

from custom_components.nibe_gm.dashboard_cards import (
    _heading,
    _named,
    _pairs,
    _row,
)
from custom_components.nibe_gm.dashboard_config import async_build_dashboard
from custom_components.nibe_gm.history import CompressorTracker, StartKind

from .conftest import ENTITIES, HeatPump
from .test_control import entity_id, setup, value
from .test_dashboard import as_selected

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
        pump.poll()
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
    day: dict[str, Any] = {}
    week: dict[str, Any] = {}
    month: dict[str, Any] = {}
    year: dict[str, Any] = {}
    for section in view["sections"]:
        for card in section["cards"]:
            if card.get("hours_to_show") == 24 or card.get("period") == "hour":
                day[card["title"]] = card
            elif 7 in (card.get("days_to_show"), card.get("hours_to_show", 0) / 24):
                week[card["title"]] = card
            elif card["type"] == "statistics-graph":
                (month if card["period"] == "day" else year)[card["title"]] = card
    assert {title.replace("pro Tag", "pro Monat") for title in month} == year.keys()
    assert [row["entity"] for row in day["Vorlauf und Rücklauf"]["entities"]] == [
        ENTITIES["supply_actual"],
        ENTITIES["supply_calc"],
        ENTITIES["return_line"],
    ]
    # Compressor and outdoor temperature share a card, so the two can be compared.
    together = day["Verdichter und Außentemperatur"]
    assert [row["entity"] for row in together["entities"]] == [
        ENTITIES["frequency"],
        ENTITIES["frequency_requested"],
        ENTITIES["outdoor_raw"],
    ]
    # The same over 7 days, without the requested frequency, which would cover it
    together = week["Verdichter und Außentemperatur"]
    assert together["hours_to_show"] == 168
    assert [row["entity"] for row in together["entities"]] == [
        ENTITIES["frequency"],
        ENTITIES["outdoor_raw"],
    ]
    runtime = entity_id(hass, entry, "sensor", "runtime_today")
    bars = week["Laufzeit des Verdichters (pro Tag)"]
    assert (bars["days_to_show"], bars["period"]) == (7, "day")
    assert [row["entity"] for row in bars["entities"]] == [runtime]
    # Values that start again every night would be a sawtooth over 7 days.
    assert [title for title in week if "heute" in title or "Stunde" in title] == []
    for block, days, step in (
        (month, 30, "(pro Tag)"),
        (year, 365, "(pro Monat)"),
    ):
        # The statistics graph writes the unit of the first line on its axis.
        for title, key, kinds in (
            (f"Laufzeit des Verdichters {step}", runtime, ["change"]),
            (
                "Außentemperatur zum Vergleich (Ø)",
                ENTITIES["outdoor_raw"],
                ["mean"],
            ),
        ):
            (row,) = block[title]["entities"]
            assert row["entity"] == key
            assert block[title]["stat_types"] == kinds
        # An average of the frequency would count the breaks as 0.
        chart = block["Höchste Verdichterfrequenz"]
        assert chart["type"] == "statistics-graph"
        assert chart["days_to_show"] == days
        assert chart["stat_types"] == ["max"]
        assert [
            row["name"] for row in block[f"Starts nach Art {step}"]["entities"]
        ] == [
            "Kalt",
            "Nach Abtauung",
            "Umschaltung",
        ]
        assert "Vorlauf und Rücklauf (Ø)" in block
    entities = {
        row["entity"] if isinstance(row, dict) else row
        for card in (*day.values(), *week.values(), *month.values(), *year.values())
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


@pytest.mark.parametrize("count", range(1, 13))
def test_widths(count: int) -> None:
    """Any number of cards fills whole rows, on a computer and on a phone."""
    tiles = [{"type": "tile"} for _ in range(count)]
    for size, cards in (
        *((36, _row(*tiles, per_row=per_row)) for per_row in (3, 6)),
        *((12, _row(*tiles, per_row=per_row)) for per_row in (3, 6)),
        (12, _pairs(*tiles)),
    ):
        used = 0
        for card in cards:
            columns = card.get("grid_options", {}).get("columns", 6)
            columns = size if columns == "full" else min(columns, size)
            assert used % size + columns <= size, cards
            used += columns
        assert used % size == 0, cards


@pytest.mark.parametrize("count", [1, 2, *range(4, 26)])
def test_widths_of_tiles_with_long_names(count: int) -> None:
    """No row ends early with three, two or one column."""
    tiles = [{"type": "tile"} for _ in range(count)]
    for size in (36, 24, 12):
        used = 0
        for card in _named(*tiles):
            columns = card["grid_options"]["columns"]
            columns = size if columns == "full" else min(columns, size)
            assert used % size + columns <= size, count
            used += columns
        assert used % size == 0, count


async def test_rows_are_filled(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """On a computer, no row of a block over the whole width ends early."""
    await setup(hass, entry)
    blocks = 0
    for view in async_build_dashboard(hass, entry)["views"][1:]:
        # The history page has two columns, the others three.
        span = 2 if view["path"] == "verlauf" else 3
        for section in view["sections"]:
            assert section["column_span"] == span
            blocks += 1
            used = 0
            for card in as_selected(section["cards"], "day", "all"):
                columns = card.get("grid_options", {}).get("columns", "full")
                if card["type"] == "heading" or columns == "full":
                    assert used % (12 * span) == 0, card
                    used = 0
                else:
                    assert used % (12 * span) + columns <= 12 * span, card
                    used += columns
            assert used % (12 * span) == 0, section["cards"][0]
    assert blocks > 10


def matches(query: str, width: float) -> bool:
    """Return whether a screen with this width fits a media query."""
    return any(
        all(
            width >= float(edge) if side == "min" else width <= float(edge)
            for side, edge in re.findall(r"(min|max)-width: ([\d.]+)px", part)
        )
        for part in query.split(", ")
    )


@pytest.mark.parametrize(
    ("size", "narrow"),
    [
        (360, True),
        (375, True),
        (390, False),
        (430, False),
        (719, False),
        # Tablets and notebooks: several columns, each as narrow as a small phone
        (768, True),
        (820, True),
        (1180, True),
        (1366, True),
        (1440, True),
        (1489.5, True),
        (1490, False),
        (1920, False),
    ],
)
def test_pairs_with_a_long_name_in_a_narrow_column(size: float, narrow: bool) -> None:
    """A long name gets the whole row there, and every tile shows exactly once."""
    names = ["Draußen", "Warmwasser", "Strom heute", "Kaltstarts heute", "Alarm"]
    shown = [
        (card["name"], card.get("grid_options", {}).get("columns", 6))
        for card in _pairs(*({"type": "tile", "name": name} for name in names))
        if matches(
            card.get("visibility", [{"media_query": ""}])[0]["media_query"], size
        )
    ]
    assert [name for name, _ in shown] == names
    long = 12 if narrow else 6
    assert [columns for _, columns in shown] == [6, 6, long, long, 12]


@pytest.mark.parametrize(
    ("text", "query"),
    [
        ("Ist es warm genug?", None),
        ("Fließt die Wärme gut?", "(min-width: 390px)"),
        ("How much electricity does it need?", "(min-width: 430px)"),
    ],
)
def test_badges_do_not_cut_off_a_heading(text: str, query: str | None) -> None:
    """Next to a long heading, badges only show where there is room for both."""
    (badge,) = _heading(text, "mdi:x", "title", ("sensor.x", "red"))["badges"]
    shown = [item["media_query"] for item in badge.get("visibility", [])]
    assert shown == ([query] if query else [])


async def test_names_fit_on_half_a_phone(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """On a phone, two tiles side by side have room for about 17 letters each."""
    hass.config.language = "de"
    await setup(hass, entry)
    for view in async_build_dashboard(hass, entry)["views"]:
        for section in view["sections"]:
            for card in section["cards"]:
                columns = card.get("grid_options", {}).get("columns", "full")
                half = columns != "full" and columns <= 6
                tiles = card["cards"] if card["type"] == "grid" else [card] * half
                for tile in tiles:
                    assert len(tile.get("name", "")) <= 17, tile
