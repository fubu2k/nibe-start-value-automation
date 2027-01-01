"""The traffic light at its limits and without readings."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from homeassistant.core import HomeAssistant

from custom_components.nibe_gm.logic import CheckResult
from custom_components.nibe_gm.ratings import Level, Values, checks, summary

from .conftest import HeatPump
from .test_control import setup, value

MORNING = datetime(2026, 12, 1, 8, tzinfo=UTC)


def light(**changes: Any) -> tuple[Level, str]:
    """Return the traffic light for a status."""
    values: dict[str, Any] = {
        "now": MORNING,
        "enabled": True,
        "status": CheckResult.NO_CHANGE,
        "last_result": None,
        "paused_until": None,
        "mean": 3.0,
        "heating_stop": 15.0,
        "current": -220,
        "stages": (-300, -220, -150),
        "next_change": None,
        "rows": [],
    }
    return summary(**{**values, **changes})


async def minutes(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, count: int
) -> None:
    """Let minutes pass, minute by minute."""
    for _ in range(count):
        freezer.tick(60)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()


def test_traffic_light_without_readings_while_off() -> None:
    """A heat pump that says nothing is news, also while the automation is off."""
    level, text = light(enabled=False, status=CheckResult.OFFLINE)
    assert level is Level.PROBLEM
    assert "Die Automatik ist aus." in text
    assert "heizt normal" not in text
    level, text = light(enabled=False)
    assert level is Level.GOOD
    assert "heizt normal" in text
    # Warm weather with the automation off: no sentence about waiting.
    _level, text = light(enabled=False, mean=18.0)
    assert "wartet auf kältere Tage" not in text
    _level, text = light(mean=18.0)
    assert "wartet auf kältere Tage" in text


def test_target_that_the_heat_pump_does_not_allow() -> None:
    """The overview says what is wrong and what to do."""
    level, text = light(status=CheckResult.OUT_OF_RANGE, next_change=MORNING)
    assert level is Level.NOTICE
    assert "erlaubt" in text
    assert "Einstellungen" in text
    assert "sobald die Wärmepumpe bereit ist" not in text


def test_ratings_at_their_limits() -> None:
    """A number is rated as it is shown."""

    def row(part: str, **values: Any) -> Any:
        rows = checks(Values(**values))
        return next(item for item in rows if part in item.name)

    for now, level in ((3.8, Level.GOOD), (3.4, Level.NOTICE), (3.3, Level.PROBLEM)):
        rated = row("Arbeitszahl Heizen", cop_month=now, cop_earlier=4.0, cop_band=3)
        assert rated.level is level
    heater = row("Heizstab (heute)", add_heat_hours=0.03)
    assert heater.value == "unter 0,1 h"
    assert heater.level is Level.NOTICE
    assert row("Heizstab (heute)", add_heat_hours=0.0).value == "0,0 h"
    assert row("Abstand zum Heizstab", add_heat_margin_min=299.6).level is Level.GOOD
    assert row("Abstand zum Heizstab", add_heat_margin_min=99.7).level is Level.NOTICE


async def test_overview_while_off(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The automation is off after the setup. An outage still turns the light red."""
    await setup(hass, entry)
    assert value(hass, entry, "summary") == "good"
    pump.set("connectivity", "off")
    await minutes(hass, freezer, 15)
    assert value(hass, entry, "summary") == "problem"
    # A single reading that is missing or does not fit is no news while off,
    # for example right after the setup or on a hot afternoon.
    pump.set("connectivity", "on")
    pump.set("nibe_avg", "unavailable")
    await minutes(hass, freezer, 2)
    assert value(hass, entry, "summary") == "good"


async def test_no_cold_starts_without_the_counter(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Nobody counts the starts then, so there is nothing to rate."""
    data = {key: item for key, item in entry.data.items() if key != "number_of_starts"}
    hass.config_entries.async_update_entry(entry, data=data)
    await setup(hass, entry)
    coordinator = entry.runtime_data
    coordinator._tracker.classified_since = MORNING - timedelta(days=3)
    coordinator.async_refresh_data()
    assert not any("Kaltstarts" in row["name"] for row in coordinator.data.checks)
