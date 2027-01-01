"""The dashboard leaves out what has no source, and its texts fit."""

from __future__ import annotations

from datetime import timedelta
import json
from pathlib import Path

import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.core import HomeAssistant
from homeassistant.helpers.template import Template
from homeassistant.util import dt as dt_util

from custom_components.nibe_gm import const
from custom_components.nibe_gm.const import (
    REQUIRED_ENTITIES,
)
from custom_components.nibe_gm.dashboard_cards import _MACRO
from custom_components.nibe_gm.dashboard_config import async_build_dashboard
from custom_components.nibe_gm.dashboard_texts import METER_MONTHS_TABLE
from custom_components.nibe_gm.history import (
    CompressorTracker,
)
from custom_components.nibe_gm.monitor import Day
from custom_components.nibe_gm.texts import ENGLISH, GERMAN

from .conftest import ENTITIES, HeatPump
from .test_control import press, setup, switch
from .test_pause_forecast import WEATHER, Weather
from .test_robustness import with_options


async def test_dashboard_without_second_sources(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Tiles, tables and sentences need all of their sources."""
    heat = "sensor.wp_heat"
    hass.states.async_set(heat, "4", {"unit_of_measurement": "kW"})
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "heat_output": heat}
    )
    await setup(hass, entry)
    details = str(async_build_dashboard(hass, entry)["views"][1])
    for missing in (
        "AZ heute",
        "AZ Heizen",
        "Heizstrom pro Heizgradtag",
        "Arbeitszahl je Monat",
        "Heizgradtage messen",
        "kommt eine Warnung",
        "Gewünscht sind",
        "Davon heute",
    ):
        assert missing not in details
    assert "Starts nach Abtauung heute" in details
    # With US units the sliders show °F, then the saved value counts.
    assert "unit_of_measurement" in str(async_build_dashboard(hass, entry))


async def test_dashboard_without_counter_and_frequency(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Runtime per start needs the counter, spread and flow the frequency."""
    await setup(hass, entry)
    details = str(async_build_dashboard(hass, entry)["views"][1])
    names = (
        "Laufzeit je Kaltstart (Ø 14 Tage)",
        "Laufzeit je Kaltstart heute",
        "Spreizung beim Heizen heute (Ø)",
        "Durchfluss beim Heizen heute (Ø)",
    )
    assert all(name in details for name in names)
    assert await hass.config_entries.async_unload(entry.entry_id)
    gone = ("number_of_starts", "frequency")
    data = {key: item for key, item in entry.data.items() if key not in gone}
    hass.config_entries.async_update_entry(entry, data=data)
    await setup(hass, entry)
    details = str(async_build_dashboard(hass, entry)["views"][1])
    assert not any(name in details for name in names)


async def test_dashboard_with_a_meter_but_without_heat(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The table per month has no column for a performance factor then."""
    meter = "sensor.wp_energy"
    hass.states.async_set(meter, "100", {"unit_of_measurement": "kWh"})
    hass.states.async_set("sensor.wp_bt7", "45", {"unit_of_measurement": "°C"})
    options = {**entry.options, "energy": meter, "hot_water_top": "sensor.wp_bt7"}
    hass.config_entries.async_update_entry(entry, options=options)
    await setup(hass, entry)
    details = str(async_build_dashboard(hass, entry)["views"][1])
    assert "Heizstrom pro Heizgradtag" in details
    assert "Arbeitszahl je Monat" not in details
    assert "kommt eine Warnung" in details


async def test_shown_cooling_sources_are_missing_too(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Since version 1.30, the dashboard shows them."""
    await setup(hass, entry)
    coordinator = entry.runtime_data
    coordinator.cooling_sources = {
        "cooling_curve": "sensor.gone",
        "cooling_start": "number.gone",
    }
    assert coordinator.cooling_missing() == coordinator.cooling_sources


@pytest.mark.own_choice
async def test_explanations_need_their_tiles(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """A new setup has no tile up to 30 Hz, so nothing explains it."""
    await setup(hass, entry)
    text = str(async_build_dashboard(hass, entry)["views"][1])
    assert "Die Frequenz in Hertz" in text
    assert "Ein hoher Anteil bis 30 Hz" not in text


async def test_no_explanations_with_the_required_sources(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Without frequency and flow, neither of them is explained."""
    hass.config_entries.async_update_entry(
        entry, data={key: ENTITIES[key] for key in REQUIRED_ENTITIES}
    )
    await setup(hass, entry)
    # The list of sources at the end names every guide value. It is no explanation.
    *topics, sources = async_build_dashboard(hass, entry)["views"][1]["sections"]
    assert sources["cards"][0]["heading"] == "Quellen und eigene Zielwerte"
    text = str(topics)
    words = ("Die Frequenz in Hertz", "Durchfluss", "Die Spreizung", "Kaltstart:")
    for word in (*words, "Warmstart:", "Beim Heizen", "Fraunhofer", "Gemeint ist"):
        assert word not in text


async def test_list_of_changes_names_the_forecast(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Next to "forecast" stands its value, not only the measured average."""
    pump.set("start_value", -220.0)
    Weather(hass, -12.0)
    with_options(hass, entry, weather=WEATHER, use_forecast=True)
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await press(hass, entry)
    assert pump.writes == [-150]
    change = coordinator._monitor.changes[-1]
    assert change["expected"] == -11.0
    old = {key: item for key, item in change.items() if key != "expected"}
    coordinator._monitor.changes.insert(0, old)
    coordinator.async_refresh_data()
    await hass.async_block_till_done()
    dashboard = async_build_dashboard(hass, entry)
    content = next(
        card["content"]
        for view in dashboard["views"]
        for section in view["sections"]
        for card in section["cards"]
        if "'history'" in card.get("content", "")
    )
    text = Template(content, hass).async_render(parse_result=False)
    assert "außen 0,0 °C, Prognose -11,0 °C |" in text
    assert "außen 0,0 °C, Prognose |" in text


def test_no_negative_zero() -> None:
    """A little below zero is shown as 0.0."""
    assert GERMAN.number(-0.04) == "0,0"
    assert ENGLISH.number(-0.4, 0) == "0"
    assert ENGLISH.number(-0.06) == "-0.1"


async def test_no_negative_zero_in_templates(hass: HomeAssistant) -> None:
    """The same goes for the tables of the dashboard."""
    macro = GERMAN.template(_MACRO)

    def show(number: float, digits: int = 1) -> str:
        template = Template(f"{macro}{{{{ show({number}, {digits}) }}}}", hass)
        return str(template.async_render(parse_result=False)).strip()

    assert show(-0.04) == "0,0"
    assert show(-1.26) == "-1,3"
    assert show(-0.4, 0) == "0"
    assert show(21.0) == "21,0"


async def test_cooling_is_left_out_after_it_was_turned_off(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The runs of the last 14 days still contain cooling."""
    pump.set("frequency", "50")
    coordinator = await setup(hass, entry)
    assert not coordinator.evaluates_cooling
    now = dt_util.utcnow()
    lengths: list[float] = []
    coordinator._run_length = (  # type: ignore[method-assign]
        lambda runtime, _starts: lengths.append(runtime)
    )
    start = now - timedelta(days=2)
    monkeypatch.setattr(CompressorTracker, "window_start", lambda _self, _now: start)
    coordinator._run_length_window(now)
    day = coordinator._monitor.days.setdefault(dt_util.now().date().isoformat(), Day())
    day.add("cool_runtime", 3600.0)
    coordinator._run_length_window(now)
    assert lengths[0] - lengths[1] == pytest.approx(3600.0)


async def test_small_things_from_the_review(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Late units, a removed start counter and three texts."""
    await setup(hass, entry)
    coordinator = entry.runtime_data
    coordinator._meter_read = dt_util.utcnow()
    await coordinator._async_add_late_sources({})
    assert coordinator._meter_read is None
    # Without the start counter, runs are not sorted with old starts.
    coordinator._tracker.classified_since = dt_util.utcnow() - timedelta(days=3)
    del coordinator.entities["number_of_starts"]
    assert coordinator._run_split(dt_util.utcnow()) is None
    assert "alles, was der Zähler misst" in METER_MONTHS_TABLE
    for language in ("de", "en"):
        path = Path(const.__file__).parent / "translations" / f"{language}.json"
        steps = json.loads(path.read_text(encoding="utf-8"))["config"]["step"]
        for step in ("reconfigure", "reconfigure_statistics"):
            text = steps[step]["description"]
            assert "schon eingetragen" not in text
            assert "already filled in" not in text
