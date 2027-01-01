"""Checks the start value and writes it. This is the only place that writes."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Collection, Sequence
from dataclasses import replace
from datetime import datetime, timedelta
from functools import partial
import logging
from time import monotonic
from typing import Any

from homeassistant.components.number import (
    ATTR_VALUE,
    DOMAIN as NUMBER_DOMAIN,
    SERVICE_SET_VALUE,
)
from homeassistant.const import (
    ATTR_ENTITY_ID,
)
from homeassistant.core import (
    CALLBACK_TYPE,
    Context,
    Event,
    EventStateChangedData,
    EventStateReportedData,
    State,
    callback,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_state_report_event,
)
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .activity import (
    Actor,
)
from .callers import Callers
from .const import (
    CHANGE_LOG_SIZE,
    CONF_START_VALUE,
    DOMAIN,
    EXTERNAL,
    FOREIGN_MAX,
    FOREIGN_WINDOW,
    ISSUE_FOREIGN,
    ISSUE_SELF_DISABLED,
    LATE_AFTER,
    MEAN_MIN_COVERAGE,
    MEAN_WINDOW,
    SAVE_RETRY,
    STALE_AFTER,
    STORAGE_KEY,
    STORAGE_VERSION,
)
from .coordinator_data import (
    parse_number,
)
from .coordinator_messages import MessagesCoordinator
from .history import (
    stored_time,
)
from .logic import (
    CheckResult,
    Evaluation,
    Settings,
    Snapshot,
    evaluate,
)

# Result in the change log for a change that did not come from this integration

_LOGGER = logging.getLogger(__name__)

# Answers of myUplink that mean "you may not write"
NO_PERMISSION = (401, 403)
# These clear up by themselves, and the command may have arrived anyway.
MAY_HAVE_ARRIVED = (408,)


def refusal(err: BaseException) -> int | None:
    """Return the code if myUplink certainly refused a command, else None.

    With a code from 400 to 499, the command was not carried out. Waiting for a
    confirmation would be pointless. Everything else can still have arrived.
    """
    status = getattr(err.__cause__, "status", None)
    if (
        isinstance(status, int)
        and 400 <= status < 500
        and status not in MAY_HAVE_ARRIVED
    ):
        return status
    return None


class WriteCoordinator(MessagesCoordinator):
    """Decides when the start value is written, writes it and counts every write.

    Changes that somebody else makes to the start value are counted here as well,
    because they wear out the memory of the heat pump too.
    """

    # Code with which myUplink refused the last command
    _refused: int | None = None
    _callers: Callers

    def _active_settings(self, now: datetime) -> Settings:
        """Return the settings with the start value that has its turn this week."""
        raise NotImplementedError

    def _note_activity(
        self, actor: Actor, by: str | None = None, only: Collection[str] | None = None
    ) -> None:
        """Compare the settings with those from before and keep what is new."""
        raise NotImplementedError

    def _is_paused(self, now: datetime) -> bool:
        """Return whether a pause is active."""
        return self.paused_until is not None and now < self.paused_until

    @callback
    def _async_follow_target(self, now: datetime) -> None:
        """Start a check as soon as a new target has settled and may be written.

        This runs every minute. It only starts a check when every safety check
        allows a write, so a write waits for hot water or a defrost by itself.
        """
        if self.uses_forecast and not self._forecast_known:
            # Right after a start, the target could look different for a moment.
            return
        snapshot = self._snapshot(now)
        evaluation = evaluate(snapshot, self._active_settings(now))
        self._settling.update(now, snapshot, evaluation)
        if (
            self._not_before is not None
            and evaluation.target is not None
            and self._settling.target is None
        ):
            # The write that could not be saved is not needed any more. The next
            # time saving fails, it is news again.
            self._not_before = None
            if self.last_result is CheckResult.NOT_SAVED:
                self.last_result = evaluation.result
        if (
            self.enabled
            and not self._is_paused(now)
            and evaluation.result is CheckResult.READY
            and self._settling.over(now, self.settings.settle, evaluation.target)
            and (self._not_before is None or now >= self._not_before)
        ):
            self.async_start_check(by_hand=False)

    @callback
    def async_start_check(self, *, by_hand: bool = True) -> bool:
        """Check in the background. Return False if a check is already running.

        "By hand" skips the wait for a stable target, but no safety check.
        """
        if self._busy:
            return False
        # Our own write would hide a change from outside in this minute. One that
        # arrives late is no change from outside.
        self._follow_foreign_writes(dt_util.utcnow())
        # Set right here so that two triggers in a row cannot both get through.
        self._busy = True
        self._check_task = self.config_entry.async_create_background_task(
            self.hass, self._async_check(by_hand=by_hand), f"{DOMAIN} check"
        )
        return True

    async def _async_check(self, *, by_hand: bool) -> None:
        """Run all safety checks and write if necessary."""
        try:
            if self.uses_forecast:
                await self._async_update_forecast()
            now = dt_util.utcnow()
            # Somebody may have changed the value while the forecast was loading.
            self._count_foreign_write(now)
            # Readings that moved a moment ago must not bring back the old ones.
            self._follow_silence(now)
            snapshot = self._snapshot(now)
            evaluation = evaluate(snapshot, self._active_settings(now))
            self.last_check = now
            self.last_result = evaluation.result
            if evaluation.result is CheckResult.READY:
                if not self.enabled:
                    self.last_result = CheckResult.DISABLED
                elif self._is_paused(now):
                    self.last_result = CheckResult.PAUSED
                elif not by_hand and not self._settling.over(
                    now, self.settings.settle, evaluation.target
                ):
                    # The new forecast changed the target.
                    self.last_result = CheckResult.SETTLING
                else:
                    await self._async_write(snapshot, evaluation, by_hand=by_hand)
            _LOGGER.debug(
                "Check finished: %s (target %s)", self.last_result, evaluation.target
            )
        finally:
            self._finish_check()

    def _changed_since(self, snapshot: Snapshot, target: int) -> CheckResult | None:
        """Look at the heat pump again right before the command goes out.

        Saving the lock takes a moment. Return what speaks against the write now,
        None if every check still allows the same target.
        """
        now = dt_util.utcnow()
        # This write is already locked and counted, so what was before counts.
        again = replace(
            self._snapshot(now),
            last_attempt=snapshot.last_attempt,
            writes_24h=snapshot.writes_24h,
        )
        fresh = evaluate(again, self._active_settings(now))
        if fresh.result is not CheckResult.READY:
            return fresh.result
        # A new value means that somebody else has just written. That one has to be
        # counted first, otherwise there could be three writes within 24 hours.
        # It counts as well if the old value is back already.
        moved = any(
            value is not None and int(value) != snapshot.current
            for state in self._start_reports
            for value in (self._plausible(CONF_START_VALUE, state),)
        )
        if moved or again.current != snapshot.current or fresh.target != target:
            return CheckResult.SETTLING
        return None

    async def _async_write(
        self, snapshot: Snapshot, evaluation: Evaluation, *, by_hand: bool
    ) -> None:
        """Send exactly one write command and wait for the confirmation."""
        target = evaluation.target
        assert target is not None
        # Persist the lock before writing: neither an error nor a crash may
        # lead to a second write within the lock time.
        before = (
            self.last_attempt,
            self._lock_timer,
            self._known_start,
            self._recent_writes,
        )
        self._refused = None
        self.last_attempt = snapshot.now
        self._lock_timer = monotonic()
        self.last_result = CheckResult.WAITING
        self._count_write(snapshot.now)
        # Otherwise the new value would look like a change from outside.
        self._known_start = target
        change: dict[str, Any] = {
            "time": snapshot.now.isoformat(),
            "from": snapshot.current,
            "to": target,
            "outdoor": None if snapshot.mean is None else round(snapshot.mean, 1),
            "forecast": snapshot.forecast_decides,
            "expected": (
                None if snapshot.forecast is None else round(snapshot.forecast, 1)
            ),
            "result": CheckResult.WAITING,
            "by_hand": by_hand,
        }
        self._monitor.log_change(change, CHANGE_LOG_SIZE)
        try:
            await self._store.async_save(self._stored_data())
            saved = await self._async_lock_saved()
        except asyncio.CancelledError:
            # Reloaded in this moment. Nothing was sent, so nothing is counted and
            # the next start does not wait for a confirmation.
            self._undo_write(change, before)
            self.last_result = None
            raise
        # Somebody may have turned the automation off while the lock was saved.
        # From here on, nothing waits any more until the command is out.
        paused = self._is_paused(dt_util.utcnow())
        # The heat pump may have begun a defrost or hot water in the meantime.
        changed = self._changed_since(snapshot, target)
        if not saved or not self.enabled or paused or changed is not None:
            self._undo_write(change, before)
            self.last_result = CheckResult.PAUSED if paused else CheckResult.DISABLED
            if changed is not None and self.enabled and not paused:
                self.last_result = changed
            if saved:
                # The lock and the counter are on the disk, although nothing was sent.
                await self._store.async_save(self._stored_data())
            if not saved:
                self.last_result = CheckResult.NOT_SAVED
                if self._not_before is None:
                    # Only once, not after every try
                    self._send_not_saved()
                self._not_before = dt_util.utcnow() + SAVE_RETRY
            return
        self._not_before = None
        # Shows "waiting". Not called right here: an error in the figures must not
        # come between the saved lock and the command.
        self.hass.loop.call_soon(self.async_refresh_data)

        if await self._async_confirmed(
            target, partial(self._async_set_start_value, target)
        ):
            self._rate_write(CheckResult.CHANGED, change)
            reason = self.texts(
                f"Außentemperatur 6-h-Mittel {self.texts.number(snapshot.mean)} °C",
                "outdoor temperature 6 h average "
                f"{self.texts.number(snapshot.mean)} °C",
            )
            if snapshot.forecast_decides:
                hours = round(self.settings.forecast / timedelta(hours=1))
                reason += self.texts(
                    f", Prognose nächste {hours} h entscheidet: "
                    f"{self.texts.number(snapshot.forecast)} °C",
                    f", forecast for the next {hours} h decides: "
                    f"{self.texts.number(snapshot.forecast)} °C",
                )
            self._send(
                self.texts(
                    "Nibe: Start Verdichter geändert",
                    "Nibe: compressor start value changed",
                ),
                self.texts(
                    f"{snapshot.current} → {target} GM ({reason})",
                    f"{snapshot.current} → {target} DM ({reason})",
                ),
            )
            return

        await self._async_report_failure(target, change)

    def _undo_write(
        self,
        change: dict[str, Any],
        before: tuple[
            datetime | None, float | None, float | None, tuple[datetime, ...]
        ],
    ) -> None:
        """Take a write back that was prepared, but not sent."""
        (
            self.last_attempt,
            self._lock_timer,
            self._known_start,
            self._recent_writes,
        ) = before
        self.writes -= 1
        self._monitor.changes = [
            item for item in self._monitor.changes if item is not change
        ]

    def _rate_write(self, result: CheckResult, change: dict[str, Any] | None) -> None:
        """Remember whether a write was confirmed, also in its log entry."""
        self.errors = 0 if result is CheckResult.CHANGED else self.errors + 1
        if result is CheckResult.CHANGED:
            self._confirmed_at = dt_util.utcnow()
        self.last_result = result
        if change is not None:
            change["result"] = result
            if result is CheckResult.CHANGED:
                self._count_before_arrival(change)
            else:
                # Some sources show the new value at once. That was no late arrival.
                self._start_reports = tuple(
                    state
                    for state in self._start_reports
                    if self._plausible(CONF_START_VALUE, state) != change["to"]
                )

    def _count_before_arrival(self, change: dict[str, Any]) -> None:
        """Count what somebody else changed before our own write arrived.

        Those changes began with the old value, and the first report of our value
        is our own write. What comes after it is counted in the next minute.
        """
        values = [
            self._plausible(CONF_START_VALUE, state) for state in self._start_reports
        ]
        arrived = values.index(change["to"]) if change["to"] in values else len(values)
        before = self._start_reports[:arrived]
        self._start_reports = self._start_reports[arrived:]
        known: float = change["from"]
        for state, value in zip(before, values, strict=False):
            if value is not None and value != known:
                self._log_foreign_write(known, value, state, dt_util.utcnow())
                known = value
        self._known_start = change["to"]

    def _arrived_late(self, value: float) -> bool:
        """End a series of errors once the heat pump reports the value after all.

        myUplink sometimes needs longer than the time for the confirmation. The
        write arrived then, so it must not help to turn the automation off. This
        never writes, and the lock time stays. If the automation has already
        turned itself off, only the change log is corrected.
        """
        change = self._unconfirmed_write()
        if change is None or value != change["to"]:
            return False
        _LOGGER.info("The heat pump confirmed the start value late")
        # After a change from outside, nobody knows for sure whose value it is.
        certain = change is self._untouched_write()
        change["result"] = CheckResult.CHANGED
        self._known_start = change["to"]
        self._confirmed_at = dt_util.utcnow()
        if certain and self.last_result is not CheckResult.SELF_DISABLED:
            self.errors = 0
        if self.last_result is CheckResult.NOT_CONFIRMED:
            self.last_result = CheckResult.CHANGED
        self._save_later()
        return True

    def _last_write(self) -> dict[str, Any] | None:
        """Return the newest own write in the change log."""
        return next(
            (
                item
                for item in reversed(self._monitor.changes)
                if item["result"] != EXTERNAL
            ),
            None,
        )

    def _untouched_write(self) -> dict[str, Any] | None:
        """Return the last write if nobody has changed the value since."""
        change = self._monitor.changes[-1] if self._monitor.changes else None
        return None if change is None or change["result"] == EXTERNAL else change

    def _unconfirmed_write(self) -> dict[str, Any] | None:
        """Return the last own write if it can still arrive late.

        Only for a while, and for a shorter one if somebody changed the value in the
        meantime. Later, the same value rather comes from outside as well.
        """
        change = self._last_write()
        if change is None or change["result"] != CheckResult.NOT_CONFIRMED:
            return None
        age = dt_util.utcnow() - stored_time(change["time"])
        # The write itself may have waited that long for its confirmation.
        limit = self.settings.confirm_timeout + (
            LATE_AFTER if change is self._untouched_write() else STALE_AFTER
        )
        return change if age <= limit else None

    @callback
    def _follow_foreign_writes(self, now: datetime) -> None:
        """Count changes of the start value that somebody else made.

        They wear out the memory of the heat pump just like our own. The app, the
        display, a script or another system can be behind them. This only counts
        and reports, it never writes.
        """
        if not self._busy:
            self._count_foreign_write(now)
        self._async_check_foreign_writes(now)

    @callback
    def _count_last_reports(self) -> None:
        """Count what came in since the last minute, before the data is saved.

        Not during a check: nobody knows yet whose value it is.
        """
        if self._start_reports and not self._busy:
            self._count_foreign_write(dt_util.utcnow())

    @callback
    def _count_foreign_write(self, now: datetime) -> None:
        """Count new start values that are not our own. Not while we are writing.

        Every report counts, not only the value that is there now. Otherwise a value
        that was changed and changed back within a minute would be missed.
        """
        reports, self._start_reports = self._start_reports, ()
        state = self._state(CONF_START_VALUE)
        everything = [item for item in (*reports, state) if item is not None]
        self._give_up_write(everything)
        for report in everything:
            value = self._plausible(CONF_START_VALUE, report)
            if value is None or self._arrived_late(value):
                continue
            if value == self._known_start:
                self._arrived_after_all(value)
                continue
            known = self._known_start
            if known is None:
                self._known_start = value
            elif not self._still_old_value(value, now):
                self._known_start = value
                self._log_foreign_write(known, value, report, now)

    def _arrived_after_all(self, value: float) -> None:
        """Take a write as arrived if the heat pump still has its value much later.

        For example after an outage of many hours. Without this, somebody who sets
        the old value afterwards would look like a write that never arrived, and
        that change would not be counted. The errors stay as they are.
        """
        change = self._untouched_write()
        if (
            change is not None
            and change["result"] == CheckResult.NOT_CONFIRMED
            and value == change["to"]
        ):
            change["result"] = CheckResult.CHANGED
            self._save_later()

    def _give_up_write(self, reports: Sequence[State]) -> None:
        """Go on with the old value if a write never arrived.

        Otherwise somebody who sets the same value later would not be noticed.
        """
        change = self._untouched_write()
        values = (self._plausible(CONF_START_VALUE, state) for state in reports)
        first = next((value for value in values if value is not None), None)
        if (
            change is not None
            and change["result"] == CheckResult.NOT_CONFIRMED
            and self._unconfirmed_write() is None
            and self._known_start == change["to"]
            and first == change["from"]
        ):
            self._known_start = change["from"]

    def _log_foreign_write(
        self, known: float, value: float, state: State, now: datetime
    ) -> None:
        """Count one change from outside and remember who made it."""
        self._count_write(now)
        mean = self._outdoor.mean(now - MEAN_WINDOW, now, MEAN_MIN_COVERAGE)
        actor, by = self._callers.who_changed(state)
        self._monitor.log_change(
            {
                "time": now.isoformat(),
                "from": round(known),
                "to": round(value),
                "outdoor": None if mean is None else round(mean, 1),
                "forecast": False,
                "result": EXTERNAL,
                "actor": actor,
                "by": by,
            },
            CHANGE_LOG_SIZE,
        )
        self._save_later()

    def _still_old_value(self, value: float, now: datetime) -> bool:
        """Return whether myUplink only shows the value from before our write.

        Either the write never arrived, or the cloud is a little behind.
        """
        change = self._untouched_write()
        return (
            change is not None
            and value == change["from"]
            and self._known_start == change["to"]
            and (
                change["result"] == CheckResult.NOT_CONFIRMED
                or (
                    self._confirmed_at is not None
                    and abs(now - self._confirmed_at) <= self.settings.confirm_timeout
                )
            )
        )

    @callback
    def _async_check_foreign_writes(self, now: datetime) -> None:
        """Warn if somebody else changes the start value again and again."""
        recent = sum(
            # One entry can stand for several changes.
            item.get("times", 1)
            for item in self._monitor.changes
            if item["result"] == EXTERNAL
            and now - stored_time(item["time"]) <= FOREIGN_WINDOW
        )
        if not self.enabled or recent < FOREIGN_MAX:
            ir.async_delete_issue(self.hass, DOMAIN, ISSUE_FOREIGN)
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            ISSUE_FOREIGN,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_FOREIGN,
            translation_placeholders={
                "count": str(recent),
                "days": str(FOREIGN_WINDOW.days),
            },
        )

    async def _async_report_failure(
        self, target: int | None, change: dict[str, Any] | None
    ) -> None:
        """Count a write that was not confirmed and stop after too many."""
        self._rate_write(CheckResult.NOT_CONFIRMED, change)
        reported = self._reported_start_value()
        shown = "?" if target is None else str(target)
        max_errors = self.settings.max_errors
        if self.errors < max_errors:
            self._send(
                self.texts(
                    "⚠️ Nibe: GM-Startwert NICHT bestätigt",
                    "⚠️ Nibe: start value NOT confirmed",
                ),
                self.texts(
                    f"Soll {shown} GM, Wärmepumpe meldet weiter {reported}. "
                    f"{self._refused_text()}"
                    f"Fehler {self.errors} von {max_errors}. Kein erneuter Versuch vor "
                    "Ablauf der Sperrzeit – bitte <<in myUplink oder |>>am Display "
                    "prüfen.",
                    f"Target {shown} DM, the heat pump still reports "
                    f"{reported}. {self._refused_text()}"
                    f"Error {self.errors} of {max_errors}. No new "
                    "attempt before the lock time is over."
                    " Please check <<myUplink or |>>the display.",
                ),
            )
            return

        self._turn_off_after_errors(target)
        await self._store.async_save(self._stored_data())

    @callback
    def _resume_interrupted_write(self) -> None:
        """Go on waiting for a confirmation if a restart came in between.

        Otherwise repeated errors would go unnoticed if a restart always came
        first. The readings of myUplink need a moment after a start.
        """
        if self.last_result is not CheckResult.WAITING:
            return
        self._busy = True
        self._check_task = self.config_entry.async_create_background_task(
            self.hass, self._async_resume_write(), f"{DOMAIN} confirmation"
        )

    async def _async_resume_write(self) -> None:
        """Wait for the confirmation of a write from before the restart."""
        try:
            change = self._last_write()
            # The entry of this write may have been damaged and left out.
            if change is not None and (
                self.last_attempt is None
                or change["result"] != CheckResult.WAITING
                or change["time"] != self.last_attempt.isoformat()
            ):
                change = None
            target = None if change is None else int(change["to"])
            if await self._async_confirmed(target):
                self._rate_write(CheckResult.CHANGED, change)
            else:
                await self._async_report_failure(target, change)
        finally:
            self._finish_check()

    @callback
    def _finish_check(self) -> None:
        """Allow the next check and save the result."""
        self._busy = False
        self._save_later()
        # Everybody with a login can press "Check now" again and again.
        self._refresh.async_schedule_call()

    async def _async_lock_saved(self) -> bool:
        """Return whether the lock time is really in the storage.

        The storage only logs an error if it cannot save, for example because the
        disk is full. Then a restart would forget the lock.
        """
        store: Store[dict[str, Any]] = Store(self.hass, STORAGE_VERSION, STORAGE_KEY)
        try:
            stored = await store.async_load()
        except (HomeAssistantError, OSError) as err:
            _LOGGER.debug("Cannot read the stored data: %s", err)
            return False
        assert self.last_attempt is not None
        return (
            isinstance(stored, dict)
            and stored.get("last_attempt") == self.last_attempt.isoformat()
        )

    def _reported_start_value(self) -> str:
        """Return what the heat pump reports as start value, for messages."""
        state = self._state(CONF_START_VALUE)
        if state is None:
            return self.texts("nichts", "nothing")
        number = parse_number(state)
        if number is None:
            # Never the text itself. It comes from outside, and nobody checked it.
            return self.texts("keine Zahl", "no number")
        # "-300" instead of "-300.0", which reads wrong in German.
        return f"{number:.0f}"

    def _refused_text(self) -> str:
        """Say why myUplink refused the command, or nothing if it did not."""
        if self._refused is None:
            return ""
        if self._refused in NO_PERMISSION:
            return self.texts(
                "myUplink hat den Befehl abgelehnt: Schreiben ist nicht erlaubt. "
                "Prüfe, ob myUplink Premium („Manage“) noch aktiv ist. ",
                "myUplink refused the command: writing is not allowed. Check whether "
                "myUplink Premium (“Manage”) is still active. ",
            )
        return self.texts(
            f"myUplink hat den Befehl abgelehnt (Code {self._refused}). ",
            f"myUplink refused the command (code {self._refused}). ",
        )

    def _turn_off_after_errors(self, target: int | None) -> None:
        """Turn the automation off after repeated errors and report it."""
        reported = self._reported_start_value()
        shown = "?" if target is None else str(target)
        self.enabled = False
        self._note_activity(Actor.ITSELF)
        self.last_result = CheckResult.SELF_DISABLED
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            ISSUE_SELF_DISABLED,
            is_fixable=False,
            is_persistent=True,
            severity=ir.IssueSeverity.ERROR,
            translation_key=ISSUE_SELF_DISABLED,
            translation_placeholders={
                "errors": str(self.errors),
                "target": shown,
                "reported": reported,
            },
        )
        self._send(
            self.texts(
                "⛔ Nibe: GM-Automatik deaktiviert", "⛔ Nibe: automation turned off"
            ),
            self.texts(
                f"{self.errors} Schreibfehler in Folge (Soll {shown} GM, Wärmepumpe "
                f"meldet {reported}). Die Automatik hat sich selbst "
                f"abgeschaltet. {self._refused_text()}Bitte "
                "<<myUplink/|>>Display prüfen und danach von Hand wieder einschalten.",
                f"{self.errors} write errors in a row (target {shown} DM, the "
                f"heat pump reports {reported}). The automation turned itself "
                f"off. {self._refused_text()}Please "
                "check <<myUplink or |>>the display and then turn it on again by hand.",
            ),
        )

    async def _async_set_start_value(self, target: int) -> None:
        """Send the write command. This is the only place that writes."""
        self._callers.own = context = Context()
        try:
            await self.hass.services.async_call(
                NUMBER_DOMAIN,
                SERVICE_SET_VALUE,
                {
                    ATTR_ENTITY_ID: self.entities[CONF_START_VALUE],
                    ATTR_VALUE: target,
                },
                blocking=True,
                context=context,
            )
        except Exception as err:  # noqa: BLE001
            # Whatever went wrong in the cloud integration: the command may have
            # arrived anyway, so keep waiting. A missing confirmation is counted
            # as an error afterwards.
            _LOGGER.warning("Writing the start value failed: %s", err)
            self._refused = refusal(err)

    async def _async_confirmed(
        self, target: int | None, command: Callable[[], Awaitable[None]] | None = None
    ) -> bool:
        """Run the command, if any, and wait until the heat pump reports the target.

        Without a known target, nothing can confirm it. If myUplink refused the
        command, nothing will. Some sources show the target before the heat pump has
        confirmed it. There, only a report after the command counts.
        """
        entity_id = self.entities[CONF_START_VALUE]
        confirmed = asyncio.Event()
        too_early = self._confirms_at_once
        listening = not too_early

        @callback
        def check_state(
            event: Event[EventStateChangedData] | Event[EventStateReportedData],
        ) -> None:
            """Compare the reported value with the target."""
            reported = parse_number(event.data["new_state"])
            if listening and reported is not None and reported == target:
                confirmed.set()

        unsubscribe: list[CALLBACK_TYPE] = [
            async_track_state_change_event(self.hass, entity_id, check_state),
            async_track_state_report_event(self.hass, entity_id, check_state),
        ]
        try:
            async with asyncio.timeout(self.settings.confirm_timeout.total_seconds()):
                if command is not None:
                    await command()
                    if self._refused is not None:
                        return False
                listening = True
                if (
                    too_early
                    or target is None
                    or self.number(CONF_START_VALUE) != target
                ):
                    await confirmed.wait()
        except TimeoutError:
            return False
        finally:
            for stop in unsubscribe:
                stop()
        return True
