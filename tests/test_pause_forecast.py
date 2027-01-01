"""Pause with an end date and weather forecast."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.nibe_gm.const import DOMAIN
from custom_components.nibe_gm.logic import expected_temperature

from .conftest import HeatPump
from .test_control import entity_id, press, setup, value

WEATHER = "weather.dwd"


async def call(
    hass: HomeAssistant, entry: MockConfigEntry, action: str, key: str, **data: Any
) -> None:
    """Call an action on an own entity."""
    domain, service = action.split(".")
    await hass.services.async_call(
        domain,
        service,
        {"entity_id": entity_id(hass, entry, domain, key), **data},
        blocking=True,
    )
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_pause_ends_by_itself(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Nothing is written during the pause. Afterwards it continues."""
    await setup(hass, entry)
    await call(hass, entry, "switch.turn_on", "automation")
    await call(hass, entry, "select.select_option", "pause", option="1_day")
    assert value(hass, entry, "status") == "paused"
    assert value(hass, entry, "paused_until") == "2026-12-17T09:30:00+00:00"
    assert value(hass, entry, "next_check") == "unknown"
    await press(hass, entry)
    assert value(hass, entry, "last_result") == "paused"

    freezer.move_to("2026-12-16T11:00:00+00:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert pump.writes == []

    # The pause survives a restart.
    await hass.config_entries.async_unload(entry.entry_id)
    await setup(hass, entry)
    assert value(hass, entry, "status") == "paused"

    # Afterwards, the wait for stable weather is long over.
    for _ in range(24 * 6):
        freezer.tick(timedelta(minutes=10))
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
        if dt_util.utcnow() < datetime(2026, 12, 17, 9, 30, tzinfo=UTC):
            assert pump.writes == []
    pause = hass.states.get(entity_id(hass, entry, "select", "pause"))
    assert pause.state == "off"
    assert pump.writes == [-220]


async def test_pause_can_be_ended(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Choosing "no pause" ends it right away."""
    await setup(hass, entry)
    await call(hass, entry, "switch.turn_on", "automation")
    await call(hass, entry, "select.select_option", "pause", option="30_days")
    await call(hass, entry, "select.select_option", "pause", option="off")
    assert value(hass, entry, "status") == "settling"
    assert value(hass, entry, "paused_until") == "unknown"


NOW = datetime(2026, 12, 16, 9, 30, tzinfo=UTC)


def hourly(*values: float) -> list[tuple[datetime, float]]:
    """Return hourly points starting at 09:00."""
    start = NOW - timedelta(minutes=30)
    return [(start + timedelta(hours=k), item) for k, item in enumerate(values)]


def test_only_the_change_is_used() -> None:
    """A station that always reads 2 K less does not shift the result."""
    span = timedelta(hours=6)
    steady = hourly(*[4.0] * 8)
    assert expected_temperature(steady, 6.0, NOW, span) == 6.0
    falling = hourly(4, 3, 2, 1, 0, -1, -2, -3)
    assert expected_temperature(falling, 6.0, NOW, span) == pytest.approx(3.0)


def test_unusable_forecasts() -> None:
    """Old, short or absurd forecasts are ignored."""
    span = timedelta(hours=6)
    good = hourly(*[4.0] * 8)
    assert expected_temperature([], 6.0, NOW, span) is None
    assert expected_temperature(good, None, NOW, span) is None
    assert expected_temperature(good[:4], 6.0, NOW, span) is None
    assert expected_temperature(good, 6.0, NOW + timedelta(days=1), span) is None
    assert expected_temperature(hourly(4, *[-99] * 8), 6.0, NOW, span) is None


class Weather:
    """Simulated weather integration."""

    def __init__(self, hass: HomeAssistant, change: float) -> None:
        self.change = change
        self.fails = False
        hass.states.async_set(WEATHER, "cloudy", {"temperature_unit": "°C"})
        hass.services.async_register(
            "weather",
            "get_forecasts",
            self.forecast,
            supports_response=SupportsResponse.ONLY,
        )

    async def forecast(self, call: ServiceCall) -> dict[str, Any]:
        """Return the forecast: 1 °C now, a step in two hours."""
        assert call.data == {"entity_id": WEATHER, "type": "hourly"}
        if self.fails:
            raise RuntimeError("no data")
        start = dt_util.utcnow().replace(minute=0)
        points = [
            {
                "datetime": (start + timedelta(hours=k)).isoformat(),
                "temperature": 1.0 + (self.change if k > 1 else 0),
            }
            for k in range(48)
        ]
        return {WEATHER: {"forecast": [*points, {"datetime": None}]}}


async def test_forecast_brings_stage_forward(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """An announced cold spell decides, but only if it is switched on."""
    weather = Weather(hass, -6.0)
    pump.set("outdoor_raw", 8.0)
    pump.set("nibe_avg", 8.0)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "weather": WEATHER}
    )
    await setup(hass, entry)
    await call(hass, entry, "switch.turn_on", "automation")
    assert value(hass, entry, "target") == "-300"
    assert value(hass, entry, "decision_basis") == "measured"

    await call(hass, entry, "switch.turn_on", "forecast")
    assert value(hass, entry, "forecast_mean") == "2.5"
    assert value(hass, entry, "decision_basis") == "forecast"
    assert value(hass, entry, "target") == "-220"

    # Without a usable forecast the measured mean decides alone again.
    weather.fails = True
    freezer.tick(timedelta(hours=3, minutes=1))
    pump.poll()
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert value(hass, entry, "decision_basis") == "forecast_missing"
    assert value(hass, entry, "target") == "-300"

    weather.fails = False
    freezer.tick(11)  # *Check now* does not ask again right away
    await press(hass, entry)
    assert pump.writes == [-220]
    assert value(hass, entry, "decision_basis") == "forecast"

    await call(hass, entry, "switch.turn_off", "forecast")
    assert value(hass, entry, "decision_basis") == "measured"


async def test_warmer_forecast_changes_nothing(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The forecast never delays a colder stage."""
    Weather(hass, 12.0)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "weather": WEATHER, "use_forecast": True}
    )
    await setup(hass, entry)
    await press(hass, entry)
    assert value(hass, entry, "forecast_mean") == "11.0"
    assert value(hass, entry, "decision_basis") == "measured"
    assert value(hass, entry, "target") == "-220"


async def test_extras_can_be_removed(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Switched off extras leave no dead entities behind."""
    Weather(hass, 0)
    assert await hass.config_entries.async_setup(entry.entry_id)

    def keys() -> set[str]:
        items = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        prefix = f"{entry.entry_id}_"
        return {item.unique_id.removeprefix(prefix) for item in items}

    extras = {"forecast", "forecast_mean", "decision_basis"}
    zones = {"zone_evaluation", "reset_zones"}
    assert not extras & keys()
    assert zones <= keys()

    async def configure(data: dict[str, Any]) -> None:
        options = hass.config_entries.options
        result = await options.async_init(entry.entry_id)
        result = await options.async_configure(
            result["flow_id"], {"next_step_id": "extras"}
        )
        await options.async_configure(result["flow_id"], data)
        await hass.async_block_till_done()

    await configure(
        {
            "pump_type": "air_water",
            "evaluate_zones": False,
            "weather": WEATHER,
            "forecast_hours": 18,
        }
    )
    assert extras <= keys()
    assert not zones & keys()
    assert entry.runtime_data.settings.forecast == timedelta(hours=18)
    await configure(
        {"pump_type": "air_water", "evaluate_zones": True, "forecast_hours": 12}
    )
    assert entry.options["weather"] is None
    assert not extras & keys()
    assert zones <= keys()
    assert entry.domain == DOMAIN


async def test_check_now_waits_for_the_running_forecast(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """A check never decides while the forecast is still on its way."""
    weather = Weather(hass, -6.0)
    asked = asyncio.Event()
    gate = asyncio.Event()
    calls = 0

    async def slow(service: ServiceCall) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        asked.set()
        await gate.wait()
        return await weather.forecast(service)

    hass.services.async_register(
        "weather", "get_forecasts", slow, supports_response=SupportsResponse.ONLY
    )
    pump.set("outdoor_raw", 8.0)
    pump.set("nibe_avg", 8.0)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "weather": WEATHER}
    )
    await setup(hass, entry)
    await call(hass, entry, "switch.turn_on", "automation")
    pump.writes.clear()
    coordinator = entry.runtime_data
    turned_on = hass.async_create_task(call(hass, entry, "switch.turn_on", "forecast"))
    await asked.wait()
    assert coordinator.async_start_check()
    for _ in range(20):
        await asyncio.sleep(0)
    assert pump.writes == []
    gate.set()
    await turned_on
    await hass.async_block_till_done(wait_background_tasks=True)
    assert calls == 1
    assert value(hass, entry, "decision_basis") == "forecast"
    assert pump.writes == [-220]
