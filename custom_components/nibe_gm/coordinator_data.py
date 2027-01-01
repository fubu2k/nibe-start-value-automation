"""Values that the coordinator hands to the entities, and how states are read."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
import math
import re
from typing import Any

from homeassistant.components.number import ATTR_MAX
from homeassistant.const import (
    ATTR_UNIT_OF_MEASUREMENT,
    UnitOfTemperature,
    UnitOfVolumeFlowRate,
)
from homeassistant.core import (
    HomeAssistant,
    State,
    callback,
)
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util.unit_conversion import (
    TemperatureConverter,
    VolumeFlowRateConverter,
)

from .alarm_help import AlarmHelp
from .const import (
    CONF_FLOW,
    CONF_START_VALUE,
    CONVERTED_KEYS,
    DEGREE_MINUTES_IDS,
    FAHRENHEIT_KEYS,
    MODBUS_DOMAIN,
    MODBUS_NAME,
    MODBUS_START_VALUES,
    MYUPLINK_DOMAIN,
    MYUPLINK_NAME,
    PARAMETER_IDS,
    READING_WORDS,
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
    plausible,
)
from .menus import Series, series_of_model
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
    legionella_target: float | None = None
    defrost_duration: float | None = None
    defrost_longest: float | None = None
    defrost_interval: float | None = None
    defrost_bands: list[dict[str, Any]] = field(default_factory=list)
    heating_bands: list[dict[str, Any]] = field(default_factory=list)
    defrost_flow: float | None = None
    defrost_flow_minutes: float = 0.0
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
    # All changes in simple words, also of the settings
    history: list[dict[str, str]] = field(default_factory=list)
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
    # Totals of the compressor since midnight in seconds. They never fall.
    runtime_today: float
    very_high_heating_today: float
    very_high_hot_water_today: float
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
    # What to do about an alarm, None without one
    alarm_help: AlarmHelp | None = None
    view: str = VIEW_AUTO
    # Writes within the last 24 hours, also those from outside
    writes_24h: int = 0


def parse_number(state: State | None) -> float | None:
    """Return the finite numeric value of a state or None."""
    if state is None:
        return None
    try:
        value = float(state.state)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def source_number(key: str, state: State | None) -> float | None:
    """Return the number of a source. Some sources use words instead."""
    number = parse_number(state)
    if number is None and state is not None:
        number = READING_WORDS.get(key, {}).get(state.state.strip().lower())
    return number


def parse_attribute(state: State | None, attribute: str) -> float | None:
    """Return a numeric attribute or None."""
    value = state.attributes.get(attribute) if state else None
    return float(value) if isinstance(value, (int, float)) else None


def unit_of(state: State | None) -> str | None:
    """Return the unit of a state. Anything but a text counts as no unit."""
    unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT) if state else None
    return unit if isinstance(unit, str) else None


def shows_degree_minutes(hass: HomeAssistant, entity_id: str) -> bool:
    """Return whether an entity is the running degree minutes, not the start value.

    myUplink offers both as a number that can be written, and its number tells them
    apart. For other models, the range does: a start value is always below zero.
    myUplink shows a range up to 30000 if the heat pump names none, so the range
    says nothing about a start value whose number is known.
    """
    return start_value_error(hass, entity_id) is not None


@callback
def app_name(hass: HomeAssistant, start_value: str | None) -> str:
    """Return the name of the integration that connects the heat pump.

    During the setup nothing is selected yet. Then the one that exists counts, and
    myUplink if there are both.
    """
    registry = er.async_get(hass)
    entry = registry.async_get(start_value) if start_value else None
    platforms = (
        {entry.platform}
        if entry is not None
        else {item.platform for item in registry.entities.values()}
    )
    if MODBUS_DOMAIN in platforms and MYUPLINK_DOMAIN not in platforms:
        return MODBUS_NAME
    return MYUPLINK_NAME


@callback
def sensor_code(hass: HomeAssistant, entity_id: str | None) -> str | None:
    """Return the NIBE name of a sensor, such as BT50, from the name of its entity.

    Sensors of other integrations have none, whatever they are called.
    """
    entry = er.async_get(hass).async_get(entity_id) if entity_id else None
    if entry is None or entry.platform not in (MODBUS_DOMAIN, MYUPLINK_DOMAIN):
        return None
    match = _SENSOR_CODE.search(entry.original_name or "")
    return match[0].upper() if match else None


@callback
def detect_series(hass: HomeAssistant, start_value: str | None) -> Series | None:
    """Return which menus the heat pump has, None if nothing says it for sure."""
    entry = er.async_get(hass).async_get(start_value) if start_value else None
    if entry is None:
        return None
    if entry.platform == MODBUS_DOMAIN:
        # The register is the same for all models of a series.
        register = entry.unique_id.rpartition("-")[2]
        if register in MODBUS_START_VALUES:
            classic = register == PARAMETER_IDS[CONF_START_VALUE]
            return Series.CLASSIC if classic else Series.S
    if entry.platform not in (MODBUS_DOMAIN, MYUPLINK_DOMAIN) or not entry.device_id:
        return None
    device = dr.async_get(hass).async_get(entry.device_id)
    if not isinstance(device, dr.DeviceEntry) or not device.model:
        return None
    # myUplink splits the name "VVM 320 E" into the manufacturer "VVM" and the
    # model "320 E".
    return series_of_model(device.model) or series_of_model(
        f"{device.manufacturer or ''} {device.model}"
    )


def start_value_error(hass: HomeAssistant, entity_id: str) -> str | None:
    """Return the message why an entity is not used as start value, None if it is.

    Without a known number, nobody can tell whether it is the degree minutes or a
    start value whose range the heat pump does not name. It is refused either way.
    """
    entry = er.async_get(hass).async_get(entity_id)
    if entry is not None and entry.platform == MYUPLINK_DOMAIN:
        parameter = entry.unique_id.rpartition("-")[2]
        if parameter in DEGREE_MINUTES_IDS:
            return "degree_minutes_selected"
        if parameter == PARAMETER_IDS[CONF_START_VALUE]:
            return None
    if (
        entry is not None
        and entry.platform == MODBUS_DOMAIN
        and entry.unique_id.rpartition("-")[2] not in MODBUS_START_VALUES
    ):
        return "not_the_start_value"
    maximum = parse_attribute(hass.states.get(entity_id), ATTR_MAX)
    if maximum is not None and maximum > 0:
        return "start_value_above_zero"
    return None


# The number of a sensor, as in the names "Room temperature (BT50)" and "AZ30-BT21"
_SENSOR_CODE = re.compile(r"(?<![A-Z0-9])BT\d+(?!\d)", re.IGNORECASE)
# Some integrations write "l/h" instead of "L/h".
_FLOW_UNITS = {str(unit).lower(): unit for unit in VolumeFlowRateConverter.VALID_UNITS}


def plausible_reading(key: str, state: State | None) -> float | None:
    """Return the number of a state, None if it cannot be real."""
    value = source_number(key, state)
    if value is None or key in CONVERTED_KEYS:
        # The unit decides how big energy and power may be, see "_convert".
        return value
    unit = unit_of(state)
    if key in FAHRENHEIT_KEYS and unit == UnitOfTemperature.FAHRENHEIT:
        # Home Assistant shows temperatures in °F with US units.
        value = TemperatureConverter.convert(value, unit, UnitOfTemperature.CELSIUS)
    elif key == CONF_FLOW and (known := _FLOW_UNITS.get(str(unit).lower())):
        # myUplink reports l/min. Other flow sensors often use m³/h or l/h.
        value = VolumeFlowRateConverter.convert(
            value, known, UnitOfVolumeFlowRate.LITERS_PER_MINUTE
        )
    return plausible(key, value)
