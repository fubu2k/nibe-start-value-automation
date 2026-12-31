"""Shows the dashboard in the sidebar without YAML and without copying.

Home Assistant has no public API for dashboards that ship with an integration.
This is the only module that touches Lovelace internals. If they change, only
the dashboard disappears and the control keeps running.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any, override

from homeassistant.components.frontend import (
    add_extra_js_url,
    async_panel_exists,
    async_register_built_in_panel,
    async_remove_panel,
    remove_extra_js_url,
)
from homeassistant.components.http import StaticPathConfig
from homeassistant.components.lovelace.const import (
    DOMAIN as LOVELACE_DOMAIN,
    LOVELACE_DATA,
    MODE_YAML,
)
from homeassistant.components.lovelace.dashboard import LovelaceConfig
from homeassistant.const import EVENT_THEMES_UPDATED
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.json import json_bytes, json_fragment
from homeassistant.loader import async_get_integration
from homeassistant.util.hass_dict import HassKey

from .const import (
    DASHBOARD_CARDS_URL,
    DASHBOARD_ICON,
    DASHBOARD_THEME,
    DASHBOARD_TITLE,
    DASHBOARD_URL_PATH,
    DOMAIN,
)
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


# What takes the card and the theme away again, kept while they are offered
_LOOK: HassKey[Callable[[], None]] = HassKey("nibe_gm_look")
# The address of the card is served until Home Assistant stops.
_SERVED: HassKey[bool] = HassKey("nibe_gm_cards_served")


async def async_register_cards(hass: HomeAssistant) -> None:
    """Serve the own card, load it in the browser and offer the theme.

    Once per start. A reload of the integration changes nothing here, so the
    pages do not lose their look for a moment.
    """
    if _LOOK in hass.data:
        return
    if not hass.data.get(_SERVED):
        path = Path(__file__).parent / "frontend" / "nibe-gm-cards.js"
        await hass.http.async_register_static_paths(
            [StaticPathConfig(DASHBOARD_CARDS_URL, str(path), False)]
        )
        hass.data[_SERVED] = True
    # The version in the address makes browsers load a new card after an update.
    version = (await async_get_integration(hass, DOMAIN)).version
    url = f"{DASHBOARD_CARDS_URL}?v={version}"
    add_extra_js_url(hass, url)
    remove_theme = _async_add_theme(hass)

    @callback
    def remove() -> None:
        """Stop loading the card and take the theme away."""
        remove_extra_js_url(hass, url)
        remove_theme()

    hass.data[_LOOK] = remove


@callback
def async_remove_cards(hass: HomeAssistant) -> None:
    """Take card and theme away after the integration was removed or disabled."""
    if (remove := hass.data.pop(_LOOK, None)) is not None:
        remove()


# Where the frontend keeps its themes. Home Assistant has no public way to add one
# from an integration. If this key ever changes, the dashboard only loses its look.
_THEMES_KEY = "frontend_themes"

# The look of the dashboard: round cards without a frame on a soft gradient.
# It only applies to the pages of this dashboard, which name it as their theme.
_SHADOW = "0 1px 2px rgba(0, 0, 0, 0.04), 0 10px 28px -14px rgba(20, 40, 80, 0.25)"
THEME: dict[str, object] = {
    "ha-card-border-radius": "20px",
    "ha-card-border-width": "0px",
    "ha-card-box-shadow": _SHADOW,
    "ha-section-border-radius": "26px",
    "modes": {
        "light": {
            "lovelace-background": (
                "linear-gradient(160deg, #eaf2fb 0%, #f4f1fa 45%, #fbf3ec 100%)"
            ),
            "ha-section-background-color": "rgba(255, 255, 255, 0.55)",
        },
        "dark": {
            "lovelace-background": (
                "linear-gradient(160deg, #101822 0%, #171a2b 45%, #221b1b 100%)"
            ),
            "ha-section-background-color": "rgba(255, 255, 255, 0.05)",
            "ha-card-box-shadow": "0 10px 28px -14px rgba(0, 0, 0, 0.7)",
        },
    },
}


@callback
def _async_add_theme(hass: HomeAssistant) -> Callable[[], None]:
    """Offer the theme of the dashboard, also after the themes were reloaded.

    Returns what takes it away again.
    """

    @callback
    def add(_event: object = None) -> None:
        themes = hass.data.get(_THEMES_KEY)
        if not isinstance(themes, dict) or DASHBOARD_THEME in themes:
            return
        themes[DASHBOARD_THEME] = THEME
        hass.bus.async_fire(EVENT_THEMES_UPDATED)

    add()
    stop = hass.bus.async_listen(EVENT_THEMES_UPDATED, add)

    @callback
    def remove() -> None:
        stop()
        themes = hass.data.get(_THEMES_KEY)
        if isinstance(themes, dict) and themes.pop(DASHBOARD_THEME, None) is not None:
            hass.bus.async_fire(EVENT_THEMES_UPDATED)

    return remove
