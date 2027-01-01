"""What was changed, when and by whom.

The start value has its own list in the monitor, because every write counts there.
This one holds everything else: the sliders, the switches, the pause and the other
settings of the heat pump, for example the ventilation. It only watches and never
writes to the heat pump.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
import math
import re
from typing import Any

from .const import (
    CONF_COMPARE_VALUE,
    CONF_HYSTERESIS,
    CONF_LOCK_HOURS,
    CONF_REFERENCE_ROOM_TARGET,
    CONF_ROOM_TARGET,
    CONF_STAGE_COLD,
    CONF_STAGE_MILD,
    CONF_STAGE_WARM,
    CONF_T_HIGH,
    CONF_T_LOW,
    CONF_USE_FORECAST,
)
from .history import restore_items, stored_time
from .texts import Texts

type Value = str | float | bool

# So many changes are kept, and so many are shown.
LOG_SIZE = 200
ROWS_SHOWN = 30
# Moving a slider several times in a row is one change (our own value).
SAME_CHANGE = timedelta(minutes=5)
# At most so many changes of one entity or setting are added within a day (our own
# value). Otherwise a restless one would push everything else out of the list.
CHANGES_PER_DAY = 10
TEXT_MAX = 60

ENABLED = "enabled"
PAUSE = "pause"
COMPARE = "compare"
# Settings that a form can change too
SETTINGS = (
    CONF_STAGE_WARM,
    CONF_STAGE_MILD,
    CONF_STAGE_COLD,
    CONF_T_HIGH,
    CONF_T_LOW,
    CONF_HYSTERESIS,
    CONF_LOCK_HOURS,
    CONF_COMPARE_VALUE,
    CONF_ROOM_TARGET,
    CONF_REFERENCE_ROOM_TARGET,
    CONF_USE_FORECAST,
)

_NAMES: dict[str, tuple[str, str]] = {
    ENABLED: ("Automatik", "Automation"),
    PAUSE: ("Automatik pausieren", "Pause the automation"),
    COMPARE: ("Vergleich", "Comparison"),
    CONF_STAGE_WARM: ("Startwert mild", "Start value mild"),
    CONF_STAGE_MILD: ("Startwert Übergang", "Start value transition"),
    CONF_STAGE_COLD: ("Startwert kalt", "Start value cold"),
    CONF_T_HIGH: ("Grenze mild", "Threshold mild"),
    CONF_T_LOW: ("Grenze kalt", "Threshold cold"),
    CONF_HYSTERESIS: ("Puffer", "Buffer"),
    CONF_LOCK_HOURS: ("Sperrzeit", "Lock"),
    CONF_COMPARE_VALUE: ("Vergleichswert", "Comparison value"),
    CONF_ROOM_TARGET: ("Referenz Raumtemperatur", "Reference room temperature"),
    CONF_REFERENCE_ROOM_TARGET: (
        "Referenz im Referenzraum",
        "Reference in the reference room",
    ),
    CONF_USE_FORECAST: ("Wetterprognose", "Weather forecast"),
}
_DEGREE_MINUTES = ("GM", "DM")
_UNITS: dict[str, tuple[str, str]] = {
    CONF_STAGE_WARM: _DEGREE_MINUTES,
    CONF_STAGE_MILD: _DEGREE_MINUTES,
    CONF_STAGE_COLD: _DEGREE_MINUTES,
    CONF_COMPARE_VALUE: _DEGREE_MINUTES,
    CONF_T_HIGH: ("°C", "°C"),
    CONF_T_LOW: ("°C", "°C"),
    CONF_HYSTERESIS: ("K", "K"),
    CONF_LOCK_HOURS: ("h", "h"),
    CONF_ROOM_TARGET: ("°C", "°C"),
    CONF_REFERENCE_ROOM_TARGET: ("°C", "°C"),
}
_WORDS: dict[str, tuple[str, str]] = {
    "on": ("an", "on"),
    "off": ("aus", "off"),
    "1_day": ("1 Tag", "1 day"),
    "3_days": ("3 Tage", "3 days"),
    "7_days": ("7 Tage", "7 days"),
    "14_days": ("14 Tage", "14 days"),
    "30_days": ("30 Tage", "30 days"),
    "mild": ("mild", "mild"),
    "transition": ("Übergang", "transition"),
    "cold": ("kalt", "cold"),
}
_NUMBER = re.compile(r"-?\d{1,12}(\.\d{1,12})?")
# Characters that would break the table or format the text
_MARKUP = re.compile(r"[|<>\[\]{}*_`~\\\s]+")


class Actor(StrEnum):
    """Who changed something."""

    USER = "user"
    AUTOMATION = "automation"
    FORM = "form"
    ITSELF = "itself"
    OUTSIDE = "outside"


_ACTORS: dict[Actor, tuple[str, str]] = {
    Actor.USER: ("👤 von Hand", "👤 by hand"),
    Actor.AUTOMATION: ("⚙️ Automation oder Skript", "⚙️ automation or script"),
    Actor.FORM: ("📝 Formular", "📝 form"),
    Actor.ITSELF: ("🤖 von selbst", "🤖 by itself"),
    Actor.OUTSIDE: ("✋ von außen", "✋ from outside"),
}


def is_entity(key: str) -> bool:
    """Return whether a key is the ID of an entity and not one of our settings."""
    return "." in key


@dataclass(slots=True)
class ActivityLog:
    """Notices changes by comparing the values with those from before."""

    entries: list[dict[str, Any]] = field(default_factory=list)
    seen: dict[str, Value] = field(default_factory=dict)

    def note(
        self,
        now: datetime,
        values: Mapping[str, Value],
        actor: Actor,
        *,
        by: str | None = None,
        only: Collection[str] | None = None,
        name: str | None = None,
        unit: str | None = None,
    ) -> bool:
        """Compare the values with those from before. Return True if one is new.

        A value that was never seen is no change. With "only", changes of the other
        values are left for the next time.
        """
        changed = False
        for key, value in values.items():
            if key not in self.seen:
                self.seen[key] = value
                changed = True
                continue
            before = self.seen[key]
            if value == before or (only is not None and key not in only):
                continue
            self.seen[key] = value
            self._add(
                {
                    "time": now.isoformat(),
                    "key": key,
                    "from": before,
                    "to": value,
                    "actor": actor,
                    "by": by,
                    "name": name,
                    "unit": unit,
                }
            )
            changed = True
        return changed

    def _add(self, entry: dict[str, Any]) -> None:
        """Add a change, or continue the last one of the same slider.

        After too many changes within a day, those of an entity are left out. Of our
        own settings, the newest change of the same person or automation is replaced.
        So the list ends with the real value, and nobody removes changes of others.
        """
        now = stored_time(entry["time"])
        entity = is_entity(entry["key"])
        who = (entry["actor"], entry["by"])
        same = [
            (index, last)
            for index, last in enumerate(self.entries)
            if last["key"] == entry["key"]
        ]
        today = [
            index
            for index, last in same
            if (entity or (last["actor"], last["by"]) == who)
            and now - stored_time(last["time"]) < timedelta(days=1)
        ]
        index, last = same[-1] if same else (0, None)
        if (
            last is not None
            and entry["key"] in _UNITS
            and (last["actor"], last["by"]) == who
            and timedelta(0) <= now - stored_time(last["time"]) <= SAME_CHANGE
        ):
            del self.entries[index]
            entry["from"] = last["from"]
        elif len(today) >= CHANGES_PER_DAY:
            if entity:
                return
            del self.entries[today[-1]]
        if entry["from"] != entry["to"]:
            self.entries = [*self.entries, entry][-LOG_SIZE:]

    def forget_entities(self, keep: Collection[str]) -> None:
        """Stop comparing entities that are no longer selected."""
        self.seen = {
            key: value
            for key, value in self.seen.items()
            if not is_entity(key) or key in keep
        }

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable representation."""
        return {"entries": self.entries, "seen": self.seen}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ActivityLog:
        """Restore from the stored representation. Damaged entries are left out."""
        return cls(
            entries=restore_items("activity", data["entries"], _restore_entry),
            seen=dict(restore_items("activity", data["seen"].items(), _restore_seen)),
        )


def _checked(value: Any) -> Value:
    """Return a stored value or raise an error."""
    if isinstance(value, str) or (
        isinstance(value, (bool, int, float)) and math.isfinite(value)
    ):
        return value
    raise ValueError("Not a value")


def _restore_seen(item: tuple[Any, Any]) -> tuple[str, Value]:
    """Check one stored value or raise an error."""
    key, value = item
    return str(key), _checked(value)


def _restore_entry(item: dict[str, Any]) -> dict[str, Any]:
    """Check one stored change or raise an error."""
    stored_time(item["time"])
    if not isinstance(item["key"], str):
        raise TypeError("Not a key")
    for text in ("by", "name", "unit"):
        if item[text] is not None and not isinstance(item[text], str):
            raise TypeError("Not a text")
    return {
        **{key: item[key] for key in ("time", "key", "by", "name", "unit")},
        "from": _checked(item["from"]),
        "to": _checked(item["to"]),
        "actor": Actor(item["actor"]),
    }


def plain(text: str) -> str:
    """Return a text from outside so that it cannot break or format the table."""
    text = _MARKUP.sub(" ", text).strip()
    return text if len(text) <= TEXT_MAX else f"{text[: TEXT_MAX - 1]}…"


def _show(entry: Mapping[str, Any], value: Value, t: Texts) -> str:
    """Return a value as the user knows it."""
    if isinstance(value, bool):
        value = "on" if value else "off"
    unit = plain(entry["unit"] or "")
    if isinstance(value, str) and is_entity(entry["key"]) and _NUMBER.fullmatch(value):
        value = float(value)
    if isinstance(value, str):
        words = _WORDS.get(value) if not is_entity(entry["key"]) else None
        if words is None and value in ("on", "off"):
            words = _WORDS[value]
        shown = plain(value) if words is None else t(*words)
        return f"{shown} {unit}".strip()
    digits = 0 if float(value).is_integer() else 2
    if (own := _UNITS.get(entry["key"])) is not None:
        unit = t(*own)
    return f"{t.number(value, digits)} {unit}".strip()


def _by(actor: str, name: str | None, t: Texts) -> str:
    """Describe who made a change."""
    return f"⚙️ {plain(name)}" if name else t(*_ACTORS[Actor(actor)])


def _write_row(change: Mapping[str, Any], t: Texts) -> dict[str, str]:
    """Describe a change of the start value of the heat pump."""
    result = change["result"]
    if result == "external":
        # These keys are missing in data stored before version 1.31.0.
        by = _by(change.get("actor") or Actor.OUTSIDE, change.get("by"), t)
    else:
        icon = {"changed": "✅", "not_confirmed": "❗"}.get(result, "⏳")
        who = (
            t("Jetzt prüfen", "Check now")
            if change.get("by_hand") is True
            else t("Automatik", "Automation")
        )
        by = f"{icon} {who}"
    if change["outdoor"] is not None:
        outdoor = t.number(change["outdoor"])
        by += t(f", außen {outdoor} °C", f", outdoor {outdoor} °C")
    if change.get("forecast"):
        by += t(", Prognose", ", forecast")
        # This key is missing in data stored before version 1.22.3.
        if change.get("expected") is not None:
            by += f" {t.number(change['expected'])} °C"
    unit = t(*_DEGREE_MINUTES)
    return {
        "time": change["time"],
        "what": t("Startwert Wärmepumpe", "Start value heat pump"),
        "from": f"{t.number(change['from'], 0)} {unit}",
        "to": f"{t.number(change['to'], 0)} {unit}",
        "by": by,
    }


def _entry_row(entry: Mapping[str, Any], t: Texts) -> dict[str, str]:
    """Describe a change of a setting or of a selected entity."""
    names = _NAMES.get(entry["key"])
    return {
        "time": entry["time"],
        "what": t(*names) if names else plain(entry["name"] or entry["key"]),
        "from": _show(entry, entry["from"], t),
        "to": _show(entry, entry["to"], t),
        "by": _by(entry["actor"], entry["by"], t),
    }


def history_rows(
    entries: Iterable[Mapping[str, Any]], changes: Iterable[Mapping[str, Any]], t: Texts
) -> list[dict[str, str]]:
    """Return all changes in simple words, the newest first."""
    rows = [_entry_row(entry, t) for entry in entries]
    rows += [_write_row(change, t) for change in changes]
    # At the same time, the one that was added last is the newest.
    rows.reverse()
    rows.sort(key=lambda row: stored_time(row["time"]), reverse=True)
    return rows[:ROWS_SHOWN]
