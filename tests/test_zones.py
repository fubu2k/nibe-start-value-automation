"""Evaluation per start value."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_time_changed,
)
from pytest_homeassistant.components.recorder.common import (
    async_wait_recording_done,
)

from homeassistant.components.recorder import Recorder
from homeassistant.core import HomeAssistant
from homeassistant.helpers.template import Template
from homeassistant.util import dt as dt_util

from custom_components.nibe_gm.dashboard_config import async_build_dashboard
from custom_components.nibe_gm.monitor import Monitor
from custom_components.nibe_gm.zones import ZoneEvaluation, replay

from .conftest import ENTITIES, HeatPump
from .test_control import entity_id, setup, value

T0 = datetime(2026, 12, 1, tzinfo=UTC)


def winter(
    start: datetime, days: int, start_value: int, outdoor: float, every: float
) -> list[tuple[datetime, str, float | None]]:
    """Simulate days with one 30-minute heating run every few hours.

    Every day also has one hot water run at 12:00, which must not count.
    """
    events: list[tuple[datetime, str, float | None]] = [
        (start, "start_value", start_value),
        (start, "heating_stop", 11),
        (start, "outdoor_raw", outdoor),
        (start, "nibe_avg", outdoor),
        (start, "defrost", 0),
        (start, "compressor_status", 20),
        (start, "frequency", 0),
        (start, "priority", 10),
    ]
    count = 1000 + round((start - T0).total_seconds())
    events.append((start, "number_of_starts", count))
    runs = [(timedelta(hours=1 + k * every), 30) for k in range(int(days * 24 / every))]
    runs += [(timedelta(days=k, hours=12, minutes=10), 20) for k in range(days)]
    for offset, mode in sorted(runs):
        at, end = start + offset, start + offset + timedelta(minutes=30)
        count += 1
        # The counter moves first, the operating mode follows with a delay.
        events += [
            (at, "number_of_starts", count),
            (at + timedelta(seconds=20), "priority", mode),
            (at + timedelta(seconds=20), "frequency", 50),
            (at + timedelta(seconds=20), "compressor_status", 60),
            (end, "frequency", 0),
            (end, "compressor_status", 20),
            (end, "priority", 10),
        ]
    return events


def test_fair_comparison() -> None:
    """Start values are compared within the same temperature band."""
    second, third = T0 + timedelta(days=2), T0 + timedelta(days=4)
    events = [
        *winter(T0, 2, -300, 4.0, 6),
        *winter(second, 2, -220, 4.5, 3),
        *winter(third, 2, -220, -1.0, 2),
    ]
    result = replay(events, T0, T0 + timedelta(days=6))
    rows = {row["start_value"]: row for row in result.by_start_value()}
    assert rows[-300] | {} == rows[-300] | {
        "start_value": -300,
        "days": 2.0,
        "starts_per_day": 4.0,
        "runtime_per_start": 29,
        "outdoor": 4.0,
        "kwh_per_day": None,
        "room": None,
    }
    assert rows[-220]["starts_per_day"] == 10.0
    # The colder days do not distort the comparison.
    assert [
        (row["from"], row["to"], row["start_value"], row["starts_per_day"])
        for row in result.comparison()
    ] == [(3, 6, -300, 4.0), (3, 6, -220, 8.0)]
    restored = ZoneEvaluation.from_dict(json.loads(json.dumps(result.as_dict())))
    assert restored.buckets == result.buckets


def test_gaps_and_summer_are_left_out() -> None:
    """Outages and the time above the heating stop do not count."""
    events = winter(T0, 2, -300, 4.0, 6)
    events += [
        (T0 + timedelta(hours=10), key, None) for key in ("outdoor_raw", "priority")
    ]
    events += [(T0 + timedelta(hours=34), "outdoor_raw", 4.0)]
    events += [(T0 + timedelta(hours=40), "nibe_avg", 12.0)]
    result = replay(events, T0, T0 + timedelta(days=2))
    assert 0.6 <= result.days <= 0.7
    assert result.by_start_value()[0]["starts_per_day"] is None


def test_start_found_right_after_a_restart_counts() -> None:
    """The first look after a start of Home Assistant keeps a start it just found."""
    readings: dict[str, float | None] = {
        "start_value": -300,
        "outdoor_raw": 4.0,
        "nibe_avg": 4.0,
        "heating_stop": 11,
        "priority": 30,
        "frequency": 40,
    }
    zones = ZoneEvaluation()
    zones.add_start(T0)
    for minute in range(4):
        zones.tick(T0 + timedelta(minutes=minute), readings)
    assert not zones.pending
    assert [bucket.starts for bucket in zones.buckets.values()] == [1]


async def test_live_evaluation(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The evaluation grows every minute, survives a reload and can be reset."""
    await setup(hass, entry)

    async def minutes(count: int) -> None:
        for _ in range(count):
            freezer.tick(60)
            async_fire_time_changed(hass)
            await hass.async_block_till_done()

    await minutes(2)
    pump.set("number_of_starts", 21946.0)
    pump.set("priority", 30)
    pump.set("frequency", 45)
    await minutes(20)
    buckets = entry.runtime_data._zones.buckets
    assert list(buckets) == [(-300, 0)]
    assert buckets[-300, 0].starts == 1
    assert 19 * 60 <= buckets[-300, 0].runtime <= 21 * 60

    await hass.config_entries.async_unload(entry.entry_id)
    await setup(hass, entry)
    assert entry.runtime_data._zones.buckets[-300, 0].starts == 1
    await hass.services.async_call(
        "button",
        "press",
        {"entity_id": entity_id(hass, entry, "button", "reset_zones")},
        blocking=True,
    )
    assert entry.runtime_data._zones.buckets == {}
    assert value(hass, entry, "zone_evaluation") == "0.0"


async def test_table(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The dashboard table renders with and without data."""
    coordinator = await setup(hass, entry)

    def render() -> str:
        views = async_build_dashboard(hass, entry)["views"]
        cards = [card for section in views[1]["sections"] for card in section["cards"]]
        return "\n".join(
            Template(card["content"], hass).async_render(parse_result=False)
            for card in cards
            if "sensor.nibe_startwert_automatik_auswertung_je_startwert"
            in card.get("content", "")
        )

    assert "Noch keine Daten" in render()
    later = T0 + timedelta(days=2)
    events = [*winter(T0, 2, -300, 4.0, 6), *winter(later, 2, -220, 4.5, 3)]
    coordinator._zones = replay(events, T0, T0 + timedelta(days=4))
    coordinator.async_refresh_data()
    await hass.async_block_till_done()
    lines = render().splitlines()
    assert "| **-300** | 4,0 | 29 | 4,0 | 2,0 |" in lines
    assert "| 3 bis 6 | **-220** | 8,0 | 29 |" in lines


async def test_backfill_from_recorder(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    now: datetime,
    freezer: FrozenDateTimeFactory,
    entry: MockConfigEntry,
) -> None:
    """Recorded days are evaluated during the first setup."""
    freezer.move_to(now - timedelta(days=2))
    pump = HeatPump(hass)
    for timestamp, key, reading in winter(now - timedelta(days=2), 2, -300, 4.0, 6):
        if timestamp <= now:
            freezer.move_to(max(timestamp, now - timedelta(days=2)))
            pump.set(key, reading)
            assert ENTITIES[key]
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)
    freezer.move_to(now)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    row = entry.runtime_data.data.zones[0]
    assert row["starts_per_day"] == 4.0
    assert row["runtime_per_start"] == 29


@pytest.mark.parametrize("key", ["room", "reference_room"])
async def test_same_sensor_twice(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry, key: str
) -> None:
    """The outdoor sensor still counts if it is also chosen as a room."""
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, key: ENTITIES["outdoor_raw"]}
    )
    await setup(hass, entry)
    pump.set("outdoor_raw", -12.0)
    await hass.async_block_till_done()
    now = dt_util.utcnow()
    outdoor = entry.runtime_data._outdoor
    assert outdoor.values(now, now + timedelta(seconds=1)) == [-12.0]


async def test_reference_room_is_only_shown(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Adding the reference room keeps the counted days and all other values."""
    await setup(hass, entry)
    for _ in range(20):
        freezer.tick(60)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    before = entry.runtime_data._zones.as_dict()
    assert before["buckets"]
    data = entry.runtime_data.data

    hass.states.async_set("sensor.bath", "15", {"unit_of_measurement": "°C"})
    await hass.config_entries.async_unload(entry.entry_id)
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            "reference_room": "sensor.bath",
            "reference_room_target": 23.0,
        },
    )
    await setup(hass, entry)
    coordinator = entry.runtime_data
    assert coordinator._zones.as_dict()["buckets"] == before["buckets"]
    assert "reference_room" not in coordinator._monitor_keys()

    def row() -> dict[str, str] | None:
        return next(
            (r for r in coordinator.data.checks if "Referenzraum" in r["name"]), None
        )

    # Half a day of readings is needed before the mean says something.
    assert row() is None
    now = dt_util.utcnow()
    coordinator._reference_room._samples.clear()
    coordinator._reference_room.add(now - timedelta(hours=24), 15.0)
    coordinator._reference_room.add(now - timedelta(hours=12), 17.0)
    coordinator.async_refresh_data()
    assert row() is not None
    assert (row()["value"], row()["icon"]) == ("16,0 °C", "⚠️")
    assert coordinator.data.summary == data.summary
    assert coordinator.data.monitoring.curve_advice == data.monitoring.curve_advice
    assert pump.writes == []
    # A fresh room sensor does not hide that the heat pump went silent.
    freezer.tick(3 * 3600)
    hass.states.async_set("sensor.bath", "16", {"unit_of_measurement": "°C"})
    assert coordinator._data_age(dt_util.utcnow()) >= timedelta(hours=3)


@pytest.mark.parametrize(
    ("house", "reference", "state", "words"),
    [
        (22.0, None, "lower", "um 1 senken prüfen"),
        (22.0, 23.0, "lower", "um 1 senken prüfen"),
        (22.0, 21.5, "ok", "Verteile zuerst die Wärme besser"),
        (20.0, 21.5, "raise", "um 1 anheben prüfen"),
        (22.0, 25.0, "lower", "um 1 senken prüfen"),
    ],
    ids=["missing", "fits", "cool_in_warm_house", "cool_in_cool_house", "warm"],
)
async def test_heating_curve_sensor_and_overview_agree(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
    house: float,
    reference: float | None,
    state: str,
    words: str,
) -> None:
    """Sensor and overview give the same advice, the control stays the same."""
    hass.states.async_set("sensor.house", "21", {"unit_of_measurement": "°C"})
    hass.states.async_set("sensor.bath", "23", {"unit_of_measurement": "°C"})
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            "room": "sensor.house",
            "room_target": 21.0,
            "reference_room": "sensor.bath",
            "reference_room_target": 23.0,
        },
    )
    await setup(hass, entry)
    coordinator = entry.runtime_data
    before = coordinator.data
    monkeypatch.setattr(
        Monitor,
        "mean_of",
        lambda _self, _today, _count, key: house if key == "room" else None,
    )
    coordinator._reference_room._samples.clear()
    if reference is not None:
        start = dt_util.utcnow() - timedelta(hours=24)
        coordinator._reference_room.add(start, reference)
    coordinator.async_refresh_data()
    await hass.async_block_till_done()

    assert value(hass, entry, "heating_curve") == state
    hints = {row["name"]: row["hint"] for row in coordinator.data.checks}
    assert words in hints["Heizkurve (Raum Ø 7 Tage)"]
    assert ("Referenzraum (Ø 24 h)" in hints) is (reference is not None)
    assert coordinator.data.summary == before.summary
    assert coordinator.data.target == before.target
    assert pump.writes == []
