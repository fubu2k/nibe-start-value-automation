"""Base entity of the NIBE start value automation."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, OFF_BY_DEFAULT
from .coordinator import NibeGmCoordinator


class NibeGmEntity(CoordinatorEntity[NibeGmCoordinator]):
    """Common properties of all entities."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: NibeGmCoordinator, description: EntityDescription
    ) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_entity_registry_enabled_default = (
            description.key not in OFF_BY_DEFAULT
        )
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            entry_type=DeviceEntryType.SERVICE,
        )
