"""The bundled dashboard."""

from __future__ import annotations

from collections.abc import Iterator
from itertools import pairwise
from typing import Any
from unittest.mock import patch

import pytest
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.typing import WebSocketGenerator

from homeassistant.components.frontend import DATA_PANELS
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.nibe_gm.const import (
    DASHBOARD_URL_PATH,
    DOMAIN,
    REQUIRED_ENTITIES,
)
from custom_components.nibe_gm.dashboard_cards import _charts
from custom_components.nibe_gm.dashboard_config import async_build_dashboard
from custom_components.nibe_gm.diagnostics import async_get_config_entry_diagnostics

from .conftest import ENTITIES, HeatPump
from .test_control import entity_id
from .test_languages import add_extras


def entities_in(node: Any) -> Iterator[str]:
    """Yield all entity IDs of a dashboard."""
    if isinstance(node, dict):
        for key, item in node.items():
            if key in ("entity", "entity_id") and isinstance(item, str):
                yield item
            else:
                yield from entities_in(item)
    elif isinstance(node, list):
        for item in node:
            if isinstance(item, str) and item.startswith(("sensor.", "number.")):
                yield item
            else:
                yield from entities_in(item)


# The options of the selection "time span" and what the tests call them
DAY, WEEK, MONTH, YEAR = "day", "week", "month", "year"
SPAN_NAMES = (DAY, WEEK, MONTH, YEAR)

SELECT = "select."
NO_CHART = "keine Grafik"
CHARTS = ("history-graph", "statistics-graph")


def selections(card: dict[str, Any]) -> dict[str, str]:
    """Return the time span and the amount that a card of the history page needs."""
    return {
        "span" if condition["state"] in SPAN_NAMES else "detail": condition["state"]
        for condition in card.get("visibility", [])
        if condition.get("entity", "").startswith(SELECT)
    }


def as_selected(
    cards: list[dict[str, Any]], span: str, detail: str
) -> list[dict[str, Any]]:
    """Return the cards that show with a time span and an amount of charts."""
    chosen = {"span": span, "detail": detail}
    return [
        card
        for card in cards
        if all(chosen[key] == value for key, value in selections(card).items())
        # It takes the place of a tile without a value.
        and not any(
            STATE_UNKNOWN in condition.get("state", ())
            # Narrow columns get the same tiles in another width.
            or condition.get("media_query", "").startswith("(max-width")
            for condition in card.get("visibility", ())
        )
    ]


def questions(sections: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return the history page without the buttons at its top."""
    return [section for section in sections if section["cards"][0]["type"] == "heading"]


def assert_no_gaps(sections: list[dict[str, Any]]) -> None:
    """Check that all cards fill their rows, whatever is selected.

    Pages have three, two or one column. The history page has two at most.
    """
    for section in sections:
        cards = section["cards"]
        has_charts = any(card["type"] in CHARTS for card in cards)
        # The sections of the history page span its two columns.
        narrow = has_charts or section.get("column_span") == 2
        for span in SPAN_NAMES:
            for detail in ("main", "all"):
                visible = as_selected(cards, span, detail)
                for columns in (24, 12) if narrow else (36, 24, 12):
                    used = 0
                    for card in visible:
                        width = card.get("grid_options", {}).get("columns", "full")
                        width = columns if width == "full" else min(width, columns)
                        assert used + width <= columns, card
                        used = (used + width) % columns
                    assert used == 0
                # No heading of a time span without a chart below it
                kinds = [card["type"] for card in visible[1:]]
                assert ("heading", "heading") not in pairwise(kinds)
                assert ("heading", "markdown") not in pairwise(kinds)
                # Every question keeps at least one chart, or says that it has none.
                if has_charts:
                    assert any(
                        card["type"] in CHARTS or NO_CHART in card.get("content", "")
                        for card in visible
                    ), (span, detail)


async def test_dashboard_over_websocket(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    hass_ws_client: WebSocketGenerator,
) -> None:
    """The frontend receives a dashboard with existing entities only."""
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    panel = hass.data[DATA_PANELS][DASHBOARD_URL_PATH]
    assert panel.component_name == "lovelace"
    assert panel.config == {"mode": "yaml"}

    client = await hass_ws_client(hass)
    request = {"type": "lovelace/config", "url_path": DASHBOARD_URL_PATH}
    await client.send_json_auto_id(request)
    response = await client.receive_json()
    assert response["success"]
    config = response["result"]
    assert [len(view["sections"]) for view in config["views"]] == [4, 11, 4, 6]
    used = set(entities_in(config))
    assert {item for item in used if hass.states.get(item) is None} == set()
    assert set(ENTITIES.values()) - used == {
        ENTITIES["heating_stop"],
        ENTITIES["priority"],
        ENTITIES["compressor_status"],
    }

    # A renamed entity shows up without a reload.
    registry = er.async_get(hass)
    old = registry.async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_writes")
    registry.async_update_entity(old, new_entity_id="sensor.neu")
    await client.send_json_auto_id(request)
    used = set(entities_in((await client.receive_json())["result"]))
    assert "sensor.neu" in used
    assert old not in used

    save = {**request, "type": "lovelace/config/save", "config": {}}
    await client.send_json_auto_id(save)
    assert not (await client.receive_json())["success"]

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert DASHBOARD_URL_PATH not in hass.data[DATA_PANELS]
    await client.send_json_auto_id(request)
    assert not (await client.receive_json())["success"]


async def test_minimal_dashboard(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Without optional entities their cards and headings are missing."""
    required = list(REQUIRED_ENTITIES)
    hass.config_entries.async_update_entry(
        entry, data={key: ENTITIES[key] for key in required}
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    config = await hass.services.async_call(
        DOMAIN, "get_dashboard", blocking=True, return_response=True
    )
    sections = [section for view in config["views"] for section in view["sections"]]
    headings = [
        card["heading"]
        for section in sections
        for card in section["cards"]
        if card["type"] == "heading"
    ]
    assert "Wetterprognose" not in headings
    assert "Automatik" in headings
    assert all(hass.states.get(item) for item in entities_in(config))

    history = questions(config["views"][2]["sections"])
    assert [section["cards"][0]["heading"] for section in history] == [
        "Ist es warm genug?",
        "Läuft sie ruhig?",
        "Fließt die Wärme gut?",
    ]
    assert "Raumsensor" in history[0]["cards"][-1]["content"]
    titles = [card.get("title") for card in history[1]["cards"]]
    assert "Startwert" in titles
    assert "Gradminuten und Startwert" not in titles
    assert_no_gaps(config["views"][2]["sections"])


def charts_by_question(
    config: dict[str, Any],
) -> dict[str, dict[str, dict[str, dict[str, Any]]]]:
    """Return the charts of the history page by question, time span and title."""
    result: dict[str, dict[str, dict[str, dict[str, Any]]]] = {}
    for section in questions(config["views"][2]["sections"]):
        question, *cards = section["cards"]
        assert question["heading_style"] == "title"
        spans = result.setdefault(question["heading"], {})
        for card in cards:
            if card["type"] in CHARTS:
                spans.setdefault(selections(card)["span"], {})[card["title"]] = card
        # Every question ends with a sentence about what is normal.
        assert cards[-1]["type"] == "markdown"
    return result


async def test_history_by_question(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Four questions, each with the same four time spans."""
    add_extras(hass, entry, "de")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    config = async_build_dashboard(hass, entry)
    assert_no_gaps(config["views"][2]["sections"])
    charts = charts_by_question(config)
    assert list(charts) == [
        "Ist es warm genug?",
        "Läuft sie ruhig?",
        "Wie viel Strom braucht sie?",
        "Fließt die Wärme gut?",
    ]
    warm, calm, electricity, flow = charts.values()
    for spans in charts.values():
        assert list(spans) == [DAY, WEEK, MONTH, YEAR]
    # One short text below the charts of each question
    for section in questions(config["views"][2]["sections"]):
        kinds = [card["type"] for card in section["cards"]]
        assert kinds.count("markdown") == 1

    def names(card: dict[str, Any]) -> list[str]:
        return [row["name"] for row in card["entities"]]

    # Counters that start at 0 every day are bars per hour, not a rising line.
    # The time spans have no headings of their own, the buttons at the top name them.
    kinds = [
        card["type"]
        for section in questions(config["views"][2]["sections"])
        for card in section["cards"][1:]
    ]
    assert "heading" not in kinds

    for title in ("Starts nach Art (pro Stunde)", "Abtauungen (pro Stunde)"):
        card = calm[DAY][title]
        assert card["type"] == "statistics-graph"
        assert (card["chart_type"], card["period"]) == ("bar", "hour")
        assert card["stat_types"] == ["change"]
        assert card["days_to_show"] == 1

    for span, days, period, step in (
        (MONTH, 30, "day", "(pro Tag)"),
        (YEAR, 365, "month", "(pro Monat)"),
    ):
        added = (
            warm[span]["Raumtemperatur (Ø)"],
            flow[span]["Spreizung (Ø)"],
            flow[span]["Durchfluss beim Heizen (Ø)"],
            electricity[span][f"Strom {step}"],
        )
        for card in added:
            assert (card["days_to_show"], card["period"]) == (days, period)
        assert names(added[0]) == ["Raum", "Referenzraum"]
        assert names(added[3])[:2] == ["Gesamt", "Davon Warmwasser"]
        # The sensors keep the statistics that the charts ask for.
        for card in added:
            for row in card["entities"]:
                state = hass.states.get(row["entity"])
                assert state is not None
                assert state.attributes["state_class"] == (
                    "total_increasing"
                    if card["stat_types"] == ["change"]
                    else "measurement"
                )
        # myUplink reports the pump speed without a state class.
        assert "Heizungspumpe (Ø)" not in flow[span]
    assert "Heizungspumpe" in flow[DAY]


async def test_additional_heat_and_hot_water_over_time(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Both can cost a lot of electricity, so every time span shows them."""
    add_extras(hass, entry, "de")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    config = async_build_dashboard(hass, entry)
    questions_by_name = charts_by_question(config)
    electricity = questions_by_name["Wie viel Strom braucht sie?"]
    heater = entity_id(hass, entry, "sensor", "add_heat_energy_today")
    for charts in electricity.values():
        rows = next(iter(charts.values()))["entities"]
        assert [row["name"] for row in rows][-1] == "Heizstab"
        assert rows[-1]["entity"] == heater
    # The sentence about it is there in both versions of the text.
    assert "Er sollte fast immer bei 0 liegen." in str(config["views"][2])
    warm = questions_by_name["Ist es warm genug?"]
    for span in (MONTH, YEAR):
        chart = warm[span]["Warmwasser oben (tiefster und höchster Wert)"]
        assert chart["stat_types"] == ["min", "max"]


async def test_long_term_charts_need_a_state_class(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """A sensor without long-term statistics gives no empty chart."""
    registry = er.async_get(hass)
    # Not loaded yet, but known from before the restart
    registry.async_get_or_create(
        "sensor",
        "test",
        "bath",
        suggested_object_id="bath",
        capabilities={"state_class": "measurement"},
    )
    hass.states.async_set("sensor.living", "21", {"unit_of_measurement": "°C"})
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            "room": "sensor.living",
            "reference_room": "sensor.bath",
        },
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    warm = charts_by_question(async_build_dashboard(hass, entry))["Ist es warm genug?"]
    assert len(warm[DAY]["Temperaturen"]["entities"]) == 3
    for span in (MONTH, YEAR):
        (row,) = warm[span]["Raumtemperatur (Ø)"]["entities"]
        assert row["entity"] == "sensor.bath"


@pytest.mark.parametrize(
    ("missing", "titles"),
    [
        ("energy", ("Arbeitszahl",)),
        ("frequency", ("Spreizung", "Durchfluss beim Heizen", "Laufzeit")),
        ("number_of_starts", ("Laufzeit pro", "Starts nach Art")),
    ],
)
async def test_no_empty_charts_without_a_second_source(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    missing: str,
    titles: tuple[str, ...],
) -> None:
    """Some sensors need two sources. Without one of them they never have a value."""
    add_extras(hass, entry, "de")
    hass.config_entries.async_update_entry(
        entry,
        data={key: item for key, item in entry.data.items() if key != missing},
        options={key: item for key, item in entry.options.items() if key != missing},
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    config = async_build_dashboard(hass, entry)
    assert_no_gaps(config["views"][2]["sections"])
    shown = [
        title
        for spans in charts_by_question(config).values()
        for charts in spans.values()
        for title in charts
    ]
    assert [title for title in shown if title.startswith(titles)] == []
    if missing == "energy":
        assert "Wie viel Strom braucht sie?" not in charts_by_question(config)


async def test_no_cards_for_a_removed_source(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """After a source was removed, its charts and tiles are gone."""
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    calm = charts_by_question(async_build_dashboard(hass, entry))["Läuft sie ruhig?"]
    assert "Starts nach Art (pro Tag)" in calm[MONTH]
    assert "Laufzeit beim Heizen (Ø 14 Tage)" in str(
        async_build_dashboard(hass, entry)["views"][1]
    )

    assert await hass.config_entries.async_unload(entry.entry_id)
    data = {key: item for key, item in entry.data.items() if key != "number_of_starts"}
    hass.config_entries.async_update_entry(entry, data=data)
    registry = er.async_get(hass)
    for item in er.async_entries_for_config_entry(registry, entry.entry_id):
        # This is how Home Assistant shows registered entities after a restart.
        hass.states.async_remove(item.entity_id)
        item.write_unavailable_state(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    calm = charts_by_question(async_build_dashboard(hass, entry))["Läuft sie ruhig?"]
    assert "Starts nach Art (pro Tag)" not in calm[MONTH]
    assert "Abtauungen (pro Tag)" in calm[MONTH]
    # Runs are only sorted with the start counter, so these tiles are left out.
    details = str(async_build_dashboard(hass, entry)["views"][1])
    assert "Laufzeit beim Heizen (Ø 14 Tage)" not in details
    assert "Laufzeit für Warmwasser (Ø 14 Tage)" not in details


@pytest.mark.parametrize("count", range(1, 13))
def test_charts_leave_no_gaps(count: int) -> None:
    """Any number of charts fills the page, because every source is optional."""
    charts = _charts([{"type": "history-graph"}] * count)
    assert len(charts) == count
    assert_no_gaps([{"cards": [{"type": "heading"}, *charts]}])


@pytest.mark.parametrize("error", [ValueError("in use"), AttributeError("changed")])
async def test_control_without_dashboard(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry, error: Exception
) -> None:
    """Changed Lovelace internals do not stop the control."""
    with patch(
        "custom_components.nibe_gm.dashboard.async_register_built_in_panel",
        side_effect=error,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.LOADED


async def test_diagnostics(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Notification actions and the weather entity are redacted."""
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            "notify_actions": [{"action": "notify.geheim"}],
            "weather": "weather.musterstadt",
        },
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    result = await async_get_config_entry_diagnostics(hass, entry)
    assert "geheim" not in str(result)
    assert "musterstadt" not in str(result)
    assert result["sources"]["start_value"] == "-300.0"


@pytest.mark.parametrize("unit", [None, "°C"])
async def test_legionella_temperature_has_a_unit(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry, unit: str | None
) -> None:
    """Show °C although myUplink reports this setting without a unit."""
    add_extras(hass, entry, "de")
    attributes = {} if unit is None else {"unit_of_measurement": unit}
    hass.states.async_set("number.legionella", "57.0", attributes)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    name = "Legionellenschutz heizt bis"
    (tile,) = (
        card
        for view in async_build_dashboard(hass, entry)["views"]
        for section in view.get("sections", [])
        for card in section["cards"]
        if card.get("name") == name
    )
    state = hass.states.get(tile["entity"])
    assert state is not None
    assert float(state.state) == 57
    assert state.attributes["unit_of_measurement"] == "°C"


async def test_no_legionella_temperature_without_a_source(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Leave out the sensor and its tile if no entity was selected."""
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert "Legionellenschutz heizt bis" not in str(async_build_dashboard(hass, entry))
    registry = er.async_get(hass)
    unique_id = f"{entry.entry_id}_legionella_target"
    assert registry.async_get_entity_id("sensor", "nibe_gm", unique_id) is None
