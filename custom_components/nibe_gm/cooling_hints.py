"""Hints for cooling in simple words, without Home Assistant.

Each hint says what is wrong, what the user can change and in which menu. The
integration only shows them. Nothing in this module writes or switches anything.

Every threshold here is our own value, not one from NIBE. The minimum water flow
and the targets for runs and starts come from the settings.

Sources of the menu numbers:
- VVM 320: user manual UHB EN 2028-7, installer manual IHB EN 2028-11
- S series: installer manual VVM S320, IHB EN 2327-1
- Release of cooling: installer manuals F2040 (IHB EN 1848-8, page 46), F2120
  (IHB EN 2214-1) and S2125 (IHB EN 2525-1)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TypedDict

from .const import DEW_POINT_MARGIN
from .cooling_schedule import SHORT_SHARE
from .texts import Texts

# Runs that ended within 7 days. With fewer, the runs are not rated.
RUNS_NEEDED = 10
# The target for the supply should stay this far above the minimum supply, in K.
TARGET_MARGIN = 2.0
# Percent of the runs that end at the limit
MANY_ABORTS = 50
# Minutes of readings today before the water flow is rated, as for heating
FLOW_MINUTES = 30
# Minutes today with the supply too close to the dew point
DEW_MINUTES = 10
# This many of the last full days were warm enough, but nothing was cooled. A
# day counts from this many hours above "start cooling" on.
WARM_DAYS_NEEDED = 3
WARM_DAYS_WINDOW = 7
WARM_HOURS = 6


class Hint(TypedDict):
    """One hint as the dashboard shows it."""

    title: str
    text: str
    steps: list[str]


@dataclass(frozen=True, slots=True, kw_only=True)
class HintValues:
    """What the hints look at. None means unknown."""

    # From the settings
    supply_min: float
    runtime_good: float
    starts_max: float
    flow_min: float
    # Over 7 days
    runs: int = 0
    abort_share: float | None = None
    runtime_per_start: float | None = None
    # Mean of the days before today on which the heat pump cooled
    starts_per_day: float | None = None
    # Mean target for the supply while the compressor cooled
    supply_target: float | None = None
    # Today
    flow: float | None = None
    flow_minutes: float = 0.0
    dew_minutes: float = 0.0
    # Warm days without any cooling. 0 if the heat pump cooled.
    idle_warm_days: int = 0
    # The card with the schedule says to check the cooling curve first
    curve_first: bool = False
    # Whether the heat pump uses an own cooling curve, None if nobody knows
    own_curve: bool | None = None


def cooling_hints(values: HintValues, t: Texts) -> list[Hint]:
    """Return the hints that apply, the most important one first."""
    hints = [_dew_point(values, t), _never_cools(values, t)]
    if values.runs >= RUNS_NEEDED:
        hints += [
            _low_flow(values, t),
            _target_too_low(values, t),
            # Runs that end at the limit are short as well. One hint is enough.
            _many_aborts(values, t) or _short_runs(values, t),
        ]
    return [hint for hint in hints if hint is not None]


def _degrees(value: float, t: Texts) -> str:
    """Write a temperature without a needless ",0"."""
    return f"{t.number(value, 0 if value == round(value) else 1)} °C"


def _target_is_low(values: HintValues) -> bool:
    """Return whether the target is known and close to the minimum supply."""
    return (
        values.supply_target is not None
        and round(values.supply_target - values.supply_min, 1) < TARGET_MARGIN
    )


def _is_short(values: HintValues) -> bool:
    """Return whether the runs are short, by the same rule as the schedule."""
    return (
        values.runtime_per_start is not None
        and values.runtime_per_start < SHORT_SHARE * values.runtime_good
    )


def _curve(values: HintValues, t: Texts) -> str:
    """Say how to set the cooling curve."""
    if values.supply_target is None or _target_is_low(values):
        wanted = _degrees(values.supply_min + TARGET_MARGIN, t)
        aim = t(
            f"dass das Wasser auch an heißen Tagen mindestens {wanted} haben soll",
            f"that the target for the water stays at {wanted} or more, also on hot "
            "days",
        )
    else:
        aim = t(
            "dass das Wasser etwas wärmer bleibt als jetzt",
            "that the water stays a little warmer than now",
        )
    if values.own_curve:
        return t(
            f"Deine Wärmepumpe nutzt eine eigene Kühlkurve. Stell sie so ein, {aim} "
            "(VVM 320: Menü 1.9.7.2, S-Serie: Menü 1.30.7).",
            f"Your heat pump uses an own cooling curve. Set it so {aim} (VVM 320: menu "
            "1.9.7.2, S series: menu 1.30.7).",
        )
    text = t(
        f"Stell die Kühlkurve so ein, {aim} (VVM 320: Menü 1.9.1.2, S-Serie: Menü "
        "1.30.2).",
        f"Set the cooling curve so {aim} (VVM 320: menu 1.9.1.2, S series: menu "
        "1.30.2).",
    )
    if values.own_curve is None:
        text += t(
            " Mit einer eigenen Kurve ist es Menü 1.9.7.2, S-Serie: 1.30.7.",
            " With your own curve it is menu 1.9.7.2, S series: 1.30.7.",
        )
    return text


def _pauses(values: HintValues, t: Texts) -> str:
    """Point to the card with the schedule, without naming any times."""
    if values.curve_first:
        return t(
            "Lass die Pausen, wie sie sind. Andere Zeiten helfen gerade wenig, siehe "
            "Karte „Empfohlenes Zeitprogramm Kühlung“ auf der Seite Verlauf.",
            "Leave the pauses as they are. Other times hardly help right now, see the "
            "card “Recommended cooling schedule” on the page History.",
        )
    return t(
        "Nutze Pausen, damit der Fußboden wieder Wärme aufnimmt. Die Zeiten stehen auf "
        "der Seite Verlauf in der Karte „Empfohlenes Zeitprogramm Kühlung“ (VVM 320: "
        "Menü 1.3.2, S-Serie: Menü 6.2).",
        "Use pauses, so that the floor takes up heat again. You find the times on the "
        "page History in the card “Recommended cooling schedule” (VVM 320: menu 1.3.2, "
        "S series: menu 6.2).",
    )


def _pump_speed(t: Texts) -> str:
    """Name the menu for the speed of the heating pump while cooling."""
    return t(
        "Prüfe die Pumpendrehzahl beim Kühlen (VVM 320: Menü 5.11.1.2, S-Serie: Menü "
        "7.1.2.2). Fließt mehr Wasser, kühlt es nicht so stark ab.",
        "Check the speed of the heating pump while cooling (VVM 320: menu 5.11.1.2, S "
        "series: menu 7.1.2.2). If more water flows, it does not get as cold.",
    )


def _dew_point(values: HintValues, t: Texts) -> Hint | None:
    """Warn if the water is so cold that the floor can get damp."""
    if values.dew_minutes < DEW_MINUTES:
        return None
    minutes, margin = round(values.dew_minutes), f"{DEW_POINT_MARGIN:.0f} K"
    return {
        "title": t("Der Fußboden kann feucht werden", "The floor can get damp"),
        "text": t(
            f"Heute war das Wasser zum Fußboden beim Kühlen {minutes} Minuten lang "
            f"weniger als {margin} wärmer als der Taupunkt. Am Taupunkt setzt sich "
            "Wasser aus der Luft ab.",
            f"Today, the water to the floor was less than {margin} warmer than the dew "
            f"point for {minutes} minutes while cooling. At the dew point, water from "
            "the air settles.",
        ),
        "steps": [
            t(
                "Stell den Mindestvorlauf für die Kühlung höher (VVM 320: Menü "
                "1.9.3.2, S-Serie: Menü 1.30.5). Trag den neuen Wert auch hier unter "
                "Konfigurieren → Kühlung ein.",
                "Raise the minimum supply temperature for cooling (VVM 320: menu "
                "1.9.3.2, S series: menu 1.30.5). Enter the new value here too, under "
                "Configure → Cooling.",
            ),
            t(
                "Lüfte bei schwülem Wetter weniger.",
                "Air the house less in humid weather.",
            ),
        ],
    }


def _never_cools(values: HintValues, t: Texts) -> Hint | None:
    """Say what to check if it is warm enough, but nothing is cooled."""
    days = values.idle_warm_days
    if days < WARM_DAYS_NEEDED:
        return None
    return {
        "title": t("Warm genug, aber keine Kühlung", "Warm enough, but no cooling"),
        "text": t(
            f"An {days} der letzten {WARM_DAYS_WINDOW} Tage war es draußen warm genug. "
            "Die Integration hat aber keinen Kühllauf gesehen.",
            f"On {days} of the last {WARM_DAYS_WINDOW} days it was warm enough "
            "outdoors. But the integration has not seen a cooling run.",
        ),
        "steps": [
            t(
                "Hat deine Wärmepumpe noch nie gekühlt? Dann muss dein Installateur "
                "die Kühlung einmal freischalten. F2040: Menü 5.11.1.1, S-Serie: Menü "
                "7.3.2.1. F2120 und S2125: DIP-Schalter S1 in der Außeneinheit.",
                "Has your heat pump never cooled before? Then your installer has to "
                "release cooling once. F2040: menu 5.11.1.1, S series: menu 7.3.2.1. "
                "F2120 and S2125: DIP switch S1 in the outdoor unit.",
            ),
            t(
                "Hat sie schon einmal gekühlt? Dann prüfe, ob Kühlen in der "
                "Betriebsart erlaubt ist (VVM 320: Menü 4.2, S-Serie: Menü 4.1) und ob "
                "die Pausen zu lang sind (VVM 320: Menü 1.3.2, S-Serie: Menü 6.2).",
                "Has it cooled before? Then check whether the operating mode allows "
                "cooling (VVM 320: menu 4.2, S series: menu 4.1) and whether the "
                "pauses are too long (VVM 320: menu 1.3.2, S series: menu 6.2).",
            ),
        ],
    }


def _low_flow(values: HintValues, t: Texts) -> Hint | None:
    """Say what to check if too little water flows while cooling."""
    if (
        values.flow is None
        or values.flow_minutes < FLOW_MINUTES
        or values.flow >= values.flow_min
    ):
        return None
    flow, wanted = t.number(values.flow), t.number(values.flow_min)
    return {
        "title": t(
            "Beim Kühlen fließt zu wenig Wasser",
            "Too little water flows while cooling",
        ),
        "text": t(
            f"Heute waren es im Mittel {flow} l/min. Mindestens {wanted} l/min sollten "
            "es sein.",
            f"Today it was {flow} l/min on average. It should be at least {wanted} "
            "l/min.",
        ),
        "steps": [
            t(
                "Reinige den Schmutzfilter und öffne die Heizkreise.",
                "Clean the dirt filter and open the heating circuits.",
            ),
            _pump_speed(t),
            t(
                "Hast du eine andere Außeneinheit als die F2040-8? Dann trag ihren "
                "Mindestdurchfluss unter Konfigurieren → Kühlung ein.",
                "Do you have another outdoor unit than the F2040-8? Then enter its "
                "minimum water flow under Configure → Cooling.",
            ),
        ],
    }


def _target_too_low(values: HintValues, t: Texts) -> Hint | None:
    """Warn if the cooling curve asks for water almost as cold as the limit."""
    if values.supply_target is None or not _target_is_low(values):
        return None
    target, limit = t.number(values.supply_target), _degrees(values.supply_min, t)
    return {
        "title": t(
            "Die Kühlkurve liegt zu nah an der Grenze",
            "The cooling curve is too close to the limit",
        ),
        "text": t(
            f"Das Wasser soll beim Kühlen im Mittel {target} °C haben (7 Tage). Bei "
            f"{limit} schaltet die Wärmepumpe ab. So endet ein Lauf schnell.",
            f"While cooling, the target for the water is {target} °C on average (7 "
            f"days). At {limit} the heat pump switches off. So a run ends quickly.",
        ),
        "steps": [_curve(values, t)],
    }


def _many_aborts(values: HintValues, t: Texts) -> Hint | None:
    """Say what helps if many runs end because the water got too cold."""
    if values.abort_share is None or values.abort_share < MANY_ABORTS:
        return None
    if (
        values.runtime_per_start is not None
        and values.runtime_per_start >= values.runtime_good
    ):
        # Long runs that a pause ends while the water is cold are no problem.
        return None
    share = f"{values.abort_share:.0f}"
    curve = (
        # The hint right above it says how.
        t(
            "Stell zuerst die Kühlkurve ein, wie oben beschrieben.",
            "Set the cooling curve first, as described above.",
        )
        if _target_is_low(values)
        else _curve(values, t)
    )
    text = t(
        f"{share} % der Kühlläufe in 7 Tagen endeten, weil das Wasser zum Fußboden zu "
        "kalt wurde.",
        f"{share}% of the cooling runs within 7 days ended because the water to the "
        "floor got too cold.",
    )
    if values.runtime_per_start is not None and _is_short(values):
        text += t(
            f" Ein Lauf dauert deshalb im Mittel nur {values.runtime_per_start:.0f} "
            f"Minuten. Dein Ziel sind {values.runtime_good:.0f}.",
            f" That is why a run only lasts {values.runtime_per_start:.0f} minutes on "
            f"average. Your target is {values.runtime_good:.0f}.",
        )
    return {
        "title": t("Viele Läufe enden an der Grenze", "Many runs end at the limit"),
        "text": text,
        "steps": [curve, _pauses(values, t), _pump_speed(t)],
    }


def _short_runs(values: HintValues, t: Texts) -> Hint | None:
    """Say what helps against short runs or many starts away from the limit."""
    short = _is_short(values)
    many = (
        values.starts_per_day is not None and values.starts_per_day > values.starts_max
    )
    if not short and not many:
        return None
    text = []
    if short:
        text.append(
            t(
                f"Ein Lauf dauert im Mittel {values.runtime_per_start:.0f} Minuten (7 "
                f"Tage). Dein Ziel sind {values.runtime_good:.0f}.",
                f"A run lasts {values.runtime_per_start:.0f} minutes on average (7 "
                f"days). Your target is {values.runtime_good:.0f}.",
            )
        )
    if many:
        text.append(
            t(
                f"An einem Kühltag startet sie im Mittel "
                f"{t.number(values.starts_per_day)}-mal. Dein Ziel sind höchstens "
                f"{values.starts_max:.0f} Starts.",
                f"On a day with cooling it starts {t.number(values.starts_per_day)} "
                f"times on average. Your target is at most {values.starts_max:.0f}.",
            )
        )
    later = t(
        "Lass die Kühlung später starten: Stell „Start aktive Kühlung“ in kleinen "
        "Schritten höher (VVM 320: Menü 1.9.5, S-Serie: Menü 7.1.10.3). Dann sind es "
        "weniger und längere Läufe.",
        "Let cooling start later: raise “start active cooling” in small steps (VVM "
        "320: menu 1.9.5, S series: menu 7.1.10.3). Then there are fewer and longer "
        "runs.",
    )
    first = [_curve(values, t)] if values.curve_first else []
    return {
        "title": (
            t("Die Kühlläufe sind kurz", "The cooling runs are short")
            if short
            else t("Viele Starts beim Kühlen", "Many starts while cooling")
        ),
        "text": " ".join(text),
        "steps": [*first, _pauses(values, t), later],
    }
