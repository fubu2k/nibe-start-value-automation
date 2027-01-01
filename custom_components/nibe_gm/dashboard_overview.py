"""The page Overview of the dashboard."""

from __future__ import annotations

from homeassistant.const import Platform

from .const import (
    CONF_ALARM,
    CONF_DEFROST,
    CONF_FREQUENCY,
    CONF_HOT_WATER_TOP,
    CONF_OUTDOOR,
    CONF_REFERENCE_ROOM,
    CONF_ROOM,
    CONF_SUPPLY,
)
from .dashboard_cards import (
    Card,
    _heading,
    _hero,
    _pairs,
    _section,
    _template,
    _tile,
    _view,
)
from .dashboard_cooling import _cooling_overview
from .dashboard_sources import DashboardSources
from .dashboard_texts import CORE_CHECKS, EXPLAINED

# A small line of the last 24 hours inside a tile
TREND = [{"type": "trend-graph", "hours_to_show": 24}]


def overview_view(d: DashboardSources) -> Card:
    """Build the page for everyone."""
    own, source, sensor, t = d.own, d.source, d.sensor, d.t
    summary = sensor("summary")
    hero = _hero(
        summary,
        t,
        frequency=source(CONF_FREQUENCY),
        defrost=source(CONF_DEFROST),
        chips=(
            (source(CONF_OUTDOOR), t("Draußen", "Outdoors"), "mdi:thermometer"),
            (source(CONF_ROOM), t("Im Haus", "Indoors"), "mdi:home-thermometer"),
            (source(CONF_FREQUENCY), t("Verdichter", "Compressor"), "mdi:sine-wave"),
            (source(CONF_SUPPLY), t("Vorlauf", "Supply"), "mdi:waves-arrow-right"),
        ),
    )
    overview = [
        hero,
        _section(
            [
                _heading(t("Auf einen Blick", "At a glance"), "mdi:heat-pump", "title"),
                _tile(
                    own(Platform.SWITCH, "automation"),
                    t("Automatik", "Automation"),
                    12,
                    icon="mdi:robot",
                    color="green",
                    features=[{"type": "toggle"}],
                ),
                _tile(
                    own(Platform.SELECT, "pause"),
                    t("Automatik pausieren", "Pause the automation"),
                    12,
                    features=[{"type": "select-options"}],
                ),
                *_pairs(
                    _tile(
                        source(CONF_ROOM),
                        t("Im Haus", "Indoors"),
                        color="deep-orange",
                        features=TREND,
                    ),
                    _tile(
                        source(CONF_REFERENCE_ROOM),
                        t("Referenzraum", "Reference room"),
                        color="deep-purple",
                        features=TREND,
                    ),
                    _tile(
                        source(CONF_OUTDOOR),
                        t("Draußen", "Outdoors"),
                        color="teal",
                        features=TREND,
                    ),
                    _tile(
                        source(CONF_HOT_WATER_TOP),
                        t("Warmwasser", "Hot water"),
                        color="red",
                        features=TREND,
                    ),
                    _tile(
                        sensor("energy_today"),
                        t("Strom heute", "Electricity today"),
                        color="amber",
                    ),
                    _tile(
                        sensor("cold_today"),
                        t("Kaltstarts heute", "Cold starts today"),
                        color="blue",
                    ),
                    _tile(
                        sensor("defrosts_today"),
                        t("Abgetaut heute", "Defrosts today"),
                        color="light-blue",
                    ),
                    _tile(source(CONF_ALARM), t("Alarm", "Alarm"), color="red"),
                ),
                *_cooling_overview(sensor, d.cooling_view, t),
            ]
        ),
        _section(
            [
                _heading(
                    t("Wie gut läuft sie?", "How well does it run?"),
                    "mdi:clipboard-check-outline",
                    "title",
                ),
                _template(summary, CORE_CHECKS, t),
            ]
        ),
        _section(
            [
                _heading(
                    t("Kurz erklärt", "In short"), "mdi:help-circle-outline", "title"
                ),
                # A card with a frame: a block of notes alone would be left out.
                {
                    "type": "markdown",
                    "content": t.template(EXPLAINED),
                    "grid_options": {"columns": "full"},
                },
            ]
        ),
    ]
    return _view(t("Übersicht", "Overview"), "uebersicht", *overview)
