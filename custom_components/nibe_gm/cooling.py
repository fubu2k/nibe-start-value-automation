"""Detection of cooling and of the cooling season, without Home Assistant.

For cooling, the integration only reads. Nothing in this module writes to the
heat pump or switches anything.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from .const import VIEW_AUTO, VIEW_COOLING, VIEWS

# Priority that myUplink reports for cooling on a VVM 320. It could not be
# checked on a running system yet, so there is a second rule below.
PRIORITY_COOLING = 60
PRIORITY_HOT_WATER = 20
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
