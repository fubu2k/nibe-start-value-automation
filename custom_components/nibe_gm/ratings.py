"""Plain-language summary and ratings against guide values.

Free of Home Assistant imports. The texts are German on purpose: they are
meant for people without technical background and appear on the dashboard.

Sources of the guide values:
- Room temperature: Umweltbundesamt, about 20 °C in living areas, every degree
  more costs about 6 % heating energy.
- Performance factor: Fraunhofer ISE field test 2025 in existing buildings,
  annual mean 3.4 for air-to-water and 4.3 for brine-to-water (ground source).
  For water-to-water (ground water) there is no comparable field test, the trade
  press names 4.5 to 5.0.
- Starts: manufacturer information, 10 to 15 starts a day count as healthy.
- Runtime per cold start: below 10 minutes is proven harmful. The goal is set
  by the user, 90 minutes at least and 120 minutes by default.
- Cold starts per year: Fraunhofer ISE, 90 % of the plants below 5,500.
- Spread for underfloor heating 5 to 7 K (BWP, VdZ), minimum flow of the
  VVM 320 400 l/h (NIBE installer manual).
- Defrost of the F2040: ends after 8 min 20 s at the latest (NIBE).
- Performance factor: only compared within the same outdoor band, never a
  single day against an annual mean.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import IntEnum
from typing import Any

from .logic import CheckResult


class Level(IntEnum):
    """Traffic light. Higher means worse."""

    GOOD = 0
    NOTICE = 1
    PROBLEM = 2

    @property
    def key(self) -> str:
        """Return the state of the summary sensor."""
        return ("good", "notice", "problem")[self]


# Guide values: (good up to / from, still acceptable up to / from)
STARTS_GOOD, STARTS_ACCEPTABLE = 12, 20
ROOM_GOOD = (19.0, 21.5)
ROOM_ACCEPTABLE = (18.0, 23.0)
# Fraunhofer ISE field test: 90 % of the plants stay below 5,500 starts a year.
STARTS_PER_YEAR, STARTS_PER_YEAR_HIGH = 5500, 8000
DAYS_PER_YEAR = 365
# Runs below 10 minutes harm the compressor (EA Technology, BWP).
RUNTIME_HARMFUL = 10
# NIBE F2040 ends a defrost after 8 min 20 s at the latest.
DEFROST_LONG, DEFROST_NEAR_LIMIT = 6.0, 8.0
CURVE_STEP = 0.5
# Same outdoor band, compared with earlier months
COP_DROP_NOTICE, COP_DROP_PROBLEM = 0.05, 0.15
# Distance of the lowest degree minutes to the start of the add heat
MARGIN_GOOD, MARGIN_PROBLEM = 300, 100
# Underfloor heating: 5 to 7 K (BWP, VdZ); VVM 320 needs 400 l/h at least.
SPREAD_GOOD = (5, 7)
SPREAD_ACCEPTABLE = (3, 9)
FLOW_MIN, FLOW_ACCEPTABLE = 6.7, 6.0


@dataclass(frozen=True, slots=True)
class PumpType:
    """Guide values of a heat pump type."""

    name: str
    cop_guide: str
    cop_good: float
    cop_acceptable: float
    source: str


# Daily values in winter are lower than the annual mean, especially with outdoor
# air as source. The limits are therefore below the annual mean.
PUMP_TYPES = {
    "air_water": PumpType(
        "Luft/Wasser", "3,4 im Jahresmittel", 3.0, 2.0, "Fraunhofer ISE, Feldtest 2025"
    ),
    "brine_water": PumpType(
        "Erdwärme (Sole/Wasser)",
        "4,3 im Jahresmittel",
        3.8,
        3.0,
        "Fraunhofer ISE, Feldtest 2025",
    ),
    "water_water": PumpType(
        "Grundwasser (Wasser/Wasser)",
        "4,5 bis 5,0 im Jahresmittel",
        4.0,
        3.2,
        "Fachpresse, kein großer Feldtest",
    ),
}
COLD_ZONE = 2
MINUTES_PER_HOUR = 60

ICONS = {Level.GOOD: "✅", Level.NOTICE: "⚠️", Level.PROBLEM: "❗"}
ZONES = ("mildes Wetter", "die Übergangszeit", "kaltes Wetter")


@dataclass(frozen=True, slots=True)
class Check:
    """One value compared with its guide value."""

    name: str
    value: str
    guide: str
    # None: shown for information, without a guide value
    level: Level | None
    hint: str
    # Comfort is a matter of taste: only a clear deviation colors the light.
    comfort: bool = False

    def as_dict(self) -> dict[str, Any]:
        """Return the row for the dashboard table."""
        return {
            "name": self.name,
            "value": self.value,
            "guide": self.guide,
            "icon": "ℹ️" if self.level is None else ICONS[self.level],
            "hint": self.hint,
        }


def _number(value: float, digits: int = 1) -> str:
    """Format a number the German way."""
    return f"{value:.{digits}f}".replace(".", ",")


def _rate(good: bool, notice: bool) -> Level:
    """Return the level for the given conditions."""
    if good:
        return Level.GOOD
    return Level.NOTICE if notice else Level.PROBLEM


def _hours(minutes: float) -> str:
    """Write a duration the way people say it."""
    if minutes < MINUTES_PER_HOUR:
        return f"{minutes:.0f} min"
    if minutes % MINUTES_PER_HOUR == 0:
        return f"{minutes // MINUTES_PER_HOUR:.0f} h"
    return f"{_number(minutes / 60)} h"


@dataclass(frozen=True, slots=True)
class Values:
    """Everything the ratings look at. None means unknown."""

    cold_per_day: float | None = None
    run_length: float | None = None
    runtime_min: float = 90
    runtime_good: float = 120
    # Outdoor mean of the last 6 hours and the limit for mild weather
    outdoor_mean: float | None = None
    mild_from: float = 5.0
    defrosts_per_day: float | None = None
    defrost_longest: float | None = None
    defrosts_warm: int = 0
    room: float | None = None
    room_7d: float | None = None
    room_target: float = 21.0
    cop_today: float | None = None
    cop_month: float | None = None
    cop_earlier: float | None = None
    cop_band: int | None = None
    add_heat_hours: float | None = None
    add_heat_margin_min: float | None = None
    spread: float | None = None
    flow: float | None = None
    hot_water_top: float | None = None
    hot_water_min: float = 38.0
    legionella_days: float | None = None
    legionella_every: int = 14
    hot_water_share: float | None = None
    kwh_per_kd: float | None = None
    kwh_per_kd_previous: float | None = None
    alarm: bool | None = None
    pump_type: str = "air_water"


def _runtime(values: Values) -> Check | None:
    """Rate the runtime per cold start, staggered by the weather.

    Below 10 minutes harms the compressor, that is proven. Everything above is a
    question of efficiency. In mild weather the house needs little heat and
    short runs are hard to avoid, so they are only a notice there.
    """
    length = values.run_length
    if length is None:
        return None
    mild = values.outdoor_mean is not None and values.outdoor_mean >= values.mild_from
    if length < RUNTIME_HARMFUL:
        level = Level.PROBLEM
        hint = (
            f"Ein Lauf dauert im Schnitt nur {_hours(length)}. So kurze Läufe "
            "schaden dem Verdichter."
        )
    elif length >= values.runtime_good:
        level, hint = Level.GOOD, ""
    elif mild or length >= values.runtime_min:
        level = Level.NOTICE
        hint = f"Ein Lauf dauert im Schnitt {_hours(length)}. " + (
            "Bei mildem Wetter ist das kaum zu vermeiden."
            if mild
            else f"Ziel sind {_hours(values.runtime_good)}."
        )
    else:
        level = Level.PROBLEM
        hint = (
            f"Ein Lauf dauert im Schnitt nur {_hours(length)}. Ziel sind "
            f"mindestens {_hours(values.runtime_min)}. Ein tieferer Startwert "
            "(z. B. 20 GM weniger) verlängert die Läufe."
        )
    guide = (
        f"ab {RUNTIME_HARMFUL} min (mild), Ziel {_hours(values.runtime_good)}"
        if mild
        else f"mind. {_hours(values.runtime_min)}, Ziel {_hours(values.runtime_good)}"
    )
    return Check(
        "Laufzeit pro Kaltstart (Ø 14 Tage)", _hours(length), guide, level, hint
    )


def _starts(values: Values) -> list[Check]:
    """Rate the cold starts per day and per year."""
    per_day = values.cold_per_day
    if per_day is None:
        return []
    per_year = per_day * DAYS_PER_YEAR
    return [
        Check(
            "Kaltstarts pro Tag (Ø 14 Tage)",
            _number(per_day),
            f"bis {STARTS_GOOD}",
            _rate(per_day <= STARTS_GOOD, per_day <= STARTS_ACCEPTABLE),
            "Die Wärmepumpe springt öfter aus dem Stillstand an als nötig. "
            "Das kostet Lebensdauer.",
        ),
        Check(
            "Kaltstarts pro Jahr (hochgerechnet)",
            f"{per_year:,.0f}".replace(",", "."),
            f"unter {STARTS_PER_YEAR:,}".replace(",", "."),
            _rate(per_year <= STARTS_PER_YEAR, per_year <= STARTS_PER_YEAR_HIGH),
            "Mehr Starts als bei 9 von 10 Anlagen im Feldtest. Längere Läufe "
            "senken die Zahl.",
        ),
    ]


def _defrosts(values: Values) -> list[Check]:
    """Show the defrosts and rate their length."""
    rows = []
    if values.defrosts_per_day is not None:
        rows.append(
            Check(
                "Abtauungen pro Tag (Ø 14 Tage)",
                _number(values.defrosts_per_day),
                "je nach Wetter",
                None,
                "",
            )
        )
    if values.defrost_longest is not None:
        longest = values.defrost_longest
        rows.append(
            Check(
                "Längste Abtauung (14 Tage)",
                f"{_number(longest)} min",
                f"unter {_number(DEFROST_NEAR_LIMIT)} min (Grenze 8:20)",
                _rate(longest < DEFROST_LONG, longest < DEFROST_NEAR_LIMIT),
                "Eine Abtauung lief bis an die Zeitgrenze. Dann wird das Eis evtl. "
                "nicht ganz frei: Außengerät auf Eis und Laub prüfen.",
            )
        )
    if values.defrosts_warm:
        rows.append(
            Check(
                "Abtauungen über +7 °C (14 Tage)",
                str(values.defrosts_warm),
                "0",
                Level.NOTICE,
                "Über +7 °C muss die Luft-Wärmepumpe kaum abtauen. Lamellen "
                "verschmutzt oder ein Fühler falsch?",
            )
        )
    return rows


def _comfort(values: Values) -> list[Check]:
    """Rate the room temperature and give the heating curve hint."""
    rows = []
    if values.room is not None:
        room = values.room
        rows.append(
            Check(
                "Raumtemperatur",
                f"{_number(room)} °C",
                "etwa 20 °C",
                _rate(
                    ROOM_GOOD[0] <= room <= ROOM_GOOD[1],
                    ROOM_ACCEPTABLE[0] <= room <= ROOM_ACCEPTABLE[1],
                ),
                "Jedes Grad mehr kostet rund 6 % mehr Heizenergie."
                if room > ROOM_GOOD[1]
                else "Es ist kühler als üblich.",
                comfort=True,
            )
        )
    if values.room_7d is not None:
        diff = values.room_7d - values.room_target
        if diff >= CURVE_STEP:
            level = Level.NOTICE
            hint = (
                "Es ist im Schnitt wärmer als gewünscht. Heizkurve (Menü 1.30.1) "
                "um 1 senken prüfen. Das spart Strom."
            )
        elif diff <= -CURVE_STEP:
            level = Level.NOTICE
            hint = (
                "Es ist im Schnitt kühler als gewünscht. Heizkurve (Menü 1.30.1) "
                "um 1 anheben prüfen, nicht den Startwert ändern."
            )
        else:
            level, hint = Level.GOOD, ""
        rows.append(
            Check(
                "Heizkurve (Raum Ø 7 Tage)",
                f"{_number(values.room_7d)} °C",
                f"Wunsch {_number(values.room_target)} °C ± {_number(CURVE_STEP)}",
                level,
                hint,
                comfort=True,
            )
        )
    return rows


def _efficiency(values: Values) -> list[Check]:
    """Show the performance factor. Only compare like with like."""
    rows = []
    kind = PUMP_TYPES.get(values.pump_type, PUMP_TYPES["air_water"])
    if values.cop_today is not None:
        rows.append(
            Check(
                "Arbeitszahl heute (Schätzung)",
                _number(values.cop_today),
                kind.cop_guide,
                None,
                "",
            )
        )
    if values.cop_month is not None and values.cop_band is not None:
        band = f"{values.cop_band} bis {values.cop_band + 3} °C"
        # Zero would divide by zero and says nothing: treat it like no value.
        if not values.cop_earlier:
            level, guide, hint = None, "noch kein Vergleich", ""
        else:
            change = values.cop_month / values.cop_earlier - 1
            level = _rate(change >= -COP_DROP_NOTICE, change >= -COP_DROP_PROBLEM)
            guide = f"frühere Monate {_number(values.cop_earlier)}"
            hint = (
                f"Bei gleicher Außentemperatur ({band}) arbeitet die Anlage "
                f"{abs(change):.0%} schlechter als früher. Filter, Lamellen und "
                "Heizkurve prüfen."
            )
        rows.append(
            Check(
                f"Arbeitszahl Heizen bei {band} (Schätzung)",
                _number(values.cop_month),
                guide,
                level,
                hint,
            )
        )
    if values.kwh_per_kd is not None:
        guide = (
            f"Vormonat {_number(values.kwh_per_kd_previous, 2)}"
            if values.kwh_per_kd_previous is not None
            else "Vergleich mit Vormonaten"
        )
        rows.append(
            Check(
                "Strom pro Heizgradtag (Monat)",
                f"{_number(values.kwh_per_kd, 2)} kWh/Kd",
                guide,
                None,
                "",
            )
        )
    return rows


def _add_heat(values: Values) -> list[Check]:
    """Rate the electric add heat and how close it is."""
    rows = []
    if values.add_heat_hours is not None:
        rows.append(
            Check(
                "Heizstab (heute)",
                f"{_number(values.add_heat_hours)} h",
                "0 h",
                Level.GOOD if values.add_heat_hours == 0 else Level.NOTICE,
                "Der elektrische Heizstab hilft aus. Er braucht viel Strom.",
            )
        )
    margin = values.add_heat_margin_min
    if margin is not None:
        rows.append(
            Check(
                "Abstand zum Heizstab (knappster heute)",
                f"{margin:.0f} GM",
                f"mind. {MARGIN_GOOD} GM",
                _rate(margin >= MARGIN_GOOD, margin >= MARGIN_PROBLEM),
                "Die Gradminuten kamen dem Einsatzpunkt des Heizstabs nahe. "
                "Den kalten Startwert nicht weiter absenken.",
            )
        )
    return rows


def _circuit(values: Values) -> list[Check]:
    """Rate the spread and the flow while heating."""
    rows = []
    if values.spread is not None:
        spread = values.spread
        rows.append(
            Check(
                "Spreizung beim Heizen (heute)",
                f"{_number(spread)} K",
                f"{SPREAD_GOOD[0]} bis {SPREAD_GOOD[1]} K (Fußbodenheizung)",
                _rate(
                    SPREAD_GOOD[0] <= spread <= SPREAD_GOOD[1],
                    SPREAD_ACCEPTABLE[0] <= spread <= SPREAD_ACCEPTABLE[1],
                ),
                "Die Spreizung ist klein: Die Heizungspumpe läuft schneller als nötig."
                if spread < SPREAD_GOOD[0]
                else "Die Spreizung ist groß: Es fließt zu wenig Wasser. Ventile "
                "und Schmutzfilter prüfen.",
            )
        )
    if values.flow is not None:
        rows.append(
            Check(
                "Durchfluss beim Heizen (heute)",
                f"{_number(values.flow)} l/min",
                f"mind. {_number(FLOW_MIN)} l/min (400 l/h)",
                _rate(values.flow >= FLOW_MIN, values.flow >= FLOW_ACCEPTABLE),
                "Der Durchfluss liegt unter dem Mindestwert der VVM 320. "
                "Schmutzfilter und Pumpendrehzahl prüfen.",
            )
        )
    return rows


def _hot_water(values: Values) -> list[Check]:
    """Rate the hot water temperature and the legionella protection."""
    rows = []
    if values.hot_water_top is not None:
        top = values.hot_water_top
        rows.append(
            Check(
                "Warmwasser oben (BT7)",
                f"{_number(top)} °C",
                f"mind. {_number(values.hot_water_min, 0)} °C",
                Level.GOOD if top >= values.hot_water_min else Level.NOTICE,
                "Das Warmwasser ist gerade knapp. Meist lädt die Anlage gleich nach.",
                comfort=True,
            )
        )
    if values.legionella_days is not None:
        days = values.legionella_days
        rows.append(
            Check(
                "Legionellenschutz zuletzt",
                f"vor {_number(days)} Tagen",
                f"alle {values.legionella_every} Tage",
                Level.GOOD if days <= values.legionella_every else Level.NOTICE,
                "Der Speicher war länger nicht heiß genug. Periodische Erhöhung "
                "(Menü 2.9.1) prüfen.",
            )
        )
    if values.hot_water_share is not None:
        rows.append(
            Check(
                "Anteil Warmwasser am Strom (heute)",
                f"{values.hot_water_share:.0%}",
                "je nach Verbrauch",
                None,
                "",
            )
        )
    return rows


def checks(values: Values) -> list[Check]:
    """Compare the available values with the guide values."""
    result: list[Check] = []
    if values.alarm:
        result.append(
            Check(
                "Alarm der Wärmepumpe",
                "aktiv",
                "kein Alarm",
                Level.PROBLEM,
                "Die Wärmepumpe meldet einen Alarm. Schau in die myUplink-App oder "
                "aufs Display. Die Automatik schreibt solange nichts.",
            )
        )
    if (row := _runtime(values)) is not None:
        result.append(row)
    result += _starts(values)
    result += _defrosts(values)
    result += _comfort(values)
    result += _efficiency(values)
    result += _add_heat(values)
    result += _circuit(values)
    result += _hot_water(values)
    return result


def _when(moment: datetime, now: datetime) -> str:
    """Describe a point in time in everyday words."""
    days = (moment.date() - now.date()).days
    clock = moment.strftime("%H:%M")
    if days == 0:
        return f"heute um {clock} Uhr"
    if days == 1:
        return f"morgen um {clock} Uhr"
    return f"am {moment.strftime('%d.%m.')} um {clock} Uhr"


_STATUS_TEXTS: dict[CheckResult, tuple[Level, str]] = {
    CheckResult.OFFLINE: (
        Level.PROBLEM,
        (
            "Die Wärmepumpe ist gerade nicht erreichbar. Sie heizt trotzdem weiter. "
            "Prüfe Internet und myUplink-App, wenn das länger als einen Tag dauert."
        ),
    ),
    CheckResult.STALE: (
        Level.PROBLEM,
        (
            "Seit über 30 Minuten kommen keine neuen Messwerte. Die Automatik "
            "ändert solange nichts. Prüfe myUplink und das Internet."
        ),
    ),
    CheckResult.ALARM: (
        Level.PROBLEM,
        (
            "Die Wärmepumpe meldet einen Alarm. Die Automatik ändert solange "
            "nichts. Details stehen in der myUplink-App und am Display."
        ),
    ),
    CheckResult.BLOCKED: (
        Level.NOTICE,
        (
            "Der Netzbetreiber sperrt gerade die Wärmepumpe (Sperrzeit). Das ist "
            "normal und dauert meist bis zu 2 Stunden. Die Automatik wartet."
        ),
    ),
    CheckResult.MISSING_DATA: (
        Level.NOTICE,
        "Es fehlen gerade Messwerte. Deshalb ändert die Automatik nichts.",
    ),
    CheckResult.IMPLAUSIBLE: (
        Level.NOTICE,
        (
            "Einige Messwerte passen nicht zusammen. Deshalb ändert die Automatik "
            "nichts. Meist regelt sich das von selbst."
        ),
    ),
}


def summary(
    *,
    now: datetime,
    enabled: bool,
    status: CheckResult,
    last_result: CheckResult | None,
    paused_until: datetime | None,
    mean: float | None,
    heating_stop: float | None,
    current: int | None,
    stages: tuple[int, int, int],
    next_check: datetime | None,
    rows: list[Check],
) -> tuple[Level, str]:
    """Return the traffic light and a few simple sentences."""
    sentences: list[str] = []
    level = Level.GOOD

    if last_result is CheckResult.SELF_DISABLED and not enabled:
        return Level.PROBLEM, (
            "Die Automatik hat sich nach Fehlern selbst abgeschaltet. Die Wärmepumpe "
            "heizt normal weiter. Schau in der myUplink-App nach und schalte die "
            "Automatik danach wieder ein."
        )
    if status in _STATUS_TEXTS:
        level, text = _STATUS_TEXTS[status]
        sentences.append(text)

    if mean is not None and heating_stop is not None and mean >= heating_stop:
        sentences.append(
            f"Draußen ist es warm ({_number(mean)} °C). Die Heizung ruht, "
            "die Automatik wartet auf kältere Tage."
        )
    elif current in stages and mean is not None:
        zone = stages.index(current)
        reason = (
            "Die Wärmepumpe wartet dabei länger, bevor sie anspringt."
            if zone < COLD_ZONE
            else "Die Wärmepumpe springt dabei früher an, damit es warm bleibt."
        )
        sentences.append(
            f"Draußen sind es im Schnitt {_number(mean)} °C. Eingestellt ist die "
            f"Stufe für {ZONES[zone]}. {reason}"
        )

    if not enabled:
        sentences.append(
            "Die Automatik ist aus. Die Wärmepumpe heizt normal, nur der Startwert "
            "wird nicht angepasst."
        )
    elif paused_until is not None and now < paused_until:
        sentences.append(f"Die Automatik macht Pause bis {_when(paused_until, now)}.")
    elif next_check is not None:
        sentences.append(f"Nächste Prüfung {_when(next_check, now)}.")

    relevant = [
        row
        for row in rows
        if row.level is Level.PROBLEM or (bool(row.level) and not row.comfort)
    ]
    worst = max(relevant, key=lambda row: row.level or Level.GOOD, default=None)
    if worst is not None and worst.level is not None:
        level = max(level, worst.level)
        sentences.append(f"Hinweis: {worst.hint}")
    if level is Level.GOOD:
        sentences.insert(0, "Alles in Ordnung.")
    return level, " ".join(sentences)
