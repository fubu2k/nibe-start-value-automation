"""How a comparison of two start values waits, ends and finds its way back."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

from freezegun.api import FrozenDateTimeFactory
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.nibe_gm.compare import CompareZone, Comparison, describe
from custom_components.nibe_gm.logic import CheckResult, compute_target
from custom_components.nibe_gm.texts import ENGLISH, GERMAN

from .conftest import HeatPump
from .helpers import pass_hours
from .test_control import setup, switch

T0 = datetime(2026, 12, 1, tzinfo=UTC)


async def test_second_value_keeps_its_zone_after_the_comparison(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Back to the normal value with the buffer, never to another zone."""
    await setup(hass, entry)
    coordinator = entry.runtime_data
    now = dt_util.utcnow()
    assert compute_target(5.2, -250, coordinator._active_settings(now)) == -300
    ended = Comparison(CompareZone.TRANSITION, -220, -250, now - timedelta(days=20))
    coordinator._compared = ended
    settings = coordinator._active_settings(now)
    # 5.2 °C is within the buffer of the threshold of 5 °C.
    assert compute_target(5.2, -250, settings) == -220
    assert compute_target(1.8, -250, settings) == -220
    # Clearly mild: one stage, as from the normal value.
    assert compute_target(9.0, -250, settings) == -300
    # Other values are not affected.
    assert compute_target(5.2, -260, settings) == -300
    # A second value that does not fit the stages any more is like any other.
    coordinator.async_change_setting("stage_warm", -240.0)
    assert coordinator._active_settings(now).resting is None


async def test_comparison_that_never_began_leaves_no_result(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Choosing a zone and ending it before the weather fits compares nothing."""
    await setup(hass, entry)
    coordinator = entry.runtime_data
    earlier = Comparison(CompareZone.MILD, -300, -250, T0)
    coordinator._compared = earlier
    coordinator._comparison = Comparison(CompareZone.TRANSITION, -220, -250, None)
    coordinator._end_comparison(finished=False)
    assert coordinator._comparison is None
    assert coordinator._compared is earlier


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


async def test_waiting_comparison_keeps_the_zone_of_the_last_one(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """A new comparison that still waits changes nothing yet."""
    await setup(hass, entry)
    coordinator = entry.runtime_data
    now = datetime.now(UTC)
    coordinator._compared = Comparison(
        CompareZone.TRANSITION, -220, -250, now - timedelta(days=20)
    )
    coordinator._comparison = Comparison(CompareZone.MILD, -300, -280, None)
    assert coordinator._active_settings(now).resting == (-250, 1)
