"""What the user can check during an alarm: on the overview and as a push message."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.template import Template

from custom_components.nibe_gm.alarm_help import (
    ALARMS,
    AlarmHelp,
    alarm_help,
    as_message,
)
from custom_components.nibe_gm.dashboard_config import async_build_dashboard
from custom_components.nibe_gm.logic import CheckResult
from custom_components.nibe_gm.ratings import (
    _STATUS_TEXTS,
    ALARM_HINT,
    Level,
    Values,
    checks,
    summary,
)
from custom_components.nibe_gm.texts import ENGLISH, GERMAN, Texts

from .conftest import HeatPump
from .test_control import entity_id, press, setup, switch
from .test_languages import assert_english
from .test_safety import ALARM, minutes, notifications

GENERAL = "Alarm der Wärmepumpe"


def get_help(code: int | None, t: Texts = GERMAN, **changes: bool) -> AlarmHelp:
    """Return the help, by default for an outdoor unit of the F series."""
    return alarm_help(code, **{"f_series": True, "outdoor_unit": True, **changes}, t=t)


def test_high_and_low_pressure_are_not_the_water_pressure() -> None:
    """Topping up water does not help against a low pressure alarm."""
    high, low = get_help(220), get_help(221)
    assert high["title"] == "Hochdruck (Nummer 220)"
    assert low["title"] == "Niederdruck (Nummer 221)"
    # The F2120 has numbers of its own for the same alarms.
    assert get_help(346)["steps"] == high["steps"]
    assert get_help(344)["steps"] == low["steps"]
    for found in (high, low):
        assert "nicht der Wasserdruck der Heizung" in found["text"]
    assert "0,5 bis 1,5 bar" in " ".join(high["steps"])
    assert "Schmutzfilter" in " ".join(high["steps"])
    assert "bar" not in " ".join(low["steps"])


def test_nothing_to_do_yourself() -> None:
    """Refrigerant is only for professionals, so there are no steps at all."""
    found = get_help(266)
    assert found == {**get_help(232), "title": found["title"]}
    assert found["steps"] == []
    assert "nur eine Fachkraft" in found["text"]
    assert "Das kannst du prüfen" not in as_message(found, GERMAN)
    assert found["service"] in as_message(found, GERMAN)


@pytest.mark.parametrize(
    ("code", "changes"),
    [
        (None, {}),
        (999, {}),
        # The S series uses the same numbers for other faults.
        (220, {"f_series": False}),
        (220, {"outdoor_unit": False}),
    ],
)
def test_general_help(code: int | None, changes: dict[str, bool]) -> None:
    """Without a number that is certain, the help does not guess."""
    found = get_help(code, **changes)
    assert found["title"].startswith(GENERAL)
    assert ("Nummer" in found["title"]) is (code is not None)
    steps = " ".join(found["steps"])
    for word in ("Display", "Luftfilter", "Schmutzfilter", "bar", "Sicherung"):
        assert word in steps
    assert ("Außeneinheit" in steps) is changes.get("outdoor_unit", True)


def test_filter_overheating_and_frost() -> None:
    """These three come from the indoor unit and have help of their own."""
    clean = get_help(184)
    assert clean["title"] == "Luftfilter reinigen (Nummer 184)"
    assert "Nimm kein Wasser" in clean["steps"][0]
    hot = get_help(52)
    assert hot["steps"] == []
    # The additional heat cannot take over, so nobody is told to use it.
    assert "Hilfsbetrieb" not in hot["service"]
    assert "Hilfsbetrieb" in get_help(220)["service"]
    # The menus of both series as long as nobody knows which one it is
    assert "Menü 4.2, S-Serie: Menü 4.1" in get_help(180)["steps"][0]
    places = " ".join(get_help(180)["places"])
    assert "Frühere Alarme findest du in Menü 3.4" in places
    assert "VVM S320" in places
    assert "{" not in " ".join((*get_help(180)["steps"], places))
    # A reminder comes back regularly. That is no reason to call the service.
    assert "das ist normal" in clean["steps"][1]
    assert "ruf den Service" not in " ".join(clean["steps"])
    assert "gleich nach dem Reinigen" in clean["service"]
    for code in (1, 15, 39):
        assert get_help(code)["title"].startswith("Fühler")
    # Numbers that the alarm list of NIBE does not name get no guessed meaning.
    for code in (4, 13, 30, 32):
        assert get_help(code)["title"].startswith(GENERAL)


def test_places() -> None:
    """Each step says where to look, and each place appears once."""
    places = get_help(None)["places"]
    assert len(places) == len(set(places)) == 8
    everything = " ".join(places)
    for word in ("Display", "Druckanzeige (bar)", "Schmutzfilter", "Seriennummer"):
        assert word in everything
    # Only what the steps are about
    assert "Druckanzeige" not in " ".join(get_help(224)["places"])
    # Too long for a push message, so that one says where to read it.
    message = as_message(get_help(None), GERMAN)
    assert "rundes Instrument" not in message
    assert "steht auf der Übersicht" in message


@pytest.mark.parametrize("enabled", [True, False])
def test_status_names_the_alarm_also_while_the_automation_is_off(
    enabled: bool,
) -> None:
    """While it is off or paused, the status itself does not mention the alarm."""
    rows = checks(Values(alarm=True), GERMAN)
    level, text = summary(
        now=datetime(2026, 12, 1, 12, tzinfo=UTC),
        enabled=enabled,
        short_outage=False,
        status=CheckResult.ALARM if enabled else CheckResult.DISABLED,
        last_result=None,
        paused_until=None,
        mean=4.0,
        heating_stop=15.0,
        current=-220.0,
        stages=(-300.0, -220.0, -150.0),
        next_change=None,
        rows=rows,
        t=GERMAN,
    )
    assert level is Level.PROBLEM
    assert text.count("Die Wärmepumpe meldet einen Alarm.") == 1
    assert text.count("steht auf der Übersicht") == 1


def test_status_says_it_once() -> None:
    """The red card does not repeat the hint of the table."""
    rows = checks(Values(alarm=True), GERMAN)
    assert rows[0].hint == ALARM_HINT[0]
    # The card leaves out a hint that is part of the status text.
    for hint, status in zip(
        ALARM_HINT, _STATUS_TEXTS[CheckResult.ALARM][1], strict=True
    ):
        assert status.startswith(hint)


@pytest.mark.parametrize("code", [None, *ALARMS])
def test_both_languages_and_no_dangerous_advice(code: int | None) -> None:
    """Every text exists twice, and nobody is told to open or refill anything."""
    german, english = get_help(code), get_help(code, ENGLISH)
    assert len(german["steps"]) == len(english["steps"])
    for text in (
        english["title"],
        english["text"],
        *english["steps"],
        *english["places"],
        english["service"],
    ):
        assert_english(text)
    assert "Schraub nichts auf" in german["service"]
    assert "Do not unscrew anything" in english["service"]
    everything = as_message(german, GERMAN)
    assert "myUplink" not in everything
    # A fuse is switched on again once, not more often.
    if "Sicherungskasten" in everything:
        assert "einmal wieder ein" in everything


CODE_ID = "emmy-r-1-2-3-45001"


async def start(
    hass: HomeAssistant, entry: MockConfigEntry, unique_id: str
) -> tuple[str, list[ServiceCall]]:
    """Set up with both alarm sensors. Return the number's entity and the messages."""
    code = (
        er.async_get(hass)
        .async_get_or_create("sensor", "myuplink", unique_id, suggested_object_id="wp")
        .entity_id
    )
    hass.states.async_set(code, "0")
    hass.states.async_set(ALARM, "off")
    calls = notifications(hass)
    data = {"message": "{{ title }}: {{ message }}"}
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            "alarm": ALARM,
            "alarm_count": code,
            "notify_actions": [{"action": "notify.test", "data": data}],
        },
    )
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    return code, calls


def card(hass: HomeAssistant, entry: MockConfigEntry) -> tuple[dict[str, Any], str]:
    """Return the card below the status and what it shows."""
    status, found = async_build_dashboard(hass, entry)["views"][0]["sections"][0][
        "cards"
    ]
    assert status["type"].startswith("custom:")
    return found, Template(found["content"], hass).async_render(parse_result=False)


async def test_overview_and_push(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """During an alarm, both say what to check. Afterwards the card is gone."""
    code, calls = await start(hass, entry, CODE_ID)
    found, text = card(hass, entry)
    assert text == ""
    # An empty card with "show_empty" would only come back after a reload of the page.
    assert "show_empty" not in found
    summary = entity_id(hass, entry, "sensor", "summary")
    assert found["visibility"] == [
        {
            "condition": "state",
            "entity": summary,
            "attribute": "has_alarm_help",
            "state": "on",
        }
    ]

    def shows() -> bool:
        """Return the attribute that the frontend looks at."""
        state = hass.states.get(summary)
        assert state is not None
        shown = state.attributes["has_alarm_help"]
        # The frontend compares texts. A true or false would never match.
        assert shown in ("on", "off")
        return shown == "on"

    assert not shows()

    hass.states.async_set(code, "220")
    await press(hass, entry)
    text = card(hass, entry)[1]
    assert shows()
    assert "**❗ Hochdruck (Nummer 220)**" in text
    assert "\n1. Öffne alle Heizkreise" in text
    assert "\n2. Schau auf die Druckanzeige" in text
    assert "Wo finde ich das?" in text
    assert "\n- **Druckanzeige (bar):**" in text
    assert "Wann den Service rufen?" in text
    status = hass.states.get(entity_id(hass, entry, "sensor", "summary"))
    assert status is not None
    assert status.attributes["text"].count("meldet einen Alarm") == 1
    await minutes(hass, freezer, 6)
    (call,) = calls
    message = call.data["message"]
    assert "Hochdruck (Nummer 220)" in message
    assert "1. Öffne alle Heizkreise" in message
    assert "schreibt solange nichts" in message
    assert pump.writes == []

    hass.states.async_set(code, "0")
    await minutes(hass, freezer, 1)
    assert card(hass, entry)[1] == ""
    assert not shows()
    assert "Alarm beendet" in calls[-1].data["message"]


async def test_other_parameter_gets_the_general_help(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Only the parameter 45001 is sure to carry the numbers of the F series."""
    code, _calls = await start(hass, entry, "emmy-r-1-2-3-31976")
    hass.states.async_set(code, "220")
    await press(hass, entry)
    text = card(hass, entry)[1]
    assert f"{GENERAL} (Nummer 220)" in text
    assert "Hochdruck" not in text


async def test_defrost_is_no_alarm(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The number 183 is a running defrost."""
    code, _calls = await start(hass, entry, CODE_ID)
    hass.states.async_set(code, "183")
    await press(hass, entry)
    assert card(hass, entry)[1] == ""
    summary = hass.states.get(entity_id(hass, entry, "sensor", "summary"))
    assert summary is not None
    assert summary.attributes["alarm_help"] is None
