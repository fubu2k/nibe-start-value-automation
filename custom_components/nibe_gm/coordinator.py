"""Puts everything together: settings, stored data, the check every minute, values."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Collection, Coroutine
from dataclasses import replace
from datetime import datetime, timedelta
from functools import partial
import logging
from pathlib import Path
from time import monotonic
from typing import Any, override

from homeassistant.components.automation import (
    automations_with_entity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_UNIT_OF_MEASUREMENT,
    EVENT_HOMEASSISTANT_STOP,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import (
    Context,
    Event,
    EventStateChangedData,
    State,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er, issue_registry as ir
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.util import dt as dt_util

from .activity import (
    COMPARE,
    ENABLED,
    PAUSE,
    SETTINGS,
    ActivityLog,
    Actor,
    history_rows,
)
from .callers import Callers
from .compare import (
    CompareZone,
    Comparison,
    compare,
    describe,
    fits,
)
from .const import (
    CONF_ADD_HEAT,
    CONF_ALARM_COUNT,
    CONF_BLOCK,
    CONF_COMPARE_VALUE,
    CONF_COMPRESSOR_STATUS,
    CONF_COOLING_ENERGY,
    CONF_COOLING_START,
    CONF_DEFROST,
    CONF_DEGREE_MINUTES,
    CONF_ENERGY,
    CONF_FREQUENCY,
    CONF_HOT_WATER_CHARGING,
    CONF_HOT_WATER_TOP,
    CONF_INITIAL_WRITES,
    CONF_LEGIONELLA,
    CONF_LOG_ENTITIES,
    CONF_NUMBER_OF_STARTS,
    CONF_OUTDOOR,
    CONF_PRIORITY,
    CONF_ROOM,
    CONF_STAGE_COLD,
    CONF_STAGE_MILD,
    CONF_STAGE_WARM,
    CONF_START_VALUE,
    CONF_USE_FORECAST,
    COOLING_SETTINGS,
    DATA_AGE_STEP,
    DEFAULT_OPTIONS,
    DOMAIN,
    FREQUENCY_VERY_HIGH,
    FREQUENCY_WINDOW,
    GAP_AFTER,
    GAP_RECENT,
    ISSUE_CONFLICT,
    ISSUE_SELF_DISABLED,
    LONG_OUTAGE,
    MOVING_IDS,
    PAUSE_DAYS,
    PAUSE_OFF,
    REFERENCE_ROOM_COVERAGE,
    REFERENCE_ROOM_WINDOW,
    REPORTS_MAX,
    SETTING_DOMAINS,
    SHORT_OUTAGE,
    STAGE_STEP,
    STALE_AFTER,
    STARTS_WINDOW,
    UNIT_SETTLE,
    UPDATE_INTERVAL,
    VIEW_AUTO,
    WRITES_KEPT,
    WRITES_MAX,
    WRITES_PER_DAY,
    ZONES_SAVE_INTERVAL,
)
from .cooling import (
    PRIORITY_HEATING,
    PRIORITY_HOT_WATER,
    CoolingSeason,
    cooling_view,
    valid_view,
)
from .cooling_schedule import CoolingSchedule
from .coordinator_base import LOCK_PASSED_MAX
from .coordinator_data import (
    DecisionBasis,
    Monitoring,
    NibeGmData,
    sensor_code,
)
from .coordinator_write import WriteCoordinator
from .history import (
    DEFROST_ON,
    SAME_REPORT,
    CompressorTracker,
    DayTotals,
    KeptCounter,
    StartKind,
    compressor_day,
    energy_between,
    frequency_mean_max,
    heat_and_electricity,
    hours_above_zero,
    restore_items,
    stored_number,
    stored_time,
)
from .logic import (
    NO_READINGS,
    CheckResult,
    Settings,
    Settling,
    Snapshot,
    between_steps,
    evaluate,
    repaired,
    stage_errors,
)
from .monitor import (
    Monitor,
    band_of,
)
from .ratings import (
    DAYS_PER_YEAR,
    Values as RatingValues,
    checks as rate_checks,
    curve_advice,
    long_outage,
    summary as build_summary,
)
from .zones import ZoneEvaluation

COMPARED_KEYS = (
    CONF_STAGE_WARM,
    CONF_STAGE_MILD,
    CONF_STAGE_COLD,
    CONF_COMPARE_VALUE,
)


_LOGGER = logging.getLogger(__name__)


type NibeGmConfigEntry = ConfigEntry[NibeGmCoordinator]


def worth_keeping(stored: dict[str, Any], initial: int) -> bool:
    """Return whether the lock or the counter of writes says something.

    Changes from outside are counted without a write of our own. "initial" is what
    the user entered at the setup.
    """
    writes = stored.get("writes")
    return stored.get("last_attempt", "") is not None or (
        writes is not None and writes != initial
    )


def kept_after_removal(stored: dict[str, Any]) -> dict[str, Any]:
    """Return what stays in the storage without the integration.

    Only the last write and the counter. The automation is off after a new setup.
    """
    return {
        "enabled": False,
        "errors": 0,
        "writes": stored.get("writes"),
        # Damaged data locks and turns the automation off after a new setup.
        "last_attempt": stored.get("last_attempt", "damaged"),
        "lock_passed": stored.get("lock_passed"),
        "recent_writes": stored.get("recent_writes"),
        "last_check": None,
        "last_result": None,
        "pause": PAUSE_OFF,
    }


class NibeGmCoordinator(WriteCoordinator):
    """Holds all state of the start value automation."""

    @override
    async def _async_setup(self) -> None:
        """Load stored data, read the recorder and start the listeners."""
        self._activity = ActivityLog()
        self._callers = Callers(self.hass)
        self._kept = KeptCounter()
        self._totals = DayTotals()
        stored = await self._store.async_load()
        if stored is None and await self.hass.async_add_executor_job(
            self._file_was_damaged
        ):
            # Nobody knows when the last write was, so the lock starts now.
            stored = {}
        if stored is None:
            self.writes = int(self.config_entry.data.get(CONF_INITIAL_WRITES, 0))
        else:
            self._restore(stored if isinstance(stored, dict) else {})
        self._unfilled = frozenset({"tracker", "zones", "monitor"}).difference(
            stored if isinstance(stored, dict) else ()
        )
        # Not before the data was restored, or it would be overwritten.
        self.config_entry.async_on_unload(self._close_after_failure)

        if self.evaluates_cooling:
            self._schedule.configure(
                longest=self.settings.cooling_hours_max,
                night=self.settings.cooling_at_night,
                sun_source=self.pv_surplus,
            )

        await self._async_setup_notifications()
        self._use_units(self._new_units())

        self._note_downtime()
        for key, (target, keep) in self._histories.items():
            recorded = await self._async_recorded(key, keep)
            self._fill(key, target, recorded)
            self._forget_unrecorded(key, recorded)
        if stored is None or self._tracker.classified_since is None:
            # Data of version 1.4 and older has no kinds for recorded starts.
            await self._async_seed_tracker()
        self._zones.energy_kind = self.energy_kind
        self._monitor.energy_kind = self.energy_kind
        seed_zones = self.evaluates_zones and (
            stored is None or "zones" not in stored or not self._same_zone_sources()
        )
        # The monitor keeps months. It is only filled once, never replaced.
        seed_monitor = stored is None or "monitor" not in stored
        seed_bands = self._monitor.bands_missing
        if seed_zones or seed_monitor or seed_bands:
            await self._async_seed_history(
                zones=seed_zones, monitor=seed_monitor, bands=seed_bands
            )
        self._unfilled = frozenset()

        self._monitor.set_charging_source(self.entities.get(CONF_HOT_WATER_CHARGING))
        self._monitor.set_energy_source(self.entities.get(CONF_ENERGY))
        self._monitor.set_cold_source(self.cooling_sources.get(CONF_COOLING_ENERGY))

        now = dt_util.utcnow()
        for key in self.entities:
            self._process(key, None, self._state(key), now)
        self._async_start_listeners()
        # Settings only change without us if somebody saved a form. That reloads the
        # integration.
        self._note_activity(Actor.FORM, only=(*SETTINGS, COMPARE))
        self._note_entities()
        self._resume_interrupted_write()

    @callback
    def _async_start_listeners(self) -> None:
        """Follow the readings and the clock."""
        entry = self.config_entry
        entry.async_on_unload(self._refresh.async_shutdown)
        entry.async_on_unload(self._save_now.async_shutdown)
        for stop in self._callers.async_listen():
            entry.async_on_unload(stop)
        keys = self._listened()

        @callback
        def state_changed(event: Event[EventStateChangedData]) -> None:
            """Process a new reading."""
            new_state = event.data["new_state"]
            timestamp = new_state.last_updated if new_state else dt_util.utcnow()
            affected = keys[event.data["entity_id"]]
            if (
                CONF_START_VALUE in affected
                and new_state is not None
                and self._plausible(CONF_START_VALUE, new_state) is not None
            ):
                self._start_reports = (*self._start_reports, new_state)[-REPORTS_MAX:]
            if self.evaluates_cooling and CONF_NUMBER_OF_STARTS in affected:
                # The kind of a start depends on whether a cooling run is going
                # on. The recalculation that finds out may still be waiting.
                now = dt_util.utcnow()
                self._cooling(now, self._snapshot(now))
            for key in affected:
                self._process(key, event.data["old_state"], new_state, timestamp)
            self._refresh.async_schedule_call()

        entry.async_on_unload(
            async_track_state_change_event(self.hass, list(keys), state_changed)
        )
        entry.async_on_unload(
            async_track_time_interval(
                self.hass, self._async_tick, UPDATE_INTERVAL, cancel_on_shutdown=True
            )
        )

        @callback
        def stopping(_: Event) -> None:
            """Save when Home Assistant stops. It does not unload the integration."""
            self._count_last_reports()
            self._save_now.async_shutdown()
            self._save_later(0)

        entry.async_on_unload(
            self.hass.bus.async_listen(EVENT_HOMEASSISTANT_STOP, stopping)
        )

    def _listened(self) -> dict[str, list[str]]:
        """Return the keys per entity whose state changes are followed.

        One sensor can serve several purposes, for example room and outdoor.
        """
        keys: dict[str, list[str]] = {}
        for key, entity_id in self.entities.items():
            keys.setdefault(entity_id, []).append(key)
        if self.evaluates_cooling and (
            start_cooling := self.cooling_sources.get(CONF_COOLING_START)
        ):
            keys.setdefault(start_cooling, []).append(CONF_COOLING_START)
        for key, entity_id in self.dew_sources.items():
            keys.setdefault(entity_id, []).append(key)
        return keys

    @callback
    def _close_after_failure(self) -> Coroutine[Any, Any, None] | None:
        """Close if the setup failed. Home Assistant does not unload it then.

        Otherwise, a late save could overwrite the data of the next try.
        """
        return None if self._closed else self.async_close()

    async def async_close(self) -> None:
        """Stop a running check and save the data when the entry is unloaded."""
        # The listeners still run while the data is saved.
        self._closed = True
        self._count_last_reports()
        if self._check_task is not None and not self._check_task.done():
            self._check_task.cancel()
            await asyncio.wait([self._check_task])
            if self.last_result is not CheckResult.WAITING:
                # Nothing was sent, so what came in during the check counts now.
                # Otherwise it is stored until the confirmation is clear.
                self._count_last_reports()
        if self._script is not None:
            await self._script.async_stop()
        # Saving right away also drops a pending delayed save. Otherwise it
        # could overwrite the data of the next instance after a reload.
        await self._store.async_save(self._stored_data())

    def _restore(self, stored: dict[str, Any]) -> None:
        """Take over stored data. Damaged parts never lead to a write."""
        self._restore_control(stored)
        self._restore_lock_timer(stored)
        self._saved_at = self._restore_part(
            # This key is missing in data stored before version 1.21.
            stored.get("saved"),
            lambda saved: None if saved is None else stored_time(saved),
            lambda: None,
        )
        downtimes = stored.get("downtimes")
        self._downtimes = tuple(
            restore_items(
                "downtimes",
                downtimes if isinstance(downtimes, list) else [],
                lambda item: (stored_time(item[0]), stored_time(item[1])),
            )
        )
        self._restore_silence(stored.get("silence"))
        # This key is missing in data stored before version 1.22.1.
        self._second_left = stored.get("second_left") is True
        # Without a tracker, the starts are counted again from the recorder.
        if "tracker" in stored:
            self._tracker = self._restore_part(
                stored["tracker"], CompressorTracker.from_dict, CompressorTracker
            )
        # These keys are missing in data stored before version 1.19.
        self._comparison = self._restore_part(
            stored.get("comparison", {}), Comparison.from_dict, lambda: None
        )
        self._compared = self._restore_part(
            stored.get("compared", {}), Comparison.from_dict, lambda: None
        )
        self._drop_unfit_comparison()
        # This key is missing in data stored before version 1.21.
        self._restore_alerts(stored.get("alerts"))
        # This key is missing in data stored before version 1.22.
        self._known_start = self._restore_part(
            stored.get("known_start"), self._stored_start_value, lambda: None
        )
        # These keys are missing in data stored before version 1.32.
        self._start_reports = self._restore_part(
            stored.get("start_reports"), self._stored_reports, tuple
        )
        if "totals" in stored:
            self._totals = self._restore_part(
                stored["totals"], DayTotals.from_dict, DayTotals
            )
        self._confirmed_at = self._restore_part(
            stored.get("confirmed_at"),
            lambda moment: None if moment is None else stored_time(moment),
            lambda: None,
        )
        # This key is missing in data stored before version 1.31.
        if "activity" in stored:
            self._activity = self._restore_part(
                stored["activity"], ActivityLog.from_dict, ActivityLog
            )
        # This key is missing in data stored before version 1.18.
        if "settling" in stored:
            self._settling = self._restore_part(
                stored["settling"],
                partial(Settling.from_dict, now=dt_util.utcnow()),
                Settling,
            )
        if "zones" in stored:
            self._zones = self._restore_part(
                stored["zones"], ZoneEvaluation.from_dict, ZoneEvaluation
            )
        if "monitor" in stored:
            self._monitor = self._restore_part(
                stored["monitor"], Monitor.from_dict, Monitor
            )
        self._restore_recent_writes(stored)
        # This key is missing in data stored before version 1.17.
        cooling = stored.get("cooling")
        if isinstance(cooling, dict):
            self._season = CoolingSeason.from_dict(cooling.get("season"))
            self.view = valid_view(cooling.get("view"))
            self._schedule = CoolingSchedule.from_dict(cooling.get("schedule"))

    def _restore_recent_writes(self, stored: dict[str, Any]) -> None:
        """Take over the writes of the last 24 hours.

        Before version 1.30, only the change log knew them. If the list is damaged,
        nothing is written for 24 hours.
        """
        now = dt_util.utcnow()
        if "last_attempt" not in stored:
            # The file was damaged, so nobody knows about any write.
            self._recent_writes = (now,) * WRITES_PER_DAY
            return
        data = stored.get("recent_writes")
        if data is None:
            self._recent_writes = tuple(
                stored_time(item["time"]) for item in self._monitor.changes
            )
            if self.last_attempt is not None and not self._recent_writes:
                self._recent_writes = (self.last_attempt,)
            return
        try:
            # The newest are at the end. Older versions did not limit the list.
            self._recent_writes = tuple(
                stored_time(item) for item in list(data)[-WRITES_KEPT:]
            )
        except TypeError, ValueError:
            _LOGGER.warning("The stored times of the last writes are damaged")
            self._recent_writes = (now,) * WRITES_PER_DAY

    @staticmethod
    def _restore_part[T](
        data: Any, restore: Callable[[Any], T], empty: Callable[[], T]
    ) -> T:
        """Restore one evaluation or start it again if the data is unusable."""
        try:
            return restore(data)
        except AttributeError, LookupError, TypeError, ValueError, OverflowError:
            _LOGGER.warning("Stored data is damaged, an evaluation starts again")
            return empty()

    def _stored_start_value(self, data: Any) -> float | None:
        """Return the last known start value if it belongs to this heat pump."""
        if data is None:
            return None
        source, value = data
        if value is None or source != self.entities[CONF_START_VALUE]:
            return None
        return stored_number(value)

    def _stored_reports(self, data: Any) -> tuple[State, ...]:
        """Return the start values that nobody has looked at before the restart."""
        if data is None:
            return ()
        source, reports = data
        if source != self.entities[CONF_START_VALUE]:
            return ()
        result = []
        for value, moment in reports:
            time = stored_time(moment)
            result.append(
                State(
                    source,
                    str(stored_number(value)),
                    last_changed=time,
                    last_updated=time,
                )
            )
        return tuple(result[-REPORTS_MAX:])

    def _restore_control(self, stored: dict[str, Any]) -> None:
        """Take over the state of the automation.

        If something is unreadable, the automation stays off and the lock time
        starts now. So damaged data can only prevent a write, never cause one.
        """
        damaged: list[str] = []

        def count(key: str, fallback: int) -> int:
            """Return a stored counter."""
            try:
                return abs(int(stored_number(stored.get(key), WRITES_MAX)))
            except ValueError:
                damaged.append(key)
                return fallback

        def moment(key: str) -> datetime | None:
            """Return a stored time, None if there was none or it is damaged."""
            value = stored.get(key)
            if value is None and (key in stored or key == "paused_until"):
                return None
            try:
                return stored_time(value or "")
            except TypeError, ValueError:
                damaged.append(key)
                return None

        now = dt_util.utcnow()
        self.errors = count("errors", 0)
        initial = int(self.config_entry.data.get(CONF_INITIAL_WRITES, 0))
        # A new setup can start with a higher number than the kept one.
        self.writes = max(count("writes", initial), initial)
        self.last_attempt = moment("last_attempt")
        if "last_attempt" in damaged:
            self.last_attempt = now
            self._lock_timer = monotonic()
        # These keys are missing in data stored before version 1.2.
        self.paused_until = moment("paused_until")
        self.pause = stored.get("pause", PAUSE_OFF)
        if self.pause not in (PAUSE_OFF, *PAUSE_DAYS):
            self._clear_pause()
            damaged.append("pause")
        if not isinstance(stored.get("enabled"), bool):
            damaged.append("enabled")
        self.enabled = stored.get("enabled") is True and not damaged
        if damaged:
            _LOGGER.warning(
                "Stored data is damaged (%s). The automation is off now, please "
                "turn it on again",
                ", ".join(damaged),
            )
        # Only shown, so damaged values have no consequence.
        self.last_check = moment("last_check")
        result = stored.get("last_result")
        self.last_result = CheckResult(result) if result in list(CheckResult) else None

    def _file_was_damaged(self) -> bool:
        """Return whether Home Assistant put a damaged file aside. Runs in a thread."""
        path = Path(self._store.path)
        return any(path.parent.glob(f"{path.name}.corrupt.*"))

    def _restore_lock_timer(self, stored: dict[str, Any]) -> None:
        """Go on with the timer of the lock after a restart of Home Assistant."""
        # This key is missing in data stored before version 1.20.
        passed = stored.get("lock_passed")
        if self._lock_timer is not None or passed is None:
            return
        try:
            seconds = stored_number(passed, LOCK_PASSED_MAX)
        except ValueError:
            seconds = 0.0
        self._lock_timer = monotonic() - max(seconds, 0.0)

    @override
    @callback
    def _stored_data(self) -> dict[str, Any]:
        """Return everything that has to survive a restart."""
        data = {
            "enabled": self.enabled,
            "errors": self.errors,
            "writes": self.writes,
            "last_attempt": (
                self.last_attempt.isoformat() if self.last_attempt else None
            ),
            "lock_passed": self._lock_passed,
            "recent_writes": [
                moment.isoformat() for moment in self._writes_24h(dt_util.utcnow())
            ],
            "last_check": self.last_check.isoformat() if self.last_check else None,
            "last_result": self.last_result,
            "tracker": self._tracker.as_dict(),
            "settling": self._settling.as_dict(),
            "saved": dt_util.utcnow().isoformat(),
            "downtimes": [
                [begin.isoformat(), end.isoformat()] for begin, end in self._downtimes
            ],
            "silence": self._silence_as_dict(),
            "comparison": self._comparison.as_dict() if self._comparison else {},
            "compared": self._compared.as_dict() if self._compared else {},
            "second_left": self._second_left,
            "alerts": self._alerts_as_dict(),
            # With its source, because another heat pump has another value
            "known_start": [self.entities[CONF_START_VALUE], self._known_start],
            # What came in while a write waits for its confirmation
            "start_reports": [
                self.entities[CONF_START_VALUE],
                [
                    [self._plausible(CONF_START_VALUE, state), str(state.last_changed)]
                    for state in self._start_reports
                ],
            ],
            "confirmed_at": (
                self._confirmed_at.isoformat() if self._confirmed_at else None
            ),
            "totals": self._totals.as_dict(),
            "activity": self._activity.as_dict(),
            "pause": self.pause,
            "paused_until": (
                self.paused_until.isoformat() if self.paused_until else None
            ),
        }
        # Without the key, the evaluation is filled from the recorder once it is
        # switched on.
        if self.evaluates_zones or self._zones.buckets:
            data["zones"] = self._zones.as_dict()
        data["monitor"] = self._monitor.as_dict()
        if (
            self.evaluates_cooling
            or self.view != VIEW_AUTO
            or self._season != CoolingSeason()
            or self._schedule != CoolingSchedule()
        ):
            data["cooling"] = {
                "season": self._season.as_dict(),
                "view": self.view,
                "schedule": self._schedule.as_dict(),
            }
        return {key: item for key, item in data.items() if key not in self._unfilled}

    @callback
    def _process(
        self, key: str, old: State | None, new: State | None, timestamp: datetime
    ) -> None:
        """Feed a reading into the histories and counters."""
        value = self._plausible(key, new)
        if key in self._histories and not self.silent(key):
            self._histories[key][0].add(timestamp, self._reading(key, new))
        if value is None:
            return
        changed = False
        if key in (CONF_DEFROST, CONF_ALARM_COUNT):
            changed = self._follow_defrost(
                timestamp,
                startup=old is None,
                known_before=self._plausible(key, old) is not None
                and not self.was_silent(key, timestamp),
            )
        elif key == CONF_PRIORITY:
            since = new.last_changed if old is None and new else timestamp
            self._tracker.update_mode(since, value)
        elif key == CONF_COMPRESSOR_STATUS:
            # At startup the state may have been valid for a while already.
            since = new.last_changed if old is None and new else timestamp
            self._tracker.update_status(since, value)
        elif key == CONF_NUMBER_OF_STARTS:
            changed = self._count_starts(old, new, value, timestamp)
        if changed:
            self._save_later()

    def _count_starts(
        self, old: State | None, new: State | None, value: float, timestamp: datetime
    ) -> bool:
        """Process the start counter. Return True if it changed.

        After an outage or a restart, the kind of the missed starts is unknown,
        unless the compressor stood still before.
        """
        known = self._plausible(CONF_NUMBER_OF_STARTS, old) is not None
        # The counter kept its last value while nobody saw the heat pump. A start
        # of this integration alone is no outage.
        kept = not self._kept.seen(
            timestamp, value, self._tracker.last_count, known=known or old is None
        )
        seen = (
            known and not kept and not self.was_silent(CONF_NUMBER_OF_STARTS, timestamp)
        )
        # When myUplink reported it, which can be before this integration started
        reported = min(new.last_changed, timestamp) if new else timestamp
        changed = self._tracker.update_count(
            timestamp,
            value,
            classify=seen,
            cooling=self._cooling_hint(),
            gapless=(self._gap_seen is None or timestamp - self._gap_seen > GAP_RECENT),
            standstill=self._frequency.last_valid(reported - SAME_REPORT) == 0,
        )
        if not changed:
            return False
        cold = self._tracker.new_cold_starts(timestamp)
        if cold and not seen:
            self._monitor.unseen_start = timestamp
        if self.evaluates_zones:
            for _ in range(cold):
                self._zones.add_start(timestamp)
        return True

    @callback
    def _follow_defrost(
        self, timestamp: datetime, *, startup: bool, known_before: bool
    ) -> bool:
        """Count a defrost and warn if there are too many. True if it changed.

        At startup the end of a defrost that ran during a restart is unknown.
        Counting it would add the downtime to its length. A defrost that began
        while the sensor was gone counts, but nobody knows its length.
        """
        signal = self.number(CONF_DEFROST)
        if signal is None or not self._tracker.update_defrost(timestamp, signal):
            return False
        active = signal >= DEFROST_ON
        self._monitor.defrost(
            timestamp,
            active,
            self.number(CONF_OUTDOOR),
            known_end=not startup,
            known_start=known_before,
        )
        if active and not startup:
            self._async_defrost_alert(timestamp)
        return True

    @callback
    def _async_tick(self, _now: datetime) -> None:
        """Recalculate time-dependent values every minute."""
        self._async_check_conflicts()
        self._async_check_cooling_sources()
        self._async_follow_units()
        now = dt_util.utcnow()
        if not self._connected or self._data_age(now) > GAP_AFTER:
            self._gap_seen = now
        self._follow_silence(now)
        waiting = len(self._tracker.running)
        for timestamp in self._tracker.resolve_running(now):
            self._monitor.missed_defrost(timestamp, self.number(CONF_OUTDOOR))
        if len(self._tracker.running) != waiting:
            self._save_later()
        if self.paused_until is not None and now >= self.paused_until:
            self._clear_pause()
            self._save_later()
        # The control comes first. An error in the evaluations below then costs
        # figures, but never a change of the start value.
        self._follow_foreign_writes(now)
        self._async_follow_target(now)
        if self.evaluates_zones:
            self._zones.tick(now, {key: self.live(key) for key in self._zone_keys()})
        self._monitor.tick(
            now,
            dt_util.now(),
            {key: self.live(key) for key in self._monitor_keys()},
            self.legionella_temp,
            self.settings.high_output_from,
            cooling=self._cooling_tick if self.evaluates_cooling else None,
        )
        if self.evaluates_cooling:
            self._update_schedule(now)
        if now - self._zones_saved >= ZONES_SAVE_INTERVAL:
            self._zones_saved = now
            self._save_later()
        self._async_log_availability(now)
        self._async_check_alerts(now)
        self._async_follow_comparison(now)
        # A pause or a comparison that is over ends by itself.
        self._note_activity(Actor.ITSELF)
        self._note_entities()
        if self._meter_due(now):
            # Set right here, so that only one reading runs at a time.
            self._meter_read = now
            self.config_entry.async_create_background_task(
                self.hass, self._async_read_meter_months(), f"{DOMAIN} statistics"
            )
        if self._forecast_due(now):
            self.config_entry.async_create_background_task(
                self.hass, self._async_update_forecast(), f"{DOMAIN} forecast"
            )
        self.async_refresh_data()

    @callback
    def _async_follow_units(self) -> None:
        """Look for sources that were not ready when Home Assistant started."""
        self._follow_changed_units()
        if self._late_loading or not (units := self._new_units()):
            return
        self._late_loading = True
        self.config_entry.async_create_background_task(
            self.hass, self._async_add_late_sources(units), f"{DOMAIN} late sources"
        )

    def _follow_changed_units(self) -> None:
        """Use a unit that was changed in the settings of a source.

        For example from kW to W. A meter that became a power sensor needs a reload,
        but only once it stays one. Otherwise a unit that changes all the time would
        reload the integration again and again. Until then, its readings are unknown.
        """
        for key, factor in list(self._factors.items()):
            if (unit := self._unit(key)) is None:
                continue
            # kWh and kW have the same factor, so the kind is looked at first.
            if key == CONF_ENERGY:
                if unit[1] != self.energy_kind:
                    now = dt_util.utcnow()
                    self._kind_changed = self._kind_changed or now
                    if now - self._kind_changed < UNIT_SETTLE:
                        continue
                    self.hass.config_entries.async_schedule_reload(
                        self.config_entry.entry_id
                    )
                    return
                self._kind_changed = None
            if unit[0] != factor:
                self._factors[key] = unit[0]

    @callback
    def _async_log_availability(self, now: datetime) -> None:
        """Log once when the readings stop and once when they are back."""
        reachable = self._connected and self._data_age(now) <= STALE_AFTER
        if reachable == self._reachable:
            return
        self._reachable = reachable
        if reachable:
            _LOGGER.info("The heat pump delivers readings again")
        else:
            _LOGGER.info(
                "The heat pump is offline or delivers no new readings. "
                "Nothing is written until they are back"
            )

    @override
    async def _async_update_data(self) -> NibeGmData:
        """Return the calculated values."""
        self._async_check_conflicts()
        self._async_check_cooling_sources()
        return self._calculate()

    @override
    def _calculate(self) -> NibeGmData:
        """Calculate the values of all entities."""
        now = dt_util.utcnow()
        today = dt_util.start_of_local_day()
        week = dt_util.start_of_local_day(
            today.date() - timedelta(days=today.weekday())
        )
        self._totals.begin(today.date().isoformat(), now)
        snapshot = self._snapshot(now)
        # First of all, because it sorts the starts that wait for their kind.
        cooling_active, cooling_season = self._cooling(now, snapshot)
        evaluation = evaluate(snapshot, self._active_settings(now))
        status = evaluation.result
        self._follow_outage(now, status)
        if self._busy:
            status = CheckResult.WAITING
        elif not self.enabled:
            status = CheckResult.DISABLED
        elif self._is_paused(now):
            status = CheckResult.PAUSED
        elif status is CheckResult.READY and not self._settling.over(
            now, self.settings.settle, evaluation.target
        ):
            status = CheckResult.SETTLING

        basis = DecisionBasis.MEASURED
        if snapshot.forecast_decides:
            basis = DecisionBasis.FORECAST
        elif self.uses_forecast and snapshot.forecast is None:
            basis = DecisionBasis.FORECAST_MISSING

        mean, maximum = frequency_mean_max(self._frequency, now - FREQUENCY_WINDOW, now)
        frequency = self.live(CONF_FREQUENCY)
        very_high = None if frequency is None else frequency > FREQUENCY_VERY_HIGH
        mode = None if snapshot.priority is None else round(snapshot.priority)
        mode_known = very_high is not None and mode is not None

        energy = energy_between(self._energy, self.energy_kind, today, now)
        made, used = heat_and_electricity(
            self._heat, self._energy, self.energy_kind, today, now
        )
        add_heat = None
        add_heat_energy = None
        if CONF_ADD_HEAT in self._factors:
            add_heat_energy = energy_between(self._add_heat, "power", today, now)
            if add_heat_energy is not None:
                # Without any reading today, "0 h" would be a guess.
                add_heat = round(hours_above_zero(self._add_heat, today, now), 2)

        cop_today = round(made / used, 1) if used >= 1 else None

        day = compressor_day(self._frequency, self._priority, today, now)
        tracker = self._tracker
        run_length = self._run_length_window(now)
        run_split = self._run_split(now)
        unseen = self._unseen_time(now)
        cold_per_day = tracker.per_day(now, StartKind.COLD, unseen=unseen)
        defrosts_per_day = tracker.per_day(now, defrosts=True, unseen=unseen)
        counted = tracker.last_count is not None
        reference_room = self._reference_room.mean(
            now - REFERENCE_ROOM_WINDOW, now, REFERENCE_ROOM_COVERAGE
        )
        monitoring = self._monitoring(now, snapshot, energy, reference_room)
        measured, long = self._monitor.long_defrosts(now)
        mild = self._mild_defrosts(now)
        per_day = tracker.starts_per_day(now)
        return NibeGmData(
            status=status,
            target=evaluation.target,
            mean=None if snapshot.mean is None else round(snapshot.mean, 2),
            next_check=self._next_change(),
            last_attempt=self.last_attempt,
            last_check=self.last_check,
            last_result=self.last_result,
            errors=self.errors,
            writes=self.writes,
            writes_24h=len(self._writes_24h(now)),
            enabled=self.enabled,
            degree_minutes=self.live(CONF_DEGREE_MINUTES),
            day=day,
            runtime_today=self._total("runtime", CONF_FREQUENCY, day.runtime) or 0.0,
            very_high_heating_today=(
                self._total("very_high_heating", CONF_FREQUENCY, day.very_high_heating)
                or 0.0
            ),
            very_high_hot_water_today=(
                self._total(
                    "very_high_hot_water", CONF_FREQUENCY, day.very_high_hot_water
                )
                or 0.0
            ),
            frequency_mean=None if mean is None else round(mean, 1),
            frequency_max=maximum,
            very_high_heating=(very_high and mode == PRIORITY_HEATING)
            if mode_known
            else None,
            very_high_hot_water=(very_high and mode == PRIORITY_HOT_WATER)
            if mode_known
            else None,
            starts_today=tracker.count_starts(today) if counted else None,
            starts_week=tracker.count_starts(week) if counted else None,
            starts_14_days=(
                tracker.count_starts(now - STARTS_WINDOW) if counted else None
            ),
            starts_per_day=None if per_day is None else round(per_day, 1),
            cold_today=tracker.count_starts(today, StartKind.COLD),
            cold_week=tracker.count_starts(week, StartKind.COLD),
            after_defrost_today=tracker.count_starts(today, StartKind.AFTER_DEFROST),
            after_defrost_week=tracker.count_starts(week, StartKind.AFTER_DEFROST),
            switch_today=tracker.count_starts(today, StartKind.MODE_SWITCH),
            switch_week=tracker.count_starts(week, StartKind.MODE_SWITCH),
            defrosts_today=tracker.count_defrosts(today),
            defrosts_week=tracker.count_defrosts(week),
            cold_per_day=cold_per_day,
            after_defrost_per_day=tracker.per_day(
                now, StartKind.AFTER_DEFROST, unseen=unseen
            ),
            switch_per_day=tracker.per_day(now, StartKind.MODE_SWITCH, unseen=unseen),
            defrosts_per_day=defrosts_per_day,
            runtime_per_start=run_length,
            runtime_per_start_today=self._run_length(
                # Cooling runs have their own figure, see "_cooling_figures".
                max(day.runtime - self._cooling_seconds_today(), 0.0),
                tracker.count_starts(today, StartKind.COLD),
            ),
            run_split=run_split,
            pause=self.pause,
            paused_until=self.paused_until,
            forecast=(
                None if snapshot.forecast is None else round(snapshot.forecast, 1)
            ),
            basis=basis,
            zone_days=self._zones.days,
            zones=self._zones.by_start_value(),
            zone_comparison=self._zones.comparison(),
            compare_zone=self.compare_zone,
            compare_text=self._compare_text(now),
            supply_above_target=self._monitor.supply_above_target(today.date()),
            energy_today=self._total(
                "energy", CONF_ENERGY, None if energy is None else round(energy, 2)
            ),
            add_heat_today=self._total("add_heat", CONF_ADD_HEAT, add_heat),
            add_heat_energy_today=self._total(
                "add_heat_energy",
                CONF_ADD_HEAT,
                None if add_heat_energy is None else round(add_heat_energy, 2),
            ),
            cop_today=cop_today,
            monitoring=monitoring,
            cooling_active=cooling_active,
            cooling_season=cooling_season,
            cooling_view=(
                cooling_view(self.view, cooling_season)
                if self.evaluates_cooling
                else None
            ),
            cooling_schedule=(
                self._schedule.view(today.date(), sun=self.pv_surplus_usable)
                if self.evaluates_cooling
                else None
            ),
            cooling_hints=self._cooling_hints(monitoring.cooling),
            alarm_help=self._alarm_help(),
            view=self.view,
            **self._summary(
                snapshot,
                # A heat pump without readings is news also while the automation
                # is off or paused.
                evaluation.result if evaluation.result in NO_READINGS else status,
                RatingValues(
                    # Without the counter, nobody counts the starts.
                    cold_per_day=(
                        cold_per_day if CONF_NUMBER_OF_STARTS in self.entities else None
                    ),
                    run_length=run_length,
                    run_split=run_split,
                    energy_today=energy,
                    usual_energy=self._monitor.usual_energy(today.date()),
                    runtime_min=self.settings.runtime_min,
                    runtime_good=self.settings.runtime_good,
                    outdoor_mean=snapshot.mean,
                    mild_from=self.settings.thresholds[0],
                    defrosts_per_day=defrosts_per_day,
                    defrost_longest=monitoring.defrost_longest,
                    defrosts_measured=measured,
                    defrosts_long=long,
                    defrosts_mild=mild.total,
                    defrosts_mild_per_day=mild.most_per_day,
                    defrosts_above_limit=mild.above_limit,
                    mild_defrost_limit=self.settings.mild_defrost_limit,
                    room=self.value(CONF_ROOM),
                    room_7d=monitoring.room_7d,
                    room_target=self.settings.room_target,
                    room_sensor=sensor_code(self.hass, self.entities.get(CONF_ROOM)),
                    reference_room=reference_room,
                    reference_room_target=self.settings.reference_room_target,
                    cop_today=cop_today,
                    cop_month=monitoring.cop_month,
                    cop_earlier=monitoring.cop_earlier,
                    cop_band=monitoring.cop_band,
                    add_heat_hours=add_heat,
                    add_heat_margin_min=monitoring.add_heat_margin_min,
                    spread_low=monitoring.spread_low_today,
                    spread_high=monitoring.spread_high_today,
                    spread_high_minutes=monitoring.spread_high_minutes,
                    high_output_from=self.settings.high_output_from,
                    flow=monitoring.flow_today,
                    flow_minutes=monitoring.flow_minutes,
                    flow_min=self.settings.flow_min,
                    defrost_flow=monitoring.defrost_flow,
                    defrost_flow_minutes=monitoring.defrost_flow_minutes,
                    defrost_flow_min=self.settings.defrost_flow_min,
                    hot_water_top=monitoring.hot_water_top,
                    hot_water_min=self.settings.hot_water_min,
                    legionella_days=monitoring.legionella_days,
                    legionella_every=self.settings.legionella_days,
                    legionella_recorded_days=(
                        self._monitor.charging_days(dt_util.now().date())
                        if CONF_HOT_WATER_CHARGING in self.entities
                        else 0
                    ),
                    hot_water_share=monitoring.hw_share_today,
                    hot_water_starts=monitoring.hw_starts_week,
                    kwh_per_kd=monitoring.kwh_per_kd,
                    kwh_per_kd_previous=monitoring.kwh_per_kd_previous,
                    alarm=monitoring.alarm,
                    pump_type=self.pump_type,
                ),
            ),
        )

    def _total(self, key: str, source: str, value: float | None) -> float | None:
        """Return a total since midnight that never falls during the day."""
        kind = self.energy_kind if source == CONF_ENERGY else None
        origin = f"{self.entities.get(source)} {self._factors.get(source)} {kind}"
        return self._totals.keep(key, origin, value)

    def _follow_outage(self, now: datetime, result: CheckResult) -> None:
        """Remember since when the connection to the heat pump is gone."""
        if result is CheckResult.OFFLINE:
            # After a restart, an outage that has lasted for days is not a new one.
            self._outage_since = self._outage_since or self._gone_since or now
        elif result is not CheckResult.MISSING_DATA:
            # Right after an outage, some readings come back a moment later.
            self._outage_since = None

    def _summary(
        self,
        snapshot: Snapshot,
        status: CheckResult,
        values: RatingValues,
    ) -> dict[str, Any]:
        """Rate the values and describe the situation in simple sentences."""
        rows = rate_checks(values, self.texts)
        level, text = build_summary(
            now=dt_util.now(),
            enabled=self.enabled,
            short_outage=(
                self._outage_since is not None
                and snapshot.now - self._outage_since < SHORT_OUTAGE
            ),
            status=status,
            last_result=self.last_result,
            paused_until=(
                dt_util.as_local(self.paused_until) if self.paused_until else None
            ),
            mean=snapshot.mean,
            heating_stop=snapshot.heating_stop,
            current=snapshot.current,
            stages=self._active_settings(snapshot.now).stages,
            next_change=(
                dt_util.as_local(change)
                if (change := self._next_change()) is not None
                else None
            ),
            rows=rows,
            t=self.texts,
        )
        gone = self._gone_since
        if (
            gone is not None
            and (days := (snapshot.now - gone) // LONG_OUTAGE) > 0
            and status in (CheckResult.OFFLINE, CheckResult.STALE)
        ):
            text = long_outage(
                days, self.settings.stages, self.settings.thresholds, self.texts
            )
        return {
            "summary": level.key,
            "summary_text": text,
            "checks": [row.as_dict() for row in rows],
            "pump_type": self.pump_type,
        }

    def _monitoring(
        self,
        now: datetime,
        snapshot: Snapshot,
        energy: float | None,
        reference_room: float | None,
    ) -> Monitoring:
        """Evaluate the long-term monitoring."""
        monitor = self._monitor
        local = dt_util.now()
        today = local.date()
        day = monitor.days.get(today.isoformat())
        settings = self.settings

        threshold = margin = margin_min = None
        if snapshot.current is not None:
            threshold = snapshot.current - self.add_heat_diff
            gm = self.live(CONF_DEGREE_MINUTES)
            margin = None if gm is None else gm - threshold
            if day is not None and day.gap_min is not None:
                # With the start value that applied at that moment
                margin_min = day.gap_min + self.add_heat_diff
            elif day is not None and day.gm_min is not None:
                # Readings from before version 1.21
                margin_min = day.gm_min - threshold

        def today_mean(key: str) -> float | None:
            if day is None or day.get(f"{key}_s") <= 0:
                return None
            return round(day.get(key) / day.get(f"{key}_s"), 1)

        hw_energy = day.get("hw_energy") if day else None
        if day is not None and energy is not None:
            # The day can know more than the readings since midnight: electricity
            # of an outage is added to it afterwards.
            energy = max(energy, day.get("energy"))
        share = (
            round(hw_energy / energy, 2)
            if hw_energy is not None and energy and energy >= 1
            else None
        )
        legionella_days = None
        if monitor.legionella is not None:
            legionella_days = round((now - monitor.legionella) / timedelta(days=1), 1)
        defrost = monitor.defrost_stats(now)
        defrost_flow, defrost_flow_minutes = monitor.defrost_flow(today)
        months = monitor.months(cooling=self.evaluates_cooling)
        this_month = local.strftime("%Y-%m")
        current = next((row for row in months if row["month"] == this_month), None)
        # After a longer pause, the newest earlier month is not the last one.
        last_month = (today.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
        previous = next((row for row in months if row["month"] == last_month), None)
        cop_month = cop_earlier = cop_band = None
        outdoor_7d = monitor.mean_of(today, 7, "outdoor")
        band_source = snapshot.mean if snapshot.mean is not None else outdoor_7d
        if band_source is not None:
            cop_band = band_of(band_source)
            cop_month, cop_earlier = monitor.cop_compared(this_month, cop_band)
        room_7d = monitor.mean_of(today, 7, "room")
        cold_per_day = self._tracker.per_day(
            now, StartKind.COLD, unseen=self._unseen_time(now)
        )
        return Monitoring(
            alarm=self.has_alarm(),
            blocked=self._is_on(CONF_BLOCK),
            data_age=self._data_age(now)
            // timedelta(minutes=DATA_AGE_STEP)
            * DATA_AGE_STEP,
            add_heat_threshold=threshold,
            add_heat_margin=margin,
            gm_min_today=None if day is None else day.gm_min,
            add_heat_margin_min=margin_min,
            spread_today=today_mean("spread"),
            spread_low_today=today_mean("spread_low"),
            spread_high_today=today_mean("spread_high"),
            spread_high_minutes=(0.0 if day is None else day.get("spread_high_s") / 60),
            flow_today=today_mean("flow"),
            flow_minutes=0.0 if day is None else day.get("flow_s") / 60,
            hw_charges_today=None if day is None else round(day.get("hw_charges")),
            hw_starts_today=None if day is None else round(day.get("hw_starts")),
            hw_soon_today=None if day is None else round(day.get("hw_soon")),
            hw_starts_week=monitor.hot_water_starts(today),
            hw_runtime_today=(
                None if day is None else round(day.get("hw_runtime") / 60)
            ),
            hw_energy_today=None if hw_energy is None else round(hw_energy, 2),
            hw_share_today=share,
            hot_water_top=self.number(CONF_HOT_WATER_TOP),
            legionella_last=monitor.legionella,
            legionella_days=legionella_days,
            legionella_target=self.number(CONF_LEGIONELLA),
            defrost_duration=defrost["duration_min"],
            defrost_longest=defrost["longest_min"],
            defrost_interval=defrost["interval_min"],
            heating_bands=monitor.heating_rows(self.settings.flow_min),
            defrost_flow=defrost_flow,
            defrost_flow_minutes=defrost_flow_minutes,
            defrost_bands=monitor.defrost_bands(
                now, today, dt_util.as_utc(dt_util.start_of_local_day(today))
            ),
            months=months,
            meter_months=self._meter_months,
            cop_bands=monitor.cop_bands(),
            cop_month=cop_month,
            cop_earlier=cop_earlier,
            cop_band=cop_band,
            kwh_per_kd=None if current is None else current["kwh_per_kd"],
            kwh_per_kd_previous=None if previous is None else previous["kwh_per_kd"],
            room_7d=room_7d,
            outdoor_7d=outdoor_7d,
            curve_advice=curve_advice(
                room_7d,
                settings.room_target,
                reference_room,
                settings.reference_room_target,
            ),
            cold_per_year=(
                None if cold_per_day is None else round(cold_per_day * DAYS_PER_YEAR)
            ),
            changes=list(reversed(monitor.changes)),
            history=history_rows(self._activity.entries, monitor.changes, self.texts),
            days=monitor.days_recorded,
            cooling=self._cooling_figures(snapshot),
        )

    def _next_change(self) -> datetime | None:
        """Return when a new value may be written, None if none is needed."""
        if not self.enabled or self._settling.since is None:
            return None
        times = [self._settling.since + self.settings.settle]
        now = dt_util.utcnow()
        times += [
            end
            for end in (self._lock_end(now), self._budget_end(now))
            if end is not None
        ]
        times += [time for time in (self.paused_until, self._not_before) if time]
        return max(times)

    # --- Control ---------------------------------------------------------------

    async def async_set_enabled(
        self,
        enabled: bool,
        *,
        context: Context | None = None,
        entity_id: str | None = None,
    ) -> None:
        """Turn the automation on or off."""
        if enabled == self.enabled and not (enabled and self.errors):
            return
        self.enabled = enabled
        self._note_activity(*self._callers.who(context, entity_id))
        if enabled:
            self.errors = 0
            ir.async_delete_issue(self.hass, DOMAIN, ISSUE_SELF_DISABLED)
        self._async_check_conflicts()
        self._save_now.async_schedule_call()
        self._refresh.async_schedule_call()

    @callback
    def _clear_pause(self) -> None:
        """End the pause."""
        self.pause = PAUSE_OFF
        self.paused_until = None

    async def async_set_pause(
        self,
        option: str,
        *,
        context: Context | None = None,
        entity_id: str | None = None,
    ) -> None:
        """Start a pause of the given length or end it."""
        again: tuple[str, ...] = ()
        if option == PAUSE_OFF:
            if self.pause == PAUSE_OFF:
                return
            self._clear_pause()
        else:
            # The same one again begins anew, so it lasts longer.
            again = (PAUSE,) if option == self.pause else ()
            self.pause = option
            self.paused_until = dt_util.utcnow() + timedelta(days=PAUSE_DAYS[option])
        self._note_activity(*self._callers.who(context, entity_id), again=again)
        self._save_now.async_schedule_call()
        self._refresh.async_schedule_call()

    async def async_set_use_forecast(
        self,
        enabled: bool,
        *,
        context: Context | None = None,
        entity_id: str | None = None,
    ) -> None:
        """Let the forecast take part in the decision or not."""
        before = self.uses_forecast
        self.async_change_setting(
            CONF_USE_FORECAST, enabled, context=context, entity_id=entity_id
        )
        if enabled and not before:
            await self._async_update_forecast()

    # --- Guided comparison -----------------------------------------------------

    @override
    def _active_settings(self, now: datetime) -> Settings:
        """Return the settings with the start value that has its turn this week."""
        if self._comparison is None or self._comparison.start is None:
            # A comparison that still waits changes nothing yet.
            return self._settings_after_comparison()
        index = self._comparison.zone.position
        active = self._comparison.value(now)
        resting = (
            self._comparison.second
            if active == self._comparison.normal
            else self._comparison.normal
        )
        warm, mild, cold = (
            active if position == index else value
            for position, value in enumerate(self.settings.stages)
        )
        return replace(
            self.settings, stages=(warm, mild, cold), resting=(resting, index)
        )

    def _settings_after_comparison(self) -> Settings:
        """Return the settings once no comparison runs.

        If the last one ended while its second value was set, that value still
        belongs to its zone. So the buffer applies on the way back to the normal
        value, and the value cannot jump to another zone.
        """
        last = self._compared
        if (
            last is None
            # Back to normal once: from now on it is a number like any other.
            or self._second_left
            or last.second in self.settings.stages
            or not fits(last.zone, last.second, self.settings.stages)
        ):
            return self.settings
        return replace(self.settings, resting=(last.second, last.zone.position))

    def _drop_unfit_comparison(self) -> None:
        """Forget a comparison that does not fit the settings any more."""
        item = self._comparison
        if item is not None and (
            not self.evaluates_zones
            or self.settings.stages[item.zone.position] != item.normal
            or not fits(item.zone, item.second, self.settings.stages)
            # Changed in the form. A slider ends the comparison right away.
            or item.second != self.settings.compare_value
            or item.stages not in (None, self.settings.stages)
            or not item.plausible(dt_util.utcnow())
        ):
            self._comparison = None
            if item.start is not None and item.plausible(dt_util.utcnow()):
                self._compared = item
                self._second_left = False

    @property
    def compare_zone(self) -> CompareZone:
        """Return the zone that is compared, also before the next calculation."""
        return self._comparison.zone if self._comparison else CompareZone.OFF

    async def async_set_comparison(
        self,
        option: str,
        *,
        context: Context | None = None,
        entity_id: str | None = None,
    ) -> None:
        """Start or end a comparison. This alone never writes to the heat pump."""
        zone = CompareZone(option)
        second = self.settings.compare_value
        if zone is not CompareZone.OFF and not fits(zone, second, self.settings.stages):
            # A comparison that is already running goes on.
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="compare_value_unfit"
            )
        if zone is CompareZone.OFF and self._comparison is None:
            return
        # The same one again begins anew.
        before = self._comparison
        again = (COMPARE,) if before is not None and before.zone is zone else ()
        self._end_comparison(finished=False)
        if zone is not CompareZone.OFF:
            self._comparison = Comparison(
                zone,
                self.settings.stages[zone.position],
                second,
                # The weeks begin once the weather fits, see "_begin_comparison".
                None,
                stages=self.settings.stages,
            )
            self._begin_comparison(dt_util.utcnow())
        self._note_activity(*self._callers.who(context, entity_id), again=again)
        self._save_now.async_schedule_call()
        self._refresh.async_schedule_call()

    @callback
    def _begin_comparison(self, now: datetime) -> None:
        """Begin the weeks once the zone applies and its normal value is set.

        So the first week costs no write, and no week passes in other weather.
        """
        item = self._comparison
        if (
            item is None
            or item.start is not None
            or not self.enabled
            or self._is_paused(now)
            # Right after a start, the target could look different for a moment.
            or (self.uses_forecast and not self._forecast_known)
        ):
            return
        snapshot = self._snapshot(now)
        evaluation = evaluate(snapshot, self._active_settings(now))
        if (
            evaluation.result is CheckResult.NO_CHANGE
            and snapshot.current == item.normal
        ):
            self._comparison = replace(item, start=now.replace(microsecond=0))
            self._save_later()

    @callback
    def _end_comparison(self, *, finished: bool) -> None:
        """End a comparison. The normal start value counts again."""
        if (item := self._comparison) is None:
            return
        self._comparison = None
        if item.start is not None:
            # One that was still waiting for the weather never took place.
            self._compared = item
            self._second_left = False
        self._save_later()
        if finished:
            self._send(
                self.texts(
                    "Nibe: Vergleich der Startwerte fertig",
                    "Nibe: comparison of the start values finished",
                ),
                self._compare_text(dt_util.utcnow()).replace("**", ""),
            )

    @callback
    def _async_follow_comparison(self, now: datetime) -> None:
        """End the comparison once there is enough data or its time is over."""
        self._follow_way_back()
        self._begin_comparison(now)
        if (item := self._comparison) is None:
            return
        if not item.plausible(now):
            self._end_comparison(finished=False)
        elif item.over(now, compare(self._zones.buckets, item.normal, item.second)):
            self._end_comparison(finished=True)

    def _follow_way_back(self) -> None:
        """Notice that the heat pump has left the second value of a comparison."""
        now, current = dt_util.utcnow(), self.live(CONF_START_VALUE)
        if (
            self._compared is not None
            and not self._second_left
            # A write that is on its way could still bring the second value.
            and not self._busy
            and current is not None
            and round(current) != self._compared.second
            # Or myUplink is behind and only shows the value from before it.
            and not self._still_old_value(current, now)
        ):
            self._second_left = True
            self._save_later()

    def _compare_text(self, now: datetime) -> str:
        """Describe the running or the last comparison in simple sentences."""
        item = self._comparison or self._compared
        if item is None:
            return ""
        return describe(
            item,
            compare(self._zones.buckets, item.normal, item.second),
            dt_util.as_local(now),
            running=self._comparison is not None,
            on=self.enabled,
            paused=self._is_paused(now),
            t=self.texts,
        )

    async def async_reset_zones(self) -> None:
        """Start the evaluation per start value from scratch."""
        self._zones = ZoneEvaluation(
            energy_kind=self.energy_kind, sources=self._zone_sources()
        )
        self._save_now.async_schedule_call()
        self._refresh.async_schedule_call()

    @callback
    def async_change_setting(
        self,
        key: str,
        value: float | bool | str,
        *,
        context: Context | None = None,
        entity_id: str | None = None,
    ) -> None:
        """Save a setting. This alone never writes to the heat pump.

        The options stay the only source, so form and sliders always agree.
        """
        options = {**repaired(self.config_entry.options), key: value}
        if errors := stage_errors(options):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key=errors["base"]
            )
        if between_steps(key, value):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="between_steps",
                translation_placeholders={"step": str(STAGE_STEP)},
            )
        if options == self.config_entry.options:
            return
        self.hass.config_entries.async_update_entry(self.config_entry, options=options)
        self.settings = Settings.from_options(options)
        if key in COMPARED_KEYS:
            # The comparison was about other values.
            self._end_comparison(finished=False)
        self._note_activity(*self._callers.who(context, entity_id))
        # This also updates the limits of the other sliders.
        self._refresh.async_schedule_call()

    # --- Change log ------------------------------------------------------------

    @override
    def _note_activity(
        self,
        actor: Actor,
        by: str | None = None,
        only: Collection[str] | None = None,
        again: Collection[str] = (),
    ) -> None:
        """Compare the settings with those from before and keep what is new.

        Those in "again" were chosen once more and began anew with the same value.
        """
        options = {
            **DEFAULT_OPTIONS,
            **repaired(self.config_entry.options),
        }
        values: dict[str, Any] = {
            key: options[key] for key in SETTINGS if options.get(key) is not None
        }
        values[ENABLED] = self.enabled
        values[PAUSE] = self.pause
        comparison = self._comparison
        values[COMPARE] = str(comparison.zone if comparison else CompareZone.OFF)
        if self._activity.note(
            dt_util.utcnow(), values, actor, by=by, only=only, again=again
        ):
            self._save_later()

    def _watched(self) -> dict[str, str]:
        """Return the entities whose changes are logged, with their names.

        These are all settings of the heat pump that its integration offers. So a
        change in the app or on the display is noticed as well. The start value has
        its own entries, and the degree minutes move all the time.
        """
        registry = er.async_get(self.hass)
        start = registry.async_get(self.entities[CONF_START_VALUE])
        result: dict[str, str] = {}
        if start is not None and start.device_id is not None:
            for item in er.async_entries_for_device(registry, start.device_id):
                if (
                    item.platform == start.platform
                    and item.domain in SETTING_DOMAINS
                    and item.unique_id.rpartition("-")[2] not in MOVING_IDS
                ):
                    name = item.name or item.original_name
                    result[item.entity_id] = name or item.entity_id
        for entity_id in (
            *(self.cooling_sources.get(key) for key in COOLING_SETTINGS),
            *(self.config_entry.options.get(CONF_LOG_ENTITIES) or ()),
        ):
            if entity_id is None or entity_id in result:
                continue
            entity = registry.async_get(entity_id)
            if entity is None or entity.platform != DOMAIN:
                state = self.hass.states.get(entity_id)
                result[entity_id] = state.name if state else entity_id
        for key in (CONF_START_VALUE, CONF_DEGREE_MINUTES):
            result.pop(self.entities.get(key, ""), None)
        return result

    def _note_entities(self) -> None:
        """Look for changes of the watched entities. An outage is no change."""
        watched = self._watched()
        self._activity.forget_entities(watched)
        self._callers.watched = (*watched, self.entities[CONF_START_VALUE])
        for entity_id, name in watched.items():
            state = self.hass.states.get(entity_id)
            if (
                state is None
                or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN)
                or self._activity.seen.get(entity_id) == state.state
            ):
                continue
            actor, by = self._callers.who_changed(state)
            unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
            if self._activity.note(
                min(state.last_changed, dt_util.utcnow()),
                {entity_id: state.state},
                actor,
                by=by,
                name=name,
                unit=unit if isinstance(unit, str) else None,
            ):
                self._save_later()

    @callback
    def _async_check_conflicts(self) -> None:
        """Warn if another active automation also uses the start value."""
        automations = [
            entity_id
            for entity_id in automations_with_entity(
                self.hass, self.entities[CONF_START_VALUE]
            )
            if self.hass.states.is_state(entity_id, STATE_ON)
        ]
        if not self.enabled or not automations:
            ir.async_delete_issue(self.hass, DOMAIN, ISSUE_CONFLICT)
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            ISSUE_CONFLICT,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_CONFLICT,
            translation_placeholders={
                "automations": "\n".join(f"- `{item}`" for item in sorted(automations))
            },
        )
