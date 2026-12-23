"""Spread between supply and return: by output, settling time and stored data."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.nibe_gm.const import DOMAIN
from custom_components.nibe_gm.monitor import Day, Monitor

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
