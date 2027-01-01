"""Findings of the review of control and timing."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch
from zoneinfo import ZoneInfo

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er, issue_registry as ir
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.nibe_gm.const import DOMAIN
from custom_components.nibe_gm.coordinator import NibeGmCoordinator
from custom_components.nibe_gm.coordinator_write import EXTERNAL
from custom_components.nibe_gm.history import StepHistory
from custom_components.nibe_gm.logic import CheckResult, evaluate

from .conftest import ENTITIES, START, HeatPump
from .test_control import fail_check, press, setup, switch, value
from .test_logic import GOOD as SNAPSHOT, SETTINGS


async def next_minute(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Let one minute pass."""
    freezer.tick(60)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_late_confirmations_do_not_turn_the_automation_off(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Two writes arrive a minute after the timeout. Both are no errors."""
    pump.confirms = False
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    for _ in range(2):
        pump.set("start_value", -300.0)
        pump.poll()
        await fail_check(hass, entry, freezer)
        assert coordinator.errors == 1
        locked_until = coordinator.last_attempt
        pump.set("start_value", -220.0)
        await next_minute(hass, freezer)
        assert value(hass, entry, "errors") == "0"
        assert value(hass, entry, "last_result") == "changed"
        assert coordinator._monitor.changes[-1]["result"] == CheckResult.CHANGED
        # The lock time does not change.
        assert coordinator.last_attempt == locked_until
        # Going back to -300 counts as a write too, so 12 hours are not enough.
        freezer.tick(timedelta(hours=24, minutes=1))
    assert len(pump.writes) == 2
    assert coordinator.enabled
    assert ir.async_get(hass).async_get_issue(DOMAIN, "self_disabled") is None


async def test_another_value_is_no_late_confirmation(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The error stays while the heat pump reports something else."""
    pump.confirms = False
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await fail_check(hass, entry, freezer)
    for reported in (-300.0, -400.0, "unavailable"):
        pump.set("start_value", reported)
        await next_minute(hass, freezer)
        assert entry.runtime_data.errors == 1


async def test_error_in_the_figures_does_not_swallow_the_command(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """A write that was locked and counted is also sent."""
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    # The error itself is still reported by the event loop.
    hass.loop.set_exception_handler(lambda _loop, _context: None)
    with patch.object(NibeGmCoordinator, "_calculate", side_effect=ZeroDivisionError):
        coordinator.async_start_check()
        task = coordinator._check_task
        assert task is not None
        await asyncio.wait([task])
    assert isinstance(task.exception(), ZeroDivisionError)
    assert pump.writes == [-220]
    assert coordinator.writes == 19
    assert coordinator.last_result is CheckResult.CHANGED


async def test_error_in_an_evaluation_does_not_stop_the_control(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The target is followed although the monitoring fails."""
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    coordinator._settling.target = None
    with (
        patch(
            "custom_components.nibe_gm.monitor.Monitor.tick",
            side_effect=ZeroDivisionError,
        ),
        pytest.raises(ZeroDivisionError),
    ):
        coordinator._async_tick(coordinator.data.last_check)
    assert coordinator._settling.target == -220


def test_history_window_with_a_local_start() -> None:
    """Only the window counts, also if it begins at a local midnight."""
    history = StepHistory(timedelta(days=15))
    base = datetime(2026, 12, 1, tzinfo=UTC)
    for hour in range(240):
        history.add(base + timedelta(hours=hour), None if hour % 7 == 0 else hour)
    start = datetime(2026, 12, 5, tzinfo=ZoneInfo("Europe/Berlin"))
    end = base + timedelta(hours=98, minutes=30)
    # 23:00 UTC of the day before is hour 95.
    assert list(history.segments(start, end)) == [
        (base + timedelta(hours=95), base + timedelta(hours=96), 95),
        (base + timedelta(hours=96), base + timedelta(hours=97), 96),
        (base + timedelta(hours=97), base + timedelta(hours=98), 97),
    ]
    assert history.values(start, end) == [95, 96, 97]


async def outside(
    hass: HomeAssistant, pump: HeatPump, freezer: FrozenDateTimeFactory, new: float
) -> None:
    """Change the start value from outside and let a minute pass."""
    pump.set("start_value", new)
    await next_minute(hass, freezer)


async def test_changes_from_outside_are_counted_and_reported(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The second change within a week is reported, and only while it is on."""
    coordinator = await setup(hass, entry)
    issues = ir.async_get(hass)
    await next_minute(hass, freezer)
    await outside(hass, pump, freezer, -450.0)
    assert coordinator.writes == 19
    assert coordinator._monitor.changes[-1] == {
        "time": coordinator._monitor.changes[-1]["time"],
        "from": -300,
        "to": -450,
        "outdoor": 0.0,
        "forecast": False,
        "result": EXTERNAL,
        "actor": "outside",
        "by": None,
    }
    # An outage in between is no change.
    pump.set("start_value", "unavailable")
    await next_minute(hass, freezer)
    await outside(hass, pump, freezer, -450.0)
    assert coordinator.writes == 19

    await outside(hass, pump, freezer, -220.0)
    assert coordinator.writes == 20
    assert issues.async_get_issue(DOMAIN, "foreign_writes") is None
    await switch(hass, entry, "turn_on")
    await next_minute(hass, freezer)
    assert issues.async_get_issue(DOMAIN, "foreign_writes") is not None
    assert pump.writes == []

    freezer.tick(timedelta(days=7))
    await next_minute(hass, freezer)
    assert issues.async_get_issue(DOMAIN, "foreign_writes") is None


async def test_own_writes_are_no_changes_from_outside(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Neither the write itself nor a cloud that is a little behind counts."""
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await next_minute(hass, freezer)
    await press(hass, entry)
    assert coordinator.last_result is CheckResult.CHANGED
    for reported in (-220.0, -300.0, -220.0):
        await outside(hass, pump, freezer, reported)
    assert coordinator.writes == 19
    assert len(coordinator._monitor.changes) == 1

    # Later, the old value is a change from outside.
    freezer.tick(timedelta(minutes=10))
    await outside(hass, pump, freezer, -300.0)
    assert coordinator.writes == 20
    assert coordinator._monitor.changes[-1]["result"] == EXTERNAL


async def test_unconfirmed_write_is_no_change_from_outside(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The heat pump keeps its old value, or takes the new one much later."""
    pump.confirms = False
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await fail_check(hass, entry, freezer)
    freezer.tick(timedelta(hours=2))
    await outside(hass, pump, freezer, -300.0)
    await outside(hass, pump, freezer, -220.0)
    assert coordinator.writes == 19
    assert coordinator.errors == 0
    assert len(coordinator._monitor.changes) == 1


async def test_change_from_outside_while_home_assistant_was_off(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    hass_storage: dict[str, Any],
) -> None:
    """The last known value survives a restart, but not another heat pump."""
    await setup(hass, entry)
    await next_minute(hass, freezer)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert hass_storage[DOMAIN]["data"]["known_start"] == [START, -300.0]
    pump.set("start_value", -400.0)
    coordinator = await setup(hass, entry)
    await next_minute(hass, freezer)
    assert coordinator.writes == 19

    assert await hass.config_entries.async_unload(entry.entry_id)
    hass_storage[DOMAIN]["data"]["known_start"] = ["number.another", -100.0]
    coordinator = await setup(hass, entry)
    await next_minute(hass, freezer)
    assert coordinator.writes == 19

    assert await hass.config_entries.async_unload(entry.entry_id)
    hass_storage[DOMAIN]["data"]["known_start"] = "damaged"
    coordinator = await setup(hass, entry)
    await next_minute(hass, freezer)
    assert coordinator.writes == 19


async def test_change_from_outside_while_the_lock_is_saved(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Taking a write back removes its own entry, not the newest one."""
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    foreign = {"time": "2026-12-16T09:00:00+00:00", "result": EXTERNAL}

    async def not_saved() -> bool:
        coordinator._monitor.log_change(foreign, 100)
        return False

    coordinator._async_lock_saved = not_saved  # type: ignore[method-assign]
    await press(hass, entry)
    assert pump.writes == []
    assert coordinator.writes == 18
    assert coordinator._monitor.changes == [foreign]


@pytest.mark.parametrize("with_degree_minutes", [True, False])
async def test_nothing_is_written_while_the_readings_stand_still(
    hass: HomeAssistant,
    now: datetime,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    with_degree_minutes: bool,
) -> None:
    """MyUplink goes on reporting, but nothing changes any more."""
    registry = er.async_get(hass)
    sources = ["start_value", "supply_actual"]
    if with_degree_minutes:
        sources.append("degree_minutes")
    for key in sources:
        domain, name = ENTITIES[key].split(".")
        registry.async_get_or_create(domain, "myuplink", key, suggested_object_id=name)
    assert await async_setup_component(hass, "number", {})
    # After the registry, otherwise the entities would get other names.
    pump = HeatPump(hass)
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    freezer.tick(timedelta(hours=2, minutes=59))
    pump.poll()
    await next_minute(hass, freezer)
    assert value(hass, entry, "status") == "settling"
    freezer.tick(timedelta(minutes=2))
    # An outdoor sensor of another integration goes on.
    pump.set("outdoor_raw", "0.1")
    pump.poll()
    await next_minute(hass, freezer)
    await press(hass, entry)
    if not with_degree_minutes:
        assert pump.writes == [-220]
        return
    assert value(hass, entry, "status") == "stale"
    assert pump.writes == []

    pump.set("degree_minutes", "-51")
    await press(hass, entry)
    assert pump.writes == [-220]


def test_frozen_readings_are_no_news_without_a_write() -> None:
    """In summer, they can stand still for hours."""
    warm = replace(SNAPSHOT, frozen=True, mean=20.0, nibe_avg=20.0)
    assert evaluate(warm, SETTINGS).result is CheckResult.ABOVE_HEATING_STOP
    fits = replace(SNAPSHOT, frozen=True, current=-150)
    assert evaluate(fits, SETTINGS).result is CheckResult.NO_CHANGE
    due = replace(SNAPSHOT, frozen=True)
    assert evaluate(due, SETTINGS).result is CheckResult.STALE


async def test_late_confirmation_after_the_automation_turned_itself_off(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """It stays off, but the change back by hand counts as one from outside."""
    pump.confirms = False
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    coordinator.errors = 1
    await fail_check(hass, entry, freezer)
    assert coordinator.last_result is CheckResult.SELF_DISABLED
    await outside(hass, pump, freezer, -220.0)
    assert not coordinator.enabled
    assert coordinator.errors == 2
    assert coordinator.last_result is CheckResult.SELF_DISABLED
    assert coordinator._monitor.changes[-1]["result"] == CheckResult.CHANGED
    freezer.tick(timedelta(minutes=10))
    await outside(hass, pump, freezer, -300.0)
    assert coordinator.writes == 20
    assert coordinator._monitor.changes[-1]["result"] == EXTERNAL


async def test_cloud_flickers_after_a_late_confirmation(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The old value for a moment is no change from outside."""
    pump.confirms = False
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await fail_check(hass, entry, freezer)
    # As after an update from a version that did not know the value yet
    coordinator._known_start = None
    await outside(hass, pump, freezer, -300.0)
    for reported in (-220.0, -300.0, -220.0):
        await outside(hass, pump, freezer, reported)
    assert coordinator.writes == 19
    assert len(coordinator._monitor.changes) == 1
    assert ir.async_get(hass).async_get_issue(DOMAIN, "foreign_writes") is None


async def test_change_by_hand_is_no_late_confirmation(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Half an hour after our write, the same value comes from outside as well."""
    pump.confirms = False
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await fail_check(hass, entry, freezer)
    await outside(hass, pump, freezer, -400.0)
    freezer.tick(timedelta(minutes=31))
    pump.poll()
    for reported in (-220.0, -300.0):
        await outside(hass, pump, freezer, reported)
    assert coordinator.errors == 1
    results = [item["result"] for item in coordinator._monitor.changes]
    assert results == [CheckResult.NOT_CONFIRMED, *[EXTERNAL] * 3]
    assert coordinator.writes == 22


async def test_change_from_outside_right_before_a_check(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Both changes count, also within the same minute."""
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await next_minute(hass, freezer)
    pump.set("start_value", -450.0)
    await press(hass, entry)
    assert pump.writes == [-220]
    assert coordinator.writes == 20
    assert [item["to"] for item in coordinator._monitor.changes] == [-450, -220]


async def test_a_short_outage_is_no_movement(
    hass: HomeAssistant,
    now: datetime,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Only another number counts, and only with the degree minutes."""
    registry = er.async_get(hass)
    for key in ("start_value", "supply_actual", "degree_minutes"):
        domain, name = ENTITIES[key].split(".")
        registry.async_get_or_create(domain, "myuplink", key, suggested_object_id=name)
    pump = HeatPump(hass)
    coordinator = await setup(hass, entry)

    def report(hours: float, **readings: str) -> bool:
        """Report readings after some hours. Return whether they stand still."""
        freezer.move_to(now + timedelta(hours=hours))
        for key, reading in readings.items():
            pump.set(key, reading)
        return coordinator._frozen(dt_util.utcnow())

    assert not report(2)
    assert not report(2.1, degree_minutes="unavailable", supply_actual="unavailable")
    assert report(3.1, degree_minutes="-50")
    assert not report(3.2, degree_minutes="unavailable", supply_actual="30.0")
    assert not report(3.3, degree_minutes="-51")
    assert report(6.4)
