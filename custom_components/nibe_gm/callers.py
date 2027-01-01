"""Who sent a command in Home Assistant.

myUplink often reports a change some time later, without saying who made it. So the
commands themselves are noted when they are sent. This only listens.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
import math
from typing import Any

import probatio as vol

from homeassistant.components.automation import (
    ATTR_LAST_TRIGGERED,
    DOMAIN as AUTOMATION_DOMAIN,
    EVENT_AUTOMATION_TRIGGERED,
)
from homeassistant.components.number import (
    ATTR_STEP,
    ATTR_VALUE,
    DOMAIN as NUMBER_DOMAIN,
)
from homeassistant.components.script import (
    DOMAIN as SCRIPT_DOMAIN,
    EVENT_SCRIPT_STARTED,
)
from homeassistant.components.select import ATTR_OPTION
from homeassistant.const import (
    ATTR_DOMAIN,
    ATTR_ENTITY_ID,
    ATTR_NAME,
    ATTR_SERVICE,
    ATTR_SERVICE_DATA,
    ENTITY_MATCH_ALL,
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
from homeassistant.helpers import config_validation as cv, entity_registry as er
from homeassistant.helpers.target import (
    TargetSelection,
    async_extract_excluded_entity_ids,
    async_extract_referenced_entity_ids,
)
from homeassistant.util import dt as dt_util

from .activity import Actor, shortened
from .const import CALL_RECENT, DOMAIN
from .coordinator_data import parse_number

type Who = tuple[Actor, str | None]

# So many runs of automations and scripts are remembered (our own value).
RUNS_KEPT = 1000
# So many commands of one sender wait for their change per entity (our own value).
# Everybody with a login can send them, so there has to be a limit.
CALLS_KEPT = 20
# Commands for several entities at once arrive within this time (our own value).
SAME_COMMAND = timedelta(seconds=1)
NUMBER_DOMAINS = (NUMBER_DOMAIN, "input_number")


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
        nearly = (_number(state.attributes.get(ATTR_STEP)) or 0.0) / 2
        return abs(wanted - value) <= nearly


def _number(value: Any) -> float | None:
    """Return a value as Home Assistant reads it for a number, None if it refuses it."""
    try:
        number = float(value)
    except TypeError, ValueError, OverflowError:
        return None
    return number if math.isfinite(number) else None


def _wanted(domain: str, service: str, data: Mapping[str, Any]) -> str | None:
    """Return the state a command asks for, None if it does not say it.

    Raise an error if Home Assistant refuses the command.
    """
    if service in (SERVICE_TURN_ON, SERVICE_TURN_OFF):
        return STATE_ON if service == SERVICE_TURN_ON else STATE_OFF
    if domain in NUMBER_DOMAINS and ATTR_VALUE in data:
        # Also a long text, or "true" for 1
        if (number := _number(data[ATTR_VALUE])) is None:
            raise ValueError("Not a number")
        return str(number)
    value = data.get(ATTR_VALUE, data.get(ATTR_OPTION))
    if value is None:
        return None
    if len(wanted := str(value)) > MAX_LENGTH_STATE_STATE:
        # It would only fill the memory.
        raise ValueError("Longer than any state")
    return wanted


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
        # Commands by hand that can start a script and change something else at once:
        # their time and the entities that matter here. The script did not change them.
        self._by_hand: dict[str, tuple[datetime, set[str]]] = {}
        self._calls: dict[str, list[Call]] = {}
        self._since = dt_util.utcnow()
        self.watched: Collection[str] = ()
        # The context of our own last command. It is no change by somebody else.
        self.own: Context | None = None

    @callback
    def async_listen(self) -> list[CALLBACK_TYPE]:
        """Start listening. Return what stops it."""
        self._since = dt_util.utcnow()
        listen = self._hass.bus.async_listen
        return [
            listen(EVENT_AUTOMATION_TRIGGERED, self._run_started),
            listen(EVENT_SCRIPT_STARTED, self._run_started),
            listen(EVENT_CALL_SERVICE, self._called),
        ]

    @callback
    def _run_started(self, event: Event) -> None:
        """Remember the name of an automation or script that runs."""
        self._runs[event.context.id] = shortened(str(event.data.get(ATTR_NAME) or ""))
        if len(self._runs) > RUNS_KEPT:
            del self._runs[next(iter(self._runs))]

    @callback
    def _called(self, event: Event) -> None:
        """Remember a command to one of the watched entities."""
        try:
            self._remember(event)
        except AttributeError, TypeError, ValueError, vol.Invalid:
            # Home Assistant refuses such a command itself.
            return

    def _targets(self, domain: str, data: dict[str, Any]) -> set[str]:
        """Return the watched entities of a command.

        The event has the data as it was sent. Home Assistant also takes several
        entities in one text, and capital letters.
        """
        if ATTR_ENTITY_ID in data:
            entities = cv.comp_entity_ids(data[ATTR_ENTITY_ID])
            data = {**data, ATTR_ENTITY_ID: entities}
            if entities == ENTITY_MATCH_ALL and domain != HOMEASSISTANT_DOMAIN:
                return set(self.watched) - async_extract_excluded_entity_ids(
                    self._hass, TargetSelection(data)
                )
        found = async_extract_referenced_entity_ids(self._hass, TargetSelection(data))
        return found.referenced | found.indirectly_referenced

    def _remember(self, event: Event) -> None:
        """Remember a command. Raise an error if Home Assistant refuses it."""
        domain, data = event.data[ATTR_DOMAIN], event.data[ATTR_SERVICE_DATA]
        if domain == HOMEASSISTANT_DOMAIN:
            self._note_by_hand(event.context, self._targets(domain, data))
        possible = {
            entity_id
            for entity_id in self.watched
            if domain in (HOMEASSISTANT_DOMAIN, split_entity_id(entity_id)[0])
        }
        if not possible or event.context is self.own:
            return
        targets = self._targets(domain, data)
        wanted = _wanted(domain, event.data[ATTR_SERVICE], data)
        now = dt_util.utcnow()
        for entity_id in possible & targets:
            who = self.who(event.context, entity_id)
            call = Call(now, who, wanted, event.context.user_id)
            calls = [
                item for item in self._calls.get(entity_id, ()) if item.recent(now)
            ]
            self._calls[entity_id] = _limited([*calls, call])

    def _note_by_hand(self, context: Context, targets: Collection[str]) -> None:
        """Remember what somebody switches by hand, maybe together with a script.

        A voice command sends one command per entity, all at the same moment.
        """
        now = dt_util.utcnow()
        if (known := self._by_hand.get(context.id)) is None:
            if not context.user_id or context.id in self._runs:
                return
            known = self._by_hand[context.id] = (now, set())
            if len(self._by_hand) > RUNS_KEPT:
                del self._by_hand[next(iter(self._by_hand))]
        begun, entities = known
        if now - begun > SAME_COMMAND:
            # By now, it is the script that sends commands.
            return
        registry = er.async_get(self._hass)
        entities.update(
            item
            for item in targets
            if item in self.watched
            or ((entry := registry.async_get(item)) and entry.platform == DOMAIN)
        )

    def who(self, context: Context | None, entity_id: str | None = None) -> Who:
        """Return who is behind a command, and the name of an automation."""
        if context is None:
            return Actor.OUTSIDE, None
        # First of all, because an automation can carry the user who started it.
        if name := self._name(context, entity_id):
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
        if self._name(state.context, state.entity_id) or state.context.user_id:
            return self.who(state.context, state.entity_id)
        return Actor.OUTSIDE, None

    def _name(self, context: Context, entity_id: str | None) -> str | None:
        """Return the name of the automation or script with this context."""
        if (known := self._by_hand.get(context.id)) and entity_id in known[1]:
            return None
        if name := self._runs.get(context.id):
            return name
        # It may have started before this integration.
        for state in self._hass.states.async_all((AUTOMATION_DOMAIN, SCRIPT_DOMAIN)):
            if context.id == state.context.id and self._ran_before(state):
                return shortened(state.name)
        return None

    def _ran_before(self, state: State) -> bool:
        """Return whether an automation or script ran before we were listening.

        Who only turns an automation on or off leaves the same mark, but changes its
        state. A run of an automation only changes its attributes.
        """
        started = state.attributes.get(ATTR_LAST_TRIGGERED)
        return (
            isinstance(started, datetime)
            and started <= self._since
            and (
                state.domain == SCRIPT_DOMAIN or state.last_updated > state.last_changed
            )
        )
