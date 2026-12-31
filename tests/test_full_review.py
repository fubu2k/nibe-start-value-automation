"""Findings of the review of the whole repository, version 1.22.2."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import (
    device_registry as dr,
    entity_registry as er,
    issue_registry as ir,
)
from homeassistant.helpers.template import Template
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.nibe_gm.config_flow import (
    async_detect_entities,
    async_suggest_extras,
)
from custom_components.nibe_gm.const import DOMAIN, PARAMETER_IDS, REQUIRED_ENTITIES
from custom_components.nibe_gm.coordinator import NibeGmCoordinator
from custom_components.nibe_gm.dashboard_cards import _MACRO
from custom_components.nibe_gm.dashboard_config import async_build_dashboard
from custom_components.nibe_gm.history import CompressorTracker, StartKind
from custom_components.nibe_gm.logic import CheckResult, evaluate
from custom_components.nibe_gm.monitor import Monitor
from custom_components.nibe_gm.ratings import Level, Values, checks
from custom_components.nibe_gm.texts import ENGLISH, GERMAN
from custom_components.nibe_gm.zones import Bucket, _event_order, replay

from .conftest import ENTITIES, STATES, HeatPump
from .test_config_flow import OPTIONAL, REQUIRED, suggested
from .test_control import press, setup, switch, value
from .test_logic import GOOD, SETTINGS
from .test_pause_forecast import WEATHER, Weather
from .test_review_control import fail_check, outside
from .test_review_data import T0, pass_hours
from .test_robustness import with_options
from .test_safety import NOTIFY, notifications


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


async def move(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, pump: HeatPump, steps: int
) -> None:
    """Let the degree minutes move, one step every 5 minutes."""
    for step in range(steps):
        pump.set("degree_minutes", -50 - step)
        await pass_hours(hass, freezer, 1 / 12, pump.poll)


def rows(entry: MockConfigEntry) -> list[Any]:
    """Return the results in the list of changes."""
    return [item["result"] for item in entry.runtime_data._monitor.changes]


# --- A: writing ----------------------------------------------------------------


async def test_frozen_readings_leave_the_average(
    hass: HomeAssistant,
    now: datetime,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """An outdoor temperature that stood still for hours must not decide."""
    pump = await registered_pump(hass)
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    coordinator.async_change_setting("settle_hours", 24)
    await move(hass, freezer, pump, 12)
    assert not coordinator._silent_since
    await pass_hours(hass, freezer, 6, pump.poll)
    assert set(coordinator._silent_since) == {"frozen"}
    assert value(hass, entry, "status") == "stale"
    # The evaluations go on. In summer, readings can stand still by themselves.
    assert not coordinator.silent("outdoor_raw")
    # It was much colder all the time. Now everything moves again.
    pump.set("outdoor_raw", "-9.0")
    pump.set("nibe_avg", "-6.0")
    pump.set("degree_minutes", "-200")
    await pass_hours(hass, freezer, 0.5, pump.poll)
    assert not coordinator._silent_since
    await press(hass, entry)
    assert pump.writes == []
    assert coordinator.last_result is CheckResult.MISSING_DATA
    # After three hours with real readings, the average is back.
    await move(hass, freezer, pump, 36)
    assert coordinator.data.mean == -9.0


async def test_reload_remembers_frozen_readings(
    hass: HomeAssistant,
    now: datetime,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """After a reload, readings that stand still are no new ones."""
    pump = await registered_pump(hass)
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    pump.set("defrost", 1)
    await move(hass, freezer, pump, 48)
    await pass_hours(hass, freezer, 3.5, pump.poll)
    pump.set("defrost", 0)
    await pass_hours(hass, freezer, 0.1, pump.poll)
    assert pump.writes == []
    assert await hass.config_entries.async_unload(entry.entry_id)
    coordinator = await setup(hass, entry)
    await pass_hours(hass, freezer, 0.5, pump.poll)
    await press(hass, entry)
    assert pump.writes == []
    assert value(hass, entry, "status") == "stale"
    assert set(coordinator._silent_since) == {"frozen"}


@pytest.mark.parametrize("reload", [False, True])
async def test_short_outage_while_the_readings_stand_still(
    hass: HomeAssistant,
    now: datetime,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    reload: bool,
) -> None:
    """The same old numbers after a gap are no new readings."""
    pump = await registered_pump(hass)
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await move(hass, freezer, pump, 12)
    await pass_hours(hass, freezer, 2.5, pump.poll)
    if reload:
        assert await hass.config_entries.async_unload(entry.entry_id)
    for key in ENTITIES:
        pump.set(key, "unavailable")
    if reload:
        await setup(hass, entry)
    await pass_hours(hass, freezer, 1 / 12, pump.poll)
    for key, state in {**STATES, "degree_minutes": "-61"}.items():
        pump.set(key, state)
    await pass_hours(hass, freezer, 1.5, pump.poll)
    coordinator = entry.runtime_data
    assert set(coordinator._silent_since) == {"frozen"}
    # The check comes before the next look at the readings.
    pump.set("outdoor_raw", "-9.0")
    await press(hass, entry)
    assert pump.writes == []
    assert coordinator.last_result is CheckResult.MISSING_DATA


@pytest.mark.parametrize("gap", ["reload", "two outages", "degree minutes"])
async def test_long_time_without_movement(
    hass: HomeAssistant,
    now: datetime,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    gap: str,
) -> None:
    """The old outdoor temperature stays out, also if its beginning is long gone."""
    pump = await registered_pump(hass)
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await move(hass, freezer, pump, 12)
    old = {**STATES, "degree_minutes": "-61"}

    async def outage(hours: float, *keys: str) -> None:
        for key in keys:
            pump.set(key, "unavailable")
        await pass_hours(hass, freezer, hours, pump.poll)
        for key in keys:
            pump.set(key, old[key])

    if gap == "reload":
        await pass_hours(hass, freezer, 8, pump.poll)
        assert await hass.config_entries.async_unload(entry.entry_id)
        await setup(hass, entry)
        await pass_hours(hass, freezer, 0.5, pump.poll)
    elif gap == "two outages":
        await pass_hours(hass, freezer, 3.5, pump.poll)
        await outage(1 / 12, *ENTITIES)
        await pass_hours(hass, freezer, 7, pump.poll)
        await outage(1 / 12, *ENTITIES)
        await pass_hours(hass, freezer, 1, pump.poll)
    else:
        await pass_hours(hass, freezer, 4, pump.poll)
        await outage(3.5, "degree_minutes")
        assert value(hass, entry, "status") == "stale"
    pump.set("outdoor_raw", "-9.0")
    pump.set("nibe_avg", "-6.0")
    pump.set("degree_minutes", "-200")
    await pass_hours(hass, freezer, 0.25, pump.poll)
    await press(hass, entry)
    assert pump.writes == []
    assert entry.runtime_data.last_result is CheckResult.MISSING_DATA


def test_missing_average_in_summer_does_not_hide_an_alarm() -> None:
    """Only a gap in our own average is no news."""
    warm = replace(GOOD, mean=None, outdoor=20.0, nibe_avg=20.0)
    assert evaluate(warm, SETTINGS).result is CheckResult.ABOVE_HEATING_STOP
    for change in ({"alarm": True}, {"blocked": True}, {"protection_known": False}):
        broken = replace(warm, **change)
        assert evaluate(broken, SETTINGS).result is CheckResult.MISSING_DATA


async def test_summer_with_readings_that_stand_still(
    hass: HomeAssistant,
    now: datetime,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Nothing is due, so it is no news, neither then nor afterwards."""
    pump = await registered_pump(hass)
    pump.set("outdoor_raw", "20.0")
    pump.set("nibe_avg", "20.0")
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await pass_hours(hass, freezer, 5, pump.poll)
    assert set(coordinator._silent_since) == {"frozen"}
    assert value(hass, entry, "status") == "above_heating_stop"
    pump.set("degree_minutes", -51)
    await pass_hours(hass, freezer, 1, pump.poll)
    assert not coordinator._silent_since
    assert coordinator.data.mean is None
    assert value(hass, entry, "status") == "above_heating_stop"
    # Another reading that is missing is still named.
    pump.set("priority", "unavailable")
    await pass_hours(hass, freezer, 1 / 12, pump.poll)
    assert value(hass, entry, "status") == "missing_data"


@pytest.mark.parametrize(
    "stored",
    [
        {"moved": "never", "readings": {}},
        {"moved": "2026-12-16T09:00:00+00:00", "readings": None},
        {
            "moved": "2026-12-16T09:00:00+00:00",
            "readings": {"degree_minutes": "x"},
        },
        {"moved": "2026-12-16T09:00:00+00:00"},
    ],
)
async def test_damaged_last_readings(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry, stored: dict[str, Any]
) -> None:
    """Damaged data about the last readings is left out."""
    coordinator = await setup(hass, entry)
    coordinator._moved_at = None
    coordinator._restore_silence(stored)
    assert coordinator._moved_at is None


async def test_error_in_the_figures_with_the_forecast_on(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
) -> None:
    """The check goes on after the forecast although the figures fail."""
    Weather(hass, 0.0)
    with_options(hass, entry, weather=WEATHER, use_forecast=True)
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    hass.loop.set_exception_handler(lambda _loop, _context: None)
    with (
        patch.object(NibeGmCoordinator, "_monitoring", side_effect=ZeroDivisionError),
        pytest.raises(ZeroDivisionError),
    ):
        await coordinator._async_check(by_hand=True)
    assert pump.writes == [-220]
    assert coordinator.last_result is CheckResult.CHANGED


@pytest.mark.parametrize("key", ["stage_mild", "compare_value"])
async def test_only_whole_steps_of_the_start_value(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry, key: str
) -> None:
    """A script cannot set a start value between two steps."""
    coordinator = await setup(hass, entry)
    before = dict(entry.options)
    with pytest.raises(ServiceValidationError) as error:
        coordinator.async_change_setting(key, -224.7)
    assert error.value.translation_key == "between_steps"
    assert entry.options == before
    # A saved value from an import does not stop the other sliders.
    with_options(hass, entry, stage_mild=-225)
    coordinator.async_change_setting("stage_warm", -310)
    assert entry.options["stage_warm"] == -310


@pytest.mark.parametrize(
    ("target", "minimum", "step", "allowed"),
    [
        (-220, -1000.0, 10.0, True),
        (-225, -1000.0, 10.0, False),
        (-220, -1000.0, None, True),
        (-225, -1000.0, 1.0, True),
        (-220, -1000.0, 0.1, True),
        # Counted from the lowest value
        (-220, -995.0, 25.0, True),
        (-220, -1000.0, 0.0, True),
    ],
)
def test_the_heat_pump_decides_about_the_steps(
    target: int, minimum: float, step: float | None, allowed: bool
) -> None:
    """A value between two steps of the heat pump is never written."""
    warm, _mild, cold = SETTINGS.stages
    settings = replace(SETTINGS, stages=(warm, target, cold))
    result = evaluate(replace(GOOD, minimum=minimum, step=step), settings)
    assert result.target == target
    expected = CheckResult.READY if allowed else CheckResult.OUT_OF_RANGE
    assert result.result is expected


async def test_step_of_the_entity_is_read(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The step comes from the entity of the heat pump."""
    with_options(hass, entry, stage_mild=-225)
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    hass.states.async_set(
        ENTITIES["start_value"], "-300", {"min": -1000.0, "max": -30.0, "step": 10.0}
    )
    await press(hass, entry)
    assert pump.writes == []
    assert entry.runtime_data.last_result is CheckResult.OUT_OF_RANGE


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


async def test_start_value_of_an_unknown_model(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The message does not claim that it is the degree minutes."""
    er.async_get(hass).async_get_or_create(
        "number", "myuplink", "x-12345", suggested_object_id="anderes_modell"
    )
    other = "number.anderes_modell"
    hass.states.async_set(other, "-300", {"min": -30000, "max": 30000})
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "start_value": other}
    )
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert entry.error_reason_translation_key == "start_value_above_zero"


# --- B: figures and messages ---------------------------------------------------


async def test_message_while_the_heat_pump_is_offline(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """After an hour, not earlier, and only once."""
    calls = notifications(hass)
    with_options(hass, entry, notify_actions=NOTIFY, alerts=["stale"])
    await setup(hass, entry)
    pump.set("connectivity", "off")
    await pass_hours(hass, freezer, 11 / 12, pump.poll)
    assert calls == []
    await pass_hours(hass, freezer, 0.25, pump.poll)
    assert len(calls) == 1
    assert "myUplink meldet sie als offline" in calls[0].data["message"]
    # A failed poll and a restart of Home Assistant do not begin a new outage.
    pump.set("connectivity", "unavailable")
    await pass_hours(hass, freezer, 1 / 12, pump.poll)
    pump.set("connectivity", "off")
    await pass_hours(hass, freezer, 2, pump.poll)
    assert await hass.config_entries.async_unload(entry.entry_id)
    hass.states.async_remove(ENTITIES["connectivity"])
    await setup(hass, entry)
    pump.set("connectivity", "off")
    await pass_hours(hass, freezer, 2, pump.poll)
    assert len(calls) == 1
    # The next one after a real connection is a new one.
    pump.set("connectivity", "on")
    await pass_hours(hass, freezer, 1, pump.poll)
    pump.set("connectivity", "off")
    await pass_hours(hass, freezer, 1.25, pump.poll)
    assert len(calls) == 2


@pytest.mark.parametrize("all_gone", [False, True])
async def test_message_while_myuplink_is_unavailable(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    all_gone: bool,
) -> None:
    """As long as the readings go on, a missing connection sensor is no outage."""
    calls = notifications(hass)
    with_options(hass, entry, notify_actions=NOTIFY, alerts=["stale"])
    await setup(hass, entry)
    for key in ENTITIES if all_gone else ("connectivity",):
        pump.set(key, "unavailable")
    # An unavailable entity is not reported again and again.
    with patch.dict(ENTITIES, clear=all_gone):
        await pass_hours(hass, freezer, 2, pump.poll)
    assert len(calls) == all_gone
    assert not any("offline" in call.data["message"] for call in calls)


async def test_message_with_a_connection_that_fails_again_and_again(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Without a working connection in between, it is one outage."""
    calls = notifications(hass)
    with_options(hass, entry, notify_actions=NOTIFY, alerts=["stale"])
    await setup(hass, entry)
    for _ in range(3):
        pump.set("connectivity", "off")
        await pass_hours(hass, freezer, 5 / 6, pump.poll)
        pump.set("connectivity", "unavailable")
        await pass_hours(hass, freezer, 1 / 12, pump.poll)
    assert len(calls) == 1


async def test_message_without_new_readings_waits(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Half an hour without readings and half an hour of waiting make an hour."""
    calls = notifications(hass)
    with_options(hass, entry, notify_actions=NOTIFY, alerts=["stale"])
    await setup(hass, entry)
    # Nothing is reported any more, although the connection says "on".
    with patch.dict(ENTITIES, clear=True):
        await pass_hours(hass, freezer, 11 / 12, pump.poll)
        assert calls == []
        await pass_hours(hass, freezer, 0.25, pump.poll)
    assert len(calls) == 1
    assert "keine neuen Werte" in calls[0].data["message"]


def test_performance_is_compared_before_rounding() -> None:
    """A difference of 3.3 % is no notice, also if the shown numbers say 5.7 %."""
    monitor = Monitor()
    monitor.cop["2026-12", 0, "heating"] = [334.6, 100.0]
    monitor.cop["2026-11", 0, "heating"] = [345.1, 100.0]
    month, earlier = monitor.cop_compared("2026-12", 0)
    values = Values(cop_month=month, cop_earlier=earlier, cop_band=0)
    row = next(row for row in checks(values) if row.name.startswith("Arbeitszahl"))
    assert row.level is Level.GOOD
    assert (row.value, row.guide) == ("3,3", "frühere Monate 3,5")


def test_runtime_without_an_outdoor_mean() -> None:
    """After an outage, nobody knows whether the weather is mild."""

    def level(mean: float | None) -> Level | None:
        return checks(Values(run_length=35, outdoor_mean=mean))[0].level

    assert level(8.0) is Level.NOTICE
    assert level(-5.0) is Level.PROBLEM
    assert level(None) is Level.NOTICE


async def test_defrost_that_began_while_nobody_saw_it(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """It counts, but without a length."""
    coordinator = await setup(hass, entry)
    pump.set("defrost", "unavailable")
    await pass_hours(hass, freezer, 0.1, pump.poll)
    pump.set("defrost", "1")
    freezer.tick(120)
    pump.set("defrost", "0")
    await hass.async_block_till_done()
    assert len(coordinator._monitor.defrosts) == 1
    assert coordinator._monitor.defrost_stats(dt_util.utcnow())["longest_min"] is None


async def test_defrost_right_after_an_outage_with_old_values(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The sensor said "0" all the time, but nobody saw the heat pump."""
    coordinator = await setup(hass, entry)
    pump.set("connectivity", "off")
    await pass_hours(hass, freezer, 0.5, pump.poll)
    pump.set("connectivity", "on")
    pump.set("defrost", "1")
    freezer.tick(120)
    pump.set("defrost", "0")
    await hass.async_block_till_done()
    assert len(coordinator._monitor.defrosts) == 1
    assert coordinator._monitor.defrost_stats(dt_util.utcnow())["longest_min"] is None


def test_recorded_defrost_that_began_unseen() -> None:
    """The recorded days are evaluated the same way."""
    minute = timedelta(minutes=1)
    monitor = Monitor()
    readings = ((0, 0.0), (5, None), (10, 1.0), (12, 0.0), (60, 1.0), (66, 0.0))
    events = [(T0 + k * minute, "defrost", item) for k, item in readings]
    replay(events, T0, T0 + 90 * minute, monitor=monitor)
    assert len(monitor.defrosts) == 2
    # The first one took at least two minutes, but nobody knows how many.
    assert monitor.defrost_stats(T0 + 90 * minute)["duration_min"] == 6


async def test_old_readings_are_not_shown_during_an_outage(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Neither the very high frequency nor the degree minutes go on."""
    pump.set("priority", 30)
    pump.set("frequency", 90)
    coordinator = await setup(hass, entry)
    assert coordinator.data.very_high_heating is True
    assert coordinator.data.degree_minutes == -50
    pump.set("connectivity", "off")
    await pass_hours(hass, freezer, 1, pump.poll)
    assert coordinator.data.very_high_heating is None
    assert coordinator.data.degree_minutes is None
    assert coordinator.data.monitoring.add_heat_margin is None


async def test_starts_after_a_short_loss_of_the_counter(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The counter first shows the old number again, then the missed starts."""
    coordinator = await setup(hass, entry)
    pump.set("number_of_starts", "unavailable")
    await pass_hours(hass, freezer, 0.1, pump.poll)
    pump.set("number_of_starts", "21945.0")
    freezer.tick(60)
    pump.set("number_of_starts", "21947.0")
    await hass.async_block_till_done()
    assert [item[2] for item in coordinator._tracker.starts] == [None]
    # A while later, a start is seen again.
    await pass_hours(hass, freezer, 0.5, pump.poll)
    pump.set("number_of_starts", "21948.0")
    await hass.async_block_till_done()
    assert coordinator._tracker.starts[-1][2] is StartKind.COLD


def test_waiting_start_in_an_outage() -> None:
    """Nobody saw whether it was for cooling, so it gets no kind."""
    tracker = CompressorTracker()
    tracker.starts = [(T0, 1, None)]
    tracker.pending = [T0]
    late = T0 + timedelta(minutes=9)
    assert not tracker.resolve_pending(
        late, cooling=False, other_mode=False, unseen=True
    )
    assert tracker.pending == [T0]
    late += timedelta(minutes=2)
    assert tracker.resolve_pending(late, cooling=False, other_mode=False, unseen=True)
    assert tracker.pending == []
    assert tracker.starts == [(T0, 1, None)]


async def test_source_the_evaluation_does_not_read(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Adding it keeps the days counted so far, also those of version 1.22.2."""
    alarm, top = "binary_sensor.wp_alarm", "sensor.wp_bt7"
    hass.states.async_set(alarm, "off")
    hass.states.async_set(top, "45", {"unit_of_measurement": "°C"})
    coordinator = await setup(hass, entry)
    coordinator._zones.buckets[-300, 3] = Bucket(seconds=60 * 86400.0, starts=200)
    # Up to version 1.22.2, every source was part of it.
    coordinator._zones.sources += f",hot_water_top={top}"
    assert await hass.config_entries.async_unload(entry.entry_id)
    with_options(hass, entry, alarm=alarm)
    coordinator = await setup(hass, entry)
    assert coordinator._zones.buckets[-300, 3].starts == 200
    assert coordinator._zones.sources == f"degree_minutes={ENTITIES['degree_minutes']}"
    # A room sensor is read, so everything is evaluated again.
    hass.states.async_set("sensor.raum", "21", {"unit_of_measurement": "°C"})
    assert await hass.config_entries.async_unload(entry.entry_id)
    with_options(hass, entry, room="sensor.raum")
    coordinator = await setup(hass, entry)
    assert (-300, 3) not in coordinator._zones.buckets


def test_recorded_readings_of_the_same_moment() -> None:
    """Their order does not depend on the order in which they were read."""
    keys = ["supply_actual", "defrost", "alarm_count", "priority", "number_of_starts"]
    events = [(T0, key, 1.0) for key in keys]
    mixed = [events[k] for k in (4, 0, 3, 1, 2)]
    assert sorted(mixed, key=_event_order) == events
    later = (T0 + timedelta(seconds=1), "outdoor_raw", 1.0)
    assert sorted([later, *events], key=_event_order) == [*events, later]


# --- C: dashboard --------------------------------------------------------------


async def test_list_of_changes_names_the_forecast(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Next to "forecast" stands its value, not only the measured average."""
    pump.set("start_value", -220.0)
    Weather(hass, -12.0)
    with_options(hass, entry, weather=WEATHER, use_forecast=True)
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await press(hass, entry)
    assert pump.writes == [-150]
    change = coordinator._monitor.changes[-1]
    assert change["expected"] == -11.0
    old = {key: item for key, item in change.items() if key != "expected"}
    coordinator._monitor.changes.insert(0, old)
    coordinator.async_refresh_data()
    await hass.async_block_till_done()
    dashboard = async_build_dashboard(hass, entry)
    content = next(
        card["content"]
        for view in dashboard["views"]
        for section in view["sections"]
        for card in section["cards"]
        if "'history'" in card.get("content", "")
    )
    text = Template(content, hass).async_render(parse_result=False)
    assert "außen 0,0 °C, Prognose -11,0 °C |" in text
    assert "außen 0,0 °C, Prognose |" in text


def test_no_negative_zero() -> None:
    """A little below zero is shown as 0.0."""
    assert GERMAN.number(-0.04) == "0,0"
    assert ENGLISH.number(-0.4, 0) == "0"
    assert ENGLISH.number(-0.06) == "-0.1"


async def test_no_negative_zero_in_templates(hass: HomeAssistant) -> None:
    """The same goes for the tables of the dashboard."""
    macro = GERMAN.template(_MACRO)

    def show(number: float, digits: int = 1) -> str:
        template = Template(f"{macro}{{{{ show({number}, {digits}) }}}}", hass)
        return str(template.async_render(parse_result=False)).strip()

    assert show(-0.04) == "0,0"
    assert show(-1.26) == "-1,3"
    assert show(-0.4, 0) == "0"
    assert show(21.0) == "21,0"


@pytest.mark.own_choice
async def test_explanations_need_their_tiles(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """A new setup has no tile up to 30 Hz, so nothing explains it."""
    await setup(hass, entry)
    text = str(async_build_dashboard(hass, entry)["views"][1])
    assert "Die Frequenz in Hertz" in text
    assert "Ein hoher Anteil bis 30 Hz" not in text


async def test_no_explanations_with_the_required_sources(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Without frequency and flow, neither of them is explained."""
    hass.config_entries.async_update_entry(
        entry, data={key: ENTITIES[key] for key in REQUIRED_ENTITIES}
    )
    await setup(hass, entry)
    # The list of sources at the end names every guide value. It is no explanation.
    *topics, sources = async_build_dashboard(hass, entry)["views"][1]["sections"]
    assert sources["cards"][0]["heading"] == "Quellen und eigene Zielwerte"
    text = str(topics)
    words = ("Die Frequenz in Hertz", "Durchfluss", "Die Spreizung", "Kaltstart:")
    for word in (*words, "Warmstart:", "Beim Heizen", "Fraunhofer", "Gemeint ist"):
        assert word not in text


async def test_missing_source_is_named_under_repairs(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The message goes away with the source back or with the integration."""
    surplus = "sensor.pv_ueberschuss"
    hass.states.async_set(surplus, "0", {"unit_of_measurement": "W"})
    with_options(hass, entry, cooling="on", pv_surplus=surplus)
    await setup(hass, entry)
    issues = ir.async_get(hass)
    assert issues.async_get_issue(DOMAIN, "source_missing") is None
    hass.states.async_remove(ENTITIES["flow"])
    await pass_hours(hass, freezer, 1 / 12, pump.poll)
    issue = issues.async_get_issue(DOMAIN, "source_missing")
    assert issue is not None
    assert issue.translation_placeholders == {
        "app": "myUplink",
        "entities": f"- `{ENTITIES['flow']}`",
    }
    pump.set("flow", "5.7")
    hass.states.async_remove(surplus)
    await pass_hours(hass, freezer, 1 / 12, pump.poll)
    issue = issues.async_get_issue(DOMAIN, "source_missing")
    assert issue is not None
    assert issue.translation_placeholders == {
        "app": "myUplink",
        "entities": f"- `{surplus}`",
    }
    hass.states.async_set(surplus, "0", {"unit_of_measurement": "W"})
    await pass_hours(hass, freezer, 1 / 12, pump.poll)
    assert issues.async_get_issue(DOMAIN, "source_missing") is None
    hass.states.async_remove(ENTITIES["flow"])
    await pass_hours(hass, freezer, 1 / 12, pump.poll)
    await hass.config_entries.async_remove(entry.entry_id)
    assert issues.async_get_issue(DOMAIN, "source_missing") is None


# --- D: forms ------------------------------------------------------------------


async def test_cleared_field_stays_empty_after_an_error(hass: HomeAssistant) -> None:
    """Only the first look at a form suggests what was found."""
    await registered_pump(hass)
    flow = hass.config_entries.flow
    result = await flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await flow.async_configure(result["flow_id"], REQUIRED)
    assert "flow" in suggested(result)
    data = {key: item for key, item in OPTIONAL.items() if key != "flow"}
    result = await flow.async_configure(
        result["flow_id"], {**data, "frequency": "sensor.gibt_es_nicht"}
    )
    assert result["errors"] == {"frequency": "entity_missing"}
    assert "flow" not in suggested(result)


EXTRAS = {"pump_type": "air_water", "evaluate_zones": True, "forecast_hours": 12}


async def test_sources_that_come_later_are_suggested(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Saving the form once does not turn off the suggestions for good."""
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("myuplink", "x")}
    )
    registry = er.async_get(hass)
    # The state of the simulated heat pump exists already, so it moves along.
    hass.states.async_remove(ENTITIES["start_value"])
    registry.async_get_or_create(
        "number",
        "myuplink",
        "x-47206",
        suggested_object_id="wp_start_compressor",
        device_id=device.id,
    )
    pump.set("start_value", -300.0)
    registry.async_get_or_create(
        "sensor",
        "myuplink",
        "x-40033",
        suggested_object_id="bt50",
        device_id=device.id,
    )
    hass.states.async_set("sensor.bt50", "21", {"unit_of_measurement": "°C"})
    await setup(hass, entry)
    options = hass.config_entries.options

    async def form() -> dict[str, Any]:
        result = await options.async_init(entry.entry_id)
        return await options.async_configure(
            result["flow_id"], {"next_step_id": "extras"}
        )

    result = await form()
    assert suggested(result)["room"] == "sensor.bt50"
    # The room is cleared on purpose, the tank is not there yet.
    await options.async_configure(result["flow_id"], EXTRAS)
    await hass.async_block_till_done()
    assert entry.options["room"] is None
    assert "hot_water_top" not in entry.options
    registry.async_get_or_create(
        "sensor",
        "myuplink",
        "x-40013",
        suggested_object_id="bt7",
        device_id=device.id,
    )
    hass.states.async_set("sensor.bt7", "45", {"unit_of_measurement": "°C"})
    shown = suggested(await form())
    assert shown["hot_water_top"] == "sensor.bt7"
    assert shown.get("room") is None


async def test_options_refuse_sources_that_do_not_fit(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The same checks as at the setup, but a saved source may be gone for now."""
    hass.states.async_set("sensor.text", "Heizen")
    with_options(hass, entry, room="sensor.war_mal_da")
    await setup(hass, entry)
    options = hass.config_entries.options
    result = await options.async_init(entry.entry_id)
    result = await options.async_configure(
        result["flow_id"], {"next_step_id": "extras"}
    )
    result = await options.async_configure(
        result["flow_id"],
        {
            **EXTRAS,
            "alarm": "binary_sensor.fehlt",
            "room": "sensor.war_mal_da",
            "alarm_count": "sensor.text",
        },
    )
    assert result["errors"] == {
        "alarm": "entity_missing",
        "alarm_count": "entity_not_a_number",
    }
    result = await options.async_configure(
        result["flow_id"], {**EXTRAS, "room": "sensor.war_mal_da"}
    )
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()

    result = await options.async_init(entry.entry_id)
    result = await options.async_configure(
        result["flow_id"], {"next_step_id": "cooling"}
    )
    data = {
        key: item
        for key, item in suggested(result).items()
        if key in {str(marker) for marker in result["data_schema"].schema}
    }
    result = await options.async_configure(
        result["flow_id"],
        {
            **data,
            "cooling_supply_calc": "sensor.fehlt",
            "cooling_energy": "sensor.text",
            # Only listed in the diagnostics
            "cooling_curve": "sensor.text",
        },
    )
    assert result["errors"] == {
        "cooling_supply_calc": "entity_missing",
        "cooling_energy": "entity_not_a_number",
    }


# --- Gaps in the tests ---------------------------------------------------------


@pytest.mark.parametrize("missing", ["supply", "supply_calc"])
def test_no_write_without_the_supply_while_it_runs(missing: str) -> None:
    """Without both temperatures, nobody knows whether the supply fits."""
    running = replace(GOOD, compressor_status=60.0, supply=30.0, supply_calc=31.0)
    assert evaluate(running, SETTINGS).result is CheckResult.READY
    broken = replace(running, supply=None if missing == "supply" else 30.0)
    if missing == "supply_calc":
        broken = replace(broken, supply_calc=None)
    assert evaluate(broken, SETTINGS).result is CheckResult.SUPPLY_DEVIATION


async def test_margin_to_the_additional_heat_waits(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The message comes after ten minutes, not right away."""
    calls = notifications(hass)
    with_options(hass, entry, notify_actions=NOTIFY, alerts=["add_heat_margin"])
    await setup(hass, entry)
    pump.set("priority", 30)
    pump.set("degree_minutes", -950)
    await pass_hours(hass, freezer, 2 / 12, pump.poll)
    assert calls == []
    await pass_hours(hass, freezer, 1 / 12, pump.poll)
    assert len(calls) == 1


async def test_the_device_with_the_most_matches_wins(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """With two heat pumps, the entities of both are never mixed."""
    devices = dr.async_get(hass)
    registry = er.async_get(hass)
    for name, keys in (
        ("klein", ["outdoor_raw", "nibe_avg"]),
        ("gross", ["outdoor_raw", "start_value", "defrost"]),
        ("mittel", ["nibe_avg", "outdoor_raw"]),
    ):
        device = devices.async_get_or_create(
            config_entry_id=entry.entry_id, identifiers={("myuplink", name)}
        )
        for key in keys:
            registry.async_get_or_create(
                REQUIRED_ENTITIES[key],
                "myuplink",
                f"{name}-{PARAMETER_IDS[key]}",
                suggested_object_id=f"{name}_{key}",
                device_id=device.id,
            )
    found, disabled = async_detect_entities(hass)
    assert found == {
        "outdoor_raw": "sensor.gross_outdoor_raw",
        "start_value": "number.gross_start_value",
        "defrost": "sensor.gross_defrost",
    }
    assert disabled == []


async def test_disabled_sources_are_not_suggested(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """An entity that is turned off has no readings."""
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("myuplink", "x")}
    )
    for parameter, disabled in (
        ("40033", None),
        ("40013", er.RegistryEntryDisabler.INTEGRATION),
    ):
        er.async_get(hass).async_get_or_create(
            "sensor",
            "myuplink",
            f"x-{parameter}",
            suggested_object_id=f"p{parameter}",
            device_id=device.id,
            disabled_by=disabled,
        )
    assert async_suggest_extras(hass, device.id) == {"room": "sensor.p40033"}
