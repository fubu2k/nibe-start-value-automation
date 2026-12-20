"""Button that triggers a check right away."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN
from .coordinator import NibeGmConfigEntry
from .entity import NibeGmEntity

PARALLEL_UPDATES = 0

CHECK_NOW = ButtonEntityDescription(key="check_now", translation_key="check_now")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NibeGmConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the button."""
    async_add_entities([NibeGmButton(entry.runtime_data, CHECK_NOW)])


class NibeGmButton(NibeGmEntity, ButtonEntity):
    """Checks right away, including every safety check."""

    async def async_press(self) -> None:
        """Start a check."""
        if not self.coordinator.async_start_check():
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="check_running"
            )
