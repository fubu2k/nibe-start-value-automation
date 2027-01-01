"""Sliders for stages, thresholds, hysteresis and lock."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
import math
from typing import override

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
)
from homeassistant.const import EntityCategory, UnitOfTemperature, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import (
    CONF_COMPARE_VALUE,
    CONF_HYSTERESIS,
    CONF_LOCK_HOURS,
    CONF_REFERENCE_ROOM,
    CONF_REFERENCE_ROOM_TARGET,
    CONF_ROOM,
    CONF_ROOM_TARGET,
    CONF_STAGE_COLD,
    CONF_STAGE_MILD,
    CONF_STAGE_WARM,
    CONF_T_HIGH,
    CONF_T_LOW,
    HYSTERESIS_RANGE,
    LOCK_RANGE,
    ROOM_TARGET_RANGE,
    STAGE_RANGE,
    STAGE_STEP,
    T_HIGH_RANGE,
    T_LOW_RANGE,
    UNIT_DEGREE_MINUTES,
)
from .coordinator import NibeGmConfigEntry
from .entity import NibeGmEntity
from .logic import Settings

PARALLEL_UPDATES = 0

STAGE_MIN, STAGE_MAX, _ = STAGE_RANGE
HIGH_MIN, HIGH_MAX, HIGH_STEP = T_HIGH_RANGE
LOW_MIN, LOW_MAX, LOW_STEP = T_LOW_RANGE
HYST_MIN, HYST_MAX, HYST_STEP = HYSTERESIS_RANGE
ROOM_MIN, ROOM_MAX, ROOM_STEP = ROOM_TARGET_RANGE
# Same limits as in the form.
LOCK_MIN, LOCK_MAX, LOCK_STEP = LOCK_RANGE


def _step_above(value: float, step: float) -> float:
    """Return the smallest multiple of step that is greater than value."""
    return (math.floor(value / step) + 1) * step


def _step_below(value: float, step: float) -> float:
    """Return the largest multiple of step that is less than value."""
    return (math.ceil(value / step) - 1) * step


@dataclass(frozen=True, kw_only=True)
class NibeGmNumberDescription(NumberEntityDescription):
    """Describes a slider. The key is also the key of the option.

    The limits follow the neighboring values. That way a slider cannot reach a
    combination that the control would have to reject.
    """

    value_fn: Callable[[Settings], float]
    min_fn: Callable[[Settings], float]
    max_fn: Callable[[Settings], float]
    # Optional source without which the slider makes no sense
    source: str | None = None


def _room(
    key: str, source: str, value_fn: Callable[[Settings], float]
) -> NibeGmNumberDescription:
    """Describe the slider of a wanted room temperature."""
    return NibeGmNumberDescription(
        key=key,
        translation_key=key,
        device_class=NumberDeviceClass.TEMPERATURE,
        native_step=ROOM_STEP,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        value_fn=value_fn,
        min_fn=lambda settings: ROOM_MIN,
        max_fn=lambda settings: ROOM_MAX,
        source=source,
    )


def _stage(
    key: str,
    index: int,
    min_fn: Callable[[Settings], float],
    max_fn: Callable[[Settings], float],
) -> NibeGmNumberDescription:
    """Describe the slider of a start value."""
    return NibeGmNumberDescription(
        key=key,
        translation_key=key,
        native_step=STAGE_STEP,
        native_unit_of_measurement=UNIT_DEGREE_MINUTES,
        value_fn=lambda settings: settings.stages[index],
        min_fn=min_fn,
        max_fn=max_fn,
    )


NUMBERS: tuple[NibeGmNumberDescription, ...] = (
    _stage(
        CONF_STAGE_WARM,
        0,
        lambda settings: STAGE_MIN,
        lambda settings: settings.stages[1] - STAGE_STEP,
    ),
    _stage(
        CONF_STAGE_MILD,
        1,
        lambda settings: settings.stages[0] + STAGE_STEP,
        lambda settings: settings.stages[2] - STAGE_STEP,
    ),
    _stage(
        CONF_STAGE_COLD,
        2,
        lambda settings: settings.stages[1] + STAGE_STEP,
        lambda settings: STAGE_MAX,
    ),
    NibeGmNumberDescription(
        key=CONF_T_HIGH,
        translation_key=CONF_T_HIGH,
        device_class=NumberDeviceClass.TEMPERATURE,
        native_step=HIGH_STEP,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        value_fn=lambda settings: settings.thresholds[0],
        min_fn=lambda settings: max(
            HIGH_MIN,
            _step_above(settings.thresholds[1] + 2 * settings.hysteresis, HIGH_STEP),
        ),
        max_fn=lambda settings: HIGH_MAX,
    ),
    NibeGmNumberDescription(
        key=CONF_T_LOW,
        translation_key=CONF_T_LOW,
        device_class=NumberDeviceClass.TEMPERATURE,
        native_step=LOW_STEP,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        value_fn=lambda settings: settings.thresholds[1],
        min_fn=lambda settings: LOW_MIN,
        max_fn=lambda settings: min(
            LOW_MAX,
            _step_below(settings.thresholds[0] - 2 * settings.hysteresis, LOW_STEP),
        ),
    ),
    NibeGmNumberDescription(
        key=CONF_LOCK_HOURS,
        translation_key=CONF_LOCK_HOURS,
        device_class=NumberDeviceClass.DURATION,
        native_step=LOCK_STEP,
        native_unit_of_measurement=UnitOfTime.HOURS,
        value_fn=lambda settings: settings.lock / timedelta(hours=1),
        min_fn=lambda settings: LOCK_MIN,
        max_fn=lambda settings: LOCK_MAX,
    ),
    NibeGmNumberDescription(
        key=CONF_HYSTERESIS,
        translation_key=CONF_HYSTERESIS,
        native_step=HYST_STEP,
        native_unit_of_measurement="K",
        value_fn=lambda settings: settings.hysteresis,
        min_fn=lambda settings: HYST_MIN,
        max_fn=lambda settings: min(
            HYST_MAX,
            _step_below(
                (settings.thresholds[0] - settings.thresholds[1]) / 2, HYST_STEP
            ),
        ),
    ),
    NibeGmNumberDescription(
        key=CONF_COMPARE_VALUE,
        translation_key=CONF_COMPARE_VALUE,
        native_step=STAGE_STEP,
        native_unit_of_measurement=UNIT_DEGREE_MINUTES,
        value_fn=lambda settings: settings.compare_value,
        min_fn=lambda settings: STAGE_MIN,
        max_fn=lambda settings: STAGE_MAX,
    ),
    _room(CONF_ROOM_TARGET, CONF_ROOM, lambda settings: settings.room_target),
    _room(
        CONF_REFERENCE_ROOM_TARGET,
        CONF_REFERENCE_ROOM,
        lambda settings: settings.reference_room_target,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NibeGmConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sliders."""
    async_add_entities(
        NibeGmNumber(entry.runtime_data, description)
        for description in NUMBERS
        if (
            description.source is None
            or description.source in entry.runtime_data.entities
        )
        and (
            description.key != CONF_COMPARE_VALUE or entry.runtime_data.evaluates_zones
        )
    )


class NibeGmNumber(NibeGmEntity, NumberEntity):
    """Changes a setting. This alone never writes to the heat pump."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.SLIDER
    entity_description: NibeGmNumberDescription

    @property
    @override
    def native_value(self) -> float:
        """Return the setting."""
        return self.entity_description.value_fn(self.coordinator.settings)

    @property
    @override
    def native_min_value(self) -> float:
        """Return the lowest value that fits the other settings."""
        return self.entity_description.min_fn(self.coordinator.settings)

    @property
    @override
    def native_max_value(self) -> float:
        """Return the highest value that fits the other settings."""
        return self.entity_description.max_fn(self.coordinator.settings)

    @override
    async def async_set_native_value(self, value: float) -> None:
        """Save the setting."""
        self.coordinator.async_change_setting(
            self.entity_description.key,
            value,
            context=self._context,
            entity_id=self.entity_id,
        )
        self.async_write_ha_state()
