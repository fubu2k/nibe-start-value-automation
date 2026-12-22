"""Shows the dashboard in the sidebar without YAML and without copying.

Home Assistant has no public API for dashboards that ship with an integration.
This is the only module that touches Lovelace internals. If they change, only
the dashboard disappears and the control keeps running.
"""

from __future__ import annotations

from typing import Any, override

from homeassistant.components.frontend import (
    async_panel_exists,
    async_register_built_in_panel,
    async_remove_panel,
)
from homeassistant.components.lovelace.const import (
    DOMAIN as LOVELACE_DOMAIN,
    LOVELACE_DATA,
    MODE_YAML,
)
from homeassistant.components.lovelace.dashboard import LovelaceConfig
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.json import json_bytes, json_fragment

from .const import DASHBOARD_ICON, DASHBOARD_TITLE, DASHBOARD_URL_PATH
from .coordinator import NibeGmConfigEntry
from .dashboard_config import async_build_dashboard


class NibeGmDashboard(LovelaceConfig):
    """Read-only dashboard that is rebuilt on every request."""

    def __init__(self, hass: HomeAssistant, entry: NibeGmConfigEntry) -> None:
        """Initialize the dashboard."""
        super().__init__(
            hass,
            DASHBOARD_URL_PATH,
            {
                "title": entry.runtime_data.texts(*DASHBOARD_TITLE),
                "icon": DASHBOARD_ICON,
            },
        )
        self._entry = entry

    @property
    @override
    def mode(self) -> str:
        """Return YAML mode: the user interface then offers no editing."""
        return MODE_YAML

    @override
    async def async_get_info(self) -> dict[str, Any]:
        """Return information about the dashboard."""
        config = await self.async_load(False)
        return {"mode": self.mode, "views": len(config["views"])}

    @override
    async def async_load(self, force: bool) -> dict[str, Any]:
        """Return the configuration with the current entity IDs."""
        return async_build_dashboard(self.hass, self._entry)

    @override
    async def async_json(self, force: bool) -> json_fragment:
        """Return the configuration as JSON."""
        return json_fragment(json_bytes(await self.async_load(force)))


@callback
def async_register_dashboard(hass: HomeAssistant, entry: NibeGmConfigEntry) -> None:
    """Add the dashboard to the sidebar and remove it on unload."""
    dashboards = hass.data[LOVELACE_DATA].dashboards
    if DASHBOARD_URL_PATH in dashboards or async_panel_exists(hass, DASHBOARD_URL_PATH):
        raise ValueError(f"URL path {DASHBOARD_URL_PATH} is already in use")

    async_register_built_in_panel(
        hass,
        LOVELACE_DOMAIN,
        sidebar_title=entry.runtime_data.texts(*DASHBOARD_TITLE),
        sidebar_icon=DASHBOARD_ICON,
        frontend_url_path=DASHBOARD_URL_PATH,
        config={"mode": MODE_YAML},
    )
    dashboards[DASHBOARD_URL_PATH] = NibeGmDashboard(hass, entry)

    @callback
    def remove() -> None:
        """Remove the dashboard."""
        dashboards.pop(DASHBOARD_URL_PATH, None)
        async_remove_panel(hass, DASHBOARD_URL_PATH, warn_if_unknown=False)

    entry.async_on_unload(remove)
