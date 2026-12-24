"""Suggests time periods for the cooling schedule, without Home Assistant.

The integration only shows the suggestion. The user enters the times on the
display of the heat pump. Nothing in this module writes or switches anything.

Every number here is our own value, not one from NIBE.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from enum import StrEnum
from functools import cache
import math
from typing import Any

from .const import COOLING_HOURS_MAX_RANGE, DEFAULT_COOLING_HOURS_MAX
from .cooling import ABORT_LOOKBACK
from .texts import Texts

# A period from one full hour to another
type Window = tuple[int, int]
type Schedule = tuple[Window, ...]

HOURS_PER_DAY = 24
# Suggestions stay between these hours. Only "cool at night" goes beyond.
FIRST_HOUR = 7
LAST_HOUR = 23
SHORTEST = 2
# The floor needs a break to take up heat again.
SHORTEST_PAUSE = 4
# The first suggestion. Longer periods let the floor get too cold.
START: Schedule = ((8, 12), (18, 22))
# The floor reacts after two to three hours, so this cools the night.
NIGHT: Window = (22, 24)

# Days with cooling that are kept, and how many a change needs
DAYS_KEPT = 14
DAYS_NEEDED = 7
# A new suggestion has to be better by this many points.
CLEARLY_BETTER = 2
# An hour is only rated with this many runs that ended in it.
RUNS_NEEDED = 5
# Enough of them have to end at the limit that it is no coincidence.
LIMIT_SHARE = 2 / 3
# Runs only count as short below this share of the target.
SHORT_SHARE = 0.75
# Solar surplus: average in kW that counts, on this share of the days
SUN_FROM = 0.5
SUN_SHARE = 0.5
SUN_DAYS_NEEDED = 4
# While the compressor runs, it uses the surplus itself. So only the time in
# between counts, and an hour needs at least this many seconds of it.
SUN_SECONDS_NEEDED = 600
# A run that ends this shortly after a suggested period was cut off by the
# schedule. It says nothing about the hour.
CUT_OFF_MINUTES = 20

POINTS_INSIDE, POINTS_OUTSIDE = 1, -1
POINTS_LONG, POINTS_SHORT, POINTS_LIMIT = 1, -2, -5
POINTS_SUN, POINTS_NO_SUN = 3, -1


class Verdict(StrEnum):
    """What the runs say about an hour."""

    LONG = "long"
    # A little below the target. This is no reason to change anything.
    NEARLY = "nearly"
    SHORT = "short"
    LIMIT = "limit"


POINTS = {
    Verdict.LONG: POINTS_LONG,
    Verdict.NEARLY: 0,
    Verdict.SHORT: POINTS_SHORT,
    Verdict.LIMIT: POINTS_LIMIT,
}


class Reason(StrEnum):
    """Why the suggestion is what it is."""

    # First suggestion, not enough readings yet
    START = "start"
    # Enough readings, and none of them speaks clearly for other times
    CONFIRMED = "confirmed"
    # Runs are short or end at the limit in most hours. Other times do not help.
    EVERYWHERE = "everywhere"
    # The suggestion changed because of this
    CHANGED_LIMIT = "changed_limit"
    CHANGED_SHORT = "changed_short"
    CHANGED_SUN = "changed_sun"


CHANGES = frozenset({Reason.CHANGED_LIMIT, Reason.CHANGED_SHORT, Reason.CHANGED_SUN})


def hours_of(schedule: Iterable[Window]) -> set[int]:
    """Return the hours of all periods."""
    return {hour for start, end in schedule for hour in range(start, end)}


def first_suggestion(longest: int, *, night: bool) -> Schedule:
    """Return the suggestion without readings.

    With "cool at night", the second period of the menu is taken by the night.
    """
    windows = START[:1] if night else START
    return tuple((start, min(end, start + longest)) for start, end in windows)


@cache
def possible(longest: int, *, night: bool) -> tuple[Schedule, ...]:
    """Return every schedule that can be suggested."""
    windows = [
        (start, end)
        for start in range(FIRST_HOUR, LAST_HOUR)
        for end in range(start + SHORTEST, min(start + longest, LAST_HOUR) + 1)
    ]
    if night:
        return tuple(
            (window,) for window in windows if window[1] + SHORTEST_PAUSE <= NIGHT[0]
        )
    return tuple(
        (first, second)
        for first in windows
        for second in windows
        if second[0] - first[1] >= SHORTEST_PAUSE
    )


def points(
    current: Schedule,
    verdicts: Mapping[int, Verdict],
    sun: Mapping[int, bool],
) -> dict[int, int]:
    """Give every hour its points. The present suggestion has an advantage."""
    inside = hours_of(current)
    result = {}
    for hour in range(FIRST_HOUR, LAST_HOUR):
        total = POINTS_INSIDE if hour in inside else POINTS_OUTSIDE
        if hour in verdicts:
            total += POINTS[verdicts[hour]]
        if hour in sun:
            total += POINTS_SUN if sun[hour] else POINTS_NO_SUN
        result[hour] = total
    return result


def _bad_everywhere(current: Schedule, verdicts: Mapping[int, Verdict]) -> bool:
    """Return whether the runs are bad and other times would not help.

    Long runs do not end in every hour. So only the hours with a verdict count.
    If a period only goes wrong after a while, a shorter one helps. If it goes
    wrong right at the beginning, no other time does.
    """
    rated = [hour for hour in sorted(hours_of(current)) if hour in verdicts]
    bad = [hour for hour in rated if verdicts[hour] in (Verdict.LIMIT, Verdict.SHORT)]
    if 2 * len(bad) <= len(rated):
        return False
    first_bad = (
        (start, next((hour for hour in bad if start <= hour < end), None))
        for start, end in current
    )
    return any(
        hour is not None and hour - start < SHORTEST for start, hour in first_bad
    )


def suggest(
    current: Schedule,
    verdicts: Mapping[int, Verdict],
    sun: Mapping[int, bool],
    longest: int,
    *,
    night: bool,
) -> tuple[Schedule, Reason]:
    """Return the best schedule. The present one stays unless one is clearly better."""
    inside = hours_of(current)
    if _bad_everywhere(current, verdicts):
        return current, Reason.EVERYWHERE
    per_hour = points(current, verdicts, sun)

    def total(schedule: Schedule) -> int:
        return sum(per_hour[hour] for hour in hours_of(schedule))

    def rank(schedule: Schedule) -> tuple[int, int, int, int]:
        """With the same points, stay close to the present one, then be short."""
        hours = hours_of(schedule)
        return total(schedule), len(hours & inside), -len(hours), -schedule[0][0]

    best = max(possible(longest, night=night), key=rank)
    if total(best) - total(current) < CLEARLY_BETTER:
        return current, Reason.CONFIRMED
    dropped = {verdicts.get(hour) for hour in inside - hours_of(best)}
    if Verdict.LIMIT in dropped:
        return best, Reason.CHANGED_LIMIT
    if Verdict.SHORT in dropped:
        return best, Reason.CHANGED_SHORT
    # Without solar surplus, a new hour never gets more points than one it replaces.
    return best, Reason.CHANGED_SUN


# Sums per hour: runs that ended, stops at the limit, seconds of the runs with a
# known length, number of those, surplus in kW times seconds, and its seconds
ENDS, ABORTS, LENGTH, TIMED, SUN, SUN_TIME = range(6)
SUMS = 6


@dataclass(slots=True)
class DaySums:
    """What happened on one local day, hour by hour."""

    # Runs that ended. A day without any is no day with cooling.
    runs: int = 0
    hours: dict[int, list[float]] = field(default_factory=dict)

    def hour(self, hour: int) -> list[float]:
        """Return the sums of an hour to add to them."""
        return self.hours.setdefault(hour, [0.0] * SUMS)


@dataclass(frozen=True, slots=True)
class ScheduleView:
    """The suggestion as the sensor and the dashboard show it."""

    cooling: Schedule
    pauses: Schedule
    reason: Reason
    # Days with cooling since the last change
    days: int
    changed: date | None
    # Hours that were given up because of the runs, for the sentence
    dropped: Schedule
    night: bool
    # A sensor for solar surplus takes part
    sun: bool

    def periods(self, t: Texts) -> list[str]:
        """Return the times for cooling."""
        return [_period(window, t) for window in self.cooling]

    def breaks(self, t: Texts) -> list[str]:
        """Return the times of the pauses."""
        return [_period(window, t) for window in self.pauses]

    def text(self, t: Texts) -> str:
        """Return the suggestion in one line."""
        both = t(" und ", " and ")
        cool, pause = both.join(self.periods(t)), both.join(self.breaks(t))
        return t(f"Kühlen {cool}, Pause {pause}", f"Cool {cool}, pause {pause}")

    def sentence(self, t: Texts) -> str:
        """Say in simple words why these times are suggested."""
        if self.reason is Reason.START:
            return t(
                "Das ist ein Startvorschlag. Er ist unser eigener, nicht von NIBE. "
                f"Mit Messwerten von {DAYS_NEEDED} Kühltagen prüft ihn die "
                f"Integration. Bisher: {self.days}.",
                "This is a first suggestion. It is our own, not from NIBE. The "
                f"integration checks it once it has readings of {DAYS_NEEDED} days "
                f"with cooling. So far: {self.days}.",
            )
        if self.reason is Reason.CONFIRMED:
            return t(
                "Deine Messwerte sprechen nicht klar für andere Zeiten. Der Vorschlag "
                "bleibt.",
                "Your readings do not clearly speak for other times. The suggestion "
                "stays.",
            )
        if self.reason is Reason.EVERYWHERE:
            return t(
                "Die meisten Läufe, die von selbst enden, sind kurz oder enden an der "
                "Grenze. Andere Zeiten helfen da wenig, der Vorschlag bleibt. Prüfe "
                "zuerst die Kühlkurve (VVM 320: Menü 1.9.1.2, S-Serie: Menü 1.30.2). "
                "Liegt sie etwas höher, wird das Wasser nicht so schnell zu kalt.",
                "Most runs that end by themselves are short or stop at the limit. "
                "Other times hardly help, so the suggestion stays. Check the cooling "
                "curve first (VVM 320: menu 1.9.1.2, S series: menu 1.30.2). If it is "
                "a little higher, the water does not get too cold as quickly.",
            )
        day = "" if self.changed is None else t.day(self.changed)
        start = t(f"Geändert am {day}:", f"Changed on {day}:")
        if self.reason is Reason.CHANGED_SUN:
            why = t(
                "In den neuen Stunden gab es meistens PV-Überschuss.",
                "The new hours mostly had solar surplus.",
            )
            return f"{start} {why}"
        when = t(" und ", " and ").join(_period(window, t) for window in self.dropped)
        why = (
            t("endeten viele Läufe an der Grenze", "many runs ended at the limit")
            if self.reason is Reason.CHANGED_LIMIT
            else t("waren die Läufe zu kurz", "the runs were too short")
        )
        hours = t(f"In den Stunden {when}", f"In the hours {when},")
        return f"{start} {hours} {why}."


def _period(window: Window, t: Texts) -> str:
    """Write a period the way people say it."""
    start, end = window
    return t(f"{start}–{end} Uhr", f"{start}:00–{end}:00")


def blocks(hours: Iterable[int]) -> Schedule:
    """Join hours to periods."""
    result: list[Window] = []
    for hour in sorted(hours):
        if result and result[-1][1] == hour:
            result[-1] = (result[-1][0], hour + 1)
        else:
            result.append((hour, hour + 1))
    return tuple(result)


def pauses_of(schedule: Schedule) -> Schedule:
    """Return the time between the periods. The last pause goes past midnight."""
    following = (*schedule[1:], schedule[0])
    return tuple(
        (window[1] % HOURS_PER_DAY, later[0])
        for window, later in zip(schedule, following, strict=True)
    )


@dataclass(slots=True)
class CoolingSchedule:
    """Collects the readings per hour and keeps the suggestion calm."""

    windows: Schedule = START
    reason: Reason = Reason.START
    changed: date | None = None
    dropped: Schedule = ()
    days: dict[str, DaySums] = field(default_factory=dict)
    # Hours with many stops at the limit, and the year they were seen in. They
    # stay out, because without runs nothing would speak against them any more.
    limited: dict[int, int] = field(default_factory=dict)
    # The solar surplus moves the suggestion only once. While the heat pump cools,
    # it hides the surplus of these hours. So the hours outside look sunnier, and
    # the suggestion would swing back and forth.
    sun_used: bool = False
    # Entity of the solar surplus that the sums belong to
    sun_source: str | None = None
    evaluated: date | None = None
    longest: int = DEFAULT_COOLING_HOURS_MAX
    night: bool = False

    def configure(self, *, longest: int, night: bool, sun_source: str | None) -> None:
        """Take over the settings. A suggestion that still fits them stays."""
        self.longest = longest
        self.night = night
        if self.windows not in possible(longest, night=night):
            self.windows = first_suggestion(longest, night=night)
            self.reason, self.changed, self.dropped = Reason.START, None, ()
            # The next change needs new days, like after any other change.
            self.days.clear()
            self.sun_used = False
        if sun_source is not None and sun_source != self.sun_source:
            for day in self.days.values():
                for sums in day.hours.values():
                    sums[SUN] = sums[SUN_TIME] = 0.0
            self.sun_used = False
            self.sun_source = sun_source

    # --- Readings ------------------------------------------------------------

    def add_sun(self, local: datetime, seconds: float, surplus: float) -> None:
        """Add solar surplus in kW, measured while the compressor is off."""
        sums = self._day(local).hour(local.hour)
        sums[SUN] += max(surplus, 0.0) * seconds
        sums[SUN_TIME] += seconds

    def add_run(
        self, end: datetime, length: timedelta | None, *, aborted: bool
    ) -> None:
        """Add a cooling run that ended because the compressor stopped.

        "length" is None if nobody saw the start of the run.
        """
        self._day(end).runs += 1
        if end.minute < CUT_OFF_MINUTES and end.hour in {
            stop % HOURS_PER_DAY for _start, stop in self.shown()
        }:
            return
        # myUplink reports late, so a run that ends just after the full hour
        # belongs to the hour before.
        moment = end - ABORT_LOOKBACK
        sums = self._day(moment).hour(moment.hour)
        sums[ENDS] += 1
        sums[ABORTS] += aborted
        if length is not None:
            sums[LENGTH] += length.total_seconds()
            sums[TIMED] += 1

    def _day(self, local: datetime) -> DaySums:
        return self.days.setdefault(local.date().isoformat(), DaySums())

    # --- Evaluation ----------------------------------------------------------

    def cooling_days(self, today: date) -> list[DaySums]:
        """Return the complete days with cooling since the last change."""
        return [
            day
            for key, day in sorted(self.days.items())
            if key < today.isoformat() and day.runs
        ]

    def update(self, today: date, runtime_good: float, *, use_sun: bool) -> bool:
        """Look at the finished days, once a day. Return whether anything changed.

        "runtime_good" is the target for the length of a run in minutes.
        """
        if self.evaluated == today:
            return False
        self.evaluated = today
        self._prune(today)
        days = self.cooling_days(today)
        if len(days) < DAYS_NEEDED:
            return True
        verdicts = self._verdicts(days, runtime_good, today.year)
        sun = self._sunny(days) if use_sun and not self.sun_used else {}
        best, reason = suggest(
            self.windows,
            verdicts,
            sun,
            self.longest,
            night=self.night,
        )
        if best != self.windows:
            gone = hours_of(self.windows) - hours_of(best)
            wanted = {
                Reason.CHANGED_LIMIT: Verdict.LIMIT,
                Reason.CHANGED_SHORT: Verdict.SHORT,
            }.get(reason)
            self.dropped = blocks(
                hour for hour in gone if wanted and verdicts.get(hour) is wanted
            )
            before = self.windows
            self.windows, self.reason, self.changed = best, reason, today
            # Only a change that the runs alone would not have made uses it up.
            alone, _reason = suggest(
                before, verdicts, {}, self.longest, night=self.night
            )
            self.sun_used = self.sun_used or best != alone
            # The next change needs new days again.
            self.days.clear()
        elif reason is Reason.EVERYWHERE or self.reason not in CHANGES:
            # Otherwise the sentence about the last change stays.
            self.reason = reason
        return True

    def _prune(self, today: date) -> None:
        """Keep only the last days with cooling. A new year starts afresh."""
        key_today = today.isoformat()
        first = today.replace(month=1, day=1).isoformat()
        cooled = [key for key in sorted(self.days) if key >= first]
        cooled = [key for key in cooled if self.days[key].runs]
        kept = {*[key for key in cooled if key < key_today][-DAYS_KEPT:], key_today}
        self.days = {key: day for key, day in self.days.items() if key in kept}

    def _verdicts(
        self, days: list[DaySums], runtime_good: float, year: int
    ) -> dict[int, Verdict]:
        """Rate the hours by the runs that ended in them."""
        inside = hours_of(self.windows)
        # A run that ends this early in a period cannot have reached the target.
        early = {
            hour
            for start, end in self.windows
            for hour in range(start, end)
            if (hour + 1 - start) * 60 <= runtime_good
        }
        result: dict[int, Verdict] = {}
        for hour in range(FIRST_HOUR, LAST_HOUR):
            sums = [0.0] * SUMS
            for day in days:
                for index, value in enumerate(day.hours.get(hour, ())):
                    sums[index] += value
            if sums[ENDS] < RUNS_NEEDED:
                # Inside, no run ends in this hour any more, so it is fine. Outside,
                # nothing runs, so the mark stays. A new year may have a new
                # cooling curve, so it starts afresh.
                if hour in inside:
                    self.limited.pop(hour, None)
                elif self.limited.get(hour) == year:
                    result[hour] = Verdict.LIMIT
                continue
            self.limited.pop(hour, None)
            if sums[ABORTS] >= LIMIT_SHARE * sums[ENDS]:
                self.limited[hour] = year
                result[hour] = Verdict.LIMIT
            elif sums[TIMED] >= RUNS_NEEDED:
                mean = sums[LENGTH] / sums[TIMED] / 60
                result[hour] = (
                    Verdict.LONG
                    if mean >= runtime_good
                    else Verdict.NEARLY
                    if mean >= SHORT_SHARE * runtime_good or hour in early
                    else Verdict.SHORT
                )
        return result

    @staticmethod
    def _sunny(days: list[DaySums]) -> dict[int, bool]:
        """Return for each hour with enough readings whether it had a surplus."""
        result = {}
        for hour in range(FIRST_HOUR, LAST_HOUR):
            means = [
                sums[SUN] / sums[SUN_TIME]
                for day in days
                if (sums := day.hours.get(hour))
                and sums[SUN_TIME] >= SUN_SECONDS_NEEDED
            ]
            if len(means) >= SUN_DAYS_NEEDED:
                sunny = sum(mean >= SUN_FROM for mean in means)
                result[hour] = sunny >= SUN_SHARE * len(means)
        return result

    # --- Display -------------------------------------------------------------

    def shown(self) -> Schedule:
        """Return the periods to enter on the display, never more than two."""
        return (*self.windows, NIGHT) if self.night else self.windows

    def view(self, today: date, *, sun: bool) -> ScheduleView:
        """Return everything the sensor and the dashboard show."""
        cooling = self.shown()
        return ScheduleView(
            cooling=cooling,
            pauses=pauses_of(cooling),
            reason=self.reason,
            days=len(self.cooling_days(today)),
            changed=self.changed,
            dropped=self.dropped,
            night=self.night,
            sun=sun,
        )

    # --- Storage -------------------------------------------------------------

    def as_dict(self) -> dict[str, Any]:
        """Return the state for the storage."""
        return {
            "windows": [list(window) for window in self.windows],
            "reason": self.reason.value,
            "changed": self.changed.isoformat() if self.changed else None,
            "dropped": [list(window) for window in self.dropped],
            "days": {
                key: {
                    "runs": day.runs,
                    "hours": {str(hour): sums for hour, sums in day.hours.items()},
                }
                for key, day in self.days.items()
            },
            "limited": {str(hour): year for hour, year in self.limited.items()},
            "sun_used": self.sun_used,
            "sun_source": self.sun_source,
            "evaluated": self.evaluated.isoformat() if self.evaluated else None,
            "longest": self.longest,
            "night": self.night,
        }

    @classmethod
    def from_dict(cls, data: Any) -> CoolingSchedule:
        """Restore the state. Anything unexpected gives an empty state."""
        try:
            return cls._restored(data)
        except AttributeError, KeyError, TypeError, ValueError, OverflowError:
            return cls()

    @classmethod
    def _restored(cls, data: Any) -> CoolingSchedule:
        """Restore the state or raise an error."""
        low, high, _step = COOLING_HOURS_MAX_RANGE
        longest, night = int(data["longest"]), data["night"] is True
        windows = _windows(data["windows"])
        if not low <= longest <= high or windows not in possible(longest, night=night):
            raise ValueError("Not a possible schedule")
        source = data["sun_source"]
        return cls(
            windows=windows,
            reason=Reason(data["reason"]),
            changed=_date(data["changed"]),
            dropped=_windows(data["dropped"]),
            days={
                date.fromisoformat(key).isoformat(): DaySums(
                    int(day["runs"]),
                    {_hour(hour): _sums(sums) for hour, sums in day["hours"].items()},
                )
                for key, day in sorted(data["days"].items())[-DAYS_KEPT - 1 :]
            },
            limited={_hour(hour): int(year) for hour, year in data["limited"].items()},
            sun_used=data["sun_used"] is True,
            sun_source=source if isinstance(source, str) else None,
            evaluated=_date(data["evaluated"]),
            longest=longest,
            night=night,
        )


def _date(value: Any) -> date | None:
    return None if value is None else date.fromisoformat(value)


def _hour(value: Any) -> int:
    hour = int(value)
    if not 0 <= hour < HOURS_PER_DAY:
        raise ValueError("Not an hour of the day")
    return hour


def _windows(value: Any) -> Schedule:
    return tuple((_hour(start), int(end)) for start, end in value)


def _sums(value: Any) -> list[float]:
    sums = [float(item) for item in value]
    if len(sums) != SUMS or not all(math.isfinite(item) and item >= 0 for item in sums):
        raise ValueError("Not the sums of an hour")
    return sums
