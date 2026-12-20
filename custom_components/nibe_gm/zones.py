"""Evaluation per start value, free of Home Assistant imports.

Only the heating operation counts: hot water starts do not depend on the start
value, and starts after a defrost or a mode switch are no cycling.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import math
from typing import Any, Self

from .const import (
    CONF_COMPRESSOR_STATUS,
    CONF_DEFROST,
    CONF_FREQUENCY,
    CONF_HEATING_STOP,
    CONF_NIBE_AVG,
    CONF_NUMBER_OF_STARTS,
    CONF_OUTDOOR,
    CONF_PRIORITY,
    CONF_START_VALUE,
)
from .history import CompressorTracker

TEMPERATURE_BAND = 3
# Longer gaps (restart, outage) are left out instead of guessed.
MAX_GAP = timedelta(minutes=5)
# myUplink updates its entities one after the other. The operating mode is only
# reliable a moment after the start counter has moved.
SETTLE_TIME = timedelta(seconds=90)
PENDING_TIMEOUT = timedelta(minutes=10)
MIN_DAYS = 1.0

type Event = tuple[datetime, str, float | None]


@dataclass(slots=True)
class Bucket:
    """Sums for one start value within one temperature band."""

    seconds: float = 0.0
    outdoor: float = 0.0
    runtime: float = 0.0
    starts: int = 0

    def add(self, other: Bucket) -> None:
        """Add the sums of another bucket."""
        self.seconds += other.seconds
        self.outdoor += other.outdoor
        self.runtime += other.runtime
        self.starts += other.starts

    def row(self) -> dict[str, float | None]:
        """Return the key figures. None means not enough data yet."""
        days = self.seconds / 86400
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
        }


@dataclass(slots=True)
class ZoneEvaluation:
    """Collects starts and runtimes per start value and outdoor temperature."""

    buckets: dict[tuple[int, int], Bucket] = field(default_factory=dict)
    last_tick: datetime | None = None
    pending: list[datetime] = field(default_factory=list)

    def add_start(self, timestamp: datetime) -> None:
        """Remember a cold start until its operating mode is known."""
        self.pending.append(timestamp)

    def tick(self, now: datetime, readings: dict[str, float | None]) -> None:
        """Add the time since the last call to the matching bucket."""
        previous, self.last_tick = self.last_tick, now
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
        if previous is None or not timedelta(0) < now - previous <= MAX_GAP:
            self.pending.clear()
            return

        seconds = (now - previous).total_seconds()
        heating = round(priority) == 30
        band = math.floor(outdoor / TEMPERATURE_BAND) * TEMPERATURE_BAND
        bucket = self.buckets.setdefault((round(value), band), Bucket())
        bucket.seconds += seconds
        bucket.outdoor += seconds * outdoor
        if heating and frequency > 0:
            bucket.runtime += seconds

        waiting: list[datetime] = []
        for timestamp in self.pending:
            if now - timestamp < SETTLE_TIME:
                waiting.append(timestamp)
            elif heating:
                bucket.starts += 1
            elif round(priority) != 20 and now - timestamp < PENDING_TIMEOUT:
                waiting.append(timestamp)
        self.pending = waiting

    @property
    def days(self) -> float:
        """Return the number of evaluated days."""
        total = sum(bucket.seconds for bucket in self.buckets.values())
        return round(total / 86400, 1)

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
            "buckets": [
                [*key, item.seconds, item.outdoor, item.runtime, item.starts]
                for key, item in self.buckets.items()
            ]
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        """Restore from the stored representation."""
        return cls(
            buckets={
                (value, band): Bucket(*sums) for value, band, *sums in data["buckets"]
            }
        )


def replay(events: Iterable[Event], start: datetime, end: datetime) -> ZoneEvaluation:
    """Build the evaluation from recorded readings, minute by minute."""
    result = ZoneEvaluation()
    tracker = CompressorTracker()
    readings: dict[str, float | None] = {}
    ordered = sorted(events, key=lambda event: event[0])
    position = 0
    now = start
    while now <= end:
        while position < len(ordered) and ordered[position][0] <= now:
            timestamp, key, value = ordered[position]
            position += 1
            known = readings.get(key) is not None
            readings[key] = value
            if value is None:
                continue
            if key == CONF_DEFROST:
                tracker.update_defrost(timestamp, value)
            elif key == CONF_COMPRESSOR_STATUS:
                tracker.update_status(timestamp, value)
            elif key == CONF_NUMBER_OF_STARTS:
                tracker.update_count(timestamp, value, classify=known)
                for _ in range(tracker.new_cold_starts(timestamp)):
                    result.add_start(timestamp)
        result.tick(now, readings)
        now += timedelta(minutes=1)
    result.pending.clear()
    result.last_tick = None
    return result
