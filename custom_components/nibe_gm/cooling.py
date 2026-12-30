"""Detection of cooling, its runs and the dew point, without Home Assistant.

For cooling, the integration only reads. Nothing in this module writes to the
heat pump or switches anything.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
import math
from typing import Any

from .const import COOLING_ABORT_MARGIN, VIEW_AUTO, VIEW_COOLING, VIEWS

# Priority that myUplink reports for cooling on a VVM 320. It could not be
# checked on a running system yet, so there is a second rule below.
PRIORITY_COOLING = 60
PRIORITY_HOT_WATER = 20
PRIORITY_HEATING = 30
# Compressor status of myUplink: 20 off, 40 starting, 60 running
STATUS_RUNNING = 60
DEFROST_ON = 0.5
# Second rule: the supply is at least this much colder than the return, for at
# least this long. Both are our own values.
SUPPLY_BELOW_RETURN = 0.5
SUPPLY_BELOW_FOR = timedelta(minutes=3)
# The cooling season stays on this long after the last cooling run, and it only
# ends after this long without one. Both are our own values.
SEASON_KEEP = timedelta(hours=24)
SEASON_END_AFTER = timedelta(hours=72)
# After the compressor stops, the supply warms up at once. So the coldest reading
# of the last minutes of a run decides whether it ended at the limit (our own
# value).
ABORT_LOOKBACK = timedelta(minutes=5)
# After this long without a reading of the compressor, nobody knows what became
# of a run. It is dropped without counting an end (our own value).
RUN_GAP = timedelta(minutes=30)
# Constants of the Magnus formula for the dew point over water (Sonntag 1990, as
# used by the World Meteorological Organization)
MAGNUS_A = 17.62
MAGNUS_B = 243.12
# The formula holds between these temperatures in °C.
MAGNUS_RANGE = (-45.0, 60.0)
HUMIDITY_MAX = 100.0
# No room is drier than this. A tiny number would break the logarithm.
HUMIDITY_MIN = 1.0


@dataclass(frozen=True, slots=True, kw_only=True)
class Readings:
    """What the detection reads. None means unknown."""

    priority: float | None
    # None also if no frequency sensor is selected
    frequency: float | None
    has_frequency: bool
    compressor_status: float | None
    supply: float | None
    return_line: float | None
    defrost: float | None
    outdoor_avg: float | None
    heating_stop: float | None


def compressor_runs(readings: Readings) -> bool:
    """Return whether the compressor runs.

    The frequency decides. Only without a frequency sensor, the compressor
    status counts.
    """
    if readings.has_frequency:
        return readings.frequency is not None and readings.frequency > 0
    status = readings.compressor_status
    return status is not None and round(status) == STATUS_RUNNING


def compressor_state(readings: Readings) -> bool | None:
    """Return whether the compressor runs, or None without a reading for it."""
    if readings.has_frequency:
        return None if readings.frequency is None else readings.frequency > 0
    status = readings.compressor_status
    return None if status is None else round(status) == STATUS_RUNNING


def supply_below_return(readings: Readings) -> bool:
    """Return whether the second rule for cooling holds right now.

    During a defrost the supply is colder than the return as well. So the rule
    only counts without a defrost, without hot water and while the outdoor
    average is above the heating stop. A missing reading means "no".
    """
    if (
        readings.priority is None
        or readings.supply is None
        or readings.return_line is None
        or readings.defrost is None
        or readings.outdoor_avg is None
        or readings.heating_stop is None
    ):
        return False
    return (
        compressor_runs(readings)
        and round(readings.priority) != PRIORITY_HOT_WATER
        and readings.defrost < DEFROST_ON
        and readings.outdoor_avg > readings.heating_stop
        and readings.return_line - readings.supply >= SUPPLY_BELOW_RETURN
    )


@dataclass(slots=True)
class CoolingDetector:
    """Tells whether the heat pump is cooling."""

    # Since when the second rule holds without a break
    below_since: datetime | None = None

    def update(self, now: datetime, readings: Readings) -> bool | None:
        """Take over the readings and return whether cooling is running.

        None means unknown: the priority is missing and the second rule does
        not hold.
        """
        if not supply_below_return(readings):
            self.below_since = None
        elif self.below_since is None or self.below_since > now:
            self.below_since = now
        if readings.priority is not None and (
            round(readings.priority) == PRIORITY_COOLING
        ):
            return True
        if self.below_since is not None and now - self.below_since >= SUPPLY_BELOW_FOR:
            return True
        return None if readings.priority is None else False


def other_mode(priority: float | None) -> bool:
    """Return whether the heat pump heats or makes hot water."""
    return priority is not None and round(priority) in (
        PRIORITY_HOT_WATER,
        PRIORITY_HEATING,
    )


class RunEvent(StrEnum):
    """What happened to a cooling run."""

    STARTED = "started"
    ENDED = "ended"
    # Ended with the supply at the minimum supply temperature
    ABORTED = "aborted"


@dataclass(slots=True)
class CoolingRuns:
    """Follows the cooling runs of the compressor.

    A run begins when cooling is detected while the compressor runs. It lasts
    until the compressor stops or the heat pump switches to heating or hot
    water. A detection that drops out for a moment does not end it, and neither
    does a missing reading of the compressor.
    """

    running: bool = False
    # False until the first look. A run that is already going then has no
    # known start and is not counted as one.
    known: bool = False
    supplies: list[tuple[datetime, float]] = field(default_factory=list)
    # The last look with a reading of the compressor
    last: datetime | None = None
    # Start of the run, None if nobody saw it
    since: datetime | None = None
    # Length of the run that ended last, None if its start is unknown
    length: timedelta | None = None

    def update(
        self,
        now: datetime,
        *,
        cooling: bool | None,
        compressor: bool | None,
        switched: bool,
        supply: float | None,
        supply_min: float,
    ) -> RunEvent | None:
        """Take over the readings and return what happened, if anything.

        "compressor" is None while its reading is missing. Then nothing changes:
        an outage of myUplink is no stop of the compressor.
        """
        if compressor is None:
            return None
        if self.last is not None and not timedelta(0) <= now - self.last <= RUN_GAP:
            self.running = self.known = False
            self.supplies = []
        elif self.last is not None and now - self.last > ABORT_LOOKBACK:
            # Readings were missing for a while. Nobody knows how cold the supply
            # got or how long the run really was.
            self.supplies = []
            self.since = None
        self.last = now
        event: RunEvent | None = None
        if self.running and (not compressor or switched):
            self.running = False
            self.length = None if self.since is None else now - self.since
            coldest = min((value for _time, value in self.supplies), default=None)
            at_limit = (
                not compressor
                and coldest is not None
                and coldest <= supply_min + COOLING_ABORT_MARGIN
            )
            event = RunEvent.ABORTED if at_limit else RunEvent.ENDED
            self.supplies = []
        elif not self.running and cooling is True and compressor and not switched:
            self.running = True
            self.supplies = []
            self.since = now if self.known else None
            if self.known:
                event = RunEvent.STARTED
        if self.running and supply is not None:
            self.supplies = [
                (time, value)
                for time, value in self.supplies
                if timedelta(0) <= now - time <= ABORT_LOOKBACK
            ]
            self.supplies.append((now, supply))
        self.known = True
        return event


def dew_point(temperature: float | None, humidity: float | None) -> float | None:
    """Return the dew point in °C for a room temperature and a humidity in %.

    Below this temperature, water from the air settles on a surface. Readings
    outside the range of the formula give None.
    """
    if (
        temperature is None
        or humidity is None
        or not HUMIDITY_MIN <= humidity <= HUMIDITY_MAX
        or not MAGNUS_RANGE[0] <= temperature <= MAGNUS_RANGE[1]
    ):
        return None
    gamma = math.log(humidity / 100) + MAGNUS_A * temperature / (MAGNUS_B + temperature)
    return MAGNUS_B * gamma / (MAGNUS_A - gamma)


@dataclass(frozen=True, slots=True)
class CoolingFigures:
    """Figures for cooling. None means unknown or no cooling so far."""

    starts_today: int | None = None
    # Hours
    runtime_today: float | None = None
    # Minutes
    runtime_per_start_today: float | None = None
    runtime_per_start: float | None = None
    aborts_today: int | None = None
    # Percent of the runs that ended within the last days
    abort_share: float | None = None
    spread_today: float | None = None
    flow_today: float | None = None
    frequency_today: float | None = None
    cold_today: float | None = None
    electricity_today: float | None = None
    performance: float | None = None
    degree_days: float | None = None
    # From the settings, not measured
    supply_min: float | None = None
    dew_point: float | None = None
    dew_point_margin: float | None = None


@dataclass(slots=True)
class CoolingSeason:
    """Remembers whether it is the time of the year in which the house is cooled."""

    active: bool | None = None
    last_cooling: datetime | None = None

    def update(
        self,
        now: datetime,
        outdoor_avg: float | None,
        start_cooling: float | None,
        *,
        cooling: bool,
    ) -> bool | None:
        """Take over the readings and return whether the season is on.

        On: the outdoor average is at or above "start cooling", or the heat pump
        cooled within the last 24 hours. Off: the average is below it and there
        was no cooling for 72 hours. In between, the state stays as it is.
        """
        if self.last_cooling is not None and self.last_cooling > now:
            # A clock that was set wrong must not keep the season on for ages.
            self.last_cooling = now
        if cooling:
            self.last_cooling = now
        since = None if self.last_cooling is None else now - self.last_cooling
        warm = (
            None
            if outdoor_avg is None or start_cooling is None
            else outdoor_avg >= start_cooling
        )
        if warm or (since is not None and since <= SEASON_KEEP):
            self.active = True
        elif warm is False and (since is None or since >= SEASON_END_AFTER):
            self.active = False
        return self.active

    def as_dict(self) -> dict[str, Any]:
        """Return the state for the storage."""
        return {
            "active": self.active,
            "last_cooling": (
                self.last_cooling.isoformat() if self.last_cooling else None
            ),
        }

    @classmethod
    def from_dict(cls, data: Any) -> CoolingSeason:
        """Restore the state. Anything unexpected gives an empty state."""
        if not isinstance(data, dict):
            return cls()
        active = data.get("active")
        last = data.get("last_cooling")
        moment: datetime | None = None
        if isinstance(last, str):
            try:
                moment = datetime.fromisoformat(last)
            except ValueError:
                moment = None
        if moment is not None and moment.tzinfo is None:
            moment = None
        return cls(
            active=active if isinstance(active, bool) else None, last_cooling=moment
        )


def valid_view(view: Any) -> str:
    """Return the view or "auto" for anything unexpected."""
    return view if view in VIEWS else VIEW_AUTO


def cooling_view(view: str, season: bool | None) -> bool:
    """Return whether the dashboard shows the charts for cooling."""
    return view == VIEW_COOLING or (view == VIEW_AUTO and season is True)
