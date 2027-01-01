"""Switches for the automation and the weather forecast."""

from __future__ import annotations

from typing import Any, override

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import NibeGmConfigEntry
from .entity import NibeGmEntity

PARALLEL_UPDATES = 0

AUTOMATION = SwitchEntityDescription(key="automation", translation_key="automation")
FORECAST = SwitchEntityDescription(key="forecast", translation_key="forecast")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NibeGmConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the switches."""
    coordinator = entry.runtime_data
    async_add_entities([NibeGmSwitch(coordinator, AUTOMATION)])
    if coordinator.weather is not None:
        async_add_entities([NibeGmForecastSwitch(coordinator, FORECAST)])


class NibeGmSwitch(NibeGmEntity, SwitchEntity):
    """Turns the automation on and off."""

    @property
    @override
    def is_on(self) -> bool:
        """Return whether the automation is active.

        Not from the calculated data: that can be a second old, and "toggle" would
        then do the opposite.
        """
        return self.coordinator.enabled

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the automation on."""
        await self.coordinator.async_set_enabled(
            True, context=self._context, entity_id=self.entity_id
        )
        self.async_write_ha_state()

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the automation off."""
        await self.coordinator.async_set_enabled(
            False, context=self._context, entity_id=self.entity_id
        )
        self.async_write_ha_state()


class NibeGmForecastSwitch(NibeGmEntity, SwitchEntity):
    """Lets the weather forecast take part in the decision."""

    @property
    @override
    def is_on(self) -> bool:
        """Return whether the forecast is used."""
        return self.coordinator.uses_forecast

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        """Use the forecast."""
        await self.coordinator.async_set_use_forecast(
            True, context=self._context, entity_id=self.entity_id
        )
        self.async_write_ha_state()

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        """Decide by the measured mean only."""
        await self.coordinator.async_set_use_forecast(
            False, context=self._context, entity_id=self.entity_id
        )
        self.async_write_ha_state()
