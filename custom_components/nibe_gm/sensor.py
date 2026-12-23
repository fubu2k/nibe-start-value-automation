"""Sensors for the automation and the compressor statistics."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, override

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfEnergy,
    UnitOfFrequency,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import (
    CONF_ADD_HEAT,
    CONF_DEGREE_MINUTES,
    CONF_ENERGY,
    CONF_FLOW,
    CONF_FREQUENCY,
    CONF_HEAT_OUTPUT,
    CONF_HOT_WATER_CHARGING,
    CONF_NUMBER_OF_STARTS,
    CONF_RETURN,
    CONF_ROOM,
    UNIT_DEGREE_MINUTES,
)
from .coordinator import DecisionBasis, Monitoring, NibeGmConfigEntry, NibeGmData
from .entity import NibeGmEntity
from .logic import CheckResult
from .ratings import PUMP_TYPES, CurveAdvice

PARALLEL_UPDATES = 0

RESULTS = [result.value for result in CheckResult]


@dataclass(frozen=True, kw_only=True)
class NibeGmSensorDescription(SensorEntityDescription):
    """Describes a sensor."""

    value_fn: Callable[[NibeGmData], date | datetime | float | str | None]
    # The sensor is only created if this optional source entity is configured.
    source: str | None = None


def _counter(
    key: str,
    value_fn: Callable[[NibeGmData], int | None],
    source: str | None = CONF_NUMBER_OF_STARTS,
) -> NibeGmSensorDescription:
    """Describe a counter that resets every day or week."""
    return NibeGmSensorDescription(
        key=key,
        translation_key=key,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=value_fn,
        source=source,
    )


def _duration(
    key: str, value_fn: Callable[[NibeGmData], float]
) -> NibeGmSensorDescription:
    """Describe a daily runtime in hours."""
    return NibeGmSensorDescription(
        key=key,
        translation_key=key,
        device_class=SensorDeviceClass.DURATION,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfTime.HOURS,
        suggested_display_precision=1,
        value_fn=lambda data: round(value_fn(data) / 3600, 2),
        source=CONF_FREQUENCY,
    )


def _average(
    key: str,
    value_fn: Callable[[NibeGmData], float | None],
    source: str | None = CONF_NUMBER_OF_STARTS,
) -> NibeGmSensorDescription:
    """Describe an average per day over 14 days."""
    return NibeGmSensorDescription(
        key=key,
        translation_key=key,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=value_fn,
        source=source,
    )


def _run_length(
    key: str, value_fn: Callable[[NibeGmData], float | None]
) -> NibeGmSensorDescription:
    """Describe the average length of a run in minutes."""
    return NibeGmSensorDescription(
        key=key,
        translation_key=key,
        device_class=SensorDeviceClass.DURATION,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        suggested_unit_of_measurement=UnitOfTime.HOURS,
        suggested_display_precision=1,
        value_fn=value_fn,
        source=CONF_FREQUENCY,
    )


def _share(part: float, total: float) -> int | None:
    """Return a share in percent or None without runtime."""
    return round(part / total * 100) if total > 0 else None


SENSORS: tuple[NibeGmSensorDescription, ...] = (
    NibeGmSensorDescription(
        key="status",
        translation_key="status",
        device_class=SensorDeviceClass.ENUM,
        options=RESULTS,
        value_fn=lambda data: data.status,
    ),
    NibeGmSensorDescription(
        key="last_result",
        translation_key="last_result",
        device_class=SensorDeviceClass.ENUM,
        options=RESULTS,
        value_fn=lambda data: data.last_result,
    ),
    NibeGmSensorDescription(
        key="target",
        translation_key="target",
        native_unit_of_measurement=UNIT_DEGREE_MINUTES,
        value_fn=lambda data: data.target,
    ),
    NibeGmSensorDescription(
        key="outdoor_mean",
        translation_key="outdoor_mean",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1,
        value_fn=lambda data: data.mean,
    ),
    NibeGmSensorDescription(
        key="last_attempt",
        translation_key="last_attempt",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda data: data.last_attempt,
    ),
    NibeGmSensorDescription(
        key="last_check",
        translation_key="last_check",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: data.last_check,
    ),
    NibeGmSensorDescription(
        key="next_check",
        translation_key="next_check",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda data: data.next_check,
    ),
    NibeGmSensorDescription(
        key="errors",
        translation_key="errors",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: data.errors,
    ),
    NibeGmSensorDescription(
        key="writes",
        translation_key="writes",
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: data.writes,
    ),
    # myUplink reports degree minutes without a state class, so Home Assistant
    # keeps no long-term statistics for them. This sensor fills that gap.
    NibeGmSensorDescription(
        key="degree_minutes",
        translation_key="degree_minutes",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UNIT_DEGREE_MINUTES,
        value_fn=lambda data: data.degree_minutes,
        source=CONF_DEGREE_MINUTES,
    ),
    _duration("runtime_today", lambda data: data.day.runtime),
    _duration("very_high_heating_today", lambda data: data.day.very_high_heating),
    _duration("very_high_hot_water_today", lambda data: data.day.very_high_hot_water),
    NibeGmSensorDescription(
        key="share_low",
        translation_key="share_low",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        value_fn=lambda data: _share(data.day.low, data.day.runtime),
        source=CONF_FREQUENCY,
    ),
    NibeGmSensorDescription(
        key="share_peak",
        translation_key="share_peak",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        value_fn=lambda data: _share(data.day.peak, data.day.runtime),
        source=CONF_FREQUENCY,
    ),
    NibeGmSensorDescription(
        key="frequency_mean",
        translation_key="frequency_mean",
        device_class=SensorDeviceClass.FREQUENCY,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfFrequency.HERTZ,
        suggested_display_precision=0,
        value_fn=lambda data: data.frequency_mean,
        source=CONF_FREQUENCY,
    ),
    NibeGmSensorDescription(
        key="frequency_max",
        translation_key="frequency_max",
        device_class=SensorDeviceClass.FREQUENCY,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfFrequency.HERTZ,
        suggested_display_precision=0,
        value_fn=lambda data: data.frequency_max,
        source=CONF_FREQUENCY,
    ),
    _counter("starts_today", lambda data: data.starts_today),
    _counter("starts_week", lambda data: data.starts_week),
    NibeGmSensorDescription(
        key="starts_14_days",
        translation_key="starts_14_days",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda data: data.starts_14_days,
        source=CONF_NUMBER_OF_STARTS,
    ),
    NibeGmSensorDescription(
        key="starts_per_day",
        translation_key="starts_per_day",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=lambda data: data.starts_per_day,
        source=CONF_NUMBER_OF_STARTS,
    ),
    NibeGmSensorDescription(
        key="cold_per_year",
        translation_key="cold_per_year",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda data: data.monitoring.cold_per_year,
        source=CONF_NUMBER_OF_STARTS,
    ),
    _counter("cold_today", lambda data: data.cold_today),
    _counter("cold_week", lambda data: data.cold_week),
    _counter("after_defrost_today", lambda data: data.after_defrost_today),
    _counter("after_defrost_week", lambda data: data.after_defrost_week),
    _counter("switch_today", lambda data: data.switch_today),
    _counter("switch_week", lambda data: data.switch_week),
    _counter("defrosts_today", lambda data: data.defrosts_today, None),
    _counter("defrosts_week", lambda data: data.defrosts_week, None),
    _average("cold_per_day", lambda data: data.cold_per_day),
    _average("after_defrost_per_day", lambda data: data.after_defrost_per_day),
    _average("switch_per_day", lambda data: data.switch_per_day),
    _average("defrosts_per_day", lambda data: data.defrosts_per_day, None),
    _run_length("runtime_per_start", lambda data: data.runtime_per_start),
    _run_length("runtime_per_start_today", lambda data: data.runtime_per_start_today),
    NibeGmSensorDescription(
        key="energy_today",
        translation_key="energy_today",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=1,
        value_fn=lambda data: data.energy_today,
        source=CONF_ENERGY,
    ),
    NibeGmSensorDescription(
        key="add_heat_today",
        translation_key="add_heat_today",
        device_class=SensorDeviceClass.DURATION,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfTime.HOURS,
        suggested_display_precision=1,
        value_fn=lambda data: data.add_heat_today,
        source=CONF_ADD_HEAT,
    ),
    NibeGmSensorDescription(
        key="add_heat_energy_today",
        translation_key="add_heat_energy_today",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=1,
        value_fn=lambda data: data.add_heat_energy_today,
        source=CONF_ADD_HEAT,
    ),
    NibeGmSensorDescription(
        key="cop_today",
        translation_key="cop_today",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=lambda data: data.cop_today,
        source=CONF_HEAT_OUTPUT,
    ),
    NibeGmSensorDescription(
        key="paused_until",
        translation_key="paused_until",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda data: data.paused_until,
    ),
)

FORECAST_SENSORS: tuple[NibeGmSensorDescription, ...] = (
    NibeGmSensorDescription(
        key="forecast_mean",
        translation_key="forecast_mean",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1,
        value_fn=lambda data: data.forecast,
    ),
    NibeGmSensorDescription(
        key="decision_basis",
        translation_key="decision_basis",
        device_class=SensorDeviceClass.ENUM,
        options=[basis.value for basis in DecisionBasis],
        value_fn=lambda data: data.basis,
    ),
)

SUMMARY_SENSOR = NibeGmSensorDescription(
    key="summary",
    translation_key="summary",
    device_class=SensorDeviceClass.ENUM,
    options=["good", "notice", "problem"],
    value_fn=lambda data: data.summary,
)


def _monitored(
    key: str,
    value_fn: Callable[[Monitoring], date | datetime | float | str | None],
    source: str | None = None,
    **kwargs: Any,
) -> NibeGmSensorDescription:
    """Describe a value of the long-term monitoring."""
    return NibeGmSensorDescription(
        key=key,
        translation_key=key,
        value_fn=lambda data: value_fn(data.monitoring),
        source=source,
        **kwargs,
    )


def _gm(
    key: str, value_fn: Callable[[Monitoring], float | None], source: str | None
) -> NibeGmSensorDescription:
    """Describe a value in degree minutes."""
    return _monitored(
        key,
        value_fn,
        source,
        native_unit_of_measurement=UNIT_DEGREE_MINUTES,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
    )


def _minutes(
    key: str, value_fn: Callable[[Monitoring], float | None]
) -> NibeGmSensorDescription:
    """Describe a duration in minutes."""
    return _monitored(
        key,
        value_fn,
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        state_class=SensorStateClass.MEASUREMENT,
        # Readings often come every 5 minutes only, so decimals would mislead.
        suggested_display_precision=0,
    )


# States of the heating curve sensor. The curve itself is fine while the heat only
# has to be spread better.
CURVE_STATES = {
    CurveAdvice.LOWER: "lower",
    CurveAdvice.OK: "ok",
    CurveAdvice.SPREAD_HEAT: "ok",
    CurveAdvice.RAISE: "raise",
}
MONITORING_SENSORS: tuple[NibeGmSensorDescription, ...] = (
    _gm("add_heat_threshold", lambda data: data.add_heat_threshold, None),
    _gm("add_heat_margin", lambda data: data.add_heat_margin, CONF_DEGREE_MINUTES),
    _gm(
        "add_heat_margin_min",
        lambda data: data.add_heat_margin_min,
        CONF_DEGREE_MINUTES,
    ),
    _monitored(
        "spread_today",
        lambda data: data.spread_today,
        CONF_RETURN,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.KELVIN,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
    ),
    _monitored(
        "flow_today",
        lambda data: data.flow_today,
        CONF_FLOW,
        native_unit_of_measurement="l/min",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
    ),
    _monitored(
        "hot_water_charges_today",
        lambda data: data.hw_charges_today,
        state_class=SensorStateClass.TOTAL_INCREASING,
    ),
    _monitored(
        "hot_water_runtime_today",
        lambda data: data.hw_runtime_today,
        CONF_FREQUENCY,
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        state_class=SensorStateClass.TOTAL_INCREASING,
    ),
    _monitored(
        "hot_water_energy_today",
        lambda data: data.hw_energy_today,
        CONF_ENERGY,
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        state_class=SensorStateClass.TOTAL_INCREASING,
        suggested_display_precision=2,
    ),
    _monitored(
        "hot_water_share",
        lambda data: None if data.hw_share_today is None else data.hw_share_today * 100,
        CONF_ENERGY,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
    ),
    _monitored(
        "legionella_last",
        lambda data: data.legionella_last,
        CONF_HOT_WATER_CHARGING,
        device_class=SensorDeviceClass.TIMESTAMP,
    ),
    _minutes("defrost_duration", lambda data: data.defrost_duration),
    _minutes("defrost_longest", lambda data: data.defrost_longest),
    _minutes("defrost_interval", lambda data: data.defrost_interval),
    _monitored(
        "kwh_per_degree_day",
        lambda data: data.kwh_per_kd,
        CONF_ENERGY,
        native_unit_of_measurement="kWh/Kd",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
    ),
    _monitored(
        "cop_heating_band",
        lambda data: data.cop_month,
        CONF_HEAT_OUTPUT,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
    ),
    _monitored(
        "room_7d",
        lambda data: data.room_7d,
        CONF_ROOM,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
    ),
    _monitored(
        "heating_curve",
        lambda data: CURVE_STATES[data.curve_advice] if data.curve_advice else None,
        CONF_ROOM,
        device_class=SensorDeviceClass.ENUM,
        options=list(dict.fromkeys(CURVE_STATES.values())),
    ),
    _monitored(
        "data_age",
        lambda data: data.data_age,
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)
LOG_SENSOR = NibeGmSensorDescription(
    key="long_term",
    translation_key="long_term",
    native_unit_of_measurement=UnitOfTime.DAYS,
    value_fn=lambda data: data.monitoring.days,
)
CHANGES_SENSOR = NibeGmSensorDescription(
    key="change_log",
    translation_key="change_log",
    device_class=SensorDeviceClass.TIMESTAMP,
    value_fn=lambda data: data.last_attempt,
)

ZONE_SENSOR = NibeGmSensorDescription(
    key="zone_evaluation",
    translation_key="zone_evaluation",
    device_class=SensorDeviceClass.DURATION,
    native_unit_of_measurement=UnitOfTime.DAYS,
    suggested_display_precision=1,
    value_fn=lambda data: data.zone_days,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NibeGmConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors."""
    coordinator = entry.runtime_data
    async_add_entities(
        NibeGmSensor(coordinator, description)
        for description in SENSORS
        if description.source is None or description.source in coordinator.entities
    )
    async_add_entities([NibeGmSummarySensor(coordinator, SUMMARY_SENSOR)])
    async_add_entities(
        NibeGmSensor(coordinator, description)
        for description in MONITORING_SENSORS
        if description.source is None or description.source in coordinator.entities
    )
    async_add_entities(
        [
            NibeGmLongTermSensor(coordinator, LOG_SENSOR),
            NibeGmChangesSensor(coordinator, CHANGES_SENSOR),
        ]
    )
    if coordinator.weather is not None:
        async_add_entities(
            NibeGmSensor(coordinator, description) for description in FORECAST_SENSORS
        )
    if coordinator.evaluates_zones:
        async_add_entities([NibeGmZoneSensor(coordinator, ZONE_SENSOR)])


class NibeGmSensor(NibeGmEntity, SensorEntity):
    """Shows a calculated value."""

    entity_description: NibeGmSensorDescription

    @property
    @override
    def native_value(self) -> date | datetime | float | str | None:
        """Return the value."""
        return self.entity_description.value_fn(self.coordinator.data)


class NibeGmZoneSensor(NibeGmSensor):
    """Shows the evaluated days, the key figures are in the attributes."""

    _unrecorded_attributes = frozenset({"by_start_value", "comparison"})

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the key figures per start value."""
        return {
            "by_start_value": self.coordinator.data.zones,
            "comparison": self.coordinator.data.zone_comparison,
        }


class NibeGmLongTermSensor(NibeGmSensor):
    """Days of the long-term monitoring, the tables are in the attributes."""

    _unrecorded_attributes = frozenset({"months", "cop_bands", "defrost_bands"})

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the monthly values and the bands."""
        monitoring = self.coordinator.data.monitoring
        return {
            "months": monitoring.months,
            "cop_bands": monitoring.cop_bands,
            "defrost_bands": monitoring.defrost_bands,
        }


class NibeGmChangesSensor(NibeGmSensor):
    """Time of the last write, all writes are in the attributes."""

    _unrecorded_attributes = frozenset({"changes"})

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the change log, newest first."""
        return {"changes": self.coordinator.data.monitoring.changes}


class NibeGmSummarySensor(NibeGmSensor):
    """Traffic light, the sentences and the guide values are in the attributes."""

    _unrecorded_attributes = frozenset({"text", "checks", "pump_type", "cop_source"})

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the sentences and the rated values."""
        kind = PUMP_TYPES.get(self.coordinator.data.pump_type, PUMP_TYPES["air_water"])
        return {
            "text": self.coordinator.data.summary_text,
            "checks": self.coordinator.data.checks,
            "pump_type": self.coordinator.texts(*kind.name),
            "cop_source": self.coordinator.texts(*kind.source),
        }
