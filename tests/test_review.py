"""Findings of the review of the whole code that touch a write."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.nibe_gm.compare import CompareZone, Comparison
from custom_components.nibe_gm.const import STALE_AFTER
from custom_components.nibe_gm.coordinator import NibeGmCoordinator
from custom_components.nibe_gm.history import StepHistory
from custom_components.nibe_gm.logic import CheckResult, compute_target

from .conftest import ENTITIES, HeatPump
from .test_control import press, setup, switch, value

T0 = datetime(2026, 12, 1, tzinfo=UTC)


@pytest.mark.parametrize(
    ("key", "reading", "result"),
    [
        ("defrost", 1, CheckResult.DEFROST),
        ("priority", 20, CheckResult.HOT_WATER),
        ("connectivity", "off", CheckResult.OFFLINE),
        ("compressor_status", 40, CheckResult.COMPRESSOR_STARTING),
    ],
)
async def test_no_write_if_something_begins_while_the_lock_is_saved(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    key: str,
    reading: object,
    result: CheckResult,
) -> None:
    """The checks are repeated right before the command goes out."""
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    coordinator = entry.runtime_data
    original = coordinator._async_lock_saved

    async def saved() -> bool:
        """Save, and let the heat pump report something in that moment."""
        pump.set(key, reading)
        return await original()

    coordinator._async_lock_saved = saved  # type: ignore[method-assign]
    await press(hass, entry)
    assert pump.writes == []
    assert value(hass, entry, "last_result") == result
    # Neither a lock nor a counted write is left.
    assert coordinator.last_attempt is None
    assert value(hass, entry, "writes") == "18"
    assert coordinator._monitor.changes == []
    # Without anything in between, the same check writes.
    coordinator._async_lock_saved = original  # type: ignore[method-assign]
    pump.set(key, {"connectivity": "on", "compressor_status": 20}.get(key, 10))
    if key == "defrost":
        pump.set(key, 0)
    await press(hass, entry)
    assert pump.writes == [-220]


async def test_second_value_keeps_its_zone_after_the_comparison(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Back to the normal value with the buffer, never to another zone."""
    await setup(hass, entry)
    coordinator = entry.runtime_data
    now = dt_util.utcnow()
    assert compute_target(5.2, -250, coordinator._active_settings(now)) == -300
    ended = Comparison(CompareZone.TRANSITION, -220, -250, now - timedelta(days=20))
    coordinator._compared = ended
    settings = coordinator._active_settings(now)
    # 5.2 °C is within the buffer of the threshold of 5 °C.
    assert compute_target(5.2, -250, settings) == -220
    assert compute_target(1.8, -250, settings) == -220
    # Clearly mild: one stage, as from the normal value.
    assert compute_target(9.0, -250, settings) == -300
    # Other values are not affected.
    assert compute_target(5.2, -260, settings) == -300
    # A second value that does not fit the stages any more is like any other.
    coordinator.async_change_setting("stage_warm", -240.0)
    assert coordinator._active_settings(now).resting is None


async def test_comparison_that_never_began_leaves_no_result(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Choosing a zone and ending it before the weather fits compares nothing."""
    await setup(hass, entry)
    coordinator = entry.runtime_data
    earlier = Comparison(CompareZone.MILD, -300, -250, T0)
    coordinator._compared = earlier
    coordinator._comparison = Comparison(CompareZone.TRANSITION, -220, -250, None)
    coordinator._end_comparison(finished=False)
    assert coordinator._comparison is None
    assert coordinator._compared is earlier


async def test_foreign_outdoor_sensor_does_not_hide_old_readings(
    hass: HomeAssistant, entry: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    """A stuck myUplink is noticed, although another sensor goes on reporting."""
    registry = er.async_get(hass)
    for key in ("start_value", "supply_actual", "degree_minutes", "outdoor_raw"):
        domain, object_id = ENTITIES[key].split(".")
        registry.async_get_or_create(
            domain,
            "weather_station" if key == "outdoor_raw" else "myuplink",
            f"x-{key}",
            suggested_object_id=object_id,
        )
    pump = HeatPump(hass)
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    coordinator = entry.runtime_data
    freezer.tick(STALE_AFTER + timedelta(minutes=15))
    # Only the outdoor sensor of the other integration reports.
    pump.set("outdoor_raw", "0.1")
    await hass.async_block_till_done()
    assert coordinator._data_age(dt_util.utcnow()) > STALE_AFTER
    assert coordinator._snapshot(dt_util.utcnow()).stale
    await press(hass, entry)
    assert pump.writes == []
    assert value(hass, entry, "last_result") == CheckResult.STALE


def test_fahrenheit_is_converted() -> None:
    """Home Assistant with US units reports temperatures in °F."""

    def reading(key: str, number: str, unit: str) -> float | None:
        state = State("sensor.x", number, {"unit_of_measurement": unit})
        return NibeGmCoordinator._plausible(key, state)

    for key in ("outdoor_raw", "nibe_avg", "supply_actual", "room", "hot_water_top"):
        assert reading(key, "9", "°F") == pytest.approx(-12.78, abs=0.01)
        assert reading(key, "9", "°C") == 9
    # The heat pump counts in other units, they stay as they are.
    assert reading("degree_minutes", "-300", "°F") == -300
    assert reading("frequency", "40", "Hz") == 40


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
