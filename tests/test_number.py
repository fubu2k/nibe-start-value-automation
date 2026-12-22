"""Sliders for stages and thresholds."""

from __future__ import annotations

from itertools import product

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.template import Template

from custom_components.nibe_gm.const import DEFAULT_OPTIONS, DOMAIN
from custom_components.nibe_gm.dashboard_config import async_build_dashboard
from custom_components.nibe_gm.logic import Settings, compute_target, stage_errors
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


async def test_wanted_temperatures(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Each room with a sensor has a slider, and it never moves the heat pump."""
    registry = er.async_get(hass)

    def exists(key: str) -> bool:
        return (
            registry.async_get_entity_id("number", DOMAIN, f"{entry.entry_id}_{key}")
            is not None
        )

    for name, degrees in (("room", "22.3"), ("bath", "21.2")):
        hass.states.async_set(f"sensor.{name}", degrees, {"unit_of_measurement": "°C"})
    await setup(hass, entry)
    assert not exists("room_target")
    assert "Wunschtemperaturen" not in str(async_build_dashboard(hass, entry))

    async def use(**options: str | None) -> None:
        await hass.config_entries.async_unload(entry.entry_id)
        hass.config_entries.async_update_entry(
            entry, options={**entry.options, **options}
        )
        await setup(hass, entry)

    await use(room="sensor.room")
    assert exists("room_target")
    assert not exists("reference_room_target")
    await use(reference_room="sensor.bath")
    await switch(hass, entry, "turn_on")
    target = value(hass, entry, "target")
    await move(hass, entry, "room_target", 24)
    await move(hass, entry, "reference_room_target", 22.5)
    assert entry.options["room_target"] == 24
    assert entry.options["reference_room_target"] == 22.5
    rows = {row["name"]: row for row in entry.runtime_data.data.checks}
    assert rows["Raumtemperatur"]["guide"] == "Wunsch 24,0 °C"
    assert rows["Raumtemperatur"]["icon"] == "⚠️"
    assert value(hass, entry, "target") == target
    assert pump.writes == []
    assert "Wunschtemperaturen" in str(async_build_dashboard(hass, entry))
    await use(reference_room=None)
    assert exists("room_target")
    assert not exists("reference_room_target")


async def test_zones_explained_with_own_numbers(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The example follows the sliders and matches the real decision."""
    await setup(hass, entry)
    note = next(
        card["content"]
        for view in async_build_dashboard(hass, entry)["views"]
        for section in view["sections"]
        for card in section["cards"]
        if "drei Zonen" in card.get("content", "")
    )
    await move(hass, entry, "t_high", 6.0)
    await move(hass, entry, "stage_warm", -310)
    text = Template(note, hass).async_render(parse_result=False)
    assert "**Mild** (über 6 °C): Startwert −310" in text
    assert "erst bei 5,25 °C, zurück erst bei 6,75 °C" in text
    # An imported buffer can have any value: 4.05 must not become 45.
    await move(hass, entry, "t_high", 5.0)
    await move(hass, entry, "hysteresis", 0.95)
    text = Template(note, hass).async_render(parse_result=False)
    assert "erst bei 4,05 °C, zurück erst bei 5,95 °C" in text
    await move(hass, entry, "t_high", 6.0)
    await move(hass, entry, "hysteresis", 0.75)
    settings = entry.runtime_data.settings
    assert compute_target(5.26, -310, settings) == -310
    assert compute_target(5.25, -310, settings) == -220
    assert compute_target(6.74, -220, settings) == -220
    assert compute_target(6.75, -220, settings) == -310
