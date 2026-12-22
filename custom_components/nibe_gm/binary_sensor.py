"""Binary sensors for high compressor frequencies."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import override

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CONF_FREQUENCY
from .coordinator import NibeGmConfigEntry, NibeGmData
from .entity import NibeGmEntity

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class NibeGmBinarySensorDescription(BinarySensorEntityDescription):
    """Describes a binary sensor."""

    value_fn: Callable[[NibeGmData], bool | None]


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


class NibeGmBinarySensor(NibeGmEntity, BinarySensorEntity):
    """Shows whether the compressor runs above 75 Hz."""

    entity_description: NibeGmBinarySensorDescription

    @property
    @override
    def is_on(self) -> bool | None:
        """Return the state."""
        return self.entity_description.value_fn(self.coordinator.data)
