"""Waiting for the heat pump to confirm a write, also if it is late."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from homeassistant.core import HomeAssistant
from homeassistant.helpers import (
    issue_registry as ir,
)
from homeassistant.util import dt as dt_util

from custom_components.nibe_gm.const import DOMAIN
from custom_components.nibe_gm.coordinator_write import EXTERNAL
from custom_components.nibe_gm.logic import CheckResult

from .conftest import START, HeatPump
from .helpers import log, next_minute, outside, rows
from .test_control import fail_check, press, run_until_waiting, setup, switch, value
from .test_robustness import with_options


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


@pytest.mark.parametrize("arrives", [True, False])
async def test_reload_while_a_write_waits(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    arrives: bool,
) -> None:
    """Changes from outside during the wait are not forgotten."""
    pump.confirms = False
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    assert coordinator.async_start_check()
    await run_until_waiting(coordinator)
    pump.set("start_value", -400.0)
    pump.set("start_value", -300.0)
    assert await hass.config_entries.async_unload(entry.entry_id)
    coordinator = await setup(hass, entry)
    if arrives:
        pump.set("start_value", -220.0)
    else:
        freezer.tick(timedelta(minutes=5, seconds=1))
    await coordinator._check_task
    await next_minute(hass, freezer)
    assert coordinator.writes == 21
    assert len(coordinator._writes_24h(dt_util.utcnow())) == 3
    freezer.tick(timedelta(hours=12, minutes=1))
    pump.poll()
    await press(hass, entry)
    assert pump.writes == [-220]


@pytest.mark.parametrize("reload", [False, True])
async def test_write_that_arrived_before_a_long_outage(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    reload: bool,
) -> None:
    """A change back by hand afterwards counts, so there is no third write."""
    pump.confirms = False
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await fail_check(hass, entry, freezer)
    pump.set("start_value", "unavailable")
    await next_minute(hass, freezer)
    freezer.tick(timedelta(hours=7))
    # The connection is back, and the heat pump has our value. The readings come
    # first, so that they are never old when the minute is over.
    pump.poll()
    await outside(hass, pump, freezer, -220.0)
    assert log(coordinator) == [(-300, -220, CheckResult.CHANGED)]
    assert coordinator.errors == 1
    if reload:
        assert await hass.config_entries.async_unload(entry.entry_id)
        coordinator = await setup(hass, entry)
    freezer.tick(timedelta(hours=1))
    pump.poll()
    await outside(hass, pump, freezer, -300.0)
    assert log(coordinator)[-1] == (-220, -300, EXTERNAL)
    assert coordinator.writes == 20
    freezer.tick(timedelta(hours=6))
    pump.poll()
    await press(hass, entry)
    assert len(coordinator._writes_24h(dt_util.utcnow())) == 2
    if not reload:
        # Right after a reload, readings are missing, which also prevents a write.
        assert coordinator.last_result is CheckResult.DAILY_LIMIT
    assert pump.writes == [-220]


async def test_cloud_behind_after_a_reload(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The old value right after a confirmed write is no change, as without one."""
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await press(hass, entry)
    assert await hass.config_entries.async_unload(entry.entry_id)
    coordinator = await setup(hass, entry)
    for reported in (-300.0, -220.0):
        await outside(hass, pump, freezer, reported)
    assert coordinator.writes == 19
    assert len(coordinator._monitor.changes) == 1


async def test_damaged_reports_are_left_out(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    hass_storage: dict[str, Any],
) -> None:
    """They never stop the setup. Those of another heat pump do not count."""
    for damaged in (5, [START, [["x", "y"]]], ["number.other", [[-400, "x"]]]):
        await setup(hass, entry)
        assert await hass.config_entries.async_unload(entry.entry_id)
        hass_storage[DOMAIN]["data"]["start_reports"] = damaged
        coordinator = await setup(hass, entry)
        assert coordinator._start_reports == ()
        assert coordinator.writes == 18
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_late_write_with_a_long_wait_and_a_check(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Neither the longest wait nor a check by hand makes it count twice."""
    pump.confirms = False
    with_options(hass, entry, confirm_minutes=30)
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    coordinator.async_start_check()
    task = coordinator._check_task
    assert task is not None
    for _ in range(10):
        await asyncio.sleep(0)
    freezer.tick(1801)
    pump.poll()
    async_fire_time_changed(hass)
    await asyncio.wait([task])
    assert coordinator.last_result is CheckResult.NOT_CONFIRMED
    await outside(hass, pump, freezer, -400)
    pump.set("start_value", -220)
    await press(hass, entry)
    assert rows(entry) == [CheckResult.CHANGED, "external"]
    assert coordinator.writes == 20
