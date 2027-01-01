"""Builds the dashboard from the configured and the own entities."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback

from .coordinator import NibeGmConfigEntry
from .dashboard_cards import HISTORY_COLUMNS, Card, _view
from .dashboard_cooling import _cooling_schedule
from .dashboard_details import details_view
from .dashboard_history import _history_view, _HistorySources
from .dashboard_overview import overview_view
from .dashboard_settings import settings_view
from .dashboard_sources import DashboardSources


def _history(d: DashboardSources) -> Card:
    """Build the page History. Its charts are in `dashboard_history.py`."""
    history_view = _history_view(
        _HistorySources(
            source=d.source,
            sensor=d.sensor,
            averaged=d.averaged,
            cooling=d.coordinator.cooling_source,
        ),
        d.cooling_view,
        _cooling_schedule(
            d.sensor("cooling_schedule"),
            night=d.coordinator.settings.cooling_at_night,
            surplus=(
                None
                if d.coordinator.pv_surplus is None
                else d.coordinator.pv_surplus_usable
            ),
            t=d.t,
        ),
        d.t,
        span=d.own(Platform.SELECT, "history_span"),
        detail=d.own(Platform.SELECT, "history_detail"),
    )
    return _view(
        d.t("Verlauf", "History"), "verlauf", *history_view, columns=HISTORY_COLUMNS
    )


@callback
def async_build_dashboard(hass: HomeAssistant, entry: NibeGmConfigEntry) -> Card:
    """Return the complete dashboard configuration."""
    d = DashboardSources(hass, entry)
    return {"views": [overview_view(d), details_view(d), _history(d), settings_view(d)]}
