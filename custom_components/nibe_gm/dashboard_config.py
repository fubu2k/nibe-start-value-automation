"""Builds the dashboard from the configured and the own entities."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from homeassistant.components.sensor import ATTR_STATE_CLASS, SensorStateClass
from homeassistant.const import ATTR_RESTORED, STATE_ON, Platform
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
    CONF_COOLING_ACTIVE_START,
    CONF_COOLING_HOURS,
    CONF_COOLING_SUPPLY_CALC,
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
    DEW_POINT_MARGIN,
    DOMAIN,
)
from .coordinator import NibeGmConfigEntry
from .logic import Settings
from .ratings import CURVE_MENU
from .sensor import COOLING_SENSORS
from .texts import Texts

type Card = dict[str, Any]

# The source that each figure for cooling needs, by the key of its entity
COOLING_SOURCE_OF = {
    **{item.key: item.cooling_source for item in COOLING_BINARY},
    **{item.key: item.cooling_source for item in COOLING_SENSORS},
}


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
    rows = [
        {"entity": entity, "name": name, "color": color}
        for entity, name, color in entities
        if entity
    ]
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


def _minutes(value: float, t: Texts) -> str:
    """Write minutes as hours where it reads better."""
    if value < MINUTES_PER_HOUR:
        return t(f"{value:.0f} Minuten", f"{value:.0f} minutes")
    if value == MINUTES_PER_HOUR:
        return t("1 Stunde", "1 hour")
    hours = value / MINUTES_PER_HOUR
    return t(
        f"{t.number(hours, 0 if hours.is_integer() else 1)} Stunden",
        f"{t.number(hours, 0 if hours.is_integer() else 1)} hours",
    )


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


# A section across all columns of the page has 12 grid columns per page column.
PAGE_COLUMNS = 3
GRID_COLUMNS = 12
SMALL = 6


def _row(*cards: Card | None, per_row: int = SMALL) -> list[Card | None]:
    """Set the widths so that every row is filled to the edge.

    Small tiles sit six in a row on a computer and two in a row on a phone.
    If the number does not fit, the first ones get twice the width. Two full
    rows also fit a page with two columns, so they are preferred.
    """
    present = [card for card in cards if card is not None]
    total = PAGE_COLUMNS * GRID_COLUMNS
    size = total // per_row
    if len(present) == 1:
        widths: Sequence[int | str] = ["full"]
    else:
        missing = -len(present) % (2 * per_row if per_row == SMALL else per_row)
        if missing > len(present):
            missing = -len(present) % per_row
        if missing > len(present):
            widths = [total // len(present)] * len(present)
        else:
            rest = len(present) - missing
            if 2 * size > total // 2 and missing <= rest:
                # Only one wide card fits in a row, so a normal one follows it.
                widths = [2 * size, size] * missing + [size] * (rest - missing)
            else:
                widths = [2 * size] * missing + [size] * rest
    return [
        {**card, "grid_options": {**card.get("grid_options", {}), "columns": width}}
        for card, width in zip(present, widths, strict=True)
    ]


def _pairs(*tiles: Card | None) -> list[Card]:
    """Put two small tiles in a row. An odd last one takes the whole row."""
    present = [tile for tile in tiles if tile is not None]
    if len(present) % 2:
        present[-1] = {**present[-1], "grid_options": {"columns": GRID_COLUMNS}}
    return present


def _topic(heading: Card, *parts: Card | Sequence[Card | None] | None) -> Card | None:
    """Build a section over the whole width of the page for one topic."""
    cards: list[Card | None] = [heading]
    for part in parts:
        cards.extend([part] if part is None or isinstance(part, dict) else part)
    section = _section(cards)
    return section and {**section, "column_span": PAGE_COLUMNS}


CHART_ROWS = 5


# Widths of the first charts, by how many are left over after full rows of small ones.
# Every row is full on a page with three, two and one column: 24 and 12 share a row
# with three columns. With two, 24 takes a whole row and 12 shares one with 12.
FIRST_CHARTS: tuple[tuple[int | str, ...], ...] = (
    (),
    ("full",),
    ("full", "full"),
    ("full", "full", "full"),
    (24, 12, 12, 24),
    ("full", 24, 12, 12, 24),
)


def _charts(charts: Sequence[Card | None]) -> list[Card]:
    """Give charts the same height and fill every row to the edge."""
    present = [chart for chart in charts if chart is not None]
    first = FIRST_CHARTS[len(present) % SMALL]
    widths = [*first, *[GRID_COLUMNS] * (len(present) - len(first))]
    return [
        {**chart, "grid_options": {"columns": width, "rows": CHART_ROWS}}
        for chart, width in zip(present, widths, strict=True)
    ]


def _question(
    heading: Card, periods: Sequence[tuple[Card, Sequence[Card | None]]], *notes: Card
) -> Card | None:
    """Build a topic that answers one question with charts for several time spans.

    Time spans without charts are left out together with their heading.
    """
    cards: list[Card | None] = []
    for period, charts in periods:
        if present := _charts(charts):
            cards += [period, *present]
    return _topic(heading, cards, notes)


def _shown_if(card: Card, entity: str, *, on: bool) -> Card:
    """Show a card or a section only while an entity is on, or only while it is not.

    "Not on" includes unknown and unavailable, so one of the two always shows.
    """
    wanted = {"state": STATE_ON} if on else {"state_not": STATE_ON}
    return {
        **card,
        "visibility": [{"condition": "state", "entity": entity, **wanted}],
    }


def _has_mean(hass: HomeAssistant, registry: er.EntityRegistry, entity_id: str) -> bool:
    """Return if Home Assistant keeps long-term averages for an entity.

    Without a state class there are none, and the chart would stay empty. In
    myUplink this is the case for the water flow and the speed of the pump.
    """
    state = hass.states.get(entity_id)
    state_class = state.attributes.get(ATTR_STATE_CLASS) if state else None
    if state_class is None and (known := registry.async_get(entity_id)):
        # Right after a restart, the entity may not have a state yet.
        state_class = (known.capabilities or {}).get(ATTR_STATE_CLASS)
    return state_class == SensorStateClass.MEASUREMENT


def _view(title: str, path: str, *sections: Card | None) -> Card:
    """Build a page of the dashboard."""
    return {
        "title": title,
        "path": path,
        "type": "sections",
        "max_columns": PAGE_COLUMNS,
        "sections": [section for section in sections if section is not None],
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
## {{ {'good': '🟢 [[Alles gut||All good]]',
       'notice': '🟡 [[Bitte mal ansehen||Please have a look]]',
       'problem': '🔴 [[Bitte handeln||Action needed]]'}
      .get(level, '⚪ [[Noch keine Daten||No data yet]]') }}

{{ state_attr(entity, 'text') or '[[Die Werte erscheinen nach dem ersten Abruf.||\
The values appear after the first update.]]' }}
{% set text = state_attr(entity, 'text') or '' %}
{% set odd = (state_attr(entity, 'checks') or []) \
| selectattr('icon', 'in', ['⚠️', '❗']) | list %}
{% if odd %}
**{{ '[[Nebenbei:||By the way:]]' if level == 'good' \
else '[[Das weicht ab:||This is off:]]' }}**
{% for row in odd | sort(attribute='icon', reverse=true) %}
- {{ row.icon }} **{{ row.name }}: {{ row.value }}** · {{ row.guide }}\
{{ '. ' ~ row.hint if row.hint and row.hint not in text }}
{%- endfor %}
{% endif %}
"""

CHECKS = """\
{% set all = state_attr(entity, 'checks') or [] %}
{% set odd = ['❗', '⚠️'] %}
{% set rows = all | selectattr('icon', 'eq', odd[0]) | list \
+ all | selectattr('icon', 'eq', odd[1]) | list \
+ all | rejectattr('icon', 'in', odd) | list %}
{% if rows -%}
| [[Wert||Value]] | [[Bei dir||Yours]] | [[Richtwert||Guide value]] | |
|:--|--:|--:|:-:|
{% for row in rows -%}
| {{ row.name }} | {{ row.value }} | {{ row.guide }} | {{ row.icon }} |
{% endfor %}
✅ [[passt||fine]] · ⚠️ [[weicht etwas ab||slightly off]] · \
❗ [[weicht deutlich ab||clearly off]]
{%- else -%}
[[Noch keine Werte. Sie erscheinen nach einigen Stunden Betrieb.||\
No values yet. They appear after a few hours of operation.]]
{%- endif %}
"""

SOURCES = """\
[[Wärmepumpe: {{ state_attr(entity, 'pump_type') }}. \
Richtwerte: Umweltbundesamt (Heizenergie je Grad), \
{{ state_attr(entity, 'cop_source') }} (Arbeitszahl), \
Fraunhofer ISE (Starts pro Jahr, gemessen in Bestandshäusern), \
Leitfaden Hydraulik des Bundesverbands Wärmepumpe BWP (Spreizung 5 bis 7 K \
bei viel Leistung), NIBE (Mindestdurchfluss aus dem F2040-Installateurhandbuch \
IHB 231846-8, Abtauung, Heizstab). Sie gelten für typische Häuser, dein Haus \
kann abweichen. \
Eigene Zielwerte, fest: höchstens 12 Kaltstarts pro Tag und die Grenze von \
10 Minuten je Lauf. \
Eigene Zielwerte, die du ändern kannst: Laufzeit je Kaltstart, Warmwasser \
(Standard 38 °C) und Legionellenschutz (Standard alle 14 Tage). \
Weitere eigene Werte: Zahl der Abtauungen bei mildem Wetter \
(über +7 °C), Anteil langer Abtauungen, Raumtemperaturen, Spreizung bei wenig \
Leistung, Warngrenzen 3 und 8 K, Abstand zum Heizstab (300 und 100 GM) und die \
Grenze zwischen wenig und viel Leistung. \
Die Arbeitszahl ist eine Schätzung aus den Werten der Wärmepumpe. Sie wird nur \
mit früheren Monaten bei gleicher Außentemperatur verglichen.||\
Heat pump: {{ state_attr(entity, 'pump_type') }}. \
Guide values: German Environment Agency UBA (heating energy per degree), \
{{ state_attr(entity, 'cop_source') }} (performance factor), \
Fraunhofer ISE (starts per year, measured in existing houses), \
hydraulics guide of the German Heat Pump Association BWP (supply minus return 5 to \
7 K at high output), NIBE (minimum flow from the F2040 installer manual \
IHB 231846-8, defrost, additional heat). They are for typical houses, yours can \
differ. \
Our own targets, fixed: at most 12 cold starts per day and the limit of 10 minutes \
per run. \
Our own targets that you can change: runtime per cold start, hot water (default \
38 °C) and legionella protection (default every 14 days). \
More values of our own: number of defrosts in mild weather \
(above +7 °C), share of long defrosts, room temperatures, supply minus return at \
low output, the warning limits 3 and 8 K, the margin to the additional heat (300 \
and 100 DM) and the limit between low and high \
output. \
The performance factor is an estimate from the readings of the heat pump. It is \
only compared with earlier months at the same outdoor temperature.]]
"""

EXPLAINED = """\
[[**Was macht die Automatik?** Die Wärmepumpe springt nicht bei jedem kleinen \
Wärmebedarf an. Sie rechnet aus, wie warm das Heizwasser sein soll. Ist es \
kälter, sammelt sie jede Minute Minuspunkte, ähnlich wie Münzen in einem \
Sparschwein. Sind genug zusammen, startet sie. Die Automatik stellt ein, wie \
viele es sein müssen: bei mildem Wetter mehr, bei Kälte weniger.

**Warum das Ganze?** Jeder Start belastet die Wärmepumpe. Weniger und dafür \
längere Läufe schonen sie und sparen oft Strom.

**Warum ändert sie so selten etwas?** Die Wärmepumpe merkt sich den Wert in \
einem Speicher, der sich mit jedem Schreiben ein wenig abnutzt. Deshalb ändert \
die Automatik höchstens zweimal am Tag etwas, meist viel seltener.

**Was muss ich tun?** Meistens nichts. Bei 🟡 oder 🔴 steht oben, was los ist. \
Die Wärmepumpe heizt in jedem Fall weiter, auch wenn die Automatik aus ist.

**Mehr Zahlen?** Oben auf „Details“ tippen. Dort sind alle Messwerte \
für Fachleute. Unter „Einstellungen“ änderst du Grenzen und Zeiten.||\
**What does the automation do?** A heat pump does not start for every small bit \
of heat the house needs. It works out how warm the heating water should be. If the \
water is colder, it collects minus points every minute, a bit like coins in a \
piggy bank. Once there are enough, it starts. The automation sets how many it \
takes: more in mild weather, fewer when it is cold.

**Why?** Every start puts strain on the heat pump. Fewer but longer runs are \
easier on it and often save electricity.

**Why does it change something so rarely?** The heat pump keeps the value in a \
memory that wears out a little with every write. That is why the automation \
changes something at most twice a day, and usually much less often.

**What do I have to do?** Usually nothing. If you see 🟡 or 🔴, the text at the \
top tells you why. The heat pump keeps heating in any case, even when the \
automation is off.

**More numbers?** Tap “Details” at the top. There you find all \
readings for experts. Under “Settings” you change thresholds and times.]]"""


MONTHS = (
    "{%- set rows = (state_attr(entity, 'months') or [])[:13] -%}\n"
    "{% if rows -%}\n"
    "[[**Heizstrom pro Heizgradtag** (je kälter der Monat, desto mehr Heizgradtage)||"
    "**Heating electricity per degree day** (the colder the month, the more degree "
    "days)]]"
    "\n\n"
    "| [[Monat | Heizstrom kWh | Heizgradtage||"
    "Month | Heating kWh | Degree days]] | kWh/Kd |\n"
    "|:--|--:|--:|--:|\n"
    "{% for row in rows -%}\n"
    "{% if row.days -%}\n"
    "| {{ row.month }} | {{ show(row.heating_kwh, 0) }} "
    "| {{ show(row.degree_days, 0) }} | {{ show(row.kwh_per_kd, 2) }} |\n"
    "{% else -%}\n"
    "| {{ row.month }} | – | – | – |\n"
    "{% endif -%}\n"
    "{% endfor %}\n"
    "[[**Arbeitszahl je Monat** (Schätzung, für Trends)||"
    "**Performance factor per month** (estimate, for trends)]]\n\n"
    "| [[Monat | Heizen | Warmwasser | gesamt||"
    "Month | Heating | Hot water | Total]] |\n"
    "|:--|--:|--:|--:|\n"
    "{% for row in rows -%}\n"
    "| {{ row.month }} | {{ show(row.cop_heating) }} | {{ show(row.cop_hot_water) }} "
    "| {{ show(row.cop_total) }} |\n"
    "{% endfor %}\n"
    "{%- else -%}\n"
    "[[Noch keine vollständigen Tage. Die Tabelle füllt sich ab morgen.||"
    "No complete days yet. The table starts to fill tomorrow.]]\n"
    "{%- endif %}\n"
)

COP_BANDS = (
    "{%- set rows = state_attr(entity, 'cop_bands') or [] -%}\n"
    "{% if rows -%}\n"
    "[[**Arbeitszahl je Außentemperatur** (Schätzung, alle Monate)||"
    "**Performance factor by outdoor temperature** (estimate, all months)]]\n\n"
    "| [[außen °C | Heizen | Warmwasser||Outdoor °C | Heating | Hot water]] |\n"
    "|:--|--:|--:|\n"
    "{% for row in rows -%}\n"
    "| {{ row.from }} [[bis||to]] {{ row.to }} | {{ show(row.cop_heating) }} "
    "| {{ show(row.cop_hot_water) }} |\n"
    "{% endfor %}\n"
    "{%- else -%}\n"
    "[[Noch keine Arbeitszahlen erfasst.||No performance factors recorded yet.]]\n"
    "{%- endif %}\n"
)

DEFROST_BANDS = (
    "{%- set rows = state_attr(entity, 'defrost_bands') or [] -%}\n"
    "{% if rows -%}\n"
    "[[**Abtauungen je Außentemperatur** (14 Tage)||"
    "**Defrosts by outdoor temperature** (14 days)]]\n\n"
    "| [[außen °C | pro Tag | Ø Dauer ca. min | Tage||"
    "Outdoor °C | per day | Ø length approx. min | Days]] |\n"
    "|:--|--:|--:|--:|\n"
    "{% for row in rows -%}\n"
    "| {{ row.from }} [[bis||to]] {{ row.to }} | {{ show(row.per_day) }} "
    "| {{ show(row.duration_min, 0) }} | {{ show(row.days) }} |\n"
    "{% endfor %}\n"
    "{%- else -%}\n"
    "[[Noch keine Abtauungen erfasst.||No defrosts recorded yet.]]\n"
    "{%- endif %}\n"
)

CHANGES = (
    "{%- set rows = (state_attr(entity, 'changes') or [])[:30] -%}\n"
    "{% if rows -%}\n"
    "| [[Zeit | von | auf | außen °C||Time | from | to | Outdoor °C]] | |\n"
    "|:--|--:|--:|--:|:-:|\n"
    "{% for row in rows -%}\n"
    "| {{ as_timestamp(row.time) | "
    "timestamp_custom('[[%d.%m.||%d %b]] %H:%M') }} "
    "| {{ row['from'] }} | **{{ row.to }}** "
    "| {{ show(row.outdoor) }}{{ ' ([[Prognose||forecast]])' if row.forecast }} "
    "| {{ {'changed': '✅', 'not_confirmed': '❗'}.get(row.result, '⏳') }} |\n"
    "{% endfor %}\n"
    "✅ [[bestätigt||confirmed]] · ❗ [[nicht bestätigt||not confirmed]] · "
    "⏳ [[läuft||running]]\n"
    "{%- else -%}\n"
    "[[Noch keine Änderung geschrieben.||No change written yet.]]\n"
    "{%- endif %}\n"
)


ROOMS_NOTE = """\
[[Damit vergleicht die Übersicht, ob es zu warm oder zu kühl ist. An der \
Wärmepumpe ändert sich dadurch nichts. Ohne Referenzraum zählt nur \
die Raumtemperatur, üblich ist der Raumsensor der Wärmepumpe (BT50).||\
The overview uses them to tell whether it is too warm or too cool. They do not \
change anything on the heat pump. Without a \
reference room, only the room temperature counts, usually the room sensor of the \
heat pump (BT50).]]

[[**Was ist der Referenzraum?** Freiwillig: Wähle den Raum, der am wärmsten sein \
soll und bei ganz offenen Ventilen als Erster zu kühl wird. Oft ist das das Bad. \
Reicht die Wärme dort, reicht sie meist auch in den anderen Räumen. Der Raum wird \
nur angezeigt und ändert nichts an der Wärmepumpe. Es ist nicht der Raum, der \
gerade am wärmsten ist. Sonne, Ofen oder viele Geräte verfälschen den Wert.||\
**What is the reference room?** Optional: choose the room that should be the \
warmest and that gets too cool first when all valves are fully open. Often this is \
the bathroom. If it is warm enough there, it is usually warm enough in the other \
rooms too. The room is only shown and does not change anything on the heat pump. \
It is not the room that happens to be the warmest right now. Sun, a stove or many \
devices distort the reading.]]

[[**Anderen Sensor wählen:** \
[Integration öffnen](/config/integrations/integration/nibe_gm), dann Zahnrad → \
„Quellen, Auswertung und Wetterprognose“.||**Choose another sensor:** \
[open the integration](/config/integrations/integration/nibe_gm), then the gear \
icon → “Sources, evaluation and weather forecast”.]]
"""

# The numbers follow the sliders, so the example always fits the own settings.
ZONES_NOTE = """\
{%- macro n(x) -%}{{ x | round(2) | string | regex_replace('[.]0$', '') \
| replace('.', '[[,||.]]') | replace('-', '−') }}{%- endmacro -%}
{%- macro run(x) -%}{%- if above %}, [[geschätzt||estimated]] \
{{ (x | abs / above / 5) | round(0) | int * 5 }} [[Minuten pro Lauf||minutes per run]]\
{%- endif -%}{%- endmacro -%}
[[**Was sind die drei Zonen?** Je nachdem, wie kalt es draußen ist, passt ein \
anderer Startwert. Es zählt der Schnitt der letzten 6 Stunden. Ist die \
Wetterprognose an und kälter, zählt sie. Bei dir gilt:

- **Mild** (über {{ n(high) }} °C): Startwert {{ n(warm) }}{{ run(warm) }}
- **Übergang** (dazwischen, weder mild noch kalt): Startwert {{ n(mild) }}\
{{ run(mild) }}
- **Kalt** (unter {{ n(low) }} °C): Startwert {{ n(cold) }}{{ run(cold) }}
{% if above %}
**Woher kommt die Laufzeit?** Das ist eine grobe Schätzung für das Wetter der \
letzten 7 Tage und nur fürs Heizen, ohne Warmwasser. Beim Heizen ist das Wasser \
im Schnitt {{ n(above) }} Grad wärmer als nötig. So lange dauert es, bis die \
Minuspunkte wieder auf null sind. Bei Kälte laufen alle drei Werte länger.
{% endif %}

**Was ist der Startwert?** Die Wärmepumpe rechnet aus, wie warm das Heizwasser \
sein soll. Ist es kälter, zählt sie jede Minute Minuspunkte, die Gradminuten. Ist \
es wärmer, geht es wieder Richtung null. Beim Startwert springt der Verdichter \
an. Je weiter der Startwert von 0 weg ist, desto länger wartet die Wärmepumpe. \
Dafür springt sie seltener an und läuft länger am Stück. Das schont sie. Bei \
Kälte wartet sie kürzer, damit es im Haus nicht zu kühl wird.

**Was sind die Grenzen?** Das sind die Außentemperaturen, bei denen die \
Automatik in die nächste Zone wechselt.

**Wofür ist der Puffer?** Liegt die Temperatur genau an einer Grenze, würde die \
Automatik ständig hin und her wechseln. Der Puffer verhindert das. Beispiel \
{{ n(high) }} °C: Von Mild zu Übergang geht es erst bei {{ n(high - buffer) }} °C, \
zurück erst bei {{ n(high + buffer) }} °C.

**Was passiert, wenn ich einen Regler schiebe?** An der Wärmepumpe erst einmal \
nichts. Die Automatik \
stellt den neuen Wert in den nächsten Stunden ein.||\
**What are the three zones?** Depending on how cold it is outside, a different \
start value fits. The average of the last 6 hours counts. If the weather \
forecast is on and colder, the forecast counts. Your settings:

- **Mild** (above {{ n(high) }} °C): start value {{ n(warm) }}{{ run(warm) }}
- **Transition** (in between, neither mild nor cold): start value {{ n(mild) }}\
{{ run(mild) }}
- **Cold** (below {{ n(low) }} °C): start value {{ n(cold) }}{{ run(cold) }}
{% if above %}
**Where does the runtime come from?** It is a rough estimate for the weather of the \
last 7 days and only for heating, without hot water. While heating, the water is \
{{ n(above) }} degrees warmer than needed on average. That is how long it takes until \
the minus points are back at zero. In cold weather, all three values run longer.
{% endif %}

**What is the start value?** The heat pump works out how warm the heating water \
should be. If the water is colder, it counts minus points every minute, the \
degree minutes. If it is warmer, the count goes back toward zero. At the start \
value, the compressor starts. The further the start value is from 0, the longer \
the heat pump waits. In \
return it starts less often and runs longer each time, which is easier on it. In \
cold weather it waits less, so that the house does not get too cool.

**What are the thresholds?** The outdoor temperatures at which the automation \
moves on to the next zone.

**What is the buffer for?** If the temperature is right at a threshold, the \
automation would keep switching back and forth. The buffer prevents that. \
Example {{ n(high) }} °C: it goes from mild to transition only at \
{{ n(high - buffer) }} °C, and back only at {{ n(high + buffer) }} °C.

**What happens when I move a slider?** Nothing on the heat pump at first. The \
automation sets the new value within the next hours.]]"""


def _zones_note(own: Callable[[Platform, str], str | None], settings: Settings) -> str:
    """Explain the zones with the current position of the sliders."""
    values = {
        "warm": (CONF_STAGE_WARM, settings.stages[0]),
        "mild": (CONF_STAGE_MILD, settings.stages[1]),
        "cold": (CONF_STAGE_COLD, settings.stages[2]),
        "high": (CONF_T_HIGH, settings.thresholds[0]),
        "low": (CONF_T_LOW, settings.thresholds[1]),
        "buffer": (CONF_HYSTERESIS, settings.hysteresis),
    }
    lines = [
        f"{{%- set {name} = states('{own(Platform.NUMBER, key)}') | float({now}) -%}}"
        for name, (key, now) in values.items()
    ]
    target = own(Platform.SENSOR, "target")
    lines.append(f"{{%- set above = state_attr('{target}', 'supply_above_target') -%}}")
    return "\n".join(lines) + ZONES_NOTE


COMPARE_NOTE = """\
{% set text = state_attr(entity, 'test') %}
{% if text %}{{ text }}

{% endif %}
[[**Wozu ein Vergleich?** Du willst wissen, ob ein anderer Startwert besser zu \
deinem Haus passt. Dafür müssen beide Werte beim selben Wetter laufen. Hier \
wechseln sie sich jede Woche ab, der Vergleichswert ist zuerst dran.

**So geht es:** Stell den Vergleichswert ein. Wähle dann oben, welche Zone du \
testen willst, am besten die, die gerade gilt. Der Vergleichswert muss zwischen \
die Startwerte der Nachbarzonen passen. Die Automatik muss eingeschaltet sein.

**Was kostet das?** Höchstens einen zusätzlichen Schreibvorgang pro Woche und \
einen am Ende. Der Vergleich endet von selbst, spätestens nach 8 Wochen. Danach \
gilt wieder dein normaler Startwert. Alle Sicherheitsprüfungen gelten weiter.||\
**Why compare?** You want to know whether another start value suits your house \
better. For that, both values have to run in the same weather. Here they take \
turns every week, the second value goes first.

**How it works:** Set the second value. Then choose above which zone you want to \
test, best the one that applies now. The second value has to fit between the start \
values of the neighboring zones. The automation has to be on.

**What does it cost?** At most one additional write per week and one at the end. \
The comparison ends by itself, after 8 weeks at the latest. Then your normal start \
value applies again. All safety checks still apply.]]
"""

SCHEDULE_NOTE = """\
[[**Wann ändert die Automatik etwas?** Sie vergleicht jede Minute, ob ein anderer \
Startwert besser zum Wetter passt. Bleibt das {settle} Stunden lang so, stellt sie \
ihn ein. Wird gerade Warmwasser gemacht oder taut die Wärmepumpe ab, wartet sie, \
bis das vorbei ist. Steht oben „Unbekannt“, ist gerade nichts zu ändern.

**Warum nicht sofort?** Den Startwert speichert die Wärmepumpe dauerhaft in einem \
Speicherbaustein (EEPROM). Der hält nur eine begrenzte Zahl von Schreibvorgängen \
aus, ähnlich wie ein Radiergummi, der sich mit jedem Mal abnutzt. NIBE nennt \
öffentlich keine Grenze. Vorsichtshalber ändert die Automatik den Wert nur \
selten. Ist der Baustein verbraucht, muss meist die Steuerplatine getauscht \
werden.

**Was macht die Sperrzeit?** Nach jedem Schreiben wartet die Automatik \
mindestens so lange, bevor sie wieder schreiben darf. So sind es nie mehr als \
zwei Änderungen in 24 Stunden, meist viel weniger.||\
**When does the automation change something?** Every minute it compares whether \
another start value fits the weather better. If that stays the same for {settle} \
hours, it sets the new value. While hot water is being made or a defrost is \
running, it waits until that is over. If it says “Unknown” above, nothing has to \
change right now.

**Why not right away?** The heat pump stores the start value permanently in a \
memory chip (EEPROM). The chip only lasts for a limited number of writes, a bit \
like an eraser that gets smaller every time you use it. NIBE does not publish a \
limit. As a precaution, the automation changes the value only rarely. If the chip \
is worn out, the control board usually has to be replaced.

**What does the lock do?** After every write, the automation waits at least this \
long before it may write again. So there are never more than two changes within 24 \
hours, and usually far fewer.]]"""


def _with_macro(entity: str | None, template: str, t: Texts) -> Card | None:
    """Build a markdown card with the number format macro."""
    return _template(entity, _MACRO + template, t)


def _template(entity: str | None, template: str, t: Texts) -> Card | None:
    """Build a markdown card that reads one of the own sensors."""
    if entity is None:
        return None
    return {
        "type": "markdown",
        "content": t.template(f"{{% set entity = '{entity}' %}}\n{template}"),
        "grid_options": {"columns": "full"},
    }


# (header, alignment, template) of the table columns
_COLUMN = tuple[str, str, str]
_START = ("[[Startwert||Start value]]", "---:", "**{{ row.start_value }}**")
_STARTS = ("[[Starts/Tag||Starts/day]]", "---:", "{{ show(row.starts_per_day) }}")
_RUNTIME = ("[[min/Start||min/start]]", "---:", "{{ show(row.runtime_per_start, 0) }}")
_OUTDOOR = ("[[außen||outdoor]] °C", "---:", "{{ show(row.outdoor) }}")
_DAYS = ("[[Tage||Days]]", "---:", "{{ show(row.days) }}")
_BAND = ("[[außen||outdoor]] °C", ":--", "{{ row.from }} [[bis||to]] {{ row.to }}")
_KWH = ("[[kWh/Tag||kWh/day]]", "---:", "{{ show(row.kwh_per_day) }}")
_COP = ("[[AZ||PF]]", "---:", "{{ show(row.cop) }}")
_ROOM = ("[[Raum||Room]] °C", "---:", "{{ show(row.room) }}")
_ADD_HEAT = (
    "[[Heizstab min/Tag||Add. heat min/day]]",
    "---:",
    "{{ show(row.add_heat_min_per_day, 0) }}",
)
_ADD_HEAT_KWH = (
    "[[Heizstab kWh/Tag||Add. heat kWh/day]]",
    "---:",
    "{{ show(row.add_heat_kwh_per_day) }}",
)
_GM_MIN = ("[[tiefste GM||lowest DM]]", "---:", "{{ show(row.gm_min, 0) }}")

_MACRO = """\
{%- macro show(value, digits=1) -%}
{%- if value is none -%}–
{%- elif digits == 0 -%}{{ value | round(0) | int }}
{%- else -%}{{ value | round(digits) | string | replace('.', '[[,||.]]') }}
{%- endif -%}
{%- endmacro -%}
"""


# Writes the state of a sensor with its unit, or a dash while it has none. If the
# user chose another unit for the sensor, the value keeps that one.
_VALUE_MACRO = """\
{%- macro value(id, digits, unit) -%}
{%- if not states(id) | is_number -%}–
{%- elif unit and state_attr(id, 'unit_of_measurement') != unit -%}
{{ show(states(id) | float, 2) }} {{ state_attr(id, 'unit_of_measurement') or '' }}
{%- else -%}{{ show(states(id) | float, digits) }}{{ ' ' ~ unit if unit }}
{%- endif -%}
{%- endmacro -%}
"""


def _markdown_table(rows: str, columns: list[_COLUMN]) -> str:
    """Build a markdown table as a Jinja loop over the given rows."""
    header = "| " + " | ".join(column[0] for column in columns) + " |"
    align = "|" + "|".join(column[1] for column in columns) + "|"
    line = "| " + " | ".join(column[2] for column in columns) + " |"
    return f"{header}\n{align}\n{{% for row in {rows} -%}}\n{line}\n{{% endfor %}}"


def _zone_tables(entity: str | None, sources: dict[str, str], t: Texts) -> list[Card]:
    """Build the tables per start value with the columns that have a source."""
    if entity is None:
        return []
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

    def card(title: str, rows: str, empty: str, *tables: list[_COLUMN]) -> Card:
        """Build a card with a title and one or more tables."""
        body = "\n\n&nbsp;\n\n".join(_markdown_table("rows", table) for table in tables)
        return {
            "type": "markdown",
            "content": t.template(
                f"{{% set entity = '{entity}' %}}\n{_MACRO}"
                f"{{%- set rows = state_attr(entity, '{rows}') or [] -%}}\n"
                f"**{title}**\n\n{{% if rows -%}}\n{body}\n"
                f"{{%- else -%}}\n{empty}\n{{%- endif -%}}"
            ),
        }

    no_data = (
        "[[Noch keine Daten. Gezählt wird nur in der Heizzeit.||"
        "No data yet. Only the heating season counts.]]"
    )
    tables = [[_START, _STARTS, _RUNTIME, _OUTDOOR, _DAYS]]
    cards = [
        card("[[Je Startwert||Per start value]]", "by_start_value", no_data, *tables)
    ]
    details = [[_START, *columns] for columns in (efficiency, safety) if columns]
    if details:
        cards.append(
            card(
                "[[Je Startwert: Effizienz und Heizstab||"
                "Per start value: efficiency and additional heat]]",
                "by_start_value",
                no_data,
                *details,
            )
        )
    cards.append(
        card(
            "[[Fairer Vergleich bei gleicher Außentemperatur||"
            "Fair comparison at the same outdoor temperature]]",
            "comparison",
            "[[Dafür müssen zwei Startwerte je einen Tag im selben "
            "Temperaturbereich gelaufen sein.||For this, two start values each "
            "have to run for one day in the same temperature range.]]",
            [_BAND, _START, _STARTS, _RUNTIME],
            *([[_BAND, _START, *main]] if main else []),
        )
    )
    return cards


@dataclass(frozen=True, slots=True, kw_only=True)
class _HistorySources:
    """Look up entities for the history page. All return None if there is none."""

    source: Callable[[str], str | None]
    sensor: Callable[[str], str | None]
    # A source entity, but only if Home Assistant keeps long-term averages for it
    averaged: Callable[[str], str | None]
    # A source for cooling, but only if it is turned on in myUplink
    cooling: Callable[[str], str | None]

    def sensor_if(self, key: str, *needed: str) -> str | None:
        """Return an own sensor if all sources that its value needs are there.

        Home Assistant creates the sensor for one source already. Without the
        others it never has a value, and its chart would stay empty.
        """
        if any(self.source(item) is None for item in needed):
            return None
        return self.sensor(key)


# One bar per hour over one day
PER_HOUR = (1, "hour")


def _day_heading(t: Texts) -> Card:
    """Build the heading of the last 24 hours."""
    return _heading(t("Letzte 24 Stunden", "Last 24 hours"), "mdi:calendar-today")


def _long_spans(t: Texts) -> tuple[tuple[Card, int, str], ...]:
    """Return heading, days and length of a step of the long-term statistics."""
    return (
        (
            _heading(
                t("Letzte 30 Tage (pro Tag)", "Last 30 days (per day)"),
                "mdi:calendar-month",
            ),
            30,
            "day",
        ),
        (
            _heading(
                t("Letzte 12 Monate (pro Monat)", "Last 12 months (per month)"),
                "mdi:calendar-range",
            ),
            365,
            "month",
        ),
    )


def _bars(
    title: str, days: int, period: str, *entities: tuple[str | None, str, str]
) -> Card | None:
    """Build bars that show how much a counter grew in each step."""
    return _statistics_many(
        title,
        entities,
        days=days,
        period=period,
        stat_types=["change"],
        chart_type="bar",
    )


def _lines(
    title: str,
    days: int,
    period: str,
    *entities: tuple[str | None, str, str],
    extra: Sequence[str] = (),
) -> Card | None:
    """Build lines with the average of each step."""
    return _statistics_many(
        title,
        entities,
        days=days,
        period=period,
        stat_types=["mean", *extra],
    )


def _warm_question(own: _HistorySources, t: Texts) -> Card | None:
    """Show the temperatures indoors and outdoors."""
    room_name = t("Raum", "Room")
    reference_name = t("Referenzraum", "Reference room")
    outdoor_name = t("Außen", "Outdoor")
    if own.source(CONF_ROOM) or own.source(CONF_REFERENCE_ROOM):
        warm_note = t(
            "Normal ist: Drinnen bleibt die Linie fast gerade, auch wenn es draußen "
            "kälter wird. Kurze Spitzen durch Sonne, Kochen oder Duschen sind "
            "harmlos.",
            "This is normal: indoors the line stays almost flat, even when it gets "
            "colder outside. Short peaks from sun, cooking or a shower are harmless.",
        )
    else:
        warm_note = t(
            "Hier siehst du, wie kalt es draußen ist. Wähle in den "
            "Einstellungen der Integration einen Raumsensor, dann siehst du auch, "
            "ob es drinnen gleichmäßig warm bleibt.",
            "Here you see how cold it is outside. Choose a room sensor in the "
            "settings of the integration, then you also see whether it stays evenly "
            "warm indoors.",
        )
    return _question(
        _heading(
            t("Ist es warm genug?", "Is it warm enough?"),
            "mdi:home-thermometer",
            "title",
        ),
        [
            (
                _day_heading(t),
                [
                    _history(
                        t("Temperaturen", "Temperatures"),
                        24,
                        (own.source(CONF_ROOM), room_name, "deep-orange"),
                        (
                            own.source(CONF_REFERENCE_ROOM),
                            reference_name,
                            "deep-purple",
                        ),
                        (own.source(CONF_OUTDOOR), outdoor_name, "teal"),
                    ),
                    _history(
                        t("Warmwasser", "Hot water"),
                        24,
                        (
                            own.source(CONF_HOT_WATER_TOP),
                            t("Oben (BT7)", "Top (BT7)"),
                            "red",
                        ),
                        (
                            own.source(CONF_HOT_WATER_CHARGING),
                            t("Laden (BT6)", "Charging (BT6)"),
                            "orange",
                        ),
                    ),
                ],
            ),
            *(
                (
                    heading,
                    [
                        _lines(
                            t("Raumtemperatur (Ø)", "Room temperature (Ø)"),
                            days,
                            period,
                            (own.averaged(CONF_ROOM), room_name, "deep-orange"),
                            (
                                own.averaged(CONF_REFERENCE_ROOM),
                                reference_name,
                                "deep-purple",
                            ),
                        ),
                        _lines(
                            t("Außentemperatur", "Outdoor temperature"),
                            days,
                            period,
                            (own.averaged(CONF_OUTDOOR), outdoor_name, "teal"),
                            extra=("min", "max"),
                        ),
                    ],
                )
                for heading, days, period in _long_spans(t)
            ),
        ],
        _note(warm_note),
    )


def _calm_question(own: _HistorySources, t: Texts) -> Card | None:
    """Show how the compressor runs, starts and defrosts."""
    kinds = (
        (own.sensor("cold_today"), t("Kalt", "Cold"), "blue"),
        (
            own.sensor("after_defrost_today"),
            t("Nach Abtauung", "After defrost"),
            "orange",
        ),
        (own.sensor("switch_today"), t("Umschaltung", "Switching"), "grey"),
    )
    melted = (own.sensor("defrosts_today"), t("Abtauungen", "Defrosts"), "light-blue")
    defrost_note = t(
        "Abtauungen bei feuchtem, kaltem Wetter sind normal.",
        "Defrosts in damp, cold weather are normal.",
    )
    return _question(
        _heading(
            t("Läuft sie ruhig?", "Does it run calmly?"), "mdi:sine-wave", "title"
        ),
        [
            (
                _day_heading(t),
                [
                    _history(
                        t("Verdichterfrequenz", "Compressor frequency"),
                        24,
                        (own.source(CONF_FREQUENCY), t("Ist", "Actual"), "green"),
                        (
                            own.source(CONF_FREQUENCY_REQUESTED),
                            t("Soll", "Requested"),
                            "amber",
                        ),
                    ),
                    _history(
                        t(
                            "Gradminuten und Startwert",
                            "Degree minutes and start value",
                        )
                        if own.sensor("degree_minutes")
                        else t("Startwert", "Start value"),
                        24,
                        (
                            own.sensor("degree_minutes"),
                            t("Gradminuten", "Degree minutes"),
                            "blue",
                        ),
                        (
                            own.source(CONF_START_VALUE),
                            t("Startwert", "Start value"),
                            "red",
                        ),
                    ),
                    _bars(
                        t("Starts nach Art (pro Stunde)", "Starts by type (per hour)"),
                        *PER_HOUR,
                        *kinds,
                    ),
                    _history(
                        t(
                            "Laufzeit pro Kaltstart (heute)",
                            "Runtime per cold start (today)",
                        ),
                        24,
                        (
                            own.sensor_if(
                                "runtime_per_start_today", CONF_NUMBER_OF_STARTS
                            ),
                            t("Laufzeit", "Runtime"),
                            "green",
                        ),
                    ),
                    _bars(
                        t("Abtauungen (pro Stunde)", "Defrosts (per hour)"),
                        *PER_HOUR,
                        melted,
                    ),
                ],
            ),
            *(
                (
                    heading,
                    [
                        _lines(
                            t(
                                "Verdichterfrequenz (Ø, Max)",
                                "Compressor frequency (Ø, max)",
                            ),
                            days,
                            period,
                            (
                                own.averaged(CONF_FREQUENCY),
                                t("Frequenz", "Frequency"),
                                "green",
                            ),
                            extra=("max",),
                        ),
                        _bars(
                            t("Starts nach Art", "Starts by type"), days, period, *kinds
                        ),
                        _lines(
                            t("Laufzeit pro Kaltstart", "Runtime per cold start"),
                            days,
                            period,
                            (
                                own.sensor_if(
                                    "runtime_per_start", CONF_NUMBER_OF_STARTS
                                ),
                                t("Laufzeit", "Runtime"),
                                "green",
                            ),
                        ),
                        _bars(t("Abtauungen", "Defrosts"), days, period, melted),
                    ],
                )
                for heading, days, period in _long_spans(t)
            ),
        ],
        _note(
            t(
                "Wenige breite Blöcke bei der Frequenz sind gut, viele schmale nicht. ",
                "A few wide blocks in the frequency chart are good, many narrow ones "
                "are not. ",
            )
            + defrost_note
            if own.source(CONF_FREQUENCY)
            else defrost_note
        ),
    )


def _electricity_question(own: _HistorySources, t: Texts) -> Card | None:
    """Show the electricity and what it is used for."""
    power = (
        (own.sensor("energy_today"), t("Gesamt", "Total"), "amber"),
        (
            own.sensor("hot_water_energy_today"),
            t("Davon Warmwasser", "Of this, hot water"),
            "red",
        ),
    )
    return _question(
        _heading(
            t("Wie viel Strom braucht sie?", "How much electricity does it need?"),
            "mdi:lightning-bolt",
            "title",
        ),
        [
            (
                _day_heading(t),
                [
                    _bars(
                        t("Strom (pro Stunde)", "Electricity (per hour)"),
                        *PER_HOUR,
                        *power,
                    ),
                    _history(
                        t(
                            "Arbeitszahl (heute, Schätzung)",
                            "Performance factor (today, estimate)",
                        ),
                        24,
                        (
                            own.sensor_if("cop_today", CONF_ENERGY),
                            t("Arbeitszahl", "Performance factor"),
                            "green",
                        ),
                    ),
                ],
            ),
            *(
                (
                    heading,
                    [
                        _bars(t("Strom", "Electricity"), days, period, *power),
                        _lines(
                            t(
                                "Arbeitszahl (Ø, Schätzung)",
                                "Performance factor (Ø, estimate)",
                            ),
                            days,
                            period,
                            (
                                own.sensor_if("cop_today", CONF_ENERGY),
                                t("Arbeitszahl", "Performance factor"),
                                "green",
                            ),
                        ),
                    ],
                )
                for heading, days, period in _long_spans(t)
            ),
        ],
        _note(
            t(
                "Normal ist: An kalten Tagen braucht die Wärmepumpe mehr Strom, und "
                "die Arbeitszahl (so viel Wärme wird aus 1 kWh Strom) sinkt. Im "
                "Sommer ist sie auch niedrig, weil dann fast nur Warmwasser gemacht "
                "wird.",
                "This is normal: on cold days the heat pump needs more electricity, "
                "and the performance factor (how much heat you get from 1 kWh of "
                "electricity) drops. In summer it is low too, because the heat pump "
                "then makes almost only hot water.",
            )
            if own.sensor_if("cop_today", CONF_ENERGY)
            else t(
                "An kalten Tagen braucht die Wärmepumpe mehr Strom, das ist normal.",
                "On cold days the heat pump needs more electricity, which is normal.",
            )
        ),
    )


def _heat_flow_question(own: _HistorySources, t: Texts) -> Card | None:
    """Show the heating water."""
    supply_name = t("Vorlauf Ist", "Supply now")
    target_name = t("Vorlauf Soll", "Supply target")
    return_name = t("Rücklauf", "Return")
    spread = (
        own.sensor_if("spread_today", CONF_FREQUENCY),
        t("Spreizung", "Supply − return"),
        "purple",
    )
    return _question(
        _heading(
            t("Fließt die Wärme gut?", "Does the heat flow well?"),
            "mdi:waves-arrow-right",
            "title",
        ),
        [
            (
                _day_heading(t),
                [
                    _history(
                        t("Vorlauf und Rücklauf", "Supply and return"),
                        24,
                        (own.source(CONF_SUPPLY), supply_name, "red"),
                        (own.source(CONF_SUPPLY_CALC), target_name, "orange"),
                        (own.source(CONF_RETURN), return_name, "blue"),
                    ),
                    _history(
                        t("Spreizung (Ø heute)", "Supply minus return (Ø today)"),
                        24,
                        spread,
                    ),
                    _history(
                        t("Durchfluss", "Flow"),
                        24,
                        (
                            own.source(CONF_FLOW),
                            t("Durchfluss BF1", "Flow BF1"),
                            "cyan",
                        ),
                    ),
                    _history(
                        t("Heizungspumpe", "Heating pump"),
                        24,
                        (
                            own.source(CONF_PUMP_SPEED),
                            t("Pumpe GP1", "Pump GP1"),
                            "grey",
                        ),
                    ),
                ],
            ),
            *(
                (
                    heading,
                    [
                        _lines(
                            t("Vorlauf und Rücklauf (Ø)", "Supply and return (Ø)"),
                            days,
                            period,
                            (own.averaged(CONF_SUPPLY), supply_name, "red"),
                            (own.averaged(CONF_SUPPLY_CALC), target_name, "orange"),
                            (own.averaged(CONF_RETURN), return_name, "blue"),
                        ),
                        _lines(
                            t("Spreizung (Ø)", "Supply minus return (Ø)"),
                            days,
                            period,
                            spread,
                        ),
                        _lines(
                            t(
                                "Durchfluss beim Heizen (Ø)",
                                "Flow while heating (Ø)",
                            ),
                            days,
                            period,
                            (
                                own.sensor_if("flow_today", CONF_FREQUENCY),
                                t("Durchfluss", "Flow"),
                                "cyan",
                            ),
                        ),
                        _lines(
                            t("Heizungspumpe (Ø)", "Heating pump (Ø)"),
                            days,
                            period,
                            (
                                own.averaged(CONF_PUMP_SPEED),
                                t("Pumpe GP1", "Pump GP1"),
                                "grey",
                            ),
                        ),
                    ],
                )
                for heading, days, period in _long_spans(t)
            ),
        ],
        _note(
            t(
                "Bei mildem Wetter ist der Vorlauf oft wärmer als sein Sollwert. Die "
                "Wärmepumpe kann ihre Leistung nicht beliebig klein stellen. Sie heizt "
                "dann kurz etwas wärmer und macht danach Pause. Kurze Spitzen direkt "
                "nach dem Warmwasser sind normal.",
                "In mild weather, the supply is often warmer than its target. The heat "
                "pump can only turn down its output so far. It then heats a little "
                "warmer for a short time and takes a break afterwards. Short peaks "
                "right after hot water are normal.",
            )
        ),
    )


def _cool_question(own: _HistorySources, t: Texts) -> Card | None:
    """Show the temperatures indoors and outdoors in the cooling season."""
    room_name = t("Raum", "Room")
    reference_name = t("Referenzraum", "Reference room")
    degree_days = (
        own.sensor("cooling_degree_days"),
        t("Kühlgradtage", "Cooling degree days"),
        "amber",
    )
    return _question(
        _heading(
            t("Ist es kühl genug?", "Is it cool enough?"),
            "mdi:home-thermometer",
            "title",
        ),
        [
            (
                _day_heading(t),
                [
                    _history(
                        t("Temperaturen", "Temperatures"),
                        24,
                        (own.source(CONF_ROOM), room_name, "deep-orange"),
                        (
                            own.source(CONF_REFERENCE_ROOM),
                            reference_name,
                            "deep-purple",
                        ),
                        (own.source(CONF_OUTDOOR), t("Außen", "Outdoor"), "teal"),
                    ),
                ],
            ),
            *(
                (
                    heading,
                    [
                        _lines(
                            t("Raumtemperatur (Ø)", "Room temperature (Ø)"),
                            days,
                            period,
                            (own.averaged(CONF_ROOM), room_name, "deep-orange"),
                            (
                                own.averaged(CONF_REFERENCE_ROOM),
                                reference_name,
                                "deep-purple",
                            ),
                        ),
                        _statistics_many(
                            t(
                                "Kühlgradtage (Ø pro Tag)",
                                "Cooling degree days (Ø per day)",
                            ),
                            (degree_days,),
                            days=days,
                            period=period,
                            stat_types=["mean"],
                            chart_type="bar",
                        ),
                    ],
                )
                for heading, days, period in _long_spans(t)
            ),
        ],
        _note(
            t(
                "Kühlgradtage sagen, wie viel Kühlung ein Tag gebraucht hat: je "
                "heißer der Tag, desto mehr. Tage unter 24 °C im Schnitt zählen 0. In "
                "der Grafik für 30 Tage zeigt jeder Balken den Tag davor. Der Fußboden "
                "kühlt langsam. Bis du es im Raum merkst, vergehen einige Stunden.",
                "Cooling degree days say how much cooling a day needed: the hotter the "
                "day, the more. Days with an average below 24 °C count as 0. In the "
                "chart for 30 days, each bar shows the day before. The floor cools "
                "slowly. It takes a few hours until you notice it in the room.",
            )
        ),
    )


def _calm_cooling_question(own: _HistorySources, t: Texts) -> Card | None:
    """Show how the compressor runs while cooling, its starts and stops."""
    starts = (
        (own.sensor("cooling_starts_today"), t("Kühlstarts", "Cooling starts"), "blue"),
        (
            own.sensor("cooling_aborts_today"),
            t("Abbrüche an der Grenze", "Stops at the limit"),
            "red",
        ),
    )
    degree_minutes = own.sensor("degree_minutes")
    active_start = own.cooling(CONF_COOLING_ACTIVE_START)
    return _question(
        _heading(
            t("Läuft sie ruhig?", "Does it run calmly?"), "mdi:sine-wave", "title"
        ),
        [
            (
                _day_heading(t),
                [
                    _history(
                        t("Verdichterfrequenz", "Compressor frequency"),
                        24,
                        (own.source(CONF_FREQUENCY), t("Ist", "Actual"), "green"),
                        (
                            own.source(CONF_FREQUENCY_REQUESTED),
                            t("Soll", "Requested"),
                            "amber",
                        ),
                    ),
                    _history(
                        t("Gradminuten", "Degree minutes"),
                        24,
                        (degree_minutes, t("Gradminuten", "Degree minutes"), "blue"),
                        (
                            active_start,
                            t("Start aktive Kühlung", "Start active cooling"),
                            "red",
                        ),
                    )
                    if degree_minutes
                    else None,
                    _bars(
                        t(
                            "Kühlstarts und Abbrüche (pro Stunde)",
                            "Cooling starts and stops at the limit (per hour)",
                        ),
                        *PER_HOUR,
                        *starts,
                    ),
                ],
            ),
            *(
                (
                    heading,
                    [
                        _bars(
                            t(
                                "Kühlstarts und Abbrüche",
                                "Cooling starts and stops at the limit",
                            ),
                            days,
                            period,
                            *starts,
                        ),
                        _lines(
                            t("Laufzeit pro Kühlstart", "Runtime per cooling start"),
                            days,
                            period,
                            (
                                own.sensor("cooling_runtime_per_start"),
                                t("Laufzeit", "Runtime"),
                                "green",
                            ),
                        ),
                    ],
                )
                for heading, days, period in _long_spans(t)
            ),
        ],
        _note(
            t(
                "Wenige lange Läufe sind gut. Ein Abbruch an der Grenze heißt: Das "
                "Wasser zum Fußboden wurde zu kalt, und die Wärmepumpe hat "
                "abgeschaltet. Das kommt vor, wenn der Fußboden schon kalt ist. In "
                "einer Pause nimmt er wieder Wärme auf.",
                "A few long runs are good. A stop at the limit means: the water to the "
                "floor got too cold and the heat pump switched off. This happens when "
                "the floor is already cold. During a pause, the floor takes up heat "
                "again.",
            )
            + (
                t(
                    " Die Gradminuten sagen der Wärmepumpe, wann sie anspringen soll. "
                    "Wir erwarten, dass sie zum Kühlen an der Linie „Start aktive "
                    "Kühlung“ startet. Geprüft ist das noch nicht.",
                    " The degree minutes tell the heat pump when to start. We "
                    "expect it to start cooling at the line “Start active cooling”. "
                    "This has not been checked yet.",
                )
                if degree_minutes and active_start
                else ""
            )
        ),
    )


def _cooling_electricity_question(own: _HistorySources, t: Texts) -> Card | None:
    """Show the electricity for cooling and the cold it gives."""
    electricity = (
        own.sensor("cooling_electricity_today"),
        t("Strom", "Electricity"),
        "amber",
    )
    cold = (own.sensor("cooling_cold_today"), t("Kälte", "Cooling energy"), "blue")
    title = (
        t("Kälte und Strom", "Cooling energy and electricity")
        if cold[0] and electricity[0]
        else t("Kälte", "Cooling energy")
        if cold[0]
        else t("Strom fürs Kühlen", "Electricity for cooling")
    )
    performance = own.sensor("cooling_performance")
    return _question(
        _heading(
            t("Wie viel Strom braucht sie?", "How much electricity does it need?"),
            "mdi:lightning-bolt",
            "title",
        ),
        [
            (
                _day_heading(t),
                [
                    _bars(
                        t(
                            "Strom fürs Kühlen (pro Stunde)",
                            "Electricity for cooling (per hour)",
                        ),
                        *PER_HOUR,
                        electricity,
                    ),
                ],
            ),
            *(
                (
                    heading,
                    [
                        _bars(title, days, period, cold, electricity),
                        _lines(
                            t(
                                "Arbeitszahl Kühlen (Ø, Schätzung)",
                                "Cooling performance factor (Ø, estimate)",
                            ),
                            days,
                            period,
                            (
                                performance,
                                t("Arbeitszahl", "Performance factor"),
                                "green",
                            ),
                        ),
                    ],
                )
                for heading, days, period in _long_spans(t)
            ),
        ],
        _note(
            t(
                "An heißen Tagen braucht die Wärmepumpe mehr Strom, das ist normal.",
                "On hot days the heat pump needs more electricity, which is normal.",
            )
            + (
                t(
                    " Die Arbeitszahl sagt, wie viel Kälte aus 1 kWh Strom wird. "
                    "Höher ist besser. Sie ist eine Schätzung aus den letzten 7 Tagen.",
                    " The performance factor says how much cooling you get from 1 kWh "
                    "of electricity. Higher is better. It is an estimate from the last "
                    "7 days.",
                )
                if performance
                else ""
            )
        ),
    )


def _cold_flow_question(own: _HistorySources, t: Texts) -> Card | None:
    """Show the water to the floor while cooling and its limits."""
    dew_point = own.sensor("dew_point")
    return _question(
        _heading(
            t("Fließt die Kälte gut ab?", "Does the cold flow well?"),
            "mdi:waves-arrow-right",
            "title",
        ),
        [
            (
                _day_heading(t),
                [
                    _history(
                        t("Vorlauf und Rücklauf", "Supply and return"),
                        24,
                        (
                            own.source(CONF_SUPPLY),
                            t("Vorlauf Ist", "Supply now"),
                            "red",
                        ),
                        (
                            own.cooling(CONF_COOLING_SUPPLY_CALC),
                            t("Vorlauf Soll Kühlen", "Supply target for cooling"),
                            "orange",
                        ),
                        (own.source(CONF_RETURN), t("Rücklauf", "Return"), "blue"),
                        (
                            own.sensor("cooling_supply_min"),
                            t("Mindestvorlauf", "Minimum supply"),
                            "purple",
                        ),
                        (dew_point, t("Taupunkt", "Dew point"), "teal"),
                    ),
                ],
            ),
            *(
                (
                    heading,
                    [
                        _lines(
                            t(
                                "Spreizung beim Kühlen (Ø)",
                                "Return minus supply while cooling (Ø)",
                            ),
                            days,
                            period,
                            (
                                own.sensor("cooling_spread_today"),
                                t("Spreizung", "Return − supply"),
                                "purple",
                            ),
                        ),
                        _lines(
                            t("Durchfluss beim Kühlen (Ø)", "Flow while cooling (Ø)"),
                            days,
                            period,
                            (
                                own.sensor("cooling_flow_today"),
                                t("Durchfluss", "Flow"),
                                "cyan",
                            ),
                        ),
                    ],
                )
                for heading, days, period in _long_spans(t)
            ),
        ],
        _note(
            t(
                "Vorlauf heißt das Wasser zum Fußboden, Rücklauf das Wasser zurück. "
                "Beim Kühlen ist der Rücklauf wärmer. Der Vorlauf soll über der Linie "
                "„Mindestvorlauf“ bleiben. Erreicht er sie, schaltet die Wärmepumpe "
                "ab.",
                "Supply is the water to the floor, return is the water that comes "
                "back. While cooling, the return is warmer. The supply should stay "
                "above the line “Minimum supply”. If it gets there, the heat pump "
                "switches off.",
            )
            + (
                t(
                    " Am Taupunkt setzt sich Wasser aus der Luft ab. Kommt der Vorlauf "
                    "ihm zu nah, kann der Boden feucht werden.",
                    " At the dew point, water from the air settles on cold surfaces. "
                    "If the supply gets too close to it, the floor can get damp.",
                )
                if dew_point
                else ""
            )
            + (
                t(
                    " Spreizung ist Rücklauf minus Vorlauf: So viel wärmer kommt das "
                    "Wasser zurück.",
                    " Return minus supply says how much warmer the water comes back.",
                )
                if own.sensor("cooling_spread_today")
                else ""
            )
        ),
    )


# Menus of the cooling schedule: user manual VVM 320 (UHB EN 2028-7), pages 31 and
# 32, and installer manual VVM S320 (IHB DE 2327-1), page 51
_COOLING_SCHEDULE = """\
| | [[Kühlen||Cool]] | [[Pause danach||Pause after it]] |
|:--|:--|:--|
{% set pauses = state_attr(entity, 'pause') -%}
{% for time in state_attr(entity, 'cooling') or [] -%}
| {{ loop.index }} | **{{ time }}** | **{{ pauses[loop.index0] }}** |
{% endfor %}
[[**Das stellst du selbst am Display ein**, für jeden Tag gleich. VVM 320: Trag im \
Menü 1.3.2 die **Pausen** ein. S-Serie: Menü 6.2. Die Integration schreibt und \
schaltet nichts.||\
**You enter this on the display yourself**, the same for every day. VVM 320: enter the \
**pauses** in menu 1.3.2. S series: menu 6.2. The integration writes and switches \
nothing.]]

{{ state_attr(entity, 'reason') or '' }}"""


def _cooling_schedule(
    entity: str | None, *, night: bool, surplus: bool | None, t: Texts
) -> Card | None:
    """Show the times to enter in the cooling schedule of the heat pump.

    "surplus" is None without a sensor for solar surplus and False if it is gone.
    """
    return _topic(
        _heading(
            t("Empfohlenes Zeitprogramm Kühlung", "Recommended cooling schedule"),
            "mdi:calendar-clock",
            "title",
        ),
        _template(entity, _COOLING_SCHEDULE, t),
        _note(
            t(
                "**Warum die Pausen?** Das Handbuch der VVM 320 ist nicht eindeutig: "
                "Einmal ist Kühlen in den Zeiten von Menü 1.3.2 erlaubt, einmal "
                "gesperrt. An einer VVM 320 E im Betrieb sperren sie das Kühlen. "
                "Deshalb trägst du die Pausen ein. Schau am nächsten Tag nach: Kühlt "
                "deine Wärmepumpe genau in den Pausen, trag stattdessen die Kühlzeiten "
                "ein.",
                "**Why the pauses?** The manual of the VVM 320 is not clear: in one "
                "place, the times in menu 1.3.2 allow cooling, in another they block "
                "it. On a VVM 320 E in use, they block it. That is why you enter the "
                "pauses. Check the next day: if your heat pump cools during the pauses "
                "instead, enter the times for cooling.",
            )
        ),
        _note(
            t(
                "**Was bringt eine Pause?** In der Pause nimmt der Fußboden wieder "
                "Wärme auf. Danach kann die Wärmepumpe länger am Stück kühlen. "
                "**Passt es?** Schau nach einer Woche oben nach: Es sollte "
                "weniger Abbrüche an der Grenze und längere Läufe geben.",
                "**What is a pause good for?** During a pause, the floor takes up "
                "heat again. After that, the heat pump can cool longer in one go. "
                "**Does it fit?** Look at the charts above after a week: there "
                "should be fewer stops at the limit and longer runs.",
            )
        ),
        _note(
            t(
                "**Nachts kühlen ist an.** Fürs Einschlafen bringt Vorkühlen am "
                "Nachmittag mehr, weil der Fußboden erst nach zwei bis drei Stunden "
                "reagiert. Strom aus dem Netz kostet nachts außerdem mehr als eigener "
                "PV-Strom.",
                "**Cool at night is on.** To fall asleep in a cool room, cooling in "
                "the afternoon helps more, because the floor only reacts after two to "
                "three hours. Electricity from the grid at night also costs more than "
                "your own solar power.",
            )
        )
        if night
        else None,
        _note(
            t(
                "Dein PV-Überschuss zählt mit, sobald genug Messwerte da sind. Er "
                "verschiebt die Zeiten nur einmal, damit der Vorschlag ruhig bleibt.",
                "Your solar surplus counts as soon as there are enough readings. It "
                "moves the times only once, so that the suggestion stays calm.",
            )
            if surplus
            else t(
                "Der gewählte Sensor für PV-Überschuss fehlt oder ist deaktiviert. Der "
                "Vorschlag rechnet ohne ihn weiter. Aktiviere ihn wieder oder wähle "
                "unter Konfigurieren → Kühlung einen anderen.",
                "The selected sensor for solar surplus is gone or turned off. The "
                "suggestion goes on without it. Turn it on again or choose another one "
                "under Configure → Cooling.",
            )
        )
        if surplus is not None
        else None,
    )


def _history_view(
    own: _HistorySources,
    cooling_view: str | None,
    schedule: Card | None,
    t: Texts,
) -> list[Card | None]:
    """Build the history page, one topic per question.

    While cooling is evaluated, the page has both versions of the questions, and
    "Cooling view active" decides which ones show. Without it there is no
    condition at all.
    """
    heating = [
        _warm_question(own, t),
        _calm_question(own, t),
        _electricity_question(own, t),
        _heat_flow_question(own, t),
    ]
    if cooling_view is None:
        return heating
    cooling = [
        _cool_question(own, t),
        _calm_cooling_question(own, t),
        _cooling_electricity_question(own, t),
        _cold_flow_question(own, t),
        schedule,
    ]
    return [
        section and _shown_if(section, cooling_view, on=on)
        for sections, on in ((heating, False), (cooling, True))
        for section in sections
    ]


# Shows nothing at all while there are no hints.
_COOLING_HINTS = """\
{% set hints = state_attr(entity, 'hints') or [] -%}
{% for hint in hints %}
**💡 {{ hint.title }}**

{{ hint.text }}

{% for step in hint.steps -%}
- {{ step }}
{% endfor %}
{% endfor %}
{%- if hints %}
[[Die meisten Hinweise schauen auf die letzten 7 Tage. Nach einer Änderung dauert es \
deshalb ein paar Tage, bis sie verschwinden. Ändere immer nur einen Wert auf einmal.||\
Most hints look at the last 7 days. So after a change, it takes a few days until they \
go away. Only change one value at a time.]]
{%- endif %}"""


def _cooling_overview(
    sensor: Callable[[str], str | None], cooling_view: str | None, t: Texts
) -> list[Card]:
    """Build the block for the overview that only shows in the cooling view.

    The targets come from the attributes of the sensors, so they always fit the
    settings.
    """
    if cooling_view is None:
        return []
    at_least = "[[mind.||at least]]"
    # Each one has: sensor, name, digits, unit and target.
    figures: tuple[tuple[str, str, int, str, str], ...] = (
        (
            "cooling_starts_today",
            "[[Starts heute||Starts today]]",
            0,
            "",
            "[[höchstens||at most]] {{ show(state_attr('%s', 'own_target_max'), 0) }}",
        ),
        (
            "cooling_runtime_per_start",
            "[[Laufzeit pro Start (7 Tage)||Runtime per start (7 days)]]",
            0,
            "min",
            at_least + " {{ show(state_attr('%s', 'own_target_min'), 0) }} min",
        ),
        (
            "cooling_aborts_today",
            "[[Abbrüche an der Grenze heute||Stops at the limit today]]",
            0,
            "",
            "–",
        ),
        (
            "cooling_flow_today",
            "[[Durchfluss heute||Water flow today]]",
            1,
            "l/min",
            at_least + " {{ show(state_attr('%s', 'minimum')) }} l/min",
        ),
        (
            "dew_point_margin",
            "[[Abstand zum Taupunkt||Margin to the dew point]]",
            1,
            "K",
            f"{at_least} {DEW_POINT_MARGIN:.0f} K",
        ),
    )
    present = [
        (entity, name, digits, unit, target)
        for key, name, digits, unit, target in figures
        if (entity := sensor(key)) is not None
    ]
    heading = _heading(t("Kühlung", "Cooling"), "mdi:snowflake-thermometer")
    hints = _template(cooling_view, _COOLING_HINTS, t)
    cards = [heading, *([{**hints, "show_empty": False}] if hints else [])]
    if not present:
        return [_shown_if(card, cooling_view, on=True) for card in cards]
    rows = "\n".join(
        f"| {name} | {{{{ value('{entity}', {digits}, '{unit}') }}}} "
        f"| {target.replace('%s', entity)} |"
        for entity, name, digits, unit, target in present
    )
    notes = (
        "[[Die Zielwerte für Starts und Laufzeit sind unsere eigenen, keine Vorgabe "
        "von NIBE.||The targets for starts and runtime are our own, not from NIBE.]]"
    )
    if sensor("dew_point_margin"):
        notes += (
            " [[Auch der Abstand zum Taupunkt ist unser eigener Wert. Am Taupunkt "
            "setzt sich Wasser aus der Luft ab, dann kann der Boden feucht werden.||"
            "The margin to the dew point is our own value too. At the dew point, water "
            "from the air settles, and the floor can get damp.]]"
        )
    if sensor("cooling_flow_today"):
        notes += (
            " [[Der Mindestdurchfluss kommt aus deinen Einstellungen. Voreingestellt "
            "ist der Wert der F2040-8 aus dem NIBE-Handbuch.||"
            "The minimum water flow comes from your settings. The default is the "
            "value of the F2040-8 from the NIBE manual.]]"
        )
    table = {
        "type": "markdown",
        "content": t.template(
            f"{_MACRO}{_VALUE_MACRO}"
            "| [[Wert||Value]] | [[Bei dir||Yours]] | [[Zielwert||Target]] |\n"
            f"|:--|--:|--:|\n{rows}\n\n{notes}"
        ),
        "grid_options": {"columns": "full"},
    }
    return [_shown_if(card, cooling_view, on=True) for card in (*cards, table)]


def _cooling_details(
    own: Callable[[Platform, str], str | None],
    cooling: Callable[[str], str | None],
    t: Texts,
) -> Card | None:
    """Build the topic with every reading for cooling."""

    def reading(key: str, name: str, color: str) -> Card | None:
        """Build a tile for an own sensor."""
        return _tile(own(Platform.SENSOR, key), name, color=color)

    return _topic(
        _heading(t("Kühlung", "Cooling"), "mdi:snowflake-thermometer", "title"),
        _row(
            _tile(
                own(Platform.BINARY_SENSOR, "cooling_active"),
                t("Kühlt gerade", "Cooling now"),
                color="blue",
            ),
            _tile(
                own(Platform.BINARY_SENSOR, "cooling_season"),
                t("Kühlsaison", "Cooling season"),
                color="blue",
            ),
            reading(
                "cooling_starts_today", t("Starts heute", "Starts today"), "orange"
            ),
            reading(
                "cooling_runtime_today", t("Laufzeit heute", "Runtime today"), "green"
            ),
            reading(
                "cooling_runtime_per_start_today",
                t("Pro Start heute", "Per start today"),
                "green",
            ),
            reading(
                "cooling_runtime_per_start",
                t("Pro Start (7 Tage)", "Per start (7 days)"),
                "green",
            ),
            reading(
                "cooling_aborts_today", t("Abbrüche heute", "Limit stops today"), "red"
            ),
            reading(
                "cooling_abort_share",
                t("Abbrüche (7 Tage)", "Limit stops (7 d)"),
                "red",
            ),
            _tile(
                cooling(CONF_COOLING_SUPPLY_CALC),
                t("Vorlauf Soll", "Supply target"),
                color="orange",
            ),
            reading("cooling_supply_min", t("Mindestvorlauf", "Min. supply"), "purple"),
            reading(
                "cooling_spread_today", t("Spreizung", "Return − supply"), "purple"
            ),
            reading("cooling_flow_today", t("Durchfluss", "Water flow"), "cyan"),
            reading("cooling_frequency_today", t("Frequenz Ø", "Frequency Ø"), "green"),
            reading("cooling_cold_today", t("Kälte heute", "Cold today"), "blue"),
            reading(
                "cooling_electricity_today",
                t("Strom heute", "Electricity today"),
                "amber",
            ),
            reading(
                "cooling_performance", t("Arbeitszahl", "Performance factor"), "green"
            ),
            reading(
                "cooling_degree_days",
                t("Gradtage gestern", "Degree days yest."),
                "amber",
            ),
            _tile(
                cooling(CONF_COOLING_HOURS),
                t("Kühlstunden", "Cooling hours"),
                color="grey",
            ),
            reading("dew_point", t("Taupunkt", "Dew point"), "teal"),
            reading(
                "dew_point_margin", t("Abstand Taupunkt", "Dew point margin"), "teal"
            ),
        ),
        _note(
            t(
                "Beim Kühlen fließt kühles Wasser durch den Fußboden und nimmt Wärme "
                "aus dem Raum mit. Das Wasser zum Fußboden heißt Vorlauf. Er darf "
                "nicht kälter werden als der Mindestvorlauf, sonst kann der Boden "
                "feucht werden. An dieser Grenze schaltet die Wärmepumpe ab. Das zählt "
                "hier als Abbruch.",
                "While cooling, cool water flows through the floor and takes heat out "
                "of the room. The water to the floor is called supply. It must not get "
                "colder than the minimum supply, otherwise the floor can get damp. At "
                "this limit the heat pump switches off. Here this counts as a limit "
                "stop.",
            )
        ),
        _note(
            t(
                "Spreizung ist Rücklauf minus Vorlauf. Die Arbeitszahl (7 Tage, "
                "Schätzung) sagt, wie viel Kälte aus 1 kWh Strom wird. Kühlgradtage "
                "sagen, wie viel Kühlung der Tag gebraucht hat (nach Eurostat). Die "
                "Integration liest fürs Kühlen nur und ändert nichts an der "
                "Wärmepumpe.",
                "Return minus supply is how much the water warms up in the floor. The "
                "performance factor (7 days, estimate) says how much cooling you get "
                "from 1 kWh of electricity. Cooling degree days say how much cooling "
                "the day needed (Eurostat). For cooling, the integration only reads. "
                "It changes nothing on the heat pump.",
            )
        ),
        _note(
            t(
                "Am Taupunkt setzt sich Wasser aus der Luft auf kalten Flächen ab. Je "
                "größer der Abstand zwischen Vorlauf und Taupunkt, desto sicherer "
                "bleibt der Boden trocken.",
                "At the dew point, water from the air settles on cold surfaces. The "
                "bigger the margin between supply and dew point, the safer it is that "
                "the floor stays dry.",
            )
        )
        if own(Platform.SENSOR, "dew_point")
        else None,
    )


def _view_selection(entity: str | None, t: Texts) -> Card | None:
    """Build the selection of the view. It changes the display only.

    It is only there while cooling is evaluated.
    """
    if entity is None:
        return None
    return _topic(
        _heading(t("Ansicht", "View"), "mdi:swap-horizontal", "title"),
        _tile(
            entity,
            t("Ansicht", "View"),
            "full",
            features=[{"type": "select-options"}],
        ),
        _note(
            t(
                "Auto wählt in der Kühlsaison Kühlen, sonst Heizen. Der Sensor "
                "„Kühl-Ansicht aktiv“ zeigt, was gerade gilt. Davon hängt ab, welche "
                "Grafiken die Seite „Verlauf“ zeigt und ob die Übersicht Werte zur "
                "Kühlung hat. Die Auswahl ändert nichts an der Wärmepumpe.",
                "Auto picks cooling in the cooling season, otherwise heating. The "
                "sensor “Cooling view active” shows what applies right now. It decides "
                "which charts the page “History” shows and whether the overview has "
                "figures for cooling. The selection changes nothing on the heat pump.",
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
                t("Pause", "Pause"),
                features=[{"type": "select-options"}],
            ),
            _tile(
                button,
                t("Jetzt prüfen", "Check now"),
                features=[{"type": "button", "action_name": t("Prüfen", "Check")}],
            ),
            per_row=3,
        ),
        _row(
            _tile(sensor("status"), "Status"),
            _tile(sensor("target"), t("Zielwert", "Target value")),
            _tile(
                sensor("writes"),
                t("EEPROM-Schreibzugriffe", "EEPROM writes"),
                icon="mdi:memory",
                color="deep-purple",
            ),
            _tile(sensor("last_result"), t("Letztes Ergebnis", "Last result")),
            _tile(sensor("paused_until"), t("Pause bis", "Paused until")),
            _tile(sensor("errors"), t("Fehler in Folge", "Errors in a row")),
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
        _note(t.template(_zones_note(own, settings))),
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
                t("Wunschtemperaturen", "Wanted temperatures"),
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
        _row(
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
    )

    degree_minutes = _topic(
        _heading(
            t("Gradminuten und Heizstab", "Degree minutes and additional heat"),
            "mdi:sigma",
            "title",
        ),
        _row(
            _tile(
                source(CONF_DEGREE_MINUTES),
                t("Gradminuten jetzt", "Degree minutes now"),
                icon="mdi:timer-sand",
                color="blue",
            ),
            _tile(
                source(CONF_START_VALUE),
                t("Startwert", "Start value"),
                icon="mdi:target",
                color="red",
            ),
            _tile(
                sensor("add_heat_margin"),
                t("Abstand zum Heizstab", "Margin to add. heat"),
                color="green",
            ),
            _tile(
                sensor("add_heat_margin_min"),
                t("Knappster Abstand heute", "Smallest margin today"),
                color="green",
            ),
            _tile(
                sensor("add_heat_threshold"),
                t("Heizstab ab", "Add. heat from"),
                color="red",
            ),
            _tile(
                source(CONF_ADD_HEAT), t("Heizstab jetzt", "Add. heat now"), color="red"
            ),
            _tile(
                sensor("add_heat_today"),
                t("Heizstab heute", "Add. heat today"),
                color="red",
            ),
            _tile(
                sensor("add_heat_energy_today"),
                t("Heizstab kWh", "Add. heat kWh"),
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
                "Der Heizstab ist eine elektrische Zusatzheizung. Er springt an, "
                f"wenn die Gradminuten {settings.add_heat_diff:.0f} GM unter dem "
                "Startwert liegen (Menü 4.9.3). Unser Ziel sind mindestens 300 GM "
                "Abstand. Ist er kleiner, kam die Wärmepumpe mit dem Heizen kaum "
                "nach. An sehr kalten Tagen kann das vorkommen. Passiert es öfter, "
                "prüfe Schmutzfilter und Heizkurve oder frag deinen Heizungsbauer.",
                "The additional heat is an electric immersion heater. It starts "
                f"when the degree minutes are {settings.add_heat_diff:.0f} DM below "
                "the start value (menu 4.9.3). Our own target is a margin of at "
                "least 300 DM. If it is smaller, the heat pump could hardly keep up "
                "with the heating. This can happen on very cold days. If it happens "
                "more often, check the dirt filter and the heating curve or ask your "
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
        _row(
            _tile(
                sensor("runtime_per_start"),
                t(
                    "Laufzeit pro Kaltstart (Ø 14 Tage)",
                    "Runtime per cold start (Ø 14 days)",
                ),
                color="green",
            ),
            _tile(
                sensor("runtime_per_start_today"),
                t("Pro Start heute", "Per start today"),
                color="green",
            ),
            _tile(
                sensor("runtime_today"), t("Gesamt heute", "Total today"), color="green"
            ),
            _tile(sensor("cold_today"), t("Kalt heute", "Cold today"), color="blue"),
            _tile(sensor("cold_week"), t("Kalt Woche", "Cold, week"), color="blue"),
            _tile(
                sensor("cold_per_day"), t("Kalt Ø / Tag", "Cold Ø / day"), color="blue"
            ),
            _tile(
                sensor("cold_per_year"),
                t("Kalt pro Jahr", "Cold per year"),
                color="purple",
            ),
            _tile(sensor("starts_today"), t("Alle heute", "All today"), color="orange"),
            _tile(sensor("starts_week"), t("Alle Woche", "All, week"), color="orange"),
            _tile(
                sensor("starts_per_day"),
                t("Alle Ø / Tag", "All Ø / day"),
                color="orange",
            ),
            _tile(
                source(CONF_NUMBER_OF_STARTS), t("Zähler", "Counter"), color="orange"
            ),
        ),
        _note(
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
        ),
        _note(
            t(
                "Kaltstart: Der Verdichter stand still und springt neu an. Die "
                "Übersicht bewertet nur diese Starts.",
                "Cold start: the compressor was standing still and starts "
                "again. The overview only rates these starts.",
            )
        ),
        _note(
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
        ),
    )
    defrosts = _topic(
        _heading(
            t("Abtauungen und Warmstarts", "Defrosts and warm starts"),
            "mdi:snowflake-melt",
            "title",
        ),
        _row(
            _tile(sensor("defrosts_today"), t("Heute", "Today"), color="light-blue"),
            _tile(sensor("defrosts_week"), t("Woche", "Week"), color="light-blue"),
            _tile(
                sensor("defrosts_per_day"),
                t("Ø pro Tag", "Ø per day"),
                color="light-blue",
            ),
            _tile(
                sensor("defrost_duration"),
                t("Ø Dauer (ca.)", "Ø length, approx."),
                color="light-blue",
            ),
            _tile(
                sensor("defrost_longest"),
                t("Längste (ca.)", "Longest, approx."),
                color="light-blue",
            ),
            _tile(
                sensor("defrost_interval"),
                t("Ø Abstand", "Ø interval"),
                color="light-blue",
            ),
            _tile(
                sensor("after_defrost_per_day"),
                t("Nach Abtauung Ø", "After defrost Ø"),
                color="orange",
            ),
            _tile(
                sensor("after_defrost_today"),
                t("Davon heute", "Of these today"),
                color="orange",
            ),
            _tile(
                sensor("after_defrost_week"),
                t("Davon Woche", "Of these, week"),
                color="orange",
            ),
            _tile(
                sensor("switch_today"), t("Wechsel heute", "Switch today"), color="grey"
            ),
            _tile(
                sensor("switch_week"), t("Wechsel Woche", "Switch, week"), color="grey"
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
                "Die F2040 taut in der Regel frühestens nach 37 Minuten Lauf ab und "
                "hört spätestens nach 8 Minuten 20 Sekunden wieder auf.",
                "The F2040 usually defrosts after 37 minutes of running at the "
                "earliest and stops after 8 minutes 20 seconds at the latest.",
            )
        ),
        _note(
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
        ),
    )
    frequency_topic = _topic(
        _heading(t("Verdichter", "Compressor"), "mdi:sine-wave", "title"),
        _row(
            _tile(source(CONF_FREQUENCY), t("Ist", "Now"), color="green"),
            _tile(
                source(CONF_FREQUENCY_REQUESTED), t("Soll", "Requested"), color="amber"
            ),
            _tile(
                source(CONF_DEFROST),
                t("Taut gerade ab (1 = ja)", "Defrosting now (1 = yes)"),
            ),
            _tile(sensor("frequency_mean"), t("Ø (24 h)", "Ø (24 h)"), color="green"),
            _tile(
                sensor("frequency_max"), t("Max. (24 h)", "Max. (24 h)"), color="red"
            ),
            _tile(
                sensor("share_low"), t("≤ 30 Hz heute", "≤ 30 Hz today"), color="blue"
            ),
            _tile(
                sensor("share_peak"), t("> 50 Hz heute", "> 50 Hz today"), color="red"
            ),
            _tile(
                sensor("very_high_heating_today"), t(">75 Hz Heizen", ">75 Hz heating")
            ),
            _tile(
                sensor("very_high_hot_water_today"), t(">75 Hz Wasser", ">75 Hz water")
            ),
        ),
        _note(
            t(
                "Die Frequenz in Hertz (Hz) zeigt, wie schnell der Verdichter läuft. "
                "Ein hoher Anteil bis 30 Hz heißt: Der Verdichter läuft ruhig und "
                "sparsam. Bei Frost hebt die F2040 ihre Mindestfrequenz um 10 bis "
                "30 Hz an. Dann sinkt dieser Anteil von selbst, das ist "
                "kein Fehler.",
                "The frequency in hertz (Hz) shows how fast the compressor runs. "
                "A high share up to 30 Hz means the compressor runs calmly "
                "and economically. In frost, the F2040 raises its minimum "
                "frequency by 10 to 30 Hz. This share then drops by itself, "
                "which is not a fault.",
            )
        ),
    )
    circuit = _topic(
        _heading(t("Heizkreis", "Heating circuit"), "mdi:water-pump", "title"),
        _row(
            _tile(
                source(CONF_SUPPLY),
                t("Vorlauf Ist (BT2)", "Supply now (BT2)"),
                color="red",
            ),
            _tile(
                source(CONF_SUPPLY_CALC),
                t("Vorlauf Soll", "Supply target"),
                color="orange",
            ),
            _tile(
                source(CONF_RETURN), t("Rücklauf (BT3)", "Return (BT3)"), color="blue"
            ),
            _tile(
                sensor("spread_today"),
                t("Spreizung heute", "Supply − return today"),
                color="purple",
            ),
            _tile(
                source(CONF_FLOW),
                t("Durchfluss", "Flow now"),
                icon="mdi:waves-arrow-right",
                color="cyan",
            ),
            _tile(
                sensor("flow_today"),
                t("Ø heute", "Ø today"),
                icon="mdi:waves-arrow-right",
                color="cyan",
            ),
            _tile(
                source(CONF_PUMP_SPEED),
                t("Pumpe GP1", "Pump GP1"),
                icon="mdi:pump",
                color="cyan",
            ),
        ),
        _note(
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
        ),
        _note(
            t(
                "Spreizung und Durchfluss werden nur beim Heizen gemessen. Bei der "
                "Spreizung zählen die ersten 15 Minuten nach einem Start, einer "
                "Abtauung oder nach Warmwasser nicht mit. Viel Leistung heißt hier: "
                f"ab {settings.high_output_from:.0f} Hz, das ist unser eigener Wert. "
                "Mindestdurchfluss beim Heizen: "
                f"{t.number(settings.flow_min)} l/min. Beide Werte änderst du in den "
                "Einstellungen der Integration. Alle Verläufe stehen unter "
                "„Verlauf“.",
                "Supply minus return and the flow are only measured while heating. "
                "For supply minus return, the first 15 minutes after a start, a "
                "defrost or hot water do not count. High output means from "
                f"{settings.high_output_from:.0f} Hz here, which is our own value. "
                "Minimum flow while heating: "
                f"{t.number(settings.flow_min)} l/min. You change both values in the "
                "settings of the integration. You find all charts under “History”.",
            )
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
        _row(
            _tile(source(CONF_OUTDOOR), t("Außen jetzt", "Outdoor now"), color="teal"),
            _tile(sensor("outdoor_mean"), t("Außen 6 h", "Outdoor 6 h"), color="teal"),
            _tile(
                source(CONF_NIBE_AVG), t("NIBE-Mittel", "NIBE average"), color="teal"
            ),
            _tile(source(CONF_ROOM), t("Raum jetzt", "Room now"), color="deep-orange"),
            _tile(
                sensor("room_7d"), t("Raum 7 Tage", "Room 7 days"), color="deep-orange"
            ),
            _tile(
                source(CONF_REFERENCE_ROOM),
                t("Referenzraum", "Reference room"),
                color="deep-purple",
            ),
            _tile(
                sensor("heating_curve"),
                t("Heizkurve", "Heating curve"),
                color="deep-orange",
            ),
            _tile(
                sensor("energy_today"),
                t("Strom heute", "Electricity today"),
                color="amber",
            ),
            _tile(
                sensor("cop_today"),
                t("AZ heute", "PF today"),
                color="green",
            ),
            _tile(
                sensor("kwh_per_degree_day"),
                t("Heizen/Gradtag", "Heating/deg. day"),
            ),
            _tile(sensor("cop_heating_band"), t("AZ Heizen", "PF heating")),
        ),
        _note(
            t(
                "Die Heizkurve legt fest, wie warm das Heizwasser bei welcher "
                "Außentemperatur wird. "
                f"Gewünscht sind {t.number(settings.room_target)} °C. Ist es über "
                "eine Woche im Schnitt ein halbes Grad wärmer oder kühler, "
                "lohnt es "
                f"sich, die Heizkurve ({t(*CURVE_MENU)}) um 1 zu ändern. Der Startwert "
                "ist dafür das falsche Mittel.",
                "The heating curve sets how warm the heating water gets at which "
                "outdoor temperature. "
                f"You want {t.number(settings.room_target)} °C. If it is "
                "half a degree warmer or cooler on average over one week, it "
                "is worth changing the "
                f"heating curve ({t(*CURVE_MENU)}) by 1. The start value is the "
                "wrong tool for this.",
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
    )
    hot_water = _topic(
        _heading(t("Warmwasser", "Hot water"), "mdi:water-boiler", "title"),
        _row(
            _tile(
                source(CONF_HOT_WATER_TOP),
                t("Oben im Speicher (BT7)", "Top of the tank (BT7)"),
                color="red",
            ),
            _tile(
                source(CONF_HOT_WATER_CHARGING),
                t("Laden (BT6)", "Charging (BT6)"),
                color="orange",
            ),
            _tile(
                sensor("hot_water_share"),
                t("Anteil am Strom", "Share of electricity"),
                color="amber",
            ),
            _tile(
                sensor("legionella_last"),
                t("Zuletzt heiß genug", "Last hot enough"),
                color="purple",
            ),
            _tile(
                source(CONF_LEGIONELLA), t("Legionellen", "Legionella"), color="purple"
            ),
            _tile(
                sensor("hot_water_charges_today"),
                t("Ladungen heute", "Charges today"),
                color="blue",
            ),
            _tile(
                sensor("hot_water_starts_today"),
                t("Starts dafür heute", "Starts for it today"),
                color="blue",
            ),
            _tile(
                sensor("hot_water_soon_today"),
                t("Kurz nach einem Lauf", "Soon after a run"),
                color="blue",
            ),
            _tile(
                sensor("hot_water_runtime_today"),
                t("Laufzeit heute", "Runtime today"),
                color="blue",
            ),
            _tile(
                sensor("hot_water_energy_today"),
                t("Strom heute", "Energy today"),
                color="amber",
            ),
        ),
        _note(
            t(
                "Warmwasser braucht mehr Strom pro kWh Wärme als Heizen, weil es "
                "heißer werden muss. Legionellen sind Bakterien, die sich in warmem "
                "Wasser vermehren. Zum Schutz wird der Speicher regelmäßig stark "
                "aufgeheizt. Dabei hilft der Heizstab. „Kurz nach einem Lauf“ zählt "
                "Starts für Warmwasser höchstens 30 Minuten nach dem Ende eines "
                "Laufs. Sie hätten in diesen Lauf gepasst. Unter "
                f"{settings.hot_water_min:.0f} °C oben im Speicher kommt eine "
                "Warnung.",
                "Hot water needs more electricity per kWh of heat than "
                "heating, because it has to get hotter. Legionella are bacteria "
                "that multiply in warm water. As a protection, the tank is heated "
                "up strongly at regular intervals. The immersion heater helps with "
                "that. “Soon after a run” counts starts for hot water at most 30 "
                "minutes after the end of a run. They would have fitted into that "
                "run. You get a warning when"
                f" the top of the tank is below {settings.hot_water_min:.0f} °C.",
            )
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
            _with_macro(long_term_sensor, MONTHS, t),
            _with_macro(long_term_sensor, COP_BANDS, t) if has_cop else None,
            _with_macro(long_term_sensor, DEFROST_BANDS, t),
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
        _note(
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
    safety = _topic(
        _heading(t("Sicherheit", "Safety"), "mdi:shield-check-outline", "title"),
        _row(
            _tile(source(CONF_ALARM), t("Alarm", "Alarm"), color="red"),
            _tile(
                source(CONF_ALARM_COUNT),
                t("Alarmnummer", "Alarm number"),
                color="red",
            ),
            _tile(
                source(CONF_BLOCK),
                t("Sperrzeit Netzbetreiber", "Utility lock"),
                color="grey",
            ),
            _tile(
                source(CONF_CONNECTIVITY), t("Verbindung", "Connection"), color="green"
            ),
            _tile(
                sensor("data_age"),
                t("Alter der Messwerte", "Reading age"),
                color="grey",
            ),
            _tile(sensor("errors"), t("Fehler in Folge", "Errors in a row")),
            _tile(
                sensor("writes"),
                t("EEPROM-Schreibzugriffe", "EEPROM writes"),
                icon="mdi:memory",
                color="deep-purple",
            ),
        ),
        _note(
            t(
                "Die Automatik schreibt nichts, solange ein Alarm aktiv ist, die "
                "Messwerte älter als 30 Minuten sind oder der Netzbetreiber "
                "sperrt.",
                "The automation writes nothing while an alarm is active, "
                "while the readings are older than 30 minutes or while the "
                "grid operator blocks the heat pump.",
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
    )

    summary = sensor("summary")
    sources = _template(summary, SOURCES, t)
    overview = [
        _section(
            [
                _heading(t("Auf einen Blick", "At a glance"), "mdi:heat-pump", "title"),
                _template(summary, SUMMARY, t),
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
                    t("Pause", "Pause"),
                    12,
                    features=[{"type": "select-options"}],
                ),
                *_pairs(
                    _tile(
                        source(CONF_ROOM), t("Im Haus", "Indoors"), color="deep-orange"
                    ),
                    _tile(
                        source(CONF_REFERENCE_ROOM),
                        t("Referenzraum", "Reference room"),
                        color="deep-purple",
                    ),
                    _tile(source(CONF_OUTDOOR), t("Draußen", "Outdoors"), color="teal"),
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
                        t("Abtauungen heute", "Defrosts today"),
                        color="light-blue",
                    ),
                    _tile(
                        source(CONF_HOT_WATER_TOP),
                        t("Warmwasser", "Hot water"),
                        color="red",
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
                _template(summary, CHECKS, t),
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
                sources and {**sources, "text_only": True},
            ]
        ),
    ]

    return {
        "views": [
            _view(t("Übersicht", "Overview"), "uebersicht", *overview),
            _view(
                t("Details", "Details"),
                "details",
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
                safety,
            ),
            _view(t("Verlauf", "History"), "verlauf", *history_view),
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
                changes,
            ),
        ]
    }
