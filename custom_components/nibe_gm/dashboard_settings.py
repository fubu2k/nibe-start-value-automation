"""The page Settings of the dashboard, with everything that can be changed."""

from __future__ import annotations

from datetime import timedelta

from homeassistant.const import Platform

from .const import (
    CONF_COMPARE_VALUE,
    CONF_HYSTERESIS,
    CONF_LOCK_HOURS,
    CONF_REFERENCE_ROOM_TARGET,
    CONF_ROOM_TARGET,
    CONF_STAGE_COLD,
    CONF_STAGE_MILD,
    CONF_STAGE_WARM,
    CONF_T_HIGH,
    CONF_T_LOW,
)
from .dashboard_cards import (
    Card,
    _heading,
    _if_known,
    _named,
    _note,
    _row,
    _template,
    _tile,
    _topic,
    _view,
    _with_macro,
)
from .dashboard_cooling import _view_selection
from .dashboard_menus import _menus
from .dashboard_sources import DashboardSources
from .dashboard_texts import (
    CHANGES,
    COMPARE_NOTE,
    ROOMS_NOTE,
    SCHEDULE_NOTE,
    _zones_note,
)


def _automation(d: DashboardSources) -> Card | None:
    """Build the topic with the switch, the pause and what was written."""
    own, sensor, t = d.own, d.sensor, d.t
    return _topic(
        _heading(t("Automatik", "Automation"), "mdi:robot", "title"),
        _row(
            _tile(
                own(Platform.SWITCH, "automation"),
                t("Automatik (an / aus)", "Automation (on / off)"),
                icon="mdi:robot",
                color="green",
                features=[{"type": "toggle"}],
            ),
            _tile(
                own(Platform.SELECT, "pause"),
                t("Automatik pausieren", "Pause the automation"),
                features=[{"type": "select-options"}],
            ),
            _tile(
                own(Platform.BUTTON, "check_now"),
                t("Jetzt prüfen", "Check now"),
                features=[{"type": "button", "action_name": t("Prüfen", "Check")}],
            ),
            per_row=3,
        ),
        _named(
            _tile(
                sensor("status"), t("Status der Automatik", "Status of the automation")
            ),
            _tile(
                sensor("target"),
                t("Zielwert für den Startwert", "Target for the start value"),
            ),
            _tile(
                sensor("writes"),
                t("Schreibzugriffe insgesamt (EEPROM)", "Writes in total (EEPROM)"),
                icon="mdi:memory",
                color="deep-purple",
            ),
            _tile(
                sensor("writes_24h"),
                t("Schreibzugriffe in 24 h (EEPROM)", "Writes in 24 h (EEPROM)"),
                icon="mdi:memory",
                color="deep-purple",
            ),
        ),
        # Without a pause there is no date, only "unknown".
        [
            _if_known(
                _tile(
                    sensor("paused_until"),
                    t("Automatik pausiert bis", "Automation paused until"),
                    "full",
                )
            )
        ],
        _note(
            t(
                "**Automatik pausieren:** Solange ändert die Integration nichts an der "
                "Wärmepumpe, zum Beispiel während der Heizungsbauer da ist. Die "
                "Wärmepumpe heizt ganz normal weiter. Nach der gewählten Zeit geht es "
                "von selbst weiter.",
                "**Pause the automation:** during this time the integration changes "
                "nothing on the heat pump, for example while a technician is there. "
                "The heat pump keeps heating as usual. After the selected time it "
                "carries on by itself.",
            )
        ),
    )


def _zones(d: DashboardSources) -> Card | None:
    """Build the topic with the start values and their limits."""
    own, slider, t = d.own, d.slider, d.t
    settings = d.coordinator.settings
    add_heat_diff = d.coordinator.add_heat_diff
    return _topic(
        # Ordered from warm to cold, like on a thermometer.
        _heading(
            t("Temperaturzonen", "Temperature zones"), "mdi:tune-vertical", "title"
        ),
        _row(
            slider(
                CONF_STAGE_WARM,
                t("Startwert mild", "Start value mild"),
                "mdi:sun-thermometer",
                "orange",
            ),
            slider(
                CONF_T_HIGH,
                t("Grenze mild / Übergang", "Threshold mild / transition"),
                "mdi:arrow-up",
                "grey",
            ),
            slider(
                CONF_STAGE_MILD,
                t("Startwert Übergang", "Start value transition"),
                "mdi:thermometer",
                "teal",
            ),
            slider(
                CONF_T_LOW,
                t("Grenze Übergang / kalt", "Threshold transition / cold"),
                "mdi:arrow-down",
                "grey",
            ),
            slider(
                CONF_STAGE_COLD,
                t("Startwert kalt", "Start value cold"),
                "mdi:snowflake",
                "blue",
            ),
            slider(
                CONF_HYSTERESIS,
                t("Puffer (±)", "Buffer (±)"),
                "mdi:arrow-expand-vertical",
                "grey",
            ),
            per_row=3,
        ),
        _note(t.template(_zones_note(own, settings, add_heat_diff))),
    )


def _comparison(d: DashboardSources) -> Card | None:
    """Build the topic that compares two start values."""
    own, sensor, slider, t = d.own, d.sensor, d.slider, d.t
    return _topic(
        _heading(
            t("Zwei Startwerte vergleichen", "Compare two start values"),
            "mdi:scale-balance",
            "title",
        ),
        _row(
            _tile(
                own(Platform.SELECT, "compare"),
                t("Vergleich", "Comparison"),
                color="indigo",
                features=[{"type": "select-options"}],
            ),
            slider(
                CONF_COMPARE_VALUE,
                t("Vergleichswert", "Second value"),
                "mdi:scale-balance",
                "indigo",
            ),
            per_row=3,
        ),
        [_template(sensor("zone_evaluation"), COMPARE_NOTE, t)],
    )


def _rooms(d: DashboardSources) -> Card | None:
    """Build the topic with the temperatures the user wants."""
    slider, t = d.slider, d.t
    room_targets = [
        slider(
            CONF_ROOM_TARGET, t("Im Haus", "In the house"), "mdi:home", "deep-orange"
        ),
        slider(
            CONF_REFERENCE_ROOM_TARGET,
            t("Im Referenzraum", "In the reference room"),
            "mdi:home-thermometer",
            "deep-purple",
        ),
    ]
    return (
        _topic(
            _heading(
                t("Referenztemperaturen", "Reference temperatures"),
                "mdi:home-thermometer-outline",
                "title",
            ),
            # Full width: two halves would leave a gap on a page with two columns.
            [card for item in room_targets if item for card in _row(item)],
            _note(t.template(ROOMS_NOTE)),
        )
        if any(room_targets)
        else None
    )


def _schedule(d: DashboardSources) -> Card | None:
    """Build the topic that says when something changes."""
    sensor, slider, t = d.sensor, d.slider, d.t
    settings = d.coordinator.settings
    return _topic(
        _heading(
            t("Wann wird geändert?", "When does it change?"),
            "mdi:clock-check-outline",
            "title",
        ),
        _named(
            _tile(sensor("next_check"), t("Nächste Änderung ab", "Next change from")),
            _tile(sensor("last_attempt"), t("Letzte Änderung", "Last change")),
        ),
        _row(
            slider(
                CONF_LOCK_HOURS,
                t("Sperrzeit nach Schreiben", "Lock after writing"),
                "mdi:lock-clock",
                "red",
            )
        ),
        _note(
            t.template(
                SCHEDULE_NOTE.format(settle=round(settings.settle / timedelta(hours=1)))
            )
        ),
    )


def _forecast(d: DashboardSources) -> Card | None:
    """Build the topic with the weather forecast."""
    own, sensor, t = d.own, d.sensor, d.t
    return _topic(
        _heading(
            t("Wetterprognose", "Weather forecast"), "mdi:weather-partly-snowy", "title"
        ),
        _row(
            _tile(
                own(Platform.SWITCH, "forecast"),
                t("Prognose nutzen", "Use forecast"),
                color="light-blue",
                tap_action={"action": "toggle"},
            ),
            _tile(
                sensor("forecast_mean"),
                t("Erwartet außen", "Expected outdoor"),
                color="light-blue",
            ),
            _tile(sensor("decision_basis"), t("Es entscheidet", "Decided by")),
            per_row=3,
        ),
    )


def _changes(d: DashboardSources) -> Card | None:
    """Build the topic with the change log."""
    sensor, t = d.sensor, d.t
    return _topic(
        _heading(t("Änderungsprotokoll", "Change log"), "mdi:history", "title"),
        [_with_macro(sensor("change_log"), CHANGES, t)],
        _note(
            t(
                "Hier steht jede Änderung am Startwert der Wärmepumpe und an den "
                "Reglern und Schaltern dieser Seite. Dazu kommen die anderen "
                "Einstellungen der Wärmepumpe, zum Beispiel die Lüftung, auch wenn du "
                "sie von außen änderst, z. B. <<in der App oder |>>am Display. Dafür "
                "muss die Entität in Home Assistant eingeschaltet sein.",
                "This lists every change of the start value of the heat pump and of "
                "the sliders and switches on this page. The other settings of the heat "
                "pump are listed too, for example the ventilation, also if you change "
                "them from outside, e.g. <<in the app or |>>on the display. Their "
                "entity has to be turned on in Home Assistant.",
            )
        ),
    )


def settings_view(d: DashboardSources) -> Card:
    """Build the page with everything that can be changed."""
    own, t, cooling_view = d.own, d.t, d.cooling_view
    return _view(
        t("Einstellungen", "Settings"),
        "einstellungen",
        _automation(d),
        _view_selection(
            # Without the sensor, the selection would change nothing.
            own(Platform.SELECT, "view") if cooling_view else None,
            t,
        ),
        _zones(d),
        _comparison(d),
        _schedule(d),
        _rooms(d),
        _forecast(d),
        _menus(t, cooling=d.coordinator.evaluates_cooling),
        _changes(d),
    )
