"""Diagnostics for support requests."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .const import CONF_NOTIFY_ACTIONS, CONF_START_VALUE, CONF_WEATHER
from .coordinator import NibeGmConfigEntry
from .coordinator_cooling import async_cooling_permitted, async_heat_pump_device

# The actions may contain device names, phone numbers or tokens. Weather entities
# are often named after the place they are for.
TO_REDACT = {CONF_NOTIFY_ACTIONS, CONF_WEATHER}
# They contain the names of automations.
DATA_TO_REDACT = {"history", "by"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: NibeGmConfigEntry
) -> dict[str, Any]:
    """Return settings, calculated values and raw source states."""
    coordinator = entry.runtime_data
    return {
        "entities": dict(coordinator.entities),
        "cooling_sources": dict(coordinator.cooling_sources),
        "dew_sources": dict(coordinator.dew_sources),
        # myUplink parameter 48241. It is unclear whether it shows the one-time
        # release by the installer or the current state, so it is only shown here.
        "cooling_permitted": async_cooling_permitted(
            hass, async_heat_pump_device(hass, entry.data[CONF_START_VALUE])
        ),
        "options": async_redact_data(dict(entry.options), TO_REDACT),
        "data": async_redact_data(asdict(coordinator.data), DATA_TO_REDACT),
        "sources": {
            key: state.state if (state := hass.states.get(entity_id)) else None
            for key, entity_id in coordinator.entities.items()
        },
    }
