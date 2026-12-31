"""Texts and tables of the dashboard in German and English."""

from __future__ import annotations

from collections.abc import Callable

from homeassistant.const import Platform

from .const import (
    CONF_ADD_HEAT,
    CONF_DEGREE_MINUTES,
    CONF_ENERGY,
    CONF_HEAT_OUTPUT,
    CONF_HYSTERESIS,
    CONF_ROOM,
    CONF_STAGE_COLD,
    CONF_STAGE_MILD,
    CONF_STAGE_WARM,
    CONF_T_HIGH,
    CONF_T_LOW,
)
from .dashboard_cards import _MACRO, Card
from .logic import Settings
from .texts import Texts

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


# "shown" is what fine rows need to be in the table.
_CHECKS_TABLE = """\
{% set all = state_attr(entity, 'checks') or [] %}
{% set odd = ['❗', '⚠️'] %}
{% set rows = all | selectattr('icon', 'eq', odd[0]) | list \
+ all | selectattr('icon', 'eq', odd[1]) | list \
+ all | rejectattr('icon', 'in', odd) <<shown>>| list %}
{% if rows -%}
| [[Wert||Value]] | [[Bei dir||Yours]] | [[Richtwert||Guide value]] | |
|:--|--:|--:|:-:|
{% for row in rows -%}
| {{ row.name }} | {{ row.value }} | {{ row.guide }} | {{ row.icon }} |
{% endfor %}
✅ [[passt||fine]] · ⚠️ [[weicht etwas ab||slightly off]] · \
❗ [[weicht deutlich ab||clearly off]]
<<more>>{%- else -%}
[[Noch keine Werte. Sie erscheinen nach einigen Stunden Betrieb, wenn die \
Sensoren dafür ausgewählt sind. Du wählst sie bei der Integration aus, unter \
„Neu konfigurieren“ oder in den Einstellungen.||\
No values yet. They appear after a few hours of operation, if the sensors for them \
are selected. You choose them at the integration, under “Reconfigure” or in the \
settings.]]
{%- endif %}
"""


# Everything, on the page "Details"
CHECKS = _CHECKS_TABLE.replace("<<shown>>", "").replace("<<more>>", "")


# Only what is off and the most important values, on the overview
CORE_CHECKS = _CHECKS_TABLE.replace(
    "<<shown>>", "| selectattr('core', 'eq', true) "
).replace(
    "<<more>>",
    """
{% if all | count > rows | count %}
[[Hier stehen die wichtigsten Werte und alles, was abweicht. Alle {{ all | count }} \
Werte findest du unter „Details“.||\
Here are the most important values and everything that is off. You find all \
{{ all | count }} values under “Details”.]]
{% endif %}
""",
)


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
Eigene Zielwerte, die du ändern kannst: Laufzeit je Lauf, Warmwasser \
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
Our own targets that you can change: runtime per run, hot water (default \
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
die Automatik höchstens zweimal am Tag etwas, meist viel seltener. Was du selbst \
<<in der App|am Display>> änderst, zählt dabei mit.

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
changes something at most twice a day, and usually much less often. What you change \
yourself <<in the app|on the display>> counts too.

**What do I have to do?** Usually nothing. If you see 🟡 or 🔴, the text at the \
top tells you why. The heat pump keeps heating in any case, even when the \
automation is off.

**More numbers?** Tap “Details” at the top. There you find all \
readings for experts. Under “Settings” you change thresholds and times.]]"""


# From the long-term statistics of Home Assistant, so it also knows the time before
# the integration was set up.
METER_MONTHS_TABLE = (
    "{%- set rows = (state_attr(entity, 'meter_months') or [])[:13] -%}\n"
    "{% if rows -%}\n"
    "[[**Strom pro Monat** (alles, was der Zähler misst)||"
    "**Electricity per month** (everything the meter counts)]]\n\n"
    "| [[Monat | Strom kWh | Tage||Month | Electricity kWh | Days]] |\n"
    "|:--|--:|--:|\n"
    "{% for row in rows -%}\n"
    "| {{ row.month }} | {{ show(row.kwh, 0) }} | {{ row.days }} |\n"
    "{% endfor %}\n"
    "[[Aus der Langzeitstatistik von Home Assistant. „Tage“ sagt, wie viele Tage sie "
    "kennt.||From the long-term statistics of Home Assistant. “Days” says how many "
    "days they know.]]\n"
    "{%- else -%}\n"
    "[[Noch keine Langzeitstatistik zum Strom.||"
    "No long-term statistics for the electricity yet.]]\n"
    "{%- endif %}\n"
)


MONTHS = (
    "{%- set rows = (state_attr(entity, 'months') or [])[:13] -%}\n"
    "{% if rows -%}\n"
    "[[**Heizstrom pro Heizgradtag** (je kälter der Monat, desto mehr Heizgradtage)||"
    "**Heating electricity per degree day** (the colder the month, the more degree "
    "days)]]"
    "\n\n"
    "| [[Monat | Tage | Heizstrom kWh | Heizgradtage||"
    "Month | Days | Heating kWh | Degree days]] | kWh/Kd |\n"
    "|:--|--:|--:|--:|--:|\n"
    "{% for row in rows -%}\n"
    "{% if row.days -%}\n"
    "| {{ row.month }} | {{ row.days }} | {{ show(row.heating_kwh, 0) }} "
    "| {{ show(row.degree_days, 0) }} | {{ show(row.kwh_per_kd, 2) }} |\n"
    "{% else -%}\n"
    "| {{ row.month }} | 0 | – | – | – |\n"
    "{% endif -%}\n"
    "{% endfor %}\n"
    "[[Es zählen nur Tage mit vollständigen Messwerten.||"
    "Only days with complete readings count.]]\n\n"
    "[[**Arbeitszahl je Monat** (Schätzung, für Trends)||"
    "**Performance factor per month** (estimate, for trends)]]\n\n"
    "| [[Monat | Heizen | Warmwasser | gesamt||"
    "Month | Heating | Hot water | Total]] |\n"
    "|:--|--:|--:|--:|\n"
    "{% for row in rows -%}\n"
    "| {{ row.month }} | {{ show(row.cop_heating) }} | {{ show(row.cop_hot_water) }} "
    "| {{ show(row.cop_total) }} |\n"
    "{% endfor %}\n"
    "[[„Gesamt“ zählt auch den Strom im Stillstand mit. Deshalb kann der Wert unter "
    "den beiden anderen liegen.||"
    "“Total” also counts the electricity at standstill. That is why it can be lower "
    "than the other two.]]\n"
    "{%- else -%}\n"
    "[[Noch keine vollständigen Tage. Die Tabelle füllt sich ab morgen.||"
    "No complete days yet. The table starts to fill tomorrow.]]\n"
    "{%- endif %}\n"
)
# Without a source for the heat output, there is no performance factor.
_COP_FROM = MONTHS.index("[[**Arbeitszahl je Monat**")
MONTHS_WITHOUT_COP = (
    MONTHS[:_COP_FROM].rstrip("\n")
    + "\n"
    + MONTHS[MONTHS.index("{%- else -%}", _COP_FROM) :]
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


HEATING_BANDS = (
    "{%- set rows = state_attr(entity, 'heating_bands') or [] -%}\n"
    "{% if rows -%}\n"
    "[[**Heizwasser je Außentemperatur** (nur beim Heizen)||"
    "**Heating water by outdoor temperature** (only while heating)]]\n\n"
    "| [[außen °C | Vorlauf °C | Rücklauf °C | Spreizung K<<flow>>||"
    "Outdoor °C | Supply °C | Return °C | Difference K<<flow_en>>]] |\n"
    "|:--|--:|--:|--:|<<align>>\n"
    "{% for row in rows -%}\n"
    "| {{ row.from }}&nbsp;[[bis||to]]&nbsp;{{ row.to }} "
    "| {{ show(row.supply) }} | {{ show(row['return']) }} "
    "| {{ show(row.spread) }} <<value>>|\n"
    "{% endfor %}\n"
    "{%- else -%}\n"
    "[[Noch zu wenig geheizt. Eine Zeile braucht 30 Minuten Heizbetrieb.||"
    "Not enough heating yet. A row needs 30 minutes of heating.]]\n"
    "{%- endif %}\n"
)


def _heating_bands(*, flow: bool) -> str:
    """Return the table, with the water flow only if there is a sensor for it."""
    parts = {
        "<<flow>>": " | Durchfluss l/min",
        "<<flow_en>>": " | Flow l/min",
        "<<align>>": "--:|",
        "<<value>>": "| {{ show(row.flow) }}{{ ' ⚠️' if row.flow_ok is false }} ",
    }
    text = HEATING_BANDS
    for mark, part in parts.items():
        text = text.replace(mark, part if flow else "")
    return text


CHANGES = (
    "{%- set rows = (state_attr(entity, 'changes') or [])[:30] -%}\n"
    "{% if rows -%}\n"
    "| [[Zeit | von | auf | außen °C||Time | from | to | Outdoor °C]] | |\n"
    "|:--|--:|--:|--:|:-:|\n"
    "{% for row in rows -%}\n"
    "| {{ as_timestamp(row.time) | "
    "timestamp_custom('[[%d.%m.||%d %b]] %H:%M') }} "
    "| {{ row['from'] }} | **{{ row.to }}** "
    "| {{ show(row.outdoor) }}{% if row.forecast %} ([[Prognose||forecast]]"
    "{{ ' ' ~ show(row.expected) if row.expected is defined }}){% endif %} "
    "| {{ {'changed': '✅', 'not_confirmed': '❗', 'external': '✋'}"
    ".get(row.result, '⏳') }} |\n"
    "{% endfor %}\n"
    "✅ [[bestätigt||confirmed]] · ❗ [[nicht bestätigt||not confirmed]] · "
    "⏳ [[läuft||running]] · ✋ [[von außen geändert||changed from outside]]\n"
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

**Was macht der Heizstab?** Sein Startpunkt wandert mit dem Startwert mit, denn die \
Wärmepumpe zählt ihn von dort aus. Bei dir springt er {{ diff }} GM tiefer an: mild \
bei {{ n(warm - diff) }}, Übergang bei {{ n(mild - diff) }}, kalt bei \
{{ n(cold - diff) }}. \
Könnte er durch einen neuen Startwert sofort anspringen, wartet die Automatik.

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

**What about the additional heat?** Its start point moves along with the start value, \
because the heat pump counts it from there. Yours starts {{ diff }} DM further down: \
mild at {{ n(warm - diff) }}, transition at {{ n(mild - diff) }}, cold at \
{{ n(cold - diff) }}. If a new start value could turn it on right away, the automation \
waits.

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


def _zones_note(
    own: Callable[[Platform, str], str | None],
    settings: Settings,
    add_heat_diff: float,
) -> str:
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
        # The sliders count in °C. With US units, Home Assistant shows them in °F,
        # then the saved value is used.
        f"{{%- set {name} = states('{own(Platform.NUMBER, key)}') | float({now}) "
        f"if state_attr('{own(Platform.NUMBER, key)}', 'unit_of_measurement') "
        f"!= '°F' else {now} -%}}"
        for name, (key, now) in values.items()
    ]
    lines.append(f"{{%- set diff = {add_heat_diff:.0f} -%}}")
    target = own(Platform.SENSOR, "target")
    lines.append(f"{{%- set above = state_attr('{target}', 'supply_above_target') -%}}")
    return "\n".join(lines) + ZONES_NOTE


COMPARE_NOTE = """\
{% set text = state_attr(entity, 'test') %}
{% if text %}{{ text }}

{% endif %}
[[**Wozu ein Vergleich?** Du willst wissen, ob ein anderer Startwert besser zu \
deinem Haus passt. Dafür müssen beide Werte beim selben Wetter laufen. Hier \
wechseln sie sich jede Woche ab. Dein normaler Startwert ist zuerst dran.

**So geht es:** Stell den Vergleichswert ein. Wähle dann oben, welche Zone du \
testen willst. Passt das Wetter noch nicht zu dieser Zone, wartet der Vergleich und \
beginnt später von selbst. Der Vergleichswert muss zwischen die Startwerte der \
Nachbarzonen passen. Die Automatik muss eingeschaltet sein.

**Was kostet das?** Höchstens einen zusätzlichen Schreibvorgang pro Woche und \
einen am Ende. Der Vergleich endet von selbst, spätestens 8 Wochen nach dem Beginn. \
Danach gilt wieder dein normaler Startwert. Alle Sicherheitsprüfungen gelten weiter.||\
**Why compare?** You want to know whether another start value suits your house \
better. For that, both values have to run in the same weather. Here they take \
turns every week. Your normal start value goes first.

**How it works:** Set the second value. Then choose above which zone you want to \
test. If the weather does not fit that zone yet, the comparison waits and begins \
later by itself. The second value has to fit between the start values of the \
neighboring zones. The automation has to be on.

**What does it cost?** At most one additional write per week and one at the end. \
The comparison ends by itself, 8 weeks after its beginning at the latest. Then your \
normal start value applies again. All safety checks still apply.]]
"""


SCHEDULE_NOTE = """\
[[**Wann ändert die Automatik etwas?** Sie vergleicht jede Minute, ob ein anderer \
Startwert besser zum Wetter passt. Bleibt das {settle} Stunden lang so, stellt sie \
ihn ein. Wird gerade Warmwasser gemacht oder taut die Wärmepumpe ab, wartet sie, \
bis das vorbei ist. Steht oben „Unbekannt“, ist gerade nichts zu ändern, oder \
die Automatik ist aus.

**Warum nicht sofort?** Den Startwert speichert die Wärmepumpe dauerhaft in einem \
Speicherbaustein (EEPROM). Der hält nur eine begrenzte Zahl von Schreibvorgängen \
aus, ähnlich wie ein Radiergummi, der sich mit jedem Mal abnutzt. NIBE nennt \
öffentlich keine Grenze. Vorsichtshalber ändert die Automatik den Wert nur \
selten. Ist der Baustein verbraucht, muss meist die Steuerplatine getauscht \
werden.

**Was macht die Sperrzeit?** Nach jedem Schreiben wartet die Automatik \
mindestens so lange, bevor sie wieder schreiben darf. Dazu gilt: nie mehr als zwei \
Schreibvorgänge in 24 Stunden. Änderungen <<in der App oder |>>am Display \
zählen mit. Nach zwei davon wartet die Automatik, bis der erste 24 Stunden her ist.||\
**When does the automation change something?** Every minute it compares whether \
another start value fits the weather better. If that stays the same for {settle} \
hours, it sets the new value. While hot water is being made or a defrost is \
running, it waits until that is over. If it says “Unknown” above, nothing has to \
change right now, or the automation is off.

**Why not right away?** The heat pump stores the start value permanently in a \
memory chip (EEPROM). The chip only lasts for a limited number of writes, a bit \
like an eraser that gets smaller every time you use it. NIBE does not publish a \
limit. As a precaution, the automation changes the value only rarely. If the chip \
is worn out, the control board usually has to be replaced.

**What does the lock do?** After every write, the automation waits at least this \
long before it may write again. On top of that, there are never more than two writes \
within 24 hours. Changes <<in the app or |>>on the display \
count too. After two of them, the automation waits \
until the first one is 24 hours old.]]"""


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
