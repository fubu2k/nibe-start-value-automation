"""Changes of the start value that somebody else makes are counted."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.core import HomeAssistant
from homeassistant.helpers import (
    issue_registry as ir,
)
from homeassistant.util import dt as dt_util

from custom_components.nibe_gm.activity import CHANGES_PER_DAY
from custom_components.nibe_gm.const import (
    CHANGE_LOG_SIZE,
    DOMAIN,
    EXTERNAL,
    ISSUE_FOREIGN,
    WRITES_KEPT,
)
from custom_components.nibe_gm.logic import CheckResult
from custom_components.nibe_gm.monitor import Monitor

from .conftest import ENTITIES, START, HeatPump
from .helpers import MORNING, log, next_minute, outside, rows
from .test_control import fail_check, press, run_until_waiting, setup, switch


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


async def test_changes_within_a_minute_all_count(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Changed and changed back are two writes. There must not be a third one."""
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await next_minute(hass, freezer)
    pump.set("start_value", -400.0)
    pump.set("start_value", "unavailable")
    pump.set("start_value", -300.0)
    await press(hass, entry)
    assert [
        (item["from"], item["to"], item["result"])
        for item in coordinator._monitor.changes
    ] == [(-300, -400, EXTERNAL), (-400, -300, EXTERNAL)]
    assert coordinator.writes == 20
    assert pump.writes == []
    await next_minute(hass, freezer)
    assert coordinator.writes == 20


async def test_changed_and_back_while_the_lock_is_saved(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The write that is already prepared is taken back."""
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    original = coordinator._async_lock_saved

    async def saved() -> bool:
        pump.set("start_value", -400.0)
        pump.set("start_value", -300.0)
        return await original()

    coordinator._async_lock_saved = saved  # type: ignore[method-assign]
    await press(hass, entry)
    assert pump.writes == []
    await next_minute(hass, freezer)
    assert coordinator.writes == 20
    assert coordinator.last_attempt is None


async def test_change_while_a_write_waits(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Nobody looks during a check, so the change is counted afterwards."""
    pump.confirms = False
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await fail_check(hass, entry, freezer)
    pump.set("start_value", -400.0)
    # Our own write arrives in the same minute.
    pump.set("start_value", -220.0)
    await next_minute(hass, freezer)
    assert [item["result"] for item in coordinator._monitor.changes] == [
        CheckResult.CHANGED,
        EXTERNAL,
    ]
    assert coordinator.writes == 20


async def test_change_before_our_write_is_confirmed(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """One change from outside is one, although our write arrives after it."""
    pump.confirms = False
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    assert coordinator.async_start_check()
    await run_until_waiting(coordinator)
    pump.set("start_value", -400.0)
    pump.set("start_value", -220.0)
    await coordinator._check_task
    await next_minute(hass, freezer)
    assert log(coordinator) == [
        (-300, -220, CheckResult.CHANGED),
        (-300, -400, EXTERNAL),
    ]
    assert coordinator.writes == 20
    # Somebody changes it once more.
    await outside(hass, pump, freezer, -350.0)
    assert log(coordinator)[-1] == (-220, -350, EXTERNAL)
    assert coordinator.writes == 21


async def test_change_right_after_a_long_outage(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The old value is back, and somebody sets ours in the same minute."""
    pump.confirms = False
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await fail_check(hass, entry, freezer)
    pump.set("start_value", "unavailable")
    await next_minute(hass, freezer)
    freezer.tick(timedelta(hours=7))
    pump.set("start_value", -300.0)
    pump.set("start_value", -220.0)
    await next_minute(hass, freezer)
    assert coordinator.writes == 20
    assert log(coordinator)[-1] == (-300, -220, EXTERNAL)


async def test_changes_count_before_a_reload(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """After it, the value looks as if nothing had happened."""
    await setup(hass, entry)
    await next_minute(hass, freezer)
    pump.set("start_value", -400.0)
    pump.set("start_value", -300.0)
    assert await hass.config_entries.async_unload(entry.entry_id)
    coordinator = await setup(hass, entry)
    assert coordinator.writes == 20
    assert len(coordinator._writes_24h(dt_util.utcnow())) == 2


async def test_same_value_much_later_is_no_late_confirmation(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Three days after a write that failed, somebody sets the value by hand."""
    pump.confirms = False
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await fail_check(hass, entry, freezer)
    await switch(hass, entry, "turn_off")
    freezer.tick(timedelta(hours=72))
    await outside(hass, pump, freezer, -300.0)
    assert coordinator.writes == 19
    await outside(hass, pump, freezer, -220.0)
    assert coordinator.writes == 20
    assert coordinator.errors == 1
    assert [item["result"] for item in coordinator._monitor.changes] == [
        CheckResult.NOT_CONFIRMED,
        EXTERNAL,
    ]


async def test_removal_keeps_the_counter_of_foreign_writes(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    hass_storage: dict[str, Any],
) -> None:
    """Changes from outside have worn out the memory as well."""
    coordinator = await setup(hass, entry)
    await outside(hass, pump, freezer, -300)
    for new in (-400, -300, -450):
        await outside(hass, pump, freezer, new)
    assert coordinator.writes == 21
    assert coordinator.last_attempt is None
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert hass_storage[DOMAIN]["data"]["writes"] == 21
    again = MockConfigEntry(domain=DOMAIN, data=dict(ENTITIES), options=entry.options)
    again.add_to_hass(hass)
    coordinator = await setup(hass, again)
    assert coordinator.writes == 21
    assert not coordinator.enabled


async def test_own_write_that_arrives_after_a_change_from_outside(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """It was counted when it was sent, not a second time."""
    pump.confirms = False
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await fail_check(hass, entry, freezer)
    await outside(hass, pump, freezer, -400)
    await outside(hass, pump, freezer, -220)
    assert rows(entry) == [CheckResult.CHANGED, "external"]
    assert coordinator.writes == 20
    # Nobody knows for sure, so the series of errors goes on.
    assert coordinator.errors == 1


async def test_a_flickering_start_value_has_limits(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """It neither fills the memory nor pushes the own writes out of the log."""
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await next_minute(hass, freezer)
    await press(hass, entry)
    assert pump.writes == [-220]
    for minute in range(30):
        for number in range(20):
            pump.set("start_value", -400.0 - 10 * ((minute + number) % 2))
        await next_minute(hass, freezer)
    counted = coordinator.writes - 19
    assert counted > 500
    assert len(coordinator._recent_writes) == WRITES_KEPT
    assert len(coordinator._stored_data()["recent_writes"]) == WRITES_KEPT
    changes = coordinator._monitor.changes
    assert changes[0]["result"] == "changed"
    assert len(changes) == CHANGES_PER_DAY + 1
    # None of them is lost: the newest entry stands for all that followed.
    assert sum(item.get("times", 1) for item in changes[1:]) == counted
    assert changes[-1]["to"] == round(float(hass.states.get(START).state))
    issue = ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_FOREIGN)
    assert issue is not None
    assert issue.translation_placeholders["count"] == str(counted)
    rows = coordinator.data.monitoring.history
    assert f"{counted - CHANGES_PER_DAY + 1} Änderungen" in rows[0]["by"]
    # Still no write within the 24 hours after the last one
    freezer.tick(timedelta(hours=23))
    await press(hass, entry)
    assert pump.writes == [-220]
    # The limits also apply to what an older version stored.
    data = coordinator._stored_data()
    data["recent_writes"] = data["recent_writes"] * 50
    coordinator._restore_recent_writes(data)
    assert len(coordinator._recent_writes) == WRITES_KEPT
    data["monitor"]["changes"] = changes * 50
    assert len(Monitor.from_dict(data["monitor"]).changes) == CHANGE_LOG_SIZE


def test_own_writes_stay_in_the_log_for_weeks() -> None:
    """Changes from outside on every day never push out all own ones."""
    monitor = Monitor()
    for hour in range(24 * 30):
        entry = {
            "time": (MORNING + timedelta(hours=hour)).isoformat(),
            "from": -300 - hour % 2,
            "to": -301 + hour % 2,
            "result": "changed" if hour == 0 else EXTERNAL,
        }
        monitor.log_change(entry, CHANGE_LOG_SIZE)
    assert len(monitor.changes) <= CHANGE_LOG_SIZE
    assert monitor.changes[0]["result"] == "changed"


@pytest.mark.parametrize("times", [0, -1, "2", None, 1.5])
def test_damaged_number_of_changes(times: object) -> None:
    """Such an entry is left out."""
    good = {
        "time": MORNING.isoformat(),
        "from": -300,
        "to": -400,
        "outdoor": None,
        "result": EXTERNAL,
        "times": 3,
    }
    data = Monitor().as_dict() | {"changes": [good, {**good, "times": times}]}
    assert Monitor.from_dict(data).changes == [good]


def test_an_automation_does_not_push_out_a_change_by_hand() -> None:
    """Not even if it changes the start value every hour for weeks."""
    monitor = Monitor()
    for hour in range(24 * 30):
        moment = datetime(2026, 12, 1, tzinfo=UTC) + timedelta(hours=hour)
        entry = {
            "time": moment.isoformat(),
            "from": -300,
            "to": -220,
            "outdoor": None,
            "result": "external",
            "actor": "automation" if hour else "user",
            "by": "Night" if hour else None,
        }
        monitor.log_change(entry, CHANGE_LOG_SIZE)
    assert len(monitor.changes) == CHANGE_LOG_SIZE
    assert monitor.changes[0]["actor"] == "user"
