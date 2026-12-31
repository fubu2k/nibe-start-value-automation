"""Who sent a command in Home Assistant.

myUplink often reports a change some time later, without saying who made it. So the
commands themselves are noted when they are sent. This only listens.
"""

from __future__ import annotations

from collections.abc import Collection
from datetime import datetime

from homeassistant.components.automation import (
    DOMAIN as AUTOMATION_DOMAIN,
    EVENT_AUTOMATION_TRIGGERED,
)
from homeassistant.components.script import (
    DOMAIN as SCRIPT_DOMAIN,
    EVENT_SCRIPT_STARTED,
)
from homeassistant.const import (
    ATTR_DOMAIN,
    ATTR_NAME,
    ATTR_SERVICE_DATA,
    EVENT_CALL_SERVICE,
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

type Who = tuple[Actor, str | None]

# So many runs of automations and scripts are remembered (our own value).
RUNS_KEPT = 1000


class Callers:
    """Remembers who sent a command to the watched entities."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Start without any command."""
        self._hass = hass
        # Names of automations and scripts by the ID of the context of their run.
        # A run with a long wait still has the same one at its end.
        self._runs: dict[str, str] = {}
        self._calls: dict[str, list[tuple[datetime, Who]]] = {}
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
        now = dt_util.utcnow()
        for entity_id in possible & (target.referenced | target.indirectly_referenced):
            calls = [
                call
                for call in self._calls.get(entity_id, ())
                if now - call[0] <= CALL_RECENT
            ]
            self._calls[entity_id] = [*calls, (now, self.who(event.context))]

    def who(self, context: Context | None) -> Who:
        """Return who is behind a command, and the name of an automation."""
        if context is None:
            return Actor.OUTSIDE, None
        # First of all, because an automation can carry the user who started it.
        if name := self._name(context):
            return Actor.AUTOMATION, name
        return (Actor.USER if context.user_id else Actor.AUTOMATION), None

    def who_changed(self, state: State) -> Who:
        """Return who changed an entity of another integration, as far as known."""
        calls = self._calls.pop(state.entity_id, [])
        for time, who in reversed(calls):
            if time <= state.last_changed:
                if state.last_changed - time <= CALL_RECENT:
                    # Later commands are still waiting for their change.
                    self._calls[state.entity_id] = [
                        call for call in calls if call[0] > time
                    ]
                    return who
                break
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
