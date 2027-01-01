"""Who sent a command in Home Assistant.

myUplink often reports a change some time later, without saying who made it. So the
commands themselves are noted when they are sent. This only listens.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

from homeassistant.components.automation import (
    DOMAIN as AUTOMATION_DOMAIN,
    EVENT_AUTOMATION_TRIGGERED,
)
from homeassistant.components.number import ATTR_STEP, ATTR_VALUE
from homeassistant.components.script import (
    DOMAIN as SCRIPT_DOMAIN,
    EVENT_SCRIPT_STARTED,
)
from homeassistant.components.select import ATTR_OPTION
from homeassistant.const import (
    ATTR_DOMAIN,
    ATTR_NAME,
    ATTR_SERVICE,
    ATTR_SERVICE_DATA,
    EVENT_CALL_SERVICE,
    MAX_LENGTH_STATE_STATE,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
)
from homeassistant.core import (
    CALLBACK_TYPE,
    DOMAIN as HOMEASSISTANT_DOMAIN,
    Context,
    Event,
    HomeAssistant,
    State,
    callback,
    split_entity_id,
)
from homeassistant.helpers.target import (
    TargetSelection,
    async_extract_referenced_entity_ids,
)
from homeassistant.util import dt as dt_util

from .activity import Actor
from .const import CALL_RECENT
from .coordinator_data import parse_number

type Who = tuple[Actor, str | None]

# So many runs of automations and scripts are remembered (our own value).
RUNS_KEPT = 1000
# So many commands of one sender wait for their change per entity (our own value).
# Everybody with a login can send them, so there has to be a limit.
CALLS_KEPT = 20


@dataclass(frozen=True, slots=True)
class Call:
    """A command that waits for its change."""

    time: datetime
    who: Who
    # What it asked for, None if the command does not say it, for example "toggle"
    wanted: str | None
    user_id: str | None = None
    # The time of the newest command, if it stands for several
    last: datetime | None = None

    def recent(self, now: datetime) -> bool:
        """Return whether a change at this time can still belong to it."""
        return now - (self.last or self.time) <= CALL_RECENT

    def fits(self, state: State) -> bool | None:
        """Return whether the entity has what was asked for, None if unknown."""
        if self.wanted is None:
            return None
        if self.wanted == state.state:
            return True
        value = parse_number(state)
        try:
            wanted = float(self.wanted)
        except ValueError:
            return False
        if value is None:
            return False
        # The heat pump may round to its own step.
        step = state.attributes.get(ATTR_STEP)
        nearly = step / 2 if isinstance(step, int | float) else 0.0
        return abs(wanted - value) <= nearly


def _wanted(service: str, data: Mapping[str, Any]) -> str | None:
    """Return the state a command asks for, None if it does not say it."""
    if service in (SERVICE_TURN_ON, SERVICE_TURN_OFF):
        return STATE_ON if service == SERVICE_TURN_ON else STATE_OFF
    value = data.get(ATTR_VALUE, data.get(ATTR_OPTION))
    return None if value is None else str(value)


def _limited(calls: list[Call]) -> list[Call]:
    """Limit the commands of the sender of the last one.

    Nobody can push out the commands of others. The oldest two of the same sender
    become one that fits every value, so nobody hides the own change either.
    """
    sender = (calls[-1].who, calls[-1].user_id)
    own = [
        index for index, call in enumerate(calls) if (call.who, call.user_id) == sender
    ]
    if len(own) > CALLS_KEPT:
        first, second = (calls[index] for index in own[:2])
        calls[own[1]] = replace(
            second, time=first.time, wanted=None, last=second.last or second.time
        )
        del calls[own[0]]
    return calls


class Callers:
    """Remembers who sent a command to the watched entities."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Start without any command."""
        self._hass = hass
        # Names of automations and scripts by the ID of the context of their run.
        # A run with a long wait still has the same one at its end.
        self._runs: dict[str, str] = {}
        self._calls: dict[str, list[Call]] = {}
        self.watched: Collection[str] = ()
        # The context of our own last command. It is no change by somebody else.
        self.own: Context | None = None

    @callback
    def async_listen(self) -> list[CALLBACK_TYPE]:
        """Start listening. Return what stops it."""
        listen = self._hass.bus.async_listen
        return [
            listen(EVENT_AUTOMATION_TRIGGERED, self._run_started),
            listen(EVENT_SCRIPT_STARTED, self._run_started),
            listen(EVENT_CALL_SERVICE, self._called),
        ]

    @callback
    def _run_started(self, event: Event) -> None:
        """Remember the name of an automation or script that runs."""
        self._runs[event.context.id] = str(event.data.get(ATTR_NAME) or "")
        if len(self._runs) > RUNS_KEPT:
            del self._runs[next(iter(self._runs))]

    @callback
    def _called(self, event: Event) -> None:
        """Remember a command to one of the watched entities."""
        domain = event.data[ATTR_DOMAIN]
        possible = {
            entity_id
            for entity_id in self.watched
            if domain in (HOMEASSISTANT_DOMAIN, split_entity_id(entity_id)[0])
        }
        if not possible or event.context is self.own:
            return
        try:
            target = async_extract_referenced_entity_ids(
                self._hass, TargetSelection(event.data[ATTR_SERVICE_DATA])
            )
        except AttributeError, TypeError:
            # Home Assistant refuses such a command itself.
            return
        wanted = _wanted(event.data[ATTR_SERVICE], event.data[ATTR_SERVICE_DATA])
        if wanted is not None and len(wanted) > MAX_LENGTH_STATE_STATE:
            # It would only fill the memory. Home Assistant takes a long text for a
            # number too, but refuses everything else.
            try:
                wanted = str(float(wanted))
            except ValueError:
                return
        now = dt_util.utcnow()
        call = Call(now, self.who(event.context), wanted, event.context.user_id)
        for entity_id in possible & (target.referenced | target.indirectly_referenced):
            calls = [
                item for item in self._calls.get(entity_id, ()) if item.recent(now)
            ]
            self._calls[entity_id] = _limited([*calls, call])

    def who(self, context: Context | None) -> Who:
        """Return who is behind a command, and the name of an automation."""
        if context is None:
            return Actor.OUTSIDE, None
        # First of all, because an automation can carry the user who started it.
        if name := self._name(context):
            return Actor.AUTOMATION, name
        return (Actor.USER if context.user_id else Actor.AUTOMATION), None

    def who_changed(self, state: State) -> Who:
        """Return who changed an entity of another integration, as far as known.

        Several commands can wait at the same time. The newest one that asked for
        this value counts, otherwise the newest one that does not say its value. A
        command for another value still waits for its own change.
        """
        calls = self._calls.get(state.entity_id, [])
        for wanted in (True, None):
            for index, call in reversed(list(enumerate(calls))):
                changed = state.last_changed
                if (
                    call.time <= changed
                    and call.recent(changed)
                    and call.fits(state) is wanted
                ):
                    # Later commands are still waiting for their change.
                    self._calls[state.entity_id] = calls[index + 1 :]
                    return call.who
        if self._name(state.context) or state.context.user_id:
            return self.who(state.context)
        return Actor.OUTSIDE, None

    def _name(self, context: Context) -> str | None:
        """Return the name of the automation or script with this context."""
        if name := self._runs.get(context.id):
            return name
        # It may have started before this integration.
        for state in self._hass.states.async_all((AUTOMATION_DOMAIN, SCRIPT_DOMAIN)):
            if context.id == state.context.id:
                return state.name
        return None
