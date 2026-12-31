"""Guided comparison of two start values, free of Home Assistant imports.

The start value of one zone and a second value take turns, one week each. That
way both run in the same weather, which never happens otherwise: every zone has
its own value. The evaluation per start value then compares them.

The weeks only begin once the weather fits the zone and the heat pump has the
normal value. So the normal value goes first, and starting costs no write.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Self

from .const import STAGE_RANGE
from .history import stored_time
from .texts import Texts
from .zones import DAY, MIN_DAYS, Bucket

# All of these are our own values.
PHASE = timedelta(days=7)
MAX_PHASES = 8
# Both values have at least one turn, also if there are days from before.
MIN_PHASES = 2
# A start in the future comes from a wrong clock or damaged data.
CLOCK_TOLERANCE = timedelta(hours=1)
# Days in the same temperature ranges after which the comparison is over
ENOUGH_DAYS = 7.0


class CompareZone(StrEnum):
    """Zone whose start value is compared."""

    OFF = "off"
    MILD = "mild"
    TRANSITION = "transition"
    COLD = "cold"

    @property
    def position(self) -> int:
        """Return the position in the stages, from mild to cold."""
        return (CompareZone.MILD, CompareZone.TRANSITION, CompareZone.COLD).index(self)


def fits(zone: CompareZone, value: int, stages: tuple[int, int, int]) -> bool:
    """Return whether a second value keeps the order of the three stages."""
    low, high = STAGE_RANGE[0], STAGE_RANGE[1]
    index = zone.position
    if index > 0:
        low = stages[index - 1] + 1
    if index < len(stages) - 1:
        high = stages[index + 1] - 1
    return low <= value <= high and value != stages[index]


@dataclass(frozen=True, slots=True)
class Comparison:
    """A running comparison."""

    zone: CompareZone
    # The normal start value of the zone and the one it is compared with
    normal: int
    second: int
    # None while the comparison waits for weather that fits the zone
    start: datetime | None
    # Comparisons from before version 1.21 began with the second value. They keep
    # their order, because a change in the middle would cost a write.
    second_first: bool = False
    # The three start values when the comparison was chosen. None in data stored
    # before version 1.21.
    stages: tuple[int, int, int] | None = None

    def phase(self, now: datetime) -> int:
        """Return the number of the week, counted from 0."""
        return 0 if self.start is None else max((now - self.start) // PHASE, 0)

    def value(self, now: datetime) -> int:
        """Return the start value for this week. The normal value goes first."""
        phase = self.phase(now)
        if self.start is None or phase >= MAX_PHASES:
            return self.normal
        return self.second if phase % 2 != self.second_first else self.normal

    def plausible(self, now: datetime) -> bool:
        """Return whether the start is not in the future."""
        return self.start is None or self.start <= now + CLOCK_TOLERANCE

    def over(self, now: datetime, result: CompareResult | None) -> bool:
        """Return whether there is enough data or the time is up."""
        phase = self.phase(now)
        enough = result is not None and result.days >= ENOUGH_DAYS
        return phase >= MAX_PHASES or (enough and phase >= MIN_PHASES)

    def next_change(self, now: datetime) -> datetime | None:
        """Return when the other value has its turn."""
        return self.start and self.start + PHASE * (self.phase(now) + 1)

    @property
    def latest_end(self) -> datetime | None:
        """Return when the comparison ends at the latest."""
        return self.start and self.start + PHASE * MAX_PHASES

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable representation."""
        return {
            "zone": self.zone,
            "normal": self.normal,
            "second": self.second,
            "start": self.start.isoformat() if self.start else None,
            "second_first": self.second_first,
            "stages": list(self.stages) if self.stages else None,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self | None:
        """Restore from the storage. None if no comparison was running."""
        if not data:
            return None
        zone = CompareZone(data["zone"])
        values = (int(data["normal"]), int(data["second"]))
        if zone is CompareZone.OFF or not all(
            STAGE_RANGE[0] <= value <= STAGE_RANGE[1] for value in values
        ):
            raise ValueError("Not a usable comparison")
        start = data["start"]
        return cls(
            zone,
            *values,
            None if start is None else stored_time(start),
            # These keys are missing in data stored before version 1.21.
            data.get("second_first", True) is True,
            _stored_stages(data.get("stages")),
        )


def _stored_stages(data: Any) -> tuple[int, int, int] | None:
    """Return the stored start values, None if there are none."""
    if data is None:
        return None
    warm, mild, cold = (int(value) for value in data)
    if not all(
        STAGE_RANGE[0] <= value <= STAGE_RANGE[1] for value in (warm, mild, cold)
    ):
        raise ValueError("Not usable start values")
    return warm, mild, cold


@dataclass(frozen=True, slots=True)
class CompareResult:
    """Figures of two start values in the same temperature ranges."""

    normal: dict[str, float | None]
    second: dict[str, float | None]
    # Days of the value that has fewer of them
    days: float


def _weighted(figures: Sequence[float], weights: Sequence[float]) -> float:
    """Return the weighted mean."""
    products = (
        figure * weight for figure, weight in zip(figures, weights, strict=True)
    )
    return sum(products) / sum(weights)


def compare(
    buckets: Mapping[tuple[int, int], Bucket], normal: int, second: int
) -> CompareResult | None:
    """Compare two start values, only where both ran for at least one day.

    Every temperature range counts equally for both values. Otherwise the value
    that ran more in the cold would look worse.
    """
    bands = [
        band
        for value, band in buckets
        if value == normal
        and all(
            (bucket := buckets.get((item, band))) is not None
            and bucket.seconds >= MIN_DAYS * DAY
            for item in (normal, second)
        )
    ]
    if not bands:
        return None
    rows: list[dict[str, float | None]] = []
    # The weight of a range is the time of the value that ran less in it.
    weights = [
        min(buckets[normal, band].seconds, buckets[second, band].seconds)
        for band in bands
    ]
    for value in (normal, second):
        parts = [buckets[value, band] for band in bands]
        starts = _weighted([part.starts / part.seconds for part in parts], weights)
        runtime = _weighted([part.runtime / part.seconds for part in parts], weights)
        row: dict[str, float | None] = {
            "start_value": value,
            "starts_per_day": round(starts * DAY, 2),
            "runtime_per_start": round(runtime / starts / 60) if starts else None,
        }
        for key in ("kwh_per_day", "room"):
            figures = [
                figure for part in parts if (figure := part.row()[key]) is not None
            ]
            row[key] = (
                round(_weighted(figures, weights), 2)
                if len(figures) == len(parts)
                else None
            )
        rows.append(row)
    return CompareResult(rows[0], rows[1], round(sum(weights) / DAY, 1))


_ZONE_NAMES = {
    CompareZone.MILD: ("bei mildem Wetter", "in mild weather"),
    CompareZone.TRANSITION: (
        "in der Übergangszeit",
        "in the transition between mild and cold",
    ),
    CompareZone.COLD: ("bei Kälte", "in cold weather"),
}


def _figures(row: Mapping[str, float | None], t: Texts) -> str:
    """Write the figures of one start value in one line."""
    parts = []
    if (starts := row["starts_per_day"]) is not None:
        parts.append(
            t(
                f"{t.number(starts)} Starts pro Tag",
                f"{t.number(starts)} starts per day",
            )
        )
    if (runtime := row["runtime_per_start"]) is not None:
        parts.append(
            t(
                f"{t.number(runtime, 0)} min pro Start",
                f"{t.number(runtime, 0)} min per start",
            )
        )
    if (energy := row["kwh_per_day"]) is not None:
        parts.append(
            t(f"{t.number(energy)} kWh pro Tag", f"{t.number(energy)} kWh per day")
        )
    if (room := row["room"]) is not None:
        parts.append(
            t(f"{t.number(room)} °C im Haus", f"{t.number(room)} °C in the house")
        )
    return ", ".join(parts)


def describe(
    item: Comparison,
    result: CompareResult | None,
    now: datetime,
    *,
    running: bool,
    on: bool = True,
    paused: bool = False,
    t: Texts,
) -> str:
    """Describe a comparison in a few simple sentences. "now" is the local time.

    "on" and "paused" describe the automation. Without it, nothing begins.
    """
    unit = t("GM", "DM")
    zone = t(*_ZONE_NAMES[item.zone])
    sentences = [
        t(
            f"Verglichen {'werden' if running else 'wurden'} die Startwerte "
            f"{item.normal} und {item.second} {unit} {zone}.",
            f"The start values {item.normal} and {item.second} {unit} "
            f"{'are' if running else 'were'} compared {zone}.",
        )
    ]
    last, change = item.latest_end, item.next_change(now)
    if running and (last is None or change is None):
        if not on:
            sentences.append(
                t(
                    "Der Vergleich wartet noch: Die Automatik ist aus. Schalte sie "
                    "ein, sonst kann er nicht beginnen.",
                    "The comparison is still waiting: the automation is off. Turn it "
                    "on, otherwise it cannot begin.",
                )
            )
            return " ".join(sentences)
        if paused:
            sentences.append(
                t(
                    "Der Vergleich wartet noch: Die Automatik macht Pause. Er kann "
                    "erst danach beginnen. Du kannst die Pause auch jetzt beenden.",
                    "The comparison is still waiting: the automation is paused. It "
                    "can only begin after that. You can also end the pause now.",
                )
            )
            return " ".join(sentences)
        sentences.append(
            t(
                "Der Vergleich wartet noch. Er beginnt von selbst, sobald das Wetter "
                f"zur Zone passt und {item.normal} {unit} eingestellt ist. Dieser "
                "Wert ist dann zuerst dran.",
                "The comparison is still waiting. It begins by itself once the "
                f"weather fits the zone and {item.normal} {unit} is set. That value "
                "then goes first.",
            )
        )
        return " ".join(sentences)
    if running and last is not None and change is not None:
        active = item.value(now)
        other = item.normal if active == item.second else item.second
        last = last.astimezone(now.tzinfo)
        done = 0.0 if result is None else result.days
        change = change.astimezone(now.tzinfo)
        sentences += [
            t(
                f"Diese Woche ist {active} dran, ab {t.day(change)} {other}.",
                f"This week it is the turn of {active}, from {t.day(change)} on "
                f"{other}.",
            )
            if change < last
            else t(
                f"Das ist die letzte Woche, {active} ist dran.",
                f"This is the last week, it is the turn of {active}.",
            ),
            t(
                f"Bei gleichem Wetter gibt es bisher von beiden "
                f"{t.number(done)} Tage. Der Vergleich endet nach "
                f"{t.number(ENOUGH_DAYS, 0)} solchen Tagen, frühestens nach zwei "
                f"Wochen, oder spätestens am {t.day(last)} von selbst.",
                f"So far there are {t.number(done)} days of both in the same "
                f"weather. The comparison ends by itself after "
                f"{t.number(ENOUGH_DAYS, 0)} such days, after two weeks at the "
                f"earliest and on {t.day(last)} at the latest.",
            ),
        ]
    if result is None:
        if not running:
            sentences.append(
                t(
                    "Es gab zu wenige Tage mit gleichem Wetter. Es lässt sich nicht "
                    "sagen, welcher Wert besser ist.",
                    "There were too few days with the same weather. It is not "
                    "possible to say which value is better.",
                )
            )
        return " ".join(sentences)
    lines = [
        f"- **{round(row['start_value'] or 0)} {unit}:** {_figures(row, t)}"
        for row in (result.normal, result.second)
    ]
    note = t(
        "Weniger Starts und weniger Strom sind gut, solange es im Haus warm genug "
        "bleibt. Kleine Unterschiede sind Zufall.",
        "Fewer starts and less electricity are good, as long as the house stays warm "
        "enough. Small differences are chance.",
    )
    return " ".join(sentences) + "\n\n" + "\n".join(lines) + "\n\n" + note
