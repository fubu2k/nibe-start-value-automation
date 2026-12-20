"""Plain-language summary and guide values."""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.core import HomeAssistant
from homeassistant.helpers.template import Template

from custom_components.nibe_gm.dashboard_config import async_build_dashboard
from custom_components.nibe_gm.logic import CheckResult
from custom_components.nibe_gm.ratings import Level, checks, summary

from .conftest import HeatPump
from .test_control import setup, value

NOW = datetime(2026, 12, 16, 10, 30, tzinfo=ZoneInfo("Europe/Berlin"))
STAGES = (-300, -220, -150)
BASE = {
    "cold_per_day": None,
    "run_length": None,
    "runtime_min": 90,
    "runtime_good": 120,
    "defrosts_per_day": None,
    "room": None,
    "cop_today": None,
    "add_heat_hours": None,
}


def rate(**values: float | None) -> dict[str, str]:
    """Return name -> icon for the given values."""
    defaults = {
        "cold_per_day": None,
        "run_length": None,
        "runtime_min": 90,
        "runtime_good": 120,
        "defrosts_per_day": None,
        "room": None,
        "cop_today": None,
        "add_heat_hours": None,
    }
    return {row.name: row.as_dict()["icon"] for row in checks(**defaults | values)}


def test_guide_values() -> None:
    """Values are rated against the guide values."""
    assert rate(cold_per_day=8) == {"Kaltstarts pro Tag (Ø 14 Tage)": "✅"}
    assert rate(cold_per_day=16) == {"Kaltstarts pro Tag (Ø 14 Tage)": "⚠️"}
    assert rate(cold_per_day=30) == {"Kaltstarts pro Tag (Ø 14 Tage)": "❗"}
    name = "Laufzeit pro Kaltstart (Ø 14 Tage)"
    assert rate(run_length=130) == {name: "✅"}
    assert rate(run_length=100) == {name: "⚠️"}
    assert rate(run_length=45) == {name: "❗"}
    assert rate(defrosts_per_day=6.5) == {"Abtauungen pro Tag (Ø 14 Tage)": "ℹ️"}
    row = checks(**(BASE | {"run_length": 45}))[0].as_dict()
    assert row["value"] == "45 min"
    assert row["guide"] == "mind. 1,5 h, besser 2 h"
    assert rate(room=20.4)["Raumtemperatur"] == "✅"
    assert rate(room=22.3)["Raumtemperatur"] == "⚠️"
    assert rate(add_heat_hours=0.0)["Heizstab (heute)"] == "✅"
    assert rate(add_heat_hours=1.5)["Heizstab (heute)"] == "⚠️"


@pytest.mark.parametrize(
    ("pump_type", "cop", "icon"),
    [
        ("air_water", 3.1, "✅"),
        ("air_water", 2.4, "⚠️"),
        ("brine_water", 3.1, "⚠️"),
        ("brine_water", 4.0, "✅"),
        ("water_water", 2.9, "❗"),
        ("water_water", 4.2, "✅"),
    ],
)
def test_cop_depends_on_pump_type(pump_type: str, cop: float, icon: str) -> None:
    """Ground source heat pumps are held to a higher standard."""
    rows = checks(
        **(
            BASE
            | {
                "room": None,
                "cop_today": cop,
                "add_heat_hours": None,
                "pump_type": pump_type,
            }
        )
    )
    assert rows[0].as_dict()["icon"] == icon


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
        "next_check": NOW.replace(hour=12, minute=0),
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
        "sie anspringt. Nächste Prüfung heute um 12:00 Uhr."
    )
    _level, text = describe(current=-150, enabled=False)
    assert "Die Wärmepumpe springt dabei früher an" in text
    assert "Die Automatik ist aus." in text
    pause = NOW + timedelta(days=1)
    assert "Pause bis morgen um 10:30 Uhr" in describe(paused_until=pause)[1]
    assert "Die Heizung ruht" in describe(mean=12.0)[1]
    level, text = describe(status=CheckResult.OFFLINE)
    assert level is Level.PROBLEM
    assert text.startswith("Die Wärmepumpe ist gerade nicht erreichbar")
    level, text = describe(enabled=False, last_result=CheckResult.SELF_DISABLED)
    assert level is Level.PROBLEM
    assert "selbst abgeschaltet" in text
    rows = checks(
        **(
            BASE
            | {
                "cold_per_day": 25,
                "room": None,
                "cop_today": None,
                "add_heat_hours": None,
            }
        )
    )
    level, text = describe(rows=rows)
    assert level is Level.PROBLEM
    assert "springt öfter aus dem Stillstand an als nötig" in text
    warm = checks(
        **(
            BASE
            | {
                "room": 22.5,
                "cop_today": None,
                "add_heat_hours": None,
            }
        )
    )
    assert describe(rows=warm)[0] is Level.GOOD
    cold = checks(
        **(
            BASE
            | {
                "room": 16.0,
                "cop_today": None,
                "add_heat_hours": None,
            }
        )
    )
    assert describe(rows=cold) == (
        Level.PROBLEM,
        describe(rows=cold)[1],
    )
    assert "kühler als üblich" in describe(rows=cold)[1]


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
    assert [view["title"] for view in views] == ["Übersicht", "Details", "Verlauf"]
    rendered = [
        Template(card["content"], hass).async_render(parse_result=False)
        for section in views[0]["sections"]
        for card in section["cards"]
        if card["type"] == "markdown"
    ]
    assert rendered[0].startswith("## 🟢 Alles gut")
    assert "| Raumtemperatur | 22,4 °C | etwa 20 °C | ⚠️ |" in rendered[1]
    assert "Erdwärme (Sole/Wasser)" in rendered[1]
    assert "Sparschwein" in rendered[2]
