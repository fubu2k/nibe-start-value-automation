"""Findings of the review of version 1.31."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.core import Context, HomeAssistant, State
from homeassistant.util import dt as dt_util

from custom_components.nibe_gm.activity import Actor
from custom_components.nibe_gm.callers import Callers
from custom_components.nibe_gm.coordinator import EXTERNAL
from custom_components.nibe_gm.history import (
    CompressorTracker,
    DayTotals,
    without_downtimes,
)
from custom_components.nibe_gm.logic import CheckResult
from custom_components.nibe_gm.monitor import Day, Monitor

from .conftest import START, HeatPump
from .test_control import fail_check, press, setup, switch
from .test_review_control import next_minute, outside

T0 = datetime(2026, 12, 1, tzinfo=UTC)
LIMITS = {"min": -1000.0, "max": -30.0}


# --- A: writes from outside ------------------------------------------------------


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


# --- B: figures ------------------------------------------------------------------


def test_totals_of_a_day_never_fall() -> None:
    """The next day and another source start with their own total."""
    totals = DayTotals()
    assert totals.keep("d1", "runtime", "a", 3600.0) == 3600.0
    assert totals.keep("d1", "runtime", "a", 1800.0) == 3600.0
    assert totals.keep("d1", "runtime", "a", None) is None
    restored = DayTotals.from_dict(totals.as_dict())
    assert restored.keep("d1", "runtime", "a", 1900.0) == 3600.0
    assert restored.keep("d1", "runtime", "b", 5.0) == 5.0
    assert restored.keep("d2", "runtime", "b", 1.0) == 1.0


async def test_runtime_does_not_fall_after_an_outage(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Home Assistant would count a falling total twice. A restart keeps it too."""
    pump.set("frequency", "50")
    coordinator = await setup(hass, entry)
    before = coordinator._calculate().runtime_today
    assert before > 0
    coordinator._frequency.clear()
    data = coordinator._calculate()
    assert data.day.runtime == 0
    assert data.runtime_today == before
    assert await hass.config_entries.async_unload(entry.entry_id)
    coordinator = await setup(hass, entry)
    coordinator._frequency.clear()
    assert coordinator._calculate().runtime_today == before


def test_last_reading_before_a_crash_stays() -> None:
    """Without it, a start right before the crash would be missing."""
    crash = T0 + timedelta(hours=1)
    marked = without_downtimes(
        iter([(T0, 0.0), (crash, 45.0)]),
        [(T0 + timedelta(minutes=50), T0 + timedelta(hours=3))],
        timedelta(minutes=5),
    )
    assert marked == [(T0, 0.0), (crash, 45.0), (crash + timedelta(minutes=1), None)]


def test_only_days_with_readings_count() -> None:
    """The recorder may know nothing about most of the last days."""
    monitor = Monitor()
    monitor.days = {"d1": Day(), "d2": Day({"run_s": 60.0}), "d3": Day(gm_min=-60.0)}
    assert monitor.days_recorded == 2


async def test_cooling_is_left_out_after_it_was_turned_off(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The runs of the last 14 days still contain cooling."""
    pump.set("frequency", "50")
    coordinator = await setup(hass, entry)
    assert not coordinator.evaluates_cooling
    now = dt_util.utcnow()
    lengths: list[float] = []
    coordinator._run_length = (  # type: ignore[method-assign]
        lambda runtime, _starts: lengths.append(runtime)
    )
    start = now - timedelta(days=2)
    monkeypatch.setattr(CompressorTracker, "window_start", lambda _self, _now: start)
    coordinator._run_length_window(now)
    day = coordinator._monitor.days.setdefault(dt_util.now().date().isoformat(), Day())
    day.add("cool_runtime", 3600.0)
    coordinator._run_length_window(now)
    assert lengths[0] - lengths[1] == pytest.approx(3600.0)


# --- C: who made a change --------------------------------------------------------


@pytest.fixture(name="callers")
def callers_fixture(hass: HomeAssistant, now: datetime) -> Callers:
    """Listen to commands for the start value and a switch."""
    callers = Callers(hass)
    callers.watched = (START, "switch.pump", "select.fan")
    callers.async_listen()
    return callers


async def command(
    hass: HomeAssistant, service: str, entity_id: str, **data: Any
) -> None:
    """Send a command like a person on the dashboard."""
    domain, name = service.split(".")
    if not hass.services.has_service(domain, name):
        hass.services.async_register(domain, name, lambda _call: None)
    await hass.services.async_call(
        domain,
        name,
        {"entity_id": entity_id, **data},
        blocking=True,
        context=Context(user_id="somebody"),
    )


def state(value: str, entity_id: str = START) -> State:
    """Return a state that was reported right now, without who made it."""
    return State(entity_id, value, {**LIMITS, "step": 10})


async def test_two_quick_changes_are_both_known(
    hass: HomeAssistant, pump: HeatPump, callers: Callers
) -> None:
    """Both commands were sent before myUplink reported the first change."""
    await command(hass, "number.set_value", START, value=-400)
    await command(hass, "number.set_value", START, value=-250)
    assert callers.who_changed(state("-400.0"))[0] is Actor.USER
    assert callers.who_changed(state("-250.0"))[0] is Actor.USER
    assert callers.who_changed(state("-250.0"))[0] is Actor.OUTSIDE


async def test_command_goes_on_waiting_for_its_change(
    hass: HomeAssistant, pump: HeatPump, callers: Callers
) -> None:
    """A change from outside comes first and is not taken for the command."""
    await command(hass, "number.set_value", START, value=-400)
    assert callers.who_changed(state("-350.0"))[0] is Actor.OUTSIDE
    # Rounded to the steps of the heat pump
    assert callers.who_changed(state("-396.0"))[0] is Actor.USER


async def test_commands_without_a_number(
    hass: HomeAssistant, pump: HeatPump, callers: Callers
) -> None:
    """Switches and selections say what they want, "toggle" does not."""
    pump_switch, fan = "switch.pump", "select.fan"
    await command(hass, "switch.turn_on", pump_switch)
    assert callers.who_changed(state("off", pump_switch))[0] is Actor.OUTSIDE
    assert callers.who_changed(state("on", pump_switch))[0] is Actor.USER
    await command(hass, "switch.toggle", pump_switch)
    assert callers.who_changed(state("off", pump_switch))[0] is Actor.USER
    await command(hass, "select.select_option", fan, option="2")
    assert callers.who_changed(state("unknown", fan))[0] is Actor.OUTSIDE
    await command(hass, "select.select_option", fan, option="High")
    assert callers.who_changed(state("Low", fan))[0] is Actor.OUTSIDE
    assert callers.who_changed(state("High", fan))[0] is Actor.USER
