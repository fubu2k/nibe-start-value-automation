"""Selection of a pause that ends by itself."""

from __future__ import annotations

from typing import override

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import PAUSE_DAYS, PAUSE_OFF
from .coordinator import NibeGmConfigEntry
from .entity import NibeGmEntity

PARALLEL_UPDATES = 0

PAUSE = SelectEntityDescription(
    key="pause", translation_key="pause", options=[PAUSE_OFF, *PAUSE_DAYS]
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NibeGmConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the selection."""
    async_add_entities([NibeGmPauseSelect(entry.runtime_data, PAUSE)])


class NibeGmPauseSelect(NibeGmEntity, SelectEntity):
    """Pauses the automation for a number of days."""

    @property
    @override
    def current_option(self) -> str:
        """Return the length of the active pause."""
        return self.coordinator.data.pause

    @override
    async def async_select_option(self, option: str) -> None:
        """Start or end a pause."""
        await self.coordinator.async_set_pause(option)
