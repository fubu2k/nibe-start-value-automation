"""Buttons for a check right away and for resetting the evaluation."""

from __future__ import annotations

from typing import override

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN
from .coordinator import NibeGmConfigEntry
from .entity import NibeGmEntity

PARALLEL_UPDATES = 0

CHECK_NOW = ButtonEntityDescription(key="check_now", translation_key="check_now")
RESET_ZONES = ButtonEntityDescription(
    key="reset_zones",
    translation_key="reset_zones",
    entity_category=EntityCategory.CONFIG,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NibeGmConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the buttons."""
    coordinator = entry.runtime_data
    async_add_entities([NibeGmButton(coordinator, CHECK_NOW)])
    if coordinator.evaluates_zones:
        async_add_entities([NibeGmResetButton(coordinator, RESET_ZONES)])


class NibeGmButton(NibeGmEntity, ButtonEntity):
    """Checks right away, including every safety check."""

    @override
    async def async_press(self) -> None:
        """Start a check."""
        if not self.coordinator.async_start_check():
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="check_running"
            )


class NibeGmResetButton(NibeGmEntity, ButtonEntity):
    """Starts the evaluation per start value from scratch."""

    @override
    async def async_press(self) -> None:
        """Reset the evaluation."""
        await self.coordinator.async_reset_zones()
