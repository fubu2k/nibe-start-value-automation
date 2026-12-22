"""Check times as time entities, changeable in the dashboard."""

from __future__ import annotations

from datetime import time
from typing import override

from homeassistant.components.time import TimeEntity, TimeEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import TIME_KEYS
from .coordinator import NibeGmConfigEntry
from .entity import NibeGmEntity

PARALLEL_UPDATES = 0

TIMES = tuple(TimeEntityDescription(key=key, translation_key=key) for key in TIME_KEYS)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NibeGmConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the check times."""
    async_add_entities(
        NibeGmTime(entry.runtime_data, description) for description in TIMES
    )


class NibeGmTime(NibeGmEntity, TimeEntity):
    """A check time. A change applies from the next time of day on."""

    _attr_entity_category = EntityCategory.CONFIG

    @property
    @override
    def native_value(self) -> time:
        """Return the check time."""
        options = self.coordinator.config_entry.options
        return time.fromisoformat(options[self.entity_description.key])

    @override
    async def async_set_value(self, value: time) -> None:
        """Save the check time and plan the checks again."""
        self.coordinator.async_change_setting(
            self.entity_description.key, value.replace(microsecond=0).isoformat()
        )
