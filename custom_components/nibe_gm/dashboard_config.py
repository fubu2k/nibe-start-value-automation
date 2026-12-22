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
from .texts import Texts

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
## {{ {'good': '🟢 [[Alles gut||All good]]',
       'notice': '🟡 [[Bitte mal ansehen||Please have a look]]',
       'problem': '🔴 [[Bitte handeln||Action needed]]'}
      .get(level, '⚪ [[Noch keine Daten||No data yet]]') }}

{{ state_attr(entity, 'text') or '[[Die Werte erscheinen nach dem ersten Abruf.||\
The values appear after the first update.]]' }}
"""

CHECKS = """\
{% set rows = state_attr(entity, 'checks') or [] %}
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

<small>[[Wärmepumpe: {{ state_attr(entity, 'pump_type') }}. \
Richtwerte: Umweltbundesamt (Raumtemperatur), \
{{ state_attr(entity, 'cop_source') }} (Arbeitszahl), \
Fraunhofer ISE (Starts pro Jahr), BWP/VdZ (Spreizung), NIBE (Durchfluss, \
Abtauung, Heizstab). Sie gelten für typische Häuser, dein Haus kann abweichen. \
Die Arbeitszahl ist eine Schätzung aus den Werten der Wärmepumpe. Sie wird nur \
mit früheren Monaten bei gleicher Außentemperatur verglichen.||\
Heat pump: {{ state_attr(entity, 'pump_type') }}. \
Guide values: German Environment Agency UBA (room temperature), \
{{ state_attr(entity, 'cop_source') }} (performance factor), \
Fraunhofer ISE (starts per year), BWP/VdZ (supply and return), NIBE (flow, \
defrost, additional heat). They are for typical houses, yours can differ. \
The performance factor is an estimate from the readings of the heat pump. It is \
only compared with earlier months at the same outdoor temperature.]]</small>
"""

EXPLAINED = """\
[[**Was macht die Automatik?** Die Wärmepumpe springt nicht bei jedem kleinen \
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
Einstellungen für Fachleute.||\
**What does the automation do?** A heat pump does not start for every small bit \
of heat the house needs. It first collects the demand, a bit like a piggy bank. \
Once enough has been collected, it starts. The automation sets how much it \
collects: more in mild weather, less when it is cold.

**Why?** Every start puts strain on the heat pump. Fewer but longer runs are \
easier on it and often save electricity.

**Why does it change something so rarely?** The heat pump keeps the value in a \
memory that wears out a little with every write. That is why the automation \
changes something at most twice a day, and usually much less often.

**What do I have to do?** Usually nothing. If you see 🟡 or 🔴, the text at the \
top tells you why. The heat pump keeps heating in any case, even when the \
automation is off.

**More numbers?** Tap “Details” at the top. There you find all readings and \
settings for experts.]]"""


MONTHS = (
    "{%- set rows = (state_attr(entity, 'months') or [])[:13] -%}\n"
    "{% if rows -%}\n"
    "[[**Strom pro Heizgradtag** (je kälter der Monat, desto mehr Heizgradtage)||"
    "**Electricity per degree day** (the colder the month, the more degree days)]]"
    "\n\n"
    "| [[Monat | Strom kWh | Heizgradtage||"
    "Month | Electricity kWh | Degree days]] | kWh/Kd |\n"
    "|:--|--:|--:|--:|\n"
    "{% for row in rows -%}\n"
    "{% if row.days -%}\n"
    "| {{ row.month }} | {{ show(row.kwh, 0) }} | {{ show(row.degree_days, 0) }} "
    "| {{ show(row.kwh_per_kd, 2) }} |\n"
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
    "{%- endif %}\n"
)

DEFROST_BANDS = (
    "{%- set rows = state_attr(entity, 'defrost_bands') or [] -%}\n"
    "{% if rows -%}\n"
    "[[**Abtauungen je Außentemperatur** (14 Tage)||"
    "**Defrosts by outdoor temperature** (14 days)]]\n\n"
    "| [[außen °C | pro Tag | Ø Dauer min | Tage||"
    "Outdoor °C | per day | Ø length min | Days]] |\n"
    "|:--|--:|--:|--:|\n"
    "{% for row in rows -%}\n"
    "| {{ row.from }} [[bis||to]] {{ row.to }} | {{ show(row.per_day) }} "
    "| {{ show(row.duration_min) }} | {{ show(row.days) }} |\n"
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


SCHEDULE_NOTE = """\
[[**Wann prüft die Automatik?** Zweimal am Tag schaut sie, ob ein anderer \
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

Tippe auf eine Zeit, um sie zu ändern. Sie gilt sofort.||\
**When does the automation check?** Twice a day it looks whether another start \
value fits better. If that is not possible right then, for example because hot \
water is being made, it tries once more at the retry time.

**Why so rarely?** The heat pump stores the start value permanently in a memory \
chip (EEPROM). The chip only lasts for a limited number of writes, a bit like an \
eraser that gets smaller every time you use it. NIBE does not say how many. \
Common chips last for roughly 100,000. If the chip is worn out, the control \
board usually has to be replaced.

**What does the lock do?** After every write, the automation waits at least this \
long before it may write again. With the usual settings that is at most two \
changes a day, about 700 a year, far below the limit. Tried and tested: checks \
at 00:00 and 12:00, each repeated one hour later, and a lock of 11 hours. The \
lock should be a little shorter than the time between the two checks. Otherwise \
every second change is skipped.

Tap a time to change it. It applies at once.]]"""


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


def _markdown_table(rows: str, columns: list[_COLUMN]) -> str:
    """Build a markdown table as a Jinja loop over the given rows."""
    header = "| " + " | ".join(column[0] for column in columns) + " |"
    align = "|" + "|".join(column[1] for column in columns) + "|"
    line = "| " + " | ".join(column[2] for column in columns) + " |"
    return f"{header}\n{align}\n{{% for row in {rows} -%}}\n{line}\n{{% endfor %}}"


def _zone_table(entity: str | None, sources: dict[str, str], t: Texts) -> Card | None:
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
        (
            "[[Noch keine Daten. Gezählt wird nur in der Heizzeit.||"
            "No data yet. Only the heating season counts.]]"
        ),
        "{%- else -%}",
        _markdown_table("rows", [_START, _STARTS, _RUNTIME, _OUTDOOR, _DAYS]),
    ]
    for title, columns in (
        ("[[Effizienz und Komfort||Efficiency and comfort]]", efficiency),
        ("[[Heizstab und Gradminuten||Additional heat and degree minutes]]", safety),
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
        (
            "**[[Fairer Vergleich bei gleicher Außentemperatur||"
            "Fair comparison at the same outdoor temperature]]**"
        ),
        "",
        "{% if pairs -%}",
        _markdown_table("pairs", [_BAND, _START, _STARTS, _RUNTIME]),
        *(["", _markdown_table("pairs", [_BAND, _START, *main])] if main else []),
        "{%- else -%}",
        (
            "[[Dafür müssen zwei Startwerte je einen Tag im selben "
            "Temperaturbereich gelaufen sein.||For this, two start values each "
            "have to run for one day in the same temperature range.]]"
        ),
        "{%- endif -%}",
        "{%- endif -%}",
    ]
    return {
        "type": "markdown",
        "content": t.template("\n".join(parts)),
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
    t = entry.runtime_data.texts
    control = _section(
        [
            _heading(t("Gradminuten", "Degree minutes"), "mdi:sigma", "title"),
            _tile(
                source(CONF_START_VALUE),
                t("Startwert", "Start value"),
                icon="mdi:target",
                color="red",
            ),
            _tile(
                source(CONF_DEGREE_MINUTES),
                t("Gradminuten", "Degree minutes"),
                icon="mdi:timer-sand",
                color="blue",
            ),
            _history(
                t(
                    "Gradminuten und Startwert (12 h)",
                    "Degree minutes and start value (12 h)",
                ),
                12,
                (sensor("degree_minutes"), t("Gradminuten", "Degree minutes"), None),
                (source(CONF_START_VALUE), t("Startwert", "Start value"), None),
            ),
            _note(
                t(
                    "Die Gradminuten zeigen, wie viel Wärme dem Haus gerade fehlt. "
                    "Sinken sie bis auf den Startwert, springt der Verdichter an. "
                    "Je tiefer der Startwert, desto seltener und länger läuft er.",
                    "Degree minutes show how much heat the house is missing "
                    "right now. When they fall to the start value, the "
                    "compressor starts. The lower the start value, the less "
                    "often it starts and the longer it runs.",
                )
            ),
        ],
        [
            _heading(
                t("Abstand zum Heizstab", "Margin to the additional heat"), "mdi:ruler"
            ),
            _tile(
                sensor("add_heat_threshold"),
                t("Heizstab ab", "Add. heat from"),
                color="red",
            ),
            _tile(
                sensor("add_heat_margin"),
                t("Abstand jetzt", "Margin now"),
                color="green",
            ),
            _tile(
                sensor("add_heat_margin_min"),
                t("Knappster Abstand heute", "Smallest margin today"),
                12,
                color="green",
            ),
            _note(
                t(
                    "Der Heizstab springt ein, wenn die Gradminuten um die "
                    f"Startdifferenz ({settings.add_heat_diff:.0f} GM, NIBE-Menü "
                    "4.9.3) "
                    "unter den Startwert fallen. Ziel: mindestens 300 GM Abstand, "
                    "unter 100 GM ist es knapp. Dann den kalten Startwert nicht "
                    "weiter absenken.",
                    "The additional heat (electric immersion heater) starts "
                    f"when the degree minutes fall {settings.add_heat_diff:.0f} "
                    "DM below the start "
                    "value (start difference, NIBE menu 4.9.3). Target: a "
                    "margin of at least 300 DM. Below 100 DM it gets tight. In "
                    "that case, do not lower the start value for cold weather "
                    "any further.",
                )
            ),
        ],
        [
            _heading(t("GM-Automatik", "Automation"), "mdi:robot"),
            _tile(
                own(Platform.SWITCH, "automation"),
                t("GM-Automatik (an / aus)", "Automation (on / off)"),
                12,
                icon="mdi:robot",
                color="green",
                features=[{"type": "toggle"}],
            ),
            _tile(sensor("status"), "Status", 12),
            _tile(sensor("target"), t("Zielwert", "Target value")),
            _tile(sensor("next_check"), t("Nächste Prüfung", "Next check")),
            _tile(sensor("last_attempt"), t("Letzte Änderung", "Last change")),
            _tile(sensor("last_result"), t("Letztes Ergebnis", "Last result")),
            _tile(sensor("errors"), t("Fehler in Folge", "Errors in a row")),
            _tile(
                sensor("writes"),
                t("Schreibzugriffe", "Write commands"),
                color="deep-purple",
            ),
            _tile(
                own(Platform.SELECT, "pause"),
                t("Pause", "Pause"),
                12,
                features=[{"type": "select-options"}],
            ),
            _date_row(sensor("paused_until"), t("Pause bis", "Paused until")),
            _tile(
                button,
                t("Jetzt prüfen", "Check now"),
                12,
                tap_action=press,
                icon_tap_action=press,
            ),
        ],
        [
            # Ordered from warm to cold, like on a thermometer.
            _heading(t("Temperaturzonen", "Temperature zones"), "mdi:tune-vertical"),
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
            _note(
                t(
                    "Die Grenzen legen fest, ab welcher Außentemperatur welcher "
                    "Startwert gilt. Der Puffer verhindert ständiges Hin und Her. "
                    "Ein Regler ändert nichts sofort an der Wärmepumpe, erst bei der "
                    "nächsten Prüfung.",
                    "The thresholds decide which start value applies at which "
                    "outdoor temperature. The buffer stops the value from "
                    "jumping back and forth. A slider does not change the heat "
                    "pump at once, only at the next check.",
                )
            ),
        ],
        [
            _heading(
                t("Prüfzeiten und Sperrzeit", "Check times and lock"),
                "mdi:clock-check-outline",
            ),
            _tile(
                own(Platform.TIME, CONF_TIME_1),
                t("1. Prüfung", "1st check"),
                color="indigo",
            ),
            _tile(
                own(Platform.TIME, CONF_TIME_1_RETRY),
                t("Wiederholung", "Retry"),
                color="grey",
            ),
            _tile(
                own(Platform.TIME, CONF_TIME_2),
                t("2. Prüfung", "2nd check"),
                color="indigo",
            ),
            _tile(
                own(Platform.TIME, CONF_TIME_2_RETRY),
                t("Wiederholung", "Retry"),
                color="grey",
            ),
            slider(
                CONF_LOCK_HOURS,
                t("Sperrzeit nach Schreiben", "Lock after writing"),
                "mdi:lock-clock",
                "red",
            ),
            _note(t.template(SCHEDULE_NOTE)),
        ],
        [
            _heading(t("Außentemperatur", "Outdoor temperature"), "mdi:thermometer"),
            _tile(
                source(CONF_OUTDOOR),
                t("Außen aktuell", "Outdoor now"),
                12,
                color="teal",
            ),
            _tile(
                sensor("outdoor_mean"), t("6-h-Mittel", "6 h average"), 6, color="teal"
            ),
            _tile(
                source(CONF_NIBE_AVG), t("NIBE-Mittel", "NIBE average"), 6, color="teal"
            ),
        ],
        [
            _heading(
                t("Wetterprognose", "Weather forecast"), "mdi:weather-partly-snowy"
            ),
            _tile(
                own(Platform.SWITCH, "forecast"),
                t("Prognose nutzen (an / aus)", "Use forecast (on / off)"),
                12,
                color="light-blue",
                features=[{"type": "toggle"}],
            ),
            _tile(
                sensor("forecast_mean"),
                t("Erwartet außen", "Expected"),
                color="light-blue",
            ),
            _tile(sensor("decision_basis"), t("Es entscheidet", "Decided by")),
        ],
    )

    compressor = _section(
        [
            _heading(
                t("Auswertung je Startwert", "Evaluation per start value"),
                "mdi:chart-box-outline",
                "title",
            ),
            _zone_table(sensor("zone_evaluation"), entry.runtime_data.entities, t),
            _note(
                t(
                    "Vergleiche nur die Zeilen unter „Fairer Vergleich“: Dort liefen "
                    "die Startwerte bei gleichem Wetter. AZ heißt Arbeitszahl: so "
                    "viele kWh Wärme entstehen aus 1 kWh Strom. Höher ist besser.",
                    "Only compare the rows under “Fair comparison”: there, the "
                    "start values ran in the same weather. PF is the "
                    "performance factor: how many kWh of heat you get from 1 "
                    "kWh of electricity. Higher is better.",
                )
            ),
        ],
        [
            _heading(
                t("Effizienz und Komfort", "Efficiency and comfort"),
                "mdi:lightning-bolt-outline",
            ),
            _tile(
                sensor("energy_today"),
                t("Strom heute", "Electricity today"),
                color="amber",
            ),
            _tile(
                sensor("cop_today"),
                t("Arbeitszahl heute", "PF today"),
                color="green",
            ),
            _tile(source(CONF_ROOM), t("Raum", "Room"), color="deep-orange"),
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
                t("Heizstab kWh heute", "Add. heat (kWh)"),
                color="red",
            ),
        ],
        [
            _heading(
                t("Verdichterfrequenz", "Compressor frequency"),
                "mdi:sine-wave",
                "title",
            ),
            _tile(
                source(CONF_FREQUENCY),
                t("Frequenz Ist", "Frequency now"),
                color="green",
            ),
            _tile(
                source(CONF_FREQUENCY_REQUESTED),
                t("Frequenz Soll", "Requested"),
                color="amber",
            ),
            _tile(
                sensor("frequency_mean"),
                t("Ø Betrieb (24 h)", "Ø running (24 h)"),
                color="green",
            ),
            _tile(
                sensor("frequency_max"),
                t("Maximum (24 h)", "Maximum (24 h)"),
                color="red",
            ),
            _tile(
                sensor("share_low"),
                t("Anteil ≤ 30 Hz heute", "≤ 30 Hz today"),
                color="blue",
            ),
            _tile(
                sensor("share_peak"),
                t("Über 50 Hz heute", "> 50 Hz today"),
                color="red",
            ),
            _tile(
                sensor("very_high_heating_today"),
                t("Über 75 Hz Heizung", "> 75 Hz heating"),
            ),
            _tile(
                sensor("very_high_hot_water_today"),
                t("Über 75 Hz Warmwasser", "> 75 Hz hot water"),
            ),
            _note(
                t(
                    "Ein hoher Anteil bis 30 Hz heißt: Der Verdichter läuft ruhig und "
                    "sparsam. Bei Frost hebt die F2040 ihre Mindestfrequenz um 10 bis "
                    "30 Hz an. Dann sinkt dieser Anteil von selbst, das ist "
                    "kein Fehler.",
                    "A high share up to 30 Hz means the compressor runs calmly "
                    "and economically. In frost, the F2040 raises its minimum "
                    "frequency by 10 to 30 Hz. This share then drops by itself, "
                    "which is not a fault.",
                )
            ),
        ],
        [
            _heading(t("Heizkreis", "Heating circuit"), "mdi:water-pump"),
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
                source(CONF_FLOW),
                t("Durchfluss BF1", "Flow BF1"),
                icon="mdi:waves-arrow-right",
                color="cyan",
            ),
            _tile(
                source(CONF_PUMP_SPEED),
                t("Pumpe GP1 (%)", "Pump GP1 (%)"),
                icon="mdi:pump",
                color="cyan",
            ),
            _tile(
                sensor("spread_today"),
                t("Spreizung heute", "Supply − return"),
                color="purple",
            ),
            _tile(
                sensor("flow_today"), t("Durchfluss heute", "Flow today"), color="cyan"
            ),
            _note(
                t(
                    "Spreizung = Vorlauf minus Rücklauf, nur gemessen, solange der "
                    "Verdichter heizt. Richtwert Fußbodenheizung: 5 bis 7 K. "
                    "Die VVM 320 "
                    "braucht mindestens 400 l/h (6,7 l/min) Durchfluss. Alle Verläufe "
                    "stehen unter „Verlauf“.",
                    "Supply minus return and the flow of today are only "
                    "measured while the compressor is heating. Guide value for "
                    "underfloor heating: 5 to 7 K. The VVM 320 needs a flow of "
                    "at least 400 l/h (6.7 l/min). You find all charts under "
                    "“History”.",
                )
            ),
        ],
    )

    starts = _section(
        [
            _heading(
                t("Laufzeit pro Start", "Runtime per start"),
                "mdi:timer-outline",
                "title",
            ),
            _tile(
                sensor("runtime_per_start"), t("Ø 14 Tage", "Ø 14 days"), color="green"
            ),
            _tile(
                sensor("runtime_per_start_today"), t("Heute", "Today"), color="green"
            ),
            _tile(
                sensor("runtime_today"),
                t("Laufzeit heute gesamt", "Total runtime today"),
                12,
                color="green",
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
        ],
        [
            _heading(t("Kaltstarts", "Cold starts"), "mdi:snowflake", "title"),
            _tile(sensor("cold_today"), t("Heute", "Today"), 4, color="blue"),
            _tile(sensor("cold_week"), t("Woche", "Week"), 4, color="blue"),
            _tile(sensor("cold_per_day"), t("Ø pro Tag", "Ø per day"), 4, color="blue"),
            _note(
                t(
                    "Kaltstart: Der Verdichter stand still und springt neu an. Nur "
                    "diese Starts belasten ihn wirklich.",
                    "Cold start: the compressor was standing still and starts "
                    "again. Only these starts really put strain on it.",
                )
            ),
        ],
        [
            _heading(t("Warmstarts", "Warm starts"), "mdi:fire", "title"),
            _tile(
                sensor("after_defrost_today"),
                t("Nach Abtauung heute", "Defrost, today"),
                color="orange",
            ),
            _tile(
                sensor("after_defrost_week"),
                t("Nach Abtauung Woche", "Defrost, week"),
                color="orange",
            ),
            _tile(
                sensor("after_defrost_per_day"),
                t("Nach Abtauung Ø pro Tag", "After a defrost, Ø per day"),
                12,
                color="orange",
            ),
            _tile(
                sensor("switch_today"),
                t("Umschaltung heute", "Switching, today"),
                color="grey",
            ),
            _tile(
                sensor("switch_week"),
                t("Umschaltung Woche", "Switching, week"),
                color="grey",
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
        ],
        [
            _heading(t("Abtauungen", "Defrosts"), "mdi:snowflake-melt", "title"),
            _tile(
                source(CONF_DEFROST),
                t("Taut gerade ab (1 = ja)", "Defrosting now (1 = yes)"),
                12,
            ),
            _tile(sensor("defrosts_today"), t("Heute", "Today"), 4, color="light-blue"),
            _tile(sensor("defrosts_week"), t("Woche", "Week"), 4, color="light-blue"),
            _tile(
                sensor("defrosts_per_day"),
                t("Ø pro Tag", "Ø per day"),
                4,
                color="light-blue",
            ),
            _tile(
                sensor("defrost_duration"),
                t("Ø Dauer", "Ø length"),
                4,
                color="light-blue",
            ),
            _tile(
                sensor("defrost_longest"),
                t("Längste", "Longest"),
                4,
                color="light-blue",
            ),
            _tile(
                sensor("defrost_interval"),
                t("Ø Abstand", "Ø interval"),
                4,
                color="light-blue",
            ),
            _with_macro(sensor("long_term"), DEFROST_BANDS, t),
            _note(
                t(
                    "Bei Frost und feuchter Luft vereist die Außeneinheit. Sie taut "
                    "sich dann kurz selbst ab. Das ist normal und hängt vom Wetter ab. "
                    "Die F2040 taut frühestens nach 37 Minuten Lauf ab und bricht nach "
                    "8 Minuten 20 Sekunden ab. Abtauungen über +7 °C oder bis an diese "
                    "Grenze sind auffällig.",
                    "In frost and damp air, ice forms on the outdoor unit. It "
                    "then briefly melts the ice by itself. This is normal and "
                    "depends on the weather. The F2040 defrosts after 37 "
                    "minutes of running at the earliest and stops after 8 "
                    "minutes 20 seconds. Defrosts above +7 °C or up to this "
                    "limit are unusual.",
                )
            ),
        ],
        [
            _heading(t("Starts gesamt", "All starts"), "mdi:counter"),
            _tile(sensor("starts_today"), t("Heute", "Today"), color="orange"),
            _tile(sensor("starts_week"), t("Diese Woche", "This week"), color="orange"),
            _tile(
                sensor("starts_per_day"), t("Ø pro Tag", "Ø per day"), color="orange"
            ),
            _tile(
                source(CONF_NUMBER_OF_STARTS), t("Zähler", "Counter"), color="orange"
            ),
            _tile(
                sensor("cold_per_year"),
                t(
                    "Kaltstarts pro Jahr (hochgerechnet)",
                    "Cold starts per year (projected)",
                ),
                12,
                color="purple",
            ),
            _note(
                t(
                    "Im Feldtest des Fraunhofer ISE kamen 9 von 10 Anlagen auf weniger "
                    "als 5.500 Starts im Jahr. Hochgerechnet aus den Kaltstarts der "
                    "letzten 14 Tage, im Winter also eher zu hoch.",
                    "In the Fraunhofer ISE field test, 9 out of 10 systems had "
                    "fewer than 5,500 starts a year. Projected from the cold "
                    "starts of the last 14 days, so rather too high in winter.",
                )
            ),
        ],
    )

    hot_water = _section(
        [
            _heading(t("Warmwasser", "Hot water"), "mdi:water-boiler", "title"),
            _tile(
                source(CONF_HOT_WATER_TOP), t("Oben (BT7)", "Top (BT7)"), color="red"
            ),
            _tile(
                source(CONF_HOT_WATER_CHARGING),
                t("Laden (BT6)", "Charging (BT6)"),
                color="orange",
            ),
            _tile(
                sensor("hot_water_charges_today"),
                t("Ladungen heute", "Charges today"),
                color="blue",
            ),
            _tile(
                sensor("hot_water_runtime_today"),
                t("Laufzeit heute", "Runtime today"),
                color="blue",
            ),
            _tile(
                sensor("hot_water_energy_today"),
                t("Strom heute", "Electricity today"),
                color="amber",
            ),
            _tile(
                sensor("hot_water_share"),
                t("Anteil am Strom", "Share of total"),
                color="amber",
            ),
            _tile(
                source(CONF_LEGIONELLA),
                t("Legionellen bis", "Legionella up to"),
                color="purple",
            ),
            _date_row(
                sensor("legionella_last"), t("Zuletzt heiß genug", "Last hot enough")
            ),
            _note(
                t(
                    "Warmwasser braucht mehr Strom pro kWh Wärme als Heizen, weil es "
                    "heißer werden muss. Der Legionellenschutz heizt den Speicher "
                    "regelmäßig auf, dabei hilft der Heizstab. Unter "
                    f"{settings.hot_water_min:.0f} °C oben im Speicher kommt eine "
                    "Warnung.",
                    "Hot water needs more electricity per kWh of heat than "
                    "heating, because it has to get hotter. The legionella "
                    "protection heats up the tank regularly, and the immersion "
                    "heater helps with that. You get a warning when"
                    f" the top of the tank is below {settings.hot_water_min:.0f} °C.",
                )
            ),
        ],
    )

    efficiency = _section(
        [
            _heading(
                t("Effizienz über Monate", "Efficiency over months"),
                "mdi:chart-timeline-variant",
                "title",
            ),
            _tile(
                sensor("kwh_per_degree_day"),
                t("Strom pro Heizgradtag", "Electricity per degree day"),
                12,
            ),
            _tile(
                sensor("cop_heating_band"),
                t(
                    "Arbeitszahl Heizen (Schätzung)",
                    "Performance factor heating (estimate)",
                ),
                12,
            ),
            _with_macro(sensor("long_term"), MONTHS, t),
            _with_macro(sensor("long_term"), COP_BANDS, t),
            _note(
                t(
                    "Heizgradtage messen, wie kalt ein Monat war (20 °C innen, "
                    "Heizgrenze "
                    "15 °C). Strom pro Heizgradtag macht Monate mit anderem Wetter "
                    "vergleichbar: Sinkt der Wert, läuft die Anlage sparsamer. Die "
                    "Arbeitszahl ist eine Schätzung aus den Werten der Wärmepumpe und "
                    "nur für Trends gedacht. Vergleiche nur Zeilen mit gleicher "
                    "Außentemperatur.",
                    "Degree days measure how cold a month was (20 °C inside, "
                    "heating below 15 °C outside). Electricity per degree day "
                    "makes months with different weather comparable: when it "
                    "goes down, the system runs more economically. The "
                    "performance factor is an estimate from the readings of the "
                    "heat pump and only meant for trends. Only compare rows "
                    "with the same outdoor temperature.",
                )
            ),
        ],
        [
            _heading(
                t("Heizkurve", "Heating curve"), "mdi:chart-bell-curve-cumulative"
            ),
            _tile(
                sensor("room_7d"),
                t("Raum Ø 7 Tage", "Room Ø 7 days"),
                color="deep-orange",
            ),
            _tile(
                sensor("heating_curve"),
                t("Heizkurve", "Heating curve"),
                color="deep-orange",
            ),
            _note(
                t(
                    f"Gewünscht sind {t.number(settings.room_target)} °C. Ist es über "
                    "eine Woche im Schnitt ein halbes Grad wärmer oder kühler, "
                    "lohnt es "
                    "sich, die Heizkurve (Menü 1.30.1) um 1 zu ändern. Der Startwert "
                    "ist dafür das falsche Mittel.",
                    f"You want {t.number(settings.room_target)} °C. If it is "
                    "half a degree warmer or cooler"
                    " on average for more than a week, it is worth changing the "
                    "heating curve (menu 1.30.1) by 1. The start value is the "
                    "wrong tool for this.",
                )
            ),
        ],
    )

    safety = _section(
        [
            _heading(t("Änderungsprotokoll", "Change log"), "mdi:history", "title"),
            _with_macro(sensor("change_log"), CHANGES, t),
        ],
        [
            _heading(t("Sicherheit", "Safety"), "mdi:shield-check-outline"),
            _tile(source(CONF_ALARM), t("Alarm", "Alarm"), color="red"),
            _tile(
                source(CONF_ALARM_COUNT),
                t("Aktive Alarme", "Active alarms"),
                color="red",
            ),
            _tile(
                source(CONF_BLOCK),
                t("Sperrzeit Netzbetreiber", "Utility lock"),
                color="grey",
            ),
            _tile(
                sensor("data_age"),
                t("Alter der Messwerte", "Reading age"),
                color="grey",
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
        ],
    )

    kinds = (
        (sensor("cold_today"), t("Kalt", "Cold"), "blue"),
        (sensor("after_defrost_today"), t("Nach Abtauung", "After defrost"), "orange"),
        (sensor("switch_today"), t("Umschaltung", "Switching"), "grey"),
    )
    supply = (
        (source(CONF_SUPPLY), t("Vorlauf Ist", "Supply now"), "red"),
        (source(CONF_SUPPLY_CALC), t("Vorlauf Soll", "Supply target"), "orange"),
        (source(CONF_RETURN), t("Rücklauf", "Return"), "blue"),
    )
    frequency = (
        (source(CONF_FREQUENCY), t("Ist", "Actual"), "green"),
        (source(CONF_FREQUENCY_REQUESTED), t("Soll", "Requested"), "amber"),
    )

    def long_term(days: int, period: str) -> list[Card | None]:
        """Build the statistics graphs for one time span."""
        unit = t("Tag", "day") if period == "day" else t("Monat", "month")
        return [
            _statistics_many(
                t(
                    f"Vorlauf Ist und Soll, Rücklauf (Ø pro {unit})",
                    f"Supply (actual and target), return (Ø per {unit})",
                ),
                supply,
                days=days,
                period=period,
                stat_types=["mean"],
            ),
            _statistics_many(
                t(
                    f"Verdichterfrequenz (Ø und Max pro {unit})",
                    f"Compressor frequency (Ø and max per {unit})",
                ),
                ((source(CONF_FREQUENCY), t("Frequenz", "Frequency"), "green"),),
                days=days,
                period=period,
                stat_types=["mean", "max"],
            ),
            _statistics_many(
                t(f"Starts nach Art (pro {unit})", f"Starts by type (per {unit})"),
                kinds,
                days=days,
                period=period,
                stat_types=["change"],
                chart_type="bar",
            ),
            _statistics_many(
                t(f"Abtauungen (pro {unit})", f"Defrosts (per {unit})"),
                (
                    (
                        sensor("defrosts_today"),
                        t("Abtauungen", "Defrosts"),
                        "light-blue",
                    ),
                ),
                days=days,
                period=period,
                stat_types=["change"],
                chart_type="bar",
            ),
            _statistics_many(
                t(
                    f"Laufzeit pro Kaltstart (Ø 14 Tage, je {unit})",
                    f"Runtime per cold start (Ø 14 days, per {unit})",
                ),
                (
                    (
                        sensor("runtime_per_start"),
                        t("Laufzeit pro Kaltstart", "Runtime per cold start"),
                        "green",
                    ),
                ),
                days=days,
                period=period,
                stat_types=["mean"],
            ),
            _statistics_many(
                t(f"Strom (pro {unit})", f"Electricity (per {unit})"),
                ((sensor("energy_today"), t("Strom", "Electricity"), "amber"),),
                days=days,
                period=period,
                stat_types=["change"],
                chart_type="bar",
            ),
            _statistics_many(
                t(
                    f"Außentemperatur (Ø pro {unit})",
                    f"Outdoor temperature (Ø per {unit})",
                ),
                ((source(CONF_OUTDOOR), t("Außen", "Outdoor"), "teal"),),
                days=days,
                period=period,
                stat_types=["mean", "min", "max"],
            ),
        ]

    history_view = [
        _section(
            [
                _heading(t("Heute", "Today"), "mdi:calendar-today", "title"),
                _history(
                    t(
                        "Vorlauf Ist und Soll, Rücklauf (24 h)",
                        "Supply (actual and target), return (24 h)",
                    ),
                    24,
                    *supply,
                ),
                _history(
                    t(
                        "Verdichterfrequenz Ist und Soll (24 h)",
                        "Compressor frequency, actual and requested (24 h)",
                    ),
                    24,
                    *frequency,
                ),
                _history(
                    t(
                        "Gradminuten und Startwert (24 h)",
                        "Degree minutes and start value (24 h)",
                    ),
                    24,
                    (
                        sensor("degree_minutes"),
                        t("Gradminuten", "Degree minutes"),
                        "blue",
                    ),
                    (source(CONF_START_VALUE), t("Startwert", "Start value"), "red"),
                ),
                _history(
                    t("Starts nach Art (48 h)", "Starts by type (48 h)"),
                    48,
                    *kinds,
                    (source(CONF_DEFROST), t("Abtauung", "Defrost"), "light-blue"),
                ),
                _history(
                    t("Durchfluss und Pumpe (24 h)", "Flow and pump (24 h)"),
                    24,
                    (
                        source(CONF_FLOW),
                        t("Durchfluss BF1 (l/min)", "Flow BF1 (l/min)"),
                        "cyan",
                    ),
                    (
                        source(CONF_PUMP_SPEED),
                        t("Pumpe GP1 (%)", "Pump GP1 (%)"),
                        "grey",
                    ),
                ),
                _history(
                    t("Warmwasser (48 h)", "Hot water (48 h)"),
                    48,
                    (source(CONF_HOT_WATER_TOP), t("Oben (BT7)", "Top (BT7)"), "red"),
                    (
                        source(CONF_HOT_WATER_CHARGING),
                        t("Laden (BT6)", "Charging (BT6)"),
                        "orange",
                    ),
                ),
                _history(
                    t("Raum und außen (48 h)", "Room and outdoor (48 h)"),
                    48,
                    (source(CONF_ROOM), t("Raum", "Room"), "deep-orange"),
                    (source(CONF_OUTDOOR), t("Außen", "Outdoor"), "teal"),
                ),
            ]
        ),
        _section(
            [
                _heading(
                    t("Langzeit: 30 Tage", "Long-term: 30 days"),
                    "mdi:calendar-month",
                    "title",
                ),
                *long_term(30, "day"),
            ]
        ),
        _section(
            [
                _heading(
                    t("Langzeit: 12 Monate", "Long-term: 12 months"),
                    "mdi:calendar-range",
                    "title",
                ),
                *long_term(365, "month"),
            ]
        ),
    ]

    summary = sensor("summary")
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
                _tile(source(CONF_ROOM), t("Im Haus", "Indoors"), color="deep-orange"),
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
            ]
        ),
    ]

    return {
        "views": [
            {
                "title": t("Übersicht", "Overview"),
                "path": "uebersicht",
                "type": "sections",
                "max_columns": 3,
                "sections": [section for section in overview if section is not None],
            },
            {
                "title": t("Details", "Details"),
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
                "title": t("Verlauf", "History"),
                "path": "verlauf",
                "type": "sections",
                "max_columns": 3,
                "sections": [
                    section for section in history_view if section is not None
                ],
            },
        ]
    }
