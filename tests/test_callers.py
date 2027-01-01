"""Who sent a command in Home Assistant, for the change log."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from freezegun.api import FrozenDateTimeFactory
import pytest

from homeassistant.core import Context, HomeAssistant, State

from custom_components.nibe_gm.activity import Actor
from custom_components.nibe_gm.callers import CALLS_KEPT, Callers
from custom_components.nibe_gm.const import CALL_RECENT

from .conftest import START, HeatPump

LIMITS = {"min": -1000.0, "max": -30.0}


@pytest.fixture(name="callers")
def callers_fixture(hass: HomeAssistant, now: datetime) -> Callers:
    """Listen to commands for the start value and a switch."""
    callers = Callers(hass)
    callers.watched = (START, "switch.pump", "select.fan")
    callers.async_listen()
    return callers


async def command(
    hass: HomeAssistant, service: str, entity_id: str, **data: Any
) -> None:
    """Send a command like a person on the dashboard."""
    domain, name = service.split(".")
    if not hass.services.has_service(domain, name):
        hass.services.async_register(domain, name, lambda _call: None)
    await hass.services.async_call(
        domain,
        name,
        {"entity_id": entity_id, **data},
        blocking=True,
        context=Context(user_id="somebody"),
    )


def state(value: str, entity_id: str = START) -> State:
    """Return a state that was reported right now, without who made it."""
    return State(entity_id, value, {**LIMITS, "step": 10})


async def test_two_quick_changes_are_both_known(
    hass: HomeAssistant, pump: HeatPump, callers: Callers
) -> None:
    """Both commands were sent before myUplink reported the first change."""
    await command(hass, "number.set_value", START, value=-400)
    await command(hass, "number.set_value", START, value=-250)
    assert callers.who_changed(state("-400.0"))[0] is Actor.USER
    assert callers.who_changed(state("-250.0"))[0] is Actor.USER
    assert callers.who_changed(state("-250.0"))[0] is Actor.OUTSIDE


async def test_command_goes_on_waiting_for_its_change(
    hass: HomeAssistant, pump: HeatPump, callers: Callers
) -> None:
    """A change from outside comes first and is not taken for the command."""
    await command(hass, "number.set_value", START, value=-400)
    assert callers.who_changed(state("-350.0"))[0] is Actor.OUTSIDE
    # Rounded to the steps of the heat pump
    assert callers.who_changed(state("-396.0"))[0] is Actor.USER


async def test_commands_without_a_number(
    hass: HomeAssistant, pump: HeatPump, callers: Callers
) -> None:
    """Switches and selections say what they want, "toggle" does not."""
    pump_switch, fan = "switch.pump", "select.fan"
    await command(hass, "switch.turn_on", pump_switch)
    assert callers.who_changed(state("off", pump_switch))[0] is Actor.OUTSIDE
    assert callers.who_changed(state("on", pump_switch))[0] is Actor.USER
    await command(hass, "switch.toggle", pump_switch)
    assert callers.who_changed(state("off", pump_switch))[0] is Actor.USER
    await command(hass, "select.select_option", fan, option="2")
    assert callers.who_changed(state("unknown", fan))[0] is Actor.OUTSIDE
    await command(hass, "select.select_option", fan, option="High")
    assert callers.who_changed(state("Low", fan))[0] is Actor.OUTSIDE
    assert callers.who_changed(state("High", fan))[0] is Actor.USER


async def test_a_flood_of_commands_is_not_kept(
    hass: HomeAssistant, pump: HeatPump, callers: Callers
) -> None:
    """Everybody with a login can send commands, so neither number nor size grows."""
    # An automation is first, then somebody floods the list.
    hass.services.async_register("number", "set_value", lambda _call: None)
    await hass.services.async_call(
        "number", "set_value", {"entity_id": START, "value": -350}, blocking=True
    )
    for number in range(400, 400 + CALLS_KEPT * 5):
        await command(hass, "number.set_value", START, value=-number)
    assert len(callers._calls[START]) == CALLS_KEPT + 1
    await command(hass, "select.select_option", "select.fan", option="x" * 100_000)
    assert "select.fan" not in callers._calls
    # The command of the automation is still known.
    assert callers.who_changed(state("-350.0"))[0] is Actor.AUTOMATION
    # The first command of the flood is gone, but not who sent it.
    assert callers.who_changed(state("-400.0"))[0] is Actor.USER


async def test_a_flood_after_the_change_does_not_hide_it(
    hass: HomeAssistant,
    pump: HeatPump,
    callers: Callers,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The change came before the flood, but is only looked at after it."""
    await command(hass, "number.set_value", START, value=-400)
    freezer.tick(1)
    changed = state("-400.0")
    for number in range(CALLS_KEPT * 3):
        freezer.tick(1)
        await command(hass, "number.set_value", START, value=-number)
    assert callers.who_changed(changed)[0] is Actor.USER
    # Once the commands are old, a change comes from outside again.
    freezer.tick(CALL_RECENT + timedelta(seconds=1))
    assert callers.who_changed(state("-210.0"))[0] is Actor.OUTSIDE


async def test_a_long_text_can_be_a_number(
    hass: HomeAssistant, pump: HeatPump, callers: Callers
) -> None:
    """Home Assistant carries it out, so its sender has to be known."""
    await command(hass, "number.set_value", START, value="-" + "0" * 10_000 + "400")
    (call,) = callers._calls[START]
    assert call.wanted == "-400.0"
    assert callers.who_changed(state("-400.0"))[0] is Actor.USER
