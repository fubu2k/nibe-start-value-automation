"""Findings of the review of version 1.21.1: history, data and the write path."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant.components.recorder.common import async_wait_recording_done
from sqlalchemy.exc import OperationalError

from homeassistant.components.recorder import Recorder
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.nibe_gm.compare import CompareZone, Comparison, describe
from custom_components.nibe_gm.const import DOMAIN
from custom_components.nibe_gm.coordinator import NibeGmCoordinator
from custom_components.nibe_gm.coordinator_data import plausible_reading
from custom_components.nibe_gm.history import (
    CompressorTracker,
    StartKind,
    StepHistory,
    cut,
    split_runs,
    unseen_time,
    without_downtimes,
)
from custom_components.nibe_gm.logic import _NO_NEWS, CheckResult
from custom_components.nibe_gm.monitor import Monitor
from custom_components.nibe_gm.ratings import _shown_status
from custom_components.nibe_gm.texts import ENGLISH, GERMAN
from custom_components.nibe_gm.zones import replay

from .conftest import ENTITIES, HeatPump
from .test_config_flow import OPTIONAL, REQUIRED, STAGES, suggested
from .test_control import press, setup, switch, value
from .test_cooling_figures import COLD as METER, COOLING_DAY, START_COOLING, register
from .test_robustness import with_options
from .test_safety import NOTIFY, notifications

T0 = datetime(2026, 12, 1, tzinfo=UTC)
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
COLD = StartKind.COLD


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


# --- Never write the wrong entity or from old readings -------------------------


def degree_minutes(hass: HomeAssistant, **attributes: float) -> str:
    """Register the running degree minutes as myUplink does: they can be written."""
    entity_id = "number.wp_gradminuten"
    er.async_get(hass).async_get_or_create(
        "number", "myuplink", "x-40940", suggested_object_id="wp_gradminuten"
    )
    hass.states.async_set(entity_id, "-120", attributes)
    return entity_id


async def test_form_refuses_the_degree_minutes(hass: HomeAssistant) -> None:
    """The running degree minutes are no start value, whatever the model."""
    HeatPump(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )

    async def errors(entity_id: str) -> Any:
        shown = await hass.config_entries.flow.async_configure(
            result["flow_id"], {**REQUIRED, "start_value": entity_id}
        )
        return shown["errors"]

    refused = {"start_value": "degree_minutes_selected"}
    assert await errors(degree_minutes(hass)) == refused
    # Another model with another ID: the range gives it away.
    hass.states.async_set("number.other", "-120", {"min": -3000, "max": 3000})
    assert await errors("number.other") == refused


async def test_setup_refuses_the_degree_minutes(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """A setup from before the check does not start, so nothing is written."""
    data = {**entry.data, "start_value": degree_minutes(hass)}
    hass.config_entries.async_update_entry(entry, data=data)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR


async def test_no_write_with_a_range_above_zero(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """If the range only shows up later, the check still refuses."""
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    hass.states.async_set(
        ENTITIES["start_value"], "-300", {"min": -30000.0, "max": 30000.0}
    )
    await press(hass, entry)
    assert pump.writes == []
    assert entry.runtime_data.last_result is CheckResult.OUT_OF_RANGE


async def test_outdoor_sensor_that_stands_still(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An own outdoor sensor with an empty battery must not decide anything."""
    registry = er.async_get(hass)
    for key in ("start_value", "supply_actual", "degree_minutes", "outdoor_raw"):
        domain, name = ENTITIES[key].split(".")
        platform = "zha" if key == "outdoor_raw" else "myuplink"
        registry.async_get_or_create(
            domain, platform, f"x-{key}", suggested_object_id=name
        )
    await async_setup_component(hass, "number", {})
    pump = HeatPump(hass)
    pump.set("nibe_avg", "5.5")
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    outdoor = ENTITIES["outdoor_raw"]
    monkeypatch.delitem(ENTITIES, "outdoor_raw")
    await pass_hours(hass, freezer, 2.9, pump.poll)
    assert value(hass, entry, "status") != "outdoor_stale"
    await pass_hours(hass, freezer, 10, pump.poll)
    assert pump.writes == []
    assert value(hass, entry, "status") == "outdoor_stale"
    assert value(hass, entry, "summary") == "problem"
    await press(hass, entry)
    assert pump.writes == []
    # The time of the silence survives a reload.
    assert await hass.config_entries.async_reload(entry.entry_id)
    coordinator = entry.runtime_data
    assert set(coordinator._silent_since) == {"outdoor"}
    # With a new battery, the average starts again with real readings only.
    monkeypatch.setitem(ENTITIES, "outdoor_raw", outdoor)
    pump.set("outdoor_raw", "5.0")
    await pass_hours(hass, freezer, 2.5, pump.poll)
    assert not coordinator._silent_since
    assert coordinator.data.mean is None
    await pass_hours(hass, freezer, 1, pump.poll)
    assert coordinator.data.mean == 5.0


async def test_readings_from_before_an_outage(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """MyUplink keeps the last values while the heat pump is offline."""
    top = "sensor.wp_bt7"
    hass.states.async_set(top, "37", {"unit_of_measurement": "°C"})
    with_options(hass, entry, hot_water_top=top, notify_actions=NOTIFY)
    calls = notifications(hass)
    for key, reading in {
        "outdoor_raw": "9.0",
        "nibe_avg": "9.0",
        "start_value": "-220",
        "priority": "30",
        "compressor_status": "60",
        "frequency": "45",
    }.items():
        pump.set(key, reading)
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    coordinator = entry.runtime_data
    before = coordinator.data.day.runtime
    pump.set("connectivity", "off")
    await pass_hours(hass, freezer, 5.5, pump.poll)
    # No runtime and no message about hot water from values that stand still.
    assert coordinator.data.day.runtime - before <= 600
    assert not [call for call in calls if "Warmwasser" in call.data["title"]]
    pump.set("connectivity", "on")
    pump.set("outdoor_raw", "0.0")
    pump.set("nibe_avg", "4.0")
    await pass_hours(hass, freezer, 0.1, pump.poll)
    assert not coordinator._silent_since
    await press(hass, entry)
    assert pump.writes == []
    assert coordinator.last_result is CheckResult.MISSING_DATA
    stored = coordinator._stored_data()["silence"]
    coordinator._silences = ()
    coordinator._restore_silence(stored)
    assert len(coordinator._silences) == 1
    # Damaged entries are left out.
    damaged = {"over": [[], ["x", 1, 2], *stored["over"]], "since": 3}
    coordinator._restore_silence(damaged)
    assert len(coordinator._silences) == 1


async def test_short_loss_of_the_connection(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A few minutes offline change nothing in the figures."""
    await setup(hass, entry)
    pump.set("connectivity", "off")
    await pass_hours(hass, freezer, 1 / 12, pump.poll)
    assert not entry.runtime_data._silent_since
    pump.set("connectivity", "on")
    await pass_hours(hass, freezer, 0.5, pump.poll)
    assert entry.runtime_data._silences == ()


async def test_finished_comparison_is_over(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Its second value is a normal number once the heat pump has left it."""

    async def weather(hours: float, temperature: float) -> None:
        pump.set("outdoor_raw", temperature)
        pump.set("nibe_avg", temperature)
        await pass_hours(hass, freezer, hours, pump.poll)

    pump.set("outdoor_raw", "9.0")
    pump.set("nibe_avg", "9.0")
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    coordinator = entry.runtime_data
    coordinator._compared = Comparison(
        CompareZone.MILD, -300, -250, T0, stages=coordinator.settings.stages
    )
    # As long as the second value is set, it belongs to its zone.
    pump.set("start_value", -250.0)
    await weather(0.1, 9.0)
    assert coordinator._active_settings(T0).resting == (-250, 0)
    pump.set("start_value", -300.0)
    await weather(0.1, 9.0)
    assert coordinator._active_settings(T0).resting is None
    assert coordinator._stored_data()["second_left"] is True
    # Later, the same number is used for another zone and then moved.
    coordinator.async_change_setting("stage_mild", -250.0)
    await weather(40, 3.0)
    coordinator.async_change_setting("stage_mild", -240.0)
    await weather(30, 4.6)
    assert pump.writes == [-250, -240]


# --- History -------------------------------------------------------------------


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


async def test_new_sensor_for_the_alarm_number(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    now: datetime,
    freezer: FrozenDateTimeFactory,
    entry: MockConfigEntry,
) -> None:
    """A sensor without a past says nothing about the defrosts of that time."""
    freezer.move_to(now - 9 * DAY)
    await record_starts(hass, freezer, now, HeatPump(hass))
    hass.states.async_set("sensor.wp_alarm", "0")
    with_options(hass, entry, alarm_count="sensor.wp_alarm")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    data = entry.runtime_data.data
    assert data.cold_per_day > 9
    assert data.defrosts_per_day > 2
    assert data.zones[0]["starts_per_day"] > 9


async def test_new_evaluation_knows_the_downtime(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    now: datetime,
    freezer: FrozenDateTimeFactory,
    entry: MockConfigEntry,
) -> None:
    """The time without Home Assistant does not count when a source is added."""
    freezer.move_to(now - 9 * DAY)
    await record_starts(hass, freezer, now, HeatPump(hass), off=(26, 98))
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    entry.runtime_data._downtimes = ((now - 98 * HOUR, now - 26 * HOUR),)
    hass.states.async_set("sensor.room", "21", {"unit_of_measurement": "°C"})
    with_options(hass, entry, room="sensor.room")
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert 5.5 < entry.runtime_data.data.zone_days < 6.5


async def test_failed_first_setup_is_filled_later(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    now: datetime,
    freezer: FrozenDateTimeFactory,
    entry: MockConfigEntry,
) -> None:
    """An error of the database at the first start does not cost the history."""
    freezer.move_to(now - 9 * DAY)
    await record_starts(hass, freezer, now, HeatPump(hass))
    with patch(
        "custom_components.nibe_gm.coordinator_base.history"
        ".state_changes_during_period",
        side_effect=OperationalError("x", None, Exception("locked")),
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data
    assert len(coordinator._monitor.days) >= 8
    assert coordinator.data.cold_per_day > 9
    assert {"monitor", "zones", "tracker"} <= set(coordinator._stored_data())


@pytest.mark.parametrize("damaged", [[[]], [["2026-12-16T01:00:00+00:00"]], [""]])
async def test_damaged_downtimes(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    hass_storage: dict[str, Any],
    damaged: list[Any],
) -> None:
    """A damaged entry is left out and does not stop the integration."""
    coordinator = await setup(hass, entry)
    await hass.config_entries.async_unload(entry.entry_id)
    hass_storage[coordinator._store.key]["data"]["downtimes"] = damaged
    await setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data._downtimes == ()


def test_averages_leave_out_what_nobody_saw() -> None:
    """14 days with 12 cold starts a day, nobody saw 5 of them."""
    tracker = CompressorTracker()
    seen, frequency = StepHistory(20 * DAY), StepHistory(20 * DAY)
    seen.add(T0, 30)
    tracker.update_count(T0, 100, classify=True)
    count = 100
    for index in range(1, 14 * 12):
        moment = T0 + index * 2 * HOUR
        count += 1
        if 5 * DAY <= moment - T0 < 10 * DAY:
            seen.add(moment, None)
            frequency.add(moment, None)
            continue
        first = moment - T0 == 10 * DAY
        seen.add(moment, 30)
        frequency.add(moment, 40)
        frequency.add(moment + HOUR, 0)
        tracker.update_count(moment, count, classify=not first)
    now = T0 + 14 * DAY
    unseen = unseen_time(seen, T0, now)
    assert unseen == 5 * DAY
    assert tracker.per_day(now, COLD) == 7.6
    assert tracker.per_day(now, COLD, unseen=unseen) == pytest.approx(11.9, abs=0.1)
    split = split_runs(frequency, seen, tracker.starts, T0, now)
    assert split is not None
    assert split.heating.per_day == pytest.approx(11.9, abs=0.2)
    # Short gaps count, and what was before the first reading is no gap.
    assert unseen_time(StepHistory(DAY), T0, now) == timedelta(0)
    # Hardly anything seen: no average.
    assert tracker.per_day(now, COLD, unseen=13.8 * DAY) is None


def test_recorded_start_during_an_outage() -> None:
    """A start after a standstill is a cold start, as in the live evaluation."""
    base = {
        "start_value": -300,
        "heating_stop": 17,
        "outdoor_raw": 5,
        "nibe_avg": 5,
        "priority": 30,
        "compressor_status": 20,
        "defrost": 0,
        "frequency": 0,
        "number_of_starts": 100,
    }
    events: list[Any] = [(T0, key, float(item)) for key, item in base.items()]
    out, back = T0 + HOUR, T0 + 1.5 * HOUR
    events += [(out, key, None) for key in ("frequency", "number_of_starts")]
    events += [(back, "number_of_starts", 101.0), (back, "frequency", 40.0)]
    result = replay(events, T0, T0 + 3 * HOUR)
    assert sum(item.starts for item in result.buckets.values()) == 1


@pytest.mark.parametrize(
    ("priority", "kind"), [(60, StartKind.COOLING), (20, StartKind.COLD)]
)
async def test_recorded_starts_in_summer(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    priority: int,
    kind: StartKind,
) -> None:
    """While cooling is evaluated, recorded cooling starts are no cold starts."""
    coordinator = await setup(hass, entry)
    states = {
        "nibe_avg": [(0, 25.0)],
        "heating_stop": [(0, 17.0)],
        "priority": [(0, 10.0), (121, float(priority)), (150, 10.0)],
        "number_of_starts": [(0, 100.0), (120, 101.0)],
    }

    async def recorded(key: str, _span: timedelta) -> list[State]:
        return [
            State(ENTITIES[key], str(item), last_updated=T0 + timedelta(minutes=minute))
            for minute, item in states.get(key, [])
        ]

    coordinator.evaluates_cooling = True
    with patch.object(coordinator, "_async_recorded", recorded):
        await coordinator._async_seed_tracker()
    assert [item[2] for item in coordinator._tracker.starts] == [kind]


def test_marks_in_recorded_readings() -> None:
    """Standstill and downtime leave a gap, and the last value comes back."""
    readings = [(T0, 1.0), (T0 + HOUR, 2.0), (T0 + 5 * HOUR, 3.0)]
    begin, end = T0 + 2 * HOUR, T0 + 4 * HOUR
    assert cut(list(readings), begin, end) == [
        *readings[:2],
        (begin, None),
        (end, 2.0),
        readings[2],
    ]
    # Still going on: what comes later is no reading either.
    assert cut(list(readings), begin, None) == [*readings[:2], (begin, None)]
    # A new reading at the very end, and nothing known before.
    assert cut(list(readings), begin, T0 + 5 * HOUR)[-2:] == [
        (begin, None),
        readings[2],
    ]
    assert cut(list(readings), T0 - DAY, T0 - HOUR) == readings
    minutes = timedelta(minutes=5)
    assert without_downtimes(readings, [(begin, end)], minutes) == [
        *readings[:2],
        (begin, None),
        readings[2],
    ]


# --- Units and entities ----------------------------------------------------------


async def test_every_state_has_its_own_unit(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    now: datetime,
    freezer: FrozenDateTimeFactory,
    entry: MockConfigEntry,
) -> None:
    """A changed unit does not make 0.8 kW out of 800 kW, or the other way round."""
    power = "sensor.wp_power"
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    freezer.move_to(now - DAY)
    pump = HeatPump(hass)
    hass.states.async_set(power, "800", {"unit_of_measurement": "W"})
    freezer.move_to(now - HOUR)
    hass.states.async_set(power, "0.8", {"unit_of_measurement": "kW"})
    await async_wait_recording_done(hass)
    freezer.move_to(now)
    with_options(hass, entry, energy=power)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data
    hours = (now - midnight) / HOUR + 1  # local midnight is an hour earlier
    assert coordinator.data.energy_today == pytest.approx(0.8 * hours, abs=0.05)
    # The same while Home Assistant runs, from the first moment on.
    hass.states.async_set(power, "800", {"unit_of_measurement": "W"})
    await hass.async_block_till_done()
    await pass_hours(hass, freezer, 1, pump.poll)
    assert coordinator.data.energy_today == pytest.approx(0.8 * (hours + 1), abs=0.05)


@pytest.mark.parametrize(
    ("reading", "unit"),
    [
        ("0.6", "m³/h"),
        ("600", "L/h"),
        ("600", "l/h"),
        ("2.6417", "gal/min"),
        ("10", "L/min"),
        ("10", "l/m"),
        ("10", None),
    ],
)
def test_unit_of_the_flow(reading: str, unit: str | None) -> None:
    """The guide value is in l/min, whatever the sensor reports."""
    state = State("sensor.flow", reading, {"unit_of_measurement": unit} if unit else {})
    assert plausible_reading("flow", state) == pytest.approx(10, abs=0.01)


def registered(hass: HomeAssistant, states: dict[str, str]) -> None:
    """Register entities of myUplink by the end of their unique ID."""
    for suffix, state in states.items():
        domain = "number" if suffix == "47206" else "sensor"
        entry = er.async_get(hass).async_get_or_create(
            domain, "myuplink", f"x-{suffix}"
        )
        hass.states.async_set(entry.entity_id, state)


async def test_operating_mode_as_text(hass: HomeAssistant) -> None:
    """The form suggests the number next to the text and explains the text."""
    HeatPump(hass)
    registered(hass, {"47206": "-300", "49994": "Heating", "49994-raw": "30"})
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    registry = er.async_get(hass)
    raw = registry.async_get_entity_id("sensor", "myuplink", "x-49994-raw")
    text = registry.async_get_entity_id("sensor", "myuplink", "x-49994")
    assert suggested(result)["priority"] == raw
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**REQUIRED, "priority": text}
    )
    assert result["errors"] == {"priority": "entity_not_a_number"}


@pytest.mark.parametrize(
    ("reading", "unit", "used"),
    [("70", "°F", True), ("21", "°C", True), ("70", "°C", False)],
)
async def test_room_sensor_in_fahrenheit(
    hass: HomeAssistant, reading: str, unit: str, used: bool
) -> None:
    """The setup takes over the room sensor of the heat pump in both units."""
    HeatPump(hass)
    hass.states.async_set("sensor.wp_room", reading, {"unit_of_measurement": unit})
    with patch(
        "custom_components.nibe_gm.config_flow.async_suggest_extras",
        return_value={"room": "sensor.wp_room"},
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        for values in (REQUIRED, OPTIONAL, {**STAGES, "initial_writes": 0}):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], values
            )
    assert ("room" in result["result"].options) is used


# --- Messages --------------------------------------------------------------------


async def test_failed_save_after_another_check(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A check in between does not hide that saving failed again."""
    calls = notifications(hass)
    with_options(hass, entry, notify_actions=NOTIFY)
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    coordinator = entry.runtime_data
    with patch.object(coordinator, "_async_lock_saved", return_value=False):
        await press(hass, entry)
        assert len(calls) == 1
        pump.set("priority", 20)
        await press(hass, entry)
        assert coordinator.last_result is CheckResult.HOT_WATER
        pump.set("priority", 10)
        # It gets warm: the write is not needed any more.
        pump.set("outdoor_raw", "9.0")
        pump.set("nibe_avg", "9.0")
        await pass_hours(hass, freezer, 7, pump.poll)
        assert coordinator._not_before is None
        pump.set("outdoor_raw", "0.0")
        pump.set("nibe_avg", "0.0")
        await pass_hours(hass, freezer, 7, pump.poll)
        await press(hass, entry)
    assert len(calls) == 2
    assert pump.writes == []


async def test_waiting_comparison_while_off(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The text says why the comparison does not begin."""
    item = Comparison(CompareZone.MILD, -300, -250, None)
    text = describe(item, None, T0, running=True, on=False, t=GERMAN)
    assert "Automatik ist aus" in text
    assert "beginnt von selbst" not in text
    text = describe(item, None, T0, running=True, paused=True, t=ENGLISH)
    assert "is paused" in text
    coordinator = await setup(hass, entry)
    await coordinator.async_set_comparison("mild")
    assert "Automatik ist aus" in coordinator.data.compare_text
    await switch(hass, entry, "turn_on")
    assert "beginnt von selbst" in coordinator.data.compare_text
    await coordinator.async_set_pause("1_day")
    assert "macht Pause" in coordinator.data.compare_text


# --- The wiring in the running integration -----------------------------------------


async def test_old_readings_stay_out_after_a_reload(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    now: datetime,
    freezer: FrozenDateTimeFactory,
    entry: MockConfigEntry,
) -> None:
    """The recorder still knows the values from the outage, but not that it was one."""
    freezer.move_to(now - 7 * HOUR)
    pump = HeatPump(hass)
    pump.set("outdoor_raw", "9.0")
    pump.set("nibe_avg", "4.0")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await switch(hass, entry, "turn_on")
    freezer.move_to(now - 5.5 * HOUR)
    pump.set("connectivity", "off")
    await pass_hours(hass, freezer, 2, pump.poll)
    await async_wait_recording_done(hass)
    # Reloaded in the middle of the outage: nothing is known for its time.
    assert await hass.config_entries.async_reload(entry.entry_id)
    coordinator = entry.runtime_data
    assert set(coordinator._silent_since) == {"pump"}
    last = coordinator._outdoor._samples[-1]
    assert last[1] is None
    await pass_hours(hass, freezer, 3.4, pump.poll)
    pump.set("connectivity", "on")
    pump.set("outdoor_raw", "0.0")
    await pass_hours(hass, freezer, 0.1, pump.poll)
    await async_wait_recording_done(hass)
    # And reloaded after it.
    assert await hass.config_entries.async_reload(entry.entry_id)
    await press(hass, entry)
    assert entry.runtime_data.data.mean is None
    assert pump.writes == []


async def test_connected_but_nothing_new(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """After 30 minutes without a report, the last values are no readings."""
    pump.set("frequency", "45")
    pump.set("priority", "30")
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    coordinator = entry.runtime_data
    before = coordinator.data.day.runtime

    def outdoor_time() -> float:
        return sum(item.get("outdoor_s") for item in coordinator._monitor.days.values())

    def zone_time() -> float:
        return sum(item.seconds for item in coordinator._zones.buckets.values())

    days_before, zones_before = outdoor_time(), zone_time()
    # The simulated heat pump polls by itself, so its entities have to be hidden.
    with patch.dict(ENTITIES, clear=True):
        await pass_hours(hass, freezer, 4, pump.poll)
    assert set(coordinator._silent_since) == {"pump"}
    assert coordinator.data.day.runtime - before <= 600
    # A stray value does not end the gap in the average before the next look.
    coordinator._process(
        "outdoor_raw", None, State(ENTITIES["outdoor_raw"], "3"), dt_util.utcnow()
    )
    assert coordinator._outdoor._samples[-1][1] is None
    # The average is gone by now. The reason is still named.
    assert coordinator.data.mean is None
    assert coordinator.data.status is CheckResult.STALE
    assert outdoor_time() - days_before <= 3600
    assert zone_time() - zones_before <= 3600
    assert coordinator._unknown("priority")


def test_silent_outdoor_sensor_is_no_news() -> None:
    """It neither starts the 6 hours again nor hides behind a failed save."""
    assert CheckResult.OUTDOOR_STALE in _NO_NEWS
    assert (
        _shown_status(CheckResult.OUTDOOR_STALE, CheckResult.NOT_SAVED)
        is CheckResult.OUTDOOR_STALE
    )


async def test_starts_counted_after_an_outage(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """MyUplink kept the old counter, so nobody knows the kind of these starts."""
    await setup(hass, entry)
    coordinator = entry.runtime_data
    await pass_hours(hass, freezer, 0.5, pump.poll)
    pump.set("connectivity", "off")
    await pass_hours(hass, freezer, 4, pump.poll)
    # The connection is back first, the counter follows a minute later.
    pump.set("connectivity", "on")
    await pass_hours(hass, freezer, 1 / 12, pump.poll)
    pump.set("number_of_starts", "21948.0")
    await hass.async_block_till_done()
    assert coordinator._tracker.starts[-1][1:] == (3, None)
    await pass_hours(hass, freezer, 1, pump.poll)
    pump.set("number_of_starts", "21949.0")
    await hass.async_block_till_done()
    assert coordinator._tracker.starts[-1][1:] == (1, COLD)


async def test_averages_in_the_running_integration(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
) -> None:
    """The entities use the time in which somebody saw the heat pump."""
    await setup(hass, entry)
    coordinator = entry.runtime_data
    now = dt_util.utcnow()
    tracker = coordinator._tracker
    tracker.since = tracker.classified_since = now - 10 * DAY
    tracker.starts = [(now - index * HOUR, 1, COLD) for index in range(1, 61)]
    tracker.defrosts = [now - index * HOUR for index in range(30, 0, -1)]
    priority = coordinator._priority
    priority.clear()
    priority.add(now - 10 * DAY, 30)
    priority.add(now - 8 * DAY, None)
    priority.add(now - 4 * DAY, 30)
    coordinator.async_refresh_data()
    data = coordinator.data
    assert (data.cold_per_day, data.defrosts_per_day) == (10.0, 5.0)
    assert data.monitoring.cold_per_year == 3650
    names = {row["name"]: row["value"] for row in data.checks}
    assert any("10" in text for name, text in names.items() if "Kaltstarts" in name)


async def test_way_back_is_remembered(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The end of a comparison counts anew, and a restart keeps what is known."""
    await setup(hass, entry)
    coordinator = entry.runtime_data
    stages = coordinator.settings.stages
    coordinator._compared = Comparison(CompareZone.MILD, -300, -250, T0, stages=stages)
    # While a write is on its way, the old value says nothing.
    coordinator._busy = True
    coordinator._follow_way_back()
    assert not coordinator._second_left
    coordinator._busy = False
    # Neither does a value that stands still.
    coordinator._silent_since = {"pump": T0}
    coordinator._follow_way_back()
    assert not coordinator._second_left
    coordinator._silent_since = {}
    coordinator._follow_way_back()
    assert coordinator._second_left
    assert await hass.config_entries.async_reload(entry.entry_id)
    coordinator = entry.runtime_data
    assert coordinator._second_left
    begun = Comparison(CompareZone.MILD, -300, -250, dt_util.utcnow(), stages=stages)
    coordinator._comparison = begun
    coordinator._end_comparison(finished=False)
    assert not coordinator._second_left
    coordinator._second_left = True
    coordinator._comparison = replace(begun, second=-260)
    coordinator._drop_unfit_comparison()
    assert not coordinator._second_left


async def test_cooling_stands_still_with_the_heat_pump(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The last values of an offline heat pump are no cooling."""
    register(hass, sources={"cooling_start": START_COOLING, "cooling_energy": METER})
    registry = er.async_get(hass)
    for key, entity_id in ENTITIES.items():
        if key != "start_value":
            state = hass.states.get(entity_id)
            assert state is not None
            hass.states.async_remove(entity_id)
            domain, name = entity_id.split(".")
            registry.async_get_or_create(
                domain, "myuplink", f"x-{key}", suggested_object_id=name
            )
            hass.states.async_set(entity_id, state.state, state.attributes)
    hass.states.async_set(METER, "100", {"unit_of_measurement": "kWh"})
    for key, reading in {
        "nibe_avg": "25.0",
        "outdoor_raw": "28.0",
        **COOLING_DAY,
    }.items():
        pump.set(key, reading)
    await setup(hass, entry)
    coordinator = entry.runtime_data
    assert coordinator._monitor.cold_source == METER
    await pass_hours(hass, freezer, 0.5, pump.poll)
    assert coordinator._cooling_tick.active
    assert coordinator._cooling_tick.cold_meter == 100
    pump.set("connectivity", "off")
    await pass_hours(hass, freezer, 1, pump.poll)
    assert not coordinator._cooling_tick.active
    assert coordinator._cooling_tick.cold_meter is None
    coordinator.async_source_renamed(METER, "sensor.new_name")
    assert coordinator._monitor.cold_source == "sensor.new_name"


async def test_recorded_details(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Recorded readings keep their unit, their kind and the standstill."""
    coordinator = await setup(hass, entry)
    states = {
        "frequency": [(0, 0.0), (60, None), (90, 40.0)],
        "compressor_status": [(0, 20.0)],
        "priority": [(0, 30.0)],
        "number_of_starts": [(0, 100.0), (60, None), (90, 101.0)],
    }

    async def recorded(key: str, _span: timedelta) -> list[State]:
        return [
            State(
                ENTITIES[key],
                "unavailable" if item is None else str(item),
                last_updated=T0 + timedelta(minutes=minute),
            )
            for minute, item in states.get(key, [])
        ]

    coordinator._frequency.clear()
    coordinator._fill(
        "frequency", coordinator._frequency, await recorded("frequency", DAY)
    )
    with patch.object(coordinator, "_async_recorded", recorded):
        await coordinator._async_seed_tracker()
    assert [item[2] for item in coordinator._tracker.starts] == [COLD]
    # A meter is no power sensor, whatever its number is.
    coordinator.entities["energy"] = "sensor.any"
    coordinator._factors["energy"] = 1.0
    coordinator.energy_kind = "power"
    meter = State("sensor.any", "5", {"unit_of_measurement": "kWh"})
    assert coordinator._reading("energy", meter) is None
    with patch(
        "custom_components.nibe_gm.coordinator_base.history"
        ".state_changes_during_period",
        return_value={},
    ) as read:
        hass.config.components.add("recorder")
        executor = AsyncMock(side_effect=lambda job, *args: job(*args))
        with patch(
            "custom_components.nibe_gm.coordinator_base.get_instance",
            return_value=SimpleNamespace(async_add_executor_job=executor),
        ):
            for key in ("flow", "energy", "outdoor_raw", "priority"):
                await coordinator._async_recorded(key, DAY)
        hass.config.components.remove("recorder")
    without_attributes = [call.args[4] for call in read.call_args_list]
    assert without_attributes == [False, False, False, True]


def test_recorded_unseen_start_is_known_to_the_monitor() -> None:
    """So a start for hot water after an outage is not rated as one from standstill."""
    monitor = Monitor()
    base = {"priority": 30, "compressor_status": 20, "frequency": 0}
    events: list[Any] = [(T0, key, float(item)) for key, item in base.items()]
    out, back = T0 + HOUR, T0 + 1.5 * HOUR
    events += [(T0, "number_of_starts", 100.0)]
    events += [(out, key, None) for key in ("number_of_starts", "frequency")]
    events += [(back, "number_of_starts", 101.0), (back, "frequency", 40.0)]
    replay(events, T0, back + HOUR, monitor=monitor, time_zone=UTC)
    (day,) = monitor.days.values()
    assert day.get("run_starts") == 1


def test_last_reading_before_a_silence_stays() -> None:
    """The compressor stopped in the very last report. That is still known."""
    history = StepHistory(15 * DAY)
    history.add(T0, 45)
    history.add(T0 + HOUR, 0)
    history.interrupt(T0 + HOUR)
    later = T0 + 2 * HOUR
    assert history.last_valid(later) == 0
    assert list(history.segments(T0 + 1.1 * HOUR, later)) == []
    # The same when the history is filled from the recorder after a reload.
    filled = StepHistory(15 * DAY)
    for moment, item in cut([(T0, 45.0), (T0 + HOUR, 0.0)], T0 + HOUR, None):
        filled.add(moment, item)
    assert filled.last_valid(later) == 0
    assert list(filled.segments(T0 + 1.1 * HOUR, later)) == []


def test_damaged_part_starts_again() -> None:
    """A list that is too short is damaged data like any other."""
    result = NibeGmCoordinator._restore_part([], lambda data: data[0], lambda: "new")
    assert result == "new"


async def test_text_in_the_options(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The form for the sources refuses a text as well."""
    await setup(hass, entry)
    hass.states.async_set("sensor.alarm_text", "No alarm")
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "extras"}
    )
    values = {key: item for key, item in suggested(result).items() if item is not None}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {**values, "alarm_count": "sensor.alarm_text", "forecast_hours": 13},
    )
    assert result["errors"] == {"alarm_count": "entity_not_a_number"}
    assert suggested(result)["forecast_hours"] == 13
    assert "alarm_count" not in entry.options
    # The alarm and the utility lock are on or off, that is no wrong text.
    hass.states.async_set("binary_sensor.lock", "off")
    values.pop("alarm_count", None)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**values, "block": "binary_sensor.lock"}
    )
    assert result["type"] == "create_entry"


async def test_start_value_without_a_range(
    hass: HomeAssistant, now: datetime, entry: MockConfigEntry
) -> None:
    """MyUplink shows up to 30000 if the heat pump names no range."""
    registry = er.async_get(hass)
    domain, name = ENTITIES["start_value"].split(".")
    registry.async_get_or_create(
        domain, "myuplink", "x-47206", suggested_object_id=name
    )
    await async_setup_component(hass, "number", {})
    pump = HeatPump(hass)
    hass.states.async_set(
        ENTITIES["start_value"], "-300", {"min": -30000.0, "max": 30000.0}
    )
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await press(hass, entry)
    assert pump.writes == [-220]


async def test_second_value_that_arrives_after_the_comparison(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A late write keeps the zone, so the way back has its buffer."""
    pump.set("start_value", -220.0)
    coordinator = await setup(hass, entry)
    write = {
        "time": dt_util.utcnow().isoformat(),
        "from": -220,
        "to": -250,
        "outdoor": 0.0,
        "forecast": False,
        "result": CheckResult.NOT_CONFIRMED,
    }
    coordinator._monitor.log_change(write, 100)
    coordinator._known_start = -250
    coordinator._compared = Comparison(
        CompareZone.TRANSITION, -220, -250, dt_util.utcnow() - timedelta(days=8)
    )

    async def minute() -> None:
        freezer.tick(60)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()

    await minute()
    assert not coordinator._second_left
    pump.set("start_value", -250.0)
    await minute()
    assert not coordinator._second_left
    assert coordinator._settings_after_comparison().resting == (-250, 1)
    freezer.tick(timedelta(minutes=10))
    pump.set("start_value", -220.0)
    await minute()
    assert coordinator._second_left


async def test_silent_outdoor_sensor_is_shown_while_the_automation_is_off(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The traffic light warns, as for a heat pump that is offline."""
    coordinator = await setup(hass, entry)
    assert not coordinator.enabled
    with patch.object(
        type(coordinator), "_outdoor_age", return_value=timedelta(hours=4)
    ):
        coordinator.async_refresh_data()
    assert value(hass, entry, "status") == "disabled"
    assert value(hass, entry, "summary") == "problem"


async def test_starts_of_an_outage_with_kept_values_have_no_kind(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Their time does not count for the averages, so they must not either."""
    coordinator = await setup(hass, entry)
    pump.set("connectivity", "off")
    await pass_hours(hass, freezer, 5, pump.poll)
    pump.set("connectivity", "on")
    pump.set("number_of_starts", 21950)
    await pass_hours(hass, freezer, 1, pump.poll)
    assert [item[1:] for item in coordinator._tracker.starts] == [(5, None)]


async def test_silence_belongs_to_its_sensor(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """A new sensor does not take over the silence. A new name does."""
    coordinator = await setup(hass, entry)
    begin = dt_util.utcnow() - timedelta(hours=5)
    coordinator._silent_since = {"outdoor": begin, "pump": begin}
    coordinator._silences = (("outdoor", begin, dt_util.utcnow()),)
    stored = coordinator._silence_as_dict()

    coordinator.entities["outdoor_raw"] = "sensor.new"
    coordinator._restore_silence(stored)
    assert coordinator._silent_since == {"pump": begin}
    assert coordinator._silences == ()

    coordinator.async_source_renamed("sensor.new", "sensor.renamed")
    assert coordinator.entities["outdoor_raw"] == "sensor.renamed"
    assert coordinator._silence_as_dict()["sources"]["outdoor"] == "sensor.renamed"


async def test_late_source_during_an_outage(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The last value from before the outage does not count as a reading."""
    with_options(hass, entry, heat_output="sensor.heat")
    coordinator = await setup(hass, entry)
    pump.set("connectivity", "off")
    await pass_hours(hass, freezer, 1, pump.poll)
    hass.states.async_set("sensor.heat", "8", {"unit_of_measurement": "kW"})
    await pass_hours(hass, freezer, 1, pump.poll)
    assert "heat_output" in coordinator._factors
    assert coordinator._heat.last_valid(dt_util.utcnow()) is None


@pytest.mark.parametrize(("helper", "status"), [(True, False), (False, True)])
async def test_outdoor_sensor_that_only_reports_changes(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    helper: bool,
    status: bool,
) -> None:
    """A template sensor says nothing in steady weather, and nothing is wrong."""
    er.async_get(hass).async_get_or_create(
        "number", "myuplink", "x-47206", suggested_object_id="wp_start_compressor"
    )
    hass.states.async_set("sensor.garden", "0.0", {"unit_of_measurement": "°C"})
    if helper:
        outdoor = "sensor.rounded"
        assert await async_setup_component(
            hass,
            "template",
            {
                "template": {
                    "sensor": {
                        "name": "Rounded",
                        "state": "{{ states('sensor.garden') | float | round(0) }}",
                    }
                }
            },
        )
        await hass.async_block_till_done()
    else:
        outdoor = "sensor.garden"
    assert hass.states.get(outdoor) is not None
    pump = HeatPump(hass)
    data = {**entry.data, "outdoor_raw": outdoor}
    hass.config_entries.async_update_entry(entry, data=data)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await switch(hass, entry, "turn_on")
    await pass_hours(hass, freezer, 4, pump.poll)
    assert (value(hass, entry, "status") == "outdoor_stale") is status
    if helper:
        assert entry.runtime_data.data.mean == 0


def test_recorded_starts_reported_after_an_outage() -> None:
    """The counter kept its value, so the starts after it have no kind."""
    base = {
        "start_value": -300,
        "heating_stop": 17,
        "outdoor_raw": 5,
        "nibe_avg": 5,
        "priority": 30,
        "compressor_status": 20,
        "defrost": 0,
        "frequency": 40,
        "number_of_starts": 100,
    }
    events: list[Any] = [(T0, key, float(item)) for key, item in base.items()]
    out, back = T0 + HOUR, T0 + 9 * HOUR
    for key, item in base.items():
        events += [(out, key, None), (back, key, float(item))]
    minute = timedelta(minutes=1)
    late = [(back + minute, "number_of_starts", 103.0)]
    result = replay(events + late, T0, back + 3 * HOUR)
    assert sum(item.starts for item in result.buckets.values()) == 0
    # A start that is reported later is a normal one.
    late = [(back + 20 * minute, "number_of_starts", 101.0)]
    result = replay(events + late, T0, back + 3 * HOUR)
    assert sum(item.starts for item in result.buckets.values()) == 1


async def test_clock_that_was_ahead(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """An outage from the future does not concern the starts of now."""
    coordinator = await setup(hass, entry)
    now = dt_util.utcnow()
    coordinator._silences = (("pump", now + DAY, now + 2 * DAY),)
    assert not coordinator.was_silent("number_of_starts", now)
    coordinator._silences = (("pump", now - DAY, now - HOUR / 12),)
    assert coordinator.was_silent("number_of_starts", now)
