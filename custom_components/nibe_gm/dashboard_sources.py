"""Looks up the entities, the settings and the texts for the dashboard."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.const import ATTR_RESTORED, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .binary_sensor import COOLING_SENSORS as COOLING_BINARY
from .const import DOMAIN
from .coordinator import NibeGmConfigEntry, NibeGmCoordinator
from .dashboard_cards import Card, _has_mean, _tile
from .sensor import COOLING_SENSORS
from .texts import Texts

# The source that each figure for cooling needs, by the key of its entity
COOLING_SOURCE_OF = {
    **{item.key: item.cooling_source for item in COOLING_BINARY},
    **{item.key: item.cooling_source for item in COOLING_SENSORS},
}


@dataclass(frozen=True)
class DashboardSources:
    """What the pages need to know. Entities that do not exist are None."""

    hass: HomeAssistant
    entry: NibeGmConfigEntry

    @property
    def coordinator(self) -> NibeGmCoordinator:
        """Return the coordinator with the settings and the configured entities."""
        return self.entry.runtime_data

    @property
    def t(self) -> Texts:
        """Return the texts in the language of the dashboard."""
        return self.coordinator.texts

    def source(self, key: str) -> str | None:
        """Return the entity ID of a configured source."""
        return self.coordinator.entities.get(key)

    def own(self, platform: Platform, key: str) -> str | None:
        """Return the current entity ID of an own entity."""
        registry = er.async_get(self.hass)
        entity_id = registry.async_get_entity_id(
            platform, DOMAIN, f"{self.entry.entry_id}_{key}"
        )
        if entity_id is None:
            return None
        registry_entry = registry.async_get(entity_id)
        if registry_entry is None or registry_entry.disabled:
            return None
        # For cooling: the figure lost its source, which was turned off or is gone
        if not self.coordinator.cooling_figure_usable(COOLING_SOURCE_OF.get(key)):
            return None
        # Left over in the registry from a source that is no longer selected
        state = self.hass.states.get(entity_id)
        if state is not None and state.attributes.get(ATTR_RESTORED):
            return None
        return entity_id

    def sensor(self, key: str) -> str | None:
        """Return the entity ID of an own sensor."""
        return self.own(Platform.SENSOR, key)

    def averaged(self, key: str) -> str | None:
        """Return a source entity if it has long-term averages."""
        entity_id = self.source(key)
        if entity_id is None or not _has_mean(
            self.hass, er.async_get(self.hass), entity_id
        ):
            return None
        return entity_id

    def slider(self, key: str, name: str, icon: str, color: str) -> Card | None:
        """Build a tile with a slider."""
        return _tile(
            self.own(Platform.NUMBER, key),
            name,
            12,
            icon=icon,
            color=color,
            features=[{"type": "numeric-input", "style": "slider"}],
        )

    @property
    def cooling_view(self) -> str | None:
        """Return the sensor for the view, which is only there while cooling counts."""
        return self.own(Platform.BINARY_SENSOR, "cooling_view")
