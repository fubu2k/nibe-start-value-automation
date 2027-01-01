"""Cooling on the pages Overview, Details and Settings."""

from __future__ import annotations

from collections.abc import Callable

from homeassistant.const import Platform

from .const import (
    CONF_COOLING_CURVE,
    CONF_COOLING_HOURS,
    CONF_COOLING_OFFSET,
    CONF_COOLING_SUPPLY_CALC,
    CONF_COOLING_SWITCH_TIME,
    DEW_POINT_MARGIN,
)
from .dashboard_cards import (
    _MACRO,
    Card,
    _heading,
    _named,
    _note,
    _sentences,
    _shown_if,
    _shown_with,
    _template,
    _tile,
    _topic,
)
from .dashboard_texts import _VALUE_MACRO
from .menus import MENUS, Series
from .texts import Texts

_COOLING_SCHEDULE = """\
| | [[Kühlen||Cool]] | [[Pause danach||Pause after it]] |
|:--|:--|:--|
{% set pauses = state_attr(entity, 'pause') -%}
{% for time in state_attr(entity, 'cooling') or [] -%}
| {{ loop.index }} | **{{ time }}** | **{{ pauses[loop.index0] }}** |
{% endfor %}
[[**Das stellst du selbst am Display ein**, für jeden Tag gleich. \
<<enter>> Die Integration schreibt und schaltet nichts.||\
**You enter this on the display yourself**, the same for every day. \
<<enter>> The integration writes and switches nothing.]]

{{ state_attr(entity, 'reason') or '' }}"""


def _what_to_enter(t: Texts) -> str:
    """Say what to enter. For the S series, the manual leaves the meaning open."""
    menu = MENUS["cooling_schedule"]
    pauses = t(
        f"Trag die **Pausen** ein (Menü {menu.classic}).",
        f"Enter the **pauses** (menu {menu.classic}).",
    )
    if t.series is Series.CLASSIC:
        return pauses
    check = t(
        f"S-Serie (Menü {menu.s}): Lies zuerst den Hinweis unter dieser Karte.",
        f"S series (menu {menu.s}): read the note below this card first.",
    )
    return check if t.series is Series.S else f"{pauses} {check}"


def _why_pauses(t: Texts) -> Card | None:
    """Say why the pauses are entered, for the menus of the heat pump.

    Sources: user manuals VVM 310 (UHB DE 2235-1), VVM 500 (UHB DE 2321-2), SMO 40
    (UHB EN 1918-6) and VVM 320 (UHB EN 2028-7, pages 31 and 32), installer manual
    VVM S320 (IHB DE 2327-1, page 51).
    """
    menu = MENUS["cooling_schedule"]
    return _sentences(
        t("**Warum die Pausen?**", "**Why the pauses?**"),
        t(
            f"Bei VVM und SMO sperren die Zeiten in Menü {menu.classic} das Kühlen. So "
            "steht es in den Handbüchern der VVM 310, VVM 500 und SMO 40. Das der VVM "
            "320 ist nicht eindeutig, eine VVM 320 E im Betrieb macht es aber genauso.",
            f"On the VVM and SMO, the times in menu {menu.classic} block cooling. The "
            "manuals of the VVM 310, VVM 500 and SMO 40 say so. The one of the VVM "
            "320 is not clear, but a VVM 320 E in use does the same.",
        )
        if t.series is not Series.S
        else None,
        t(
            f"Bei der S-Serie legst du in Menü {menu.s} einen Modus mit eigenen "
            "Zeiten an. Ob er das Kühlen sperrt oder erlaubt, erklärt das Handbuch "
            "der VVM S320 nicht. **Das ist für die S-Serie nicht bestätigt.** Schau "
            "vorher in dein Handbuch oder frag deinen Heizungsbauer.",
            f"On the S series, you create a mode with its own times in menu {menu.s}. "
            "The manual of the VVM S320 does not explain whether it blocks or allows "
            "cooling. **This is not confirmed for the S series.** Look in your manual "
            "first or ask your heating installer.",
        )
        if t.series is not Series.CLASSIC
        else None,
        t(
            "Schau am nächsten Tag nach: Kühlt deine Wärmepumpe genau in den Pausen, "
            "trag stattdessen die Kühlzeiten ein.",
            "Check the next day: if your heat pump cools during the pauses instead, "
            "enter the times for cooling.",
        ),
    )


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
        _template(
            entity,
            _COOLING_SCHEDULE.replace("<<enter>>", _what_to_enter(t)),
            t,
        ),
        _why_pauses(t),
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


# Only on the page while there are hints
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
    cards = [_shown_if(heading, cooling_view, on=True)]
    if hints is not None:
        hints = _shown_if(hints, cooling_view, on=True)
        cards.append(_shown_with(hints, cooling_view, "has_hints"))
    if not present:
        return cards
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
            "ist ein Wert aus einem NIBE-Handbuch. Der richtige für dein Modell steht "
            "im Handbuch deiner Wärmepumpe.||"
            "The minimum water flow comes from your settings. The default is the "
            "value from a NIBE manual. The right one for your model is in the "
            "manual of your heat pump.]]"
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
    return [*cards, _shown_if(table, cooling_view, on=True)]


def _cooling_details(
    own: Callable[[Platform, str], str | None],
    cooling: Callable[[str], str | None],
    t: Texts,
) -> Card | None:
    """Build the topic with every reading for cooling, for the cooling season."""

    def reading(key: str, name: str, color: str) -> Card | None:
        """Build a tile for an own sensor."""
        return _tile(own(Platform.SENSOR, key), name, color=color)

    details = _topic(
        _heading(t("Kühlung", "Cooling"), "mdi:snowflake-thermometer", "title"),
        _named(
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
                "cooling_starts_today",
                t("Starts zum Kühlen heute", "Cooling starts today"),
                "orange",
            ),
            reading(
                "cooling_runtime_today",
                t("Laufzeit beim Kühlen heute", "Runtime while cooling today"),
                "green",
            ),
            reading(
                "cooling_runtime_per_start_today",
                t("Laufzeit je Kühlstart heute", "Runtime per cooling start today"),
                "green",
            ),
            reading(
                "cooling_runtime_per_start",
                t(
                    "Laufzeit je Kühlstart (Ø 7 Tage)",
                    "Runtime per cooling start (Ø 7 days)",
                ),
                "green",
            ),
            reading(
                "cooling_aborts_today",
                t("Abbrüche an der Grenze heute", "Stops at the limit today"),
                "red",
            ),
            reading(
                "cooling_abort_share",
                t("Anteil Abbrüche (7 Tage)", "Share of limit stops (7 days)"),
                "red",
            ),
            _tile(
                cooling(CONF_COOLING_SUPPLY_CALC),
                t("Vorlauf Soll beim Kühlen", "Supply target while cooling"),
                color="orange",
            ),
            reading(
                "cooling_supply_min",
                t("Mindestvorlauf beim Kühlen", "Minimum supply while cooling"),
                "purple",
            ),
            reading(
                "cooling_spread_today",
                t("Spreizung beim Kühlen heute", "Return − supply, cooling today"),
                "purple",
            ),
            reading(
                "cooling_flow_today",
                t("Durchfluss beim Kühlen heute", "Water flow while cooling today"),
                "cyan",
            ),
            reading(
                "cooling_frequency_today",
                t(
                    "Frequenz beim Kühlen heute (Ø)",
                    "Frequency while cooling today (Ø)",
                ),
                "green",
            ),
            reading(
                "cooling_cold_today",
                t("Erzeugte Kälte heute", "Cold produced today"),
                "blue",
            ),
            reading(
                "cooling_electricity_today",
                t("Strom für Kühlung heute", "Electricity for cooling today"),
                "amber",
            ),
            reading(
                "cooling_performance",
                t("Arbeitszahl Kühlen (7 Tage)", "Perf. factor cooling (7 days)"),
                "green",
            ),
            reading(
                "cooling_degree_days",
                t(
                    "Kühlbedarf gestern (Kühlgradtage)",
                    "Cooling need yesterday (degree days)",
                ),
                "amber",
            ),
            _tile(
                cooling(CONF_COOLING_HOURS),
                t("Kühlstunden insgesamt", "Cooling hours in total"),
                color="grey",
            ),
            _tile(
                cooling(CONF_COOLING_CURVE),
                t("Kühlkurve", "Cooling curve"),
                color="orange",
            ),
            _tile(
                cooling(CONF_COOLING_OFFSET),
                t("Verschiebung der Kühlkurve", "Offset of the cooling curve"),
                color="orange",
            ),
            _tile(
                cooling(CONF_COOLING_SWITCH_TIME),
                t("Wartezeit vor dem Umschalten", "Waiting time before switching"),
                color="grey",
            ),
            reading(
                "dew_point", t("Taupunkt im Raum", "Dew point in the room"), "teal"
            ),
            reading(
                "dew_point_margin",
                t("Abstand Vorlauf zum Taupunkt", "Supply margin to the dew point"),
                "teal",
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
                "Die Kühlkurve legt fest, wie kalt das Wasser bei welcher "
                "Außentemperatur wird. 0 heißt: Es gilt deine eigene Kurve. Die "
                "Verschiebung macht alles etwas wärmer oder kälter. Die Wartezeit "
                "vergeht mindestens zwischen Heizen und Kühlen. Alle drei stellst du "
                "an der Wärmepumpe ein.",
                "The cooling curve sets how cold the water gets at which outdoor "
                "temperature. 0 means: your own curve applies. The offset makes "
                "everything a little warmer or colder. The waiting time is the "
                "shortest wait between heating and cooling. You set all three on the "
                "heat pump.",
            )
        )
        if any(
            map(
                cooling,
                (CONF_COOLING_CURVE, CONF_COOLING_OFFSET, CONF_COOLING_SWITCH_TIME),
            )
        )
        else None,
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
    view = own(Platform.BINARY_SENSOR, "cooling_view")
    if details is None or view is None:
        return details
    # In winter, all of these readings are zero or unknown.
    return _shown_if(details, view, on=True)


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
                "Kühlung hat. Auch der Block „Kühlung“ auf der Seite „Details“ "
                "erscheint nur in der Kühl-Ansicht. Die Auswahl ändert nichts an "
                "der Wärmepumpe.",
                "Auto picks cooling in the cooling season, otherwise heating. The "
                "sensor “Cooling view active” shows what applies right now. It decides "
                "which charts the page “History” shows and whether the overview has "
                "figures for cooling. The topic “Cooling” on the page “Details” "
                "also only appears in the cooling view. The selection changes "
                "nothing on the heat pump.",
            )
        ),
    )
