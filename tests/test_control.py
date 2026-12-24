"""Control behavior in a running Home Assistant."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from typing import Any
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er, issue_registry as ir
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.nibe_gm.const import DOMAIN
from custom_components.nibe_gm.coordinator import NibeGmCoordinator
from custom_components.nibe_gm.logic import CheckResult

from .conftest import ENTITIES, START, HeatPump


def entity_id(
    hass: HomeAssistant, entry: MockConfigEntry, domain: str, key: str
) -> str:
    """Return the entity ID of an own entity."""
    result = er.async_get(hass).async_get_entity_id(
        domain, DOMAIN, f"{entry.entry_id}_{key}"
    )
    assert result is not None, key
    return result


def value(hass: HomeAssistant, entry: MockConfigEntry, key: str) -> str:
    """Return the state of an own sensor."""
    state = hass.states.get(entity_id(hass, entry, "sensor", key))
    assert state is not None
    return state.state


async def setup(hass: HomeAssistant, entry: MockConfigEntry) -> NibeGmCoordinator:
    """Set up the integration with a filled 6-hour window."""
    original = NibeGmCoordinator._async_recorded

    async def recorded(
        self: NibeGmCoordinator, key: str, span: timedelta
    ) -> list[State]:
        """Pretend the current values have been valid all the time."""
        if key not in ("outdoor_raw", "frequency", "priority"):
            return await original(self, key, span)
        state = hass.states.get(ENTITIES[key])
        assert state is not None
        start = dt_util.utcnow() - span
        return [State(ENTITIES[key], state.state, last_updated=start)]

    with patch.object(NibeGmCoordinator, "_async_recorded", recorded):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry.runtime_data


async def press(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Press "check now" and wait for the check."""
    await hass.services.async_call(
        "button",
        "press",
        {"entity_id": entity_id(hass, entry, "button", "check_now")},
        blocking=True,
    )
    await hass.async_block_till_done(wait_background_tasks=True)


async def switch(hass: HomeAssistant, entry: MockConfigEntry, service: str) -> None:
    """Turn the automation on or off."""
    await hass.services.async_call(
        "switch",
        service,
        {"entity_id": entity_id(hass, entry, "switch", "automation")},
        blocking=True,
    )


async def fail_check(
    hass: HomeAssistant, entry: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    """Run a check whose write is never confirmed."""
    coordinator = entry.runtime_data
    assert coordinator.async_start_check()
    await run_until_waiting(coordinator)
    freezer.tick(timedelta(minutes=5, seconds=1))
    await coordinator._check_task


async def run_until_waiting(coordinator: NibeGmCoordinator) -> None:
    """Let the event loop run until the write command is out.

    The clock is frozen, so a real sleep would never end.
    """
    for _ in range(200):
        await asyncio.sleep(0)
    assert coordinator.data.status is CheckResult.WAITING


async def test_off_after_setup(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """A fresh installation never writes on its own."""
    await setup(hass, entry)
    assert value(hass, entry, "status") == "disabled"
    assert value(hass, entry, "target") == "-220"
    assert value(hass, entry, "writes") == "18"
    assert value(hass, entry, "next_check") == "unknown"
    await press(hass, entry)
    assert pump.writes == []
    assert value(hass, entry, "last_result") == "disabled"


async def test_successful_write(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """One write, counted, confirmed and followed by the lock time."""
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    assert value(hass, entry, "status") == "ready"
    await press(hass, entry)
    assert pump.writes == [-220]
    assert value(hass, entry, "last_result") == "changed"
    assert value(hass, entry, "writes") == "19"
    assert value(hass, entry, "status") == "no_change"

    # The next stage is due, but the lock time prevents a second write.
    pump.set("start_value", -300.0)
    await press(hass, entry)
    assert pump.writes == [-220]
    assert value(hass, entry, "last_result") == "locked"


async def test_schedule(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Checks run at noon local time, the retry one hour later."""
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    assert value(hass, entry, "next_check") == "2026-12-16T11:00:00+00:00"
    pump.set("priority", 20)

    freezer.move_to("2026-12-16T11:00:00+00:00")
    pump.poll()
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert pump.writes == []
    assert value(hass, entry, "last_result") == "hot_water"

    pump.set("priority", 30)
    freezer.move_to("2026-12-16T12:00:00+00:00")
    # The poll of myUplink must not come after the check by chance.
    pump.poll()
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert pump.writes == [-220]
    assert value(hass, entry, "next_check") == "2026-12-16T23:00:00+00:00"


@pytest.mark.parametrize(
    "error", [None, HomeAssistantError("cloud"), RuntimeError("bug")]
)
async def test_self_shutdown(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    error: Exception | None,
) -> None:
    """Two unconfirmed writes in a row turn the automation off."""
    pump.confirms = False
    pump.error = error
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")

    await fail_check(hass, entry, freezer)
    assert value(hass, entry, "last_result") == "not_confirmed"
    assert value(hass, entry, "errors") == "1"

    freezer.tick(timedelta(hours=11, seconds=1))
    await fail_check(hass, entry, freezer)
    assert len(pump.writes) == 2
    assert value(hass, entry, "last_result") == "self_disabled"
    assert value(hass, entry, "status") == "disabled"
    issues = ir.async_get(hass)
    assert issues.async_get_issue(DOMAIN, "self_disabled")

    freezer.tick(timedelta(hours=24))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(pump.writes) == 2

    await switch(hass, entry, "turn_on")
    assert issues.async_get_issue(DOMAIN, "self_disabled") is None
    assert value(hass, entry, "errors") == "0"


async def test_late_confirmation(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """A delayed confirmation counts. Meanwhile no second check can start."""
    pump.confirms = False
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    assert coordinator.async_start_check()
    assert not coordinator.async_start_check()
    await run_until_waiting(coordinator)
    assert value(hass, entry, "status") == "waiting"
    with pytest.raises(HomeAssistantError):
        await press(hass, entry)
    pump.set("start_value", -220.0)
    await coordinator._check_task
    await hass.async_block_till_done()
    assert pump.writes == [-220]
    assert value(hass, entry, "last_result") == "changed"


async def test_lock_is_stored_before_writing(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    hass_storage: dict[str, Any],
) -> None:
    """A crash while writing must not cause a second write."""
    stored: list[dict[str, Any]] = []

    async def capture(call: ServiceCall) -> None:
        """Look at the storage at the moment of writing."""
        stored.append(dict(hass_storage[DOMAIN]["data"]))
        pump.set("start_value", -220.0)

    await setup(hass, entry)
    hass.services.async_register("number", "set_value", capture)
    await switch(hass, entry, "turn_on")
    await press(hass, entry)
    assert stored[0]["last_attempt"] is not None
    assert stored[0]["writes"] == 19
    assert stored[0]["last_result"] == "waiting"


async def test_reload_while_waiting(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Reloading during a write keeps the lock and all counters."""
    pump.confirms = False
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    coordinator.async_start_check()
    await run_until_waiting(coordinator)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert coordinator._check_task.done()

    # The new instance goes on waiting for the confirmation.
    coordinator = await setup(hass, entry)
    assert value(hass, entry, "last_result") == "waiting"
    await run_until_waiting(coordinator)
    freezer.tick(timedelta(minutes=5, seconds=1))
    await coordinator._check_task
    pump.poll()
    assert value(hass, entry, "last_result") == "not_confirmed"
    assert value(hass, entry, "status") == "locked"
    assert value(hass, entry, "writes") == "19"
    freezer.tick(60)
    async_fire_time_changed(hass)
    await press(hass, entry)
    assert pump.writes == [-220]


async def test_no_write_without_enough_history(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Without three hours of readings there is no mean and no write."""
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await switch(hass, entry, "turn_on")
    assert value(hass, entry, "outdoor_mean") == "unknown"
    await press(hass, entry)
    assert value(hass, entry, "last_result") == "missing_data"
    freezer.tick(timedelta(hours=3))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert value(hass, entry, "outdoor_mean") == "0.0"


async def test_notifications(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The blueprint variables are available in the actions."""
    calls: list[ServiceCall] = []
    hass.services.async_register("script", "familie", calls.append)
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            "notify_actions": [
                {
                    "action": "script.familie",
                    "data": {
                        "titel": "{{ nachricht_titel }}",
                        "nachricht": "{{ nachricht_text }}",
                        "an": "marc",
                    },
                }
            ],
        },
    )
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await press(hass, entry)
    assert len(calls) == 1
    assert calls[0].data == {
        "titel": "Nibe: Start Verdichter geändert",
        "nachricht": "-300 → -220 GM (Außentemperatur 6-h-Mittel 0.0 °C)",
        "an": "marc",
    }


async def test_broken_notification_does_not_stop_control(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """A missing notification action does not affect the result."""
    hass.config_entries.async_update_entry(
        entry,
        options={**entry.options, "notify_actions": [{"action": "notify.gone"}]},
    )
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await press(hass, entry)
    assert value(hass, entry, "last_result") == "changed"


async def test_conflict_with_blueprint(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A second active automation on the start value raises a repair issue."""
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": {
                "id": "old",
                "alias": "old",
                "triggers": [],
                "actions": {
                    "action": "number.set_value",
                    "target": {"entity_id": START},
                    "data": {"value": -220},
                },
            }
        },
    )
    await setup(hass, entry)
    issues = ir.async_get(hass)
    assert issues.async_get_issue(DOMAIN, "conflicting_automation") is None
    await switch(hass, entry, "turn_on")
    issue = issues.async_get_issue(DOMAIN, "conflicting_automation")
    assert issue is not None
    assert "automation.old" in issue.translation_placeholders["automations"]

    await hass.services.async_call(
        "automation", "turn_off", {"entity_id": "automation.old"}, blocking=True
    )
    freezer.tick(61)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert issues.async_get_issue(DOMAIN, "conflicting_automation") is None


async def test_statistics(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Starts, defrosts and runtimes are counted and survive a reload."""
    await setup(hass, entry)
    pump.set("number_of_starts", 21946.0)
    pump.set("frequency", 80)
    pump.set("priority", 30)
    pump.set("defrost", 1.0)
    freezer.tick(timedelta(hours=1))
    pump.set("number_of_starts", "unavailable")
    pump.set("defrost", 0.0)
    pump.set("number_of_starts", 21947.0)
    await hass.async_block_till_done()
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    expected = {
        "starts_today": "2",
        "cold_today": "1",
        "defrosts_today": "1",
        "runtime_today": "1.0",
        "share_peak": "100",
        "very_high_heating_today": "1.0",
        "very_high_hot_water_today": "0.0",
        "frequency_max": "80.0",
        "degree_minutes": "-50.0",
    }
    assert {key: value(hass, entry, key) for key in expected} == expected
    binary = entity_id(hass, entry, "binary_sensor", "very_high_heating")
    assert hass.states.get(binary).state == "on"

    await hass.config_entries.async_unload(entry.entry_id)
    await setup(hass, entry)
    assert value(hass, entry, "starts_today") == "2"

    # Local midnight resets the daily values, the week continues.
    freezer.move_to("2026-12-16T23:00:30+00:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert value(hass, entry, "starts_today") == "0"
    assert value(hass, entry, "starts_week") == "2"


async def test_renamed_source(
    hass: HomeAssistant, now: datetime, entry: MockConfigEntry
) -> None:
    """Renaming a source entity does not break the integration."""
    registry = er.async_get(hass)
    registry.async_get_or_create(
        "sensor", "myuplink", "x-40004", suggested_object_id="wp_outdoor"
    )
    HeatPump(hass)
    await setup(hass, entry)
    registry.async_update_entity("sensor.wp_outdoor", new_entity_id="sensor.aussen_neu")
    await hass.async_block_till_done()
    assert entry.data["outdoor_raw"] == "sensor.aussen_neu"
    assert entry.state is ConfigEntryState.LOADED


async def test_offline_pump(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Unavailable sources never lead to a write."""
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    for key in ENTITIES:
        pump.set(key, "unavailable")
    await press(hass, entry)
    assert pump.writes == []
    assert value(hass, entry, "last_result") == CheckResult.OFFLINE


async def test_removal_deletes_data(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    hass_storage: dict[str, Any],
    now: datetime,
) -> None:
    """Removing the integration leaves nothing behind."""
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    assert DOMAIN in hass_storage
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert DOMAIN not in hass_storage
