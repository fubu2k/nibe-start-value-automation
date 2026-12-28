"""Alarm number 183 is a defrost, missed defrosts, and short outages."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.recorder.common import (
    async_wait_recording_done,
)

from homeassistant.components.recorder import Recorder
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.util import dt as dt_util

from custom_components.nibe_gm.const import (
    CONF_ALARM_COUNT,
    CONF_COMPRESSOR_STATUS,
    CONF_DEFROST,
    CONF_NUMBER_OF_STARTS,
    CONF_OUTDOOR,
    CONF_PRIORITY,
)
from custom_components.nibe_gm.history import (
    CompressorTracker,
    StartKind,
    defrost_signal,
)
from custom_components.nibe_gm.monitor import Monitor
from custom_components.nibe_gm.zones import replay

from .conftest import HeatPump
from .test_control import press, setup, switch, value
from .test_safety import ALARM, minutes, notifications

CODE = "sensor.wp_alarm_number"
T0 = datetime(2026, 12, 1, tzinfo=UTC)


def at(minute: float) -> datetime:
    """Return a point in time."""
    return T0 + timedelta(minutes=minute)


async def start(hass: HomeAssistant, entry: MockConfigEntry) -> list[ServiceCall]:
    """Set up with the alarm sensors and collect the titles of all messages."""
    hass.states.async_set(CODE, "0")
    hass.states.async_set(ALARM, "off")
    calls = notifications(hass)
    data = {"message": "{{ title }}: {{ message }}"}
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            "alarm": ALARM,
            "alarm_count": CODE,
            "notify_actions": [{"action": "notify.test", "data": data}],
        },
    )
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    return calls


async def test_code_183_is_a_defrost(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """No red light and no message, but still no write. The defrost counts once."""
    calls = await start(hass, entry)
    assert value(hass, entry, "summary") == "good"
    hass.states.async_set(CODE, "183.0")
    await press(hass, entry)
    assert pump.writes == []
    assert value(hass, entry, "last_result") == "defrost"
    # The other sensor reports the same defrost a little later.
    pump.set("defrost", 1)
    await minutes(hass, freezer, 7)
    assert calls == []
    assert value(hass, entry, "summary") == "good"
    assert value(hass, entry, "defrosts_today") == "1"

    hass.states.async_set(CODE, "0")
    pump.set("defrost", 0)
    await minutes(hass, freezer, 1)
    assert value(hass, entry, "defrosts_today") == "1"
    await press(hass, entry)
    assert pump.writes == [-220]


async def test_every_other_code_stays_an_alarm(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Another number stops the write and is named in the message."""
    calls = await start(hass, entry)
    hass.states.async_set(CODE, "221")
    await press(hass, entry)
    assert pump.writes == []
    assert value(hass, entry, "last_result") == "alarm"
    assert value(hass, entry, "summary") == "problem"
    await minutes(hass, freezer, 6)
    assert len(calls) == 1
    assert "Nummer 221" in calls[0].data["message"]


async def test_alarm_wins_over_code_183(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """If myUplink itself reports an alarm, the number does not matter."""
    await start(hass, entry)
    hass.states.async_set(CODE, "183")
    hass.states.async_set(ALARM, "on")
    await press(hass, entry)
    assert pump.writes == []
    assert value(hass, entry, "last_result") == "alarm"


def test_defrost_signal() -> None:
    """Either source is enough. Without a full reading, nothing is certain."""
    assert defrost_signal(0.0, 183.0, has_code=True) == 1.0
    assert defrost_signal(None, 183.0, has_code=True) == 1.0
    assert defrost_signal(1.0, 0.0, has_code=True) == 1.0
    assert defrost_signal(1.0, None, has_code=True) == 1.0
    assert defrost_signal(0.0, 5.0, has_code=True) == 0.0
    assert defrost_signal(0.0, None, has_code=True) is None
    assert defrost_signal(0.0, None, has_code=False) == 0.0
    assert defrost_signal(None, 0.0, has_code=True) is None


def running(mode: int = 30) -> CompressorTracker:
    """Return a tracker whose compressor has been running for an hour."""
    tracker = CompressorTracker()
    tracker.update_count(at(0), 100, classify=True)
    tracker.update_mode(at(0), mode)
    tracker.update_status(at(0), 60)
    tracker.update_defrost(at(0), 0)
    return tracker


def test_start_counted_just_before_the_defrost() -> None:
    """In one poll, the order of the readings does not change the kind."""
    tracker = running()
    tracker.update_count(at(60), 101, classify=True)
    tracker.update_defrost(at(60) + timedelta(milliseconds=5), 1)
    assert tracker.resolve_running(at(61)) == []
    assert tracker.starts[-1][2] is None
    assert tracker.resolve_running(at(62)) == []
    assert tracker.starts[-1][2] is StartKind.AFTER_DEFROST
    assert tracker.count_defrosts(at(0)) == 1


def test_defrost_that_was_never_reported() -> None:
    """A new start in the middle of a run without a new mode is a defrost."""
    tracker = running()
    tracker.update_count(at(60), 101, classify=True)
    assert tracker.resolve_running(at(62)) == [at(60)]
    assert tracker.starts[-1][2] is StartKind.AFTER_DEFROST
    assert tracker.count_defrosts(at(0)) == 1


@pytest.mark.parametrize("changed", [55, 60, 61])
def test_mode_switch_stays_a_switch(changed: int) -> None:
    """From heating to hot water, before or just after the start."""
    tracker = running()
    if changed <= 60:
        tracker.update_mode(at(changed), 20)
    tracker.update_count(at(60), 101, classify=True)
    if changed > 60:
        tracker.update_mode(at(changed), 20)
    assert tracker.resolve_running(at(62)) == []
    assert tracker.starts[-1][2] is StartKind.MODE_SWITCH
    assert tracker.count_defrosts(at(0)) == 0


def test_no_defrost_while_cooling() -> None:
    """While cooling, the outdoor unit does not freeze."""
    tracker = running(mode=60)
    tracker.update_count(at(60), 101, classify=True)
    assert tracker.resolve_running(at(62)) == []
    assert tracker.starts[-1][2] is StartKind.MODE_SWITCH


def test_missed_defrost_has_no_length() -> None:
    """It counts, but it does not distort the average length."""
    monitor = Monitor()
    monitor.defrost(at(0), True, 8.0)
    monitor.defrost(at(6), False, 8.0)
    monitor.missed_defrost(at(60), 8.0)
    stats = monitor.defrost_stats(at(120))
    assert stats == {"duration_min": 6.0, "longest_min": 6.0, "interval_min": 60}
    assert monitor.long_defrosts(at(120)) == (1, 0)
    assert monitor.mild_defrosts(at(120), UTC, 10.0).total == 2
    # The next one starts normally.
    monitor.defrost(at(130), True, 8.0)
    monitor.defrost(at(134), False, 8.0)
    assert len(monitor.defrosts) == 3
    assert len(Monitor.from_dict(monitor.as_dict()).defrosts) == 3


def test_replay_counts_the_same_defrosts() -> None:
    """Recorded days are evaluated like live readings."""
    monitor = Monitor()
    events = [
        (at(0), CONF_OUTDOOR, 8.0),
        (at(0), CONF_PRIORITY, 30.0),
        (at(0), CONF_COMPRESSOR_STATUS, 60.0),
        (at(0), CONF_DEFROST, 0.0),
        (at(0), CONF_ALARM_COUNT, 0.0),
        (at(0), CONF_NUMBER_OF_STARTS, 100.0),
        (at(60), CONF_ALARM_COUNT, 183.0),
        (at(65), CONF_ALARM_COUNT, 0.0),
        (at(65), CONF_NUMBER_OF_STARTS, 101.0),
        (at(130), CONF_NUMBER_OF_STARTS, 102.0),
    ]
    replay(events, at(0), at(180), monitor=monitor, time_zone=UTC)
    assert [(item.start, item.seconds) for item in monitor.defrosts] == [
        (at(60), 300),
        (at(130), 0),
    ]


async def test_missed_defrost_live(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The kind is decided once and no counter goes down again."""
    await start(hass, entry)
    pump.set("priority", 30)
    pump.set("compressor_status", 60)
    await minutes(hass, freezer, 30)
    pump.set("number_of_starts", 21946)
    await hass.async_block_till_done()
    assert value(hass, entry, "starts_today") == "1"
    assert value(hass, entry, "switch_today") == "0"
    store = entry.runtime_data._store
    with patch.object(store, "async_delay_save") as save:
        await minutes(hass, freezer, 2)
    # Otherwise a restart soon after would lose the defrost.
    assert save.called
    assert value(hass, entry, "switch_today") == "0"
    assert value(hass, entry, "after_defrost_today") == "1"
    assert value(hass, entry, "defrosts_today") == "1"
    assert len(entry.runtime_data._monitor.defrosts) == 1


async def test_recorded_code_183(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    now: datetime,
    freezer: FrozenDateTimeFactory,
    entry: MockConfigEntry,
) -> None:
    """The first setup finds the defrosts in the recorded alarm numbers."""
    begin = now - timedelta(days=1)
    freezer.move_to(begin)
    pump = HeatPump(hass)
    hass.states.async_set(CODE, "0")
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "alarm_count": CODE}
    )
    for minute, key, reading in (
        (10, "priority", 30),
        (10, "number_of_starts", 21946),
        (11, "compressor_status", 60),
        (60, None, 183),
        (65, None, 0),
        (65, "number_of_starts", 21947),
    ):
        freezer.move_to(begin + timedelta(minutes=minute))
        if key is None:
            hass.states.async_set(CODE, str(reading))
        else:
            pump.set(key, reading)
        await hass.async_block_till_done()
    await async_wait_recording_done(hass)
    freezer.move_to(now)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    tracker = entry.runtime_data._tracker
    assert tracker.count_defrosts(begin) == 1
    assert tracker.count_starts(begin, StartKind.AFTER_DEFROST) == 1
    assert len(entry.runtime_data._monitor.defrosts) == 1


async def test_short_outage_keeps_the_light(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Nothing is written at once, but the light turns red only after 10 minutes."""
    await start(hass, entry)
    pump.set("connectivity", "off")
    await press(hass, entry)
    assert pump.writes == []
    assert value(hass, entry, "last_result") == "offline"
    assert value(hass, entry, "status") == "offline"
    assert value(hass, entry, "summary") == "good"
    assert "kurz weg" in entry.runtime_data.data.summary_text
    # Back again, but one reading is still missing for a moment.
    pump.set("priority", "unavailable")
    pump.set("connectivity", "on")
    await minutes(hass, freezer, 2)
    assert value(hass, entry, "status") == "missing_data"
    assert value(hass, entry, "summary") == "good"
    pump.set("priority", 10)
    await minutes(hass, freezer, 1)
    assert "kurz weg" not in entry.runtime_data.data.summary_text

    pump.set("connectivity", "off")
    await minutes(hass, freezer, 9)
    assert value(hass, entry, "summary") == "good"
    await minutes(hass, freezer, 3)
    assert value(hass, entry, "summary") == "problem"


async def test_age_of_the_readings_is_calm(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The age moves in steps of 5 minutes, not back and forth every minute."""
    await setup(hass, entry)
    ages = set()
    for _ in range(6):
        freezer.tick(50)
        entry.runtime_data.async_refresh_data()
        ages.add(value(hass, entry, "data_age"))
        freezer.tick(10)
        pump.poll()
    assert ages == {"0"}
    freezer.tick(timedelta(minutes=13))
    entry.runtime_data.async_refresh_data()
    await hass.async_block_till_done()
    assert value(hass, entry, "data_age") == "10"


async def test_outage_does_not_split_a_defrost(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The sensors come back one after the other. It is still one defrost."""
    await start(hass, entry)
    hass.states.async_set(CODE, "183")
    await minutes(hass, freezer, 2)
    pump.set("defrost", "unavailable")
    hass.states.async_set(CODE, "unavailable")
    await minutes(hass, freezer, 1)
    pump.set("defrost", 0)
    await hass.async_block_till_done()
    await press(hass, entry)
    assert pump.writes == []
    hass.states.async_set(CODE, "183")
    await minutes(hass, freezer, 1)
    assert value(hass, entry, "defrosts_today") == "1"
    assert len(entry.runtime_data._monitor.defrosts) == 1


@pytest.mark.parametrize("silent", [False, True])
async def test_start_after_an_outage_is_no_defrost(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    silent: bool,
) -> None:
    """Nobody knows what happened while no readings came."""
    await start(hass, entry)
    pump.set("priority", 30)
    pump.set("compressor_status", 60)
    await minutes(hass, freezer, 30)
    if silent:
        # myUplink still says "connected", but delivers nothing.
        with patch.object(pump, "poll"):
            for _ in range(8):
                freezer.tick(60)
                entry.runtime_data._async_tick(dt_util.utcnow())
    else:
        pump.set("connectivity", "off")
        await minutes(hass, freezer, 3)
        pump.set("connectivity", "on")
    pump.set("number_of_starts", 21946)
    await minutes(hass, freezer, 3)
    assert value(hass, entry, "starts_today") == "1"
    assert value(hass, entry, "defrosts_today") == "0"


def test_several_starts_at_once_are_no_defrost() -> None:
    """A bigger step of the counter means that readings were missing."""
    tracker = running()
    tracker.update_count(at(60), 103, classify=True)
    assert tracker.resolve_running(at(62)) == []
    assert tracker.count_defrosts(at(0)) == 0


def test_second_start_belongs_to_the_same_defrost() -> None:
    """Two starts within a few minutes are one defrost, not two."""
    tracker = running()
    for minute, count in ((60, 101), (65, 102)):
        tracker.update_count(at(minute), count, classify=True)
        tracker.resolve_running(at(minute + 2))
    assert tracker.count_defrosts(at(0)) == 1
    assert tracker.count_starts(at(0), StartKind.AFTER_DEFROST) == 2


def test_mode_change_just_before_the_first_reading() -> None:
    """After a reload, a recent change of the mode still counts."""
    tracker = CompressorTracker()
    tracker.update_count(at(0), 100, classify=True)
    tracker.update_status(at(0), 60)
    # The coordinator passes the time of the last change.
    tracker.update_mode(at(28), 30)
    tracker.update_count(at(31), 101, classify=True)
    assert tracker.resolve_running(at(33)) == []
    assert tracker.starts[-1][2] is StartKind.MODE_SWITCH


async def test_recorded_outage_is_no_defrost(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    now: datetime,
    freezer: FrozenDateTimeFactory,
    entry: MockConfigEntry,
) -> None:
    """The first setup does not find defrosts in a recorded outage."""
    begin = now - timedelta(days=1)
    freezer.move_to(begin)
    pump = HeatPump(hass)
    for minute, key, reading in (
        (10, "priority", 30),
        (11, "compressor_status", 60),
        (60, "number_of_starts", "unavailable"),
        (120, "number_of_starts", 21946),
    ):
        freezer.move_to(begin + timedelta(minutes=minute))
        pump.set(key, reading)
        await hass.async_block_till_done()
    await async_wait_recording_done(hass)
    freezer.move_to(now)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data._tracker.count_defrosts(begin) == 0
    assert entry.runtime_data._monitor.defrosts == []
