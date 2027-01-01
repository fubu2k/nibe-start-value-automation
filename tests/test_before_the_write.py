"""The last checks before a write, and saving the lock."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

from custom_components.nibe_gm.const import (
    DOMAIN,
)
from custom_components.nibe_gm.coordinator import NibeGmCoordinator
from custom_components.nibe_gm.logic import (
    CheckResult,
    evaluate,
)

from .conftest import ENTITIES, HeatPump
from .helpers import pass_hours
from .test_control import press, setup, switch, value
from .test_logic import GOOD, SETTINGS
from .test_pause_forecast import WEATHER, Weather
from .test_robustness import with_options
from .test_safety import NOTIFY, notifications

MORNING = datetime(2026, 12, 1, 8, tzinfo=UTC)


@pytest.mark.parametrize(
    ("key", "reading", "result"),
    [
        ("defrost", 1, CheckResult.DEFROST),
        ("priority", 20, CheckResult.HOT_WATER),
        ("connectivity", "off", CheckResult.OFFLINE),
        ("compressor_status", 40, CheckResult.COMPRESSOR_STARTING),
    ],
)
async def test_no_write_if_something_begins_while_the_lock_is_saved(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    hass_storage: dict[str, Any],
    key: str,
    reading: object,
    result: CheckResult,
) -> None:
    """The checks are repeated right before the command goes out."""
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    coordinator = entry.runtime_data
    original = coordinator._async_lock_saved

    async def saved() -> bool:
        """Save, and let the heat pump report something in that moment."""
        pump.set(key, reading)
        return await original()

    coordinator._async_lock_saved = saved  # type: ignore[method-assign]
    await press(hass, entry)
    assert pump.writes == []
    assert value(hass, entry, "last_result") == result
    # Neither a lock nor a counted write is left.
    assert coordinator.last_attempt is None
    assert value(hass, entry, "writes") == "18"
    assert coordinator._monitor.changes == []
    # Also not on the disk: a restart in this moment must not wait for a
    # confirmation of a command that was never sent.
    stored = hass_storage[DOMAIN]["data"]
    assert stored["writes"] == 18
    assert stored["last_attempt"] is None
    # Without anything in between, the same check writes.
    coordinator._async_lock_saved = original  # type: ignore[method-assign]
    pump.set(key, {"connectivity": "on", "compressor_status": 20}.get(key, 10))
    if key == "defrost":
        pump.set(key, 0)
    await press(hass, entry)
    assert pump.writes == [-220]


async def test_no_write_if_the_target_changes_while_the_lock_is_saved(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """A slider moved in that moment: the old target is not written."""
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    coordinator = entry.runtime_data
    original = coordinator._async_lock_saved

    async def saved() -> bool:
        coordinator.async_change_setting("stage_mild", -230.0)
        return await original()

    coordinator._async_lock_saved = saved  # type: ignore[method-assign]
    await press(hass, entry)
    assert pump.writes == []
    assert value(hass, entry, "last_result") == CheckResult.SETTLING
    assert coordinator.last_attempt is None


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


@pytest.mark.parametrize("missing", ["supply", "supply_calc"])
def test_no_write_without_the_supply_while_it_runs(missing: str) -> None:
    """Without both temperatures, nobody knows whether the supply fits."""
    running = replace(GOOD, compressor_status=60.0, supply=30.0, supply_calc=31.0)
    assert evaluate(running, SETTINGS).result is CheckResult.READY
    broken = replace(running, supply=None if missing == "supply" else 30.0)
    if missing == "supply_calc":
        broken = replace(broken, supply_calc=None)
    assert evaluate(broken, SETTINGS).result is CheckResult.SUPPLY_DEVIATION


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


async def test_reload_while_the_lock_is_saved(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Our write is taken back, the changes from outside still count."""
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")

    async def saving() -> bool:
        pump.set("start_value", -400.0)
        pump.set("start_value", -300.0)
        await asyncio.Event().wait()
        return True

    coordinator._async_lock_saved = saving  # type: ignore[method-assign]
    assert coordinator.async_start_check()
    for _ in range(200):
        await asyncio.sleep(0)
    assert await hass.config_entries.async_unload(entry.entry_id)
    coordinator = await setup(hass, entry)
    assert coordinator.writes == 20
    await press(hass, entry)
    assert pump.writes == []


async def test_reload_forgets_a_write_that_was_not_sent(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Nothing was sent, so nothing is counted and nothing waits afterwards."""
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    coordinator = entry.runtime_data

    async def cancelled() -> bool:
        raise asyncio.CancelledError

    coordinator._async_lock_saved = cancelled  # type: ignore[method-assign]
    await press(hass, entry)
    assert pump.writes == []
    assert coordinator.last_attempt is None
    assert coordinator.writes == 18
    assert coordinator.last_result is None
    assert coordinator._monitor.changes == []


async def test_failed_save_is_news_again(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Once the write is not needed any more, the next failure is reported."""
    pump.set("start_value", -220.0)
    await setup(hass, entry)
    coordinator = entry.runtime_data
    now = coordinator.data.now if hasattr(coordinator.data, "now") else None
    coordinator.last_result = CheckResult.NOT_SAVED
    coordinator._not_before = MORNING
    coordinator._async_follow_target(now or datetime.now(UTC))
    assert coordinator._not_before is None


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


async def test_error_in_the_figures_does_not_swallow_the_command(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """A write that was locked and counted is also sent."""
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    # The error itself is still reported by the event loop.
    hass.loop.set_exception_handler(lambda _loop, _context: None)
    with patch.object(NibeGmCoordinator, "_calculate", side_effect=ZeroDivisionError):
        coordinator.async_start_check()
        task = coordinator._check_task
        assert task is not None
        await asyncio.wait([task])
    assert isinstance(task.exception(), ZeroDivisionError)
    assert pump.writes == [-220]
    assert coordinator.writes == 19
    assert coordinator.last_result is CheckResult.CHANGED


async def test_error_in_an_evaluation_does_not_stop_the_control(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The target is followed although the monitoring fails."""
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    coordinator._settling.target = None
    with (
        patch(
            "custom_components.nibe_gm.monitor.Monitor.tick",
            side_effect=ZeroDivisionError,
        ),
        pytest.raises(ZeroDivisionError),
    ):
        coordinator._async_tick(coordinator.data.last_check)
    assert coordinator._settling.target == -220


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
