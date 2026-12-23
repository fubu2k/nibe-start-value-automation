"""Defrosts in mild weather and their length: rating and push message."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.util import dt as dt_util

from custom_components.nibe_gm.dashboard_config import async_build_dashboard
from custom_components.nibe_gm.monitor import Monitor
from custom_components.nibe_gm.ratings import (
    Check,
    Level,
    Values,
    checks,
    mild_defrosts_unusual,
)
from custom_components.nibe_gm.texts import ENGLISH

from .conftest import HeatPump
from .test_control import press, setup, switch, value
from .test_safety import minutes, notifications

MILD = "Abtauungen bei mildem Wetter (14 Tage)"
LONGEST = "Längste Abtauung (14 Tage)"
HINT = (
    "Das Außengerät taut auch bei mildem Wetter oft ab. Prüfe, ob Laub oder "
    "Schmutz an den Lamellen hängt und ob die Luft frei strömen kann. Bleibt es "
    "so, frag deinen Heizungsbauer."
)
HINT_ENGLISH = (
    "The outdoor unit often defrosts even in mild weather. Check whether leaves or "
    "dirt are stuck to the fins and whether the air can flow freely. If it stays "
    "like this, ask your heating installer."
)
BERLIN = ZoneInfo("Europe/Berlin")
MORNING = datetime(2026, 12, 1, 6, tzinfo=UTC)


async def start(
    hass: HomeAssistant, entry: MockConfigEntry, **options: object
) -> list[ServiceCall]:
    """Set up with push messages and return the list that collects them."""
    calls = notifications(hass)
    data = {"title": "{{ title }}", "message": "{{ message }}"}
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            "notify_actions": [{"action": "notify.test", "data": data}],
            **options,
        },
    )
    await setup(hass, entry)
    return calls


async def defrost(
    hass: HomeAssistant,
    pump: HeatPump,
    freezer: FrozenDateTimeFactory,
    outdoor: float,
    length: int = 5,
) -> None:
    """Let one defrost run, seen by myUplink for the given minutes."""
    pump.set("outdoor_raw", outdoor)
    pump.set("defrost", 1)
    await minutes(hass, freezer, length)
    pump.set("defrost", 0)
    await minutes(hass, freezer, 1)


async def pause(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, **delta: float
) -> None:
    """Jump ahead in time."""
    freezer.tick(timedelta(**delta))
    await minutes(hass, freezer, 1)


def icon(entry: MockConfigEntry, name: str) -> str | None:
    """Return the icon of a row in the overview, None if it is missing."""
    rows = {row["name"]: row["icon"] for row in entry.runtime_data.data.checks}
    return rows.get(name)


# --- The whole way: heat pump, overview and push message ----------------------


@pytest.mark.parametrize("outdoor", [7.0, 7.1, 8.0, 10.0, 10.1, 12.0])
async def test_single_mild_defrost_is_normal(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    outdoor: float,
) -> None:
    """One defrost in mild weather is shown, but it is no reason to worry."""
    calls = await start(hass, entry)
    await defrost(hass, pump, freezer, outdoor)
    assert calls == []
    assert icon(entry, MILD) == ("ℹ️" if outdoor > 7 else None)
    assert HINT not in entry.runtime_data.data.summary_text


async def test_fourth_defrost_of_a_day_up_to_the_limit(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Three defrosts at 8 °C are fine, the fourth on the same day is not."""
    calls = await start(hass, entry)
    for _ in range(3):
        await defrost(hass, pump, freezer, 8.0)
        await pause(hass, freezer, minutes=60)
    assert calls == []
    assert icon(entry, MILD) == "ℹ️"
    await defrost(hass, pump, freezer, 10.0)
    assert [call.data["message"] for call in calls] == [HINT]
    assert icon(entry, MILD) == "⚠️"
    # The next one within 6 hours sends no second message.
    await defrost(hass, pump, freezer, 8.0)
    assert len(calls) == 1
    # A single one days later is normal again. The overview still remembers.
    await pause(hass, freezer, days=3)
    await defrost(hass, pump, freezer, 8.0)
    assert len(calls) == 1
    assert icon(entry, MILD) == "⚠️"
    await pause(hass, freezer, days=12)
    assert icon(entry, MILD) == "ℹ️"


async def test_second_defrost_above_the_limit(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Above +10 °C, the second defrost within 14 days is a warning."""
    calls = await start(hass, entry)
    await defrost(hass, pump, freezer, 10.5)
    await pause(hass, freezer, days=13)
    assert calls == []
    assert icon(entry, MILD) == "ℹ️"
    await defrost(hass, pump, freezer, 10.5)
    assert [call.data["message"] for call in calls] == [HINT]
    assert icon(entry, MILD) == "⚠️"
    # One at 8 °C is no new reason, even after the 6 hours.
    await pause(hass, freezer, hours=20)
    await defrost(hass, pump, freezer, 8.0)
    assert len(calls) == 1


async def test_defrosts_above_the_limit_too_far_apart(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Two defrosts above +10 °C with more than 14 days between are fine."""
    calls = await start(hass, entry)
    await defrost(hass, pump, freezer, 12.0)
    await pause(hass, freezer, days=14, hours=1)
    await defrost(hass, pump, freezer, 12.0)
    assert calls == []
    assert icon(entry, MILD) == "ℹ️"


async def test_limit_is_adjustable(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The option moves the limit for the rating and for the push message."""
    calls = await start(hass, entry, mild_defrost_limit=12.0)
    for _ in range(2):
        await defrost(hass, pump, freezer, 11.5)
        await pause(hass, freezer, days=1)
    assert calls == []
    assert icon(entry, MILD) == "ℹ️"
    for _ in range(2):
        await defrost(hass, pump, freezer, 12.5)
    assert len(calls) == 1
    assert icon(entry, MILD) == "⚠️"


async def test_long_defrosts_send_no_push(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Read every 5 minutes, a defrost of 6 minutes can look like 10."""
    calls = await start(hass, entry)
    await defrost(hass, pump, freezer, 0.0, length=10)
    assert icon(entry, LONGEST) == "ℹ️"
    for _ in range(2):
        await defrost(hass, pump, freezer, 0.0, length=5)
    await defrost(hass, pump, freezer, 0.0, length=10)
    # Two of four are not more than half.
    assert icon(entry, LONGEST) == "✅"
    await defrost(hass, pump, freezer, 0.0, length=10)
    assert icon(entry, LONGEST) == "⚠️"
    assert calls == []


async def test_push_switched_off(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Without the message in the settings, only the overview warns."""
    calls = await start(hass, entry, alerts=["alarm"])
    for _ in range(2):
        await defrost(hass, pump, freezer, 12.0)
    assert calls == []
    assert icon(entry, MILD) == "⚠️"


async def test_push_in_english(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The push message follows the language."""
    calls = await start(hass, entry, language="en")
    for _ in range(2):
        await defrost(hass, pump, freezer, 12.0)
    assert [dict(call.data) for call in calls] == [
        {"title": "❄️ Nibe: unusual defrost", "message": HINT_ENGLISH}
    ]


async def test_old_defrost_without_end(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A leftover without an end does not stop the next defrost."""
    calls = await start(hass, entry)
    monitor = entry.runtime_data._monitor
    monitor.defrost(dt_util.utcnow() - timedelta(days=20), True, 12.0)
    await defrost(hass, pump, freezer, 12.0)
    assert monitor.defrosts == []
    assert calls == []


@pytest.mark.parametrize("outdoor", [-1.0, 8.0, 12.0])
async def test_no_write_during_any_defrost(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    outdoor: float,
) -> None:
    """A defrost blocks the write, whether it is rated as normal or not."""
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    pump.set("outdoor_raw", outdoor)
    pump.set("defrost", 1)
    await press(hass, entry)
    assert pump.writes == []
    assert value(hass, entry, "last_result") == "defrost"


@pytest.mark.parametrize(
    ("language", "sentences"),
    [
        (
            "de",
            (
                (
                    "Das Außengerät ist immer etwas kälter als die Luft. Bei feuchtem "
                    "Wetter kann sich deshalb auch bei 6 bis 10 Grad Reif bilden. Die "
                    "Wärmepumpe taut ihn kurz ab. Das ist normal. Die angezeigte Dauer "
                    "ist ungefähr, weil neue Messwerte oft nur alle 5 Minuten kommen."
                ),
                "in der Regel frühestens nach 37 Minuten",
            ),
        ),
        (
            "en",
            (
                (
                    "The outdoor unit is always a little colder than the air. In damp "
                    "weather, frost can therefore form even at 6 to 10 degrees."
                ),
                "usually defrosts after 37 minutes of running at the earliest",
            ),
        ),
    ],
)
async def test_explanation_on_the_details_page(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    language: str,
    sentences: tuple[str, ...],
) -> None:
    """The Details page explains frost in mild weather and the rough length."""
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "language": language}
    )
    await setup(hass, entry)
    details = str(async_build_dashboard(hass, entry)["views"][1])
    for sentence in sentences:
        assert sentence in details


# --- Counting -----------------------------------------------------------------


def filled(*events: tuple[float, float | None, float]) -> Monitor:
    """Return a monitor with defrosts of (hours after MORNING, outdoor, minutes)."""
    monitor = Monitor()
    for hours, outdoor, length in events:
        begin = MORNING + timedelta(hours=hours)
        monitor.defrost(begin, True, outdoor)
        monitor.defrost(begin + timedelta(minutes=length), False, outdoor)
    return monitor


def test_mild_defrosts_are_counted_by_temperature() -> None:
    """+7 °C and the limit itself still belong to the colder side."""
    monitor = filled((0, 7.0, 5), (1, 7.1, 5), (2, 10.0, 5), (3, 10.1, 5), (4, None, 5))
    mild = monitor.mild_defrosts(MORNING + timedelta(hours=5), BERLIN, 10.0)
    assert (mild.total, mild.most_per_day, mild.above_limit) == (3, 3, 1)


def test_same_day_means_the_local_day() -> None:
    """23:30 and 00:30 in Berlin are two days, although it is one day in UTC."""
    # MORNING is 07:00 in Berlin.
    events = [(hours, 8.0, 5) for hours in (15.5, 16.5, 17.5, 18.5)]
    now = MORNING + timedelta(hours=20)
    monitor = filled(*events)
    assert monitor.mild_defrosts(now, BERLIN, 10.0).most_per_day == 2
    assert monitor.mild_defrosts(now, UTC, 10.0).most_per_day == 3


def test_long_defrosts_are_counted_from_8_minutes() -> None:
    """Only finished defrosts of the last 14 days count."""
    monitor = filled((0, 0.0, 9), (400, 0.0, 7.9), (401, 0.0, 8), (402, 0.0, 10))
    monitor.defrost(MORNING + timedelta(hours=403), True, 0.0)
    assert monitor.long_defrosts(MORNING + timedelta(hours=404)) == (3, 2)


# --- Limits of the rating -----------------------------------------------------


@pytest.mark.parametrize(
    ("per_day", "above_limit", "unusual"),
    [
        (0, 0, False),
        (3, 0, False),
        (4, 0, True),
        (1, 1, False),
        (1, 2, True),
        (3, 1, False),
    ],
)
def test_rules_for_mild_defrosts(per_day: int, above_limit: int, unusual: bool) -> None:
    """More than 3 on one day or at least 2 above the limit are unusual."""
    assert mild_defrosts_unusual(per_day, above_limit) is unusual
    (row,) = checks(
        Values(
            defrosts_mild=5,
            defrosts_mild_per_day=per_day,
            defrosts_above_limit=above_limit,
        )
    )
    assert row.name == MILD
    assert row.value == "5"
    assert row.level is (Level.NOTICE if unusual else None)
    assert row.hint == (HINT if unusual else "")


@pytest.mark.parametrize(
    ("limit", "german", "english"),
    [
        (
            10.0,
            "bis 3 an einem Tag, über +10 °C nur 1",
            "up to 3 on one day, above +10 °C only 1",
        ),
        (
            9.5,
            "bis 3 an einem Tag, über +9,5 °C nur 1",
            "up to 3 on one day, above +9.5 °C only 1",
        ),
    ],
)
def test_guide_value_names_the_limit(limit: float, german: str, english: str) -> None:
    """The table shows the limit from the settings."""
    values = Values(defrosts_mild=1, mild_defrost_limit=limit)
    assert checks(values)[0].guide == german
    assert checks(values, ENGLISH)[0].guide == english


def length_row(measured: int, long: int, longest: float = 10.0) -> Check:
    """Return the row about the longest defrost."""
    values = Values(
        defrost_longest=longest, defrosts_measured=measured, defrosts_long=long
    )
    return checks(values)[0]


@pytest.mark.parametrize(
    ("measured", "long", "level"),
    [
        (1, 1, None),
        (3, 3, None),
        (4, 0, Level.GOOD),
        (4, 2, Level.GOOD),
        (4, 3, Level.NOTICE),
        (5, 2, Level.GOOD),
        (5, 3, Level.NOTICE),
        (20, 20, Level.NOTICE),
    ],
)
def test_rules_for_the_length(measured: int, long: int, level: Level | None) -> None:
    """At least 4 defrosts, and more than half of them 8 minutes or longer."""
    row = length_row(measured, long)
    assert row.name == LONGEST
    assert row.level is level
    assert bool(row.hint) is (level is Level.NOTICE)
    assert (row.guide == "erst ab 4 Abtauungen") is (level is None)


@pytest.mark.parametrize(("longest", "text"), [(5.0, "5"), (5.4, "5"), (9.8, "10")])
def test_length_is_shown_as_rough(longest: float, text: str) -> None:
    """A length from readings every 5 minutes has no decimals."""
    assert length_row(4, 0, longest).value == f"ca. {text} min"
    values = Values(defrost_longest=longest)
    assert checks(values, ENGLISH)[0].value == f"about {text} min"
