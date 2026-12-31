"""Decision logic for the start value, free of Home Assistant imports.

The formulas match the automation the integration was derived from.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
import math
from typing import Any, Self

from .const import (
    ADD_HEAT_RESERVE,
    ALERTS,
    ALERTS_OFF_BY_DEFAULT,
    CONF_ADD_HEAT_DIFF,
    CONF_ALERTS,
    CONF_COMPARE_VALUE,
    CONF_CONFIRM_MINUTES,
    CONF_COOLING_AT_NIGHT,
    CONF_COOLING_FLOW_MIN,
    CONF_COOLING_HOURS_MAX,
    CONF_COOLING_RUNTIME_GOOD,
    CONF_COOLING_STARTS_MAX,
    CONF_COOLING_SUPPLY_MIN,
    CONF_DEFROST_FLOW_MIN,
    CONF_FLOW_MIN,
    CONF_FORECAST_HOURS,
    CONF_HIGH_OUTPUT_FROM,
    CONF_HOT_WATER_MIN,
    CONF_HYSTERESIS,
    CONF_LEGIONELLA_DAYS,
    CONF_LEGIONELLA_TEMP,
    CONF_LOCK_HOURS,
    CONF_MAX_DEVIATION,
    CONF_MAX_ERRORS,
    CONF_MILD_DEFROST_LIMIT,
    CONF_REFERENCE_ROOM_TARGET,
    CONF_ROOM_TARGET,
    CONF_RUNTIME_GOOD,
    CONF_RUNTIME_MIN,
    CONF_SETTLE_HOURS,
    CONF_STAGE_COLD,
    CONF_STAGE_MILD,
    CONF_STAGE_WARM,
    CONF_SUPPLY_TOLERANCE,
    CONF_T_HIGH,
    CONF_T_LOW,
    DEFAULT_OPTIONS,
    DEFAULT_READING_LIMITS,
    LOCK_RANGE,
    READING_LIMITS,
    SETTLE_GAP,
    SETTLE_RANGE,
    STAGE_RANGE,
    STAGE_STEP,
    START_LOCK,
    START_VALUE_MAX,
    WRITES_PER_DAY,
)

# A bigger change within a day points to broken data.
MAX_FORECAST_CHANGE = 20.0


class CheckResult(StrEnum):
    """Outcome of a check, also used as sensor state."""

    READY = "ready"
    DISABLED = "disabled"
    PAUSED = "paused"
    SETTLING = "settling"
    NO_CHANGE = "no_change"
    OFFLINE = "offline"
    STALE = "stale"
    OUTDOOR_STALE = "outdoor_stale"
    ALARM = "alarm"
    BLOCKED = "blocked"
    MISSING_DATA = "missing_data"
    IMPLAUSIBLE = "implausible"
    ABOVE_HEATING_STOP = "above_heating_stop"
    HOT_WATER = "hot_water"
    DEFROST = "defrost"
    COMPRESSOR_STARTING = "compressor_starting"
    SUPPLY_DEVIATION = "supply_deviation"
    LOCKED = "locked"
    DAILY_LIMIT = "daily_limit"
    START_LOCK = "start_lock"
    ADD_HEAT_NEAR = "add_heat_near"
    OUT_OF_RANGE = "out_of_range"
    WAITING = "waiting"
    CHANGED = "changed"
    NOT_CONFIRMED = "not_confirmed"
    NOT_SAVED = "not_saved"
    SELF_DISABLED = "self_disabled"


@dataclass(frozen=True, slots=True)
class Settings:
    """User settings of the automation."""

    stages: tuple[int, int, int]
    thresholds: tuple[float, float]
    hysteresis: float
    settle: timedelta
    lock: timedelta
    max_errors: int
    confirm_timeout: timedelta
    max_deviation: float
    supply_tolerance: float
    forecast: timedelta
    runtime_min: float
    runtime_good: float
    flow_min: float
    defrost_flow_min: float
    high_output_from: float
    mild_defrost_limit: float
    add_heat_diff: float
    room_target: float
    reference_room_target: float
    hot_water_min: float
    legionella_temp: float
    legionella_days: int
    alerts: frozenset[str]
    cooling_supply_min: float
    cooling_runtime_good: float
    cooling_starts_max: int
    cooling_flow_min: float
    cooling_hours_max: int
    cooling_at_night: bool
    compare_value: int
    # Value that is not used this week because of a comparison, and its zone
    resting: tuple[int, int] | None = None

    @classmethod
    def from_options(cls, options: Mapping[str, Any]) -> Self:
        """Build settings from config entry options, filling in defaults."""
        values: dict[str, Any] = {**DEFAULT_OPTIONS, **repaired(options)}
        if CONF_ALERTS not in options:
            # Setups from before version 1.6 never saved their choice. Messages
            # that were added later stay off for them until they are selected.
            values[CONF_ALERTS] = [
                alert for alert in ALERTS if alert not in ALERTS_OFF_BY_DEFAULT
            ]
        return cls(
            stages=(
                int(values[CONF_STAGE_WARM]),
                int(values[CONF_STAGE_MILD]),
                int(values[CONF_STAGE_COLD]),
            ),
            thresholds=(float(values[CONF_T_HIGH]), float(values[CONF_T_LOW])),
            hysteresis=float(values[CONF_HYSTERESIS]),
            settle=timedelta(hours=float(values[CONF_SETTLE_HOURS])),
            lock=timedelta(hours=float(values[CONF_LOCK_HOURS])),
            max_errors=int(values[CONF_MAX_ERRORS]),
            confirm_timeout=timedelta(minutes=float(values[CONF_CONFIRM_MINUTES])),
            max_deviation=float(values[CONF_MAX_DEVIATION]),
            supply_tolerance=float(values[CONF_SUPPLY_TOLERANCE]),
            forecast=timedelta(hours=float(values[CONF_FORECAST_HOURS])),
            runtime_min=float(values[CONF_RUNTIME_MIN]),
            runtime_good=float(values[CONF_RUNTIME_GOOD]),
            flow_min=float(values[CONF_FLOW_MIN]),
            defrost_flow_min=float(values[CONF_DEFROST_FLOW_MIN]),
            high_output_from=float(values[CONF_HIGH_OUTPUT_FROM]),
            mild_defrost_limit=float(values[CONF_MILD_DEFROST_LIMIT]),
            add_heat_diff=float(values[CONF_ADD_HEAT_DIFF]),
            room_target=float(values[CONF_ROOM_TARGET]),
            reference_room_target=float(values[CONF_REFERENCE_ROOM_TARGET]),
            hot_water_min=float(values[CONF_HOT_WATER_MIN]),
            legionella_temp=float(values[CONF_LEGIONELLA_TEMP]),
            legionella_days=int(values[CONF_LEGIONELLA_DAYS]),
            alerts=frozenset(values[CONF_ALERTS]),
            cooling_supply_min=float(values[CONF_COOLING_SUPPLY_MIN]),
            cooling_runtime_good=float(values[CONF_COOLING_RUNTIME_GOOD]),
            cooling_starts_max=int(values[CONF_COOLING_STARTS_MAX]),
            cooling_flow_min=float(values[CONF_COOLING_FLOW_MIN]),
            cooling_hours_max=int(values[CONF_COOLING_HOURS_MAX]),
            cooling_at_night=bool(values[CONF_COOLING_AT_NIGHT]),
            compare_value=int(values[CONF_COMPARE_VALUE]),
        )


def is_nan_or_inf(value: object) -> bool:
    """Return whether a value is a number that nobody can calculate with."""
    return isinstance(value, float) and not math.isfinite(value)


def repaired(options: Mapping[str, Any]) -> dict[str, Any]:
    """Return the options with defaults for saved values that are no numbers.

    Up to version 1.17.0 a slider accepted "not a number". It was saved as an
    empty value. If the default does not fit the other values of the user, the
    whole group gets its defaults, so that no order is turned around.
    """
    broken = {
        key
        for key, value in options.items()
        if DEFAULT_OPTIONS.get(key) is not None
        and (value is None or is_nan_or_inf(value))
    }
    result = {**options, **{key: DEFAULT_OPTIONS[key] for key in broken}}
    values: dict[str, Any] = {**DEFAULT_OPTIONS, **result}
    stages = [float(values[key]) for key in _STAGES]
    if max(stages) > START_VALUE_MAX and _stages_fit(*stages):
        # Up to version 1.22 a start value could be closer to zero. The others keep
        # at least one step of distance, so that no zone gets a foreign value.
        for steps, key in enumerate(reversed(_STAGES)):
            result[key] = min(values[key], START_VALUE_MAX - steps * STAGE_STEP)
    if values[CONF_COMPARE_VALUE] > START_VALUE_MAX:
        result[CONF_COMPARE_VALUE] = START_VALUE_MAX
    values = {**DEFAULT_OPTIONS, **result}
    for keys, fits in ((_STAGES, _stages_fit), (_THRESHOLDS, _thresholds_fit)):
        if broken.intersection(keys) and not fits(
            *(float(values[key]) for key in keys)
        ):
            result.update({key: DEFAULT_OPTIONS[key] for key in keys})
    # Shorter times from before version 1.18 would allow more writes.
    for key, (low, high, _step) in (
        (CONF_LOCK_HOURS, LOCK_RANGE),
        (CONF_SETTLE_HOURS, SETTLE_RANGE),
    ):
        if key in result:
            result[key] = min(max(result[key], low), high)
    return result


_STAGES = (CONF_STAGE_WARM, CONF_STAGE_MILD, CONF_STAGE_COLD)
_THRESHOLDS = (CONF_T_HIGH, CONF_T_LOW, CONF_HYSTERESIS)


def _stages_fit(warm: float, mild: float, cold: float) -> bool:
    """Return whether the start values ascend."""
    return warm < mild < cold


def _thresholds_fit(high: float, low: float, hysteresis: float) -> bool:
    """Return whether the buffers leave room for the middle stage."""
    return high - low > 2 * hysteresis


def plausible(key: str, value: float | None) -> float | None:
    """Return the reading of a source or None if it cannot be real."""
    if value is None:
        return None
    low, high = READING_LIMITS.get(key, DEFAULT_READING_LIMITS)
    return value if low <= value <= high else None


def stage_errors(options: Mapping[str, Any]) -> dict[str, str]:
    """Return form errors for stages and thresholds, empty if all is fine."""
    if any(map(is_nan_or_inf, options.values())):
        return {"base": "not_a_number"}
    settings = Settings.from_options(options)
    if not _stages_fit(*settings.stages):
        return {"base": "stages_not_ascending"}
    if not _thresholds_fit(*settings.thresholds, settings.hysteresis):
        return {"base": "thresholds_too_close"}
    return {}


def stage_form_errors(options: Mapping[str, Any]) -> dict[str, str]:
    """Return the same for a form, which can also hold a value between two steps."""
    return stage_errors(options) or {
        key: "between_steps"
        for key, value in options.items()
        if between_steps(key, value)
    }


def between_steps(key: str, value: object) -> bool:
    """Return whether a new start value lies between two steps of the slider."""
    return (
        key in (*_STAGES, CONF_COMPARE_VALUE)
        and isinstance(value, (int, float))
        and value % STAGE_STEP != 0
    )


def compute_target(temperature: float, current: int, settings: Settings) -> int:
    """Return the target start value: hysteresis, at most one stage per change.

    A value that is not one of the stages jumps straight to the matching one.
    """
    stages = settings.stages
    thresholds = settings.thresholds
    if settings.resting is not None and current == settings.resting[0]:
        # The other value of a comparison belongs to the same zone.
        index = settings.resting[1]
    elif current in stages:
        index = stages.index(current)
    else:
        return stages[sum(limit > temperature for limit in thresholds)]

    coldest_min = sum(
        limit >= temperature + settings.hysteresis for limit in thresholds
    )
    coldest_max = sum(limit > temperature - settings.hysteresis for limit in thresholds)
    new = min(max(index, coldest_min), coldest_max)
    return stages[min(max(new, index - 1), index + 1)]


# Old or impossible readings say nothing about the weather, although they still
# lead to a target.
_NO_NEWS = (
    CheckResult.STALE,
    CheckResult.OUTDOOR_STALE,
    CheckResult.IMPLAUSIBLE,
    CheckResult.OFFLINE,
)
# Results that mean: the heat pump says nothing. A single missing or odd reading
# is no news while the automation is off, for example right after the setup.
NO_READINGS = (
    CheckResult.OFFLINE,
    CheckResult.STALE,
    CheckResult.OUTDOOR_STALE,
)


@dataclass(slots=True)
class Settling:
    """Watches how long a new target has stayed the same.

    The temperature often crosses a threshold for a few hours only. Waiting saves
    writes, and the heat pump gets the value that really fits the weather.
    """

    target: int | None = None
    since: datetime | None = None
    seen: datetime | None = None

    def update(self, now: datetime, snap: Snapshot, evaluation: Evaluation) -> None:
        """Process the latest evaluation, at least once a minute."""
        target = evaluation.target
        if target is None or evaluation.result in _NO_NEWS:
            # Nothing new is known. A short gap does not start the wait again.
            return
        too_warm = (
            snap.mean is not None
            and snap.heating_stop is not None
            and snap.mean >= snap.heating_stop
        )
        if target == snap.current or too_warm:
            self.target = self.since = self.seen = None
            return
        if (
            target != self.target
            or self.seen is None
            or not timedelta(0) <= now - self.seen <= SETTLE_GAP
        ):
            self.target, self.since = target, now
        self.seen = now

    def over(self, now: datetime, wait: timedelta, target: int | None) -> bool:
        """Return whether this target has been the same for long enough."""
        return (
            target is not None
            and target == self.target
            and self.since is not None
            and now - self.since >= wait
        )

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable representation."""
        return {
            "target": self.target,
            "since": self.since.isoformat() if self.since else None,
            "seen": self.seen.isoformat() if self.seen else None,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any], now: datetime) -> Self:
        """Restore from the storage. Anything unusable starts the wait again."""
        target, since, seen = data["target"], data["since"], data["seen"]
        if target is None or since is None or seen is None:
            return cls()
        moments = [datetime.fromisoformat(value) for value in (since, seen)]
        if any(moment.tzinfo is None for moment in moments) or not (
            moments[0] <= moments[1] <= now
        ):
            raise ValueError("Not a usable wait")
        return cls(int(target), *moments)


def _value_at(points: Sequence[tuple[datetime, float]], now: datetime) -> float | None:
    """Return the forecast for this moment, interpolated between the hours."""
    reach = timedelta(minutes=90)
    before = max(
        (point for point in points if now - reach <= point[0] <= now), default=None
    )
    after = min(
        (point for point in points if now < point[0] <= now + reach), default=None
    )
    if before is None or after is None:
        nearest = before or after
        return nearest[1] if nearest else None
    share = (now - before[0]) / (after[0] - before[0])
    return before[1] + (after[1] - before[1]) * share


def expected_temperature(
    points: Sequence[tuple[datetime, float]],
    outdoor: float | None,
    now: datetime,
    span: timedelta,
) -> float | None:
    """Return the mean outdoor temperature expected for the coming hours.

    Only the announced change is taken from the forecast and applied to the own
    sensor. A constant offset between weather station and house drops out.
    """
    if outdoor is None or not points:
        return None
    base = _value_at(points, now)
    coming = [value for time_, value in points if now <= time_ <= now + span]
    # Hourly values are expected. Too few of them would distort the mean.
    if base is None or len(coming) < span / timedelta(hours=1) * 0.75:
        return None
    change = sum(coming) / len(coming) - base
    if abs(change) > MAX_FORECAST_CHANGE:
        return None
    return outdoor + change


@dataclass(frozen=True, slots=True)
class Snapshot:
    """All readings needed for one decision. None means no valid reading."""

    now: datetime
    mean: float | None
    current: int | None
    heating_stop: float | None
    connected: bool
    outdoor: float | None
    nibe_avg: float | None
    priority: float | None
    compressor_status: float | None
    defrost: float | None
    supply: float | None
    supply_calc: float | None
    last_attempt: datetime | None
    minimum: float | None
    maximum: float | None
    # Steps in which the start value can be changed, None if unknown
    step: float | None = None
    # Expected outdoor temperature, None if the forecast is off or unusable
    forecast: float | None = None
    # Safety beyond the connectivity: alarm, outdated readings, utility lock
    alarm: bool = False
    stale: bool = False
    # An outdoor sensor of another integration that has said nothing for hours
    outdoor_stale: bool = False
    # The selected entity shows the running degree minutes, not the start value
    degree_minutes: bool = False
    # The heat pump goes on reporting, but nothing changes any more
    frozen: bool = False
    blocked: bool = False
    # Writes within the last 24 hours, also those from outside
    writes_24h: int = 0
    # When the compressor stopped, None if nobody saw it
    stopped: datetime | None = None
    degree_minutes_now: float | None = None
    # Whether a source for the degree minutes is selected
    counts_degree_minutes: bool = False
    # So far below the start value, the additional heat starts
    add_heat_diff: float | None = None
    # False if a selected sensor for the alarm or the utility lock says nothing
    protection_known: bool = True

    @property
    def forecast_decides(self) -> bool:
        """Return whether the forecast is colder than the measured mean."""
        return (
            self.mean is not None
            and self.forecast is not None
            and self.forecast < self.mean
        )


@dataclass(frozen=True, slots=True)
class Evaluation:
    """Result of a decision."""

    result: CheckResult
    target: int | None = None


def evaluate(snap: Snapshot, settings: Settings) -> Evaluation:
    """Run every safety check. Only READY permits a write."""
    if not snap.connected:
        return Evaluation(CheckResult.OFFLINE)
    if snap.outdoor_stale:
        # Without a current outdoor temperature, no stage can be right.
        return Evaluation(CheckResult.OUTDOOR_STALE)
    if (
        snap.mean is None
        or snap.current is None
        or snap.heating_stop is None
        or snap.outdoor is None
        or snap.nibe_avg is None
        or snap.priority is None
        or snap.compressor_status is None
        or snap.defrost is None
    ):
        return Evaluation(_why_unknown(snap))

    # The forecast can only bring a colder stage forward. It never delays one, and
    # all safety checks keep using the measured values.
    temperature = snap.mean
    if snap.forecast is not None:
        temperature = min(snap.mean, snap.forecast)
    target = compute_target(temperature, snap.current, settings)
    result = _first_blocker(snap, settings, target)
    return Evaluation(result or CheckResult.READY, target)


def _why_unknown(snap: Snapshot) -> CheckResult:
    """Return why there is no target while readings are missing."""
    if snap.stale:
        return CheckResult.STALE
    if (
        snap.nibe_avg is not None
        and snap.heating_stop is not None
        and snap.outdoor is not None
        and min(snap.nibe_avg, snap.outdoor) >= snap.heating_stop
        and None
        not in (snap.current, snap.priority, snap.compressor_status, snap.defrost)
        and snap.protection_known
        and not (snap.alarm or snap.blocked)
    ):
        # Only our own average is missing. In summer that is no news, because
        # nothing is due anyway.
        return CheckResult.ABOVE_HEATING_STOP
    return CheckResult.MISSING_DATA


def _on_a_step(snap: Snapshot, target: int) -> bool:
    """Return whether the heat pump can take this value.

    The steps are counted from zero or from the lowest value.
    """
    if not snap.step or snap.step < 0 or snap.minimum is None:
        return True
    return any(
        math.isclose(steps, round(steps), abs_tol=1e-6)
        for steps in (target / snap.step, (target - snap.minimum) / snap.step)
    )


def _starts_add_heat(snap: Snapshot, target: int) -> bool:
    """Return whether the additional heat could start because of the new value.

    The heat pump counts its start point from the start value. So it moves along, and
    with a value closer to zero it can suddenly be reached.
    """
    return (
        snap.current is not None
        and target > snap.current
        and snap.degree_minutes_now is not None
        and snap.add_heat_diff is not None
        and snap.degree_minutes_now < target - snap.add_heat_diff + ADD_HEAT_RESERVE
    )


def _busy(snap: Snapshot, settings: Settings) -> CheckResult | None:
    """Return what the heat pump is doing if it must not be disturbed."""
    # evaluate() has already ruled out missing values.
    assert snap.priority is not None
    assert snap.compressor_status is not None
    assert snap.defrost is not None
    # Only standby (10) and heating (30) are allowed.
    if not (5 < snap.priority < 15 or 25 < snap.priority < 35):
        hot_water = 15 < snap.priority < 25
        return CheckResult.HOT_WATER if hot_water else CheckResult.IMPLAUSIBLE
    if snap.defrost >= 0.5:
        return CheckResult.DEFROST

    running = 55 < snap.compressor_status < 65
    if not (running or 15 < snap.compressor_status < 25):
        return CheckResult.COMPRESSOR_STARTING
    if running and (
        snap.supply is None
        or snap.supply_calc is None
        or abs(snap.supply - snap.supply_calc) > settings.supply_tolerance
    ):
        return CheckResult.SUPPLY_DEVIATION
    if (
        not running
        and snap.stopped is not None
        and timedelta(0) <= snap.now - snap.stopped < START_LOCK
    ):
        return CheckResult.START_LOCK
    return None


def _first_blocker(
    snap: Snapshot, settings: Settings, target: int
) -> CheckResult | None:
    """Return the first reason that forbids a write."""
    # evaluate() has already ruled out missing values.
    assert snap.current is not None
    assert snap.mean is not None
    assert snap.heating_stop is not None
    assert snap.outdoor is not None
    assert snap.nibe_avg is not None

    # The target stays visible, but nothing is written while the readings are
    # old, the heat pump reports an alarm or the utility locks it. The same
    # applies while a selected sensor for one of them does not say anything.
    for flag, result in (
        (snap.stale, CheckResult.STALE),
        (snap.alarm, CheckResult.ALARM),
        (snap.blocked, CheckResult.BLOCKED),
        (not snap.protection_known, CheckResult.MISSING_DATA),
    ):
        if flag:
            return result
    if (
        not -40 < snap.outdoor < 50
        or abs(snap.mean - snap.nibe_avg) >= settings.max_deviation
    ):
        return CheckResult.IMPLAUSIBLE
    if snap.mean >= snap.heating_stop:
        return CheckResult.ABOVE_HEATING_STOP
    if target == snap.current:
        return CheckResult.NO_CHANGE
    # Only matters for a write. In summer, readings may stand still for hours.
    if snap.frozen:
        return CheckResult.STALE
    if (
        snap.minimum is None
        or snap.maximum is None
        # They must never be written.
        or snap.degree_minutes
        or target > START_VALUE_MAX
        or target < STAGE_RANGE[0]
        or not snap.minimum <= target <= snap.maximum
        or not _on_a_step(snap, target)
    ):
        return CheckResult.OUT_OF_RANGE
    if (busy := _busy(snap, settings)) is not None:
        return busy
    if (
        snap.counts_degree_minutes
        and snap.degree_minutes_now is None
        and target > snap.current
    ):
        # Nobody knows how close the additional heat is.
        return CheckResult.MISSING_DATA
    if _starts_add_heat(snap, target):
        return CheckResult.ADD_HEAT_NEAR
    if snap.last_attempt is not None and snap.now - snap.last_attempt <= settings.lock:
        return CheckResult.LOCKED
    if snap.writes_24h >= WRITES_PER_DAY:
        return CheckResult.DAILY_LIMIT
    return None
