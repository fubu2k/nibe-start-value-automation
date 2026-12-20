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
- Starts and runtime: manufacturer information, 10 to 15 starts a day with 30 to
  60 minutes per run count as healthy, runs under 15 minutes as cycling.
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
RUNTIME_GOOD, RUNTIME_ACCEPTABLE = 30, 15
ROOM_GOOD = (19.0, 21.5)
ROOM_ACCEPTABLE = (18.0, 23.0)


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

ICONS = {Level.GOOD: "✅", Level.NOTICE: "⚠️", Level.PROBLEM: "❗"}
ZONES = ("mildes Wetter", "die Übergangszeit", "kaltes Wetter")


@dataclass(frozen=True, slots=True)
class Check:
    """One value compared with its guide value."""

    name: str
    value: str
    guide: str
    level: Level
    hint: str
    # Comfort is a matter of taste: only a clear deviation colors the light.
    comfort: bool = False

    def as_dict(self) -> dict[str, Any]:
        """Return the row for the dashboard table."""
        return {
            "name": self.name,
            "value": self.value,
            "guide": self.guide,
            "icon": ICONS[self.level],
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


def checks(
    *,
    starts_per_day: float | None,
    starts_today: int | None,
    runtime_today: float,
    room: float | None,
    cop_today: float | None,
    add_heat_hours: float | None,
    pump_type: str = "air_water",
) -> list[Check]:
    """Compare the available values with the guide values."""
    result: list[Check] = []
    if starts_per_day is not None:
        level = _rate(
            starts_per_day <= STARTS_GOOD, starts_per_day <= STARTS_ACCEPTABLE
        )
        result.append(
            Check(
                "Starts pro Tag (Ø 14 Tage)",
                _number(starts_per_day),
                "bis 12",
                level,
                "Die Wärmepumpe springt öfter an als nötig. Das kostet Lebensdauer.",
            )
        )
    if starts_today and runtime_today > 0:
        minutes = runtime_today / starts_today / 60
        level = _rate(minutes >= RUNTIME_GOOD, minutes >= RUNTIME_ACCEPTABLE)
        result.append(
            Check(
                "Laufzeit pro Start (heute)",
                f"{minutes:.0f} min",
                "30 bis 60 min oder länger",
                level,
                "Die Wärmepumpe läuft oft nur kurz. Das nennt man Takten.",
            )
        )
    if room is not None:
        level = _rate(
            ROOM_GOOD[0] <= room <= ROOM_GOOD[1],
            ROOM_ACCEPTABLE[0] <= room <= ROOM_ACCEPTABLE[1],
        )
        result.append(
            Check(
                "Raumtemperatur",
                f"{_number(room)} °C",
                "etwa 20 °C",
                level,
                "Jedes Grad mehr kostet rund 6 % mehr Heizenergie."
                if room > ROOM_GOOD[1]
                else "Es ist kühler als üblich.",
                comfort=True,
            )
        )
    if cop_today is not None:
        kind = PUMP_TYPES.get(pump_type, PUMP_TYPES["air_water"])
        level = _rate(cop_today >= kind.cop_good, cop_today >= kind.cop_acceptable)
        result.append(
            Check(
                "Arbeitszahl (heute)",
                _number(cop_today),
                kind.cop_guide,
                level,
                "Aus 1 kWh Strom wird weniger Wärme als üblich. "
                "An sehr kalten Tagen ist das normal.",
            )
        )
    if add_heat_hours is not None:
        level = Level.GOOD if add_heat_hours == 0 else Level.NOTICE
        result.append(
            Check(
                "Heizstab (heute)",
                f"{_number(add_heat_hours)} h",
                "0 h",
                level,
                "Der elektrische Heizstab hilft aus. Er braucht viel Strom.",
            )
        )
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
        if row.level is Level.PROBLEM or (row.level and not row.comfort)
    ]
    worst = max(relevant, key=lambda row: row.level, default=None)
    if worst is not None:
        level = max(level, worst.level)
        sentences.append(f"Hinweis: {worst.hint}")
    if level is Level.GOOD:
        sentences.insert(0, "Alles in Ordnung.")
    return level, " ".join(sentences)
