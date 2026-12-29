"""Takeover of recorded readings on first setup."""

from __future__ import annotations

from datetime import datetime, timedelta

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.recorder.common import (
    async_wait_recording_done,
)

from homeassistant.components.recorder import Recorder
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .conftest import HeatPump
from .test_efficiency import ADD_HEAT, HEAT, METER, POWER


async def test_values_from_recorder(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    now: datetime,
    freezer: FrozenDateTimeFactory,
    entry: MockConfigEntry,
) -> None:
    """Mean and counters are available right after the installation."""
    freezer.move_to(now - timedelta(hours=8))
    pump = HeatPump(hass)
    for hours, outdoor, starts, defrost in ((7, 2, 21946, 1), (3, 4, 21948, 0)):
        freezer.move_to(now - timedelta(hours=hours))
        pump.set("outdoor_raw", outdoor)
        pump.set("number_of_starts", starts)
        pump.set("defrost", defrost)
        pump.set("frequency", 50 if hours == 7 else 0)
    await async_wait_recording_done(hass)
    freezer.move_to(now)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    data = entry.runtime_data.data
    assert data.mean == 3.0
    assert data.starts_today == 3
    assert data.cold_today == 0
    assert data.defrosts_today == 1
    assert data.day.runtime == 4 * 3600
    assert data.frequency_mean == 50


KWH = {"unit_of_measurement": "kWh"}
KW = {"unit_of_measurement": "kW"}


@pytest.mark.parametrize("late", [None, "unavailable", "unknown"])
async def test_sources_that_are_late_after_a_restart(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    now: datetime,
    freezer: FrozenDateTimeFactory,
    entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
    late: str | None,
) -> None:
    """Their earlier readings of the day count as soon as they are ready."""
    sources = {"energy": METER, "heat_output": HEAT, "add_heat": ADD_HEAT}
    hass.config_entries.async_update_entry(entry, options={**entry.options, **sources})
    freezer.move_to(now - timedelta(hours=5))
    pump = HeatPump(hass)
    for hours, meter, heat, add_heat in ((4, 100, 6, 2), (2, 104, 0, 0)):
        freezer.move_to(now - timedelta(hours=hours))
        hass.states.async_set(METER, str(meter), KWH)
        hass.states.async_set(HEAT, str(heat), KW)
        hass.states.async_set(ADD_HEAT, str(add_heat), KW)
    await async_wait_recording_done(hass)
    freezer.move_to(now)
    for entity_id in sources.values():
        if late is None:
            hass.states.async_remove(entity_id)
        else:
            hass.states.async_set(entity_id, late)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data
    assert coordinator.data.cop_today is None
    assert coordinator.data.add_heat_today is None

    freezer.tick(60)
    pump.poll()
    hass.states.async_set(METER, "104", KWH)
    hass.states.async_set(HEAT, "0", KW)
    hass.states.async_set(ADD_HEAT, "0", KW)
    await async_wait_recording_done(hass)
    coordinator._async_tick(now)
    await hass.async_block_till_done(wait_background_tasks=True)
    data = coordinator.data
    assert data.energy_today == 4
    assert data.cop_today == 3.0
    assert data.add_heat_today == 2.0
    assert data.add_heat_energy_today == 4.0
    assert coordinator._monitor.energy_kind == "energy"
    assert coordinator._zones.energy_kind == "energy"
    assert "has no energy or power unit" not in caplog.text


async def test_late_source_without_recorder(
    hass: HomeAssistant,
    pump: HeatPump,
    freezer: FrozenDateTimeFactory,
    entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A wrong unit is reported once. The right one counts from then on."""
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "energy": POWER}
    )
    hass.states.async_set(POWER, "1000", {"unit_of_measurement": "m"})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data
    for unit in ("m", "m", "W"):
        freezer.tick(60)
        pump.poll()
        hass.states.async_set(POWER, "1000", {"unit_of_measurement": unit})
        coordinator._async_tick(dt_util.utcnow())
        await hass.async_block_till_done(wait_background_tasks=True)
    assert coordinator.energy_kind == "power"
    assert coordinator.value("energy") == 1.0
    assert caplog.text.count("has no energy or power unit") == 1
    assert not pump.writes
