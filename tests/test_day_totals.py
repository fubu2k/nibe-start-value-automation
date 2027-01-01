"""Totals of a day never fall, or the long-term statistics count twice."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.nibe_gm.coordinator import NibeGmCoordinator
from custom_components.nibe_gm.history import (
    DayTotals,
)

from .conftest import ENTITIES, HeatPump
from .test_control import setup

T0 = datetime(2026, 12, 1, tzinfo=UTC)


def test_totals_of_a_day_never_fall() -> None:
    """The next day and another source start with their own total."""
    totals = DayTotals()
    totals.begin("d1", T0)
    assert totals.keep("runtime", "a 1", 3600.0) == 3600.0
    assert totals.keep("runtime", "a 1", 1800.0) == 3600.0
    assert totals.keep("runtime", "a 1", None) is None
    restored = DayTotals.from_dict(totals.as_dict())
    restored.begin("d1", T0 + timedelta(minutes=1))
    assert restored.keep("runtime", "a 1", 1900.0) == 3600.0
    # The clock was ahead before, so that total was too high.
    restored.begin("d1", T0 - timedelta(hours=5))
    assert restored.keep("runtime", "a 1", 1900.0) == 1900.0
    assert restored.keep("runtime", "b 1", 5.0) == 5.0
    restored.begin("d2", T0 + timedelta(days=1))
    assert restored.keep("runtime", "b 1", 1.0) == 1.0
    # Nothing recorded: after a restart, the total begins at zero again.
    restored.forget("c")
    assert restored.keep("runtime", "b 1", 0.0) == 1.0
    restored.forget("b")
    assert restored.keep("runtime", "b 1", 0.0) == 0.0


async def test_total_of_another_kind_of_source(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """A meter that becomes a power sensor starts again. Both have the same factor."""
    coordinator = await setup(hass, entry)
    coordinator.energy_kind = "energy"
    assert coordinator._total("energy", "energy", 12.0) == 12.0
    coordinator.energy_kind = "power"
    assert coordinator._total("energy", "energy", 1.0) == 1.0


async def test_total_of_a_calculation_over_midnight(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The total of yesterday is not taken for the new day."""
    pump.set("frequency", "50")
    coordinator = await setup(hass, entry)
    midnight = dt_util.start_of_local_day() + timedelta(days=1)
    freezer.move_to(midnight - timedelta(seconds=1))
    original = coordinator._snapshot

    def slow(now: datetime) -> Any:
        """Midnight comes while the values are being calculated."""
        freezer.move_to(midnight + timedelta(seconds=1))
        return original(now)

    with patch.object(coordinator, "_snapshot", slow):
        assert coordinator._calculate().runtime_today > 3600
    assert coordinator._calculate().runtime_today < 10


async def test_source_without_recorded_readings(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Without the recorder, the total does not stand still after a restart."""
    pump.set("frequency", "50")
    coordinator = await setup(hass, entry)
    assert coordinator.data.runtime_today > 0
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.data.runtime_today == 0


async def test_total_with_a_new_recorder_database(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The recorded readings begin today, so the old total would stand still."""
    pump.set("frequency", "50")
    coordinator = await setup(hass, entry)
    assert coordinator.data.runtime_today > 0
    assert await hass.config_entries.async_unload(entry.entry_id)
    current = hass.states.get(ENTITIES["frequency"])
    assert current is not None

    async def recorded(_self: NibeGmCoordinator, key: str, _span: timedelta) -> Any:
        """Only know what was reported a moment ago."""
        return [current] if key == "frequency" else []

    with patch.object(NibeGmCoordinator, "_async_recorded", recorded):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.runtime_data.data.runtime_today == 0


async def test_runtime_does_not_fall_after_an_outage(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Home Assistant would count a falling total twice. A restart keeps it too."""
    pump.set("frequency", "50")
    coordinator = await setup(hass, entry)
    before = coordinator._calculate().runtime_today
    assert before > 0
    coordinator._frequency.clear()
    data = coordinator._calculate()
    assert data.day.runtime == 0
    assert data.runtime_today == before
    assert await hass.config_entries.async_unload(entry.entry_id)
    coordinator = await setup(hass, entry)
    coordinator._frequency.clear()
    assert coordinator._calculate().runtime_today == before
