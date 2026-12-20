"""Builds the dashboard from the configured and the own entities."""

from __future__ import annotations

from typing import Any

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

from .const import (
    CONF_ADD_HEAT,
    CONF_DEFROST,
    CONF_DEGREE_MINUTES,
    CONF_ENERGY,
    CONF_FLOW,
    CONF_FREQUENCY,
    CONF_FREQUENCY_REQUESTED,
    CONF_HEAT_OUTPUT,
    CONF_HYSTERESIS,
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


def _section(*blocks: list[Card | None]) -> Card | None:
    """Build a section. Blocks that only hold a heading are left out."""
    cards: list[Card] = []
    for block in blocks:
        present = [card for card in block if card is not None]
        if any(card["type"] != "heading" for card in present):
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
Herstellerangaben (Starts und Laufzeit). Sie gelten für typische Häuser. \
Dein Haus kann davon abweichen. Im Winter liegt die Arbeitszahl unter dem \
Jahresmittel.</small>
"""

EXPLAINED = """\
**Was macht die Automatik?** Die Wärmepumpe springt nicht bei jedem kleinen \
Wärmebedarf an. Sie sammelt den Bedarf erst, ähnlich wie in einem Sparschwein. \
Ist genug zusammengekommen, startet sie. Die Automatik stellt ein, wie viel sie \
sammelt: bei mildem Wetter mehr, bei Kälte weniger.

**Warum das Ganze?** Jeder Start belastet die Wärmepumpe. Weniger und dafür \
längere Läufe schonen sie und sparen oft Strom.

**Was muss ich tun?** Meistens nichts. Bei 🟡 oder 🔴 steht oben, was los ist. \
Die Wärmepumpe heizt in jedem Fall weiter, auch wenn die Automatik aus ist.

**Mehr Zahlen?** Oben auf „Details“ tippen. Dort sind alle Messwerte und \
Einstellungen für Fachleute.
"""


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
            _statistics(
                "Strom pro Tag (14 Tage)",
                sensor("energy_today"),
                days=14,
                stat_types=["max"],
            ),
            _history(
                "Raum und außen (48 h)",
                48,
                (source(CONF_ROOM), "Raum", "deep-orange"),
                (source(CONF_OUTDOOR), "Außen", "teal"),
            ),
        ],
        [
            _heading("Verdichterfrequenz", "mdi:sine-wave", "title"),
            _tile(source(CONF_FREQUENCY), "Frequenz aktuell", color="green"),
            _tile(sensor("frequency_max"), "Maximum (24 h)", color="red"),
            _tile(sensor("frequency_mean"), "Ø Betrieb (24 h)", color="green"),
            _tile(sensor("runtime_today"), "Laufzeit heute", color="green"),
            _tile(sensor("share_low"), "Bis 30 Hz heute", color="blue"),
            _tile(sensor("share_peak"), "Über 50 Hz heute", color="red"),
        ],
        [
            _heading("Über 75 Hz heute", "mdi:speedometer"),
            _tile(sensor("very_high_heating_today"), "Heizung", color="deep-orange"),
            _tile(sensor("very_high_hot_water_today"), "Warmwasser", color="amber"),
            _history(
                "Über 75 Hz (48 h)",
                48,
                (own(Platform.BINARY_SENSOR, "very_high_heating"), "Heizung", None),
                (
                    own(Platform.BINARY_SENSOR, "very_high_hot_water"),
                    "Warmwasser",
                    None,
                ),
            ),
        ],
        [
            _history(
                "Verdichterfrequenz (24 h)",
                24,
                (source(CONF_FREQUENCY), "Ist", None),
                (source(CONF_FREQUENCY_REQUESTED), "Soll", None),
            ),
            _statistics(
                "Verdichterfrequenz pro Tag (14 Tage, Ø und Max)",
                source(CONF_FREQUENCY),
                days=14,
                stat_types=["mean", "max"],
                chart_type="line",
            ),
        ],
        [
            _heading("Heizkreis", "mdi:water-pump"),
            _tile(
                source(CONF_FLOW),
                "Durchfluss BF1",
                icon="mdi:waves-arrow-right",
                color="cyan",
            ),
            _tile(
                source(CONF_PUMP_SPEED), "Pumpe GP1 (%)", icon="mdi:pump", color="cyan"
            ),
            _tile(source(CONF_SUPPLY), "Vorlauf BT2", color="red"),
            _tile(source(CONF_RETURN), "Rücklauf BT3", color="blue"),
            _history(
                "Durchfluss und Pumpe (24 h)",
                24,
                (source(CONF_FLOW), "Durchfluss BF1 (l/min)", "cyan"),
                (source(CONF_PUMP_SPEED), "Pumpe GP1 (%)", "grey"),
            ),
            _history(
                "Vor- und Rücklauf (24 h)",
                24,
                (source(CONF_SUPPLY), "Vorlauf", "red"),
                (source(CONF_RETURN), "Rücklauf", "blue"),
                (source(CONF_SUPPLY_CALC), "Vorlauf-Soll", "orange"),
            ),
        ],
    )

    starts = _section(
        [
            _heading("Verdichterstarts", "mdi:counter", "title"),
            _tile(sensor("starts_today"), "Heute", color="orange"),
            _tile(sensor("starts_week"), "Diese Woche", color="orange"),
            _tile(sensor("starts_14_days"), "14 Tage", color="orange"),
            _tile(sensor("starts_per_day"), "Ø pro Tag", color="orange"),
            _tile(source(CONF_NUMBER_OF_STARTS), "Gesamt", 12),
        ],
        [
            _heading("Art der Starts", "mdi:call-split"),
            _tile(sensor("cold_today"), "Kalt heute", color="blue"),
            _tile(sensor("cold_week"), "Kalt Woche", color="blue"),
            _tile(sensor("after_defrost_today"), "Abtauung heute", color="light-blue"),
            _tile(sensor("after_defrost_week"), "Abtauung Woche", color="light-blue"),
            _tile(sensor("switch_today"), "Wechsel heute", color="grey"),
            _tile(sensor("switch_week"), "Wechsel Woche", color="grey"),
            _history(
                "Starts nach Art (7 Tage)",
                168,
                (sensor("cold_today"), "Kalt", None),
                (sensor("after_defrost_today"), "Nach Abtauung", None),
                (sensor("switch_today"), "Wechsel", None),
            ),
        ],
        [
            _tile(
                sensor("limit_date"),
                f"Prognose: {entry.runtime_data.settings.starts_limit:,} Starts "
                "erreicht".replace(",", "."),
                "full",
                color="purple",
            ),
            _statistics(
                "Starts pro Tag (14 Tage)",
                sensor("starts_today"),
                days=14,
                stat_types=["change"],
            ),
            _statistics(
                "Starts pro Woche (8 Wochen)",
                sensor("starts_week"),
                days=56,
                stat_types=["change"],
                period="week",
            ),
            _history(
                "Starts gesamt (14 Tage)",
                336,
                (source(CONF_NUMBER_OF_STARTS), "Starts gesamt", None),
            ),
        ],
        [
            _heading("Abtauungen", "mdi:snowflake-melt", "title"),
            _tile(source(CONF_DEFROST), "Aktiv (1 = ja)", icon="mdi:snowflake-melt"),
            _tile(sensor("defrosts_today"), "Heute", color="light-blue"),
            _statistics(
                "Abtauungen pro Tag (14 Tage)",
                sensor("defrosts_today"),
                days=14,
                stat_types=["change"],
            ),
        ],
    )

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
                _tile(sensor("starts_today"), "Starts heute", color="orange"),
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
                _note(EXPLAINED),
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
                    for section in (control, compressor, starts)
                    if section is not None
                ],
            },
        ]
    }
