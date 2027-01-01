"""Plain-language summary and ratings against guide values.

Free of Home Assistant imports. The texts are meant for people without technical
background. They appear on the dashboard in German or English.

Sources of the guide values:
- Room temperature: compared with the temperature the user wants. As a rule of
  thumb, one degree more costs about 6 % more heating energy (Umweltbundesamt).
  The share can be higher in very well insulated houses.
- Performance factor: Fraunhofer ISE field test 2025 in existing buildings,
  annual mean 3.4 for air-to-water and 4.3 for brine-to-water (ground source).
  For water-to-water (ground water) there is no reliable reference value.
- Cold starts per day: up to 10 is our own target.
- Runtime per cold start: runs below 30 minutes need more electricity and put
  strain on the compressor. The 30 minutes are our own target, a lower minimum
  of the user counts too. The goal is set by
  the user, 45 minutes at least and 60 minutes by default (our own targets too).
- Cold starts per year: Fraunhofer ISE, 90 % of the plants below 5,500, measured
  in existing buildings.
- Hot water of at least 38 °C and legionella protection every 14 days: our own
  targets, adjustable.
- Spread 5 to 7 K at the heat output under design conditions, so on the coldest
  day (BWP, Leitfaden Hydraulik). A smaller spread is normal at low output. The
  limit between low and high output, 3 to 5 K and 3 to 8 K are our own values.
- Minimum flow while heating: F2040 installer manual (NIBE, IHB 231846-8),
  adjustable because every outdoor unit has its own.
- Defrost of the F2040: ends after 8 min 20 s at the latest (NIBE). How many
  defrosts in mild weather or of 8 minutes and longer are unusual are our own
  values. The length is rough, because myUplink often reports every 5 minutes.
- Performance factor: only compared within the same outdoor band, never a
  single day against an annual mean.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import IntEnum, StrEnum
import math
from typing import Any

from .const import (
    DEFAULT_DEFROST_FLOW_MIN,
    DEFAULT_FLOW_MIN,
    DEFAULT_HIGH_OUTPUT_FROM,
    DEFAULT_MILD_DEFROST_LIMIT,
    DEFROST_LONG_MINUTES,
    LEGIONELLA_MIN_DAYS,
    RUNTIME_HARMFUL,
)
from .history import RunSplit
from .logic import NO_READINGS, CheckResult
from .monitor import HotWaterStarts, UsualEnergy
from .texts import GERMAN, Texts


class Level(IntEnum):
    """Traffic light. Higher means worse."""

    GOOD = 0
    NOTICE = 1
    PROBLEM = 2

    @property
    def key(self) -> str:
        """Return the state of the summary sensor."""
        return ("good", "notice", "problem")[self]


class CurveAdvice(StrEnum):
    """What to do about the heating curve."""

    LOWER = "lower"
    OK = "ok"
    RAISE = "raise"
    # The house is too warm, but the reference room is too cool.
    SPREAD_HEAT = "spread_heat"


# Guide values: (good up to / from, still acceptable up to / from). The starts per
# day are our own targets.
STARTS_GOOD, STARTS_ACCEPTABLE = 10, 20
# Kelvin around the temperature the user wants
ROOM_GOOD = 1.0
ROOM_ACCEPTABLE = 2.0
# Fraunhofer ISE field test in existing buildings: 90 % of the plants stay below
# 5,500 starts a year.
STARTS_PER_YEAR, STARTS_PER_YEAR_HIGH = 5500, 8000
DAYS_PER_YEAR = 365
# Below this, the hours of the additional heat would read "0.0" (display only).
ADD_HEAT_SHOWN = 0.05
# Hot water this often soon after a run within 7 days gives a hint (our own value).
HOT_WATER_SOON_OFTEN = 3
# Our own values for defrosts in mild weather: still fine on one day, and unusual
# within 14 days if it is even warmer than the limit from the settings.
MILD_DEFROSTS_PER_DAY = 3
MILD_DEFROSTS_ABOVE_LIMIT = 2
# Defrosts needed before their length is rated (our own value)
DEFROSTS_MIN_COUNT = 4
CURVE_STEP = 0.5
# Same outdoor band, compared with earlier months
COP_DROP_NOTICE, COP_DROP_PROBLEM = 0.05, 0.15
# Distance of the lowest degree minutes to the start of the add heat
MARGIN_GOOD, MARGIN_PROBLEM = 300, 100
# At high output: 5 to 7 K (BWP, Leitfaden Hydraulik). The rest are our own values.
SPREAD_GOOD = (5, 7)
SPREAD_ACCEPTABLE = (3, 8)
SPREAD_LOW_OUTPUT = (3, 5)
# Minutes of readings a day needs before its spread or flow is rated
RATING_MIN_MINUTES = 30
# Defrosts are short, so less has to do there. A reading every 5 minutes is rough.
DEFROST_FLOW_MIN_MINUTES = 15


@dataclass(frozen=True, slots=True)
class PumpType:
    """Guide values of a heat pump type."""

    # Texts as (German, English)
    name: tuple[str, str]
    cop_guide: tuple[str, str]
    cop_good: float
    cop_acceptable: float
    source: tuple[str, str]


# The soft hyphen (\u00ad) keeps the table on the overview narrow enough.
# Daily values in winter are lower than the annual mean, especially with outdoor
# air as source. The limits are therefore below the annual mean.
PUMP_TYPES = {
    "air_water": PumpType(
        ("Luft/Wasser", "Air to water"),
        (
            "3,4 im Jahresmittel in Bestands\u00adhäusern",
            "3.4 as a yearly average in existing houses",
        ),
        3.0,
        2.0,
        ("Fraunhofer ISE, Feldtest 2025", "Fraunhofer ISE, field test 2025"),
    ),
    "brine_water": PumpType(
        ("Erdwärme (Sole/Wasser)", "Ground source (brine to water)"),
        (
            "4,3 im Jahresmittel in Bestands\u00adhäusern",
            "4.3 as a yearly average in existing houses",
        ),
        3.8,
        3.0,
        ("Fraunhofer ISE, Feldtest 2025", "Fraunhofer ISE, field test 2025"),
    ),
    "water_water": PumpType(
        ("Grundwasser (Wasser/Wasser)", "Ground water (water to water)"),
        ("kein gesicherter Vergleichswert", "no reliable reference value"),
        4.0,
        3.2,
        (
            "kein gesicherter Vergleichswert für Grundwasser",
            "no reliable reference value for ground water",
        ),
    ),
}
COLD_ZONE = 2
MINUTES_PER_HOUR = 60
ALARM_NAME = ("Alarm der Wärmepumpe", "Heat pump alarm")
# Also the beginning of the sentence about the status. The status card leaves out a
# hint that its text already contains. It names the alarm itself, because the status
# does not while the automation is off or paused.
ALARM_HINT = (
    (
        "Die Wärmepumpe meldet einen Alarm. Was du selbst prüfen kannst, steht auf der "
        "Übersicht."
    ),
    "The heat pump reports an alarm. What you can check yourself is on the overview.",
)

ICONS = {Level.GOOD: "✅", Level.NOTICE: "⚠️", Level.PROBLEM: "❗"}
ZONES = (
    ("mildes Wetter", "mild weather"),
    ("die Übergangszeit", "the transition between mild and cold"),
    ("kaltes Wetter", "cold weather"),
)


@dataclass(frozen=True, slots=True)
class Check:
    """One value compared with its guide value."""

    name: str
    value: str
    guide: str
    # None: shown for information, without a guide value
    level: Level | None
    hint: str
    # Comfort is a matter of taste: only a clear deviation colors the light. The
    # legionella protection uses this too, so it never turns the light yellow.
    comfort: bool = False
    # Shown on the overview even if everything is fine
    core: bool = False

    def as_dict(self) -> dict[str, Any]:
        """Return the row for the dashboard table."""
        return {
            "name": self.name,
            "value": self.value,
            "guide": self.guide,
            "icon": "ℹ️" if self.level is None else ICONS[self.level],
            "hint": self.hint,
            "core": self.core,
        }


def _rate(good: bool, notice: bool) -> Level:
    """Return the level for the given conditions."""
    if good:
        return Level.GOOD
    return Level.NOTICE if notice else Level.PROBLEM


def _hours(minutes: float, t: Texts) -> str:
    """Write a duration the way people say it."""
    if minutes < MINUTES_PER_HOUR:
        return f"{minutes:.0f} min"
    if minutes % MINUTES_PER_HOUR == 0:
        return f"{minutes // MINUTES_PER_HOUR:.0f} h"
    return f"{t.number(minutes / 60)} h"


@dataclass(frozen=True, slots=True)
class Values:
    """Everything the ratings look at. None means unknown."""

    cold_per_day: float | None = None
    run_length: float | None = None
    # Runs sorted by what they began with. The start value only decides when a run
    # for heating begins, so these are rated if they are known.
    run_split: RunSplit | None = None
    runtime_min: float = 45
    runtime_good: float = 60
    # Outdoor mean of the last 6 hours and the limit for mild weather
    outdoor_mean: float | None = None
    mild_from: float = 5.0
    defrosts_per_day: float | None = None
    defrost_longest: float | None = None
    # Of the last 14 days: with a known length, and of these 8 minutes or longer
    defrosts_measured: int = 0
    defrosts_long: int = 0
    # Above +7 °C: all, the day with the most, and those above the limit
    defrosts_mild: int = 0
    defrosts_mild_per_day: int = 0
    defrosts_above_limit: int = 0
    mild_defrost_limit: float = DEFAULT_MILD_DEFROST_LIMIT
    room: float | None = None
    room_7d: float | None = None
    room_target: float = 21.0
    # The sensor of the heat pump behind the room temperature, for example BT50
    room_sensor: str | None = None
    # Mean of the last 24 hours in a room of the user's choice
    reference_room: float | None = None
    reference_room_target: float = 21.0
    energy_today: float | None = None
    usual_energy: UsualEnergy | None = None
    cop_today: float | None = None
    cop_month: float | None = None
    cop_earlier: float | None = None
    cop_band: int | None = None
    add_heat_hours: float | None = None
    add_heat_margin_min: float | None = None
    # Spread of today at low and at high output
    spread_low: float | None = None
    spread_high: float | None = None
    spread_high_minutes: float = 0.0
    high_output_from: float = DEFAULT_HIGH_OUTPUT_FROM
    flow: float | None = None
    flow_minutes: float = 0.0
    flow_min: float = DEFAULT_FLOW_MIN
    # Of the last 14 days
    defrost_flow: float | None = None
    defrost_flow_minutes: float = 0.0
    defrost_flow_min: float = DEFAULT_DEFROST_FLOW_MIN
    hot_water_top: float | None = None
    hot_water_min: float = 38.0
    legionella_days: float | None = None
    legionella_every: int = 14
    # Full days with readings of BT6, the sensor that shows the heat-up
    legionella_recorded_days: int = 0
    hot_water_share: float | None = None
    hot_water_starts: HotWaterStarts | None = None
    kwh_per_kd: float | None = None
    kwh_per_kd_previous: float | None = None
    alarm: bool | None = None
    pump_type: str = "air_water"


def _runtime(values: Values, t: Texts) -> Check | None:
    """Rate the runtime per cold start, staggered by the weather.

    Runs below 30 minutes need more electricity and put strain on the compressor.
    That limit is our own target. In mild weather the house needs little heat and
    short runs are hard to avoid, so longer ones are only a notice there.
    """
    length = values.run_length
    name = t("Laufzeit pro Kaltstart (Ø 14 Tage)", "Runtime per cold start (Ø 14 days)")
    split = values.run_split
    if split is not None and split.heating.minutes is not None:
        length = split.heating.minutes
        name = t("Laufzeit beim Heizen", "Runtime while heating")
        name += _over(split.days, t)
    elif split is not None and split.hot_water.per_day > 0:
        # Only runs for hot water, as in summer. They do not depend on the start
        # value, so there is nothing to rate.
        return None
    if length is None:
        return None
    # After an outage the mean is missing for a while. Nobody knows then how strict
    # the rating may be, so it is the gentle one.
    unknown = values.outdoor_mean is None
    mild = values.outdoor_mean is not None and values.outdoor_mean >= values.mild_from
    # A lower target from the settings counts in mild weather as well.
    shortest = min(RUNTIME_HARMFUL, values.runtime_min)
    if length < shortest:
        level = Level.PROBLEM
        hint = t(
            f"Ein Lauf dauert im Schnitt nur {_hours(length, t)}. So kurze Läufe "
            "brauchen mehr Strom und belasten den Verdichter. Ein tieferer Startwert "
            "(z. B. 20 GM weniger) verlängert die Läufe.",
            f"On average, a run lasts only {_hours(length, t)}. Runs this short need "
            "more electricity and put strain on the compressor. A lower start value "
            "(e.g. by 20 DM) makes the runs longer.",
        )
    elif length >= values.runtime_good:
        level, hint = Level.GOOD, ""
    elif mild or unknown or length >= values.runtime_min:
        level = Level.NOTICE
        hint = t(
            f"Ein Lauf dauert im Schnitt {_hours(length, t)}. ",
            f"On average, a run lasts {_hours(length, t)}. ",
        ) + (
            t(
                "Bei mildem Wetter ist das kaum zu vermeiden. Gibt es auch zu viele "
                "Starts, hilft ein tieferer Startwert.",
                "In mild weather this is hard to avoid. If there are also too many "
                "starts, a lower start value helps.",
            )
            if mild
            else t(
                f"Ziel: {_hours(values.runtime_good, t)}. Ein etwas tieferer "
                "Startwert verlängert die Läufe.",
                f"Target: {_hours(values.runtime_good, t)}. A slightly lower start "
                "value makes the runs longer.",
            )
        )
    else:
        level = Level.PROBLEM
        hint = t(
            f"Ein Lauf dauert im Schnitt nur {_hours(length, t)}. Ziel sind "
            f"mindestens {_hours(values.runtime_min, t)}. Ein tieferer Startwert "
            "(z. B. 20 GM weniger) verlängert die Läufe.",
            f"On average, a run lasts only {_hours(length, t)}. The target is at "
            f"least {_hours(values.runtime_min, t)}. A lower start value (e.g. "
            "by 20 DM) makes the runs"
            " longer.",
        )
    guide = (
        t(
            f"mind. {_hours(shortest, t)} (mild), Ziel "
            f"{_hours(values.runtime_good, t)}",
            f"at least {_hours(shortest, t)} (mild), target "
            f"{_hours(values.runtime_good, t)}",
        )
        if mild
        else t(
            f"mind. {_hours(values.runtime_min, t)}, Ziel "
            f"{_hours(values.runtime_good, t)}",
            f"at least {_hours(values.runtime_min, t)}, target "
            f"{_hours(values.runtime_good, t)}",
        )
    )
    return Check(name, _hours(length, t), guide, level, hint, core=True)


def _over(days: float, t: Texts) -> str:
    """Say how many days an average is based on."""
    count = math.floor(days)
    return t(
        f" (Ø {count} Tag{'' if count == 1 else 'e'})",
        f" (Ø {count} day{'' if count == 1 else 's'})",
    )


def _starts(values: Values, t: Texts) -> list[Check]:
    """Rate the cold starts per day and per year."""
    per_day = values.cold_per_day
    if per_day is None:
        return []
    per_year = per_day * DAYS_PER_YEAR
    return [
        Check(
            t("Kaltstarts pro Tag (Ø 14 Tage)", "Cold starts per day (Ø 14 days)"),
            t.number(per_day),
            t(f"bis {STARTS_GOOD}", f"up to {STARTS_GOOD}"),
            _rate(per_day <= STARTS_GOOD, per_day <= STARTS_ACCEPTABLE),
            t(
                f"Die Wärmepumpe springt öfter an als unser Ziel von {STARTS_GOOD} "
                "Mal am Tag. Jeder Start belastet den Verdichter. Ein tieferer "
                "Startwert senkt die Zahl.",
                "The heat pump starts more often than our own target of "
                f"{STARTS_GOOD} times a day. Every start puts strain on the "
                "compressor. A lower start value brings the number down.",
            ),
            core=True,
        ),
        Check(
            t(
                "Kaltstarts pro Jahr (hochgerechnet)",
                "Cold starts per year (projected)",
            ),
            t.thousands(per_year),
            t(
                f"unter {t.thousands(STARTS_PER_YEAR)}",
                f"below {t.thousands(STARTS_PER_YEAR)}",
            ),
            _rate(per_year <= STARTS_PER_YEAR, per_year <= STARTS_PER_YEAR_HIGH),
            t(
                "Mehr Starts als bei 9 von 10 Anlagen im Feldtest (gemessen in "
                "Bestandshäusern). Ein tieferer Startwert verlängert die Läufe "
                "und senkt die Zahl.",
                "More starts than 9 out of 10 systems in the field test (measured "
                "in existing houses). A lower start value makes the runs longer "
                "and brings the number down.",
            ),
        ),
    ]


def mild_defrosts_unusual(per_day: int, above_limit: int) -> bool:
    """Tell if defrosts in mild weather are unusual, for rating and push message.

    The outdoor unit is colder than the air. In damp weather, frost is normal even
    at 6 to 10 °C, so only many on one day count. Above the limit it is rare.
    """
    return per_day > MILD_DEFROSTS_PER_DAY or above_limit >= MILD_DEFROSTS_ABOVE_LIMIT


def mild_defrosts_hint(t: Texts) -> str:
    """Say what is unusual and what to do, for rating and push message."""
    return t(
        "Das Außengerät taut auch bei mildem Wetter oft ab. Prüfe, ob Laub oder "
        "Schmutz an den Lamellen hängt und ob die Luft frei strömen kann. Bleibt "
        "es so, frag deinen Heizungsbauer.",
        "The outdoor unit often defrosts even in mild weather. Check whether leaves "
        "or dirt are stuck to the fins and whether the air can flow freely. If it "
        "stays like this, ask your heating installer.",
    )


def _defrosts(values: Values, t: Texts) -> list[Check]:
    """Show the defrosts, rate their length and those in mild weather."""
    rows = []
    if values.defrosts_per_day is not None:
        rows.append(
            Check(
                t("Abtauungen pro Tag (Ø 14 Tage)", "Defrosts per day (Ø 14 days)"),
                t.number(values.defrosts_per_day),
                t("je nach Wetter", "depends on the weather"),
                None,
                "",
            )
        )
    if values.defrost_longest is not None:
        rows.append(_defrost_length(values, values.defrost_longest, t))
    if values.defrosts_mild:
        limit = values.mild_defrost_limit
        degrees = t.number(limit, 0 if limit.is_integer() else 1)
        unusual = mild_defrosts_unusual(
            values.defrosts_mild_per_day, values.defrosts_above_limit
        )
        rows.append(
            Check(
                t(
                    "Abtauungen bei mildem Wetter (14 Tage)",
                    "Defrosts in mild weather (14 days)",
                ),
                str(values.defrosts_mild),
                t(
                    f"bis {MILD_DEFROSTS_PER_DAY} an einem Tag, über +{degrees} °C "
                    f"nur {MILD_DEFROSTS_ABOVE_LIMIT - 1}",
                    f"up to {MILD_DEFROSTS_PER_DAY} on one day, above +{degrees} °C "
                    f"only {MILD_DEFROSTS_ABOVE_LIMIT - 1}",
                ),
                Level.NOTICE if unusual else None,
                mild_defrosts_hint(t) if unusual else "",
            )
        )
    return rows


def _defrost_length(values: Values, longest: float, t: Texts) -> Check:
    """Show the longest defrost and rate how many of them were long.

    With a reading every 5 minutes, a defrost of 6 minutes looks like 5 or 10.
    A single long one says nothing, only most of them being long does.
    """
    level: Level | None = None
    hint = ""
    guide = t(
        f"erst ab {DEFROSTS_MIN_COUNT} Abtauungen",
        f"only after {DEFROSTS_MIN_COUNT} defrosts",
    )
    if values.defrosts_measured >= DEFROSTS_MIN_COUNT:
        level = Level.GOOD
        guide = t(
            f"meist unter {DEFROST_LONG_MINUTES} min (Grenze 8:20)",
            f"mostly below {DEFROST_LONG_MINUTES} min (limit 8:20)",
        )
        if values.defrosts_long * 2 > values.defrosts_measured:
            level = Level.NOTICE
            hint = t(
                "Die meisten Abtauungen dauern lange, etwa bis zur Zeitgrenze. Dann "
                "bleibt vielleicht Eis zurück. Prüfe das Außengerät auf Eis und Laub.",
                "Most defrosts take long, about up to the time limit. Some ice may "
                "then remain. Check the outdoor unit for ice and leaves.",
            )
    return Check(
        t("Längste Abtauung (14 Tage)", "Longest defrost (14 days)"),
        t(f"ca. {longest:.0f} min", f"about {longest:.0f} min"),
        guide,
        level,
        hint,
    )


def _difference(value: float, target: float) -> float:
    """Return how far a value is from its target, both as the table shows them.

    Otherwise a value could look fine and still get a warning. The limit itself is
    fine as well.
    """
    return round(round(value, 1) - round(target, 1), 1)


def curve_advice(
    room_7d: float | None,
    room_target: float,
    reference_room: float | None,
    reference_room_target: float,
) -> CurveAdvice | None:
    """Decide what to do about the heating curve. None without a room mean.

    The only place for this decision: the sensor and the ratings both use it. The
    house decides. The reference room only prevents the advice to lower the curve
    while that room is already too cool.
    """
    if room_7d is None:
        return None
    diff = _difference(room_7d, room_target)
    if diff < -CURVE_STEP:
        return CurveAdvice.RAISE
    if diff <= CURVE_STEP:
        return CurveAdvice.OK
    if (
        reference_room is not None
        and _difference(reference_room, reference_room_target) < -ROOM_GOOD
    ):
        return CurveAdvice.SPREAD_HEAT
    return CurveAdvice.LOWER


def _curve_hint(advice: CurveAdvice, t: Texts) -> str:
    """Explain the advice for the heating curve."""
    menu = t.menu("heating_curve")
    if advice is CurveAdvice.LOWER:
        return t(
            f"Es ist im Schnitt wärmer als der Referenzwert. Heizkurve ({menu}) "
            "um 1 senken prüfen. Das spart Strom.",
            "On average it is warmer than the reference value. Check lowering the "
            f"heating curve ({menu}) by 1. That saves electricity.",
        )
    if advice is CurveAdvice.RAISE:
        return t(
            f"Es ist im Schnitt kühler als der Referenzwert. Heizkurve ({menu}) "
            "um 1 anheben prüfen, nicht den Startwert ändern.",
            "On average it is cooler than the reference value. Check raising the "
            f"heating curve ({menu}) by 1. Do not change the start "
            "value for this.",
        )
    if advice is CurveAdvice.SPREAD_HEAT:
        return t(
            "Das Haus ist warm genug, der Referenzraum aber zu kühl. Verteile "
            "zuerst die Wärme besser, bevor du die Heizkurve senkst.",
            "The house is warm enough, but the reference room is too cool. "
            "Distribute the heat better first, before you lower the heating curve.",
        )
    return ""


def room_name(sensor: str | None, t: Texts) -> str:
    """Name the room temperature by the sensor of the heat pump it comes from."""
    if sensor is None:
        return t("Raumtemperatur", "Room temperature")
    if sensor == "BT50":
        return t("Raumfühler (BT50)", "Room sensor (BT50)")
    if sensor == "BT20":
        return t("Abluft (BT20)", "Exhaust air (BT20)")
    return t(f"Raumtemperatur ({sensor})", f"Room temperature ({sensor})")


def _comfort(values: Values, t: Texts) -> list[Check]:
    """Rate the room temperature and give the heating curve hint."""
    rows = []
    if values.room is not None:
        room = values.room
        diff = _difference(room, values.room_target)
        rows.append(
            Check(
                room_name(values.room_sensor, t),
                f"{t.number(room)} °C",
                t(
                    f"Referenz {t.number(values.room_target)} °C",
                    f"reference {t.number(values.room_target)} °C",
                ),
                _rate(
                    abs(diff) <= ROOM_GOOD,
                    abs(diff) <= ROOM_ACCEPTABLE,
                ),
                t(
                    "Ein Grad mehr kostet als Faustregel rund 6 % mehr Heizenergie "
                    "(Umweltbundesamt). In sehr gut gedämmten Häusern kann der "
                    "Anteil höher sein, die Strommenge ist aber klein. Ist es dir "
                    "zu warm, beachte die Zeile „Heizkurve“.",
                    "As a rule of thumb, one degree more costs about 6 % more "
                    "heating energy (German Environment Agency). In very well "
                    "insulated houses the share can be higher, but the amount of "
                    "electricity is small. If it is too warm for you, see the row "
                    "“Heating curve”.",
                )
                if diff > 0
                else t(
                    "Es ist kühler als der Referenzwert. Prüfe, ob Thermostate zu oder "
                    "Fenster offen sind. Bleibt es so, beachte die Zeile „Heizkurve“.",
                    "It is cooler than the reference value. Check whether thermostats "
                    "are closed or windows are open. If it stays like this, see the "
                    "row “Heating curve”.",
                ),
                comfort=True,
                core=True,
            )
        )
    advice = curve_advice(
        values.room_7d,
        values.room_target,
        values.reference_room,
        values.reference_room_target,
    )
    if values.room_7d is not None and advice is not None:
        rows.append(
            Check(
                t("Heizkurve (Raum Ø 7 Tage)", "Heating curve (room Ø 7 days)"),
                f"{t.number(values.room_7d)} °C",
                t(
                    f"Referenz {t.number(values.room_target)} °C ± "
                    f"{t.number(CURVE_STEP)}",
                    f"reference {t.number(values.room_target)} °C ± "
                    f"{t.number(CURVE_STEP)}",
                ),
                Level.GOOD if advice is CurveAdvice.OK else Level.NOTICE,
                _curve_hint(advice, t),
                comfort=True,
            )
        )
    if values.reference_room is not None:
        rows.append(_reference_room(values.reference_room, values, advice, t))
    return rows


def _too_cool_hint(advice: CurveAdvice | None, t: Texts) -> str:
    """Say step by step what helps a reference room that is too cool.

    In a house that is already too warm, raising the heating curve is no option.
    """
    steps = t(
        "Dieser Raum ist kühler als sein Referenzwert. 1. Sind die Ventile in diesem "
        "Raum ganz offen? 2. Sind andere Räume zu warm, dreh sie am "
        "Heizkreisverteiler etwas zu. Dann fließt hier mehr Wasser. Dabei muss "
        "insgesamt genug Wasser fließen. ",
        "This room is cooler than its reference value. 1. Are the valves in this room "
        "fully open? 2. If other rooms are too warm, close them a little at the "
        "heating manifold. Then more water flows here. Enough water has to flow "
        "overall. ",
    )
    if advice is not CurveAdvice.SPREAD_HEAT:
        steps += t(
            "3. Reicht das nicht, heb die Heizkurve um 1 an. ",
            "3. If that is not enough, raise the heating curve by 1. ",
        )
    return steps + t(
        "Warte nach jedem Schritt ein bis zwei Tage.",
        "Wait one to two days after each step.",
    )


def _reference_room(
    room: float, values: Values, advice: CurveAdvice | None, t: Texts
) -> Check:
    """Compare the reference room with its own target.

    It never gets worse than a notice, so it does not change the traffic light.
    """
    target = values.reference_room_target
    diff = _difference(room, target)
    if abs(diff) <= ROOM_GOOD:
        level, hint = Level.GOOD, ""
    elif diff > 0:
        level = Level.NOTICE
        hint = t(
            "Dieser Raum ist wärmer als sein Referenzwert. Stell zuerst den "
            "Thermostat in diesem Raum niedriger. Die Heizkurve wirkt auf das "
            "ganze Haus.",
            "This room is warmer than its reference value. Turn down the thermostat "
            "in this room first. The heating curve affects the whole house.",
        )
    else:
        level, hint = Level.NOTICE, _too_cool_hint(advice, t)
    return Check(
        t("Referenzraum (Ø 24 h)", "Reference room (Ø 24 h)"),
        f"{t.number(room)} °C",
        t(f"Referenz {t.number(target)} °C", f"reference {t.number(target)} °C"),
        level,
        hint,
        comfort=True,
    )


def _electricity(energy: float, usual: UsualEnergy | None, t: Texts) -> Check:
    """Compare the electricity of today with earlier days in similar weather.

    Only for information: today is not over yet, and hot water differs every day.
    """
    return Check(
        t("Strom heute bisher", "Electricity today so far"),
        f"{t.number(energy)} kWh",
        t("noch kein Vergleich", "nothing to compare yet")
        if usual is None
        else t(
            f"ganzer Tag bei {usual.outdoor} °C: rund {t.number(usual.kwh)} kWh",
            f"whole day at {usual.outdoor} °C: about {t.number(usual.kwh)} kWh",
        ),
        None,
        "",
        core=True,
    )


def _efficiency(values: Values, t: Texts) -> list[Check]:
    """Show the performance factor. Only compare like with like."""
    rows = []
    kind = PUMP_TYPES.get(values.pump_type, PUMP_TYPES["air_water"])
    if values.energy_today is not None:
        rows.append(_electricity(values.energy_today, values.usual_energy, t))
    if values.cop_today is not None:
        rows.append(
            Check(
                t(
                    "Arbeitszahl heute (Schätzung)",
                    "Performance factor today (estimate)",
                ),
                t.number(values.cop_today),
                t(*kind.cop_guide),
                None,
                "",
            )
        )
    if values.cop_month is not None and values.cop_band is not None:
        band = t(
            f"{values.cop_band} bis {values.cop_band + 3} °C",
            f"{values.cop_band} to {values.cop_band + 3} °C",
        )
        # Zero would divide by zero and says nothing: treat it like no value.
        if not values.cop_earlier:
            level, guide, hint = (
                None,
                t("noch kein Vergleich", "nothing to compare yet"),
                "",
            )
        else:
            # Rounded, so that exactly 5 % or 15 % less is not rated a level worse.
            change = round(values.cop_month / values.cop_earlier - 1, 4)
            level = _rate(change >= -COP_DROP_NOTICE, change >= -COP_DROP_PROBLEM)
            guide = t(
                f"frühere Monate {t.number(values.cop_earlier)}",
                f"earlier months {t.number(values.cop_earlier)}",
            )
            hint = t(
                f"Bei gleicher Außentemperatur ({band}) arbeitet die Anlage "
                f"{abs(change):.0%} schlechter als früher. Prüfe den "
                "Schmutzfilter, die Lamellen (Blechrippen) am Außengerät und die "
                "Heizkurve. Bleibt es so, frag deinen Heizungsbauer.",
                f"At the same outdoor temperature ({band}), the system works "
                f"{abs(change):.0%} worse than before. Check the dirt filter, "
                "the fins (thin metal plates) of the outdoor unit and the heating "
                "curve. If it stays like this, ask your heating installer.",
            )
        rows.append(
            Check(
                t(
                    f"Arbeitszahl Heizen bei {band} (Schätzung)",
                    f"Performance factor heating at {band} (estimate)",
                ),
                t.number(values.cop_month),
                guide,
                level,
                hint,
            )
        )
    if values.kwh_per_kd is not None:
        guide = (
            t(
                f"Vormonat {t.number(values.kwh_per_kd_previous, 2)}",
                f"last month {t.number(values.kwh_per_kd_previous, 2)}",
            )
            if values.kwh_per_kd_previous is not None
            else t("Vergleich mit Vormonaten", "compare with earlier months")
        )
        rows.append(
            Check(
                t(
                    "Heizstrom pro Heizgradtag (Monat)",
                    "Heating electricity per degree day (month)",
                ),
                f"{t.number(values.kwh_per_kd, 2)} kWh/Kd",
                guide,
                None,
                "",
            )
        )
    return rows


def _add_heat(values: Values, t: Texts) -> list[Check]:
    """Rate the electric add heat and how close it is."""
    rows = []
    if values.add_heat_hours is not None:
        rows.append(
            Check(
                t("Heizstab (heute)", "Additional heat (today)"),
                # A few minutes must not look like the "0 h" next to them.
                t("unter 0,1 h", "below 0.1 h")
                if 0 < values.add_heat_hours < ADD_HEAT_SHOWN
                else f"{t.number(values.add_heat_hours)} h",
                "0 h",
                Level.GOOD if values.add_heat_hours == 0 else Level.NOTICE,
                t(
                    "Der elektrische Heizstab hat heute mitgeheizt. Er braucht viel "
                    "Strom. Beim Legionellenschutz ist das normal. Sonst prüfe "
                    "Schmutzfilter und Heizkurve.",
                    "The electric immersion heater has helped with the heating "
                    "today. It uses a lot of electricity. During the legionella "
                    "protection this is normal. Otherwise check the dirt filter and "
                    "the heating curve.",
                ),
            )
        )
    margin = values.add_heat_margin_min
    if margin is not None:
        # Rated as it is shown: 299.6 reads "300" and is fine.
        margin = round(margin)
        rows.append(
            Check(
                t(
                    "Abstand zum Heizstab (knappster heute)",
                    "Margin to the additional heat (smallest today)",
                ),
                t(f"{margin:.0f} GM", f"{margin:.0f} DM"),
                t(f"mind. {MARGIN_GOOD} GM", f"at least {MARGIN_GOOD} DM"),
                _rate(margin >= MARGIN_GOOD, margin >= MARGIN_PROBLEM),
                t(
                    "Die Gradminuten (Minuspunkte) kamen dem Punkt nahe, an dem der "
                    "elektrische Heizstab anspringt. An sehr kalten Tagen kann das "
                    "vorkommen. Passiert es öfter, prüfe Schmutzfilter und Heizkurve "
                    "oder frag deinen Heizungsbauer.",
                    "The degree minutes (minus points) came close to the point where "
                    "the electric immersion heater starts. This can happen on very "
                    "cold days. If it happens more often, check the dirt filter and "
                    "the heating curve or ask your heating installer.",
                ),
            )
        )
    return rows


def _too_little_water(t: Texts, *, measured: bool = True) -> str:
    """Say what to do if too little water flows, or if it only seems so."""
    cause = (
        t("Es fließt zu wenig Wasser. ", "Too little water is flowing. ")
        if measured
        else t(
            "Vielleicht fließt zu wenig Wasser. ",
            "Maybe too little water is flowing. ",
        )
    )
    system, speed = t.menu("climate_system"), t.menu("pump_speed")
    return cause + t(
        "Prüfe Schmutzfilter und Ventile. Lass die Heizungspumpe auf Automatik. "
        "Bleibt es dabei, frag deinen Heizungsbauer nach den Pumpeneinstellungen "
        f"(Art des Heizsystems: {system}. Pumpendrehzahl bei {speed}).",
        "Check the dirt filter and the valves. Leave the heating pump on automatic. "
        "If nothing changes, ask your heating installer about the pump settings "
        f"(type of the heating system: {system}. Pump speed on {speed}).",
    )


def _too_early(t: Texts) -> str:
    """Say that a value is only rated later."""
    return t(
        f"erst ab {RATING_MIN_MINUTES} min Messzeit",
        f"only after {RATING_MIN_MINUTES} min of readings",
    )


def _rate_flow(values: Values) -> Level | None:
    """Rate the flow, None without enough readings.

    The heating pump regulates the flow itself, so too little is no alarm.
    """
    if values.flow is None or values.flow_minutes < RATING_MIN_MINUTES:
        return None
    return Level.GOOD if values.flow >= values.flow_min else Level.NOTICE


def _spread_high(values: Values, spread: float, t: Texts) -> Check:
    """Rate the spread at high output, once there are enough readings."""
    hint = ""
    guide = t(
        f"{SPREAD_GOOD[0]} bis {SPREAD_GOOD[1]} K bei viel Leistung",
        f"{SPREAD_GOOD[0]} to {SPREAD_GOOD[1]} K at high output",
    )
    # Between good and a warning, the row is only shown.
    level: Level | None = None
    if values.spread_high_minutes < RATING_MIN_MINUTES:
        guide = _too_early(t)
    elif SPREAD_GOOD[0] <= spread <= SPREAD_GOOD[1]:
        level = Level.GOOD
    elif spread < SPREAD_ACCEPTABLE[0]:
        level = Level.NOTICE
        hint = t(
            "Die Spreizung (Vorlauf minus Rücklauf) ist klein, obwohl die Wärmepumpe "
            "viel leistet. Prüfe, ob die Heizungspumpe auf Automatik steht.",
            "The difference between supply and return is small although the heat "
            "pump delivers a lot. Check that the heating pump is on automatic.",
        )
    elif spread > SPREAD_ACCEPTABLE[1]:
        level = Level.NOTICE
        # Only claim what has been measured.
        flow = _rate_flow(values)
        hint = (
            t(
                "Die Spreizung (Vorlauf minus Rücklauf) ist groß, aber es fließt "
                "genug Wasser. Bleibt es mehrere Tage so, frag deinen Heizungsbauer.",
                "The difference between supply and return is large, but enough water "
                "is flowing. If it stays like this for several days, ask your heating "
                "installer.",
            )
            if flow is Level.GOOD
            else t(
                "Die Spreizung (Vorlauf minus Rücklauf) ist groß. ",
                "The difference between supply and return is large. ",
            )
            + _too_little_water(t, measured=flow is not None)
        )
    return Check(
        t(
            f"Spreizung bei viel Leistung (heute, ab {values.high_output_from:.0f} Hz)",
            "Supply minus return at high output (today, from "
            f"{values.high_output_from:.0f} Hz)",
        ),
        f"{t.number(spread)} K",
        guide,
        level,
        hint,
    )


def _circuit(values: Values, t: Texts) -> list[Check]:
    """Show the spread by output and rate it with the flow while heating.

    At low output a small spread is normal, so it is never rated there.
    """
    rows = []
    if values.spread_low is not None:
        rows.append(
            Check(
                t(
                    "Spreizung bei wenig Leistung (heute)",
                    "Supply minus return at low output (today)",
                ),
                f"{t.number(values.spread_low)} K",
                t(
                    f"{SPREAD_LOW_OUTPUT[0]} bis {SPREAD_LOW_OUTPUT[1]} K bei wenig "
                    "Leistung",
                    f"{SPREAD_LOW_OUTPUT[0]} to {SPREAD_LOW_OUTPUT[1]} K at low output",
                ),
                None,
                "",
            )
        )
    if values.spread_high is not None:
        rows.append(_spread_high(values, values.spread_high, t))
    if values.flow is not None:
        level = _rate_flow(values)
        rows.append(
            Check(
                t("Durchfluss beim Heizen (heute)", "Water flow while heating (today)"),
                f"{t.number(values.flow)} l/min",
                _too_early(t)
                if level is None
                else t(
                    f"mind. {t.number(values.flow_min)} l/min",
                    f"at least {t.number(values.flow_min)} l/min",
                ),
                level,
                "" if level is None else _too_little_water(t),
            )
        )
    if values.defrost_flow is not None:
        rows.append(_defrost_flow(values, values.defrost_flow, t))
    return rows


def _defrost_flow(values: Values, flow: float, t: Texts) -> Check:
    """Rate the flow during defrosts. Then the heat pump needs more water."""
    level: Level | None = None
    guide = t(
        f"erst ab {DEFROST_FLOW_MIN_MINUTES} min Messzeit",
        f"only after {DEFROST_FLOW_MIN_MINUTES} min of readings",
    )
    if values.defrost_flow_minutes >= DEFROST_FLOW_MIN_MINUTES:
        level = Level.GOOD if flow >= values.defrost_flow_min else Level.NOTICE
        guide = t(
            f"mind. {t.number(values.defrost_flow_min)} l/min",
            f"at least {t.number(values.defrost_flow_min)} l/min",
        )
    return Check(
        t("Durchfluss beim Abtauen (14 Tage)", "Water flow while defrosting (14 days)"),
        f"{t.number(flow)} l/min",
        guide,
        level,
        t(
            "Beim Abtauen fließt zu wenig Wasser. Dann fehlt Wärme zum Schmelzen des "
            "Eises. Halte die Heizkreise offen, damit immer genug Wasser fließen kann, "
            "und prüfe den Schmutzfilter.",
            "Too little water flows while defrosting. Then there is not enough heat to "
            "melt the ice. Keep the heating circuits open, so that enough water can "
            "always flow, and check the dirt filter.",
        ),
    )


def _hot_water_runs(values: Values, t: Texts) -> list[Check]:
    """Show the runs that began with hot water. The start value has no influence."""
    split, starts = values.run_split, values.hot_water_starts
    if split is not None:
        hot_water = split.hot_water.per_day
        total = split.heating.per_day + hot_water
        over = _over(split.days, t)
    elif starts is not None:
        hot_water, total, over = starts.hot_water, starts.all, _over(starts.days, t)
    else:
        return []
    if not total:
        # "0 of 0" says nothing, for example shortly after the setup.
        return []
    depends = t("je nach Verbrauch", "depends on use")
    rows = [
        Check(
            t("Starts für Warmwasser", "Starts for hot water") + over,
            t(
                f"{t.number(hot_water)} von {t.number(total)} am Tag",
                f"{t.number(hot_water)} of {t.number(total)} a day",
            ),
            depends,
            None,
            "",
        )
    ]
    if split is not None and split.hot_water.minutes is not None:
        rows.append(
            Check(
                t(
                    "Laufzeit je Lauf für Warmwasser",
                    "Runtime per run for hot water",
                )
                + over,
                _hours(split.hot_water.minutes, t),
                depends,
                None,
                "",
            )
        )
    return rows


def _hot_water_starts(starts: HotWaterStarts, t: Texts) -> list[Check]:
    """Show how many starts for hot water could be avoided."""
    often = starts.soon >= HOT_WATER_SOON_OFTEN
    return [
        Check(
            t("Vermeidbare Starts für Warmwasser", "Avoidable starts for hot water")
            + t(
                f" ({starts.days} Tag{'' if starts.days == 1 else 'e'})",
                f" ({starts.days} day{'' if starts.days == 1 else 's'})",
            ),
            t(
                f"{starts.soon}-mal",
                "once" if starts.soon == 1 else f"{starts.soon} times",
            ),
            t(
                f"unter {HOT_WATER_SOON_OFTEN}-mal",
                f"fewer than {HOT_WATER_SOON_OFTEN} times",
            ),
            Level.NOTICE if often else None,
            t(
                "Der Verdichter sprang mehrmals für Warmwasser an, obwohl er kurz "
                "vorher noch gelaufen war. Jedes Mal ist das ein Start mehr. Mit dem "
                f"Zeitprogramm für Warmwasser ({t.menu('hot_water_schedule')}) kannst "
                "du das Laden auf eine andere Zeit legen. Reicht dir weniger "
                "Warmwasser, hilft auch ein sparsamerer Komfortmodus "
                f"({t.menu('hot_water_comfort')}).",
                "The compressor started for hot water several times although it had "
                "been running just before. Each time, that is one more start. With "
                f"the schedule for hot water ({t.menu('hot_water_schedule')}) you can "
                "move the charging to another time. If less hot water is enough for "
                "you, a more economical comfort mode helps too "
                f"({t.menu('hot_water_comfort')}).",
            ),
            comfort=True,
        ),
    ]


def _hot_water(values: Values, t: Texts) -> list[Check]:
    """Rate the hot water temperature and the legionella protection."""
    rows = []
    if values.hot_water_top is not None:
        top = values.hot_water_top
        rows.append(
            Check(
                t("Warmwasser oben (BT7)", "Hot water at the top (BT7)"),
                f"{t.number(top)} °C",
                t(
                    f"mind. {t.number(values.hot_water_min, 0)} °C",
                    f"at least {t.number(values.hot_water_min, 0)} °C",
                ),
                Level.GOOD if top >= values.hot_water_min else Level.NOTICE,
                t(
                    "Das Warmwasser ist gerade knapp. Meist lädt die Anlage "
                    "gleich nach. Bleibt es länger als 2 Stunden so, prüfe die "
                    "Warmwasser-Einstellungen <<in der myUplink-App|am Display>>.",
                    "There is little hot water left right now. Usually the heat "
                    "pump makes more soon. If it stays like this for more than 2 "
                    "hours, check the hot water settings <<in the myUplink app|on "
                    "the display>>.",
                ),
                comfort=True,
                core=True,
            )
        )
    if values.legionella_days is not None:
        days = values.legionella_days
        rows.append(
            Check(
                t("Legionellenschutz zuletzt", "Last legionella protection"),
                t(f"vor {t.number(days)} Tagen", f"{t.number(days)} days ago"),
                t(
                    f"alle {values.legionella_every} Tage",
                    f"every {values.legionella_every} days",
                ),
                Level.GOOD if days <= values.legionella_every else Level.NOTICE,
                t(
                    "Der Speicher war länger nicht heiß genug, um Legionellen "
                    "(Bakterien) abzutöten. Prüfe, ob die periodische Erhöhung "
                    f"eingeschaltet ist ({t.menu('periodic_increase')}).",
                    "The tank has not been hot enough for a while to kill legionella "
                    "(bacteria). Check whether the periodic increase is turned on "
                    f"({t.menu('periodic_increase')}).",
                ),
                comfort=True,
            )
        )
    elif values.legionella_recorded_days > max(
        LEGIONELLA_MIN_DAYS, values.legionella_every
    ):
        rows.append(
            Check(
                t("Legionellenschutz zuletzt", "Last legionella protection"),
                t("noch nicht erkannt", "not detected yet"),
                t(
                    f"alle {values.legionella_every} Tage",
                    f"every {values.legionella_every} days",
                ),
                Level.NOTICE,
                t(
                    "In den Aufzeichnungen war der Speicher noch nie heiß genug, um "
                    "Legionellen (Bakterien) abzutöten. Prüfe, ob die periodische "
                    f"Erhöhung eingeschaltet ist ({t.menu('periodic_increase')}). "
                    "Prüfe auch, ob der richtige Fühler gewählt ist (Warmwasser "
                    "laden, BT6). Du findest ihn in der Integration unter "
                    "Konfigurieren → Quellen, Auswertung und Wetterprognose.",
                    "In the recorded readings, the tank has never been hot enough to "
                    "kill legionella (bacteria). Check whether the periodic increase "
                    f"is turned on ({t.menu('periodic_increase')}). Also check whether "
                    "the right sensor is selected (hot water charging, BT6). You find "
                    "it in the integration under Configure → Sources, evaluation and "
                    "weather forecast.",
                ),
                comfort=True,
            )
        )
    rows += _hot_water_runs(values, t)
    if (starts := values.hot_water_starts) is not None:
        rows += _hot_water_starts(starts, t)
    if values.hot_water_share is not None:
        rows.append(
            Check(
                t(
                    "Anteil Warmwasser am Strom (heute)",
                    "Hot water share of electricity (today)",
                ),
                f"{values.hot_water_share:.0%}",
                t("je nach Verbrauch", "depends on use"),
                None,
                "",
            )
        )
    return rows


def checks(values: Values, t: Texts = GERMAN) -> list[Check]:
    """Compare the available values with the guide values."""
    result: list[Check] = []
    if values.alarm:
        result.append(
            Check(
                t(*ALARM_NAME),
                t("aktiv", "active"),
                t("kein Alarm", "no alarm"),
                Level.PROBLEM,
                t(*ALARM_HINT),
            )
        )
    if (row := _runtime(values, t)) is not None:
        result.append(row)
    result += _starts(values, t)
    result += _defrosts(values, t)
    result += _comfort(values, t)
    result += _efficiency(values, t)
    result += _add_heat(values, t)
    result += _circuit(values, t)
    result += _hot_water(values, t)
    return result


def _when(moment: datetime, now: datetime, t: Texts) -> str:
    """Describe a point in time in everyday words."""
    days = (moment.date() - now.date()).days
    clock = moment.strftime("%H:%M")
    if days == 0:
        return t(f"heute um {clock} Uhr", f"today at {clock}")
    if days == 1:
        return t(f"morgen um {clock} Uhr", f"tomorrow at {clock}")
    return t(f"am {t.day(moment)} um {clock} Uhr", f"on {t.day(moment)} at {clock}")


_STATUS_TEXTS: dict[CheckResult, tuple[Level, tuple[str, str]]] = {
    CheckResult.NOT_SAVED: (
        Level.PROBLEM,
        (
            (
                "Home Assistant konnte die Sperrzeit nicht speichern. Deshalb wurde "
                "nichts an die Wärmepumpe geschrieben. Prüfe den freien Speicherplatz "
                "und das Protokoll von Home Assistant."
            ),
            (
                "Home Assistant could not save the lock time. That is why nothing "
                "was written to the heat pump. Check the free disk space and the log "
                "of Home Assistant."
            ),
        ),
    ),
    CheckResult.OFFLINE: (
        Level.PROBLEM,
        (
            (
                (
                    "Die Wärmepumpe ist gerade nicht erreichbar. Sie heizt trotzdem "
                    "weiter. "
                    "Prüfe <<Internet und myUplink-App|Netzwerk und Verbindung>>, wenn "
                    "das länger als einen Tag dauert."
                ),
                (
                    "The heat pump cannot be reached right now. It keeps heating "
                    "anyway. If this lasts longer than a day, check your <<internet "
                    "and the myUplink app|network and the connection>>."
                ),
            )
        ),
    ),
    CheckResult.STALE: (
        Level.PROBLEM,
        (
            (
                (
                    "Die Messwerte sind veraltet: Seit über 30 Minuten kommen keine "
                    "neuen, oder sie stehen seit über 3 Stunden still. Die Automatik "
                    "ändert solange nichts. Prüfe <<myUplink und das "
                    "Internet|Verbindung und "
                    "Netzwerk>>."
                ),
                (
                    "The readings are outdated: there are no new ones for more than "
                    "30 minutes, or they have not changed for more than 3 hours. "
                    "Until they move again, the automation changes nothing. Check "
                    "<<myUplink and your internet|the connection and your network>>."
                ),
            )
        ),
    ),
    CheckResult.OUTDOOR_STALE: (
        Level.PROBLEM,
        (
            (
                "Der Außenfühler hat seit über 3 Stunden nichts gemeldet. Die "
                "Automatik ändert solange nichts. Prüfe den Fühler, zum Beispiel "
                "seine Batterie. Meldet er nur Änderungen? Dann hilft die Anleitung "
                "unter „Außenfühler“ („Outdoor sensor“)."
            ),
            (
                "The outdoor sensor has reported nothing for more than 3 hours. Until "
                "it does, the automation changes nothing. Check the sensor, for "
                "example its battery. Does it only report changes? Then the part "
                "“Outdoor sensor” of the guide helps."
            ),
        ),
    ),
    CheckResult.ALARM: (
        Level.PROBLEM,
        (
            (
                f"{ALARM_HINT[0]} Die Automatik ändert solange nichts.",
                (
                    f"{ALARM_HINT[1]} Until it is solved, the automation changes "
                    "nothing."
                ),
            )
        ),
    ),
    CheckResult.OUT_OF_RANGE: (
        Level.NOTICE,
        (
            (
                "Zum Wetter passt ein anderer Startwert, aber die Wärmepumpe erlaubt "
                "ihn nicht. Deshalb ändert die Automatik nichts. Stell den Startwert "
                "dieser Stufe unter „Einstellungen“ auf einen Wert, den die "
                "Wärmepumpe annimmt."
            ),
            (
                "Another start value fits the weather, but the heat pump does not "
                "allow it. So the automation changes nothing. Set the start value "
                "of that stage under “Settings” to a value the heat pump accepts."
            ),
        ),
    ),
    CheckResult.ADD_HEAT_NEAR: (
        Level.NOTICE,
        (
            (
                "Zum Wetter passt ein anderer Startwert. Mit ihm könnte aber sofort "
                "der elektrische Heizstab anspringen, weil sein Startpunkt "
                "mitwandert. Die Automatik wartet, bis die Wärmepumpe aufgeholt hat."
            ),
            (
                "Another start value fits the weather. But with it, the electric "
                "immersion heater could start right away, because its start point "
                "moves along. The automation waits until the heat pump has caught up."
            ),
        ),
    ),
    CheckResult.BLOCKED: (
        Level.NOTICE,
        (
            (
                (
                    "Der Netzbetreiber sperrt gerade die Wärmepumpe (Sperrzeit). Das "
                    "ist normal und dauert meist bis zu 2 Stunden. Die Automatik "
                    "wartet."
                ),
                (
                    "The grid operator is blocking the heat pump right now (utility "
                    "lock). This is normal and usually lasts up to 2 hours. The "
                    "automation is waiting."
                ),
            )
        ),
    ),
    CheckResult.MISSING_DATA: (
        Level.NOTICE,
        (
            (
                "Es fehlen gerade Messwerte. Deshalb ändert die Automatik nichts. "
                "Dauert das länger als eine Stunde, prüfe <<myUplink|die "
                "Verbindung>> und die gewählten "
                "Sensoren."
            ),
            (
                "Some readings are missing right now. That is why the automation "
                "changes nothing. If this lasts longer than an hour, check "
                "<<myUplink|the connection>> and the selected sensors."
            ),
        ),
    ),
    CheckResult.IMPLAUSIBLE: (
        Level.NOTICE,
        (
            (
                (
                    "Einige Messwerte passen nicht zusammen. Deshalb ändert die "
                    "Automatik nichts. Meist regelt sich das von selbst. "
                    "Dauert es länger als einen Tag, prüfe die gewählten Sensoren."
                ),
                (
                    "Some readings do not fit together. That is why the automation "
                    "changes nothing. This usually sorts itself out. If "
                    "it lasts longer than a day, check the selected sensors."
                ),
            )
        ),
    ),
}


_SHORT_OUTAGE_TEXT = (
    (
        "Die Verbindung zur Wärmepumpe ist gerade kurz weg. Meist ist sie nach "
        "wenigen Minuten wieder da. Die Wärmepumpe heizt normal weiter, die "
        "Automatik ändert solange nichts."
    ),
    (
        "The connection to the heat pump is gone for a moment. It usually comes "
        "back within a few minutes. The heat pump keeps heating normally. Until "
        "then, the automation changes nothing."
    ),
)
_BEFORE_NOT_SAVED = (
    CheckResult.DISABLED,
    CheckResult.PAUSED,
    CheckResult.OFFLINE,
    CheckResult.STALE,
    CheckResult.OUTDOOR_STALE,
    CheckResult.ALARM,
)


def _shown_status(status: CheckResult, last_result: CheckResult | None) -> CheckResult:
    """Return what to explain.

    A failed save concerns the last check. It is only news while the automation
    works and the heat pump itself has no problem.
    """
    if last_result is CheckResult.NOT_SAVED and status not in _BEFORE_NOT_SAVED:
        return last_result
    return status


def _status_text(
    status: CheckResult, last_result: CheckResult | None, *, short_outage: bool
) -> tuple[Level, tuple[str, str]] | None:
    """Return the traffic light and the sentence for a status, if it needs one."""
    if short_outage and status in (CheckResult.OFFLINE, CheckResult.MISSING_DATA):
        return Level.GOOD, _SHORT_OUTAGE_TEXT
    return _STATUS_TEXTS.get(_shown_status(status, last_result))


def long_outage(
    days: int, stages: tuple[int, int, int], thresholds: tuple[float, float], t: Texts
) -> str:
    """Say how to help yourself while the heat pump cannot be reached for days."""
    since = t("einem Tag", "a day") if days == 1 else t(f"{days} Tagen", f"{days} days")
    warm, mild, cold = stages
    high, low = (
        t.number(value, 0 if value.is_integer() else 1) for value in thresholds
    )
    return t(
        f"Seit {since} kommen keine Werte von der Wärmepumpe. Sie heizt mit dem "
        "zuletzt eingestellten Startwert weiter, die Automatik ändert nichts. Wird es "
        "deutlich kälter oder wärmer, stell den Startwert solange am Display ein "
        f"({t.menu('degree_minutes')}): {warm} über {high} °C, {mild} dazwischen, "
        f"{cold} unter {low} °C. Prüfe <<das Internet, die myUplink-App und die "
        "Anmeldung bei myUplink in Home Assistant|Netzwerk und Verbindung>>.",
        f"There have been no readings from the heat pump for {since}. It keeps heating "
        "with the last start value, the automation changes nothing. If it gets much "
        "colder or warmer, set the start value on the display in the meantime "
        f"({t.menu('degree_minutes')}): {warm} above {high} °C, {mild} in between, "
        f"{cold} below {low} °C. Check <<your internet, the myUplink app and the "
        "sign-in to myUplink in Home Assistant|the network and the connection>>.",
    )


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
    next_change: datetime | None,
    rows: list[Check],
    short_outage: bool = False,
    t: Texts = GERMAN,
) -> tuple[Level, str]:
    """Return the traffic light and a few simple sentences."""
    sentences: list[str] = []
    level = Level.GOOD

    if last_result is CheckResult.SELF_DISABLED and not enabled:
        return Level.PROBLEM, (
            t(
                "Die Automatik hat sich nach Fehlern selbst abgeschaltet. Die "
                "Wärmepumpe "
                "heizt normal weiter. Schau <<in der myUplink-App|am Display>> nach "
                "und schalte die "
                "Automatik danach wieder ein.",
                "The automation turned itself off after errors. The heat pump "
                "keeps heating normally. Check the <<myUplink app|display>> and then "
                "turn "
                "the automation on again.",
            )
        )
    if (
        row := _status_text(status, last_result, short_outage=short_outage)
    ) is not None:
        level, text = row
        sentences.append(t(*text))

    if mean is not None and heating_stop is not None and mean >= heating_stop:
        sentences.append(
            t(
                f"Draußen ist es warm ({t.number(mean)} °C). Die Heizung ruht, "
                "die Automatik wartet auf kältere Tage.",
                f"It is warm outside ({t.number(mean)} °C). The heating is resting, and"
                " the automation is waiting for colder days.",
            )
            if enabled
            else t(
                f"Draußen ist es warm ({t.number(mean)} °C). Die Heizung ruht.",
                f"It is warm outside ({t.number(mean)} °C). The heating is resting.",
            )
        )
    elif current in stages and mean is not None:
        zone = stages.index(current)
        reason = (
            t(
                "Die Wärmepumpe wartet dabei länger, bevor sie anspringt.",
                "The heat pump waits longer before it starts.",
            )
            if zone < COLD_ZONE
            else t(
                "Die Wärmepumpe springt dabei früher an, damit es warm bleibt.",
                "The heat pump starts sooner so that the house stays warm.",
            )
        )
        sentences.append(
            t(
                f"Draußen sind es im Schnitt {t.number(mean)} °C. Eingestellt ist die "
                f"Stufe für {t(*ZONES[zone])}. {reason}",
                f"The outdoor average is {t.number(mean)} °C. The stage for "
                f"{t(*ZONES[zone])} is set. {reason}",
            )
        )

    if not enabled:
        sentences.append(
            t(
                "Die Automatik ist aus. Die Wärmepumpe heizt normal, nur der Startwert "
                "wird nicht angepasst.",
                "The automation is off. The heat pump heats normally, only the "
                "start value is not adjusted.",
            )
            if status not in NO_READINGS
            # Without readings, nobody knows how the heat pump heats.
            else t("Die Automatik ist aus.", "The automation is off.")
        )
    elif paused_until is not None and now < paused_until:
        sentences.append(
            t(
                f"Die Automatik macht Pause bis {_when(paused_until, now, t)}.",
                "The automation is paused. It continues "
                f"{_when(paused_until, now, t)}.",
            )
        )
    elif next_change is not None and status is not CheckResult.OUT_OF_RANGE:
        when = _when(next_change, now, t)
        sentences.append(
            t(
                "Zum Wetter passt jetzt ein anderer Startwert. Die Automatik stellt "
                f"ihn frühestens {when} ein, wenn es dabei bleibt.",
                "Another start value fits the weather now. The automation sets it "
                f"{when} at the earliest, if it stays that way.",
            )
            if next_change > now
            else t(
                "Zum Wetter passt jetzt ein anderer Startwert. Die Automatik stellt "
                "ihn ein, sobald die Wärmepumpe bereit ist.",
                "Another start value fits the weather now. The automation sets it "
                "as soon as the heat pump is ready.",
            )
        )

    relevant = [
        row
        for row in rows
        if (row.level is Level.PROBLEM or (bool(row.level) and not row.comfort))
        # The status already says that there is an alarm.
        and not (status is CheckResult.ALARM and row.name == t(*ALARM_NAME))
    ]
    worst = max(relevant, key=lambda row: row.level or Level.GOOD, default=None)
    if worst is not None and worst.level is not None:
        level = max(level, worst.level)
        sentences.append(t(f"Hinweis: {worst.hint}", f"Note: {worst.hint}"))
    if level is Level.GOOD:
        sentences.insert(0, t("Alles in Ordnung.", "Everything is fine."))
    return level, " ".join(sentences)
