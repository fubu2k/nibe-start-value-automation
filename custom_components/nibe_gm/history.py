"""Time-weighted evaluation of readings, free of Home Assistant imports."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Callable, Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from itertools import pairwise
import logging
from operator import itemgetter
from typing import Any, Self

from .const import (
    ALARM_CODE_DEFROST,
    EVENTS_MAX,
    FREQUENCY_LOW,
    FREQUENCY_PEAK,
    FREQUENCY_VERY_HIGH,
    GAP_RECENT,
    SAMPLES_MAX,
    STARTS_WINDOW,
    STORED_SUM_MAX,
    UNSEEN_MIN,
)

_LOGGER = logging.getLogger(__name__)

# myUplink updates its entities one after the other. Readings this close together
# belong to the same report.
SAME_REPORT = timedelta(minutes=1)
# An average per day needs readings for at least this many days (our own value).
SEEN_DAYS_MIN = 0.5
# A reading this much older than the last one means the clock was ahead before.
CLOCK_JUMP = timedelta(minutes=5)

# A bigger jump comes from a replaced or reset counter, not from real starts.
MAX_PLAUSIBLE_INCREMENT = 100
# Steps after an outage are counted, but their kind cannot be determined.
MAX_CLASSIFIED_INCREMENT = 5
DEFROST_FOLLOW_UP = timedelta(minutes=12)
RUNNING_BEFORE_SWITCH = timedelta(minutes=7)
# myUplink updates its entities one after the other. A start that could belong
# to cooling waits this long at most for the heat pump to show what it does.
COOLING_PENDING = timedelta(minutes=10)
COOLING_SETTLE = timedelta(seconds=90)
# A start that is counted this long after cooling was last seen still belongs to
# it: the counter is sometimes reported later than the run (our own value).
COOLING_RECENT = timedelta(minutes=5)
# A start while the compressor runs waits this long, then the operating mode and
# the defrost signal have been reported too.
RUNNING_SETTLE = timedelta(seconds=90)
# A change of the operating mode explains a start for this long. myUplink often
# reports only every 5 minutes (our own value).
MODE_CHANGE_RECENT = timedelta(minutes=10)
MODES_WITH_DEFROST = (20, 30)
# Compressor status of NIBE for "off"
STATUS_OFF = 20
# "Running" and "stopping". From "starting", nothing has really run yet.
STATUS_WAS_RUNNING = (60, 100)


def stored_number(value: object, limit: float = STORED_SUM_MAX) -> float:
    """Return a number from the storage or raise ValueError."""
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not -limit <= value <= limit
    ):
        raise ValueError(f"Not a usable number: {value!r}")
    return value


def stored_time(value: str) -> datetime:
    """Return a time with its time zone from the storage or raise ValueError."""
    result = datetime.fromisoformat(value)
    if result.tzinfo is None:
        raise ValueError(f"Time without a time zone: {value!r}")
    return result


def restore_items[T](
    name: str, items: Iterable[Any], convert: Callable[[Any], T]
) -> list[T]:
    """Convert stored entries one by one. Damaged ones are left out."""
    result: list[T] = []
    damaged = 0
    for item in items:
        try:
            result.append(convert(item))
        except AttributeError, LookupError, TypeError, ValueError, OverflowError:
            damaged += 1
    if damaged:
        _LOGGER.warning("Left out %d damaged stored entries (%s)", damaged, name)
    return result


# The time of a reading or the beginning of a span, and the end of a span
_MOMENT = itemgetter(0)
_END = itemgetter(1)


class StepHistory:
    """Readings that stay valid until the next one. None marks a gap."""

    def __init__(self, keep: timedelta) -> None:
        """Initialize with the time span to keep."""
        self._keep = keep
        # Readings that follow each other faster are merged. So a sensor that
        # reports all the time cannot fill the memory or slow down the evaluation.
        # For the longest window this is about half a minute, less than the
        # minute between two readings of myUplink.
        self._spacing = keep / SAMPLES_MAX
        self._samples: list[tuple[datetime, float | None]] = []

    def clear(self) -> None:
        """Forget all readings."""
        self._samples.clear()

    def add(self, timestamp: datetime, value: float | None) -> None:
        """Append a reading. Older and unchanged readings are ignored."""
        if self._samples and self._samples[-1][0] - timestamp > CLOCK_JUMP:
            # The clock was ahead for a while. Readings from that future would
            # keep out every new one until the real time has caught up.
            while self._samples and self._samples[-1][0] > timestamp:
                self._samples.pop()
        if self._samples:
            last_timestamp, last_value = self._samples[-1]
            if timestamp < last_timestamp or value == last_value:
                return
            if timestamp - last_timestamp < self._spacing:
                self._samples[-1] = (last_timestamp, value)
                return
        self._samples.append((timestamp, value))
        cutoff = timestamp - self._keep
        # The last sample before the cutoff still defines the value at the cutoff.
        del self._samples[: self._index(cutoff)]

    def interrupt(self, begin: datetime) -> None:
        """Mark the readings as unknown since a moment, until the next one."""
        if self._samples:
            # Right after the last reading. Any closer, it would replace it.
            begin = max(begin, self._samples[-1][0] + max(self._spacing, SAME_REPORT))
        self.add(begin, None)

    def forget_still(self, begin: datetime) -> None:
        """Mark the readings since a moment as unknown, if they stood still.

        A short gap leaves the same value behind twice. Only another value is a new
        reading.
        """
        samples = list(self._samples)
        before = [item for item in samples if item[0] <= begin]
        # The beginning can be older than the history. Then its oldest value counts.
        candidates = (*reversed(before), *samples)
        held = next((value for _, value in candidates if value is not None), None)
        moved = [
            item
            for item in samples[len(before) :]
            if item[1] is not None and item[1] != held
        ]
        self._samples = before
        self.interrupt(begin)
        for timestamp, value in moved:
            self.add(timestamp, value)

    def segments(
        self, start: datetime, end: datetime
    ) -> Iterator[tuple[datetime, datetime, float]]:
        """Yield (start, end, value) for every span with a valid value.

        Only looks at the readings of that time, not at all of them. They are in
        UTC. Comparing them with a local time is many times slower.
        """
        start, end = start.astimezone(UTC), end.astimezone(UTC)
        last = bisect_left(self._samples, end, key=_MOMENT)
        samples = self._samples[self._index(start) : last]
        for index, (timestamp, value) in enumerate(samples, 1):
            seg_start = max(timestamp, start)
            seg_end = samples[index][0] if index < len(samples) else end
            if value is not None and seg_end > seg_start:
                yield seg_start, seg_end, value

    def values(self, start: datetime, end: datetime) -> list[float]:
        """Return the valid value at start and every later reading up to end."""
        start, end = start.astimezone(UTC), end.astimezone(UTC)
        last = bisect_right(self._samples, max(start, end), key=_MOMENT)
        samples = self._samples[self._index(start) : last]
        return [value for _, value in samples if value is not None]

    def _index(self, moment: datetime) -> int:
        """Return the index of the reading that is valid at a moment, or 0."""
        return max(bisect_right(self._samples, moment, key=_MOMENT) - 1, 0)

    def real(self) -> list[tuple[datetime, float]]:
        """Return all readings without the gaps."""
        return [(moment, value) for moment, value in self._samples if value is not None]

    def mean(
        self, start: datetime, end: datetime, min_coverage: timedelta
    ) -> float | None:
        """Return the time-weighted mean or None without enough readings."""
        area = 0.0
        covered = 0.0
        for seg_start, seg_end, value in self.segments(start, end):
            seconds = (seg_end - seg_start).total_seconds()
            area += seconds * value
            covered += seconds
        if covered <= 0 or covered < min_coverage.total_seconds():
            return None
        return area / covered

    def last_valid(self, moment: datetime) -> float | None:
        """Return the last real reading up to a moment, also from before a gap."""
        # Two gaps never follow each other, so this looks at two readings at most.
        for index in range(bisect_right(self._samples, moment, key=_MOMENT), 0, -1):
            if (value := self._samples[index - 1][1]) is not None:
                return value
        return None

    @property
    def first(self) -> datetime | None:
        """Return the time of the oldest reading."""
        return self._samples[0][0] if self._samples else None


# The defrost signal is 0 or 1; anything from 0.5 counts as active.
DEFROST_ON = 0.5


def defrost_signal(
    flag: float | None, alarm_code: float | None, *, has_code: bool
) -> float | None:
    """Combine the two ways in which the heat pump reports a defrost.

    Parameter 44703 misses some defrosts. The alarm number 183 shows them too.
    If there is a sensor for the number, but no reading, "no defrost" is not
    certain. Otherwise a short outage would split one defrost into two.
    """
    if alarm_code is not None and round(alarm_code) == ALARM_CODE_DEFROST:
        return 1.0
    if has_code and alarm_code is None and flag is not None and flag < DEFROST_ON:
        return None
    return flag


@dataclass(frozen=True, slots=True)
class CompressorDay:
    """Compressor runtime since midnight in seconds."""

    runtime: float = 0.0
    low: float = 0.0
    peak: float = 0.0
    very_high_heating: float = 0.0
    very_high_hot_water: float = 0.0


def compressor_day(
    frequency: StepHistory, priority: StepHistory, start: datetime, end: datetime
) -> CompressorDay:
    """Sum up the runtimes per frequency range and operating mode."""
    runtime = low = peak = heating = hot_water = 0.0
    for seg_start, seg_end, value in frequency.segments(start, end):
        if value <= 0:
            continue
        seconds = (seg_end - seg_start).total_seconds()
        runtime += seconds
        if value <= FREQUENCY_LOW:
            low += seconds
        if value > FREQUENCY_PEAK:
            peak += seconds
        if value <= FREQUENCY_VERY_HIGH:
            continue
        for mode_start, mode_end, mode in priority.segments(seg_start, seg_end):
            mode_seconds = (mode_end - mode_start).total_seconds()
            if round(mode) == 30:
                heating += mode_seconds
            elif round(mode) == 20:
                hot_water += mode_seconds
    return CompressorDay(runtime, low, peak, heating, hot_water)


@dataclass(slots=True)
class DayTotals:
    """Keeps the totals since midnight from falling during the day.

    After an outage, the last readings before it count as unknown, so a total gets
    a little smaller. After a bigger fall, Home Assistant would take that for a new day
    of the counter and add everything a second time to its long-term statistics.
    """

    day: str = ""
    at: datetime | None = None
    # The source belongs to it, because another one starts with its own total.
    highest: dict[str, tuple[str, float]] = field(default_factory=dict)

    def begin(self, day: str, now: datetime) -> None:
        """Start again on a new day, or if the clock was ahead before."""
        if day != self.day or (self.at is not None and self.at - now > CLOCK_JUMP):
            self.day, self.highest = day, {}
        self.at = now

    def keep(self, key: str, source: str, value: float | None) -> float | None:
        """Return the highest total of this day so far, None without a reading."""
        if value is None:
            return None
        known, before = self.highest.get(key, ("", 0.0))
        if known == source:
            value = max(value, before)
        self.highest[key] = (source, value)
        return value

    def forget(self, entity_id: str) -> None:
        """Forget a source without recorded readings.

        After a restart, its total really begins at zero again.
        """
        self.highest = {
            key: item
            for key, item in self.highest.items()
            if item[0].split(" ")[0] != entity_id
        }

    def as_dict(self) -> dict[str, Any]:
        """Return the totals in a form that can be stored."""
        return {
            "day": self.day,
            "at": self.at.isoformat() if self.at else None,
            "highest": {key: list(item) for key, item in self.highest.items()},
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        """Restore the totals. Raise an error if they are unusable."""
        return cls(
            str(data["day"]),
            None if data["at"] is None else stored_time(data["at"]),
            {
                str(key): (str(source), stored_number(value))
                for key, (source, value) in data["highest"].items()
            },
        )


def frequency_mean_max(
    frequency: StepHistory, start: datetime, end: datetime
) -> tuple[float | None, float | None]:
    """Return the mean while running and the maximum of a time span."""
    area = seconds = 0.0
    maximum: float | None = None
    for seg_start, seg_end, value in frequency.segments(start, end):
        maximum = value if maximum is None else max(maximum, value)
        if value > 0:
            span = (seg_end - seg_start).total_seconds()
            area += value * span
            seconds += span
    return (area / seconds if seconds else None), maximum


# Larger jumps of an energy meter come from a reset or a replaced meter.
MAX_ENERGY_STEP = 50.0


def energy_between(
    history: StepHistory, kind: str | None, start: datetime, end: datetime
) -> float | None:
    """Return the energy in kWh for a time span.

    kind "power": the history holds kW and is integrated.
    kind "energy": the history holds a meter in kWh, its increases are summed.
    """
    if kind == "power":
        segments = list(history.segments(start, end))
        if not segments:
            return None
        return sum(
            value * (seg_end - seg_start).total_seconds() / 3600
            for seg_start, seg_end, value in segments
        )
    if kind != "energy":
        return None
    # The newest reading counts as well, even though no time has passed since.
    readings = history.values(start, end)
    if not readings:
        return None
    total = 0.0
    for before, after in pairwise(readings):
        if 0 < after - before <= MAX_ENERGY_STEP:
            total += after - before
    return total


@dataclass(slots=True)
class KeptCounter:
    """Notices a start counter that kept its value during an outage.

    myUplink reports the starts of that time a moment later. Nobody saw them, so
    they have no kind, as in the live evaluation.
    """

    back: datetime | None = None

    def seen(
        self, timestamp: datetime, value: float, last: int | None, *, known: bool
    ) -> bool:
        """Return whether the reading before this one was a real one."""
        if not known and round(value) == last:
            self.back = timestamp
        return known and (self.back is None or timestamp - self.back > GAP_RECENT)


type Reading = tuple[datetime, float | None]


def cut(
    readings: list[Reading], begin: datetime, end: datetime | None
) -> list[Reading]:
    """Mark recorded readings as unknown for a time in which they stood still.

    The recorder only knows changes. So the last value applies again from "end" on,
    unless a new one arrived right then. Without "end", it goes on until now.
    """
    before = [item for item in readings if item[0] <= begin]
    if before:
        # Right after the last reading. Any closer, it would replace it.
        begin = max(begin, before[-1][0] + SAME_REPORT)
    held = [item for item in readings if end is None or item[0] < end]
    if not held:
        return readings
    after = readings[len(held) :]
    marked = [*before, (begin, None)]
    if end is not None and not (after and after[0][0] == end):
        marked.append((end, held[-1][1]))
    return marked + after


def without_downtimes(
    readings: Iterable[Reading],
    downtimes: Iterable[tuple[datetime, datetime]],
    shortest: timedelta,
) -> list[Reading]:
    """Mark the time in which Home Assistant was off as unknown.

    After a clean stop, the data was saved at that moment. After a crash, the last
    recorded reading is closer to it. A reading from before the stop that the
    recorder reports for the beginning of the window is unknown as well.
    """
    result: list[Reading] = []
    waiting = list(downtimes)

    def mark(saved: datetime, restart: datetime) -> None:
        """Add the mark if there was a reading before the stop."""
        if result and result[-1][0] < restart:
            last = result[-1][0]
            if len(result) > 1:
                # Right after the last reading. Any closer, it would replace it. The
                # first one may only stand for the beginning of the window.
                last += SAME_REPORT
            since = max(saved, last)
            if restart - since > shortest:
                result.append((since, None))

    for moment, value in readings:
        while waiting and moment >= waiting[0][1]:
            mark(*waiting.pop(0))
        result.append((moment, value))
    for downtime in waiting:
        mark(*downtime)
    return result


def _unseen(
    seen: Sequence[tuple[datetime, datetime]], start: datetime, end: datetime
) -> timedelta:
    """Return the time of the longer gaps between the times with a reading."""
    edges = [start, *(moment for span in seen for moment in span), end]
    gaps = (
        after - before for before, after in zip(edges[::2], edges[1::2], strict=True)
    )
    return sum((gap for gap in gaps if gap >= UNSEEN_MIN), timedelta(0))


def unseen_time(
    history: StepHistory,
    start: datetime,
    end: datetime,
    outages: Iterable[tuple[datetime, datetime]] = (),
) -> timedelta:
    """Return how long nobody saw the heat pump, without short gaps.

    What was before the first known reading only counts as a gap if it was a
    noted outage. The recorder forgets the readings from before a long one.
    """
    first = end if history.first is None else min(history.first, end)
    first = max(start, first)
    forgotten = sum(
        (
            max(min(until, first) - max(since, start), timedelta(0))
            for since, until in outages
        ),
        timedelta(0),
    )
    if first >= end:
        return forgotten
    return forgotten + _unseen(_spans(history, first, end), first, end)


def _spans(
    history: StepHistory, start: datetime, end: datetime
) -> list[tuple[datetime, datetime]]:
    """Return the times without a gap in the readings."""
    result: list[tuple[datetime, datetime]] = []
    for seg_start, seg_end, _value in history.segments(start, end):
        if result and result[-1][1] == seg_start:
            result[-1] = (result[-1][0], seg_end)
        else:
            result.append((seg_start, seg_end))
    return result


def heat_and_electricity(
    heat: StepHistory,
    energy: StepHistory,
    kind: str | None,
    start: datetime,
    end: datetime,
) -> tuple[float, float]:
    """Return heat and electricity in kWh for the times in which both are known.

    A meter goes on counting during an outage, but nobody knows the heat of that
    time. Together they would give a performance factor that is too low.
    """
    made = used = 0.0
    for known_from, known_to in _spans(heat, start, end):
        spans = _spans(energy, known_from, known_to)
        if spans and kind == "energy":
            # The heat is known all along, so a meter may miss a reading.
            spans = [(spans[0][0], spans[-1][1])]
        for begin, finish in spans:
            made += energy_between(heat, "power", begin, finish) or 0.0
            used += energy_between(energy, kind, begin, finish) or 0.0
    return made, used


def hours_above_zero(history: StepHistory, start: datetime, end: datetime) -> float:
    """Return the hours in which a power value was above zero."""
    return sum(
        (seg_end - seg_start).total_seconds() / 3600
        for seg_start, seg_end, value in history.segments(start, end)
        if value > 0
    )


@dataclass(frozen=True, slots=True)
class Runs:
    """Runs of the last days that began in the same way."""

    # Average per day
    per_day: float
    # Average length in minutes, None without a finished run
    minutes: float | None


@dataclass(frozen=True, slots=True)
class RunSplit:
    """Runs that began with heating and runs that began with hot water."""

    heating: Runs
    hot_water: Runs
    # Days the averages are based on
    days: float


# A start is sometimes counted a little later than the compressor runs, and the
# operating mode is only reliable after a moment (our own values).
START_LATE = timedelta(minutes=10)
START_MODE_AFTER = timedelta(minutes=3)
# With longer gaps in the readings, the length of a run is unknown (our own value).
RUN_GAP = timedelta(minutes=5)
MODE_HOT_WATER, MODE_HEATING = 20, 30


def _joined(
    spans: Iterable[tuple[datetime, datetime]],
) -> list[tuple[datetime, datetime]]:
    """Join spans that follow each other without a gap."""
    result: list[tuple[datetime, datetime]] = []
    for first, last in spans:
        if result and result[-1][1] == first:
            result[-1] = (result[-1][0], last)
        else:
            result.append((first, last))
    return result


def _within(
    spans: Sequence[tuple[datetime, datetime]], start: datetime, end: datetime
) -> timedelta:
    """Return how much of a time the spans cover. They have to be in order."""
    touched = spans[
        bisect_right(spans, start, key=_END) : bisect_left(spans, end, key=_MOMENT)
    ]
    return sum(
        (min(last, end) - max(first, start) for first, last in touched), timedelta(0)
    )


def _run_limits(
    blocks: Sequence[tuple[datetime, datetime]],
    starts: Iterable[tuple[datetime, int, StartKind | None]],
    unseen: Collection[datetime],
    waiting: Collection[datetime],
) -> list[tuple[datetime, int, StartKind | None, bool]]:
    """Return the starts that begin a run, with the moment the compressor started."""

    def begin(moment: datetime) -> datetime:
        """Return when the compressor really started.

        A very short run can be over before its start is counted.
        """
        near = blocks[
            bisect_left(blocks, moment - START_LATE, key=_MOMENT) : bisect_right(
                blocks, moment, key=_MOMENT
            )
        ]
        return next(
            (
                first
                for first, last in reversed(near)
                if moment <= last + START_MODE_AFTER
            ),
            moment,
        )

    limits: list[tuple[datetime, int, StartKind | None, bool]] = []
    for moment, count, kind in starts:
        if moment in waiting or kind in (
            StartKind.AFTER_DEFROST,
            StartKind.MODE_SWITCH,
        ):
            continue
        began = begin(moment)
        if limits and began <= limits[-1][0]:
            # That block already belongs to the start before.
            began = moment
        limits.append((began, count, kind, moment in unseen))
    return limits


def split_runs(
    frequency: StepHistory,
    mode: StepHistory,
    starts: Iterable[tuple[datetime, int, StartKind | None]],
    start: datetime,
    end: datetime,
    *,
    unseen: Collection[datetime] = (),
    waiting: Collection[datetime] = (),
) -> RunSplit | None:
    """Sort the runs by what they began with. None before one full day.

    A run lasts from a cold start to the next one, without the time in which the
    compressor stood still. So a defrost does not end it. A run that is still
    going on, or whose beginning is unknown, has no length. "unseen" are starts
    that fell into an outage or a restart: nobody knows when they really began.
    "waiting" are starts of a running compressor whose kind is not known yet. They
    come from a defrost or a mode switch, so they do not end a run either.
    """
    known = [item for item in (frequency.first, mode.first) if item is not None]
    if len(known) < 2:
        return None
    start = max(start, *known)
    days = (end - start) / timedelta(days=1)
    if days < 1:
        return None
    segments = list(frequency.segments(start, end))
    blocks = _joined((first, last) for first, last, value in segments if value > 0)
    covered = _joined((first, last) for first, last, _value in segments)
    # Nobody counted the starts while the readings were missing.
    days -= _unseen(covered, start, end) / timedelta(days=1)
    if days < SEEN_DAYS_MIN:
        return None

    limits = _run_limits(
        blocks,
        [item for item in starts if item[0] >= start],
        frozenset(unseen),
        frozenset(waiting),
    )
    # Looked up for every run, so not from the newest reading back each time.
    modes = mode.real()
    counts = {MODE_HEATING: 0, MODE_HOT_WATER: 0}
    lengths: dict[int, list[float]] = {MODE_HEATING: [], MODE_HOT_WATER: []}
    for index, (moment, count, kind, late) in enumerate(limits):
        before = bisect_right(modes, moment + START_MODE_AFTER, key=_MOMENT)
        kind_of_run = round(modes[before - 1][1]) if before else None
        if kind is not StartKind.COLD or count != 1 or kind_of_run not in counts:
            continue
        counts[kind_of_run] += 1
        last = index + 1 == len(limits)
        if late or (last and blocks and blocks[-1][1] == end):
            continue
        following = end if last else limits[index + 1][0]
        if following - moment - _within(covered, moment, following) > RUN_GAP:
            continue
        length = _within(blocks, moment, following)
        lengths[kind_of_run].append(length / timedelta(minutes=1))

    def runs(key: int) -> Runs:
        """Return the averages of one kind."""
        minutes = lengths[key]
        return Runs(
            round(counts[key] / days, 1),
            round(sum(minutes) / len(minutes)) if minutes else None,
        )

    return RunSplit(runs(MODE_HEATING), runs(MODE_HOT_WATER), days)


class StartKind(StrEnum):
    """Kind of a compressor start."""

    COLD = "cold"
    AFTER_DEFROST = "after_defrost"
    MODE_SWITCH = "mode_switch"
    # Only used while cooling is evaluated
    COOLING = "cooling"


def _stored_status(status: Any, changed: Any) -> dict[str, Any]:
    """Return the compressor status and since when, if both are usable.

    Otherwise a restart would look like the moment the compressor started.
    """
    try:
        return {
            "status": int(stored_number(status, 1000)),
            "status_changed": stored_time(changed),
        }
    except TypeError, ValueError:
        return {}


@dataclass(slots=True)
class CompressorTracker:
    """Counts and classifies starts and defrosts. Survives restarts."""

    last_count: int | None = None
    since: datetime | None = None
    starts: list[tuple[datetime, int, StartKind | None]] = field(default_factory=list)
    defrosts: list[datetime] = field(default_factory=list)
    defrost_active: bool | None = None
    defrost_ended: datetime | None = None
    status: int | None = None
    status_changed: datetime | None = None
    # When a running compressor was seen to stop
    stopped: datetime | None = None
    # From here on every start has a kind (cold, after defrost, mode switch).
    classified_since: datetime | None = None
    # Starts that fell into an outage or a restart. They have a kind, but nobody
    # knows when the compressor really started.
    unseen: list[datetime] = field(default_factory=list)
    # Starts that wait to be sorted into cold or cooling. Not stored: after a
    # restart their kind stays unknown.
    pending: list[datetime] = field(default_factory=list)
    # Operating mode (20 hot water, 30 heating) and when it changed
    mode: int | None = None
    mode_changed: datetime | None = None
    # Starts of a compressor that was already running. They wait until it is
    # clear whether the mode changed. Not stored, like "pending".
    running: list[datetime] = field(default_factory=list)

    def update_defrost(self, timestamp: datetime, value: float) -> bool:
        """Process the defrost signal. Return True if it changed."""
        active = value >= DEFROST_ON
        if active == self.defrost_active:
            return False
        if active and self.defrost_active is not None:
            self.defrosts.append(timestamp)
        elif not active and self.defrost_active:
            self.defrost_ended = timestamp
        self.defrost_active = active
        self._prune(timestamp)
        return True

    def update_status(self, timestamp: datetime, value: float) -> None:
        """Process the compressor status (20 off, 40 starting, 60 running)."""
        if (status := round(value)) != self.status:
            if status == STATUS_OFF and self.status in STATUS_WAS_RUNNING:
                self.stopped = timestamp
            self.status = status
            self.status_changed = timestamp

    def update_mode(self, timestamp: datetime, value: float) -> None:
        """Process the operating mode (priority) of the heat pump."""
        if (mode := round(value)) != self.mode:
            # The first reading may follow a change that nobody saw.
            self.mode_changed = timestamp
            self.mode = mode

    def update_count(
        self,
        timestamp: datetime,
        value: float,
        *,
        classify: bool,
        cooling: bool | None = None,
        gapless: bool = True,
        standstill: bool = False,
    ) -> bool:
        """Process the start counter. Return True if it changed.

        "standstill" is True if the compressor stood still before the readings
        were missing. A single start after that is a cold start, although nobody
        saw it.

        "gapless" is False if readings were missing a moment ago. Then a start
        in the middle of a run says nothing about a defrost.

        "cooling" only matters while cooling is evaluated. True: the heat pump
        is cooling, so a cold start is a cooling start. False: it could start to
        cool, so the start waits until "resolve_pending" sorts it. That way no
        counter ever has to go down again. None: as without cooling.
        """
        count = round(value)
        if count == self.last_count:
            return False
        previous, self.last_count = self.last_count, count
        if previous is None:
            self.since = timestamp
            if classify:
                self.classified_since = timestamp
            return True
        if 0 < (increment := count - previous) <= MAX_PLAUSIBLE_INCREMENT:
            kind = None
            if (classify or standstill) and increment <= MAX_CLASSIFIED_INCREMENT:
                kind = self._kind(
                    timestamp,
                    increment,
                    cooling=cooling,
                    gapless=gapless,
                    unseen=not classify,
                )
            if not classify and (kind is not None or timestamp in self.pending):
                # Also a start that still waits to be sorted into cold or cooling
                self.unseen.append(timestamp)
            self.starts.append((timestamp, increment, kind))
        self._prune(timestamp)
        return True

    def _kind(
        self,
        timestamp: datetime,
        increment: int,
        *,
        cooling: bool | None,
        gapless: bool,
        unseen: bool,
    ) -> StartKind | None:
        """Return the kind of a start, None if it is unknown or has to wait.

        "unseen": the start fell into an outage that began at standstill. Nobody
        knows when the status changed, so it says nothing about the start.
        """
        if unseen and increment != 1:
            return None
        kind = self._classify(timestamp)
        if unseen and kind is StartKind.MODE_SWITCH:
            kind = StartKind.COLD
        if kind is StartKind.COLD and cooling:
            return StartKind.COOLING
        if kind is StartKind.COLD and cooling is False:
            self.pending.append(timestamp)
            return None
        if (
            kind is StartKind.MODE_SWITCH
            and increment == 1
            and gapless
            and not cooling
            and self.mode is not None
        ):
            self.running.append(timestamp)
            return None
        return kind

    def _classify(self, timestamp: datetime) -> StartKind:
        """Determine the kind of a start from defrost and compressor status."""
        if self.defrost_active or (
            self.defrost_ended is not None
            and timestamp - self.defrost_ended < DEFROST_FOLLOW_UP
        ):
            return StartKind.AFTER_DEFROST
        if (
            self.status in (40, 60)
            and self.status_changed is not None
            and timestamp - self.status_changed > RUNNING_BEFORE_SWITCH
        ):
            return StartKind.MODE_SWITCH
        return StartKind.COLD

    def resolve_running(self, now: datetime) -> list[datetime]:
        """Sort the starts of a running compressor. Return the missed defrosts.

        myUplink often reports only every 5 minutes, so it can miss a defrost.
        Then only the start counter moves: the compressor stopped and started
        again in the middle of a run, and the operating mode did not change.
        """
        missed: list[datetime] = []
        if not self.running:
            return missed
        kinds: dict[datetime, StartKind] = {}
        waiting: list[datetime] = []
        for timestamp in self.running:
            if now - timestamp < RUNNING_SETTLE:
                waiting.append(timestamp)
                continue
            if self.defrost_active or (
                self.defrost_ended is not None and self.defrost_ended >= timestamp
            ):
                # The defrost was reported a moment after the start.
                kinds[timestamp] = StartKind.AFTER_DEFROST
            elif self.mode not in MODES_WITH_DEFROST or (
                self.mode_changed is not None
                and self.mode_changed >= timestamp - MODE_CHANGE_RECENT
            ):
                kinds[timestamp] = StartKind.MODE_SWITCH
            else:
                kinds[timestamp] = StartKind.AFTER_DEFROST
                # Another start right after it belongs to the same defrost.
                if (
                    self.defrost_ended is None
                    or timestamp - self.defrost_ended >= DEFROST_FOLLOW_UP
                ):
                    missed.append(timestamp)
                    self.defrost_ended = timestamp
        self.running = waiting
        self._sort(kinds)
        if missed:
            self.defrosts = sorted([*self.defrosts, *missed])
        return missed

    def _sort(self, kinds: dict[datetime, StartKind]) -> None:
        """Give waiting starts their kind.

        They are among the newest, so this looks from the end and not at all of them.
        """
        missing = set(kinds)
        for index in range(len(self.starts) - 1, -1, -1):
            timestamp, count, kind = self.starts[index]
            if timestamp in kinds:
                missing.discard(timestamp)
                if kind is None:
                    self.starts[index] = (timestamp, count, kinds[timestamp])
            elif not missing:
                break

    def resolve_pending(
        self,
        now: datetime,
        *,
        cooling: bool,
        other_mode: bool,
        detected: bool = False,
        unseen: bool = False,
    ) -> bool:
        """Sort the waiting starts. Return True if one does not wait any more.

        A start belongs to cooling as soon as a cooling run is seen ("cooling").
        The run can also be over before myUplink reports it. Then the start
        belongs to cooling if the heat pump is in cooling mode or cooled a moment
        ago ("detected"), once the readings had time to settle. It is a cold
        start if the heat pump heats or makes hot water instead, or if nothing
        showed up in time. If nobody sees the heat pump at the end of the wait
        ("unseen"), the start keeps no kind.
        """
        kinds: dict[datetime, StartKind] = {}
        waiting: list[datetime] = []
        before = len(self.pending)
        for timestamp in self.pending:
            age = now - timestamp
            settled = age >= COOLING_SETTLE
            if cooling or (detected and settled and not other_mode):
                kinds[timestamp] = StartKind.COOLING
            elif unseen and age >= COOLING_PENDING:
                continue
            elif age >= COOLING_PENDING or (other_mode and settled):
                kinds[timestamp] = StartKind.COLD
            else:
                waiting.append(timestamp)
        self.pending = waiting
        self._sort(kinds)
        return len(waiting) < before

    def resolve_recorded(self, now: datetime) -> None:
        """Sort the waiting starts while recorded readings are evaluated.

        A start in weather that is too warm for heating belongs to cooling, unless
        the heat pump makes hot water or heats within the next minutes.
        """
        if not self.pending:
            return
        # Between two readings nothing changes, so the end of a wait counts. All
        # starts are sorted in one go, however many are waiting.
        if self.mode in MODES_WITH_DEFROST:
            kind, moment = StartKind.COLD, now
        else:
            over = [item for item in self.pending if now - item >= COOLING_PENDING]
            if not over:
                return
            kind, moment = StartKind.COOLING, max(over) + COOLING_PENDING
        settled = {
            item: kind for item in self.pending if moment - item >= COOLING_SETTLE
        }
        self.pending = [item for item in self.pending if item not in settled]
        self._sort(settled)

    def count_starts(
        self,
        start: datetime,
        kind: StartKind | None = None,
        end: datetime | None = None,
    ) -> int:
        """Return the number of starts since a point in time, up to "end"."""
        return sum(
            count
            for timestamp, count, event_kind in self.starts
            if timestamp >= start
            and (end is None or timestamp < end)
            and (kind is None or event_kind is kind)
        )

    def new_cold_starts(self, timestamp: datetime) -> int:
        """Return the cold starts that were counted at exactly this time."""
        if not self.starts or self.starts[-1][0] != timestamp:
            return 0
        _timestamp, count, kind = self.starts[-1]
        return count if kind is StartKind.COLD else 0

    def window_start(self, now: datetime) -> datetime | None:
        """Return the start of the 14-day window with classified starts."""
        if self.classified_since is None:
            return None
        return max(self.classified_since, now - STARTS_WINDOW)

    def per_day(
        self,
        now: datetime,
        kind: StartKind | None = None,
        *,
        defrosts: bool = False,
        unseen: timedelta = timedelta(0),
    ) -> float | None:
        """Return the daily average of a kind of start or of the defrosts.

        "unseen" is the time without readings. Starts from then have no kind, so
        the time must not count either.
        """
        start = self.window_start(now)
        if start is None:
            return None
        if now - start < timedelta(days=1):
            return None
        days = (now - start - unseen) / timedelta(days=1)
        if days < SEEN_DAYS_MIN:
            return None
        count = (
            self.count_defrosts(start) if defrosts else self.count_starts(start, kind)
        )
        return round(count / days, 1)

    def count_defrosts(self, start: datetime) -> int:
        """Return the number of defrosts since a point in time."""
        return sum(timestamp >= start for timestamp in self.defrosts)

    def starts_per_day(self, now: datetime) -> float | None:
        """Return the daily average, based on the span actually observed."""
        if self.since is None:
            return None
        start = max(self.since, now - STARTS_WINDOW)
        days = (now - start) / timedelta(days=1)
        return self.count_starts(start) / days if days >= 1 else None

    def _prune(self, now: datetime) -> None:
        """Drop events that no evaluation needs any more."""
        cutoff = now - STARTS_WINDOW - timedelta(days=1)
        # This runs for every event, so it only looks at the oldest ones.
        old = 0
        while old < len(self.starts) and self.starts[old][0] < cutoff:
            old += 1
        del self.starts[:old]
        for events in (self.defrosts, self.unseen, self.pending, self.running):
            old = 0
            while old < len(events) and events[old] < cutoff:
                old += 1
            del events[:old]
            # A source that changes all the time must not fill the memory.
            del events[:-EVENTS_MAX]
        del self.starts[:-EVENTS_MAX]

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable representation."""
        return {
            "last_count": self.last_count,
            "since": self.since.isoformat() if self.since else None,
            "starts": [[ts.isoformat(), n, kind] for ts, n, kind in self.starts],
            "defrosts": [ts.isoformat() for ts in self.defrosts],
            "unseen": [ts.isoformat() for ts in self.unseen],
            "status": self.status,
            "status_changed": (
                self.status_changed.isoformat() if self.status_changed else None
            ),
            "stopped": self.stopped.isoformat() if self.stopped else None,
            "defrost_active": self.defrost_active,
            "classified_since": (
                self.classified_since.isoformat() if self.classified_since else None
            ),
            "defrost_ended": (
                self.defrost_ended.isoformat() if self.defrost_ended else None
            ),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        """Restore from the stored representation. Damaged entries are left out."""
        since = data.get("since")
        ended = data.get("defrost_ended")
        classified = data.get("classified_since")
        count = data.get("last_count")
        active = data.get("defrost_active")
        stopped = data.get("stopped")

        def start(item: Any) -> tuple[datetime, int, StartKind | None]:
            """Convert one stored start."""
            moment, number, kind = item
            return (
                stored_time(moment),
                int(stored_number(number, MAX_PLAUSIBLE_INCREMENT)),
                StartKind(kind) if kind else None,
            )

        def newest[T](key: str, convert: Callable[[Any], T]) -> list[T]:
            """Convert a stored list. Older versions did not limit it."""
            return restore_items(key, data.get(key, []), convert)[-EVENTS_MAX:]

        return cls(
            last_count=None if count is None else int(stored_number(count)),
            since=stored_time(since) if since else None,
            starts=newest("starts", start),
            defrosts=newest("defrosts", stored_time),
            # This key is missing in data stored before version 1.21.
            unseen=newest("unseen", stored_time),
            **_stored_status(data.get("status"), data.get("status_changed")),
            # This key is missing in data stored before version 1.30.
            stopped=stored_time(stopped) if stopped else None,
            defrost_active=active if isinstance(active, bool) else None,
            defrost_ended=stored_time(ended) if ended else None,
            classified_since=stored_time(classified) if classified else None,
        )
