"""Who sent a command in Home Assistant, for the change log."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from freezegun.api import FrozenDateTimeFactory
import pytest

from homeassistant.core import Context, HomeAssistant, State
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.nibe_gm.activity import Actor
from custom_components.nibe_gm.callers import CALLS_KEPT, Callers
from custom_components.nibe_gm.const import CALL_RECENT, DOMAIN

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


@pytest.mark.parametrize(
    "target", [f"{START},{START}", f" {START.upper()} , number.other", "all", "ALL"]
)
async def test_every_way_to_name_an_entity(
    hass: HomeAssistant, callers: Callers, target: str
) -> None:
    """Home Assistant carries all of them out, so the sender has to be known."""
    await command(hass, "number.set_value", target, value=-400)
    assert callers.who_changed(state("-400.0"))[0] is Actor.USER


@pytest.mark.parametrize("target", ["none", "nonsense", None, ["all"]])
async def test_a_command_for_nothing(
    hass: HomeAssistant, callers: Callers, target: Any
) -> None:
    """Home Assistant refuses it or does nothing."""
    hass.bus.async_fire(
        "call_service",
        {
            "domain": "number",
            "service": "set_value",
            "service_data": {"entity_id": target, "value": -400},
        },
        context=Context(user_id="somebody"),
    )
    await hass.async_block_till_done()
    assert callers.who_changed(state("-400.0"))[0] is Actor.OUTSIDE


@pytest.mark.parametrize(("sent", "reported"), [(True, "1.0"), (False, "0.0")])
async def test_true_and_false_are_numbers_too(
    hass: HomeAssistant, callers: Callers, sent: bool, reported: str
) -> None:
    """Home Assistant takes them for 1 and 0."""
    await command(hass, "number.set_value", START, value=sent)
    assert callers.who_changed(state(reported))[0] is Actor.USER


@pytest.mark.parametrize("step", [10**400, float("inf"), float("nan"), "x", None])
async def test_an_odd_step_fits_nothing_else(
    hass: HomeAssistant, pump: HeatPump, callers: Callers, step: Any
) -> None:
    """The step comes from outside. It must neither fail nor make everything fit."""
    await command(hass, "number.set_value", START, value=-400)
    other = State(START, "-250.0", {**LIMITS, "step": step})
    assert callers.who_changed(other)[0] is Actor.OUTSIDE


async def test_switching_an_automation_does_not_blame_it(
    hass: HomeAssistant, callers: Callers, freezer: FrozenDateTimeFactory
) -> None:
    """It gets the mark of the command, but it did not run."""
    context = Context(user_id="somebody")
    freezer.tick(60)
    hass.states.async_set(
        "automation.night",
        "off",
        {"friendly_name": "Night", "last_triggered": dt_util.utcnow()},
        context=context,
    )
    assert callers.who(context) == (Actor.USER, None)


async def test_an_automation_that_began_before_us(
    hass: HomeAssistant, now: datetime, freezer: FrozenDateTimeFactory
) -> None:
    """It is still running after a reload of the integration."""
    context = Context()
    began = {"friendly_name": "N" * 500, "last_triggered": now}
    hass.states.async_set("automation.night", "on")
    freezer.tick(60)
    began["last_triggered"] = dt_util.utcnow()
    hass.states.async_set("automation.night", "on", {**began, "current": 1})
    # Its state is written once more at the end.
    freezer.tick(4)
    hass.states.async_set("automation.night", "on", began, context=context)
    who, name = Callers(hass).who(context)
    assert who is Actor.AUTOMATION
    assert name == "N" * 59 + "…"
    # Only turned on or off before, long after its last run
    other = Context(user_id="somebody")
    began["last_triggered"] = now - timedelta(hours=1)
    hass.states.async_set("automation.night", "off", began, context=other)
    assert Callers(hass).who(other) == (Actor.USER, None)


@pytest.mark.parametrize("together", [True, False])
async def test_a_script_in_the_same_command(
    hass: HomeAssistant, callers: Callers, together: bool
) -> None:
    """Starting a script along with a change does not put the change on the script."""
    hass.services.async_register("homeassistant", "turn_on", lambda _call: None)
    context = Context(user_id="somebody")
    own = er.async_get(hass).async_get_or_create("switch", DOMAIN, "automation")
    others = [own.entity_id, "switch.pump", "switch.other"]
    targets = ["script.night", *(others if together else [])]
    await hass.services.async_call(
        "homeassistant", "turn_on", {"entity_id": targets}, True, context
    )
    hass.bus.async_fire("script_started", {"name": "Night"}, context=context)
    await hass.async_block_till_done()
    script = (Actor.AUTOMATION, "Night")
    expected = (Actor.USER, None) if together else script
    assert callers.who(context, own.entity_id) == expected
    assert callers.who(context, "switch.pump") == expected
    # What the script does to something else is its own change.
    assert callers.who(context, START) == script


async def test_a_script_that_goes_on_after_a_reload(
    hass: HomeAssistant, now: datetime, freezer: FrozenDateTimeFactory
) -> None:
    """It still has its name, although its state moves with every step."""
    context = Context(user_id="somebody")
    running = {"friendly_name": "Night", "last_triggered": now, "current": 1}
    hass.states.async_set("script.night", "on", running, context=context)
    freezer.tick(60)
    callers = Callers(hass)
    callers.async_listen()
    for step in ("delay", "call_service"):
        freezer.tick(60)
        moved = {**running, "last_action": step}
        hass.states.async_set("script.night", "on", moved, context=context)
        assert callers.who(context) == (Actor.AUTOMATION, "Night")


async def test_an_automation_that_begins_during_the_setup(
    hass: HomeAssistant, now: datetime, freezer: FrozenDateTimeFactory
) -> None:
    """Reading the recorder takes a while. Nobody is listening until then."""
    callers = Callers(hass)
    freezer.tick(10)
    context = Context()
    hass.states.async_set("automation.night", "on")
    freezer.tick(1)
    began = {"friendly_name": "Night", "last_triggered": dt_util.utcnow()}
    hass.states.async_set("automation.night", "on", began, context=context)
    freezer.tick(20)
    callers.async_listen()
    assert callers.who(context) == (Actor.AUTOMATION, "Night")


async def test_all_except_some(hass: HomeAssistant, callers: Callers) -> None:
    """An entity that is left out of a command gets no sender from it."""
    callers.watched = (START, "number.other")
    await command(
        hass, "number.set_value", "all", value=-400, exclude={"entity_id": [START]}
    )
    assert callers.who_changed(state("-400.0"))[0] is Actor.OUTSIDE
    assert callers.who_changed(state("-400.0", "number.other"))[0] is Actor.USER


async def test_turning_on_a_running_automation_hides_nobody(
    hass: HomeAssistant, now: datetime, freezer: FrozenDateTimeFactory
) -> None:
    """It gets the context of the user, but it is not behind the other change."""
    waiting = {"friendly_name": "Night", "last_triggered": now, "current": 1}
    hass.states.async_set("automation.night", "on", waiting)
    freezer.tick(60)
    callers = Callers(hass)
    callers.async_listen()
    freezer.tick(60)
    context = Context(user_id="somebody")
    hass.bus.async_fire(
        "call_service",
        {
            "domain": "homeassistant",
            "service": "turn_on",
            "service_data": {"entity_id": ["automation.night", "switch.pump"]},
        },
        context=context,
    )
    hass.states.async_set(
        "automation.night", "on", waiting, force_update=True, context=context
    )
    assert callers.who(context, "switch.pump") == (Actor.USER, None)


@pytest.mark.parametrize("script_first", [True, False])
async def test_a_voice_command_for_everything(
    hass: HomeAssistant, callers: Callers, script_first: bool
) -> None:
    """Each entity gets its own command, and one of them starts a real script.

    The script switches something by itself, at the same moment.
    """
    assert await async_setup_component(hass, "homeassistant", {})
    for domain in ("switch", "select"):
        hass.services.async_register(domain, "turn_on", lambda _call: None)
    sequence = [
        {"action": "homeassistant.turn_on", "target": {"entity_id": "select.fan"}}
    ]
    script = {"night": {"alias": "Night", "sequence": sequence}}
    assert await async_setup_component(hass, "script", {"script": script})
    context = Context(user_id=(await hass.auth.async_create_user("Somebody")).id)
    for entity in sorted(["script.night", "switch.pump"], reverse=not script_first):
        await hass.services.async_call(
            "homeassistant", "turn_on", {"entity_id": entity}, True, context
        )
    await hass.async_block_till_done()
    assert callers.who(context, "switch.pump") == (Actor.USER, None)
    assert callers.who(context, "select.fan") == (Actor.AUTOMATION, "Night")
