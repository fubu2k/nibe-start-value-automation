"""Spread between supply and return: by output, settling time and stored data."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.recorder.common import (
    async_wait_recording_done,
    do_adhoc_statistics,
)

from homeassistant.components.recorder import Recorder
from homeassistant.components.recorder.statistics import (
    get_metadata,
    statistics_during_period,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er, issue_registry as ir
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.nibe_gm.const import DOMAIN
from custom_components.nibe_gm.monitor import Day, Monitor
from custom_components.nibe_gm.ratings import Values, checks

from .conftest import HeatPump
from .test_control import entity_id, setup
from .test_safety import minutes

HEATS = {
    "priority": 30,
    "frequency": 40,
    "defrost": 0,
    "supply_actual": 32.0,
    "return_line": 28.0,
    "flow": 8.0,
}
MORNING = datetime(2026, 12, 1, 6, tzinfo=UTC)


def run(monitor: Monitor, begin: int, end: int, **changes: float | None) -> Day:
    """Feed one reading a minute, from minute begin up to and including end."""
    for minute in range(begin, end + 1):
        now = MORNING + timedelta(minutes=minute)
        monitor.tick(now, now, {**HEATS, **changes}, 55.0)
    return monitor.days["2026-12-01"]


def test_spread_by_output() -> None:
    """The spread is collected separately below and from 50 Hz."""
    monitor = Monitor()
    run(monitor, 0, 30, frequency=0)
    run(monitor, 31, 66, frequency=49.9)
    day = run(monitor, 67, 106, frequency=50, return_line=26.0)
    assert day.get("spread_low_s") == 20 * 60
    assert day.get("spread_low") / day.get("spread_low_s") == pytest.approx(4.0)
    assert day.get("spread_high_s") == 40 * 60
    assert day.get("spread_high") / day.get("spread_high_s") == pytest.approx(6.0)
    # The existing sensor keeps the mean over both.
    assert day.get("spread_s") == 60 * 60
    assert day.get("spread") == day.get("spread_low") + day.get("spread_high")


def test_limit_of_high_output_is_adjustable() -> None:
    """The option decides what counts as high output."""
    monitor = Monitor()
    for minute in range(31):
        now = MORNING + timedelta(minutes=minute)
        monitor.tick(now, now, HEATS, 55.0, 40.0)
    day = monitor.days["2026-12-01"]
    assert day.get("spread_high_s") > 0
    assert day.get("spread_low_s") == 0


@pytest.mark.parametrize(
    "interruption",
    [
        {"frequency": 0},
        {"defrost": 1},
        {"priority": 20},
        {"frequency": None},
    ],
)
def test_spread_settles_first(interruption: dict[str, float | None]) -> None:
    """The first 15 minutes after a start, a defrost and hot water do not count."""
    monitor = Monitor()
    run(monitor, 0, 1, frequency=0)
    # The compressor is first seen running in minute 2.
    assert run(monitor, 2, 17, return_line=10.0).get("spread_s") == 0
    assert run(monitor, 18, 27).get("spread_s") == 10 * 60
    # Nothing counts during the interruption and in the 15 minutes after it.
    run(monitor, 28, 32, **interruption, return_line=10.0)
    assert run(monitor, 33, 48, return_line=10.0).get("spread_s") == 10 * 60
    day = run(monitor, 49, 58)
    assert day.get("spread_s") == 20 * 60
    assert day.get("spread") / day.get("spread_s") == pytest.approx(4.0)


def test_spread_settles_again_after_a_gap() -> None:
    """After a restart or an outage, nobody knows since when it has been heating."""
    monitor = Monitor()
    before = run(monitor, 0, 30).get("spread_s")
    assert before > 0
    assert run(monitor, 60, 76).get("spread_s") == before
    assert run(monitor, 77, 80).get("spread_s") > before


async def test_stored_data_of_older_versions(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    hass_storage: dict[str, Any],
) -> None:
    """Days stored before 1.13 keep their spread, without a rating by output."""
    await setup(hass, entry)
    await hass.config_entries.async_unload(entry.entry_id)
    monitor = hass_storage[DOMAIN]["data"]["monitor"]
    monitor["days"] = {
        "2026-12-16": {
            "values": {"spread": 9000.0, "spread_s": 3000.0},
            "bands": {},
            "gm_min": None,
        }
    }
    # Options saved before 1.13 and 1.14 do not know the new limits either.
    old = {
        key: item
        for key, item in entry.options.items()
        if key not in ("flow_min", "high_output_from", "mild_defrost_limit")
    }
    hass.config_entries.async_update_entry(entry, options=old)
    await setup(hass, entry)
    sensor = entity_id(hass, entry, "sensor", "spread_today")
    assert hass.states.get(sensor).state == "3.0"
    registry = er.async_get(hass)
    assert registry.async_get(sensor).unique_id == f"{entry.entry_id}_spread_today"
    data = entry.runtime_data.data
    assert data.monitoring.spread_low_today is None
    assert data.monitoring.spread_high_today is None
    assert not [row for row in data.checks if "Spreizung" in row["name"]]
    assert entry.runtime_data.settings.flow_min == 7.2
    assert entry.runtime_data.settings.high_output_from == 50.0
    assert entry.runtime_data.settings.mild_defrost_limit == 10.0


async def test_spread_reaches_the_overview(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The coordinator collects by output and rates only the high one."""
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "high_output_from": 60, "flow_min": 5.4}
    )
    await setup(hass, entry)
    for key, reading in (("priority", 30), ("return_line", 28), ("supply_actual", 30)):
        pump.set(key, reading)

    async def heat(frequency: int, count: int) -> dict[str, str]:
        pump.set("frequency", frequency)
        await minutes(hass, freezer, count)
        rows = entry.runtime_data.data.checks
        return {
            row["name"]: row["icon"]
            for row in rows
            if row["name"].startswith(("Spreizung", "Durchfluss"))
        }

    low = "Spreizung bei wenig Leistung (heute)"
    high = "Spreizung bei viel Leistung (heute, ab 60 Hz)"
    flow = "Durchfluss beim Heizen (heute)"
    assert await heat(55, 25) == {low: "ℹ️", flow: "ℹ️"}
    assert await heat(55, 10) == {low: "ℹ️", flow: "✅"}
    assert await heat(60, 20) == {low: "ℹ️", high: "ℹ️", flow: "✅"}
    assert await heat(60, 15) == {low: "ℹ️", high: "⚠️", flow: "✅"}


def test_flow_needs_no_return_sensor() -> None:
    """The flow is evaluated on its own, also without the return temperature."""
    day = run(Monitor(), 0, 10, return_line=None)
    assert day.get("flow") / day.get("flow_s") == pytest.approx(8.0)
    assert day.get("spread_s") == 0


async def with_spread(
    hass: HomeAssistant, entry: MockConfigEntry, hass_storage: dict[str, Any]
) -> str:
    """Set up with a stored spread of 3 K today and return the sensor."""
    await setup(hass, entry)
    await hass.config_entries.async_unload(entry.entry_id)
    hass_storage[DOMAIN]["data"]["monitor"]["days"] = {
        dt_util.now().date().isoformat(): {
            "values": {"spread": 9000.0, "spread_s": 3000.0},
            "bands": {},
            "gm_min": None,
        }
    }
    await setup(hass, entry)
    return entity_id(hass, entry, "sensor", "spread_today")


async def test_spread_in_degrees_celsius(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    hass_storage: dict[str, Any],
) -> None:
    """3 K of difference are 3 °C or 5.4 °F of difference, not -270 °C."""
    sensor = await with_spread(hass, entry, hass_storage)
    registry = er.async_get(hass)
    for unit, reading in (("°C", 3.0), ("°F", 5.4), ("K", 3.0)):
        registry.async_update_entity_options(
            sensor, "sensor", {"unit_of_measurement": unit}
        )
        await hass.async_block_till_done()
        state = hass.states.get(sensor)
        assert state.attributes["unit_of_measurement"] == unit
        assert float(state.state) == pytest.approx(reading)


@pytest.mark.parametrize(
    ("recorded", "chosen"),
    [("K", "K"), ("K", "°C"), ("°C", "°C")],
    ids=["never_changed", "changed_later", "changed_from_the_start"],
)
async def test_long_term_statistics_go_on(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    hass_storage: dict[str, Any],
    freezer: FrozenDateTimeFactory,
    recorded: str,
    chosen: str,
) -> None:
    """Statistics from before the fix stay and continue in the same row.

    Also if the user had chosen °C. The statistics keep the unit they began with.
    """
    assert await async_setup_component(hass, "sensor", {})
    start = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    # Before the period that counts
    freezer.move_to(start - timedelta(minutes=10))
    sensor = await with_spread(hass, entry, hass_storage)
    await hass.config_entries.async_unload(entry.entry_id)
    await async_wait_recording_done(hass)
    freezer.move_to(start + timedelta(minutes=1))
    # As version 1.16.0 reported it
    hass.states.async_set(
        sensor,
        "4.0" if recorded == "K" else "-269.15",
        {
            "device_class": "temperature",
            "state_class": "measurement",
            "unit_of_measurement": recorded,
        },
    )
    await async_wait_recording_done(hass)
    do_adhoc_statistics(hass, start=start)
    await async_wait_recording_done(hass)

    def metadata() -> dict[str, Any]:
        found = get_metadata(hass, statistic_ids={sensor})
        assert list(found) == [sensor]
        number, row = found[sensor]
        return {**row, "number": number}

    old = await recorder_mock.async_add_executor_job(metadata)
    assert old["unit_class"] == "temperature"

    hass.states.async_remove(sensor)
    await async_wait_recording_done(hass)
    freezer.move_to(start + timedelta(minutes=6))
    if chosen != "K":
        er.async_get(hass).async_update_entity_options(
            sensor, "sensor", {"unit_of_measurement": chosen}
        )
    await setup(hass, entry)
    assert hass.states.get(sensor).state == "3.0"
    await async_wait_recording_done(hass)
    do_adhoc_statistics(hass, start=start + timedelta(minutes=5))
    await async_wait_recording_done(hass)

    new = await recorder_mock.async_add_executor_job(metadata)
    # The same row, only with the right kind of conversion
    assert new == {**old, "unit_class": "temperature_delta"}
    rows = await recorder_mock.async_add_executor_job(
        partial(
            statistics_during_period,
            hass,
            start,
            None,
            {sensor},
            "5minute",
            None,
            {"max", "min"},
        )
    )
    first, second = rows[sensor]
    assert first["max"] == pytest.approx(4.0 if recorded == "K" else -269.15)
    assert second["min"] == pytest.approx(3.0)
    assert not [
        issue for domain, issue in ir.async_get(hass).issues if domain == "sensor"
    ]


def test_heating_water_by_outdoor_temperature() -> None:
    """Supply, return, spread and flow per band, only once they have settled."""
    monitor = Monitor()
    start = datetime(2026, 12, 1, 8, tzinfo=UTC)
    readings: dict[str, float | None] = {
        "outdoor_raw": 1.0,
        "priority": 30,
        "frequency": 40,
        "defrost": 0,
        "supply_actual": 30.0,
        "return_line": 25.5,
        "flow": 6.0,
    }
    for minute in range(121):
        if minute == 100:
            # The last minutes in another band are too short for a row.
            readings["outdoor_raw"] = 4.0
        now = start + timedelta(minutes=minute)
        monitor.tick(now, now, readings, 55.0)
    row = {"from": 0, "to": 3, "supply": 30.0, "return": 25.5, "spread": 4.5}
    assert monitor.heating_rows(7.2) == [
        # The first 15 minutes after the start do not count.
        {**row, "hours": 1.4, "flow": 6.0, "flow_ok": False}
    ]
    assert monitor.heating_rows(5.0)[0]["flow_ok"] is True
    again = Monitor.from_dict(monitor.as_dict())
    assert again.heating_bands == monitor.heating_bands
    assert not again.bands_missing


def test_heating_bands_of_older_data() -> None:
    """Data from before version 1.23 is filled later, and says so until then."""
    stored = Monitor().as_dict()
    del stored["heating_bands"]
    monitor = Monitor.from_dict(stored)
    assert monitor.bands_missing
    assert "heating_bands" not in monitor.as_dict()
    broken = {**Monitor().as_dict(), "heating_bands": [["2026-12", 0, 1.0], "x"]}
    assert Monitor.from_dict(broken).heating_bands == {}


def test_flow_during_a_defrost() -> None:
    """The heat pump needs more water then, so it has its own rating."""
    monitor = Monitor()
    start = datetime(2026, 12, 1, 8, tzinfo=UTC)
    for minute in range(21):
        now = start + timedelta(minutes=minute)
        readings: dict[str, float | None] = {"defrost": 1, "flow": 10.0}
        monitor.tick(now, now, readings, 55.0)
    flow, minutes = monitor.defrost_flow(start.date())
    assert (flow, minutes) == (10.0, 20.0)

    def rated(minutes: float) -> list[tuple[str, str]]:
        rows = checks(Values(defrost_flow=10.0, defrost_flow_minutes=minutes))
        return [(row.as_dict()["icon"], row.guide) for row in rows]

    assert rated(minutes) == [("⚠️", "mind. 11,4 l/min")]
    assert rated(5.0) == [("ℹ️", "erst ab 15 min Messzeit")]
