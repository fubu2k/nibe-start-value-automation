"""Switch that turns the automation on and off."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import NibeGmConfigEntry
from .entity import NibeGmEntity

PARALLEL_UPDATES = 0

AUTOMATION = SwitchEntityDescription(key="automation", translation_key="automation")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NibeGmConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the switch."""
    async_add_entities([NibeGmSwitch(entry.runtime_data, AUTOMATION)])


class NibeGmSwitch(NibeGmEntity, SwitchEntity):
    """Turns the automation on and off."""

    @property
    def is_on(self) -> bool:
        """Return whether the automation is active."""
        return self.coordinator.data.enabled

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the automation on."""
        await self.coordinator.async_set_enabled(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the automation off."""
        await self.coordinator.async_set_enabled(False)
