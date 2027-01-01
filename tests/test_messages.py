"""Push messages while readings or sources are missing."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .conftest import ENTITIES, HeatPump
from .helpers import pass_hours
from .test_config_flow import suggested
from .test_control import setup
from .test_robustness import with_options
from .test_safety import ALARM, NOTIFY, alert_setup, minutes, notifications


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


async def test_messages_wait_while_a_source_says_nothing(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Nobody knows then whether the heater helps the legionella protection."""
    heater, charging = "sensor.wp_add_heat", "sensor.wp_bt6"
    hass.states.async_set(heater, "3", {"unit_of_measurement": "kW"})
    hass.states.async_set(charging, "58", {"unit_of_measurement": "°C"})
    hass.config_entries.async_update_entry(
        entry,
        options={**entry.options, "add_heat": heater, "hot_water_charging": charging},
    )
    await setup(hass, entry)
    coordinator = entry.runtime_data

    def condition(name: str) -> bool | None:
        return coordinator._alert_conditions(dt_util.utcnow())[name][0]

    pump.set("priority", 30)
    assert condition("add_heat") is True
    pump.set("priority", 20)
    assert condition("add_heat") is False
    pump.set("priority", "unavailable")
    assert condition("add_heat") is None
    pump.set("priority", 20)
    hass.states.async_set(charging, "unavailable")
    assert condition("add_heat") is None
    # The same for the dew point while nobody knows whether the heat pump cools.
    assert condition("dew_point") is False
    coordinator._cooling_unknown = True
    assert condition("dew_point") is None


async def test_old_setup_keeps_the_dew_point_message_off(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Opening and saving the form must not turn on a message added later."""
    options = {key: item for key, item in entry.options.items() if key != "alerts"}
    hass.config_entries.async_update_entry(entry, options=options)
    assert await hass.config_entries.async_setup(entry.entry_id)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "monitoring"}
    )
    shown = suggested(result)["alerts"]
    assert "dew_point" not in shown
    assert "alarm" in shown


@pytest.mark.parametrize(("off", "messages"), [(0, 1), (60, 0)])
async def test_wait_of_a_message_goes_on_after_a_reload(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    off: int,
    messages: int,
) -> None:
    """Reloading again and again must not hold back the message about an alarm.

    After a longer break, nobody knows whether the alarm was there all the time.
    """
    calls = await alert_setup(hass, entry)
    await minutes(hass, freezer, 1)
    hass.states.async_set(ALARM, "on")
    await minutes(hass, freezer, 4)
    assert calls == []
    assert await hass.config_entries.async_unload(entry.entry_id)
    freezer.tick(timedelta(minutes=off))
    await setup(hass, entry)
    await minutes(hass, freezer, 3)
    assert len(calls) == messages
    await minutes(hass, freezer, 5)
    assert len(calls) == 1
