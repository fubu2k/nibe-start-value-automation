"""Evaluation per start value, free of Home Assistant imports.

Only the heating operation counts: hot water starts do not depend on the start
value, and starts after a defrost or a mode switch are no cycling.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timedelta, tzinfo
import math
from typing import Any, Self

from .const import (
    BUCKETS_MAX,
    CONF_ADD_HEAT,
    CONF_ALARM_COUNT,
    CONF_COMPRESSOR_STATUS,
    CONF_DEFROST,
    CONF_DEGREE_MINUTES,
    CONF_ENERGY,
    CONF_FREQUENCY,
    CONF_HEAT_OUTPUT,
    CONF_HEATING_STOP,
    CONF_NIBE_AVG,
    CONF_NUMBER_OF_STARTS,
    CONF_OUTDOOR,
    CONF_PRIORITY,
    CONF_ROOM,
    CONF_START_VALUE,
    DEFAULT_HIGH_OUTPUT_FROM,
    GAP_RECENT,
    READING_LIMITS,
)
from .history import (
    DEFROST_ON,
    MAX_ENERGY_STEP,
    SAME_REPORT,
    CompressorTracker,
    KeptCounter,
    StepHistory,
    defrost_signal,
    restore_items,
    stored_number,
)
from .monitor import Monitor

TEMPERATURE_BAND = 3
# Longer gaps (restart, outage) are left out instead of guessed.
MAX_GAP = timedelta(minutes=5)
# myUplink updates its entities one after the other. The operating mode is only
# reliable a moment after the start counter has moved.
SETTLE_TIME = timedelta(seconds=90)
PENDING_TIMEOUT = timedelta(minutes=10)
MIN_DAYS = 1.0
DAY = 86400

type Event = tuple[datetime, str, float | None]


@dataclass(slots=True)
class Bucket:
    """Sums for one start value within one temperature band.

    Every optional value has its own time base: a room sensor added later must
    not dilute the figures of the days before.
    """

    seconds: float = 0.0
    outdoor: float = 0.0
    runtime: float = 0.0
    starts: int = 0
    energy: float = 0.0
    energy_seconds: float = 0.0
    room: float = 0.0
    room_seconds: float = 0.0
    add_heat_on: float = 0.0
    add_heat_kwh: float = 0.0
    add_heat_seconds: float = 0.0
    # Heat and electricity of the same ticks, for the coefficient of performance
    cop_heat: float = 0.0
    cop_energy: float = 0.0
    gm_min: float | None = None

    def add(self, other: Bucket) -> None:
        """Add the sums of another bucket."""
        for item in fields(self):
            if item.name != "gm_min":
                setattr(
                    self,
                    item.name,
                    getattr(self, item.name) + getattr(other, item.name),
                )
        if other.gm_min is not None:
            self.gm_min = (
                other.gm_min if self.gm_min is None else min(self.gm_min, other.gm_min)
            )

    def row(self) -> dict[str, float | None]:
        """Return the key figures. None means not enough data yet."""
        days = self.seconds / DAY
        enough = days >= MIN_DAYS
        return {
            "days": round(days, 1),
            "starts_per_day": round(self.starts / days, 1) if enough else None,
            "runtime_per_start": (
                round(self.runtime / self.starts / 60)
                if enough and self.starts
                else None
            ),
            "outdoor": round(self.outdoor / self.seconds, 1) if self.seconds else None,
            "kwh_per_day": (
                round(self.energy / self.energy_seconds * DAY, 1)
                if self.energy_seconds >= MIN_DAYS * DAY
                else None
            ),
            "room": round(self.room / self.room_seconds, 1)
            if self.room_seconds
            else None,
            "add_heat_min_per_day": (
                round(self.add_heat_on / self.add_heat_seconds * DAY / 60)
                if self.add_heat_seconds >= MIN_DAYS * DAY
                else None
            ),
            "add_heat_kwh_per_day": (
                round(self.add_heat_kwh / self.add_heat_seconds * DAY, 1)
                if self.add_heat_seconds >= MIN_DAYS * DAY
                else None
            ),
            "cop": (
                round(self.cop_heat / self.cop_energy, 1)
                if enough and self.cop_energy > 1
                else None
            ),
            "gm_min": None if self.gm_min is None else round(self.gm_min),
        }


@dataclass(slots=True)
class ZoneEvaluation:
    """Collects starts and runtimes per start value and outdoor temperature."""

    buckets: dict[tuple[int, int], Bucket] = field(default_factory=dict)
    last_tick: datetime | None = None
    pending: list[datetime] = field(default_factory=list)
    # "energy" for a meter in kWh, "power" for kW, None without a source
    energy_kind: str | None = None
    last_energy: float | None = None
    # Which optional sources the stored figures are based on
    sources: str = ""

    def add_start(self, timestamp: datetime) -> None:
        """Remember a cold start until its operating mode is known."""
        self.pending.append(timestamp)

    def _energy_step(self, readings: dict[str, float | None]) -> float | None:
        """Return the electricity of the last tick in kWh for a meter."""
        meter = readings.get(CONF_ENERGY) if self.energy_kind == "energy" else None
        previous, self.last_energy = self.last_energy, meter
        if meter is None or previous is None:
            return None
        step = meter - previous
        return step if 0 <= step <= MAX_ENERGY_STEP else None

    def tick(self, now: datetime, readings: dict[str, float | None]) -> None:
        """Add the time since the last call to the matching bucket."""
        previous, self.last_tick = self.last_tick, now
        meter_step = self._energy_step(readings)
        value = readings.get(CONF_START_VALUE)
        outdoor = readings.get(CONF_OUTDOOR)
        average = readings.get(CONF_NIBE_AVG)
        stop = readings.get(CONF_HEATING_STOP)
        priority = readings.get(CONF_PRIORITY)
        frequency = readings.get(CONF_FREQUENCY)
        if (
            value is None
            or outdoor is None
            or average is None
            or stop is None
            or priority is None
            or frequency is None
            or average >= stop
        ):
            self.pending.clear()
            return
        if previous is None:
            # Right after a start of Home Assistant. A start of the compressor that
            # was found just now still counts.
            return
        if not timedelta(0) < now - previous <= MAX_GAP:
            self.pending.clear()
            return

        seconds = (now - previous).total_seconds()
        heating = round(priority) == 30
        band = math.floor(outdoor / TEMPERATURE_BAND) * TEMPERATURE_BAND
        key = (round(value), band)
        if key not in self.buckets and len(self.buckets) >= BUCKETS_MAX:
            # Real values never reach this, only readings that jump around.
            self.pending.clear()
            return
        bucket = self.buckets.setdefault(key, Bucket())
        bucket.seconds += seconds
        bucket.outdoor += seconds * outdoor
        if heating and frequency > 0:
            bucket.runtime += seconds
        self._add_extras(bucket, seconds, readings, meter_step)

        waiting: list[datetime] = []
        for timestamp in self.pending:
            if now - timestamp < SETTLE_TIME:
                waiting.append(timestamp)
            elif heating:
                bucket.starts += 1
            elif round(priority) != 20 and now - timestamp < PENDING_TIMEOUT:
                waiting.append(timestamp)
        self.pending = waiting

    def _add_extras(
        self,
        bucket: Bucket,
        seconds: float,
        readings: dict[str, float | None],
        meter_step: float | None,
    ) -> None:
        """Add electricity, room temperature, add heat and degree minutes."""
        energy = meter_step
        power = readings.get(CONF_ENERGY) if self.energy_kind == "power" else None
        if power is not None and power >= 0:
            energy = power * seconds / 3600
        if energy is not None:
            bucket.energy += energy
            bucket.energy_seconds += seconds
            heat = readings.get(CONF_HEAT_OUTPUT)
            if heat is not None and heat >= 0:
                bucket.cop_heat += heat * seconds / 3600
                bucket.cop_energy += energy
        if (room := readings.get(CONF_ROOM)) is not None:
            bucket.room += room * seconds
            bucket.room_seconds += seconds
        if (add_heat := readings.get(CONF_ADD_HEAT)) is not None and add_heat >= 0:
            bucket.add_heat_seconds += seconds
            bucket.add_heat_kwh += add_heat * seconds / 3600
            if add_heat > 0:
                bucket.add_heat_on += seconds
        if (degree_minutes := readings.get(CONF_DEGREE_MINUTES)) is not None:
            bucket.gm_min = (
                degree_minutes
                if bucket.gm_min is None
                else min(bucket.gm_min, degree_minutes)
            )

    @property
    def days(self) -> float:
        """Return the number of evaluated days."""
        total = sum(bucket.seconds for bucket in self.buckets.values())
        return round(total / DAY, 1)

    def by_start_value(self) -> list[dict[str, Any]]:
        """Return the key figures per start value."""
        sums: dict[int, Bucket] = {}
        for (value, _band), bucket in self.buckets.items():
            sums.setdefault(value, Bucket()).add(bucket)
        return [{"start_value": value, **sums[value].row()} for value in sorted(sums)]

    def comparison(self) -> list[dict[str, Any]]:
        """Return bands in which at least two start values have enough data.

        Only these rows are comparable. Over all temperatures the cold start
        value always looks different, simply because it was cold.
        """
        result: list[dict[str, Any]] = []
        for band in sorted({band for _value, band in self.buckets}, reverse=True):
            rows = [
                {"from": band, "to": band + TEMPERATURE_BAND, "start_value": value}
                | self.buckets[value, band].row()
                for value in sorted(
                    value for value, item in self.buckets if item == band
                )
            ]
            rows = [row for row in rows if row["starts_per_day"] is not None]
            if len(rows) > 1:
                result.extend(rows)
        return result

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable representation."""
        return {
            "sources": self.sources,
            "buckets": [
                {"key": list(key), **asdict(item)} for key, item in self.buckets.items()
            ],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        """Restore from the stored representation, also from version 1.2.

        Damaged entries are left out.
        """
        buckets = restore_items("start values", data["buckets"], _restore_bucket)
        sources = data.get("sources", "")
        return cls(
            buckets=dict(buckets[:BUCKETS_MAX]),
            sources=sources if isinstance(sources, str) else "",
        )


def _restore_bucket(
    item: list[Any] | dict[str, Any],
) -> tuple[tuple[int, int], Bucket]:
    """Convert one stored bucket or raise an error."""
    if isinstance(item, list):
        value, band, *sums = item
        bucket = Bucket(*sums)
    else:
        value, band = item["key"]
        bucket = Bucket(**{key: part for key, part in item.items() if key != "key"})
    for part in fields(bucket):
        number = getattr(bucket, part.name)
        if number is not None or part.name != "gm_min":
            stored_number(number)
    limits = READING_LIMITS
    if bucket.gm_min is not None:
        stored_number(bucket.gm_min, limits[CONF_DEGREE_MINUTES][1])
    stored_number(value, limits[CONF_START_VALUE][1])
    # The lowest band begins just below the lowest temperature.
    stored_number(band, limits[CONF_OUTDOOR][1])
    return (int(value), int(band)), bucket


# Readings of the same moment: what a start is sorted by comes before the counter.
_REPLAY_ORDER = (
    CONF_DEFROST,
    CONF_ALARM_COUNT,
    CONF_PRIORITY,
    CONF_COMPRESSOR_STATUS,
    CONF_NUMBER_OF_STARTS,
)


def _event_order(event: Event) -> tuple[datetime, int, str]:
    """Return the order of a reading, the same after every restart."""
    moment, key, _value = event
    order = _REPLAY_ORDER.index(key) + 1 if key in _REPLAY_ORDER else 0
    return moment, order, key


def replay(
    events: Iterable[Event],
    start: datetime,
    end: datetime,
    energy_kind: str | None = None,
    *,
    monitor: Monitor | None = None,
    time_zone: tzinfo | None = None,
    legionella_temp: float = 55.0,
    high_output_from: float = DEFAULT_HIGH_OUTPUT_FROM,
) -> ZoneEvaluation:
    """Build the evaluation from recorded readings, minute by minute.

    A given monitor is filled from the same readings.
    """
    result = ZoneEvaluation(energy_kind=energy_kind)
    tracker = CompressorTracker()
    readings: dict[str, float | None] = {}
    ordered = sorted(events, key=_event_order)
    position = 0
    now = start
    # Before its first reading, the sensor for the alarm number was not there yet.
    has_code, counter = False, KeptCounter()
    frequency = StepHistory(end - start)
    gap: datetime | None = None
    while now <= end:
        while position < len(ordered) and ordered[position][0] <= now:
            timestamp, key, value = ordered[position]
            position += 1
            known = readings.get(key) is not None
            back = key in readings and not known
            readings[key] = value
            if value is None or back:
                # Until the readings are back, as in the live evaluation
                gap = timestamp
            if key == CONF_FREQUENCY:
                frequency.add(timestamp, value)
            if value is None:
                continue
            has_code = has_code or key == CONF_ALARM_COUNT
            if key in (CONF_DEFROST, CONF_ALARM_COUNT):
                signal = defrost_signal(
                    readings.get(CONF_DEFROST),
                    readings.get(CONF_ALARM_COUNT),
                    has_code=has_code,
                )
                if (
                    signal is not None
                    and tracker.update_defrost(timestamp, signal)
                    and monitor is not None
                ):
                    monitor.defrost(
                        timestamp,
                        signal >= DEFROST_ON,
                        readings.get(CONF_OUTDOOR),
                        known_start=known,
                    )
            elif key == CONF_PRIORITY:
                tracker.update_mode(timestamp, value)
            elif key == CONF_COMPRESSOR_STATUS:
                tracker.update_status(timestamp, value)
            elif key == CONF_NUMBER_OF_STARTS:
                known = counter.seen(timestamp, value, tracker.last_count, known=known)
                tracker.update_count(
                    timestamp,
                    value,
                    classify=known,
                    gapless=gap is None or timestamp - gap > GAP_RECENT,
                    standstill=frequency.last_valid(timestamp - SAME_REPORT) == 0,
                )
                cold = tracker.new_cold_starts(timestamp)
                if cold and not known and monitor is not None:
                    monitor.unseen_start = timestamp
                for _ in range(cold):
                    result.add_start(timestamp)
        result.tick(now, readings)
        missed = tracker.resolve_running(now)
        if monitor is not None:
            for timestamp in missed:
                monitor.missed_defrost(timestamp, readings.get(CONF_OUTDOOR))
            monitor.tick(
                now,
                now.astimezone(time_zone),
                {
                    **readings,
                    CONF_DEFROST: defrost_signal(
                        readings.get(CONF_DEFROST),
                        readings.get(CONF_ALARM_COUNT),
                        has_code=has_code,
                    ),
                },
                legionella_temp,
                high_output_from,
            )
        now += timedelta(minutes=1)
    result.pending.clear()
    result.last_tick = None
    result.last_energy = None
    if monitor is not None:
        monitor.last_tick = monitor.last_energy = monitor.last_mode = None
    return result
