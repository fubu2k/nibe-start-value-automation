"""Takeover of recorded readings on first setup."""

from __future__ import annotations

from datetime import datetime, timedelta

from freezegun.api import FrozenDateTimeFactory
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from homeassistant.components.recorder import Recorder
from homeassistant.core import HomeAssistant

from .conftest import HeatPump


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
