"""Selections: a pause that ends by itself, and the view of the dashboard."""

from __future__ import annotations

from typing import override

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import PAUSE_DAYS, PAUSE_OFF, VIEWS
from .coordinator import NibeGmConfigEntry
from .entity import NibeGmEntity

PARALLEL_UPDATES = 0

PAUSE = SelectEntityDescription(
    key="pause", translation_key="pause", options=[PAUSE_OFF, *PAUSE_DAYS]
)
VIEW = SelectEntityDescription(key="view", translation_key="view", options=list(VIEWS))


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NibeGmConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the selection."""
    coordinator = entry.runtime_data
    entities: list[SelectEntity] = [NibeGmPauseSelect(coordinator, PAUSE)]
    if coordinator.evaluates_cooling:
        entities.append(NibeGmViewSelect(coordinator, VIEW))
    async_add_entities(entities)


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


class NibeGmViewSelect(NibeGmEntity, SelectEntity):
    """Chooses whether the dashboard shows the charts for heating or cooling.

    This is a setting of the display. It changes nothing at the heat pump.
    """

    @property
    @override
    def current_option(self) -> str:
        """Return the selected view."""
        return self.coordinator.data.view

    @override
    async def async_select_option(self, option: str) -> None:
        """Change the view."""
        await self.coordinator.async_set_view(option)
