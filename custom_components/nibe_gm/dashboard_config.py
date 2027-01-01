"""Builds the dashboard from the configured and the own entities."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta

from homeassistant.const import ATTR_RESTORED, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

from .binary_sensor import COOLING_SENSORS as COOLING_BINARY
from .const import (
    CONF_ADD_HEAT,
    CONF_ALARM,
    CONF_ALARM_COUNT,
    CONF_BLOCK,
    CONF_COMPARE_VALUE,
    CONF_CONNECTIVITY,
    CONF_DEFROST,
    CONF_DEGREE_MINUTES,
    CONF_ENERGY,
    CONF_FLOW,
    CONF_FREQUENCY,
    CONF_FREQUENCY_REQUESTED,
    CONF_HEAT_OUTPUT,
    CONF_HOT_WATER_CHARGING,
    CONF_HOT_WATER_TOP,
    CONF_HYSTERESIS,
    CONF_LEGIONELLA,
    CONF_LOCK_HOURS,
    CONF_NIBE_AVG,
    CONF_NUMBER_OF_STARTS,
    CONF_OUTDOOR,
    CONF_PUMP_SPEED,
    CONF_REFERENCE_ROOM,
    CONF_REFERENCE_ROOM_TARGET,
    CONF_RETURN,
    CONF_ROOM,
    CONF_ROOM_TARGET,
    CONF_STAGE_COLD,
    CONF_STAGE_MILD,
    CONF_STAGE_WARM,
    CONF_START_VALUE,
    CONF_SUPPLY,
    CONF_SUPPLY_CALC,
    CONF_T_HIGH,
    CONF_T_LOW,
    DOMAIN,
)
from .coordinator import NibeGmConfigEntry
from .coordinator_data import sensor_code
from .dashboard_cards import (
    HISTORY_COLUMNS,
    Card,
    _has_mean,
    _heading,
    _hero,
    _if_known,
    _known_or,
    _minutes,
    _named,
    _note,
    _pairs,
    _row,
    _section,
    _sentences,
    _template,
    _tile,
    _topic,
    _view,
    _with_macro,
)
from .dashboard_cooling import (
    _cooling_details,
    _cooling_overview,
    _cooling_schedule,
    _view_selection,
)
from .dashboard_history import _history_view, _HistorySources
from .dashboard_menus import _menus
from .dashboard_texts import (
    CHANGES,
    CHECKS,
    COMPARE_NOTE,
    COP_BANDS,
    CORE_CHECKS,
    DEFROST_BANDS,
    EXPLAINED,
    METER_MONTHS_TABLE,
    MONTHS,
    MONTHS_WITHOUT_COP,
    ROOMS_NOTE,
    SCHEDULE_NOTE,
    SOURCES,
    _heating_bands,
    _zone_tables,
    _zones_note,
)
from .ratings import room_name
from .sensor import COOLING_SENSORS
from .texts import Texts

# A small line of the last 24 hours inside a tile
TREND = [{"type": "trend-graph", "hours_to_show": 24}]

# The source that each figure for cooling needs, by the key of its entity
COOLING_SOURCE_OF = {
    **{item.key: item.cooling_source for item in COOLING_BINARY},
    **{item.key: item.cooling_source for item in COOLING_SENSORS},
}


def _safety(
    source: Callable[[str], str | None], sensor: Callable[[str], str | None], t: Texts
) -> Card | None:
    """Build the topic with everything that stops the automation."""
    return _topic(
        _heading(t("Sicherheit", "Safety"), "mdi:shield-check-outline", "title"),
        _named(
            _tile(
                source(CONF_ALARM),
                t("Alarm der Wärmepumpe", "Alarm of the heat pump"),
                color="red",
            ),
            _tile(
                source(CONF_ALARM_COUNT),
                t("Alarmnummer", "Alarm number"),
                color="red",
            ),
            _tile(
                source(CONF_BLOCK),
                t("Sperre durch den Netzbetreiber", "Blocked by the grid operator"),
                color="grey",
            ),
            _tile(
                source(CONF_CONNECTIVITY),
                t("Verbindung zur Wärmepumpe", "Connection to the heat pump"),
                color="green",
            ),
            _tile(
                sensor("data_age"),
                t("Alter der Messwerte", "Age of the readings"),
                color="grey",
            ),
            _tile(
                sensor("errors"), t("Schreibfehler in Folge", "Write errors in a row")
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
        _note(
            t(
                "Die Automatik schreibt nichts, solange ein Alarm aktiv ist, die "
                "Messwerte älter als 30 Minuten sind oder seit 3 Stunden still "
                "stehen, oder der Netzbetreiber sperrt.",
                "The automation writes nothing while an alarm is active, "
                "while the readings are older than 30 minutes or have not "
                "changed for 3 hours, or while the grid operator blocks the "
                "heat pump.",
            )
        ),
    )


@callback
def async_build_dashboard(hass: HomeAssistant, entry: NibeGmConfigEntry) -> Card:
    """Return the complete dashboard configuration."""
    registry = er.async_get(hass)
    source = entry.runtime_data.entities.get

    def own(platform: Platform, key: str) -> str | None:
        """Return the current entity ID of an own entity."""
        entity_id = registry.async_get_entity_id(
            platform, DOMAIN, f"{entry.entry_id}_{key}"
        )
        if entity_id is None:
            return None
        registry_entry = registry.async_get(entity_id)
        if registry_entry is None or registry_entry.disabled:
            return None
        # For cooling: the figure lost its source, which was turned off or is gone
        if not entry.runtime_data.cooling_figure_usable(COOLING_SOURCE_OF.get(key)):
            return None
        # Left over in the registry from a source that is no longer selected
        state = hass.states.get(entity_id)
        if state is not None and state.attributes.get(ATTR_RESTORED):
            return None
        return entity_id

    def sensor(key: str) -> str | None:
        """Return the entity ID of an own sensor."""
        return own(Platform.SENSOR, key)

    def averaged(key: str) -> str | None:
        """Return a source entity if it has long-term averages."""
        entity_id = source(key)
        if entity_id is None or not _has_mean(hass, registry, entity_id):
            return None
        return entity_id

    def slider(key: str, name: str, icon: str, color: str) -> Card | None:
        """Build a tile with a slider."""
        return _tile(
            own(Platform.NUMBER, key),
            name,
            12,
            icon=icon,
            color=color,
            features=[{"type": "numeric-input", "style": "slider"}],
        )

    button = own(Platform.BUTTON, "check_now")
    # Only there while cooling is evaluated
    cooling_view = own(Platform.BINARY_SENSOR, "cooling_view")
    settings = entry.runtime_data.settings
    add_heat_diff = entry.runtime_data.add_heat_diff
    t = entry.runtime_data.texts

    automation = _topic(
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
                button,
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
                ),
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
    zones = _topic(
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
    comparison = _topic(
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
    rooms = (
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
    schedule = _topic(
        _heading(
            t("Wann wird geändert?", "When does it change?"),
            "mdi:clock-check-outline",
            "title",
        ),
        _named(
            _tile(
                sensor("next_check"),
                t("Nächste Änderung ab", "Next change from"),
            ),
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
    forecast = _topic(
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
    changes = _topic(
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

    room = room_name(
        sensor_code(hass, source(CONF_ROOM)),
        t,
    )
    degree_minutes = _topic(
        _heading(
            t("Gradminuten und Heizstab", "Degree minutes and additional heat"),
            "mdi:sigma",
            "title",
        ),
        _named(
            _tile(
                source(CONF_DEGREE_MINUTES),
                t("Gradminuten jetzt", "Degree minutes now"),
                icon="mdi:timer-sand",
                color="blue",
            ),
            _tile(
                source(CONF_START_VALUE),
                t("Startwert des Verdichters", "Start value of the compressor"),
                icon="mdi:target",
                color="red",
            ),
            _tile(
                sensor("add_heat_margin"),
                t("Abstand zum Heizstab jetzt", "Margin to additional heat now"),
                color="green",
            ),
            _tile(
                sensor("add_heat_margin_min"),
                t(
                    "Knappster Abstand zum Heizstab heute",
                    "Smallest margin to add. heat today",
                ),
                color="green",
            ),
            _tile(
                sensor("add_heat_threshold"),
                t("Heizstab springt an ab", "Additional heat starts at"),
                color="red",
            ),
            _tile(
                source(CONF_ADD_HEAT),
                t("Leistung des Heizstabs jetzt", "Power of the add. heat now"),
                color="red",
            ),
            _tile(
                sensor("add_heat_today"),
                t("Laufzeit des Heizstabs heute", "Runtime of the add. heat today"),
                color="red",
            ),
            _tile(
                sensor("add_heat_energy_today"),
                t("Strom für den Heizstab heute", "Electricity for add. heat today"),
                color="red",
            ),
        ),
        _note(
            t(
                "Die Wärmepumpe rechnet aus, wie warm das Heizwasser sein soll. "
                "Ist es kälter, zählt sie jede Minute Minuspunkte, die "
                "Gradminuten. Ist es wärmer, geht es wieder Richtung null. Beim "
                "Startwert springt der Verdichter an. Je tiefer der Startwert, "
                "desto seltener und länger läuft er.",
                "The heat pump works out how warm the heating water should be. "
                "If the water is colder, it counts minus points every minute, "
                "the degree minutes. If it is warmer, the count goes back "
                "toward zero. At the start value, the compressor starts. The "
                "lower the start value, the less often it starts and the "
                "longer it runs.",
            )
        ),
        _note(
            t(
                "Der Heizstab ist eine elektrische Zusatzheizung. Er springt an, wenn "
                f"die Gradminuten {add_heat_diff:.0f} GM unter dem Startwert liegen "
                f"({t.menu('degree_minutes')}). Unser Ziel sind mindestens 300 GM "
                "Abstand. Ist er kleiner, kam die Wärmepumpe mit dem Heizen kaum "
                "nach. An sehr kalten Tagen kann das vorkommen. Passiert es öfter, "
                "prüfe Schmutzfilter und Heizkurve oder frag deinen Heizungsbauer.",
                "The additional heat is an electric immersion heater. It starts when "
                f"the degree minutes are {add_heat_diff:.0f} DM below the start value "
                f"({t.menu('degree_minutes')}). Our own target is a margin of at least "
                "300 DM. If it is smaller, the heat pump could hardly keep up with "
                "the heating. This can happen on very cold days. If it happens more "
                "often, check the dirt filter and the heating curve or ask your "
                "heating installer.",
            )
        ),
    )
    runs = _topic(
        _heading(
            t("Laufzeit und Kaltstarts", "Runtime and cold starts"),
            "mdi:timer-outline",
            "title",
        ),
        _named(
            _tile(
                # Without its second source, the tile would stay unknown.
                sensor("runtime_per_start") if source(CONF_NUMBER_OF_STARTS) else None,
                t(
                    "Laufzeit je Kaltstart (Ø 14 Tage)",
                    "Runtime per cold start (Ø 14 days)",
                ),
                color="green",
            ),
            _tile(
                # Runs are only sorted if the heat pump counts its starts.
                sensor("runtime_heating") if source(CONF_NUMBER_OF_STARTS) else None,
                t(
                    "Laufzeit beim Heizen (Ø 14 Tage)",
                    "Runtime while heating (Ø 14 days)",
                ),
                color="green",
            ),
            _tile(
                sensor("runtime_hot_water") if source(CONF_NUMBER_OF_STARTS) else None,
                t(
                    "Laufzeit für Warmwasser (Ø 14 Tage)",
                    "Runtime for hot water (Ø 14 days)",
                ),
                color="green",
            ),
            _known_or(
                _tile(
                    # Without its second source, the tile would stay unknown.
                    sensor("runtime_per_start_today")
                    if source(CONF_NUMBER_OF_STARTS)
                    else None,
                    t("Laufzeit je Kaltstart heute", "Runtime per cold start today"),
                    color="green",
                ),
                # Before the first run of the day there is no runtime, only "0 starts".
                _tile(
                    sensor("cold_today"),
                    t("Laufzeit je Kaltstart heute", "Runtime per cold start today"),
                    color="green",
                ),
            ),
            _tile(
                sensor("runtime_today"),
                t("Laufzeit heute insgesamt", "Total runtime today"),
                color="green",
            ),
            _tile(
                sensor("cold_today"),
                t("Kaltstarts heute", "Cold starts today"),
                color="blue",
            ),
            _tile(
                sensor("cold_week"),
                t("Kaltstarts diese Woche", "Cold starts this week"),
                color="blue",
            ),
            _tile(
                sensor("cold_per_day"),
                t("Kaltstarts pro Tag (Ø 14 Tage)", "Cold starts per day (Ø 14 days)"),
                color="blue",
            ),
            _tile(
                sensor("cold_per_year"),
                t("Kaltstarts pro Jahr (geschätzt)", "Cold starts per year (estimate)"),
                color="purple",
            ),
            _tile(
                sensor("starts_today"),
                t("Alle Verdichterstarts heute", "All compressor starts today"),
                color="orange",
            ),
            _tile(
                sensor("starts_per_day"),
                t(
                    "Alle Verdichterstarts pro Tag (Ø)",
                    "All compressor starts per day (Ø)",
                ),
                color="orange",
            ),
            _tile(
                source(CONF_NUMBER_OF_STARTS),
                t(
                    "Verdichterstarts seit Einbau",
                    "Compressor starts since installation",
                ),
                color="orange",
            ),
        ),
        _sentences(
            t(
                "Gemeint ist ein ganzer Lauf: vom Anspringen aus dem Stillstand "
                "bis zum Abschalten. Kurze Unterbrechungen durch Abtauen oder "
                "Umschalten zählen nicht als neuer Lauf. Ziel: mindestens "
                f"{_minutes(settings.runtime_min, t)}, besser "
                f"{_minutes(settings.runtime_good, t)}.",
                "This means a whole run: from starting at standstill to "
                "switching off. Short breaks for defrosting or switching "
                "do not count as a new run. Target: at least "
                f"{_minutes(settings.runtime_min, t)}, better "
                f"{_minutes(settings.runtime_good, t)}.",
            )
            if source(CONF_NUMBER_OF_STARTS)
            else None,
        ),
        _sentences(
            t(
                "Kaltstart: Der Verdichter stand still und springt neu an. Die "
                "Übersicht bewertet nur diese Starts. Ø heißt: Schnitt der letzten "
                "14 Tage.",
                "Cold start: the compressor was standing still and starts "
                "again. The overview only rates these starts. Ø means the average of "
                "the last 14 days.",
            )
            if source(CONF_NUMBER_OF_STARTS)
            else None,
            t(
                "„Beim Heizen“ sind Läufe, die mit Heizen beginnen. Nur sie "
                "hängen vom Startwert ab, deshalb zählt für das Ziel ihre Laufzeit. "
                "„Für Warmwasser“ sind Läufe, die mit Warmwasser beginnen.",
                "“While heating” are runs that begin with heating. "
                "Only they depend on the start value, so their runtime counts for the "
                "target. “For hot water” are runs that begin with hot water.",
            )
            if source(CONF_NUMBER_OF_STARTS) and sensor("runtime_heating")
            else None,
        ),
        _sentences(
            t(
                "Im Feldtest des Fraunhofer ISE kamen 9 von 10 Anlagen auf weniger "
                "als 5.500 Starts im Jahr, gemessen in Bestandshäusern. "
                "Das Institut zählt alle Starts von Luft/Wasser-Wärmepumpen, wir "
                "nur die Kaltstarts. Dein Wert ist aus den letzten 14 Tagen "
                "hochgerechnet. Im Winter ist er deshalb eher zu hoch.",
                "In the Fraunhofer ISE field test, 9 out of 10 systems had "
                "fewer than 5,500 starts a year, measured in existing houses. "
                "The institute counts all starts of air to water heat pumps, we "
                "only count the cold starts. Your value is projected from the "
                "last 14 days. In winter it is therefore rather too high.",
            )
            if sensor("cold_per_year")
            else None,
        ),
    )
    defrosts = _topic(
        _heading(
            t("Abtauungen und Warmstarts", "Defrosts and warm starts"),
            "mdi:snowflake-melt",
            "title",
        ),
        _named(
            _tile(
                sensor("defrosts_today"),
                t("Abtauungen heute", "Defrosts today"),
                color="light-blue",
            ),
            _tile(
                sensor("defrosts_week"),
                t("Abtauungen diese Woche", "Defrosts this week"),
                color="light-blue",
            ),
            _tile(
                sensor("defrosts_per_day"),
                t("Abtauungen pro Tag (Ø)", "Defrosts per day (Ø)"),
                color="light-blue",
            ),
            _tile(
                sensor("defrost_duration"),
                t("Dauer einer Abtauung (Ø, ca.)", "Length of a defrost (Ø, approx.)"),
                color="light-blue",
            ),
            _tile(
                sensor("defrost_longest"),
                t("Längste Abtauung (ca.)", "Longest defrost (approx.)"),
                color="light-blue",
            ),
            _tile(
                sensor("defrost_interval"),
                t("Zeit zwischen Abtauungen (Ø)", "Time between defrosts (Ø)"),
                color="light-blue",
            ),
            _tile(
                sensor("after_defrost_per_day"),
                t(
                    "Starts nach Abtauung pro Tag (Ø)",
                    "Starts after a defrost per day (Ø)",
                ),
                color="orange",
            ),
            _tile(
                sensor("after_defrost_today"),
                t("Starts nach Abtauung heute", "Starts after a defrost today"),
                color="orange",
            ),
            _tile(
                sensor("after_defrost_week"),
                t(
                    "Starts nach Abtauung diese Woche",
                    "Starts after a defrost this week",
                ),
                color="orange",
            ),
            _tile(
                sensor("switch_today"),
                t("Starts durch Umschalten heute", "Starts by switching today"),
                color="grey",
            ),
            _tile(
                sensor("switch_week"),
                t("Starts durch Umschalten, Woche", "Starts by switching this week"),
                color="grey",
            ),
        ),
        _note(
            t(
                "Das Außengerät ist immer etwas kälter als die Luft. Bei feuchtem "
                "Wetter kann sich deshalb auch bei 6 bis 10 Grad Reif bilden. Die "
                "Wärmepumpe taut ihn kurz ab. Das ist normal. Die angezeigte Dauer "
                "ist ungefähr, weil neue Messwerte oft nur alle 5 Minuten kommen.",
                "The outdoor unit is always a little colder than the air. In damp "
                "weather, frost can therefore form even at 6 to 10 degrees. The heat "
                "pump briefly melts it. This is normal. The length shown is rough, "
                "because new readings often come only every 5 minutes.",
            )
        ),
        _note(
            t(
                "Wie oft und wie lange die Wärmepumpe abtaut, hängt vom Modell und vom "
                "Wetter ab. Meist ist sie nach wenigen Minuten fertig.",
                "How often and how long the heat pump defrosts depends on the model "
                "and the weather. It is usually done after a few minutes.",
            )
        ),
        _sentences(
            t(
                "Warmstart: Der Verdichter war gerade erst warm, zum Beispiel "
                "direkt nach einer Abtauung oder beim Wechsel zwischen Warmwasser "
                "und Heizen. Die Wärmepumpe zählt das als Start, es ist aber kein "
                "neuer Lauf.",
                "Warm start: the compressor was still warm, for example "
                "right after a defrost or when switching between hot water "
                "and heating. The heat pump counts this as a start, but it "
                "is not a new run.",
            )
            if source(CONF_NUMBER_OF_STARTS)
            else None,
        ),
    )
    frequency_topic = _topic(
        _heading(t("Verdichter", "Compressor"), "mdi:sine-wave", "title"),
        _named(
            _tile(
                source(CONF_FREQUENCY),
                t("Verdichterfrequenz jetzt", "Compressor frequency now"),
                color="green",
            ),
            _tile(
                source(CONF_FREQUENCY_REQUESTED),
                t("Verdichterfrequenz gewünscht", "Compressor frequency requested"),
                color="amber",
            ),
            _tile(
                source(CONF_DEFROST),
                t("Taut gerade ab<< (1 = ja)|>>", "Defrosting now<< (1 = yes)|>>"),
            ),
            _tile(
                sensor("frequency_mean"),
                t("Frequenz im Betrieb (Ø 24 h)", "Frequency while running (Ø 24 h)"),
                color="green",
            ),
            _tile(
                sensor("frequency_max"),
                t("Höchste Frequenz (24 h)", "Highest frequency (24 h)"),
                color="red",
            ),
            _tile(
                sensor("share_low"),
                t(
                    "Anteil ruhiger Lauf heute (≤ 30 Hz)",
                    "Share of calm running today (≤ 30 Hz)",
                ),
                color="blue",
            ),
            _tile(
                sensor("share_peak"),
                t(
                    "Anteil schneller Lauf heute (> 50 Hz)",
                    "Share of fast running today (> 50 Hz)",
                ),
                color="red",
            ),
            _tile(
                sensor("very_high_heating_today"),
                t("Über 75 Hz beim Heizen heute", "Above 75 Hz while heating today"),
            ),
            _tile(
                sensor("very_high_hot_water_today"),
                t("Über 75 Hz für Warmwasser heute", "Above 75 Hz for hot water today"),
            ),
        ),
        _sentences(
            t(
                "Die Frequenz in Hertz (Hz) zeigt, wie schnell der Verdichter läuft.",
                "The frequency in hertz (Hz) shows how fast the compressor runs.",
            )
            if source(CONF_FREQUENCY)
            else None,
            t(
                "Ein hoher Anteil bis 30 Hz heißt: Der Verdichter läuft ruhig und "
                "sparsam. Bei Frost kann die Wärmepumpe ihre Mindestfrequenz "
                "anheben. Dann sinkt dieser Anteil von selbst, das ist kein Fehler.",
                "A high share up to 30 Hz means the compressor runs calmly "
                "and economically. In frost, the heat pump can raise its "
                "minimum frequency. This share then drops by itself, which is not "
                "a fault.",
            )
            if sensor("share_low")
            else None,
        ),
    )
    # Without their second source, the tiles would stay unknown.
    spread, flow = (
        sensor(key) if source(CONF_FREQUENCY) else None
        for key in ("spread_today", "flow_today")
    )
    circuit = _topic(
        _heading(t("Heizkreis", "Heating circuit"), "mdi:water-pump", "title"),
        _named(
            _tile(
                source(CONF_SUPPLY),
                t("Vorlauf jetzt (BT2)", "Supply now (BT2)"),
                color="red",
            ),
            _tile(
                source(CONF_SUPPLY_CALC),
                t("Vorlauf Soll", "Supply target"),
                color="orange",
            ),
            _tile(
                source(CONF_RETURN),
                t("Rücklauf jetzt (BT3)", "Return now (BT3)"),
                color="blue",
            ),
            _tile(
                spread,
                t(
                    "Spreizung beim Heizen heute (Ø)",
                    "Supply − return, heating today (Ø)",
                ),
                color="purple",
            ),
            _tile(
                source(CONF_FLOW),
                t("Durchfluss jetzt", "Water flow now"),
                icon="mdi:waves-arrow-right",
                color="cyan",
            ),
            _tile(
                flow,
                t(
                    "Durchfluss beim Heizen heute (Ø)",
                    "Water flow while heating today (Ø)",
                ),
                icon="mdi:waves-arrow-right",
                color="cyan",
            ),
            _tile(
                source(CONF_PUMP_SPEED),
                t(
                    "Drehzahl der Heizungspumpe (GP1)",
                    "Speed of the heating pump (GP1)",
                ),
                icon="mdi:pump",
                color="cyan",
            ),
        ),
        _sentences(
            t(
                "Die Spreizung ist der Unterschied zwischen dem warmen Wasser, das "
                "zur Heizung fließt, und dem kühleren Wasser, das zurückkommt. An "
                "kalten Tagen gibt die Wärmepumpe viel Wärme ab, dann sind 5 bis 7 "
                "Grad üblich. An milden Tagen und in gut gedämmten Häusern sind 3 "
                "bis 5 Grad normal. Mehr ist nicht automatisch besser: Dafür müsste "
                "das Heizwasser heißer sein, und das kostet Strom. Wichtig ist, dass "
                "genug Wasser fließt.",
                "Supply minus return is the difference between the warm water that "
                "flows to the heating and the cooler water that comes back. On cold "
                "days the heat pump delivers a lot of heat, then 5 to 7 degrees are "
                "usual. On mild days and in well-insulated houses, 3 to 5 degrees are "
                "normal. More is not automatically better: the heating water would "
                "have to be hotter, and that costs electricity. What matters is that "
                "enough water flows.",
            )
            if spread
            else None,
        ),
        _sentences(
            t(
                "Die Spreizung wird nur beim Heizen gemessen. Die ersten 15 Minuten "
                "nach einem Start, einer Abtauung oder nach Warmwasser zählen nicht "
                "mit. Viel Leistung heißt hier: "
                f"ab {settings.high_output_from:.0f} Hz, das ist unser eigener Wert.",
                "Supply minus return is only measured while heating. The first 15 "
                "minutes after a start, a defrost or hot water do not count. High "
                f"output means from {settings.high_output_from:.0f} Hz here, which is "
                "our own value.",
            )
            if spread
            else None,
            t(
                "Der Durchschnitt des Durchflusses zählt nur das Heizen. "
                f"Mindestens nötig: {t.number(settings.flow_min)} l/min.",
                "The average flow only counts heating. Minimum: "
                f"{t.number(settings.flow_min)} l/min.",
            )
            if flow
            else None,
            t(
                "Die Grenzwerte änderst du in den Einstellungen der Integration. "
                "Alle Verläufe stehen unter „Verlauf“.",
                "You change the limits in the settings of the integration. You find "
                "all charts under “History”.",
            )
            if spread or flow
            else None,
        ),
        _sentences(
            t(
                "Halte die Heizkreise offen, vor allem bei einer Fußbodenheizung. Beim "
                f"Abtauen braucht die Wärmepumpe {t.number(settings.defrost_flow_min)} "
                "l/min und genug warmes Wasser im Heizkreis.",
                "Keep the heating circuits open, above all with underfloor heating. To "
                f"defrost, the heat pump needs {t.number(settings.defrost_flow_min)} "
                "l/min and enough warm water in the heating circuit.",
            )
            if source(CONF_FLOW)
            else None,
        ),
    )
    temperatures = _topic(
        _heading(
            t(
                "Temperaturen, Heizkurve und Strom",
                "Temperatures, heating curve and electricity",
            ),
            "mdi:thermometer",
            "title",
        ),
        _named(
            _tile(
                source(CONF_OUTDOOR),
                t("Außentemperatur jetzt", "Outdoor temperature now"),
                color="teal",
            ),
            _tile(
                sensor("outdoor_mean"),
                t("Außentemperatur (Ø 6 Stunden)", "Outdoor temperature (Ø 6 hours)"),
                color="teal",
            ),
            _tile(
                source(CONF_NIBE_AVG),
                t(
                    "Außentemperatur (Ø der Wärmepumpe)",
                    "Outdoor temp. (Ø of the heat pump)",
                ),
                color="teal",
            ),
            _tile(source(CONF_ROOM), room + t(" jetzt", " now"), color="deep-orange"),
            _tile(
                sensor("room_7d"),
                room + t(" Ø 7 Tage", " Ø 7 days"),
                color="deep-orange",
            ),
            _tile(
                source(CONF_REFERENCE_ROOM),
                t("Referenzraum jetzt", "Reference room now"),
                color="deep-purple",
            ),
            _tile(
                sensor("heating_curve"),
                t("Empfehlung zur Heizkurve", "Advice for the heating curve"),
                color="deep-orange",
            ),
            _tile(
                sensor("energy_today"),
                t("Strom heute", "Electricity today"),
                color="amber",
            ),
            _tile(
                # Without its second source, the tile would stay unknown.
                sensor("cop_today") if source(CONF_ENERGY) else None,
                t(
                    "Arbeitszahl heute (Schätzung)",
                    "Performance factor today (estimate)",
                ),
                color="green",
            ),
            _tile(
                sensor("kwh_per_degree_day"),
                t(
                    "Heizstrom, nach Wetter bereinigt",
                    "Heating electricity, weather-adjusted",
                ),
            ),
            _tile(
                sensor("cop_heating_band") if source(CONF_ENERGY) else None,
                t(
                    "Arbeitszahl nur Heizen (Schätzung)",
                    "Perf. factor heating only (estimate)",
                ),
            ),
        ),
        _note(
            t(
                "Die Heizkurve legt fest, wie warm das Heizwasser bei welcher "
                "Außentemperatur wird. "
                + (
                    f"Dein Referenzwert ist {t.number(settings.room_target)} °C. "
                    if source(CONF_ROOM)
                    else ""
                )
                + "Ist es über "
                "eine Woche im Schnitt mehr als ein halbes Grad wärmer oder kühler, "
                f"lohnt es sich, die Heizkurve ({t.menu('heating_curve')}) um 1 zu "
                "ändern. Der Startwert ist dafür das falsche Mittel.",
                "The heating curve sets how warm the heating water gets at which "
                "outdoor temperature. "
                + (
                    f"Your reference value is {t.number(settings.room_target)} °C. "
                    if source(CONF_ROOM)
                    else ""
                )
                + "If it is "
                "more than half a degree warmer or cooler on average over one week, "
                f"it is worth changing the heating curve ({t.menu('heating_curve')}) "
                "by 1. The start value is the wrong tool for this.",
            )
            + (
                t(
                    " Ist der Referenzraum zu kühl, verteile zuerst die Wärme "
                    "besser, bevor du die Heizkurve senkst.",
                    " If the reference room is too cool, distribute the heat "
                    "better first, before you lower the heating curve.",
                )
                if source(CONF_REFERENCE_ROOM)
                else ""
            )
        ),
        _sentences(
            t(
                "Die Arbeitszahl sagt, wie viel Wärme aus 1 kWh Strom wird. 4 heißt: "
                "4 kWh Wärme aus 1 kWh Strom. Höher ist besser.",
                "The performance factor says how much heat you get from 1 kWh of "
                "electricity. 4 means: 4 kWh of heat from 1 kWh of electricity. "
                "Higher is better.",
            )
            if sensor("cop_today") and source(CONF_ENERGY)
            else None,
            t(
                "„Nur Heizen“ zählt diesen Monat, und nur Zeiten, in denen es "
                "draußen ähnlich kalt war wie jetzt.",
                "“Heating only” counts this month, and only times when it was "
                "about as cold outside as now.",
            )
            if sensor("cop_heating_band") and source(CONF_ENERGY)
            else None,
            t(
                "„Nach Wetter bereinigt“ heißt: Strom zum Heizen, geteilt durch die "
                "Kälte draußen (Heizgradtage, Kd). So kannst du milde und kalte "
                "Monate vergleichen. Niedriger ist besser.",
                "“Weather-adjusted” means: electricity for heating divided by how "
                "cold it was outside (degree days, Kd). So you can compare mild and "
                "cold months. Lower is better.",
            )
            if sensor("kwh_per_degree_day")
            else None,
        ),
    )
    hot_water = _topic(
        _heading(t("Warmwasser", "Hot water"), "mdi:water-boiler", "title"),
        _named(
            _tile(
                source(CONF_HOT_WATER_TOP),
                t("Warmwasser oben im Speicher (BT7)", "Hot water, top of tank (BT7)"),
                color="red",
            ),
            _tile(
                source(CONF_HOT_WATER_CHARGING),
                t("Warmwasser beim Laden (BT6)", "Hot water, charging (BT6)"),
                color="orange",
            ),
            _tile(
                sensor("hot_water_share"),
                t("Anteil Warmwasser am Strom", "Hot water share of electricity"),
                color="amber",
            ),
            _tile(
                sensor("legionella_last"),
                t("Letzter Legionellenschutz", "Last legionella protection"),
                color="purple",
            ),
            _tile(
                source(CONF_LEGIONELLA),
                t("Legionellenschutz heizt bis", "Legionella protection heats to"),
                color="purple",
            ),
            _tile(
                sensor("hot_water_charges_today"),
                t("Warmwasser-Ladungen heute", "Hot water charges today"),
                color="blue",
            ),
            _tile(
                sensor("hot_water_starts_today"),
                t("Starts für Warmwasser heute", "Starts for hot water today"),
                color="blue",
            ),
            _tile(
                sensor("hot_water_soon_today"),
                t("Davon vermeidbar heute", "Avoidable ones of them today"),
                color="blue",
            ),
            _tile(
                sensor("hot_water_runtime_today"),
                t("Laufzeit für Warmwasser heute", "Runtime for hot water today"),
                color="blue",
            ),
            _tile(
                sensor("hot_water_energy_today"),
                t("Strom für Warmwasser heute", "Electricity for hot water today"),
                color="amber",
            ),
        ),
        _sentences(
            t(
                "Warmwasser braucht mehr Strom pro kWh Wärme als Heizen, weil es "
                "heißer werden muss. Legionellen sind Bakterien, die sich in warmem "
                "Wasser vermehren. Zum Schutz wird der Speicher regelmäßig stark "
                "aufgeheizt. Dabei hilft der Heizstab.",
                "Hot water needs more electricity per kWh of heat than "
                "heating, because it has to get hotter. Legionella are bacteria "
                "that multiply in warm water. As a protection, the tank is heated "
                "up strongly at regular intervals. The immersion heater helps with "
                "that.",
            ),
            t(
                "„Legionellenschutz heizt bis“ ist die eingestellte Temperatur "
                "dafür. Es heißt nicht, dass du Legionellen hast.",
                "“Legionella protection heats to” is the temperature set for this. "
                "It does not mean that you have legionella.",
            )
            if source(CONF_LEGIONELLA)
            else None,
            t(
                "„Vermeidbar“ sind Starts für Warmwasser höchstens 30 Minuten nach "
                "dem Ende eines Laufs. Der Verdichter war da gerade erst aus. Hätte "
                "er das Wasser gleich mit erwärmt, wäre es ein Start weniger.",
                "“Avoidable” are starts for hot water at most 30 minutes after the "
                "end of a run. The compressor had only just stopped. If it had heated "
                "the water right away, that would be one start less.",
            )
            if sensor("hot_water_soon_today")
            else None,
            t(
                f"Unter {settings.hot_water_min:.0f} °C oben im Speicher kommt "
                "eine Warnung.",
                "You get a warning when the top of the tank is below "
                f"{settings.hot_water_min:.0f} °C.",
            )
            if source(CONF_HOT_WATER_TOP)
            else None,
        ),
    )
    zone_tables = _zone_tables(
        sensor("zone_evaluation"), entry.runtime_data.entities, t
    )
    long_term_sensor = sensor("long_term")
    has_cop = {CONF_ENERGY, CONF_HEAT_OUTPUT} <= entry.runtime_data.entities.keys()
    efficiency = _topic(
        _heading(
            t("Auswertungen", "Evaluations"),
            "mdi:chart-box-outline",
            "title",
        ),
        _row(
            *zone_tables,
            _with_macro(long_term_sensor, METER_MONTHS_TABLE, t)
            # The long-term statistics only know a meter in kWh.
            if entry.runtime_data.energy_kind == "energy"
            else None,
            _with_macro(long_term_sensor, MONTHS if has_cop else MONTHS_WITHOUT_COP, t)
            if CONF_ENERGY in entry.runtime_data.entities
            else None,
            _with_macro(long_term_sensor, COP_BANDS, t) if has_cop else None,
            _with_macro(long_term_sensor, DEFROST_BANDS, t),
            _with_macro(
                long_term_sensor,
                _heating_bands(flow=source(CONF_FLOW) is not None),
                t,
            )
            # The spread needs the return and the compressor.
            if source(CONF_RETURN) and source(CONF_FREQUENCY)
            else None,
            per_row=3,
        ),
        _note(
            t(
                "Vergleiche nur die Zeilen unter „Fairer Vergleich“: Dort liefen "
                "die Startwerte bei gleichem Wetter. AZ heißt Arbeitszahl. Die "
                "Arbeitszahl sagt, wie viel Wärme aus 1 kWh Strom wird. 4 heißt: "
                "4 kWh Wärme aus 1 kWh Strom. Höher ist besser.",
                "Only compare the rows under “Fair comparison”: there, the "
                "start values ran in the same weather. PF means performance "
                "factor. It says how much heat you get from 1 kWh of "
                "electricity. 4 means: 4 kWh of heat from 1 kWh of "
                "electricity. Higher is better.",
            )
        )
        if zone_tables
        else None,
        None
        if CONF_ENERGY not in entry.runtime_data.entities
        else _note(
            t(
                "Heizgradtage messen, wie kalt ein Monat war (20 °C innen, "
                "Heizgrenze "
                "15 °C). Heizstrom pro Heizgradtag ist der Strom ohne Warmwasser. "
                "Er macht Monate mit anderem Wetter vergleichbar: Sinkt der Wert, "
                "läuft die Anlage sparsamer. Die "
                "Arbeitszahl ist eine Schätzung aus den Werten der Wärmepumpe und "
                "nur für Trends gedacht. Vergleiche nur Zeilen mit gleicher "
                "Außentemperatur.",
                "Degree days measure how cold a month was (20 °C inside, "
                "heating below 15 °C outside). Heating electricity per "
                "degree day leaves out hot water. It makes months with different "
                "weather comparable: when it goes down, the system runs more "
                "economically. The "
                "performance factor is an estimate from the readings of the "
                "heat pump and only meant for trends. Only compare rows "
                "with the same outdoor temperature.",
            )
        ),
    )
    history_view = _history_view(
        _HistorySources(
            source=source,
            sensor=sensor,
            averaged=averaged,
            cooling=entry.runtime_data.cooling_source,
        ),
        cooling_view,
        _cooling_schedule(
            sensor("cooling_schedule"),
            night=settings.cooling_at_night,
            surplus=(
                None
                if entry.runtime_data.pv_surplus is None
                else entry.runtime_data.pv_surplus_usable
            ),
            t=t,
        ),
        t,
        span=own(Platform.SELECT, "history_span"),
        detail=own(Platform.SELECT, "history_detail"),
    )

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
                *_cooling_overview(sensor, cooling_view, t),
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

    return {
        "views": [
            _view(
                t("Übersicht", "Overview"),
                "uebersicht",
                *overview,
            ),
            _view(
                t("Details", "Details"),
                "details",
                _topic(
                    _heading(
                        t("Alle Werte im Vergleich", "All values compared"),
                        "mdi:clipboard-list-outline",
                        "title",
                    ),
                    [_template(summary, CHECKS, t)],
                    _note(
                        t(
                            "Steht weiter unten „Unbekannt“, gibt es dafür noch keinen "
                            "Wert. Kurz nach Mitternacht ist das bei allem normal, was "
                            "„heute“ heißt.",
                            "If you see “Unknown” further down, there is no value for "
                            "it yet. Shortly after midnight this is normal for "
                            "everything called “today”.",
                        )
                    ),
                ),
                degree_minutes,
                runs,
                defrosts,
                frequency_topic,
                circuit,
                temperatures,
                hot_water,
                _cooling_details(own, entry.runtime_data.cooling_source, t)
                if entry.runtime_data.evaluates_cooling
                else None,
                efficiency,
                _safety(source, sensor, t),
                _topic(
                    _heading(
                        t("Quellen und eigene Zielwerte", "Sources and own targets"),
                        "mdi:book-open-variant-outline",
                        "title",
                    ),
                    # A card with a frame: a block of notes alone would be left out.
                    [_template(summary, SOURCES, t)],
                ),
            ),
            _view(
                t("Verlauf", "History"),
                "verlauf",
                *history_view,
                columns=HISTORY_COLUMNS,
            ),
            _view(
                t("Einstellungen", "Settings"),
                "einstellungen",
                automation,
                _view_selection(
                    # Without the sensor, the selection would change nothing.
                    own(Platform.SELECT, "view") if cooling_view else None,
                    t,
                ),
                zones,
                comparison,
                schedule,
                rooms,
                forecast,
                _menus(t, cooling=entry.runtime_data.evaluates_cooling),
                changes,
            ),
        ]
    }
