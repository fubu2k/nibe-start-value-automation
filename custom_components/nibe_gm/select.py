"""Selections: a pause, a comparison of two start values and the view."""

from __future__ import annotations

from typing import override

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .compare import CompareZone
from .const import PAUSE_DAYS, PAUSE_OFF, VIEWS
from .coordinator import NibeGmConfigEntry, NibeGmCoordinator
from .entity import NibeGmEntity

# The selections show what is set right now. The calculated data can be a second old,
# and "next option" would then go on from the wrong one.
PARALLEL_UPDATES = 0

PAUSE = SelectEntityDescription(
    key="pause", translation_key="pause", options=[PAUSE_OFF, *PAUSE_DAYS]
)
VIEW = SelectEntityDescription(key="view", translation_key="view", options=list(VIEWS))

# The time span that the page "History" shows
SPANS = ("day", "week", "month", "year")
SPAN = SelectEntityDescription(
    key="history_span", translation_key="history_span", options=list(SPANS)
)
# How much the page "History" shows: the key chart of every question, or all
DETAILS = ("main", "all")
DETAIL = SelectEntityDescription(
    key="history_detail", translation_key="history_detail", options=list(DETAILS)
)

COMPARE = SelectEntityDescription(
    key="compare", translation_key="compare", options=list(CompareZone)
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NibeGmConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the selection."""
    coordinator = entry.runtime_data
    entities: list[SelectEntity] = [
        NibeGmPauseSelect(coordinator, PAUSE),
        NibeGmDisplaySelect(coordinator, SPAN),
        NibeGmDisplaySelect(coordinator, DETAIL),
    ]
    if coordinator.evaluates_cooling:
        entities.append(NibeGmViewSelect(coordinator, VIEW))
    if coordinator.evaluates_zones:
        entities.append(NibeGmCompareSelect(coordinator, COMPARE))
    async_add_entities(entities)


class NibeGmPauseSelect(NibeGmEntity, SelectEntity):
    """Pauses the automation for a number of days."""

    @property
    @override
    def current_option(self) -> str:
        """Return the length of the active pause."""
        return self.coordinator.pause

    @override
    async def async_select_option(self, option: str) -> None:
        """Start or end a pause."""
        await self.coordinator.async_set_pause(
            option, context=self._context, entity_id=self.entity_id
        )
        self.async_write_ha_state()


class NibeGmCompareSelect(NibeGmEntity, SelectEntity):
    """Starts a comparison of two start values that ends by itself."""

    @property
    @override
    def current_option(self) -> str:
        """Return the zone that is compared."""
        return self.coordinator.compare_zone

    @override
    async def async_select_option(self, option: str) -> None:
        """Start or end a comparison."""
        await self.coordinator.async_set_comparison(
            option, context=self._context, entity_id=self.entity_id
        )
        self.async_write_ha_state()


class NibeGmViewSelect(NibeGmEntity, SelectEntity):
    """Chooses whether the dashboard shows the charts for heating or cooling.

    This is a setting of the display. It changes nothing at the heat pump.
    """

    @property
    @override
    def current_option(self) -> str:
        """Return the selected view."""
        return self.coordinator.view

    @override
    async def async_select_option(self, option: str) -> None:
        """Change the view."""
        await self.coordinator.async_set_view(option)
        self.async_write_ha_state()


class NibeGmDisplaySelect(NibeGmEntity, SelectEntity, RestoreEntity):
    """Chooses what the page "History" shows: the time span or how many charts.

    This is a setting of the display. It changes nothing at the heat pump.
    """

    def __init__(
        self, coordinator: NibeGmCoordinator, description: SelectEntityDescription
    ) -> None:
        """Start with the first option."""
        super().__init__(coordinator, description)
        options = description.options or []
        self._attr_current_option = options[0] if options else None

    @override
    async def async_added_to_hass(self) -> None:
        """Take over the selection from before the restart."""
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state in self.options:
            self._attr_current_option = last.state

    @override
    async def async_select_option(self, option: str) -> None:
        """Change the selection."""
        self._attr_current_option = option
        self.async_write_ha_state()
