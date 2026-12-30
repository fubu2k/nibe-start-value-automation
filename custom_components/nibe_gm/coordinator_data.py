"""Values that the coordinator hands to the entities, and how states are read."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
import math
from typing import Any

from homeassistant.const import (
    ATTR_UNIT_OF_MEASUREMENT,
)
from homeassistant.core import (
    State,
)

from .const import (
    VIEW_AUTO,
)
from .cooling import (
    CoolingFigures,
)
from .cooling_hints import (
    Hint,
)
from .cooling_schedule import ScheduleView
from .history import (
    CompressorDay,
    RunSplit,
)
from .logic import (
    CheckResult,
)
from .monitor import (
    HotWaterStarts,
)
from .ratings import (
    CurveAdvice,
)


class DecisionBasis(StrEnum):
    """Temperature that decides about the stage."""

    MEASURED = "measured"
    FORECAST = "forecast"
    FORECAST_MISSING = "forecast_missing"


@dataclass(frozen=True, slots=True)
class Monitoring:
    """Values of the long-term monitoring. None means unknown."""

    alarm: bool | None = None
    blocked: bool | None = None
    data_age: float | None = None
    add_heat_threshold: float | None = None
    add_heat_margin: float | None = None
    gm_min_today: float | None = None
    add_heat_margin_min: float | None = None
    spread_today: float | None = None
    spread_low_today: float | None = None
    spread_high_today: float | None = None
    spread_high_minutes: float = 0.0
    flow_today: float | None = None
    flow_minutes: float = 0.0
    hw_charges_today: int | None = None
    hw_starts_today: int | None = None
    hw_soon_today: int | None = None
    hw_starts_week: HotWaterStarts | None = None
    hw_runtime_today: float | None = None
    hw_energy_today: float | None = None
    hw_share_today: float | None = None
    hot_water_top: float | None = None
    legionella_last: datetime | None = None
    legionella_days: float | None = None
    defrost_duration: float | None = None
    defrost_longest: float | None = None
    defrost_interval: float | None = None
    defrost_bands: list[dict[str, Any]] = field(default_factory=list)
    months: list[dict[str, Any]] = field(default_factory=list)
    meter_months: list[dict[str, Any]] = field(default_factory=list)
    cop_bands: list[dict[str, Any]] = field(default_factory=list)
    cop_month: float | None = None
    cop_earlier: float | None = None
    cop_band: int | None = None
    kwh_per_kd: float | None = None
    kwh_per_kd_previous: float | None = None
    room_7d: float | None = None
    outdoor_7d: float | None = None
    curve_advice: CurveAdvice | None = None
    cold_per_year: int | None = None
    days: int = 0
    changes: list[dict[str, Any]] = field(default_factory=list)
    # Empty unless cooling is evaluated
    cooling: CoolingFigures = field(default_factory=CoolingFigures)


@dataclass(frozen=True, slots=True)
class NibeGmData:
    """Calculated values for the entities."""

    status: CheckResult
    target: int | None
    mean: float | None
    next_check: datetime | None
    last_attempt: datetime | None
    last_check: datetime | None
    last_result: CheckResult | None
    errors: int
    writes: int
    enabled: bool
    degree_minutes: float | None
    day: CompressorDay
    frequency_mean: float | None
    frequency_max: float | None
    very_high_heating: bool | None
    very_high_hot_water: bool | None
    starts_today: int | None
    starts_week: int | None
    starts_14_days: int | None
    starts_per_day: float | None
    cold_today: int
    cold_week: int
    after_defrost_today: int
    after_defrost_week: int
    switch_today: int
    switch_week: int
    defrosts_today: int
    defrosts_week: int
    cold_per_day: float | None
    after_defrost_per_day: float | None
    switch_per_day: float | None
    defrosts_per_day: float | None
    # Average length of a run: compressor runtime per cold start, in minutes
    runtime_per_start: float | None
    runtime_per_start_today: float | None
    # The same, sorted by what a run began with
    run_split: RunSplit | None
    pause: str
    paused_until: datetime | None
    forecast: float | None
    basis: DecisionBasis
    zone_days: float
    zones: list[dict[str, Any]]
    zone_comparison: list[dict[str, Any]]
    compare_zone: str
    compare_text: str
    # Mean supply above its target while heating, for the estimated runtime
    supply_above_target: float | None
    energy_today: float | None
    add_heat_today: float | None
    add_heat_energy_today: float | None
    cop_today: float | None
    summary: str
    summary_text: str
    checks: list[dict[str, Any]]
    pump_type: str
    monitoring: Monitoring
    # Cooling. None means unknown or that cooling is not evaluated.
    cooling_active: bool | None = None
    cooling_season: bool | None = None
    cooling_view: bool | None = None
    cooling_schedule: ScheduleView | None = None
    cooling_hints: list[Hint] = field(default_factory=list)
    view: str = VIEW_AUTO


def parse_number(state: State | None) -> float | None:
    """Return the finite numeric value of a state or None."""
    if state is None:
        return None
    try:
        value = float(state.state)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def parse_attribute(state: State | None, attribute: str) -> float | None:
    """Return a numeric attribute or None."""
    value = state.attributes.get(attribute) if state else None
    return float(value) if isinstance(value, (int, float)) else None


def unit_of(state: State | None) -> str | None:
    """Return the unit of a state. Anything but a text counts as no unit."""
    unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT) if state else None
    return unit if isinstance(unit, str) else None
