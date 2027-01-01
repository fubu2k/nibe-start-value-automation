"""Helpers that several test files need."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant.components.recorder.common import (
    async_wait_recording_done,
)

from homeassistant.core import HomeAssistant
from homeassistant.helpers import (
    entity_registry as er,
)
from homeassistant.setup import async_setup_component

from custom_components.nibe_gm.const import (
    PARAMETER_IDS,
)
from custom_components.nibe_gm.coordinator import NibeGmCoordinator
from custom_components.nibe_gm.monitor import Monitor

from .conftest import ENTITIES, HeatPump

DAY = timedelta(days=1)
HOUR = timedelta(hours=1)
MORNING = datetime(2026, 12, 1, 8, tzinfo=UTC)


async def next_minute(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Let one minute pass."""
    freezer.tick(60)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def outside(
    hass: HomeAssistant, pump: HeatPump, freezer: FrozenDateTimeFactory, new: float
) -> None:
    """Change the start value from outside and let a minute pass."""
    pump.set("start_value", new)
    await next_minute(hass, freezer)


def log(coordinator: NibeGmCoordinator) -> list[tuple[int, int, str]]:
    """Return the changes of the start value, the oldest first."""
    return [
        (item["from"], item["to"], item["result"])
        for item in coordinator._monitor.changes
    ]


def rows(entry: MockConfigEntry) -> list[Any]:
    """Return the results in the list of changes."""
    return [item["result"] for item in entry.runtime_data._monitor.changes]


def reading(meter: float | None, priority: int = 30) -> dict[str, float | None]:
    """Return the readings of one look."""
    return {"energy": meter, "priority": priority, "frequency": 40}


async def pass_hours(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hours: float,
    poll: Callable[[], None],
) -> None:
    """Let time pass in steps of 5 minutes."""
    for _ in range(round(hours * 12)):
        freezer.tick(300)
        poll()
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)


async def registered_pump(hass: HomeAssistant) -> HeatPump:
    """Return a heat pump whose entities belong to myUplink."""
    registry = er.async_get(hass)
    for key, entity_id in ENTITIES.items():
        domain, name = entity_id.split(".")
        registry.async_get_or_create(
            domain, "myuplink", f"x-{PARAMETER_IDS[key]}", suggested_object_id=name
        )
    assert await async_setup_component(hass, "number", {})
    return HeatPump(hass)


async def record_starts(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    now: datetime,
    pump: HeatPump,
    *,
    off: tuple[int, int] = (0, 0),
) -> None:
    """Record 8 days with a cold start every 2 hours and some defrosts.

    "off" are the hours before now without Home Assistant.
    """
    back = False
    for index in range(95):
        begin = now - 8 * DAY + index * 2 * HOUR
        if off[0] <= (now - begin) / HOUR <= off[1]:
            back = True
            continue
        freezer.move_to(begin)
        if back:
            # After a restart, every entity gets a new state.
            back = False
            for entity_id in ENTITIES.values():
                state = hass.states.get(entity_id)
                assert state is not None
                hass.states.async_set(
                    entity_id, state.state, state.attributes, force_update=True
                )
        for key, reading in {
            "priority": 30,
            "compressor_status": 60,
            "frequency": 45,
            "number_of_starts": 22000 + index,
        }.items():
            pump.set(key, reading)
        if index % 4 == 0:
            for minutes, signal in ((30, 1), (35, 0)):
                freezer.move_to(begin + timedelta(minutes=minutes))
                pump.set("defrost", signal)
        freezer.move_to(begin + timedelta(minutes=80))
        pump.set("frequency", 0)
        pump.set("compressor_status", 20)
    freezer.move_to(now)
    await async_wait_recording_done(hass)


def tick(monitor: Monitor, minute: float, readings: dict[str, Any]) -> None:
    """Let the monitor look at the readings."""
    now = MORNING + timedelta(minutes=minute)
    monitor.tick(now, now, readings, 60.0)
