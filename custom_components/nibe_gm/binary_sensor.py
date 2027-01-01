"""Binary sensors for high compressor frequencies and for cooling."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, override

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CONF_COOLING_START, CONF_FREQUENCY
from .coordinator import NibeGmConfigEntry
from .coordinator_data import NibeGmData
from .entity import NibeGmEntity

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class NibeGmBinarySensorDescription(BinarySensorEntityDescription):
    """Describes a binary sensor."""

    value_fn: Callable[[NibeGmData], bool | None]
    # Source for cooling the sensor needs. Without it, the sensor is not created.
    cooling_source: str | None = None
    attributes_fn: Callable[[NibeGmData], dict[str, Any]] | None = None


BINARY_SENSORS: tuple[NibeGmBinarySensorDescription, ...] = (
    NibeGmBinarySensorDescription(
        key="very_high_heating",
        translation_key="very_high_heating",
        device_class=BinarySensorDeviceClass.RUNNING,
        value_fn=lambda data: data.very_high_heating,
    ),
    NibeGmBinarySensorDescription(
        key="very_high_hot_water",
        translation_key="very_high_hot_water",
        device_class=BinarySensorDeviceClass.RUNNING,
        value_fn=lambda data: data.very_high_hot_water,
    ),
)

# Only created while cooling is evaluated. They only read.
COOLING_SENSORS: tuple[NibeGmBinarySensorDescription, ...] = (
    NibeGmBinarySensorDescription(
        key="cooling_active",
        translation_key="cooling_active",
        device_class=BinarySensorDeviceClass.RUNNING,
        value_fn=lambda data: data.cooling_active,
    ),
    NibeGmBinarySensorDescription(
        key="cooling_season",
        translation_key="cooling_season",
        value_fn=lambda data: data.cooling_season,
        cooling_source=CONF_COOLING_START,
    ),
    NibeGmBinarySensorDescription(
        key="cooling_view",
        translation_key="cooling_view",
        value_fn=lambda data: data.cooling_view,
        # The dashboard shows them in the cooling view.
        attributes_fn=lambda data: {
            "hints": data.cooling_hints,
            "has_hints": STATE_ON if data.cooling_hints else STATE_OFF,
        },
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NibeGmConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the binary sensors."""
    coordinator = entry.runtime_data
    if CONF_FREQUENCY in coordinator.entities:
        async_add_entities(
            NibeGmBinarySensor(coordinator, description)
            for description in BINARY_SENSORS
        )
    if coordinator.evaluates_cooling:
        async_add_entities(
            NibeGmBinarySensor(coordinator, description)
            for description in COOLING_SENSORS
            if description.cooling_source is None
            or description.cooling_source in coordinator.cooling_sources
        )


class NibeGmBinarySensor(NibeGmEntity, BinarySensorEntity):
    """Shows a yes or no that the coordinator worked out."""

    entity_description: NibeGmBinarySensorDescription
    _unrecorded_attributes = frozenset({"hints", "has_hints"})

    @property
    @override
    def available(self) -> bool:
        """Return False while the source of the sensor is gone or turned off."""
        source = self.entity_description.cooling_source
        return super().available and (
            source is None or self.coordinator.cooling_source_available(source)
        )

    @property
    @override
    def is_on(self) -> bool | None:
        """Return the state."""
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the hints for cooling, or nothing for the other sensors."""
        attributes_fn = self.entity_description.attributes_fn
        return None if attributes_fn is None else attributes_fn(self.coordinator.data)
