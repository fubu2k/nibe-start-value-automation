"""Outages, restarts, renamed and removed sources."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.nibe_gm import monitor as monitor_module
from custom_components.nibe_gm.history import StartKind
from custom_components.nibe_gm.monitor import HOT_WATER, UNKNOWN_LENGTH, Monitor
from custom_components.nibe_gm.sensor import MONITORING_SENSORS, SENSORS
from custom_components.nibe_gm.zones import Bucket

from .conftest import ENTITIES, HeatPump
from .test_control import press, setup, switch, value

T0 = datetime(2026, 12, 1, 8, tzinfo=UTC)


async def minutes(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, count: int
) -> None:
    """Let minutes pass, minute by minute."""
    for _ in range(count):
        freezer.tick(60)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()


async def test_renamed_source_keeps_the_evaluation(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """A new entity ID brings the same readings, so nothing is evaluated again."""
    registry = er.async_get(hass)
    old = ENTITIES["degree_minutes"]
    registry.async_get_or_create(
        "sensor", "myuplink", "x-40940", suggested_object_id=old.split(".")[1]
    )
    HeatPump(hass)
    await setup(hass, entry)
    coordinator = entry.runtime_data
    coordinator._zones.buckets[-300, 3] = Bucket(seconds=60 * 86400.0, starts=200)
    coordinator._monitor.charging_source = old
    registry.async_update_entity(old, new_entity_id="sensor.gradminuten_neu")
    hass.states.async_set("sensor.gradminuten_neu", "-100")
    await hass.async_block_till_done()
    assert entry.data["degree_minutes"] == "sensor.gradminuten_neu"
    assert entry.runtime_data is not coordinator
    assert entry.runtime_data._zones.buckets[-300, 3].starts == 200
    assert coordinator._monitor.charging_source == "sensor.gradminuten_neu"
    assert "degree_minutes=sensor.gradminuten_neu" in coordinator._zones.sources


async def test_margin_uses_the_start_value_of_that_moment(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """After a change of the start value, the smallest margin does not shrink."""
    pump.set("degree_minutes", -310)
    await setup(hass, entry)
    await minutes(hass, freezer, 3)
    assert float(value(hass, entry, "add_heat_margin_min")) == 690
    pump.set("start_value", -150.0)
    pump.set("degree_minutes", -100)
    await minutes(hass, freezer, 3)
    # The old code compared -310 DM with the new start value: 540 DM.
    assert float(value(hass, entry, "add_heat_margin_min")) == 690
    days = entry.runtime_data._monitor.days
    today = max(days)
    stored = entry.runtime_data._monitor.as_dict()
    assert Monitor.from_dict(stored).days[today].gap_min == days[today].gap_min == -10
    # Data from before version 1.21 has no such key.
    for item in stored["days"].values():
        del item["gap_min"]
    assert Monitor.from_dict(stored).days[today].gap_min is None


def test_defrost_that_began_unseen_has_no_length() -> None:
    """Nobody knows since when a defrost runs that began during a restart."""
    monitor = Monitor()
    monitor.defrost(T0, True, 3.0, known_start=False)
    monitor = Monitor.from_dict(monitor.as_dict())
    monitor.defrost(T0 + timedelta(minutes=2), False, 3.0)
    assert [item.seconds for item in monitor.defrosts] == [UNKNOWN_LENGTH]
    assert not monitor.defrost_unseen
    # One that was seen from its beginning keeps its length.
    monitor.defrost(T0 + timedelta(hours=1), True, 3.0)
    monitor.defrost(T0 + timedelta(hours=1, minutes=6), False, 3.0)
    assert monitor.defrosts[-1].seconds == 360


async def test_defrost_during_a_restart(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The heat pump is already defrosting when Home Assistant starts."""
    pump.set("defrost", 1)
    await setup(hass, entry)
    await minutes(hass, freezer, 2)
    pump.set("defrost", 0)
    await hass.async_block_till_done()
    defrosts = entry.runtime_data._monitor.defrosts
    assert [item.seconds for item in defrosts] == [UNKNOWN_LENGTH]


def reading(meter: float | None, priority: int = 30) -> dict[str, float | None]:
    """Return the readings of one look."""
    return {"energy": meter, "priority": priority, "frequency": 40}


def tick(monitor: Monitor, minute: float, readings: dict[str, Any]) -> None:
    """Let the monitor look at the readings."""
    now = T0 + timedelta(minutes=minute)
    monitor.tick(now, now, readings, 60.0)


def test_electricity_of_an_outage_is_added() -> None:
    """The meter went on counting while nobody looked."""
    monitor = Monitor(energy_kind="energy")
    tick(monitor, 0, reading(100.0, 20))
    tick(monitor, 1, reading(100.1, 20))
    for minute in range(2, 20):
        tick(monitor, minute, reading(None, 20))
    # No look at all for a while, then the meter is back.
    tick(monitor, 40, reading(101.0, 20))
    day = next(iter(monitor.days.values()))
    assert round(day.get("energy"), 3) == 1.0
    # Hot water before and after, so it counts as hot water.
    assert round(day.get("hw_energy"), 3) == 1.0
    # The time between the two readings of the meter is added with it.
    assert day.get("energy_s") == 60 + 39 * 60
    tick(monitor, 41, reading(101.1, 20))
    assert round(day.get("energy"), 3) == 1.1


def test_electricity_of_an_outage_while_home_assistant_runs() -> None:
    """Only myUplink is gone: the looks go on every minute, without readings."""
    monitor = Monitor(energy_kind="energy")
    tick(monitor, 0, {**reading(100.0), "heat_output": 4.0})
    tick(monitor, 1, {**reading(100.1), "heat_output": 4.0})
    for minute in range(2, 180):
        tick(monitor, minute, {})
    # Back while it makes hot water. Before the outage it was heating.
    tick(monitor, 180, {**reading(106.0, 20), "heat_output": 5.0, "outdoor_raw": 3.0})
    day = next(iter(monitor.days.values()))
    assert round(day.get("energy"), 3) == 6.0
    assert day.get("hw_energy") == 0
    # The electricity of three hours is not set against the heat of one minute.
    assert all(electricity < 1 for _heat, electricity in monitor.cop.values())


def test_only_the_meter_is_gone() -> None:
    """The mode at the last reading of the meter counts, not the one a minute ago."""
    monitor = Monitor(energy_kind="energy")
    tick(monitor, 0, reading(100.0))
    tick(monitor, 1, reading(100.1))
    for minute in range(2, 175):
        tick(monitor, minute, reading(None))
    # Hot water begins five minutes before the meter is back.
    for minute in range(175, 180):
        tick(monitor, minute, reading(None, 20))
    tick(monitor, 180, reading(106.0, 20))
    day = next(iter(monitor.days.values()))
    assert round(day.get("energy"), 3) == 6.0
    assert day.get("hw_energy") == 0


def test_another_meter_starts_again() -> None:
    """The difference between two meters is no electricity."""
    monitor = Monitor(energy_kind="energy")
    monitor.set_energy_source("sensor.a")
    tick(monitor, 0, reading(100.0))
    tick(monitor, 1, reading(100.1))
    restarted = Monitor.from_dict(monitor.as_dict())
    restarted.energy_kind = "energy"
    restarted.set_energy_source("sensor.a")
    assert restarted.last_energy == 100.1
    restarted.set_energy_source("sensor.b")
    tick(restarted, 3, reading(130.0))
    tick(restarted, 4, reading(130.2))
    assert round(next(iter(restarted.days.values())).get("energy"), 3) == 0.3


def test_electricity_of_a_restart_is_added() -> None:
    """The last reading of the meter is saved."""
    monitor = Monitor(energy_kind="energy")
    tick(monitor, 0, reading(100.0, 20))
    tick(monitor, 1, reading(100.1, 20))
    stored = monitor.as_dict()
    assert stored["last_mode"] == HOT_WATER
    restarted = Monitor.from_dict(stored)
    restarted.energy_kind = "energy"
    tick(restarted, 4, reading(100.4, 20))
    day = next(iter(restarted.days.values()))
    assert round(day.get("energy"), 3) == 0.4
    assert round(day.get("hw_energy"), 3) == 0.4
    # Heating afterwards: nobody knows what it was for, so only the total grows.
    restarted = Monitor.from_dict(stored)
    restarted.energy_kind = "energy"
    tick(restarted, 4, reading(100.4, 30))
    day = next(iter(restarted.days.values()))
    assert round(day.get("energy"), 3) == 0.4
    assert round(day.get("hw_energy"), 3) == 0.1
    # Too long ago: nobody knows on which day it was used.
    late = Monitor.from_dict(stored)
    late.energy_kind = "energy"
    tick(
        late,
        monitor_module.MISSED_ENERGY_GAP / timedelta(minutes=1) + 2,
        reading(103.0),
    )
    assert round(next(iter(late.days.values())).get("energy"), 3) == 0.1
    # Damaged or old data starts without a last reading.
    for meter in (None, "x", [1], ["x", "y"], [100.0, "2026-12-01T08:00:00"]):
        assert Monitor.from_dict({**stored, "last_energy": meter}).last_energy is None
    assert Monitor.from_dict({**stored, "last_mode": 5}).last_energy_mode is None


async def test_entities_of_removed_sources_are_removed(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Without their source they would stay "unavailable" for good."""
    await setup(hass, entry)
    registry = er.async_get(hass)
    gone = ("frequency", "number_of_starts", "degree_minutes")

    def keys() -> set[str]:
        """Return the keys of the registered entities."""
        return {
            item.unique_id.removeprefix(f"{entry.entry_id}_")
            for item in er.async_entries_for_config_entry(registry, entry.entry_id)
        }

    affected = {
        item.key for item in (*SENSORS, *MONITORING_SENSORS) if item.source in gone
    } | {"very_high_heating", "very_high_hot_water"}
    assert len(affected) > 20
    assert affected <= keys()
    assert await hass.config_entries.async_unload(entry.entry_id)
    data = {key: item for key, item in entry.data.items() if key not in gone}
    hass.config_entries.async_update_entry(entry, data=data)
    await setup(hass, entry)
    assert not affected & keys()
    assert "status" in keys()


async def test_a_restart_during_a_long_outage_is_no_new_outage(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The overview must not say "all good" again after every restart."""
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    pump.set("connectivity", "off")
    await minutes(hass, freezer, 60)
    assert value(hass, entry, "summary") == "problem"

    assert await hass.config_entries.async_unload(entry.entry_id)
    freezer.tick(timedelta(days=3))
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert value(hass, entry, "summary") == "problem"
    # The overview helps with the values of the own zones.
    text = entry.runtime_data.data.summary_text
    assert "Seit 3 Tagen" in text
    assert "-150 unter -3 °C" in text

    await press(hass, entry)
    assert value(hass, entry, "last_result") == "offline"
    assert pump.writes == []

    # With the automation off, the help is needed just as much.
    await switch(hass, entry, "turn_off")
    assert value(hass, entry, "summary") == "problem"
    assert "Seit 3 Tagen" in entry.runtime_data.data.summary_text


async def test_the_averages_leave_out_an_outage_the_recorder_forgot(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """After weeks without readings, "0 cold starts per day" would be made up."""
    await setup(hass, entry)
    pump.set("connectivity", "off")
    await minutes(hass, freezer, 60)
    tracker = entry.runtime_data._tracker
    now = datetime.now(UTC)
    tracker.classified_since = now - timedelta(days=30)
    assert await hass.config_entries.async_unload(entry.entry_id)

    # Home Assistant restarts after 12 days, the readings from before are gone.
    freezer.tick(timedelta(days=12))
    pump.set("connectivity", "on")
    pump.poll()
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await minutes(hass, freezer, 5)
    coordinator = entry.runtime_data
    assert len(coordinator._outages) == 1
    now = datetime.now(UTC)
    unseen = coordinator._unseen_time(now)
    assert timedelta(days=12) <= unseen <= timedelta(days=12, hours=2)

    # One cold start in the two days that somebody saw
    coordinator._tracker.starts = [(now - timedelta(days=13), 1, StartKind.COLD)]
    rate = coordinator._tracker.per_day(now, StartKind.COLD, unseen=unseen)
    assert rate == 0.5

    # Another restart keeps the outage.
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert len(entry.runtime_data._outages) == 1
