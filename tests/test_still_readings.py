"""Readings that stand still or are too old never lead to a write."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.recorder.common import (
    async_wait_recording_done,
)

from homeassistant.components.recorder import Recorder
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import (
    entity_registry as er,
)
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.nibe_gm.const import (
    STALE_AFTER,
)
from custom_components.nibe_gm.logic import (
    _NO_NEWS,
    CheckResult,
    evaluate,
)
from custom_components.nibe_gm.ratings import _shown_status

from .conftest import ENTITIES, STATES, HeatPump
from .helpers import next_minute, pass_hours, registered_pump
from .test_control import press, setup, switch, value
from .test_logic import GOOD, GOOD as SNAPSHOT, SETTINGS
from .test_robustness import with_options
from .test_safety import NOTIFY, notifications

HOUR = timedelta(hours=1)


async def move(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, pump: HeatPump, steps: int
) -> None:
    """Let the degree minutes move, one step every 5 minutes."""
    for step in range(steps):
        pump.set("degree_minutes", -50 - step)
        await pass_hours(hass, freezer, 1 / 12, pump.poll)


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


async def test_template_as_outdoor_sensor_during_an_outage(
    hass: HomeAssistant, entry: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    """It repeats the last value of the heat pump, which is no reading either."""
    registry = er.async_get(hass)
    for key, entity_id in ENTITIES.items():
        domain, name = entity_id.split(".")
        registry.async_get_or_create(
            domain, "myuplink", f"x-{key}", suggested_object_id=name
        )
    await async_setup_component(hass, "number", {})
    pump = HeatPump(hass)
    pump.set("outdoor_raw", "3.0")
    pump.set("nibe_avg", "5.0")
    source = ENTITIES["outdoor_raw"]
    state = f"{{{{ states('{source}') | float | round(0) }}}}"
    config = {"template": {"sensor": {"name": "Rounded", "state": state}}}
    assert await async_setup_component(hass, "template", config)
    await hass.async_block_till_done()
    data = {**entry.data, "outdoor_raw": "sensor.rounded"}
    hass.config_entries.async_update_entry(entry, data=data)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await switch(hass, entry, "turn_on")
    pump.set("connectivity", "off")
    await pass_hours(hass, freezer, 10, pump.poll)
    pump.set("connectivity", "on")
    pump.set("outdoor_raw", "9.0")
    pump.set("nibe_avg", "7.0")
    await pass_hours(hass, freezer, 0.1, pump.poll)
    await press(hass, entry)
    assert entry.runtime_data.data.mean is None
    assert pump.writes == []


async def test_foreign_outdoor_sensor_does_not_hide_old_readings(
    hass: HomeAssistant, entry: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    """A stuck myUplink is noticed, although another sensor goes on reporting."""
    registry = er.async_get(hass)
    for key in ("start_value", "supply_actual", "degree_minutes", "outdoor_raw"):
        domain, object_id = ENTITIES[key].split(".")
        registry.async_get_or_create(
            domain,
            "weather_station" if key == "outdoor_raw" else "myuplink",
            f"x-{key}",
            suggested_object_id=object_id,
        )
    pump = HeatPump(hass)
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    coordinator = entry.runtime_data
    freezer.tick(STALE_AFTER + timedelta(minutes=15))
    # Only the outdoor sensor of the other integration reports.
    pump.set("outdoor_raw", "0.1")
    await hass.async_block_till_done()
    assert coordinator._data_age(dt_util.utcnow()) > STALE_AFTER
    assert coordinator._snapshot(dt_util.utcnow()).stale
    await press(hass, entry)
    assert pump.writes == []
    assert value(hass, entry, "last_result") == CheckResult.STALE
