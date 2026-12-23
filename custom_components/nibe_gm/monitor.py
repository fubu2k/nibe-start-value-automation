"""Long-term monitoring per day and month, free of Home Assistant imports.

Collects what the zone evaluation does not: electricity and heat per operating
mode, degree days, spread and flow, hot water and the length of defrosts.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, tzinfo
from itertools import pairwise
import math
from typing import Any, Self

from .const import (
    CONF_DEFROST,
    CONF_DEGREE_MINUTES,
    CONF_ENERGY,
    CONF_FLOW,
    CONF_FREQUENCY,
    CONF_HEAT_OUTPUT,
    CONF_HOT_WATER_CHARGING,
    CONF_OUTDOOR,
    CONF_PRIORITY,
    CONF_RETURN,
    CONF_ROOM,
    CONF_SUPPLY,
    DEFAULT_HIGH_OUTPUT_FROM,
    DEFROST_LONG_MINUTES,
    MILD_DEFROST_FROM,
    MONITOR_DAYS,
)
from .history import DEFROST_ON, MAX_ENERGY_STEP

TEMPERATURE_BAND = 3
MAX_GAP = timedelta(minutes=5)
DAY_SECONDS = 86400
# A day counts for degree days only with readings for most of it.
FULL_DAY = 0.9 * DAY_SECONDS
# VDI 3807: degree days below a heating limit of 15 °C against 20 °C inside
INSIDE = 20.0
HEATING_LIMIT = 15.0
HEATING, HOT_WATER, IDLE = "heating", "hot_water", "idle"
DEFROST_WINDOW = timedelta(days=14)
MONTHS_KEPT = 24
MIN_REFERENCE_KWH = 2.0
MIN_BAND_DAYS = 0.25
MAX_DEFROST_GAP = timedelta(hours=12)
# The F2040 ends a defrost after 8 min 20 s. With a reading every 5 minutes, it can
# look up to 5 minutes longer. Even longer means a gap in the readings.
MAX_DEFROST_SECONDS = 15 * 60
# Supply and return need this long to settle after a compressor start, a defrost
# or hot water. Until then, the spread says nothing (our own value).
SETTLING_TIME = timedelta(minutes=15)

DAY_FIELDS = (
    "energy",
    "energy_s",
    "outdoor",
    "outdoor_s",
    "room",
    "room_s",
    "spread",
    "spread_s",
    # The same by output, since 1.13. Older days only have the sum of both.
    "spread_low",
    "spread_low_s",
    "spread_high",
    "spread_high_s",
    "flow",
    "flow_s",
    "hw_runtime",
    "hw_energy",
    "hw_charges",
    # Time with a reading of BT6, since 1.15.1
    "charging_s",
)


def band_of(outdoor: float) -> int:
    """Return the lower edge of the 3-degree band."""
    return math.floor(outdoor / TEMPERATURE_BAND) * TEMPERATURE_BAND


def mode_of(priority: float | None) -> str:
    """Return the operating mode for the NIBE priority."""
    if priority is None:
        return IDLE
    return {30: HEATING, 20: HOT_WATER}.get(round(priority), IDLE)


def _ratio(part: float, whole: float, digits: int = 1) -> float | None:
    """Return part / whole or None without a base."""
    return round(part / whole, digits) if whole > 0 else None


@dataclass(slots=True)
class Day:
    """Sums of one local day."""

    values: dict[str, float] = field(default_factory=dict)
    bands: dict[int, float] = field(default_factory=dict)
    gm_min: float | None = None

    def add(self, key: str, value: float) -> None:
        """Add to a sum."""
        self.values[key] = self.values.get(key, 0.0) + value

    def get(self, key: str) -> float:
        """Return a sum."""
        return self.values.get(key, 0.0)

    @property
    def outdoor_mean(self) -> float | None:
        """Return the time-weighted outdoor temperature."""
        return _ratio(self.get("outdoor"), self.get("outdoor_s"), 2)

    @property
    def degree_days(self) -> float | None:
        """Return the degree days of a complete day, else None."""
        mean = self.outdoor_mean
        if mean is None or self.get("outdoor_s") < FULL_DAY:
            return None
        return max(INSIDE - mean, 0.0) if mean < HEATING_LIMIT else 0.0


@dataclass(slots=True)
class Defrost:
    """One defrost: start, length in seconds and outdoor temperature."""

    start: datetime
    seconds: float | None = None
    outdoor: float | None = None


@dataclass(frozen=True, slots=True)
class MildDefrosts:
    """Defrosts in mild weather within the last 14 days."""

    total: int
    today: int
    # The day with the most of them
    most_per_day: int
    # Above the limit from the settings
    above_limit: int


@dataclass(slots=True)
class Monitor:
    """Everything that needs a long memory."""

    days: dict[str, Day] = field(default_factory=dict)
    # (month, band, mode) -> [heat kWh, electricity kWh]
    cop: dict[tuple[str, int, str], list[float]] = field(default_factory=dict)
    defrosts: list[Defrost] = field(default_factory=list)
    legionella: datetime | None = None
    # Entity of BT6 that the counted days belong to
    charging_source: str | None = None
    changes: list[dict[str, Any]] = field(default_factory=list)
    last_tick: datetime | None = None
    last_mode: str | None = None
    last_energy: float | None = None
    energy_kind: str | None = None
    # Since when the compressor heats without a break, None if it does not
    heating_since: datetime | None = None

    # --- Updates -------------------------------------------------------------

    def tick(
        self,
        now: datetime,
        local: datetime,
        readings: dict[str, float | None],
        legionella_temp: float,
        high_output_from: float = DEFAULT_HIGH_OUTPUT_FROM,
    ) -> None:
        """Add the time since the last call."""
        previous, self.last_tick = self.last_tick, now
        energy = self._energy_step(readings)
        if previous is None or not timedelta(0) < now - previous <= MAX_GAP:
            self.last_mode = None
            # What happened in between is unknown, so the settling starts again.
            self.heating_since = None
            return
        seconds = (now - previous).total_seconds()
        day = self.days.setdefault(local.date().isoformat(), Day())
        mode = mode_of(readings.get(CONF_PRIORITY))
        frequency = readings.get(CONF_FREQUENCY)
        running = frequency is not None and frequency > 0
        if self.energy_kind == "power":
            power = readings.get(CONF_ENERGY)
            energy = (
                power * seconds / 3600 if power is not None and power >= 0 else None
            )

        self._add_day(
            day, local, seconds, readings, energy=energy, mode=mode, running=running
        )
        if frequency is not None and running and mode == HEATING:
            self._add_spread(
                day, previous, now, readings, high=frequency >= high_output_from
            )
        else:
            self.heating_since = None
        charging = readings.get(CONF_HOT_WATER_CHARGING)
        if charging is not None:
            day.add("charging_s", seconds)
            if charging >= legionella_temp:
                self.legionella = now
        if (gm := readings.get(CONF_DEGREE_MINUTES)) is not None:
            day.gm_min = gm if day.gm_min is None else min(day.gm_min, gm)
        self._prune(local.date())

    def _add_day(
        self,
        day: Day,
        local: datetime,
        seconds: float,
        readings: dict[str, float | None],
        *,
        energy: float | None,
        mode: str,
        running: bool,
    ) -> None:
        """Add one tick to the sums of the day and the month."""
        outdoor = readings.get(CONF_OUTDOOR)
        if outdoor is not None:
            day.add("outdoor", outdoor * seconds)
            day.add("outdoor_s", seconds)
            band = band_of(outdoor)
            day.bands[band] = day.bands.get(band, 0.0) + seconds
        if energy is not None:
            day.add("energy", energy)
            day.add("energy_s", seconds)
            heat = readings.get(CONF_HEAT_OUTPUT)
            if heat is not None and heat >= 0 and outdoor is not None:
                key = (local.strftime("%Y-%m"), band_of(outdoor), mode)
                sums = self.cop.setdefault(key, [0.0, 0.0])
                sums[0] += heat * seconds / 3600
                sums[1] += energy
        if (room := readings.get(CONF_ROOM)) is not None:
            day.add("room", room * seconds)
            day.add("room_s", seconds)
        flow = readings.get(CONF_FLOW)
        if running and mode == HEATING and flow is not None:
            day.add("flow", flow * seconds)
            day.add("flow_s", seconds)
        if mode == HOT_WATER and running:
            day.add("hw_runtime", seconds)
        # Also without the compressor: the immersion heater can make hot water alone.
        if mode == HOT_WATER and energy is not None:
            day.add("hw_energy", energy)
        if mode == HOT_WATER and self.last_mode not in (HOT_WATER, None):
            day.add("hw_charges", 1)
        self.last_mode = mode

    def _add_spread(
        self,
        day: Day,
        previous: datetime,
        now: datetime,
        readings: dict[str, float | None],
        *,
        high: bool,
    ) -> None:
        """Add the spread of one tick of heating, once it has settled."""
        if (readings.get(CONF_DEFROST) or 0.0) >= DEFROST_ON:
            self.heating_since = None
            return
        if self.heating_since is None:
            self.heating_since = now
        supply, back = readings.get(CONF_SUPPLY), readings.get(CONF_RETURN)
        if (
            supply is None
            or back is None
            or previous - self.heating_since < SETTLING_TIME
        ):
            return
        seconds = (now - previous).total_seconds()
        for key in ("spread", "spread_high" if high else "spread_low"):
            day.add(key, (supply - back) * seconds)
            day.add(f"{key}_s", seconds)

    def _energy_step(self, readings: dict[str, float | None]) -> float | None:
        """Return the electricity of the last tick in kWh for a meter."""
        meter = readings.get(CONF_ENERGY) if self.energy_kind == "energy" else None
        previous, self.last_energy = self.last_energy, meter
        if meter is None or previous is None:
            return None
        step = meter - previous
        return step if 0 <= step <= MAX_ENERGY_STEP else None

    def defrost(
        self,
        timestamp: datetime,
        active: bool,
        outdoor: float | None,
        *,
        known_end: bool = True,
    ) -> None:
        """Record the start or the end of a defrost.

        A defrost whose end is unknown (restart, gap in the readings) or that
        lasted implausibly long is dropped instead of counted with a wrong length.
        """
        last = self.defrosts[-1] if self.defrosts else None
        if active and (last is None or last.seconds is not None):
            self.defrosts.append(Defrost(timestamp, None, outdoor))
        elif not active and last is not None and last.seconds is None:
            seconds = (timestamp - last.start).total_seconds()
            if known_end and 0 <= seconds <= MAX_DEFROST_SECONDS:
                last.seconds = seconds
            else:
                self.defrosts.pop()
        cutoff = timestamp - DEFROST_WINDOW - timedelta(days=1)
        self.defrosts = [item for item in self.defrosts if item.start >= cutoff]

    def log_change(self, entry: dict[str, Any], size: int) -> None:
        """Remember a write to the heat pump."""
        self.changes = [*self.changes, entry][-size:]

    def _prune(self, today: date) -> None:
        """Drop old days and months."""
        if len(self.days) > MONITOR_DAYS:
            for key in sorted(self.days)[: len(self.days) - MONITOR_DAYS]:
                del self.days[key]
        oldest = (today.replace(day=1) - timedelta(days=31 * MONTHS_KEPT)).strftime(
            "%Y-%m"
        )
        for old in [cop for cop in self.cop if cop[0] < oldest]:
            del self.cop[old]

    # --- Evaluation ----------------------------------------------------------

    def recent(self, today: date, count: int) -> list[Day]:
        """Return the last days before today that have readings."""
        keys = sorted(key for key in self.days if key < today.isoformat())
        return [self.days[key] for key in keys[-count:]]

    def mean_of(self, today: date, count: int, key: str) -> float | None:
        """Return the time-weighted mean of a value over the last days."""
        days = self.recent(today, count)
        return _ratio(
            sum(day.get(key) for day in days),
            sum(day.get(f"{key}_s") for day in days),
            2,
        )

    def months(self) -> list[dict[str, Any]]:
        """Return electricity, degree days and performance per month."""
        rows: dict[str, dict[str, float]] = {}
        for key, day in self.days.items():
            row = rows.setdefault(
                key[:7], {"kwh": 0.0, "hw_kwh": 0.0, "kd": 0.0, "days": 0.0}
            )
            if day.get("energy_s") >= FULL_DAY and day.degree_days is not None:
                row["kwh"] += day.get("energy")
                row["hw_kwh"] += day.get("hw_energy")
                row["kd"] += day.degree_days
                row["days"] += 1
        for (month, _band, mode), (heat, energy) in self.cop.items():
            row = rows.setdefault(
                month, {"kwh": 0.0, "hw_kwh": 0.0, "kd": 0.0, "days": 0.0}
            )
            row[f"heat_{mode}"] = row.get(f"heat_{mode}", 0.0) + heat
            row[f"el_{mode}"] = row.get(f"el_{mode}", 0.0) + energy
        result = []
        for month in sorted(rows, reverse=True):
            row = rows[month]
            heat = sum(row.get(f"heat_{mode}", 0.0) for mode in (HEATING, HOT_WATER))
            energy = sum(
                row.get(f"el_{mode}", 0.0) for mode in (HEATING, HOT_WATER, IDLE)
            )
            # Hot water does not depend on the weather, so it must not count here.
            heating_kwh = row["kwh"] - row["hw_kwh"]
            result.append(
                {
                    "month": month,
                    "days": int(row["days"]),
                    "kwh": round(row["kwh"], 1),
                    "heating_kwh": round(heating_kwh, 1),
                    "degree_days": round(row["kd"]),
                    "kwh_per_kd": _ratio(heating_kwh, row["kd"], 2),
                    "cop_heating": _ratio(
                        row.get(f"heat_{HEATING}", 0.0), row.get(f"el_{HEATING}", 0.0)
                    ),
                    "cop_hot_water": _ratio(
                        row.get(f"heat_{HOT_WATER}", 0.0),
                        row.get(f"el_{HOT_WATER}", 0.0),
                    ),
                    "cop_total": _ratio(heat, energy) if energy >= 1 else None,
                }
            )
        return result

    def cop_bands(self) -> list[dict[str, Any]]:
        """Return the performance per outdoor band and mode, all months."""
        sums: dict[int, dict[str, list[float]]] = {}
        for (_month, band, mode), (heat, energy) in self.cop.items():
            pair = sums.setdefault(band, {}).setdefault(mode, [0.0, 0.0])
            pair[0] += heat
            pair[1] += energy
        rows = []
        for band in sorted(sums, reverse=True):
            row: dict[str, Any] = {"from": band, "to": band + TEMPERATURE_BAND}
            for mode in (HEATING, HOT_WATER):
                heat, energy = sums[band].get(mode, [0.0, 0.0])
                row[f"cop_{mode}"] = _ratio(heat, energy) if energy >= 1 else None
            rows.append(row)
        return rows

    def cop_compared(self, month: str, band: int) -> tuple[float | None, float | None]:
        """Return the heating performance of this month and of earlier months.

        Both in the same outdoor band, so the weather does not decide.
        """
        now_heat, now_energy = self.cop.get((month, band, HEATING), [0.0, 0.0])
        heat = energy = 0.0
        for (other, other_band, mode), (part, used) in self.cop.items():
            if other < month and other_band == band and mode == HEATING:
                heat += part
                energy += used
        current = _ratio(now_heat, now_energy) if now_energy >= 1 else None
        earlier = _ratio(heat, energy) if energy >= MIN_REFERENCE_KWH else None
        # Without heat (e.g. a broken sensor) there is nothing to compare with.
        return current, earlier or None

    def defrost_stats(self, now: datetime) -> dict[str, float | None]:
        """Return length and spacing of the defrosts of the last 14 days."""
        recent = [item for item in self.defrosts if item.start >= now - DEFROST_WINDOW]
        lengths = [item.seconds for item in recent if item.seconds is not None]
        gaps = [
            (later.start - earlier.start).total_seconds()
            for earlier, later in pairwise(recent)
            if later.start - earlier.start < MAX_DEFROST_GAP
        ]
        return {
            "duration_min": round(sum(lengths) / len(lengths) / 60, 1)
            if lengths
            else None,
            "longest_min": round(max(lengths) / 60, 1) if lengths else None,
            "interval_min": round(sum(gaps) / len(gaps) / 60) if gaps else None,
        }

    def long_defrosts(self, now: datetime) -> tuple[int, int]:
        """Return how many defrosts were measured in 14 days and how many were long."""
        lengths = [
            item.seconds
            for item in self.defrosts
            if item.seconds is not None and item.start >= now - DEFROST_WINDOW
        ]
        long = sum(seconds >= DEFROST_LONG_MINUTES * 60 for seconds in lengths)
        return len(lengths), long

    def charging_days(self, today: date) -> int:
        """Return the days before today with readings of BT6 for most of the day."""
        return sum(
            day.get("charging_s") >= FULL_DAY
            for key, day in self.days.items()
            if key < today.isoformat()
        )

    def set_charging_source(self, source: str | None) -> None:
        """Count the days with readings of BT6 again after a change of the sensor.

        Without this, a wrong sensor would keep its warning after it was replaced.
        """
        if source is None or source == self.charging_source:
            return
        for day in self.days.values():
            day.values.pop("charging_s", None)
        self.charging_source = source

    def mild_defrosts(
        self, now: datetime, time_zone: tzinfo, limit: float
    ) -> MildDefrosts:
        """Count the defrosts above +7 °C of the last 14 days."""
        mild = [
            (item.start.astimezone(time_zone).date(), item.outdoor)
            for item in self.defrosts
            if item.outdoor is not None
            and item.outdoor > MILD_DEFROST_FROM
            and item.start >= now - DEFROST_WINDOW
        ]
        per_day = Counter(day for day, _outdoor in mild)
        return MildDefrosts(
            total=len(mild),
            today=per_day[now.astimezone(time_zone).date()],
            most_per_day=max(per_day.values(), default=0),
            above_limit=sum(outdoor > limit for _day, outdoor in mild),
        )

    def defrost_bands(self, now: datetime, today: date) -> list[dict[str, Any]]:
        """Return defrosts per day for each outdoor band, last 14 days."""
        seconds: dict[int, float] = {}
        for day in [*self.recent(today, 14), self.days.get(today.isoformat(), Day())]:
            for band, part in day.bands.items():
                seconds[band] = seconds.get(band, 0.0) + part
        counts: dict[int, list[float]] = {}
        for item in self.defrosts:
            if item.outdoor is None or item.start < now - DEFROST_WINDOW:
                continue
            pair = counts.setdefault(band_of(item.outdoor), [0, 0.0])
            pair[0] += 1
            pair[1] += item.seconds or 0.0
        rows = []
        for band in sorted(seconds, reverse=True):
            days = seconds[band] / DAY_SECONDS
            count, total = counts.get(band, [0, 0.0])
            if days < MIN_BAND_DAYS:
                continue
            rows.append(
                {
                    "from": band,
                    "to": band + TEMPERATURE_BAND,
                    "per_day": round(count / days, 1),
                    "duration_min": round(total / count / 60, 1) if count else None,
                    "days": round(days, 1),
                }
            )
        return rows

    # --- Storage ---------------------------------------------------------------

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable representation."""
        return {
            "days": {
                key: {
                    "values": day.values,
                    "bands": {str(band): part for band, part in day.bands.items()},
                    "gm_min": day.gm_min,
                }
                for key, day in self.days.items()
            },
            "cop": [[*key, *values] for key, values in self.cop.items()],
            "defrosts": [
                [item.start.isoformat(), item.seconds, item.outdoor]
                for item in self.defrosts
            ],
            "legionella": self.legionella.isoformat() if self.legionella else None,
            "charging_source": self.charging_source,
            "changes": self.changes,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        """Restore from the stored representation."""
        legionella = data.get("legionella")
        return cls(
            days={
                key: Day(
                    values=dict(item["values"]),
                    bands={int(band): part for band, part in item["bands"].items()},
                    gm_min=item["gm_min"],
                )
                for key, item in data["days"].items()
            },
            cop={
                (month, band, mode): [heat, energy]
                for month, band, mode, heat, energy in data["cop"]
            },
            defrosts=[
                Defrost(datetime.fromisoformat(start), seconds, outdoor)
                for start, seconds, outdoor in data["defrosts"]
            ],
            legionella=datetime.fromisoformat(legionella) if legionella else None,
            # Missing in data stored before version 1.15.1
            charging_source=data.get("charging_source"),
            changes=list(data.get("changes", [])),
        )
