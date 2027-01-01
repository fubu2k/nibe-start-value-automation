"""Plain-language summary and guide values."""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.core import HomeAssistant
from homeassistant.helpers.template import Template

from custom_components.nibe_gm.dashboard_config import async_build_dashboard
from custom_components.nibe_gm.logic import CheckResult
from custom_components.nibe_gm.ratings import (
    CurveAdvice,
    Level,
    Values,
    checks,
    curve_advice,
    summary,
)

from .conftest import HeatPump
from .test_control import setup, value

NOW = datetime(2026, 12, 16, 10, 30, tzinfo=ZoneInfo("Europe/Berlin"))
STAGES = (-300, -220, -150)


def rate(**values: object) -> dict[str, str]:
    """Return name -> icon for the given values."""
    return {row.name: row.as_dict()["icon"] for row in checks(Values(**values))}


def test_guide_values() -> None:
    """Values are rated against the guide values."""
    per_day = "Kaltstarts pro Tag (Ø 14 Tage)"
    per_year = "Kaltstarts pro Jahr (hochgerechnet)"
    assert rate(cold_per_day=8) == {per_day: "✅", per_year: "✅"}
    assert rate(cold_per_day=16) == {per_day: "⚠️", per_year: "⚠️"}
    assert rate(cold_per_day=30) == {per_day: "❗", per_year: "❗"}
    row = checks(Values(cold_per_day=16))[1].as_dict()
    assert row["value"] == "5.840"
    assert row["guide"] == "unter 5.500"
    assert rate(defrosts_per_day=6.5) == {"Abtauungen pro Tag (Ø 14 Tage)": "ℹ️"}
    assert rate(room=20.4)["Raumtemperatur"] == "✅"
    assert rate(room=22.3)["Raumtemperatur"] == "⚠️"
    assert rate(room=22.3, room_target=22.0)["Raumtemperatur"] == "✅"
    assert rate(add_heat_hours=0.0)["Heizstab (heute)"] == "✅"
    assert rate(add_heat_hours=1.5)["Heizstab (heute)"] == "⚠️"


@pytest.mark.parametrize(
    ("length", "outdoor", "icon"),
    [
        (130, 0.0, "✅"),
        (60, 0.0, "✅"),
        (50, 0.0, "⚠️"),
        (40, 0.0, "❗"),
        # Mild weather: short runs are hard to avoid, only below 30 minutes is red.
        (30, 8.0, "⚠️"),
        (29, 8.0, "❗"),
        (40, 8.0, "⚠️"),
        (75, 8.0, "✅"),
        (8, 8.0, "❗"),
        (130, 8.0, "✅"),
    ],
)
def test_runtime_by_weather(length: float, outdoor: float, icon: str) -> None:
    """The runtime is rated by the outdoor temperature."""
    name = "Laufzeit pro Kaltstart (Ø 14 Tage)"
    assert rate(run_length=length, outdoor_mean=outdoor) == {name: icon}
    row = checks(Values(run_length=40, outdoor_mean=0.0))[0].as_dict()
    assert row["value"] == "40 min"
    assert row["guide"] == "mind. 45 min, Ziel 1 h"
    row = checks(Values(run_length=40, outdoor_mean=8.0))[0].as_dict()
    assert row["guide"] == "mind. 30 min (mild), Ziel 1 h"


def test_lower_target_counts_in_mild_weather_too() -> None:
    """Whoever accepts runs of 20 minutes in the cold gets no red light for them."""
    for length, icon in ((20, "⚠️"), (19, "❗")):
        row = checks(Values(run_length=length, outdoor_mean=8.0, runtime_min=20))[0]
        assert row.as_dict()["icon"] == icon
        assert row.guide.startswith("mind. 20 min (mild)")


@pytest.mark.parametrize(
    ("sensor", "name"),
    [
        (None, "Raumtemperatur"),
        ("BT50", "Raumfühler (BT50)"),
        ("BT20", "Abluft (BT20)"),
        ("BT51", "Raumtemperatur (BT51)"),
    ],
)
def test_room_is_named_by_its_sensor(sensor: str | None, name: str) -> None:
    """The user sees which sensor of the heat pump the temperature comes from."""
    row = checks(Values(room=21.0, room_sensor=sensor))[0]
    assert row.name == name
    assert row.guide == "Referenz 21,0 °C"


def test_ten_cold_starts_a_day_are_fine() -> None:
    """More than 10 are a notice, more than 20 a problem."""
    name = "Kaltstarts pro Tag (Ø 14 Tage)"
    for per_day, icon in ((10.0, "✅"), (10.1, "⚠️"), (20.1, "❗")):
        assert rate(cold_per_day=per_day)[name] == icon


@pytest.mark.parametrize("outdoor", [0.0, 8.0])
@pytest.mark.parametrize("length", [8, 40, 50])
def test_start_value_hints_do_not_contradict(length: float, outdoor: float) -> None:
    """Many starts, short runs and a small margin give no opposite advice."""
    rows = checks(
        Values(
            run_length=length,
            outdoor_mean=outdoor,
            cold_per_day=25,
            add_heat_margin_min=60,
        )
    )
    hints = [row.hint for row in rows]
    assert len(hints) == 4
    assert all("tieferer Startwert" in hint for hint in hints[:3])
    # The point where the add heat starts moves along with the start value.
    assert "Startwert" not in hints[3]
    assert "Schmutzfilter und Heizkurve" in hints[3]
    assert not any("nichts tun" in hint for hint in hints)


@pytest.mark.parametrize("pump_type", ["air_water", "brine_water", "water_water"])
def test_cop_today_is_not_rated(pump_type: str) -> None:
    """A single day is never rated against an annual mean."""
    row = checks(Values(cop_today=2.1, pump_type=pump_type))[0]
    assert row.level is None
    assert "Schätzung" in row.name


@pytest.mark.parametrize(
    ("current", "earlier", "icon"),
    [(3.6, 3.7, "✅"), (3.3, 3.7, "⚠️"), (3.0, 3.7, "❗"), (3.0, None, "ℹ️")],
)
def test_cop_within_band(current: float, earlier: float | None, icon: str) -> None:
    """The performance factor is only compared within the same outdoor band."""
    result = rate(cop_month=current, cop_earlier=earlier, cop_band=0)
    assert result == {"Arbeitszahl Heizen bei 0 bis 3 °C (Schätzung)": icon}


def test_monitoring_values() -> None:
    """Margin, hot water and heating curve."""
    margin = "Abstand zum Heizstab (knappster heute)"
    assert rate(add_heat_margin_min=450) == {margin: "✅"}
    assert rate(add_heat_margin_min=200) == {margin: "⚠️"}
    assert rate(add_heat_margin_min=60) == {margin: "❗"}
    assert rate(hot_water_top=45.0) == {"Warmwasser oben (BT7)": "✅"}
    assert rate(hot_water_top=36.0) == {"Warmwasser oben (BT7)": "⚠️"}
    assert rate(legionella_days=3.0) == {"Legionellenschutz zuletzt": "✅"}
    assert rate(legionella_days=20.0) == {"Legionellenschutz zuletzt": "⚠️"}
    curve = "Heizkurve (Raum Ø 7 Tage)"
    assert rate(room_7d=21.2) == {curve: "✅"}
    assert rate(room_7d=21.8) == {curve: "⚠️"}
    assert "senken" in checks(Values(room_7d=21.8))[0].hint
    assert "anheben" in checks(Values(room_7d=20.2))[0].hint
    assert rate(alarm=True) == {"Alarm der Wärmepumpe": "❗"}
    assert rate(kwh_per_kd=0.62) == {"Heizstrom pro Heizgradtag (Monat)": "ℹ️"}


@pytest.mark.parametrize(
    ("recorded", "every", "shown"),
    [
        (0, 14, False),
        (13, 14, False),
        (14, 14, False),
        (15, 14, True),
        # A shorter interval does not warn earlier, a longer one warns later.
        (13, 7, False),
        (14, 30, False),
        (30, 30, False),
        (31, 30, True),
    ],
)
def test_legionella_protection_not_detected(
    recorded: int, every: int, shown: bool
) -> None:
    """Without a heat-up in more than 14 days of readings, the row warns."""
    rows = checks(Values(legionella_recorded_days=recorded, legionella_every=every))
    assert bool(rows) is shown
    for row in rows:
        assert row.as_dict()["icon"] == "⚠️"
        assert row.value == "noch nicht erkannt"
        assert "Menü 2.9.1" in row.hint
        assert "BT6" in row.hint
        assert "Konfigurieren → Quellen" in row.hint
        # It is only shown, the traffic light stays green.
        assert describe(rows=rows)[0] is Level.GOOD


def test_legionella_protection_detected() -> None:
    """Once a heat-up was found, its age counts."""
    (row,) = checks(Values(legionella_days=3.0, legionella_recorded_days=60))
    assert (row.value, row.level) == ("vor 3,0 Tagen", Level.GOOD)
    (row,) = checks(Values(legionella_days=20.0))
    assert row.level is Level.NOTICE
    assert describe(rows=[row])[0] is Level.GOOD


@pytest.mark.parametrize("spread", [0.5, 2.0, 4.0, 12.0])
def test_spread_at_low_output_is_only_shown(spread: float) -> None:
    """A small spread at low output is normal and never a warning."""
    (row,) = checks(Values(spread_low=spread))
    assert row.name == "Spreizung bei wenig Leistung (heute)"
    assert row.guide == "3 bis 5 K bei wenig Leistung"
    assert row.level is None
    assert row.hint == ""
    level, text = describe(rows=[row])
    assert level is Level.GOOD
    assert "Hinweis" not in text


@pytest.mark.parametrize(
    ("spread", "icon"),
    [
        (2.9, "⚠️"),
        (3.0, "ℹ️"),
        (4.9, "ℹ️"),
        (5.0, "✅"),
        (7.0, "✅"),
        (7.1, "ℹ️"),
        (8.0, "ℹ️"),
        (8.1, "⚠️"),
        (15.0, "⚠️"),
    ],
)
def test_spread_at_high_output(spread: float, icon: str) -> None:
    """5 to 7 K are good, and only below 3 or above 8 K there is a warning."""
    name = "Spreizung bei viel Leistung (heute, ab 50 Hz)"
    assert rate(spread_high=spread, spread_high_minutes=30) == {name: icon}
    (row,) = checks(Values(spread_high=spread, spread_high_minutes=30))
    assert bool(row.hint) is (icon == "⚠️")
    assert "schneller" not in row.hint


@pytest.mark.parametrize("spread", [1.0, 6.0, 12.0])
def test_spread_needs_half_an_hour(spread: float) -> None:
    """With less than 30 minutes at high output nothing is rated."""
    (row,) = checks(Values(spread_high=spread, spread_high_minutes=29))
    assert row.level is None
    assert row.guide == "erst ab 30 min Messzeit"


def test_minimum_flow() -> None:
    """The flow is compared with the minimum of the own outdoor unit."""
    flow = "Durchfluss beim Heizen (heute)"
    enough = {"flow_minutes": 30}
    assert rate(flow=7.2, **enough) == {flow: "✅"}
    assert rate(flow=7.1, **enough) == {flow: "⚠️"}
    # Never a problem: the heating pump regulates the flow itself.
    assert rate(flow=2.0, **enough) == {flow: "⚠️"}
    assert rate(flow=6.0, flow_min=5.4, **enough) == {flow: "✅"}
    assert rate(flow=14.0, flow_min=15.0, **enough) == {flow: "⚠️"}
    (row,) = checks(Values(flow=6.0, flow_minutes=30))
    assert row.guide == "mind. 7,2 l/min"
    assert row.hint == (
        "Es fließt zu wenig Wasser. Prüfe Schmutzfilter und Ventile. Lass die "
        "Heizungspumpe auf Automatik. Bleibt es dabei, frag deinen Heizungsbauer "
        "nach den Pumpeneinstellungen (Art des Heizsystems: Menü 5.1.14, S-Serie: "
        "Menü 7.1.6.2. Pumpendrehzahl bei VVM 320: Menü 5.11.1.2, VVM S320/S1155: "
        "Menü 7.1.2.2)."
    )


@pytest.mark.parametrize("flow", [2.0, 9.0])
def test_flow_needs_half_an_hour(flow: float) -> None:
    """With less than 30 minutes of heating the flow is not rated."""
    (row,) = checks(Values(flow=flow, flow_minutes=29))
    assert row.level is None
    assert row.guide == "erst ab 30 min Messzeit"
    assert row.hint == ""


@pytest.mark.parametrize(
    ("flow", "minutes", "text"),
    [
        (8.0, 60, "es fließt genug Wasser"),
        (6.0, 60, "Es fließt zu wenig Wasser"),
        (6.0, 10, "Vielleicht fließt zu wenig Wasser"),
        (None, 0, "Vielleicht fließt zu wenig Wasser"),
    ],
)
def test_large_spread_only_claims_what_is_measured(
    flow: float | None, minutes: float, text: str
) -> None:
    """The hint fits the measured flow and is a guess without one."""
    values = Values(
        spread_high=9.0, spread_high_minutes=60, flow=flow, flow_minutes=minutes
    )
    row = checks(values)[0]
    assert row.level is Level.NOTICE
    assert row.hint.count("Wasser") == 1
    assert text in row.hint


def describe(**values: object) -> tuple[Level, str]:
    """Return the summary for a situation."""
    defaults = {
        "now": NOW,
        "enabled": True,
        "status": CheckResult.NO_CHANGE,
        "last_result": None,
        "paused_until": None,
        "mean": 4.2,
        "heating_stop": 11.0,
        "current": -220,
        "stages": STAGES,
        "next_change": NOW.replace(hour=12, minute=0),
        "rows": [],
    }
    return summary(**defaults | values)


def test_sentences() -> None:
    """The summary explains the situation in simple words."""
    level, text = describe()
    assert level is Level.GOOD
    assert text == (
        "Alles in Ordnung. Draußen sind es im Schnitt 4,2 °C. Eingestellt ist die "
        "Stufe für die Übergangszeit. Die Wärmepumpe wartet dabei länger, bevor "
        "sie anspringt. Zum Wetter passt jetzt ein anderer Startwert. Die "
        "Automatik stellt ihn frühestens heute um 12:00 Uhr ein, wenn es dabei bleibt."
    )
    # The time has come, but hot water is being made.
    assert "sobald die Wärmepumpe bereit ist" in describe(next_change=NOW)[1]
    assert "anderer Startwert" not in describe(next_change=None)[1]
    _level, text = describe(current=-150, enabled=False)
    assert "Die Wärmepumpe springt dabei früher an" in text
    assert "Die Automatik ist aus." in text
    pause = NOW + timedelta(days=1)
    assert "Pause bis morgen um 10:30 Uhr" in describe(paused_until=pause)[1]
    assert "Die Heizung ruht" in describe(mean=12.0)[1]
    level, text = describe(status=CheckResult.OFFLINE)
    assert level is Level.PROBLEM
    assert text.startswith("Die Wärmepumpe ist gerade nicht erreichbar")
    for status in (CheckResult.STALE, CheckResult.ALARM):
        assert describe(status=status)[0] is Level.PROBLEM
    level, text = describe(status=CheckResult.BLOCKED)
    assert level is Level.NOTICE
    assert "Netzbetreiber" in text
    level, text = describe(enabled=False, last_result=CheckResult.SELF_DISABLED)
    assert level is Level.PROBLEM
    assert "selbst abgeschaltet" in text
    rows = checks(Values(cold_per_day=25))
    level, text = describe(rows=rows)
    assert level is Level.PROBLEM
    assert "springt öfter an als unser Ziel von 10 Mal am Tag" in text
    warm = checks(Values(room=22.5))
    assert describe(rows=warm)[0] is Level.GOOD
    cold = checks(Values(room=16.0))
    assert describe(rows=cold) == (
        Level.PROBLEM,
        describe(rows=cold)[1],
    )
    assert "kühler als der Referenzwert" in describe(rows=cold)[1]


def test_reference_room() -> None:
    """The reference room has its own target and never changes the light."""
    name = "Referenzraum (Ø 24 h)"
    assert name not in rate(room=22.0)
    assert rate(reference_room=23.4, reference_room_target=23.0) == {name: "✅"}
    assert rate(reference_room=24.5, reference_room_target=23.0) == {name: "⚠️"}
    cold = checks(Values(reference_room=12.0, reference_room_target=23.0))
    assert cold[0].as_dict()["icon"] == "⚠️"
    assert cold[0].hint == (
        "Dieser Raum ist kühler als sein Referenzwert. 1. Sind die Ventile in diesem "
        "Raum ganz offen? 2. Sind andere Räume zu warm, dreh sie am Heizkreisverteiler "
        "etwas zu. Dann fließt hier mehr Wasser. Dabei muss insgesamt genug Wasser "
        "fließen. 3. Reicht das nicht, heb die Heizkurve um 1 an. Warte nach jedem "
        "Schritt ein bis zwei Tage."
    )
    warm = checks(Values(reference_room=26.0, reference_room_target=23.0))
    assert "Heizkreisverteiler" not in warm[0].hint
    assert describe(rows=cold)[0] is Level.GOOD


@pytest.mark.parametrize(
    ("house", "reference", "advice", "words"),
    [
        # No reference room: only the house counts.
        (22.0, None, CurveAdvice.LOWER, "um 1 senken prüfen"),
        # The reference room fits, also exactly at the limit.
        (22.0, 23.0, CurveAdvice.LOWER, "um 1 senken prüfen"),
        (22.0, 22.0, CurveAdvice.LOWER, "um 1 senken prüfen"),
        # Too cool in a warm house: lowering would make it worse.
        (22.0, 21.9, CurveAdvice.SPREAD_HEAT, "Verteile zuerst die Wärme besser"),
        (21.6, 20.0, CurveAdvice.SPREAD_HEAT, "Verteile zuerst die Wärme besser"),
        # Too cool in a cool house or in a house that fits
        (20.0, 20.0, CurveAdvice.RAISE, "um 1 anheben prüfen"),
        (21.0, 20.0, CurveAdvice.OK, ""),
        # Too warm: does not change the advice for the house.
        (22.0, 25.0, CurveAdvice.LOWER, "um 1 senken prüfen"),
        (20.0, 25.0, CurveAdvice.RAISE, "um 1 anheben prüfen"),
    ],
)
def test_heating_curve_with_reference_room(
    house: float, reference: float | None, advice: CurveAdvice, words: str
) -> None:
    """A reference room that is too cool prevents only the advice to lower."""
    assert curve_advice(house, 21.0, reference, 23.0) is advice
    rows = checks(
        Values(
            room_7d=house,
            room_target=21.0,
            reference_room=reference,
            reference_room_target=23.0,
        )
    )
    hint = next(row.hint for row in rows if row.name.startswith("Heizkurve"))
    assert words in hint
    assert bool(hint) == bool(words)
    if advice is not CurveAdvice.LOWER:
        assert "um 1 senken" not in hint
    # Never "raise the curve" for the reference room in a house that is too warm
    if reference is not None and reference < 22.0:
        room_hint = rows[-1].hint
        assert "2. Sind andere Räume zu warm" in room_hint
        warm_house = advice is CurveAdvice.SPREAD_HEAT
        assert ("heb die Heizkurve um 1 an" in room_hint) is not warm_house
        assert room_hint.endswith("Warte nach jedem Schritt ein bis zwei Tage.")
    # Comfort never colors the light here.
    assert describe(rows=rows)[0] is Level.GOOD


def test_the_limit_and_what_the_table_shows() -> None:
    """A value that looks fine next to its target gets no warning."""
    curve = "Heizkurve (Raum Ø 7 Tage)"
    for room in (20.46, 20.5, 21.5, 21.54):
        assert rate(room_7d=room) == {curve: "✅"}
    for room in (20.44, 21.56):
        assert rate(room_7d=room) == {curve: "⚠️"}
    name = "Referenzraum (Ø 24 h)"
    assert rate(reference_room=22.04, reference_room_target=21.0) == {name: "✅"}
    assert rate(reference_room=22.06, reference_room_target=21.0) == {name: "⚠️"}
    assert rate(room=22.04)["Raumtemperatur"] == "✅"
    assert rate(room=22.06)["Raumtemperatur"] == "⚠️"


def test_no_curve_advice_without_room() -> None:
    """The reference room alone says nothing about the heating curve."""
    assert curve_advice(None, 21.0, 15.0, 23.0) is None


def test_heating_curve_menu() -> None:
    """The hint fits every heat pump, so it names no menu number."""
    for room in (20.0, 22.0):
        (row,) = checks(Values(room_7d=room))
        assert "Heizkurve (Menü 1.9.1.1, S-Serie: Menü 1.30.1)" in row.hint


@pytest.mark.parametrize("reference", [22.0, 22.5, 23.0, 24.0])
def test_no_hint_for_a_reference_room_that_fits(reference: float) -> None:
    """A row that is fine carries no advice, also not in the attributes."""
    (row,) = checks(Values(reference_room=reference, reference_room_target=23.0))
    assert (row.level, row.hint) == (Level.GOOD, "")


async def test_overview(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The overview view renders the traffic light and the guide values."""
    hass.states.async_set("sensor.raum", "22.4", {"unit_of_measurement": "°C"})
    hass.config_entries.async_update_entry(
        entry,
        options={**entry.options, "room": "sensor.raum", "pump_type": "brine_water"},
    )
    await setup(hass, entry)
    # A warm room alone is no reason for a yellow light.
    assert value(hass, entry, "summary") == "good"
    views = async_build_dashboard(hass, entry)["views"]
    assert [view["title"] for view in views] == [
        "Übersicht",
        "Details",
        "Verlauf",
        "Einstellungen",
    ]

    def rendered(view: int) -> list[str]:
        return [
            Template(card["content"], hass).async_render(parse_result=False)
            for section in views[view]["sections"]
            for card in section["cards"]
            if card["type"] == "markdown"
        ]

    # The traffic light is the own card at the top. It gets its texts from here
    # and reads the level, the sentences and the rows from the sensor.
    light, _alarm = views[0]["sections"][0]["cards"]
    assert light["type"] == "custom:nibe-gm-hero"
    assert light["labels"]["good"] == "Alles gut"
    assert light["labels"]["aside_good"] == "Nebenbei:"
    summary = hass.states.get(light["entity"])
    assert summary is not None
    assert summary.state == "good"
    # Every value that is off is explained below the light.
    (odd,) = [row for row in summary.attributes["checks"] if row["icon"] == "⚠️"]
    assert (odd["name"], odd["value"]) == ("Raumtemperatur", "22,4 °C")
    assert odd["guide"] == "Referenz 21,0 °C"
    assert odd["hint"].startswith("Ein Grad")

    # The first one is the help for an alarm, which is empty without one.
    alarm, table, explained = rendered(0)
    assert alarm == ""
    assert "| Raumtemperatur | 22,4&nbsp;°C | Referenz 21,0 °C | ⚠️ |" in table
    assert "Sparschwein" in explained
    # The sources of the guide values are at the end of the details.
    assert "Erdwärme (Sole/Wasser)" in rendered(1)[-1]
    first = next(line for line in table.splitlines() if "°C" in line)
    assert first.startswith("| Raumtemperatur")
