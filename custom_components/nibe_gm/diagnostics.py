"""Diagnostics for support requests."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .const import CONF_NOTIFY_ACTIONS, CONF_WEATHER
from .coordinator import NibeGmConfigEntry

# The actions may contain device names, phone numbers or tokens. Weather entities
# are often named after the place they are for.
TO_REDACT = {CONF_NOTIFY_ACTIONS, CONF_WEATHER}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: NibeGmConfigEntry
) -> dict[str, Any]:
    """Return settings, calculated values and raw source states."""
    coordinator = entry.runtime_data
    return {
        "entities": dict(coordinator.entities),
        "cooling_sources": dict(coordinator.cooling_sources),
        "options": async_redact_data(dict(entry.options), TO_REDACT),
        "data": asdict(coordinator.data),
        "sources": {
            key: state.state if (state := hass.states.get(entity_id)) else None
            for key, entity_id in coordinator.entities.items()
        },
    }
