"""Sliders for stages and thresholds."""

from __future__ import annotations

from itertools import product

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import ServiceValidationError

from custom_components.nibe_gm.const import DEFAULT_OPTIONS
from custom_components.nibe_gm.logic import Settings, stage_errors
from custom_components.nibe_gm.number import NUMBERS

from .conftest import HeatPump
from .test_control import entity_id, press, setup, switch, value


def slider(hass: HomeAssistant, entry: MockConfigEntry, key: str) -> State:
    """Return the state of a slider."""
    state = hass.states.get(entity_id(hass, entry, "number", key))
    assert state is not None
    return state


async def move(
    hass: HomeAssistant, entry: MockConfigEntry, key: str, target: float
) -> None:
    """Move a slider. The number action itself is replaced by the heat pump."""
    entity = hass.data["entity_components"]["number"].get_entity(
        entity_id(hass, entry, "number", key)
    )
    await entity.async_set_native_value(target)
    await hass.async_block_till_done()


async def test_slider_changes_target_but_never_writes(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The target follows at once, the heat pump only at the next check."""
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    assert value(hass, entry, "target") == "-220"
    await move(hass, entry, "stage_mild", -240)
    assert value(hass, entry, "target") == "-240"
    assert slider(hass, entry, "stage_mild").state == "-240"
    assert pump.writes == []
    # No reload, and the form shows the same value.
    assert entry.runtime_data is coordinator
    assert entry.options["stage_mild"] == -240

    await press(hass, entry)
    assert pump.writes == [-240]
    await move(hass, entry, "stage_mild", -200)
    await press(hass, entry)
    assert pump.writes == [-240]
    assert value(hass, entry, "last_result") == "locked"


async def test_neighbors_limit_each_other(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Limits move along even if the calculated data stays the same."""
    await setup(hass, entry)
    assert slider(hass, entry, "stage_warm").attributes["max"] == -230
    await move(hass, entry, "stage_mild", -250)
    assert slider(hass, entry, "stage_warm").attributes["max"] == -260
    assert slider(hass, entry, "stage_cold").attributes["min"] == -240
    await move(hass, entry, "t_low", 2.0)
    assert slider(hass, entry, "t_high").attributes["min"] == 4.0
    assert slider(hass, entry, "hysteresis").attributes["max"] == 1.25
    with pytest.raises(ServiceValidationError):
        await move(hass, entry, "stage_warm", -100)
    assert entry.options["stage_warm"] == -300


def test_every_reachable_position_is_valid() -> None:
    """No slider position leads to a combination the control rejects."""
    for high, low, hysteresis in product(
        (-10, -2.5, 0, 5, 20), (-15, -3, 2, 15), (0.25, 0.75, 1, 3)
    ):
        options = {
            **DEFAULT_OPTIONS,
            "t_high": high,
            "t_low": low,
            "hysteresis": hysteresis,
        }
        if stage_errors(options):
            continue
        settings = Settings.from_options(options)
        for item in NUMBERS:
            minimum, maximum = item.min_fn(settings), item.max_fn(settings)
            assert minimum <= item.value_fn(settings) <= maximum
            for edge in (minimum, maximum):
                assert stage_errors({**options, item.key: edge}) == {}
