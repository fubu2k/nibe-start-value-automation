"""Broken readings, damaged storage and bad timing never lead to a wrong write."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta
import json
from pathlib import Path
from time import process_time
from typing import Any
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_time_changed,
    async_mock_service,
)
from pytest_homeassistant.typing import ClientSessionGenerator

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, State, SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.json import json_bytes
from homeassistant.helpers.storage import Store
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.nibe_gm import (
    coordinator as coordinator_module,
    coordinator_base,
    coordinator_write,
)
from custom_components.nibe_gm.const import (
    BUCKETS_MAX,
    DEFAULT_OPTIONS,
    DOMAIN,
    EVENTS_MAX,
    SAMPLES_MAX,
)
from custom_components.nibe_gm.cooling import dew_point
from custom_components.nibe_gm.coordinator import NibeGmCoordinator
from custom_components.nibe_gm.coordinator_base import LOCK_TIMER, _replay_starts
from custom_components.nibe_gm.history import CompressorTracker, StepHistory
from custom_components.nibe_gm.logic import (
    CheckResult,
    Settings,
    evaluate,
    stage_errors,
)
from custom_components.nibe_gm.monitor import Monitor, _restore_change
from custom_components.nibe_gm.zones import ZoneEvaluation

from .conftest import START, HeatPump
from .test_control import entity_id, press, run_until_waiting, setup, switch, value

ROOM = "sensor.room"
HUMIDITY = "sensor.humidity"
DEW_ROOM = "sensor.dew_room"
SURPLUS = "sensor.surplus"
LOCKED = {"last_attempt": "2026-12-16T09:00:00+00:00", "last_result": "changed"}


def with_options(hass: HomeAssistant, entry: MockConfigEntry, **options: Any) -> None:
    """Change options before the setup."""
    hass.config_entries.async_update_entry(entry, options={**entry.options, **options})


async def minutes(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    count: int = 1,
) -> None:
    """Let minutes pass, each with a poll of myUplink."""
    for _ in range(count):
        freezer.tick(60)
        pump.poll()
        entry.runtime_data._async_tick(dt_util.utcnow())
        await hass.async_block_till_done()


async def restart(hass: HomeAssistant, entry: MockConfigEntry) -> NibeGmCoordinator:
    """Unload and set up again, as a restart does."""
    assert await hass.config_entries.async_unload(entry.entry_id)
    return await setup(hass, entry)


def evaluated(coordinator: NibeGmCoordinator) -> CheckResult:
    """Return the decision with a known outdoor mean. A jump of the clock loses it."""
    snapshot = coordinator._snapshot(dt_util.utcnow())
    return evaluate(
        replace(snapshot, mean=0.5, stale=False), coordinator.settings
    ).result


# --- Broken readings ---------------------------------------------------------


@pytest.mark.parametrize("key", ["outdoor_raw", "start_value"])
@pytest.mark.parametrize("bad", ["1e20", "-3.4e38", "1e308"])
async def test_lock_survives_a_broken_reading(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    hass_storage: dict[str, Any],
    key: str,
    bad: str,
) -> None:
    """One absurd reading must not keep the lock and the switch from being saved."""
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await minutes(hass, pump, entry, freezer, 2)
    good = hass.states.get(
        {"outdoor_raw": "sensor.wp_outdoor", "start_value": START}[key]
    )
    assert good is not None
    pump.set(key, bad)
    await minutes(hass, pump, entry, freezer)
    pump.set(key, good.state)
    freezer.tick(timedelta(hours=7))
    pump.poll()
    await press(hass, entry)
    assert pump.writes == [-220]
    pump.set("start_value", -300.0)

    coordinator = await restart(hass, entry)
    assert coordinator.enabled
    await press(hass, entry)
    assert value(hass, entry, "last_result") == "locked"
    assert pump.writes == [-220]

    await switch(hass, entry, "turn_off")
    coordinator = await restart(hass, entry)
    assert not coordinator.enabled


@pytest.mark.parametrize(
    "key", ["outdoor_raw", "supply_actual", "return_line", "flow", "degree_minutes"]
)
async def test_restart_after_a_huge_reading(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    hass_storage: dict[str, Any],
    key: str,
) -> None:
    """A sum must not become infinite, or the next start would fail."""
    with_options(hass, entry, room=ROOM)
    hass.states.async_set(ROOM, "1e308")
    pump.set("priority", 30)
    pump.set("frequency", 50)
    await setup(hass, entry)
    pump.set(key, "1e308")
    await minutes(hass, pump, entry, freezer, 20)
    days = list(entry.runtime_data._monitor.days)
    coordinator = await restart(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert list(coordinator._monitor.days) == days


async def test_states_stay_readable(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    hass_client: ClientSessionGenerator,
) -> None:
    """A broken reading must not break the list of all states."""
    assert await async_setup_component(hass, "api", {})
    await setup(hass, entry)
    client = await hass_client()
    await minutes(hass, pump, entry, freezer, 2)
    pump.set("degree_minutes", "-1e20")
    pump.set("outdoor_raw", "-1e20")
    await minutes(hass, pump, entry, freezer)
    pump.set("degree_minutes", "-50")
    pump.set("outdoor_raw", "0.0")
    await minutes(hass, pump, entry, freezer)
    assert (await client.get("/api/states")).status == 200


@pytest.mark.parametrize("bad", ["1e308", "-1e308"])
async def test_entities_go_on_after_a_broken_outdoor_reading(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    bad: str,
) -> None:
    """The mean leaves broken readings out instead of failing for hours."""
    await setup(hass, entry)
    pump.set("outdoor_raw", bad)
    freezer.tick(60)
    entry.runtime_data.async_refresh_data()
    assert value(hass, entry, "outdoor_mean") == "0.0"


@pytest.mark.parametrize(
    ("humidity", "unit"), [("1e-323", "°C"), ("50", ["°C"]), ("50", {"a": 1})]
)
async def test_broken_dew_point_sensor_does_not_stop_the_write(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    humidity: str,
    unit: Any,
) -> None:
    """The dew point is only shown. It must never stop the control."""
    hass.states.async_set(HUMIDITY, humidity)
    hass.states.async_set(DEW_ROOM, "22", {"unit_of_measurement": unit})
    with_options(hass, entry, cooling="on", humidity=HUMIDITY, dew_room=DEW_ROOM)
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await press(hass, entry)
    assert pump.writes == [-220]


def test_dew_point_limits() -> None:
    """Only a humidity that exists in a room counts."""
    assert dew_point(22.0, 0.5) is None
    assert dew_point(22.0, 50.0) == pytest.approx(11.1, abs=0.1)


@pytest.mark.parametrize(
    ("surplus", "unit", "expected"),
    [("1e308", "W", None), ("2000", "W", 2.0), ("5", ["W"], None)],
)
async def test_broken_surplus(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    surplus: str,
    unit: Any,
    expected: float | None,
) -> None:
    """A huge solar surplus would delete the learned cooling times."""
    hass.states.async_set(SURPLUS, surplus, {"unit_of_measurement": unit})
    with_options(hass, entry, cooling="on", pv_surplus=SURPLUS)
    coordinator = await setup(hass, entry)
    assert coordinator._surplus() == expected


@pytest.mark.parametrize(
    ("reading", "unit", "expected"),
    [("1500", "W", 1.5), ("1e308", "W", None), ("1e20", "kWh", None), ("7", "kWh", 7)],
)
async def test_energy_limits_apply_after_the_conversion(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    reading: str,
    unit: str,
    expected: float | None,
) -> None:
    """Units differ by factors of a billion, so the converted value counts."""
    hass.states.async_set("sensor.energy", reading, {"unit_of_measurement": unit})
    with_options(hass, entry, energy="sensor.energy")
    coordinator = await setup(hass, entry)
    assert coordinator.value("energy") == expected


@pytest.mark.parametrize(
    ("reading", "unit", "expected"),
    [("5", None, 5), ("5", ["kWh"], None), ("1e20", "kWh", None), ("5", "m", None)],
)
async def test_cold_meter(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    reading: str,
    unit: Any,
    expected: float | None,
) -> None:
    """The counter of the cooling energy is checked like the others."""
    attributes = {} if unit is None else {"unit_of_measurement": unit}
    hass.states.async_set("sensor.cold", reading, attributes)
    with_options(hass, entry, cooling="on", cooling_energy="sensor.cold")
    coordinator = await setup(hass, entry)
    assert coordinator._cold_meter() == expected


# --- Settings ----------------------------------------------------------------


@pytest.mark.parametrize(
    "key", ["hysteresis", "t_high", "t_low", "room_target", "reference_room_target"]
)
async def test_slider_refuses_nan(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry, key: str
) -> None:
    """A NaN value passes the limits of Home Assistant, but not ours."""
    coordinator = await setup(hass, entry)
    before = dict(entry.options)
    with pytest.raises(ServiceValidationError) as error:
        coordinator.async_change_setting(key, float("nan"))
    assert error.value.translation_key == "not_a_number"
    assert entry.options == before


def test_nan_that_was_saved_before() -> None:
    """Version 1.17.0 saved "not a number" as an empty value."""
    for broken in (None, float("nan"), float("inf")):
        settings = Settings.from_options({**DEFAULT_OPTIONS, "hysteresis": broken})
        assert settings.hysteresis == DEFAULT_OPTIONS["hysteresis"]
    assert stage_errors({**DEFAULT_OPTIONS, "t_low": float("nan")}) == {
        "base": "not_a_number"
    }


def test_defaults_that_do_not_fit() -> None:
    """A single default must not turn the order of the thresholds around."""
    options = {**DEFAULT_OPTIONS, "t_high": None, "t_low": 6.0, "stage_warm": -400}
    settings = Settings.from_options(options)
    assert settings.thresholds == (5.0, 2.0)
    assert settings.stages[0] == -400
    fitting = Settings.from_options({**options, "t_low": 1.0})
    assert fitting.thresholds == (5.0, 1.0)
    # Without a broken value, nothing is replaced behind the back of the user.
    options = {**DEFAULT_OPTIONS, "t_high": 5.0, "t_low": 6.0}
    assert stage_errors(options) == {"base": "thresholds_too_close"}


async def test_slider_repairs_a_broken_neighbour(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """After a broken value, the sliders work again and save real numbers."""
    with_options(hass, entry, t_high=None, t_low=6.0)
    coordinator = await setup(hass, entry)
    coordinator.async_change_setting("t_low", 1.0)
    assert entry.options["t_high"] == 5.0
    assert entry.options["t_low"] == 1.0
    assert coordinator.settings.thresholds == (5.0, 1.0)


# --- Sensors for the alarm and the utility lock --------------------------------


@pytest.mark.parametrize("state", ["unavailable", "unknown", None])
@pytest.mark.parametrize(
    ("key", "source", "good"),
    [
        ("alarm", "binary_sensor.alarm", "off"),
        ("block", "binary_sensor.block", "off"),
        ("alarm_count", "sensor.alarm_count", "0"),
    ],
)
async def test_silent_protection_blocks_the_write(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    key: str,
    source: str,
    good: str,
    state: str | None,
) -> None:
    """A sensor that says nothing is no "all clear"."""
    if state is not None:
        hass.states.async_set(source, state)
    with_options(hass, entry, **{key: source})
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await press(hass, entry)
    assert pump.writes == []
    assert value(hass, entry, "last_result") == "missing_data"
    assert value(hass, entry, "target") == "-220"

    hass.states.async_set(source, good)
    await press(hass, entry)
    assert pump.writes == [-220]


# --- Load --------------------------------------------------------------------


@pytest.mark.cooldown
async def test_many_readings_are_calculated_once(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The first reading counts at once, the others together a second later."""
    coordinator = await setup(hass, entry)
    with patch.object(
        coordinator, "_calculate", wraps=coordinator._calculate
    ) as calculate:
        for number in range(200):
            pump.set("degree_minutes", -number)
            await hass.async_block_till_done()
        assert calculate.call_count <= 2
        assert coordinator.data.degree_minutes != -199
        freezer.tick(2)
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert coordinator.data.degree_minutes == -199
        assert calculate.call_count <= 4
    assert await hass.config_entries.async_unload(entry.entry_id)


def test_history_merges_very_fast_readings() -> None:
    """The memory stays limited, and the last reading counts."""
    keep = timedelta(hours=1)
    history = StepHistory(keep)
    start = dt_util.utcnow()
    step = keep / SAMPLES_MAX / 10
    for number in range(1000):
        history.add(start + number * step, float(number))
    assert len(history._samples) <= 101
    assert history.values(start, start + keep)[-1] == 999.0


def test_starts_and_defrosts_have_a_limit() -> None:
    """A source that changes all the time cannot fill the memory or the storage."""
    tracker, monitor = CompressorTracker(), Monitor()
    now = dt_util.utcnow()
    tracker.update_count(now, 100, classify=True)
    tracker.update_defrost(now, 0)
    with (
        patch("custom_components.nibe_gm.history.EVENTS_MAX", 50),
        patch("custom_components.nibe_gm.monitor.EVENTS_MAX", 50),
    ):
        for number in range(1, 400):
            now += timedelta(seconds=1)
            tracker.update_count(now, 100 + number % 2, classify=False, standstill=True)
            tracker.update_defrost(now, number % 2)
            monitor.defrost(now, number % 2 == 1, 5.0)
            monitor.missed_defrost(now, 5.0)
        stored = tracker.as_dict()
        kept = monitor.as_dict()
    for key in ("starts", "defrosts", "unseen"):
        assert len(stored[key]) == 50
    assert len(kept["defrosts"]) == 50
    # The newest ones are kept.
    assert tracker.defrosts[-1] == now
    # Data of an older version can still hold more.
    with (
        patch("custom_components.nibe_gm.history.EVENTS_MAX", 20),
        patch("custom_components.nibe_gm.monitor.EVENTS_MAX", 20),
    ):
        restored = CompressorTracker.from_dict(json.loads(json.dumps(stored)))
        assert len(Monitor.from_dict(kept).defrosts) == 20
    assert restored.starts == tracker.starts[-20:]
    assert len(restored.defrosts) == len(restored.unseen) == 20


def test_history_keeps_every_minute() -> None:
    """Readings of myUplink are never merged, not even in the longest window."""
    history = StepHistory(timedelta(days=15))
    start = dt_util.utcnow()
    for number in range(100):
        history.add(start + timedelta(seconds=45 * number), float(number))
    assert len(history._samples) == 100


def test_number_of_start_values_is_limited() -> None:
    """Readings that jump around must not fill the storage."""
    zones = ZoneEvaluation()
    now = dt_util.utcnow()
    readings: dict[str, float | None] = {
        "outdoor_raw": 0.0,
        "nibe_avg": 0.0,
        "heating_stop": 11.0,
        "priority": 30.0,
        "frequency": 0.0,
    }
    for number in range(BUCKETS_MAX + 50):
        readings["start_value"] = float(-number)
        zones.tick(now + timedelta(minutes=number), readings)
    assert len(zones.buckets) == BUCKETS_MAX


# --- Damaged storage ---------------------------------------------------------


@pytest.fixture
async def stored(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    hass_storage: dict[str, Any],
) -> dict[str, Any]:
    """Return stored data with every kind of entry, for a test to damage."""
    pump.set("priority", 30)
    pump.set("frequency", 50)
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await minutes(hass, pump, entry, freezer, 3)
    assert await hass.config_entries.async_unload(entry.entry_id)
    data = hass_storage[DOMAIN]["data"]
    data.update(LOCKED)
    data["monitor"]["cop"] = [["2026-12", 0, "heating", 4.0, 1.0]]
    data["monitor"]["defrosts"] = [["2026-12-16T01:00:00+00:00", 300.0, 1.0]]
    data["monitor"]["changes"] = [
        {
            "time": "2026-12-16T09:00:00+00:00",
            "from": -300,
            "to": -220,
            "outdoor": 0.0,
            "forecast": False,
            "result": "changed",
        }
    ]
    data["tracker"]["starts"] = [["2026-12-16T01:00:00+00:00", 1, "cold"]]
    return data


async def test_valid_storage_stays_complete(
    hass: HomeAssistant, entry: MockConfigEntry, stored: dict[str, Any]
) -> None:
    """The checks must not drop anything that is fine."""
    before = deepcopy(stored)
    coordinator = await setup(hass, entry)
    after = json.loads(json_bytes(coordinator._stored_data()))
    for key in ("enabled", "errors", "writes", "last_attempt", "zones"):
        assert after[key] == before[key]
    for key in ("days", "cop", "defrosts", "changes"):
        assert after["monitor"][key] == before["monitor"][key]
    assert after["tracker"]["starts"] == before["tracker"]["starts"]


@pytest.mark.parametrize(
    ("key", "damaged"),
    [
        ("last_attempt", "yesterday"),
        ("last_attempt", 5),
        ("last_attempt", "2026-12-16T09:00:00"),
        ("enabled", "false"),
        ("errors", "1"),
        ("errors", None),
        ("writes", None),
        ("pause", "forever"),
        ("pause", ["1_day"]),
        ("paused_until", "soon"),
    ],
)
async def test_damaged_control_data_turns_the_automation_off(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    stored: dict[str, Any],
    key: str,
    damaged: Any,
) -> None:
    """Unreadable data may prevent a write, but never cause one."""
    stored[key] = damaged
    coordinator = await setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert not coordinator.enabled
    await switch(hass, entry, "turn_on")
    await press(hass, entry)
    assert pump.writes == []
    assert value(hass, entry, "last_result") == "locked"


async def test_missing_control_data(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    hass_storage: dict[str, Any],
) -> None:
    """An empty store is no reason to write."""
    hass_storage[DOMAIN] = {"version": 1, "data": ["nothing"]}
    coordinator = await setup(hass, entry)
    assert not coordinator.enabled
    await switch(hass, entry, "turn_on")
    await press(hass, entry)
    assert pump.writes == []


@pytest.mark.parametrize(
    ("path", "damaged"),
    [
        (("tracker",), None),
        (("tracker", "since"), "2026-12-16T09:00:00"),
        (("tracker", "last_count"), "many"),
        (("tracker", "starts"), [["never", 1, "cold"], ["x"]]),
        (("tracker", "defrost_active"), "yes"),
        (("zones",), []),
        (("zones", "sources"), 5),
        (("zones", "buckets"), [{"key": [-300, 0], "seconds": None}, {"key": 1}, 7]),
        (("zones", "buckets"), [[10**30, 0, 1.0], [-300, 10**30, 1.0], [-300, "a"]]),
        (("zones", "buckets"), [{"key": [-300, 0], "gm_min": -(10**20)}]),
        (("monitor",), []),
        (("monitor", "days"), {"2026-12-15": {"values": {"room": None}}, "x": 1}),
        (("monitor", "cop"), [["2026-12", 0, 5, 1.0, 1.0], ["never", 0, "a", 1, 1]]),
        (("monitor", "defrosts"), [["2026-12-16T09:00:00", 1.0, 1.0], None]),
        (("monitor", "changes"), [{"time": "x"}, "text"]),
        (("monitor", "legionella"), "never"),
        (("monitor", "charging_source"), 5),
        (("last_check",), "never"),
        (("last_result",), "perfect"),
        (("last_result",), ["changed"]),
    ],
)
async def test_damaged_evaluation_is_left_out(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    stored: dict[str, Any],
    path: tuple[str, ...],
    damaged: Any,
) -> None:
    """The integration starts, keeps the lock and goes on saving."""
    target = stored
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = damaged
    coordinator = await setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert coordinator.enabled
    json_bytes(coordinator._stored_data())
    await press(hass, entry)
    assert value(hass, entry, "last_result") == "locked"
    assert pump.writes == []


# --- Saving and timing --------------------------------------------------------


@pytest.mark.parametrize("lost", ["ignored", "unreadable"])
async def test_no_write_if_the_lock_cannot_be_saved(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    hass_storage: dict[str, Any],
    lost: str,
) -> None:
    """Home Assistant only logs a full disk. Then nothing may be written."""
    calls = async_mock_service(hass, "notify", "phone")
    with_options(
        hass,
        entry,
        notify_actions=[
            {"action": "notify.phone", "data": {"message": "{{ message }}"}}
        ],
    )
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    if lost == "ignored":
        broken = patch.object(Store, "_async_write_data")
    else:
        broken = patch.object(Store, "async_load", side_effect=OSError)
    with broken:
        await press(hass, entry)
    assert pump.writes == []
    assert value(hass, entry, "last_result") == "not_saved"
    assert value(hass, entry, "writes") == "18"
    assert coordinator.last_attempt is None
    assert coordinator._monitor.changes == []
    assert "Sperrzeit nicht speichern" in calls[0].data["message"]
    assert "Sperrzeit nicht speichern" in coordinator.data.summary_text
    # Later, the alarm and a turned off automation are more important.
    await switch(hass, entry, "turn_off")
    assert "Sperrzeit nicht speichern" not in coordinator.data.summary_text
    await switch(hass, entry, "turn_on")

    await press(hass, entry)
    assert pump.writes == [-220]


@pytest.mark.parametrize(
    ("service", "data", "result"),
    [("switch", {}, "disabled"), ("select", {"option": "1_day"}, "paused")],
)
async def test_turned_off_while_the_lock_is_saved(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    service: str,
    data: dict[str, Any],
    result: str,
) -> None:
    """The last moment to stop is right before the command."""
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    original = coordinator._async_lock_saved

    async def interrupted() -> bool:
        """Turn off or pause while the lock is being saved."""
        saved = await original()
        if service == "switch":
            await coordinator.async_set_enabled(enabled=False)
        else:
            await coordinator.async_set_pause(data["option"])
        return saved

    with patch.object(coordinator, "_async_lock_saved", interrupted):
        await press(hass, entry)
    assert pump.writes == []
    assert value(hass, entry, "last_result") == result
    assert value(hass, entry, "writes") == "18"
    assert coordinator.last_attempt is None


async def test_endless_notification_does_not_block_the_checks(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The check is over as soon as the heat pump has confirmed."""
    started = asyncio.Event()

    async def endless(_call: ServiceCall) -> None:
        """Never finish."""
        started.set()
        await asyncio.Event().wait()

    hass.services.async_register("notify", "phone", endless)
    with_options(hass, entry, notify_actions=[{"action": "notify.phone"}])
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    assert coordinator.async_start_check()
    await started.wait()
    await coordinator._check_task
    assert pump.writes == [-220]
    assert coordinator.async_start_check()
    await coordinator._check_task
    assert await hass.config_entries.async_unload(entry.entry_id)


async def after_timeout(
    coordinator: NibeGmCoordinator, freezer: FrozenDateTimeFactory
) -> None:
    """Let the time for the confirmation run out."""
    await run_until_waiting(coordinator)
    freezer.tick(timedelta(minutes=5, seconds=1))
    await coordinator._check_task


async def test_restarts_while_waiting_count_as_errors(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The automation turns itself off, also if a restart always comes first."""
    pump.confirms = False
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    for errors in (1, 2):
        coordinator = entry.runtime_data
        assert coordinator.async_start_check()
        await run_until_waiting(coordinator)
        # Several restarts in a row still count as one error.
        await restart(hass, entry)
        coordinator = await restart(hass, entry)
        assert value(hass, entry, "last_result") == "waiting"
        assert coordinator.errors == errors - 1
        assert not coordinator.async_start_check()
        await after_timeout(coordinator, freezer)
        assert coordinator.errors == errors
        assert coordinator._monitor.changes[-1]["result"] == "not_confirmed"
        freezer.tick(timedelta(hours=12))
        pump.poll()
    assert not coordinator.enabled
    assert value(hass, entry, "last_result") == "self_disabled"
    assert ir.async_get(hass).async_get_issue(DOMAIN, "self_disabled")
    assert pump.writes == [-220, -220]


@pytest.mark.parametrize("first", ["unavailable", "-300.0", "-220.0"])
async def test_confirmed_after_the_restart(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry, first: str
) -> None:
    """After a start, myUplink may need a moment to report the new value."""
    pump.confirms = False
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    assert coordinator.async_start_check()
    await run_until_waiting(coordinator)
    assert await hass.config_entries.async_unload(entry.entry_id)
    pump.set("start_value", first)
    coordinator = await setup(hass, entry)
    pump.set("start_value", -220.0)
    await coordinator._check_task
    assert coordinator.errors == 0
    assert value(hass, entry, "last_result") == "changed"
    assert coordinator._monitor.changes[-1]["result"] == "changed"
    assert coordinator.last_attempt is not None
    assert coordinator.enabled


@pytest.mark.parametrize("older", [True, False])
async def test_interrupted_write_without_its_log_entry(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    stored: dict[str, Any],
    older: bool,
) -> None:
    """An older entry with the same target must not count as a confirmation."""
    pump.set("start_value", -220.0)
    stored.update(
        last_result="waiting", errors=1, last_attempt="2026-12-16T09:20:00+00:00"
    )
    if not older:
        stored["monitor"]["changes"] = []
    coordinator = await setup(hass, entry)
    await after_timeout(coordinator, freezer)
    assert not coordinator.enabled
    issue = ir.async_get(hass).async_get_issue(DOMAIN, "self_disabled")
    assert issue is not None
    assert issue.translation_placeholders is not None
    assert issue.translation_placeholders["target"] == "?"
    assert [item["result"] for item in coordinator._monitor.changes] == (
        ["changed"] if older else []
    )


@pytest.mark.cooldown
async def test_start_after_cooling_is_a_cold_start(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The kind of a start must not wait for the next recalculation."""
    with_options(hass, entry, cooling="on")
    pump.set("priority", 60)
    pump.set("frequency", 40)
    pump.set("compressor_status", 60)
    coordinator = await setup(hass, entry)
    await minutes(hass, pump, entry, freezer, 2)
    assert coordinator._runs.running
    # One poll: the first value uses up the immediate recalculation.
    pump.set("degree_minutes", "-51")
    pump.set("priority", 20)
    pump.set("frequency", 0)
    pump.set("compressor_status", 20)
    pump.set("number_of_starts", 21946)
    await hass.async_block_till_done()
    assert not coordinator._runs.running
    assert coordinator._tracker.starts[-1][2] != "cooling"
    assert await hass.config_entries.async_unload(entry.entry_id)


def test_state_without_a_number() -> None:
    """A text is no reading."""
    assert NibeGmCoordinator._plausible("flow", State("sensor.a", "text")) is None


@pytest.mark.parametrize("again", ["restart", "reload", None])
@pytest.mark.parametrize("jump", [timedelta(days=-30), timedelta(), timedelta(days=2)])
async def test_lock_does_not_follow_a_wrong_clock(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
    hass_storage: dict[str, Any],
    jump: timedelta,
    again: str | None,
) -> None:
    """Only the time in which Home Assistant ran counts, whatever the clock says."""
    timer = 1000.0
    for module in (coordinator_module, coordinator_base, coordinator_write):
        monkeypatch.setattr(module, "monotonic", lambda: timer)
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await press(hass, entry)
    assert pump.writes == [-220]
    written = hass_storage[DOMAIN]["data"]["last_attempt"]
    pump.set("start_value", -300.0)
    right = dt_util.utcnow()
    lock = coordinator.settings.lock

    # One hour passes, then the clock jumps while Home Assistant runs or is off.
    timer += 3600
    if again == "restart":
        assert await hass.config_entries.async_unload(entry.entry_id)
        # A new start of the computer: the timer begins again.
        hass.data.pop(LOCK_TIMER)
        timer = 5.0
    freezer.move_to(right + jump)
    pump.poll()
    if again == "restart":
        coordinator = await setup(hass, entry)
    elif again == "reload":
        coordinator = await restart(hass, entry)
    assert evaluated(coordinator) is CheckResult.LOCKED
    # Whatever is saved now, the time of the write stays.
    await coordinator.async_set_enabled(True)
    assert hass_storage[DOMAIN]["data"]["last_attempt"] == written

    timer += lock.total_seconds() - 3600
    assert evaluated(coordinator) is CheckResult.LOCKED
    timer += 60
    assert evaluated(coordinator) is not CheckResult.LOCKED
    # A clock that reaches the stored time later does not lock again.
    freezer.move_to(right + timedelta(minutes=5))
    assert evaluated(coordinator) is not CheckResult.LOCKED


@pytest.mark.parametrize("passed", ["damaged", -1e6, 1e99, None])
async def test_unusable_timer_of_the_lock(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    hass_storage: dict[str, Any],
    passed: Any,
) -> None:
    """A damaged timer starts again. Older data has none, then the clock counts."""
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await press(hass, entry)
    pump.set("start_value", -300.0)
    assert await hass.config_entries.async_unload(entry.entry_id)
    hass.data.pop(LOCK_TIMER)
    hass_storage[DOMAIN]["data"]["lock_passed"] = passed
    freezer.tick(timedelta(hours=11))
    coordinator = await setup(hass, entry)
    assert evaluated(coordinator) is CheckResult.LOCKED
    freezer.tick(timedelta(hours=2))
    locked = evaluated(coordinator) is CheckResult.LOCKED
    assert locked is (passed is not None)
    freezer.tick(timedelta(hours=11))
    assert evaluated(coordinator) is not CheckResult.LOCKED


async def test_removal_keeps_the_lock_and_the_counter(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    hass_storage: dict[str, Any],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A new setup must not write again too early. Everything else is gone."""
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await press(hass, entry)
    assert pump.writes == [-220]
    freezer.tick(timedelta(hours=1))
    # Somebody changes it back right before. That is a write as well.
    pump.set("start_value", -300.0)
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    kept = hass_storage[DOMAIN]["data"]
    assert set(kept) == {
        "enabled",
        "errors",
        "writes",
        "last_attempt",
        "lock_passed",
        "recent_writes",
        "last_check",
        "last_result",
        "pause",
    }
    # Home Assistant was restarted before the new setup.
    hass.data.pop(LOCK_TIMER)

    again = MockConfigEntry(
        domain=DOMAIN, data={**entry.data, "initial_writes": 0}, options=entry.options
    )
    again.add_to_hass(hass)
    pump.poll()
    coordinator = await setup(hass, again)
    assert not coordinator.enabled
    assert coordinator.writes == 20
    assert evaluated(coordinator) is CheckResult.LOCKED
    assert "damaged" not in caplog.text
    freezer.tick(timedelta(hours=11, minutes=2))
    assert evaluated(coordinator) is not CheckResult.LOCKED


async def test_removal_with_unreadable_data(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    hass_storage: dict[str, Any],
) -> None:
    """If the file cannot be read, it stays. Nobody knows what is in it."""
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await press(hass, entry)
    with patch.object(Store, "async_load", side_effect=HomeAssistantError("broken")):
        await hass.config_entries.async_remove(entry.entry_id)
        await hass.async_block_till_done()
    assert hass_storage[DOMAIN]["data"]["last_attempt"] is not None


async def test_removal_with_damaged_data(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    hass_storage: dict[str, Any],
) -> None:
    """Damaged data locks after a new setup instead of forgetting the last write."""
    await setup(hass, entry)
    original = NibeGmCoordinator.async_close

    async def close(coordinator: NibeGmCoordinator) -> None:
        await original(coordinator)
        hass_storage[DOMAIN]["data"].pop("last_attempt")

    with patch.object(NibeGmCoordinator, "async_close", close):
        await hass.config_entries.async_remove(entry.entry_id)
        await hass.async_block_till_done()
    again = MockConfigEntry(domain=DOMAIN, data=entry.data, options=entry.options)
    again.add_to_hass(hass)
    pump.set("start_value", -300.0)
    coordinator = await setup(hass, again)
    assert not coordinator.enabled
    assert evaluated(coordinator) is CheckResult.LOCKED


async def test_no_late_save_after_closing(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    hass_storage: dict[str, Any],
) -> None:
    """A reading during the last save must not bring the old data back."""
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await press(hass, entry)
    original = coordinator._store.async_save

    async def save(data: dict[str, Any]) -> None:
        await original(data)
        freezer.tick(timedelta(minutes=20))
        coordinator._async_tick(dt_util.utcnow())

    with patch.object(coordinator._store, "async_save", save):
        await hass.config_entries.async_remove(entry.entry_id)
    freezer.tick(timedelta(minutes=2))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass_storage[DOMAIN]["data"]["enabled"] is False
    assert "zones" not in hass_storage[DOMAIN]["data"]


async def test_damaged_lock_with_a_wrong_clock(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
    hass_storage: dict[str, Any],
) -> None:
    """A lock that starts again does not end when the clock is corrected."""
    for module in (coordinator_module, coordinator_base, coordinator_write):
        monkeypatch.setattr(module, "monotonic", lambda: 1000.0)
    await setup(hass, entry)
    assert await hass.config_entries.async_unload(entry.entry_id)
    hass_storage[DOMAIN]["data"]["last_attempt"] = "damaged"
    coordinator = await setup(hass, entry)
    assert evaluated(coordinator) is CheckResult.LOCKED
    freezer.tick(timedelta(days=3))
    assert evaluated(coordinator) is CheckResult.LOCKED


@pytest.mark.parametrize("stored", ["9999-12-31T23:00:00+00:00", "2030-01-01T00:00Z"])
async def test_write_far_in_the_future(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    hass_storage: dict[str, Any],
    stored: str,
) -> None:
    """An impossible time only locks, the integration still starts."""
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    assert await hass.config_entries.async_unload(entry.entry_id)
    hass_storage[DOMAIN]["data"]["last_attempt"] = stored
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert evaluated(entry.runtime_data) is CheckResult.LOCKED


async def test_figures_survive_a_stop_of_home_assistant(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    hass_storage: dict[str, Any],
) -> None:
    """Home Assistant does not unload the integration when it stops."""
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    pump.set("priority", 20)
    pump.set("frequency", 50)
    await minutes(hass, pump, entry, freezer, 10)
    await hass.async_stop(force=True)
    day = hass_storage[DOMAIN]["data"]["monitor"]["days"]["2026-12-16"]
    assert day["values"]["hw_runtime"] >= 9 * 60


async def test_lock_after_a_file_that_cannot_be_read(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    hass_storage: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Home Assistant puts such a file aside and starts with nothing."""
    monkeypatch.setattr(Store, "path", str(tmp_path / DOMAIN))
    (tmp_path / f"{DOMAIN}.corrupt.2026-12-16T09:00:00+00:00").touch()
    assert DOMAIN not in hass_storage
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    assert coordinator.writes == 18
    await press(hass, entry)
    assert value(hass, entry, "last_result") == "locked"
    assert pump.writes == []


async def test_no_save_after_a_failed_setup(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Home Assistant does not unload an entry whose setup failed."""
    coordinators: list[NibeGmCoordinator] = []
    original = NibeGmCoordinator._async_start_listeners

    def start(coordinator: NibeGmCoordinator) -> None:
        original(coordinator)
        coordinators.append(coordinator)
        coordinator._save_later()
        raise ValueError("broken")

    with patch.object(NibeGmCoordinator, "_async_start_listeners", start):
        assert not await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    # Neither the save from before the failure nor a new one is still to come.
    assert coordinators[0]._store._data is None
    with patch.object(coordinators[0]._store, "async_delay_save") as save:
        coordinators[0]._save_later()
    save.assert_not_called()


@pytest.mark.cooldown
async def test_many_commands_are_saved_and_calculated_once(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Everybody with a login can send commands as fast as they like."""
    coordinator = await setup(hass, entry)
    commands = (
        ("select", "pause", {"option": "1_day"}, {"option": "3_days"}),
        ("select", "compare", {"option": "transition"}, {"option": "off"}),
        ("number", "lock_hours", {"value": 20}, {"value": 30}),
    )
    with (
        patch.object(
            coordinator, "_calculate", wraps=coordinator._calculate
        ) as calculate,
        patch.object(
            coordinator._store, "async_save", wraps=coordinator._store.async_save
        ) as save,
    ):
        for number in range(40):
            service = "turn_off" if number % 2 else "turn_on"
            await hass.services.async_call(
                "switch",
                service,
                {"entity_id": entity_id(hass, entry, "switch", "automation")},
                blocking=True,
            )
            for domain, key, *given in commands:
                if domain == "number":
                    coordinator.async_change_setting(key, given[number % 2]["value"])
                    continue
                await hass.services.async_call(
                    domain,
                    "select_option",
                    {"entity_id": entity_id(hass, entry, domain, key)}
                    | given[number % 2],
                    blocking=True,
                )
            await press(hass, entry)
        assert calculate.call_count <= 3
        assert save.call_count <= 2
        freezer.tick(2)
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
        # Nothing is lost: the last command is shown and saved.
        assert coordinator.data.pause == "3_days"
        assert not coordinator.data.enabled
        assert 1 <= save.call_count <= 4
    assert pump.writes == []
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_commands_that_change_nothing(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """They neither save nor calculate anything."""
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    with (
        patch.object(coordinator, "_calculate") as calculate,
        patch.object(coordinator._store, "async_save") as save,
    ):
        await coordinator.async_set_enabled(True)
        await coordinator.async_set_pause("off")
        await coordinator.async_set_comparison("off")
        await coordinator.async_set_view(coordinator.view)
        for key, given in entry.options.items():
            coordinator.async_change_setting(key, given)
    calculate.assert_not_called()
    save.assert_not_called()
    # After an error, turning it on once more still clears the error.
    coordinator.errors = 1
    await coordinator.async_set_enabled(True)
    assert coordinator.errors == 0


def test_a_restless_counter_is_replayed_quickly() -> None:
    """The work grows with the number of readings, not with readings times starts."""
    now = dt_util.utcnow()
    frequency = StepHistory(timedelta(days=15))
    events: list[tuple[datetime, int, str, float | None]] = [
        (now, 0, "nibe_avg", 15.0),
        (now, 1, "heating_stop", 11.0),
        (now, 4, "priority", 10.0),
    ]
    for number in range(40_000):
        now += timedelta(seconds=25)
        frequency.add(now, float(number % 2))
        events.append((now, 2, "defrost", float(number // 9 % 2)))
        events.append((now, 6, "number_of_starts", 100.0 + number % 2))
    began = process_time()
    tracker = _replay_starts(events, frequency, now)
    assert process_time() - began < 4
    assert len(tracker.starts) == EVENTS_MAX


def test_a_reading_from_long_ago_is_found_directly() -> None:
    """A search from the newest reading back would look at all of them."""
    history = StepHistory(timedelta(days=15))
    start = dt_util.utcnow()
    for number in range(1000):
        history.add(start + timedelta(minutes=number), number if number % 2 else None)
    for number in range(1, 1000):
        expected = number if number % 2 else number - 1
        assert history.last_valid(start + timedelta(minutes=number)) == expected
    assert history.last_valid(start) is None


@pytest.mark.cooldown
async def test_commands_act_on_what_is_set_now(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The calculated data can be a second old. Twice "toggle" is off again."""
    coordinator = await setup(hass, entry)
    pump.set("degree_minutes", -77)
    before = coordinator.data
    automation = entity_id(hass, entry, "switch", "automation")
    for expected in ("on", "off"):
        await hass.services.async_call(
            "switch", "toggle", {"entity_id": automation}, blocking=True
        )
        assert value_of(hass, automation) == expected
        assert coordinator.enabled is (expected == "on")
    pause = entity_id(hass, entry, "select", "pause")
    for expected in ("1_day", "3_days"):
        await hass.services.async_call(
            "select", "select_next", {"entity_id": pause}, blocking=True
        )
        assert value_of(hass, pause) == expected
    zone = entity_id(hass, entry, "select", "compare")
    await hass.services.async_call(
        "select", "select_option", {"entity_id": zone, "option": "transition"}, True
    )
    assert value_of(hass, zone) == "transition"
    assert before.pause == "off"
    assert await hass.config_entries.async_unload(entry.entry_id)


def value_of(hass: HomeAssistant, entity: str) -> str:
    """Return the state of an entity."""
    state = hass.states.get(entity)
    assert state is not None
    return state.state


async def test_check_now_does_not_flood_the_weather_service(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The forecast of a few seconds ago is good enough."""
    hass.states.async_set("weather.home", "cloudy")
    with_options(hass, entry, weather="weather.home", use_forecast=True)
    calls = async_mock_service(
        hass,
        "weather",
        "get_forecasts",
        response={"weather.home": {"forecast": []}},
        supports_response=SupportsResponse.ONLY,
    )
    await setup(hass, entry)
    freezer.tick(60)
    calls.clear()
    for _ in range(10):
        await press(hass, entry)
    assert len(calls) == 1
    freezer.tick(11)
    await press(hass, entry)
    assert len(calls) == 2


async def test_a_slider_works_although_a_saved_value_is_broken(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """What counts is the value in effect, not the one in the file."""
    hass.config_entries.async_update_entry(
        entry,
        options={**entry.options, "stage_warm": None, "stage_mild": -400},
    )
    coordinator = await setup(hass, entry)
    assert coordinator.settings.stages == (-300, -220, -150)
    hass.config_entries.async_update_entry(
        entry,
        options={**entry.options, "stage_warm": None, "stage_mild": -400},
    )
    coordinator.settings = Settings.from_options(dict(entry.options))
    coordinator.async_change_setting("stage_cold", -150)
    assert entry.options["stage_warm"] == -300
    assert entry.options["stage_mild"] == -220


@pytest.mark.cooldown
async def test_many_slider_commands_update_everything_once(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Only the slider itself changes at once."""
    coordinator = await setup(hass, entry)
    pump.set("degree_minutes", -77)
    updates: list[None] = []
    remove = coordinator.async_add_listener(lambda: updates.append(None))
    slider = entity_id(hass, entry, "number", "t_low")
    for number in range(20):
        await hass.services.async_call(
            "number",
            "set_value",
            {"entity_id": slider, "value": 1 + number % 2},
            blocking=True,
        )
        assert float(value_of(hass, slider)) == 1 + number % 2
    assert len(updates) <= 2
    remove()
    assert await hass.config_entries.async_unload(entry.entry_id)


def test_a_long_name_from_an_older_version_gets_shorter() -> None:
    """It was stored with a change of the start value."""
    change = {
        "time": "2026-12-01T08:00:00+00:00",
        "from": -300,
        "to": -220,
        "outdoor": None,
        "result": "external",
        "actor": "automation",
        "by": "x" * 100_000,
    }
    assert len(_restore_change(change)["by"]) < 1000
