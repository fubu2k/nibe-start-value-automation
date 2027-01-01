"""Long-term monitoring per day and month, free of Home Assistant imports.

Collects what the zone evaluation does not: electricity and heat per operating
mode, degree days, spread and flow, hot water and the length of defrosts.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, tzinfo
from itertools import pairwise
import math
from typing import Any, Self

from .activity import CHANGES_PER_DAY, Actor, sender, shortened, without_oldest
from .const import (
    CHANGE_LOG_SIZE,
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
    CONF_START_VALUE,
    CONF_SUPPLY,
    CONF_SUPPLY_CALC,
    COOLING_DEGREE_BASE,
    COOLING_DEGREE_FROM,
    DEFAULT_HIGH_OUTPUT_FROM,
    DEFROST_LONG_MINUTES,
    EVENTS_MAX,
    EXTERNAL,
    MILD_DEFROST_FROM,
    MONITOR_DAYS,
    READING_LIMITS,
    STORED_SUM_MAX,
)
from .history import (
    DEFROST_FOLLOW_UP,
    DEFROST_ON,
    MAX_ENERGY_STEP,
    restore_items,
    stored_number,
    stored_time,
)

TEMPERATURE_BAND = 3
MAX_GAP = timedelta(minutes=5)
# After a longer outage, nobody knows on which day the electricity was used (our
# own value).
MISSED_ENERGY_GAP = timedelta(hours=6)
# A step of the meter that covers this many seconds more than one look was
# counted while readings were missing.
METER_SLACK = 30.0
DAY_SECONDS = 86400
# A day counts for degree days only with readings for most of it.
FULL_DAY = 0.9 * DAY_SECONDS
# VDI 3807: degree days below a heating limit of 15 °C against 20 °C inside
INSIDE = 20.0
HEATING_LIMIT = 15.0
HEATING, HOT_WATER, IDLE = "heating", "hot_water", "idle"
# Only used while cooling is evaluated. Without it, cooling counts as idle.
COOLING = "cooling"
MODES = (HEATING, HOT_WATER, IDLE, COOLING)
DEFROST_WINDOW = timedelta(days=14)
MONTHS_KEPT = 24
MIN_REFERENCE_KWH = 2.0
# With less electricity, a performance factor says nothing yet.
MIN_COP_KWH = 1.0
MIN_BAND_DAYS = 0.25
MAX_DEFROST_GAP = timedelta(hours=12)
# The F2040 ends a defrost after 8 min 20 s. With a reading every 5 minutes, it can
# look up to 5 minutes longer. Even longer means a gap in the readings.
MAX_DEFROST_SECONDS = 15 * 60
# A defrost that myUplink missed. Only the start counter shows that it happened.
UNKNOWN_LENGTH = 0.0
# The estimate of the runtime needs this much heating within 7 days and the supply
# at least this far above its target (our own values).
MIN_ABOVE_SECONDS = 3 * 3600
MIN_ABOVE = 0.5
# The operating mode of a start is only reliable after a moment. If it stays
# unknown, the start is left out.
START_SETTLE = timedelta(minutes=2)
START_TIMEOUT = timedelta(minutes=10)
# Hot water this soon after a run could have been part of it (our own value).
SOON_AFTER_RUN = timedelta(minutes=30)
WEEK_DAYS = 7
# Earlier days count as similar weather within 2 K. At least three of them are
# needed before the electricity of today is compared (our own values).
USUAL_BAND = 2.0
USUAL_MIN_DAYS = 3
# Supply and return need this long to settle after a compressor start, a defrost
# or hot water. Until then, the spread says nothing (our own value).
SETTLING_TIME = timedelta(minutes=15)
# Cooling runs are often short, so the spread counts earlier there (our own
# value).
COOLING_SETTLING_TIME = timedelta(minutes=5)

# Sums per month and outdoor band while heating, once supply and return have settled:
# seconds, supply, return, seconds with a reading of the flow, and the flow
HEAT_TIME, HEAT_SUPPLY, HEAT_RETURN, HEAT_FLOW_TIME, HEAT_FLOW = range(5)
HEAT_SUMS = 5
# A row needs this much heating (our own value).
HEAT_ROW_SECONDS = 30 * 60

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
    # Supply above its target while heating, in runs that began with heating,
    # since 1.19. The estimate of the runtime needs it.
    "above",
    "above_s",
    # Starts of the compressor from standstill, since 1.20: time they were
    # followed, all of them, for hot water, and for hot water soon after a run
    "run_s",
    "run_starts",
    "hw_starts",
    "hw_soon",
    # Water flow during a defrost, since 1.30
    "defrost_flow",
    "defrost_flow_s",
    # Cooling, since 1.17 and only while cooling is evaluated: compressor
    # runtime, electricity and cooling energy, means while the compressor
    # cools, and the runs that were seen to start, to end and to end at the
    # minimum supply temperature
    "cool_runtime",
    "cool_energy",
    "cool_cold",
    "cool_spread",
    "cool_spread_s",
    "cool_flow",
    "cool_flow_s",
    "cool_frequency",
    "cool_frequency_s",
    "cool_runs",
    "cool_ends",
    "cool_aborts",
    # For the hints: time in which cooling was detected, target for the supply
    # while the compressor cools, time with the supply too close to the dew
    # point, and time that was warm enough
    "cool_active_s",
    "cool_target",
    "cool_target_s",
    "cool_dew_s",
    "cool_warm_s",
    # Electricity and cooling energy of times without the other one, since
    # 1.22.1. Both are part of the sums above, but not of the performance factor.
    "cool_energy_alone",
    "cool_cold_alone",
)


def band_of(outdoor: float) -> int:
    """Return the lower edge of the 3-degree band."""
    return math.floor(outdoor / TEMPERATURE_BAND) * TEMPERATURE_BAND


def mode_of(priority: float | None) -> str:
    """Return the operating mode for the NIBE priority."""
    if priority is None:
        return IDLE
    return {30: HEATING, 20: HOT_WATER}.get(round(priority), IDLE)


def _covers(elapsed: float | None, seconds: float) -> bool:
    """Return whether the step of a meter belongs to this look alone.

    Otherwise the meter was gone before and counted for longer.
    """
    return (
        elapsed is not None
        and 0 < elapsed <= MAX_GAP.total_seconds()
        and seconds <= elapsed + METER_SLACK
    )


def _cop(row: dict[str, float], mode: str) -> float | None:
    """Return heat divided by electricity, None with too little electricity."""
    electricity = row.get(f"el_{mode}", 0.0)
    if electricity < MIN_COP_KWH:
        return None
    return _ratio(row.get(f"heat_{mode}", 0.0), electricity)


def _ratio(part: float, whole: float, digits: int = 1) -> float | None:
    """Return part / whole or None without a base."""
    return round(part / whole, digits) if whole > 0 else None


@dataclass(frozen=True, slots=True)
class MeterStep:
    """Electricity between two readings of a meter."""

    energy: float | None = None
    # Time between the two readings
    seconds: float = 0.0
    # What the heat pump did at the reading before
    before: str | None = None


@dataclass(slots=True)
class Day:
    """Sums of one local day."""

    values: dict[str, float] = field(default_factory=dict)
    bands: dict[int, float] = field(default_factory=dict)
    gm_min: float | None = None
    # Smallest distance of the degree minutes to the start value of that moment.
    # The start value can change during the day.
    gap_min: float | None = None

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

    @property
    def cooling_degree_days(self) -> float | None:
        """Return the cooling degree days of a complete day, else None.

        Eurostat: the daily mean minus 21 °C, only on days with a mean of 24 °C
        or more.
        """
        mean = self.outdoor_mean
        if mean is None or self.get("outdoor_s") < FULL_DAY:
            return None
        return mean - COOLING_DEGREE_BASE if mean >= COOLING_DEGREE_FROM else 0.0


@dataclass(frozen=True, slots=True)
class CoolingTick:
    """What the monitor needs to know about cooling. Only read, never written."""

    # Cooling is detected
    active: bool
    # A cooling run of the compressor is going on
    running: bool
    # Counter of the cooling energy in kWh, None without a source
    cold_meter: float | None = None
    # Target for the supply in °C, None without a source
    target: float | None = None
    # The supply is too close to the dew point
    dew_close: bool = False
    # The outdoor average is at or above "start cooling"
    warm: bool = False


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


@dataclass(frozen=True, slots=True)
class HotWaterStarts:
    """Starts of the compressor within the last 7 days."""

    # Averages per day
    all: float
    hot_water: float
    # Number of starts for hot water soon after a run
    soon: int
    # Full days the figures are based on, at most 7
    days: int = WEEK_DAYS


@dataclass(frozen=True, slots=True)
class UsualEnergy:
    """Electricity of a whole day in the weather of today."""

    kwh: float
    # Outdoor temperature of today so far, in full degrees
    outdoor: int
    # Number of earlier days it is based on
    days: int


@dataclass(slots=True)
class RunWatch:
    """Follows when the compressor starts from standstill, and what for."""

    running: bool | None = None
    stopped: datetime | None = None
    # When a defrost was last reported
    defrost: datetime | None = None
    # The heat pump did something else than hot water during the standstill
    paused: bool = False
    started: datetime | None = None
    # Whether the start came soon after a run
    soon: bool = False

    def follow(
        self, now: datetime, *, running: bool, mode: str, defrost: bool
    ) -> str | None:
        """Process one tick. Return the mode of a start once it is known."""
        before, self.running = self.running, running
        if defrost:
            self.defrost = now
        if not running:
            if before:
                self.stopped, self.paused = now, False
            self.paused = self.paused or mode != HOT_WATER
            self.started = None
            return None
        if before is False and self.paused and not self._after_defrost(now):
            self.started = now
            self.soon = (
                self.stopped is not None and now - self.stopped <= SOON_AFTER_RUN
            )
        if self.started is None or now - self.started < START_SETTLE:
            return None
        if mode == IDLE and now - self.started < START_TIMEOUT:
            return None
        self.started = None
        return None if mode == IDLE else mode

    def _after_defrost(self, now: datetime) -> bool:
        """Return whether a start only continues the run before a defrost."""
        return self.defrost is not None and now - self.defrost < DEFROST_FOLLOW_UP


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
    # (month, band) -> sums of the settled heating, see HEAT_SUMS
    heating_bands: dict[tuple[str, int], list[float]] = field(default_factory=dict)
    # The stored data comes from before version 1.30 and does not know them yet.
    bands_missing: bool = False
    last_tick: datetime | None = None
    last_mode: str | None = None
    last_energy: float | None = None
    last_energy_at: datetime | None = None
    # Entity of the meter that the last reading belongs to
    energy_source: str | None = None
    # What the heat pump did at the last reading of the meter
    last_energy_mode: str | None = None
    energy_kind: str | None = None
    # Since when the compressor heats without a break, None if it does not
    heating_since: datetime | None = None
    # Whether the current run began with heating, None while it is unknown
    pure_heating: bool | None = None
    runs: RunWatch = field(default_factory=RunWatch)
    # A start from standstill that fell into an outage or a restart. Not stored.
    unseen_start: datetime | None = None
    # The running defrost began during a restart, so nobody knows since when.
    defrost_unseen: bool = False
    # The same for cooling
    cooling_since: datetime | None = None
    # The last reading of the counter for the cooling energy, and its entity
    last_cold: float | None = None
    last_cold_at: datetime | None = None
    cold_source: str | None = None

    # --- Updates -------------------------------------------------------------

    def tick(
        self,
        now: datetime,
        local: datetime,
        readings: dict[str, float | None],
        legionella_temp: float,
        high_output_from: float = DEFAULT_HIGH_OUTPUT_FROM,
        *,
        cooling: CoolingTick | None = None,
    ) -> None:
        """Add the time since the last call.

        "cooling" is None unless cooling is evaluated. Then everything is
        counted as before version 1.17.
        """
        previous, self.last_tick = self.last_tick, now
        mode = mode_of(readings.get(CONF_PRIORITY))
        if cooling is not None and cooling.active:
            mode = COOLING
        gap = previous is None or not timedelta(0) < now - previous <= MAX_GAP
        energy = self._meter(now, local, previous, mode, readings)
        cold = self._cold_step(now, local, previous, cooling)
        if previous is None or gap:
            self.last_mode = None
            # What happened in between is unknown, so the settling starts again.
            self.heating_since = None
            self.cooling_since = None
            self.runs = RunWatch()
            return
        seconds = (now - previous).total_seconds()
        day = self.days.setdefault(local.date().isoformat(), Day())
        frequency = readings.get(CONF_FREQUENCY)
        running = frequency is not None and frequency > 0
        if self.energy_kind == "power":
            power = readings.get(CONF_ENERGY)
            energy = (
                power * seconds / 3600 if power is not None and power >= 0 else None
            )

        self._add_starts(day, now, seconds, readings, mode=mode, running=running)
        if frequency is not None:
            # Without a reading, the run goes on as far as anybody knows.
            self._add_above(day, seconds, readings, mode=mode, running=running)
        self._add_day(
            day, local, seconds, readings, energy=energy, mode=mode, running=running
        )
        if frequency is not None and running and mode == HEATING:
            self._add_spread(
                day,
                previous,
                now,
                readings,
                month=local.strftime("%Y-%m"),
                high=frequency >= high_output_from,
            )
        else:
            self.heating_since = None
        if cooling is not None:
            self._add_cold(day, cold, energy, mode)
            self._add_cooling(day, previous, now, readings, cooling)
        charging = readings.get(CONF_HOT_WATER_CHARGING)
        if charging is not None:
            day.add("charging_s", seconds)
            if charging >= legionella_temp:
                self.legionella = now
        self._add_degree_minutes(day, readings)
        flow = readings.get(CONF_FLOW)
        if flow is not None and (readings.get(CONF_DEFROST) or 0.0) >= DEFROST_ON:
            day.add("defrost_flow", flow * seconds)
            day.add("defrost_flow_s", seconds)
        self._prune(local.date())

    @staticmethod
    def _add_degree_minutes(day: Day, readings: dict[str, float | None]) -> None:
        """Remember the lowest degree minutes and their distance to the start value."""
        if (gm := readings.get(CONF_DEGREE_MINUTES)) is None:
            return
        day.gm_min = gm if day.gm_min is None else min(day.gm_min, gm)
        if (start := readings.get(CONF_START_VALUE)) is not None:
            gap = gm - start
            day.gap_min = gap if day.gap_min is None else min(day.gap_min, gap)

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
            # Cooling makes no heat, so it has no place in the performance.
            if (
                heat is not None
                and heat >= 0
                and outdoor is not None
                and mode != COOLING
            ):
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
        if mode == COOLING and energy is not None:
            day.add("cool_energy", energy)
        self._add_charge(day, readings, mode)

    def _add_charge(
        self, day: Day, readings: dict[str, float | None], mode: str
    ) -> None:
        """Count a hot water charge when it begins."""
        if readings.get(CONF_PRIORITY) is None and mode != COOLING:
            # During an outage the mode is unknown. The last known one stays, so
            # that a charge that goes on afterwards is not counted twice.
            return
        if mode == HOT_WATER and self.last_mode not in (HOT_WATER, None):
            day.add("hw_charges", 1)
        self.last_mode = mode

    def _add_starts(
        self,
        day: Day,
        now: datetime,
        seconds: float,
        readings: dict[str, float | None],
        *,
        mode: str,
        running: bool,
    ) -> None:
        """Count the starts from standstill and what they were for."""
        if readings.get(CONF_FREQUENCY) is None:
            # What happens during an outage is unknown.
            self.runs = RunWatch()
            return
        day.add("run_s", seconds)
        if (unseen := self.unseen_start) is not None:
            self.unseen_start = None
            if running and now - unseen <= MAX_GAP:
                self.runs = RunWatch(running=True, started=unseen)
        defrost = (readings.get(CONF_DEFROST) or 0.0) >= DEFROST_ON
        started = self.runs.follow(now, running=running, mode=mode, defrost=defrost)
        if started is None:
            return
        day.add("run_starts", 1)
        if started == HOT_WATER:
            day.add("hw_starts", 1)
            if self.runs.soon:
                day.add("hw_soon", 1)

    def hot_water_starts(self, today: date) -> HotWaterStarts | None:
        """Return the starts of the last 7 days, None before one full day."""
        first = (today - timedelta(days=WEEK_DAYS - 1)).isoformat()
        days = [
            day for key, day in self.days.items() if first <= key <= today.isoformat()
        ]
        span = sum(day.get("run_s") for day in days) / DAY_SECONDS
        if span < 1:
            return None
        return HotWaterStarts(
            all=round(sum(day.get("run_starts") for day in days) / span, 1),
            hot_water=round(sum(day.get("hw_starts") for day in days) / span, 1),
            soon=round(sum(day.get("hw_soon") for day in days)),
            # The window is today and the six days before, so it is never quite 7.
            days=WEEK_DAYS if span >= WEEK_DAYS - 1 else max(math.floor(span), 1),
        )

    @property
    def days_recorded(self) -> int:
        """Return how many days have readings.

        A look at the recorder also creates days about which it knows nothing.
        """
        return sum(
            1 for day in self.days.values() if day.values or day.gm_min is not None
        )

    def usual_energy(self, today: date) -> UsualEnergy | None:
        """Return the electricity of earlier days with weather like today.

        None without readings of today or with fewer than three such days.
        """
        current = self.days.get(today.isoformat())
        outdoor = None if current is None else current.outdoor_mean
        if outdoor is None:
            return None
        amounts = [
            day.get("energy") / day.get("energy_s") * DAY_SECONDS
            for key, day in self.days.items()
            if key < today.isoformat()
            and day.get("energy_s") >= FULL_DAY
            and day.get("outdoor_s") >= FULL_DAY
            and (mean := day.outdoor_mean) is not None
            and abs(mean - outdoor) <= USUAL_BAND
        ]
        if len(amounts) < USUAL_MIN_DAYS:
            return None
        return UsualEnergy(
            round(sum(amounts) / len(amounts), 1), round(outdoor), len(amounts)
        )

    def _add_above(
        self,
        day: Day,
        seconds: float,
        readings: dict[str, float | None],
        *,
        mode: str,
        running: bool,
    ) -> None:
        """Add how far the supply is above its target while heating.

        After hot water, the supply is still hot. Such runs are left out.
        """
        if not running:
            self.pure_heating = None
            return
        if self.pure_heating is None:
            # Right after a start, the mode may not be reported yet.
            if mode != IDLE:
                self.pure_heating = mode == HEATING
        elif mode != HEATING:
            self.pure_heating = False
        supply, target = readings.get(CONF_SUPPLY), readings.get(CONF_SUPPLY_CALC)
        if self.pure_heating and supply is not None and target is not None:
            day.add("above", (supply - target) * seconds)
            day.add("above_s", seconds)

    def supply_above_target(self, today: date) -> float | None:
        """Return the mean of the last 7 days in K, None without enough heating."""
        days = [*self.recent(today, 7), self.days.get(today.isoformat(), Day())]
        seconds = sum(day.get("above_s") for day in days)
        if seconds < MIN_ABOVE_SECONDS:
            return None
        mean = sum(day.get("above") for day in days) / seconds
        # Below this, the estimate would be endless or wrong.
        return round(mean, 2) if mean >= MIN_ABOVE else None

    def _add_spread(
        self,
        day: Day,
        previous: datetime,
        now: datetime,
        readings: dict[str, float | None],
        *,
        month: str,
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
        if (outdoor := readings.get(CONF_OUTDOOR)) is None:
            return
        sums = self.heating_bands.setdefault(
            (month, band_of(outdoor)), [0.0] * HEAT_SUMS
        )
        sums[HEAT_TIME] += seconds
        sums[HEAT_SUPPLY] += supply * seconds
        sums[HEAT_RETURN] += back * seconds
        if (flow := readings.get(CONF_FLOW)) is not None:
            sums[HEAT_FLOW_TIME] += seconds
            sums[HEAT_FLOW] += flow * seconds

    def _add_cooling(
        self,
        day: Day,
        previous: datetime,
        now: datetime,
        readings: dict[str, float | None],
        cooling: CoolingTick,
    ) -> None:
        """Add one tick while cooling is evaluated, most of it only during a run."""
        seconds = (now - previous).total_seconds()
        if cooling.warm:
            day.add("cool_warm_s", seconds)
        if cooling.active:
            day.add("cool_active_s", seconds)
            if cooling.dew_close:
                day.add("cool_dew_s", seconds)
        if not cooling.running:
            self.cooling_since = None
            return
        if self.cooling_since is None:
            self.cooling_since = now
        if cooling.target is not None:
            day.add("cool_target", cooling.target * seconds)
            day.add("cool_target_s", seconds)
        day.add("cool_runtime", seconds)
        frequency = readings.get(CONF_FREQUENCY)
        if frequency is not None and frequency > 0:
            day.add("cool_frequency", frequency * seconds)
            day.add("cool_frequency_s", seconds)
        if (flow := readings.get(CONF_FLOW)) is not None:
            day.add("cool_flow", flow * seconds)
            day.add("cool_flow_s", seconds)
        supply, back = readings.get(CONF_SUPPLY), readings.get(CONF_RETURN)
        if (
            supply is None
            or back is None
            or previous - self.cooling_since < COOLING_SETTLING_TIME
        ):
            return
        # While cooling, the water that comes back is the warmer one.
        day.add("cool_spread", (back - supply) * seconds)
        day.add("cool_spread_s", seconds)

    def _cold_step(
        self,
        now: datetime,
        local: datetime,
        previous: datetime | None,
        cooling: CoolingTick | None,
    ) -> float | None:
        """Return the cooling energy of this look in kWh, None if it is unknown.

        The last reading stays during an outage and a restart, as for the
        electricity. What was made in between is added to the days, but stays out
        of the performance factor.
        """
        if cooling is None:
            self.last_cold = self.last_cold_at = None
            return None
        if (meter := cooling.cold_meter) is None:
            return None
        before, self.last_cold = self.last_cold, meter
        since, self.last_cold_at = self.last_cold_at, now
        if (
            before is None
            or since is None
            or not (timedelta(0) < now - since <= MISSED_ENERGY_GAP)
            or not 0 <= meter - before <= MAX_ENERGY_STEP
        ):
            return None
        step, seconds = meter - before, (now - since).total_seconds()
        elapsed = None if previous is None else (now - previous).total_seconds()
        if _covers(elapsed, seconds):
            return step
        for day, share in self._shares(local, seconds):
            day.add("cool_cold", step * share)
            day.add("cool_cold_alone", step * share)
        return None

    @staticmethod
    def _add_cold(
        day: Day, cold: float | None, energy: float | None, mode: str
    ) -> None:
        """Add the cooling energy of one look and mark what has no counterpart."""
        if cold:
            day.add("cool_cold", cold)
            if energy is None:
                day.add("cool_cold_alone", cold)
        elif cold is None and energy is not None and mode == COOLING:
            day.add("cool_energy_alone", energy)

    def cooling_run(
        self, local: datetime, *, started: bool, ended: bool, aborted: bool
    ) -> None:
        """Count a cooling run that started, ended or ended at the limit."""
        day = self.days.setdefault(local.date().isoformat(), Day())
        for key, happened in (
            ("cool_runs", started),
            ("cool_ends", ended),
            ("cool_aborts", aborted),
        ):
            if happened:
                day.add(key, 1)

    def cooling_runtime(self, start: datetime, end: datetime) -> float:
        """Return the seconds the compressor cooled between two local times.

        The sums are kept per day. Of the first day, the share after "start"
        counts, as if the heat pump had cooled evenly over that day.
        """
        total = 0.0
        day = start.date()
        while day <= end.date():
            seconds = self.days.get(day.isoformat(), Day()).get("cool_runtime")
            if day == start.date():
                passed = (
                    start - start.replace(hour=0, minute=0, second=0, microsecond=0)
                ).total_seconds()
                seconds *= max(1 - passed / DAY_SECONDS, 0.0)
            total += seconds
            day += timedelta(days=1)
        return total

    def _meter(
        self,
        now: datetime,
        local: datetime,
        previous: datetime | None,
        mode: str,
        readings: dict[str, float | None],
    ) -> float | None:
        """Return the electricity of this look, None if it is added as missed."""
        step = self._energy_step(now, mode, readings)
        elapsed = None if previous is None else (now - previous).total_seconds()
        if _covers(elapsed, step.seconds):
            return step.energy
        # The meter was gone for longer than this look covers, also for a minute.
        # So this is not the electricity of this minute and gets no mode of its own.
        self._add_missed(local, step)
        return None

    def _energy_step(
        self, now: datetime, mode: str, readings: dict[str, float | None]
    ) -> MeterStep:
        """Return the electricity since the last reading of a meter in kWh.

        The last reading stays during an outage and a restart. So what the heat
        pump used in between is not lost, unless that was too long ago.
        """
        meter = readings.get(CONF_ENERGY) if self.energy_kind == "energy" else None
        if meter is None:
            return MeterStep()
        previous, self.last_energy = self.last_energy, meter
        since, self.last_energy_at = self.last_energy_at, now
        before, self.last_energy_mode = self.last_energy_mode, mode
        if (
            previous is None
            or since is None
            or not (timedelta(0) < now - since <= MISSED_ENERGY_GAP)
        ):
            return MeterStep()
        step = meter - previous
        return MeterStep(
            step if 0 <= step <= MAX_ENERGY_STEP else None,
            (now - since).total_seconds(),
            before,
        )

    def set_energy_source(self, source: str | None) -> None:
        """Forget the last reading of the meter if another meter was chosen.

        Otherwise the difference between two meters would count as electricity.
        """
        if source != self.energy_source:
            self.last_energy = self.last_energy_at = self.last_energy_mode = None
            self.energy_source = source

    def set_cold_source(self, source: str | None) -> None:
        """Do the same for the counter of the cooling energy."""
        if source != self.cold_source:
            self.last_cold = self.last_cold_at = None
            self.cold_source = source

    def _shares(self, local: datetime, seconds: float) -> list[tuple[Day, float]]:
        """Return the days of a time span that ends now, with their share of it."""
        midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
        today = min((local - midnight).total_seconds(), seconds) / seconds
        yesterday = (midnight - timedelta(hours=12)).date()
        return [
            (self.days.setdefault(date_.isoformat(), Day()), share)
            for date_, share in ((local.date(), today), (yesterday, 1 - today))
            if share > 0
        ]

    def _add_missed(self, local: datetime, step: MeterStep) -> None:
        """Add the electricity of an outage or a restart, with its time.

        It counts as hot water or cooling if the heat pump did that at the reading
        of the meter before and at this one. A gap over midnight is shared between
        the two days by its time.
        """
        if step.energy is None or step.seconds <= 0:
            return
        kind = step.before if step.before == self.last_energy_mode else None
        extra = {HOT_WATER: "hw_energy", COOLING: "cool_energy"}.get(kind or "")
        for day, share in self._shares(local, step.seconds):
            day.add("energy", step.energy * share)
            day.add("energy_s", step.seconds * share)
            if extra is not None:
                day.add(extra, step.energy * share)
            if extra == "cool_energy":
                day.add("cool_energy_alone", step.energy * share)

    def defrost(
        self,
        timestamp: datetime,
        active: bool,
        outdoor: float | None,
        *,
        known_end: bool = True,
        known_start: bool = True,
    ) -> None:
        """Record the start or the end of a defrost.

        A defrost whose end is unknown (restart, gap in the readings) or that
        lasted implausibly long is dropped instead of counted with a wrong length.
        One whose start is unknown counts, but without a length.
        """
        last = self.defrosts[-1] if self.defrosts else None
        if active and (last is None or last.seconds is not None):
            self.defrosts.append(Defrost(timestamp, None, outdoor))
            self.defrost_unseen = not known_start
        elif not active and last is not None and last.seconds is None:
            seconds = (timestamp - last.start).total_seconds()
            if known_end and 0 <= seconds <= MAX_DEFROST_SECONDS:
                last.seconds = UNKNOWN_LENGTH if self.defrost_unseen else seconds
            else:
                self.defrosts.pop()
            self.defrost_unseen = False
        cutoff = timestamp - DEFROST_WINDOW - timedelta(days=1)
        kept = [item for item in self.defrosts if item.start >= cutoff]
        self.defrosts = kept[-EVENTS_MAX:]

    def missed_defrost(self, timestamp: datetime, outdoor: float | None) -> None:
        """Record a defrost that only the start counter shows."""
        self.defrosts.append(Defrost(timestamp, UNKNOWN_LENGTH, outdoor))
        self.defrosts.sort(key=lambda item: item.start)
        self.defrosts = self.defrosts[-EVENTS_MAX:]

    def log_change(self, entry: dict[str, Any], size: int) -> None:
        """Remember a write to the heat pump.

        After too many changes from outside by the same sender within a day, the
        newest one is continued. No sender pushes out all those of others or our own.
        """
        if entry["result"] == EXTERNAL:
            who, now = sender(entry), stored_time(entry["time"])
            today = [
                index
                for index, item in enumerate(self.changes)
                if item["result"] == EXTERNAL
                and sender(item) == who
                and now - stored_time(item["time"]) < timedelta(days=1)
            ]
            if len(today) >= CHANGES_PER_DAY:
                last = self.changes[today[-1]]
                entry["times"] = last.get("times", 1) + 1
                if last is self.changes[-1]:
                    entry["from"] = last["from"]
                self.changes = [item for item in self.changes if item is not last]
        self.changes = without_oldest(
            [*self.changes, entry],
            size,
            lambda item: sender(item) if item["result"] == EXTERNAL else None,
        )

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
        for past in [key for key in self.heating_bands if key[0] < oldest]:
            del self.heating_bands[past]

    # --- Evaluation ----------------------------------------------------------

    def recent(self, today: date, count: int) -> list[Day]:
        """Return the days with readings among the last days before today.

        After a longer pause there are fewer of them, or none. Days from before
        the pause say nothing about now.
        """
        dates = (today - timedelta(days=back) for back in range(count, 0, -1))
        return [day for date_ in dates if (day := self.days.get(date_.isoformat()))]

    def mean_of(self, today: date, count: int, key: str) -> float | None:
        """Return the time-weighted mean of a value over the last days."""
        days = self.recent(today, count)
        return _ratio(
            sum(day.get(key) for day in days),
            sum(day.get(f"{key}_s") for day in days),
            2,
        )

    def months(self, *, cooling: bool = False) -> list[dict[str, Any]]:
        """Return electricity, degree days and performance per month.

        With "cooling", every month also gets its columns for cooling.
        """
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
                row["cool_kwh"] = row.get("cool_kwh", 0.0) + day.get("cool_energy")
                row["cold_kwh"] = row.get("cold_kwh", 0.0) + day.get("cool_cold")
            row["cool_kd"] = row.get("cool_kd", 0.0) + (day.cooling_degree_days or 0.0)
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
            # The same goes for cooling. Without cooling, its sum is zero.
            heating_kwh = row["kwh"] - row["hw_kwh"] - row.get("cool_kwh", 0.0)
            columns: dict[str, Any] = {}
            if cooling:
                columns = {
                    "cooling_kwh": round(row.get("cool_kwh", 0.0), 1),
                    "cold_kwh": round(row.get("cold_kwh", 0.0), 1),
                    "cooling_degree_days": round(row.get("cool_kd", 0.0), 1),
                }
            result.append(
                {
                    "month": month,
                    "days": int(row["days"]),
                    "kwh": round(row["kwh"], 1),
                    "heating_kwh": round(heating_kwh, 1),
                    "degree_days": round(row["kd"]),
                    "kwh_per_kd": _ratio(heating_kwh, row["kd"], 2),
                    "cop_heating": _cop(row, HEATING),
                    "cop_hot_water": _cop(row, HOT_WATER),
                    "cop_total": _ratio(heat, energy) if energy >= 1 else None,
                }
                | columns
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

    def heating_rows(self, flow_min: float) -> list[dict[str, Any]]:
        """Return supply, return, spread and flow per outdoor band, all months."""
        bands: dict[int, list[float]] = {}
        for (_month, band), sums in self.heating_bands.items():
            total = bands.setdefault(band, [0.0] * HEAT_SUMS)
            for index, value in enumerate(sums):
                total[index] += value
        rows: list[dict[str, Any]] = []
        for band in sorted(bands, reverse=True):
            sums = bands[band]
            seconds = sums[HEAT_TIME]
            if seconds < HEAT_ROW_SECONDS:
                continue
            supply, back = sums[HEAT_SUPPLY] / seconds, sums[HEAT_RETURN] / seconds
            flow = _ratio(sums[HEAT_FLOW], sums[HEAT_FLOW_TIME])
            rows.append(
                {
                    "from": band,
                    "to": band + TEMPERATURE_BAND,
                    "hours": round(seconds / 3600, 1),
                    "supply": round(supply, 1),
                    "return": round(back, 1),
                    "spread": round(supply - back, 1),
                    "flow": flow,
                    "flow_ok": None if flow is None else flow >= flow_min,
                }
            )
        return rows

    def defrost_flow(self, today: date) -> tuple[float | None, float]:
        """Return the mean flow during defrosts in 14 days, and the minutes of it."""
        days = [
            *self.recent(today, DEFROST_WINDOW.days - 1),
            self.days.get(today.isoformat(), Day()),
        ]
        seconds = sum(day.get("defrost_flow_s") for day in days)
        return _ratio(sum(day.get("defrost_flow") for day in days), seconds), (
            seconds / 60
        )

    def cop_compared(self, month: str, band: int) -> tuple[float | None, float | None]:
        """Return the heating performance of this month and of earlier months.

        Both in the same outdoor band, so the weather does not decide. Not rounded,
        because the difference between them is rated.
        """
        now_heat, now_energy = self.cop.get((month, band, HEATING), [0.0, 0.0])
        heat = energy = 0.0
        for (other, other_band, mode), (part, used) in self.cop.items():
            if other < month and other_band == band and mode == HEATING:
                heat += part
                energy += used
        current = now_heat / now_energy if now_energy >= 1 else None
        earlier = heat / energy if energy >= MIN_REFERENCE_KWH else None
        # Without heat (e.g. a broken sensor) there is nothing to compare with.
        return current, earlier or None

    def defrost_stats(self, now: datetime) -> dict[str, float | None]:
        """Return length and spacing of the defrosts of the last 14 days."""
        recent = [item for item in self.defrosts if item.start >= now - DEFROST_WINDOW]
        lengths = [item.seconds for item in recent if item.seconds]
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
            if item.seconds and item.start >= now - DEFROST_WINDOW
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

    def defrost_bands(
        self, now: datetime, today: date, midnight: datetime | None = None
    ) -> list[dict[str, Any]]:
        """Return defrosts per day for each outdoor band, today and 13 days before.

        "midnight" is when today began. Without it, the day begins at 00:00 UTC.
        """
        seconds: dict[int, float] = {}
        # The same days for the time and for the defrosts, not older ones after a
        # pause.
        back = timedelta(days=DEFROST_WINDOW.days - 1)
        first = (today - back).isoformat()
        if midnight is None:
            midnight = datetime.combine(today, time(), tzinfo=now.tzinfo)
        since = midnight - back
        for key, day in self.days.items():
            if not first <= key <= today.isoformat():
                continue
            for band, part in day.bands.items():
                seconds[band] = seconds.get(band, 0.0) + part
        counts: dict[int, list[float]] = {}
        for item in self.defrosts:
            if item.outdoor is None or item.start < since:
                continue
            pair = counts.setdefault(band_of(item.outdoor), [0, 0, 0.0])
            pair[0] += 1
            if item.seconds:
                pair[1] += 1
                pair[2] += item.seconds
        rows = []
        for band in sorted(seconds, reverse=True):
            days = seconds[band] / DAY_SECONDS
            count, measured, total = counts.get(band, [0, 0, 0.0])
            if days < MIN_BAND_DAYS:
                continue
            rows.append(
                {
                    "from": band,
                    "to": band + TEMPERATURE_BAND,
                    "per_day": round(count / days, 1),
                    "duration_min": (
                        round(total / measured / 60, 1) if measured else None
                    ),
                    "days": round(days, 1),
                }
            )
        return rows

    # --- Storage ---------------------------------------------------------------

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable representation."""
        bands: dict[str, Any] = {}
        if not self.bands_missing:
            bands["heating_bands"] = [
                [*key, *sums] for key, sums in self.heating_bands.items()
            ]
        return bands | {
            "days": {
                key: {
                    "values": day.values,
                    "bands": {str(band): part for band, part in day.bands.items()},
                    "gm_min": day.gm_min,
                    "gap_min": day.gap_min,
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
            "defrost_unseen": self.defrost_unseen,
            "last_energy": (
                [self.last_energy, self.last_energy_at.isoformat()]
                if self.last_energy is not None and self.last_energy_at is not None
                else None
            ),
            "energy_source": self.energy_source,
            "last_mode": self.last_energy_mode,
            "last_cold": (
                [self.last_cold, self.last_cold_at.isoformat()]
                if self.last_cold is not None and self.last_cold_at is not None
                else None
            ),
            "cold_source": self.cold_source,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        """Restore from the stored representation. Damaged entries are left out."""
        legionella = data.get("legionella")
        source = data.get("charging_source")
        meter = data.get("energy_source")
        cold = data.get("cold_source")
        mode = data.get("last_mode")
        return cls(
            days=dict(restore_items("days", data["days"].items(), _restore_day)),
            cop=dict(restore_items("performance", data["cop"], _restore_cop)),
            defrosts=restore_items("defrosts", data["defrosts"], _restore_defrost)[
                -EVENTS_MAX:
            ],
            heating_bands=dict(
                restore_items(
                    "heating", data.get("heating_bands") or [], _restore_heating
                )
            ),
            bands_missing="heating_bands" not in data,
            legionella=(
                next(iter(restore_items("legionella", [legionella], stored_time)), None)
                if legionella
                else None
            ),
            # Missing in data stored before version 1.15.1
            charging_source=source if isinstance(source, str) else None,
            changes=restore_items("changes", data.get("changes", []), _restore_change)[
                -CHANGE_LOG_SIZE:
            ],
            # These keys are missing in data stored before version 1.21.
            defrost_unseen=data.get("defrost_unseen") is True,
            energy_source=meter if isinstance(meter, str) else None,
            **_restore_meter("last_energy", data.get("last_energy")),
            last_energy_mode=mode if mode in MODES else None,
            # These keys are missing in data stored before version 1.22.1.
            cold_source=cold if isinstance(cold, str) else None,
            **_restore_meter("last_cold", data.get("last_cold")),
        )


_OUTDOOR_MAX = READING_LIMITS[CONF_OUTDOOR][1]


def _optional(value: Any, limit: float) -> float | None:
    """Return a stored number that may be missing."""
    return None if value is None else stored_number(value, limit)


def _restore_meter(name: str, reading: Any) -> dict[str, Any]:
    """Return the last reading of a meter and its time, if they are usable."""
    try:
        value, moment = reading
        return {name: stored_number(value), f"{name}_at": stored_time(moment)}
    except TypeError, ValueError:
        return {}


def _restore_day(item: tuple[str, Any]) -> tuple[str, Day]:
    """Convert one stored day or raise an error."""
    key, data = item
    date.fromisoformat(key)
    return key, Day(
        values={name: stored_number(part) for name, part in data["values"].items()},
        bands={
            int(stored_number(int(band), _OUTDOOR_MAX)): stored_number(part)
            for band, part in data["bands"].items()
        },
        gm_min=_optional(data["gm_min"], READING_LIMITS[CONF_DEGREE_MINUTES][1]),
        # This key is missing in data stored before version 1.21.
        gap_min=_optional(
            data.get("gap_min"), 2 * READING_LIMITS[CONF_DEGREE_MINUTES][1]
        ),
    )


def _restore_cop(item: list[Any]) -> tuple[tuple[str, int, str], list[float]]:
    """Convert one stored pair of heat and electricity or raise an error."""
    month, band, mode, heat, energy = item
    date.fromisoformat(f"{month}-01")
    if not isinstance(mode, str):
        raise TypeError("Not an operating mode")
    return (month, int(stored_number(band, _OUTDOOR_MAX)), mode), [
        stored_number(heat),
        stored_number(energy),
    ]


def _restore_heating(item: list[Any]) -> tuple[tuple[str, int], list[float]]:
    """Convert the stored sums of one outdoor band or raise an error."""
    month, band, *sums = item
    date.fromisoformat(f"{month}-01")
    if len(sums) != HEAT_SUMS:
        raise ValueError("Not the sums of a band")
    return (month, int(stored_number(band, _OUTDOOR_MAX))), [
        stored_number(part) for part in sums
    ]


def _restore_defrost(item: list[Any]) -> Defrost:
    """Convert one stored defrost or raise an error."""
    start, seconds, outdoor = item
    return Defrost(
        stored_time(start),
        _optional(seconds, STORED_SUM_MAX),
        _optional(outdoor, _OUTDOOR_MAX),
    )


def _restore_change(item: dict[str, Any]) -> dict[str, Any]:
    """Check one stored write or raise an error."""
    stored_time(item["time"])
    limit = READING_LIMITS[CONF_START_VALUE][1]
    stored_number(item["from"], limit)
    stored_number(item["to"], limit)
    _optional(item["outdoor"], _OUTDOOR_MAX)
    # This key is missing in data stored before version 1.22.3.
    _optional(item.get("expected"), _OUTDOOR_MAX)
    if not isinstance(item["result"], str):
        raise TypeError("Not a result")
    # These keys are missing in data stored before version 1.31.0.
    if (actor := item.get("actor")) is not None:
        Actor(actor)
    if not isinstance(item.get("by"), str | None):
        raise TypeError("Not a text")
    # This key is missing in data stored before version 1.40.2.
    if not isinstance(times := item.get("times", 1), int) or times < 1:
        raise TypeError("Not a number of changes")
    # Up to version 1.40.1 a name could have any length.
    return {**item, "by": shortened(by)} if (by := item.get("by")) else item
