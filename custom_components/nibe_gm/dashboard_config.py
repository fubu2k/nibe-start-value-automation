"""Builds the dashboard from the configured and the own entities."""

from __future__ import annotations

from typing import Any

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

from .const import (
    CONF_ADD_HEAT,
    CONF_ALARM,
    CONF_ALARM_COUNT,
    CONF_BLOCK,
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
    CONF_RETURN,
    CONF_ROOM,
    CONF_STAGE_COLD,
    CONF_STAGE_MILD,
    CONF_STAGE_WARM,
    CONF_START_VALUE,
    CONF_SUPPLY,
    CONF_SUPPLY_CALC,
    CONF_T_HIGH,
    CONF_T_LOW,
    CONF_TIME_1,
    CONF_TIME_1_RETRY,
    CONF_TIME_2,
    CONF_TIME_2_RETRY,
    DOMAIN,
)
from .coordinator import NibeGmConfigEntry

type Card = dict[str, Any]


def _heading(text: str, icon: str, style: str = "subtitle") -> Card:
    """Build a heading."""
    return {"type": "heading", "heading": text, "heading_style": style, "icon": icon}


def _tile(
    entity: str | None, name: str, columns: int | str = 6, **extra: Any
) -> Card | None:
    """Build a tile or None if the entity does not exist."""
    if entity is None:
        return None
    return {
        "type": "tile",
        "entity": entity,
        "name": name,
        "grid_options": {"columns": columns},
        **extra,
    }


def _history(
    title: str, hours: int, *entities: tuple[str | None, str, str | None]
) -> Card | None:
    """Build a history graph from (entity, name, color)."""
    rows = [
        {"entity": entity, "name": name, **({"color": color} if color else {})}
        for entity, name, color in entities
        if entity is not None
    ]
    if not rows:
        return None
    return {
        "type": "history-graph",
        "title": title,
        "hours_to_show": hours,
        "entities": rows,
        "grid_options": {"columns": "full"},
    }


def _statistics(
    title: str,
    entity: str | None,
    *,
    days: int,
    stat_types: list[str],
    period: str = "day",
    chart_type: str = "bar",
) -> Card | None:
    """Build a statistics graph."""
    if entity is None:
        return None
    return {
        "type": "statistics-graph",
        "title": title,
        "entities": [entity],
        "stat_types": stat_types,
        "period": period,
        "chart_type": chart_type,
        "days_to_show": days,
        "hide_legend": chart_type == "bar",
        "grid_options": {"columns": "full"},
    }


MINUTES_PER_HOUR = 60


def _statistics_many(
    title: str,
    entities: tuple[tuple[str | None, str, str], ...],
    *,
    days: int,
    period: str,
    stat_types: list[str],
    chart_type: str = "line",
) -> Card | None:
    """Build a statistics graph for several entities with names."""
    rows = [{"entity": entity, "name": name} for entity, name, _ in entities if entity]
    if not rows:
        return None
    return {
        "type": "statistics-graph",
        "title": title,
        "entities": rows,
        "stat_types": stat_types,
        "period": period,
        "chart_type": chart_type,
        "days_to_show": days,
        "grid_options": {"columns": "full"},
    }


def _decimal(value: float) -> str:
    """Write a number with one decimal the German way."""
    return f"{value:.1f}".replace(".", ",")


def _minutes(value: float) -> str:
    """Write minutes as hours where it reads better."""
    hours = value / MINUTES_PER_HOUR
    if hours == int(hours):
        return f"{int(hours)} Stunden" if hours > 1 else "1 Stunde"
    if value > MINUTES_PER_HOUR:
        return f"{hours:.1f} Stunden".replace(".", ",")
    return f"{value:.0f} Minuten"


def _section(*blocks: list[Card | None]) -> Card | None:
    """Build a section. Blocks without values are left out."""
    cards: list[Card] = []
    for block in blocks:
        present = [card for card in block if card is not None]
        # A heading with an explanation alone shows nothing worth seeing.
        if any(
            card["type"] != "heading" and not card.get("text_only") for card in present
        ):
            cards.extend(present)
    return {"type": "grid", "cards": cards} if cards else None


def _date_row(entity: str | None, name: str) -> Card | None:
    """Build a row with the full date. Tiles only show a relative time."""
    if entity is None:
        return None
    return {
        "type": "entities",
        "entities": [{"entity": entity, "name": name, "format": "datetime"}],
        "grid_options": {"columns": "full"},
    }


def _note(text: str) -> Card:
    """Build a short explanation in plain words."""
    return {
        "type": "markdown",
        "content": text,
        "text_only": True,
        "grid_options": {"columns": "full"},
    }


SUMMARY = """\
{% set level = states(entity) %}
## {{ {'good': '🟢 Alles gut', 'notice': '🟡 Bitte mal ansehen',
       'problem': '🔴 Bitte handeln'}.get(level, '⚪ Noch keine Daten') }}

{{ state_attr(entity, 'text') or 'Die Werte erscheinen nach dem ersten Abruf.' }}
"""

CHECKS = """\
{% set rows = state_attr(entity, 'checks') or [] %}
{% if rows -%}
| Wert | Bei dir | Richtwert | |
|:--|--:|--:|:-:|
{% for row in rows -%}
| {{ row.name }} | {{ row.value }} | {{ row.guide }} | {{ row.icon }} |
{% endfor %}
✅ passt · ⚠️ weicht etwas ab · ❗ weicht deutlich ab
{%- else -%}
Noch keine Werte. Sie erscheinen nach einigen Stunden Betrieb.
{%- endif %}

<small>Wärmepumpe: {{ state_attr(entity, 'pump_type') }}. \
Richtwerte: Umweltbundesamt (Raumtemperatur), \
{{ state_attr(entity, 'cop_source') }} (Arbeitszahl), \
Fraunhofer ISE (Starts pro Jahr), BWP/VdZ (Spreizung), NIBE (Durchfluss, \
Abtauung, Heizstab). Sie gelten für typische Häuser, dein Haus kann abweichen. \
Die Arbeitszahl ist eine Schätzung aus den Werten der Wärmepumpe. Sie wird nur \
mit früheren Monaten bei gleicher Außentemperatur verglichen.</small>
"""

EXPLAINED = """\
**Was macht die Automatik?** Die Wärmepumpe springt nicht bei jedem kleinen \
Wärmebedarf an. Sie sammelt den Bedarf erst, ähnlich wie in einem Sparschwein. \
Ist genug zusammengekommen, startet sie. Die Automatik stellt ein, wie viel sie \
sammelt: bei mildem Wetter mehr, bei Kälte weniger.

**Warum das Ganze?** Jeder Start belastet die Wärmepumpe. Weniger und dafür \
längere Läufe schonen sie und sparen oft Strom.

**Warum ändert sie so selten etwas?** Die Wärmepumpe merkt sich den Wert in \
einem Speicher, der sich mit jedem Schreiben ein wenig abnutzt. Deshalb ändert \
die Automatik höchstens zweimal am Tag etwas, meist viel seltener.

**Was muss ich tun?** Meistens nichts. Bei 🟡 oder 🔴 steht oben, was los ist. \
Die Wärmepumpe heizt in jedem Fall weiter, auch wenn die Automatik aus ist.

**Mehr Zahlen?** Oben auf „Details“ tippen. Dort sind alle Messwerte und \
Einstellungen für Fachleute.
"""


MONTHS = (
    "{%- set rows = (state_attr(entity, 'months') or [])[:13] -%}\n"
    "{% if rows -%}\n"
    "**Strom pro Heizgradtag** (je kälter der Monat, desto mehr Heizgradtage)\n\n"
    "| Monat | Strom kWh | Heizgradtage | kWh/Kd |\n"
    "|:--|--:|--:|--:|\n"
    "{% for row in rows -%}\n"
    "{% if row.days -%}\n"
    "| {{ row.month }} | {{ show(row.kwh, 0) }} | {{ show(row.degree_days, 0) }} "
    "| {{ show(row.kwh_per_kd, 2) }} |\n"
    "{% else -%}\n"
    "| {{ row.month }} | – | – | – |\n"
    "{% endif -%}\n"
    "{% endfor %}\n"
    "**Arbeitszahl je Monat** (Schätzung, für Trends)\n\n"
    "| Monat | Heizen | Warmwasser | gesamt |\n"
    "|:--|--:|--:|--:|\n"
    "{% for row in rows -%}\n"
    "| {{ row.month }} | {{ show(row.cop_heating) }} | {{ show(row.cop_hot_water) }} "
    "| {{ show(row.cop_total) }} |\n"
    "{% endfor %}\n"
    "{%- else -%}\n"
    "Noch keine vollständigen Tage. Die Tabelle füllt sich ab morgen.\n"
    "{%- endif %}\n"
)

COP_BANDS = (
    "{%- set rows = state_attr(entity, 'cop_bands') or [] -%}\n"
    "{% if rows -%}\n"
    "**Arbeitszahl je Außentemperatur** (Schätzung, alle Monate)\n\n"
    "| außen °C | Heizen | Warmwasser |\n"
    "|:--|--:|--:|\n"
    "{% for row in rows -%}\n"
    "| {{ row.from }} bis {{ row.to }} | {{ show(row.cop_heating) }} "
    "| {{ show(row.cop_hot_water) }} |\n"
    "{% endfor %}\n"
    "{%- endif %}\n"
)

DEFROST_BANDS = (
    "{%- set rows = state_attr(entity, 'defrost_bands') or [] -%}\n"
    "{% if rows -%}\n"
    "**Abtauungen je Außentemperatur** (14 Tage)\n\n"
    "| außen °C | pro Tag | Ø Dauer min | Tage |\n"
    "|:--|--:|--:|--:|\n"
    "{% for row in rows -%}\n"
    "| {{ row.from }} bis {{ row.to }} | {{ show(row.per_day) }} "
    "| {{ show(row.duration_min) }} | {{ show(row.days) }} |\n"
    "{% endfor %}\n"
    "{%- else -%}\n"
    "Noch keine Abtauungen erfasst.\n"
    "{%- endif %}\n"
)

CHANGES = (
    "{%- set rows = (state_attr(entity, 'changes') or [])[:30] -%}\n"
    "{% if rows -%}\n"
    "| Zeit | von | auf | außen °C | |\n"
    "|:--|--:|--:|--:|:-:|\n"
    "{% for row in rows -%}\n"
    "| {{ as_timestamp(row.time) | timestamp_custom('%d.%m. %H:%M') }} "
    "| {{ row['from'] }} | **{{ row.to }}** "
    "| {{ show(row.outdoor) }}{{ ' (Prognose)' if row.forecast }} "
    "| {{ {'changed': '✅', 'not_confirmed': '❗'}.get(row.result, '⏳') }} |\n"
    "{% endfor %}\n"
    "✅ bestätigt · ❗ nicht bestätigt · ⏳ läuft\n"
    "{%- else -%}\n"
    "Noch keine Änderung geschrieben.\n"
    "{%- endif %}\n"
)


SCHEDULE_NOTE = """\
**Wann prüft die Automatik?** Zweimal am Tag schaut sie, ob ein anderer \
Startwert besser passt. Ging es gerade nicht, zum Beispiel weil Warmwasser \
gemacht wurde, versucht sie es zur Wiederholung noch einmal.

**Warum so selten?** Den Startwert speichert die Wärmepumpe dauerhaft in einem \
Speicherbaustein (EEPROM). Der hält nur eine begrenzte Zahl von Schreibvorgängen \
aus, ähnlich wie ein Radiergummi, der sich mit jedem Mal abnutzt. Wie viele \
genau, sagt NIBE nicht. Bei üblichen Bausteinen sind es grob 100.000. Ist der \
Baustein verbraucht, muss meist die Steuerplatine getauscht werden.

**Was macht die Sperrzeit?** Nach jedem Schreiben wartet die Automatik \
mindestens so lange, bevor sie wieder schreiben darf. So sind es höchstens zwei \
Änderungen am Tag, gut 700 im Jahr, weit unter der Grenze. Bewährt: Prüfung um \
00:00 und 12:00, je eine Stunde später wiederholen, 11 Stunden Sperre. Die \
Sperrzeit sollte etwas kürzer sein als der Abstand der beiden Prüfungen, sonst \
fällt jede zweite Änderung weg.

Tippe auf eine Zeit, um sie zu ändern. Sie gilt sofort."""


CURVE_NOTE = (
    "Ist es über eine Woche im Schnitt ein halbes Grad wärmer oder kühler, "
    "lohnt es sich, die Heizkurve (Menü 1.30.1) um 1 zu ändern. Der Startwert "
    "ist dafür das falsche Mittel."
)


def _with_macro(entity: str | None, template: str) -> Card | None:
    """Build a markdown card with the number format macro."""
    return _template(entity, _MACRO + template)


def _template(entity: str | None, template: str) -> Card | None:
    """Build a markdown card that reads one of the own sensors."""
    if entity is None:
        return None
    return {
        "type": "markdown",
        "content": f"{{% set entity = '{entity}' %}}\n{template}",
        "grid_options": {"columns": "full"},
    }


# (header, alignment, template) of the table columns
_COLUMN = tuple[str, str, str]
_START = ("Startwert", "---:", "**{{ row.start_value }}**")
_STARTS = ("Starts/Tag", "---:", "{{ show(row.starts_per_day) }}")
_RUNTIME = ("min/Start", "---:", "{{ show(row.runtime_per_start, 0) }}")
_OUTDOOR = ("außen °C", "---:", "{{ show(row.outdoor) }}")
_DAYS = ("Tage", "---:", "{{ show(row.days) }}")
_BAND = ("außen °C", ":--", "{{ row.from }} bis {{ row.to }}")
_KWH = ("kWh/Tag", "---:", "{{ show(row.kwh_per_day) }}")
_COP = ("AZ", "---:", "{{ show(row.cop) }}")
_ROOM = ("Raum °C", "---:", "{{ show(row.room) }}")
_ADD_HEAT = ("Heizstab min/Tag", "---:", "{{ show(row.add_heat_min_per_day, 0) }}")
_ADD_HEAT_KWH = ("Heizstab kWh/Tag", "---:", "{{ show(row.add_heat_kwh_per_day) }}")
_GM_MIN = ("tiefste GM", "---:", "{{ show(row.gm_min, 0) }}")

_MACRO = """\
{%- macro show(value, digits=1) -%}
{%- if value is none -%}–
{%- elif digits == 0 -%}{{ value | round(0) | int }}
{%- else -%}{{ value | round(digits) | string | replace('.', ',') }}
{%- endif -%}
{%- endmacro -%}
"""


def _markdown_table(rows: str, columns: list[_COLUMN]) -> str:
    """Build a markdown table as a Jinja loop over the given rows."""
    header = "| " + " | ".join(column[0] for column in columns) + " |"
    align = "|" + "|".join(column[1] for column in columns) + "|"
    line = "| " + " | ".join(column[2] for column in columns) + " |"
    return f"{header}\n{align}\n{{% for row in {rows} -%}}\n{line}\n{{% endfor %}}"


def _zone_table(entity: str | None, sources: dict[str, str]) -> Card | None:
    """Build the tables per start value with the columns that have a source."""
    if entity is None:
        return None
    efficiency: list[_COLUMN] = []
    if CONF_ENERGY in sources:
        efficiency.append(_KWH)
        if CONF_HEAT_OUTPUT in sources:
            efficiency.append(_COP)
    if CONF_ROOM in sources:
        efficiency.append(_ROOM)
    safety: list[_COLUMN] = []
    if CONF_ADD_HEAT in sources:
        safety += [_ADD_HEAT, _ADD_HEAT_KWH]
    if CONF_DEGREE_MINUTES in sources:
        safety.append(_GM_MIN)
    # Phones have little room: the comparison only gets the main figures.
    main = [column for column in efficiency if column is not _ROOM]

    parts = [
        f"{{% set entity = '{entity}' %}}",
        _MACRO,
        "{%- set rows = state_attr(entity, 'by_start_value') or [] -%}",
        "{%- set pairs = state_attr(entity, 'comparison') or [] -%}",
        "{%- if not rows -%}",
        "Noch keine Daten. Gezählt wird nur in der Heizzeit.",
        "{%- else -%}",
        _markdown_table("rows", [_START, _STARTS, _RUNTIME, _OUTDOOR, _DAYS]),
    ]
    for title, columns in (
        ("Effizienz und Komfort", efficiency),
        ("Heizstab und Gradminuten", safety),
    ):
        if columns:
            parts += [
                "",
                f"**{title}**",
                "",
                _markdown_table("rows", [_START, *columns]),
            ]
    parts += [
        "",
        "**Fairer Vergleich bei gleicher Außentemperatur**",
        "",
        "{% if pairs -%}",
        _markdown_table("pairs", [_BAND, _START, _STARTS, _RUNTIME]),
        *(["", _markdown_table("pairs", [_BAND, _START, *main])] if main else []),
        "{%- else -%}",
        (
            "Dafür müssen zwei Startwerte je einen Tag im selben "
            "Temperaturbereich gelaufen sein."
        ),
        "{%- endif -%}",
        "{%- endif -%}",
    ]
    return {
        "type": "markdown",
        "content": "\n".join(parts),
        "grid_options": {"columns": "full"},
    }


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
        return entity_id

    def sensor(key: str) -> str | None:
        """Return the entity ID of an own sensor."""
        return own(Platform.SENSOR, key)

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
    press = {
        "action": "perform-action",
        "perform_action": "button.press",
        "target": {"entity_id": button},
    }

    settings = entry.runtime_data.settings
    control = _section(
        [
            _heading("Gradminuten", "mdi:sigma", "title"),
            _tile(
                source(CONF_START_VALUE),
                "Startwert",
                icon="mdi:target",
                color="red",
            ),
            _tile(
                source(CONF_DEGREE_MINUTES),
                "Gradminuten",
                icon="mdi:timer-sand",
                color="blue",
            ),
            _history(
                "Gradminuten und Startwert (12 h)",
                12,
                (sensor("degree_minutes"), "Gradminuten", None),
                (source(CONF_START_VALUE), "Startwert", None),
            ),
            _note(
                "Die Gradminuten zeigen, wie viel Wärme dem Haus gerade fehlt. "
                "Sinken sie bis auf den Startwert, springt der Verdichter an. "
                "Je tiefer der Startwert, desto seltener und länger läuft er."
            ),
        ],
        [
            _heading("Abstand zum Heizstab", "mdi:ruler"),
            _tile(sensor("add_heat_threshold"), "Heizstab ab", color="red"),
            _tile(sensor("add_heat_margin"), "Abstand jetzt", color="green"),
            _tile(
                sensor("add_heat_margin_min"),
                "Knappster Abstand heute",
                12,
                color="green",
            ),
            _note(
                "Der Heizstab springt ein, wenn die Gradminuten um die "
                f"Startdifferenz ({settings.add_heat_diff:.0f} GM, NIBE-Menü 4.9.3) "
                "unter den Startwert fallen. Ziel: mindestens 300 GM Abstand, "
                "unter 100 GM ist es knapp. Dann den kalten Startwert nicht "
                "weiter absenken."
            ),
        ],
        [
            _heading("GM-Automatik", "mdi:robot"),
            _tile(
                own(Platform.SWITCH, "automation"),
                "GM-Automatik (an / aus)",
                12,
                icon="mdi:robot",
                color="green",
                features=[{"type": "toggle"}],
            ),
            _tile(sensor("status"), "Status", 12),
            _tile(sensor("target"), "Zielwert"),
            _tile(sensor("next_check"), "Nächste Prüfung"),
            _tile(sensor("last_attempt"), "Letzte Änderung"),
            _tile(sensor("last_result"), "Letztes Ergebnis"),
            _tile(sensor("errors"), "Fehler in Folge"),
            _tile(sensor("writes"), "Schreibzugriffe", color="deep-purple"),
            _tile(
                own(Platform.SELECT, "pause"),
                "Pause",
                12,
                features=[{"type": "select-options"}],
            ),
            _date_row(sensor("paused_until"), "Pause bis"),
            _tile(button, "Jetzt prüfen", 12, tap_action=press, icon_tap_action=press),
        ],
        [
            # Ordered from warm to cold, like on a thermometer.
            _heading("Temperaturzonen", "mdi:tune-vertical"),
            slider(CONF_STAGE_WARM, "Startwert mild", "mdi:sun-thermometer", "orange"),
            slider(CONF_T_HIGH, "Grenze mild / Übergang", "mdi:arrow-up", "grey"),
            slider(CONF_STAGE_MILD, "Startwert Übergang", "mdi:thermometer", "teal"),
            slider(CONF_T_LOW, "Grenze Übergang / kalt", "mdi:arrow-down", "grey"),
            slider(CONF_STAGE_COLD, "Startwert kalt", "mdi:snowflake", "blue"),
            slider(CONF_HYSTERESIS, "Puffer (±)", "mdi:arrow-expand-vertical", "grey"),
            _note(
                "Die Grenzen legen fest, ab welcher Außentemperatur welcher "
                "Startwert gilt. Der Puffer verhindert ständiges Hin und Her. "
                "Ein Regler ändert nichts sofort an der Wärmepumpe, erst bei der "
                "nächsten Prüfung."
            ),
        ],
        [
            _heading("Prüfzeiten und Sperrzeit", "mdi:clock-check-outline"),
            _tile(own(Platform.TIME, CONF_TIME_1), "1. Prüfung", color="indigo"),
            _tile(own(Platform.TIME, CONF_TIME_1_RETRY), "Wiederholung", color="grey"),
            _tile(own(Platform.TIME, CONF_TIME_2), "2. Prüfung", color="indigo"),
            _tile(own(Platform.TIME, CONF_TIME_2_RETRY), "Wiederholung", color="grey"),
            slider(
                CONF_LOCK_HOURS, "Sperrzeit nach Schreiben", "mdi:lock-clock", "red"
            ),
            _note(SCHEDULE_NOTE),
        ],
        [
            _heading("Außentemperatur", "mdi:thermometer"),
            _tile(source(CONF_OUTDOOR), "Außen aktuell", 12, color="teal"),
            _tile(sensor("outdoor_mean"), "6-h-Mittel", 6, color="teal"),
            _tile(source(CONF_NIBE_AVG), "NIBE-Mittel", 6, color="teal"),
        ],
        [
            _heading("Wetterprognose", "mdi:weather-partly-snowy"),
            _tile(
                own(Platform.SWITCH, "forecast"),
                "Prognose nutzen (an / aus)",
                12,
                color="light-blue",
                features=[{"type": "toggle"}],
            ),
            _tile(sensor("forecast_mean"), "Erwartet außen", color="light-blue"),
            _tile(sensor("decision_basis"), "Es entscheidet"),
        ],
    )

    compressor = _section(
        [
            _heading("Auswertung je Startwert", "mdi:chart-box-outline", "title"),
            _zone_table(sensor("zone_evaluation"), entry.runtime_data.entities),
            _note(
                "Vergleiche nur die Zeilen unter „Fairer Vergleich“: Dort liefen "
                "die Startwerte bei gleichem Wetter. AZ heißt Arbeitszahl: so "
                "viele kWh Wärme entstehen aus 1 kWh Strom. Höher ist besser."
            ),
        ],
        [
            _heading("Effizienz und Komfort", "mdi:lightning-bolt-outline"),
            _tile(sensor("energy_today"), "Strom heute", color="amber"),
            _tile(sensor("cop_today"), "Arbeitszahl heute", color="green"),
            _tile(source(CONF_ROOM), "Raum", color="deep-orange"),
            _tile(source(CONF_ADD_HEAT), "Heizstab jetzt", color="red"),
            _tile(sensor("add_heat_today"), "Heizstab heute", color="red"),
            _tile(sensor("add_heat_energy_today"), "Heizstab kWh heute", color="red"),
        ],
        [
            _heading("Verdichterfrequenz", "mdi:sine-wave", "title"),
            _tile(source(CONF_FREQUENCY), "Frequenz Ist", color="green"),
            _tile(source(CONF_FREQUENCY_REQUESTED), "Frequenz Soll", color="amber"),
            _tile(sensor("frequency_mean"), "Ø Betrieb (24 h)", color="green"),
            _tile(sensor("frequency_max"), "Maximum (24 h)", color="red"),
            _tile(sensor("share_low"), "Anteil ≤ 30 Hz heute", color="blue"),
            _tile(sensor("share_peak"), "Über 50 Hz heute", color="red"),
            _tile(sensor("very_high_heating_today"), "Über 75 Hz Heizung"),
            _tile(sensor("very_high_hot_water_today"), "Über 75 Hz Warmwasser"),
            _note(
                "Ein hoher Anteil bis 30 Hz heißt: Der Verdichter läuft ruhig und "
                "sparsam. Bei Frost hebt die F2040 ihre Mindestfrequenz um 10 bis "
                "30 Hz an. Dann sinkt dieser Anteil von selbst, das ist kein Fehler."
            ),
        ],
        [
            _heading("Heizkreis", "mdi:water-pump"),
            _tile(source(CONF_SUPPLY), "Vorlauf Ist (BT2)", color="red"),
            _tile(source(CONF_SUPPLY_CALC), "Vorlauf Soll", color="orange"),
            _tile(source(CONF_RETURN), "Rücklauf (BT3)", color="blue"),
            _tile(
                source(CONF_FLOW),
                "Durchfluss BF1",
                icon="mdi:waves-arrow-right",
                color="cyan",
            ),
            _tile(
                source(CONF_PUMP_SPEED), "Pumpe GP1 (%)", icon="mdi:pump", color="cyan"
            ),
            _tile(sensor("spread_today"), "Spreizung heute", color="purple"),
            _tile(sensor("flow_today"), "Durchfluss heute", color="cyan"),
            _note(
                "Spreizung = Vorlauf minus Rücklauf, nur gemessen, solange der "
                "Verdichter heizt. Richtwert Fußbodenheizung: 5 bis 7 K. Die VVM 320 "
                "braucht mindestens 400 l/h (6,7 l/min) Durchfluss. Alle Verläufe "
                "stehen unter „Verlauf“."
            ),
        ],
    )

    starts = _section(
        [
            _heading("Laufzeit pro Start", "mdi:timer-outline", "title"),
            _tile(sensor("runtime_per_start"), "Ø 14 Tage", color="green"),
            _tile(sensor("runtime_per_start_today"), "Heute", color="green"),
            _tile(sensor("runtime_today"), "Laufzeit heute gesamt", 12, color="green"),
            _note(
                "Gemeint ist ein ganzer Lauf: vom Anspringen aus dem Stillstand "
                "bis zum Abschalten. Kurze Unterbrechungen durch Abtauen oder "
                "Umschalten zählen nicht als neuer Lauf. Ziel: mindestens "
                f"{_minutes(settings.runtime_min)}, besser "
                f"{_minutes(settings.runtime_good)}."
            ),
        ],
        [
            _heading("Kaltstarts", "mdi:snowflake", "title"),
            _tile(sensor("cold_today"), "Heute", 4, color="blue"),
            _tile(sensor("cold_week"), "Woche", 4, color="blue"),
            _tile(sensor("cold_per_day"), "Ø pro Tag", 4, color="blue"),
            _note(
                "Kaltstart: Der Verdichter stand still und springt neu an. Nur "
                "diese Starts belasten ihn wirklich."
            ),
        ],
        [
            _heading("Warmstarts", "mdi:fire", "title"),
            _tile(sensor("after_defrost_today"), "Nach Abtauung heute", color="orange"),
            _tile(sensor("after_defrost_week"), "Nach Abtauung Woche", color="orange"),
            _tile(
                sensor("after_defrost_per_day"),
                "Nach Abtauung Ø pro Tag",
                12,
                color="orange",
            ),
            _tile(sensor("switch_today"), "Umschaltung heute", color="grey"),
            _tile(sensor("switch_week"), "Umschaltung Woche", color="grey"),
            _note(
                "Warmstart: Der Verdichter war gerade erst warm, zum Beispiel "
                "direkt nach einer Abtauung oder beim Wechsel zwischen Warmwasser "
                "und Heizen. Die Wärmepumpe zählt das als Start, es ist aber kein "
                "neuer Lauf."
            ),
        ],
        [
            _heading("Abtauungen", "mdi:snowflake-melt", "title"),
            _tile(source(CONF_DEFROST), "Taut gerade ab (1 = ja)", 12),
            _tile(sensor("defrosts_today"), "Heute", 4, color="light-blue"),
            _tile(sensor("defrosts_week"), "Woche", 4, color="light-blue"),
            _tile(sensor("defrosts_per_day"), "Ø pro Tag", 4, color="light-blue"),
            _tile(sensor("defrost_duration"), "Ø Dauer", 4, color="light-blue"),
            _tile(sensor("defrost_longest"), "Längste", 4, color="light-blue"),
            _tile(sensor("defrost_interval"), "Ø Abstand", 4, color="light-blue"),
            _with_macro(sensor("long_term"), DEFROST_BANDS),
            _note(
                "Bei Frost und feuchter Luft vereist die Außeneinheit. Sie taut "
                "sich dann kurz selbst ab. Das ist normal und hängt vom Wetter ab. "
                "Die F2040 taut frühestens nach 37 Minuten Lauf ab und bricht nach "
                "8 Minuten 20 Sekunden ab. Abtauungen über +7 °C oder bis an diese "
                "Grenze sind auffällig."
            ),
        ],
        [
            _heading("Starts gesamt", "mdi:counter"),
            _tile(sensor("starts_today"), "Heute", color="orange"),
            _tile(sensor("starts_week"), "Diese Woche", color="orange"),
            _tile(sensor("starts_per_day"), "Ø pro Tag", color="orange"),
            _tile(source(CONF_NUMBER_OF_STARTS), "Zähler", color="orange"),
            _tile(
                sensor("cold_per_year"),
                "Kaltstarts pro Jahr (hochgerechnet)",
                12,
                color="purple",
            ),
            _note(
                "Im Feldtest des Fraunhofer ISE kamen 9 von 10 Anlagen auf weniger "
                "als 5.500 Starts im Jahr. Hochgerechnet aus den Kaltstarts der "
                "letzten 14 Tage, im Winter also eher zu hoch."
            ),
        ],
    )

    hot_water = _section(
        [
            _heading("Warmwasser", "mdi:water-boiler", "title"),
            _tile(source(CONF_HOT_WATER_TOP), "Oben (BT7)", color="red"),
            _tile(source(CONF_HOT_WATER_CHARGING), "Laden (BT6)", color="orange"),
            _tile(sensor("hot_water_charges_today"), "Ladungen heute", color="blue"),
            _tile(sensor("hot_water_runtime_today"), "Laufzeit heute", color="blue"),
            _tile(sensor("hot_water_energy_today"), "Strom heute", color="amber"),
            _tile(sensor("hot_water_share"), "Anteil am Strom", color="amber"),
            _tile(source(CONF_LEGIONELLA), "Legionellen bis", color="purple"),
            _date_row(sensor("legionella_last"), "Zuletzt heiß genug"),
            _note(
                "Warmwasser braucht mehr Strom pro kWh Wärme als Heizen, weil es "
                "heißer werden muss. Der Legionellenschutz heizt den Speicher "
                "regelmäßig auf, dabei hilft der Heizstab. Unter "
                f"{settings.hot_water_min:.0f} °C oben im Speicher kommt eine "
                "Warnung."
            ),
        ],
    )

    efficiency = _section(
        [
            _heading("Effizienz über Monate", "mdi:chart-timeline-variant", "title"),
            _tile(sensor("kwh_per_degree_day"), "Strom pro Heizgradtag", 12),
            _tile(sensor("cop_heating_band"), "Arbeitszahl Heizen (Schätzung)", 12),
            _with_macro(sensor("long_term"), MONTHS),
            _with_macro(sensor("long_term"), COP_BANDS),
            _note(
                "Heizgradtage messen, wie kalt ein Monat war (20 °C innen, Heizgrenze "
                "15 °C). Strom pro Heizgradtag macht Monate mit anderem Wetter "
                "vergleichbar: Sinkt der Wert, läuft die Anlage sparsamer. Die "
                "Arbeitszahl ist eine Schätzung aus den Werten der Wärmepumpe und "
                "nur für Trends gedacht. Vergleiche nur Zeilen mit gleicher "
                "Außentemperatur."
            ),
        ],
        [
            _heading("Heizkurve", "mdi:chart-bell-curve-cumulative"),
            _tile(sensor("room_7d"), "Raum Ø 7 Tage", color="deep-orange"),
            _tile(sensor("heating_curve"), "Heizkurve", color="deep-orange"),
            _note(f"Gewünscht sind {_decimal(settings.room_target)} °C. " + CURVE_NOTE),
        ],
    )

    safety = _section(
        [
            _heading("Änderungsprotokoll", "mdi:history", "title"),
            _with_macro(sensor("change_log"), CHANGES),
        ],
        [
            _heading("Sicherheit", "mdi:shield-check-outline"),
            _tile(source(CONF_ALARM), "Alarm", color="red"),
            _tile(source(CONF_ALARM_COUNT), "Aktive Alarme", color="red"),
            _tile(source(CONF_BLOCK), "Sperrzeit Netzbetreiber", color="grey"),
            _tile(sensor("data_age"), "Alter der Messwerte", color="grey"),
            _note(
                "Die Automatik schreibt nichts, solange ein Alarm aktiv ist, die "
                "Messwerte älter als 30 Minuten sind oder der Netzbetreiber sperrt."
            ),
        ],
    )

    kinds = (
        (sensor("cold_today"), "Kalt", "blue"),
        (sensor("after_defrost_today"), "Nach Abtauung", "orange"),
        (sensor("switch_today"), "Umschaltung", "grey"),
    )
    supply = (
        (source(CONF_SUPPLY), "Vorlauf Ist", "red"),
        (source(CONF_SUPPLY_CALC), "Vorlauf Soll", "orange"),
        (source(CONF_RETURN), "Rücklauf", "blue"),
    )
    frequency = (
        (source(CONF_FREQUENCY), "Ist", "green"),
        (source(CONF_FREQUENCY_REQUESTED), "Soll", "amber"),
    )

    def long_term(days: int, period: str) -> list[Card | None]:
        """Build the statistics graphs for one time span."""
        unit = "Tag" if period == "day" else "Monat"
        return [
            _statistics_many(
                f"Vorlauf Ist und Soll, Rücklauf (Ø pro {unit})",
                supply,
                days=days,
                period=period,
                stat_types=["mean"],
            ),
            _statistics_many(
                f"Verdichterfrequenz (Ø und Max pro {unit})",
                ((source(CONF_FREQUENCY), "Frequenz", "green"),),
                days=days,
                period=period,
                stat_types=["mean", "max"],
            ),
            _statistics_many(
                f"Starts nach Art (pro {unit})",
                kinds,
                days=days,
                period=period,
                stat_types=["change"],
                chart_type="bar",
            ),
            _statistics_many(
                f"Abtauungen (pro {unit})",
                ((sensor("defrosts_today"), "Abtauungen", "light-blue"),),
                days=days,
                period=period,
                stat_types=["change"],
                chart_type="bar",
            ),
            _statistics_many(
                f"Laufzeit pro Kaltstart (Ø 14 Tage, je {unit})",
                ((sensor("runtime_per_start"), "Laufzeit pro Kaltstart", "green"),),
                days=days,
                period=period,
                stat_types=["mean"],
            ),
            _statistics_many(
                f"Strom (pro {unit})",
                ((sensor("energy_today"), "Strom", "amber"),),
                days=days,
                period=period,
                stat_types=["change"],
                chart_type="bar",
            ),
            _statistics_many(
                f"Außentemperatur (Ø pro {unit})",
                ((source(CONF_OUTDOOR), "Außen", "teal"),),
                days=days,
                period=period,
                stat_types=["mean", "min", "max"],
            ),
        ]

    history_view = [
        _section(
            [
                _heading("Heute", "mdi:calendar-today", "title"),
                _history("Vorlauf Ist und Soll, Rücklauf (24 h)", 24, *supply),
                _history("Verdichterfrequenz Ist und Soll (24 h)", 24, *frequency),
                _history(
                    "Gradminuten und Startwert (24 h)",
                    24,
                    (sensor("degree_minutes"), "Gradminuten", "blue"),
                    (source(CONF_START_VALUE), "Startwert", "red"),
                ),
                _history(
                    "Starts nach Art (48 h)",
                    48,
                    *kinds,
                    (source(CONF_DEFROST), "Abtauung", "light-blue"),
                ),
                _history(
                    "Durchfluss und Pumpe (24 h)",
                    24,
                    (source(CONF_FLOW), "Durchfluss BF1 (l/min)", "cyan"),
                    (source(CONF_PUMP_SPEED), "Pumpe GP1 (%)", "grey"),
                ),
                _history(
                    "Warmwasser (48 h)",
                    48,
                    (source(CONF_HOT_WATER_TOP), "Oben (BT7)", "red"),
                    (source(CONF_HOT_WATER_CHARGING), "Laden (BT6)", "orange"),
                ),
                _history(
                    "Raum und außen (48 h)",
                    48,
                    (source(CONF_ROOM), "Raum", "deep-orange"),
                    (source(CONF_OUTDOOR), "Außen", "teal"),
                ),
            ]
        ),
        _section(
            [
                _heading("Langzeit: 30 Tage", "mdi:calendar-month", "title"),
                *long_term(30, "day"),
            ]
        ),
        _section(
            [
                _heading("Langzeit: 12 Monate", "mdi:calendar-range", "title"),
                *long_term(365, "month"),
            ]
        ),
    ]

    summary = sensor("summary")
    overview = [
        _section(
            [
                _heading("Auf einen Blick", "mdi:heat-pump", "title"),
                _template(summary, SUMMARY),
                _tile(
                    own(Platform.SWITCH, "automation"),
                    "Automatik",
                    12,
                    icon="mdi:robot",
                    color="green",
                    features=[{"type": "toggle"}],
                ),
                _tile(
                    own(Platform.SELECT, "pause"),
                    "Pause",
                    12,
                    features=[{"type": "select-options"}],
                ),
                _tile(source(CONF_ROOM), "Im Haus", color="deep-orange"),
                _tile(source(CONF_OUTDOOR), "Draußen", color="teal"),
                _tile(sensor("energy_today"), "Strom heute", color="amber"),
                _tile(sensor("cold_today"), "Kaltstarts heute", color="blue"),
                _tile(sensor("defrosts_today"), "Abtauungen heute", color="light-blue"),
                _tile(source(CONF_HOT_WATER_TOP), "Warmwasser", color="red"),
                _tile(source(CONF_ALARM), "Alarm", color="red"),
            ]
        ),
        _section(
            [
                _heading("Wie gut läuft sie?", "mdi:clipboard-check-outline", "title"),
                _template(summary, CHECKS),
            ]
        ),
        _section(
            [
                _heading("Kurz erklärt", "mdi:help-circle-outline", "title"),
                # A card with a frame: a block of notes alone would be left out.
                {
                    "type": "markdown",
                    "content": EXPLAINED,
                    "grid_options": {"columns": "full"},
                },
            ]
        ),
    ]

    return {
        "views": [
            {
                "title": "Übersicht",
                "path": "uebersicht",
                "type": "sections",
                "max_columns": 3,
                "sections": [section for section in overview if section is not None],
            },
            {
                "title": "Details",
                "path": "details",
                "type": "sections",
                "max_columns": 3,
                "sections": [
                    section
                    for section in (
                        control,
                        compressor,
                        starts,
                        hot_water,
                        efficiency,
                        safety,
                    )
                    if section is not None
                ],
            },
            {
                "title": "Verlauf",
                "path": "verlauf",
                "type": "sections",
                "max_columns": 3,
                "sections": [
                    section for section in history_view if section is not None
                ],
            },
        ]
    }
