"""The dashboard while cooling is evaluated, and unchanged without it."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.template import Template

from custom_components.nibe_gm.const import REQUIRED_ENTITIES
from custom_components.nibe_gm.dashboard_config import async_build_dashboard
from custom_components.nibe_gm.sensor import COOLING_SENSORS

from .conftest import ENTITIES, HeatPump
from .test_control import entity_id, setup
from .test_cooling import COOLING_DAY, change_options, register, with_options
from .test_dashboard import (
    CHARTS,
    DAY,
    MONTH,
    SELECT,
    WEEK,
    YEAR,
    assert_no_gaps,
    entities_in,
    questions,
    selections,
)
from .test_languages import add_extras, assert_english, texts_in

# Outline of the dashboard without cooling, with every optional source. If you change
# the dashboard for everyone on purpose, change this file in the same commit.
OUTLINE_1_16 = Path(__file__).parent / "dashboard_1_16.json"

COOLING_SUPPLY = "sensor.wp_cooling_supply"
ACTIVE_START = "number.wp_start_active_cooling"
COLD = "sensor.wp_cooling_energy"
HOURS = "sensor.wp_cooling_hours"
SOURCES = {
    "cooling_start": "number.wp_start_cooling",
    "cooling_supply_calc": COOLING_SUPPLY,
    "cooling_active_start": ACTIVE_START,
    "cooling_energy": COLD,
    "cooling_hours": HOURS,
}
DEW = {"humidity": "sensor.bad_feuchte", "dew_room": "sensor.bad_temperatur"}


def outline(config: dict[str, Any]) -> list[Any]:
    """Return everything but the long texts, which other tests cover."""
    kept = ("type", "heading", "title", "name", "entity", "entities", "grid_options")
    return [
        [
            view["title"],
            [
                {
                    **{key: item for key, item in section.items() if key != "cards"},
                    "cards": [
                        {key: card[key] for key in kept if key in card}
                        for card in section["cards"]
                    ],
                }
                for section in view["sections"]
            ],
        ]
        for view in config["views"]
    ]


async def cooling_setup(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    language: str = "de",
    *,
    dew: bool = True,
) -> dict[str, Any]:
    """Set up a system that cools, with every source, and return its dashboard."""
    add_extras(hass, entry, language)
    register(hass, sources=SOURCES)
    celsius = {"unit_of_measurement": "°C", "state_class": "measurement"}
    hass.states.async_set(COOLING_SUPPLY, "20", celsius)
    hass.states.async_set(ACTIVE_START, "120", {"unit_of_measurement": "DM"})
    hass.states.async_set(COLD, "5000", {"unit_of_measurement": "kWh"})
    hass.states.async_set(HOURS, "2000", {"unit_of_measurement": "h"})
    if dew:
        hass.states.async_set(DEW["humidity"], "60", {"unit_of_measurement": "%"})
        hass.states.async_set(DEW["dew_room"], "24", celsius)
        with_options(hass, entry, **DEW)
    for key, value in COOLING_DAY.items():
        pump.set(key, value)
    await setup(hass, entry)
    return async_build_dashboard(hass, entry)


def view_conditions(node: Any) -> list[dict[str, Any]]:
    """Return every condition that depends on the heating or the cooling view.

    The buttons of the history page have conditions too, for the time span and for
    how many charts show. Those are there with and without cooling.
    """
    if isinstance(node, list):
        return [found for item in node for found in view_conditions(item)]
    if not isinstance(node, dict):
        return []
    found = [
        condition
        for condition in node.get("visibility", [])
        if condition["condition"] != "screen"
        # An attribute says whether a card has any text, not which view it is for.
        and "attribute" not in condition
        and not condition["entity"].startswith(SELECT)
        # Lists are about a missing value, not about the view.
        and not isinstance(condition.get("state", condition.get("state_not")), list)
    ]
    return found + [
        item
        for key, value in node.items()
        if key != "visibility"
        for item in view_conditions(value)
    ]


def shown(items: list[dict[str, Any]], state: str) -> list[dict[str, Any]]:
    """Return what the frontend shows while "Cooling view active" has a state."""
    result = []
    for item in items:
        conditions = view_conditions({"visibility": item.get("visibility", [])})
        assert len(conditions) <= 1
        if all(
            state == condition["state"]
            if "state" in condition
            else state != condition["state_not"]
            for condition in conditions
        ):
            other = [
                condition
                for condition in item.get("visibility", [])
                if condition not in conditions
            ]
            result.append(
                {key: item[key] for key in item if key != "visibility"}
                | ({"visibility": other} if other else {})
            )
    return result


def page(config: dict[str, Any], index: int, state: str) -> list[dict[str, Any]]:
    """Return the sections of a page as the frontend shows them."""
    return [
        {**section, "cards": shown(section["cards"], state)}
        for section in shown(config["views"][index]["sections"], state)
    ]


def charts(sections: list[dict[str, Any]]) -> dict[str, dict[str, dict[str, Any]]]:
    """Return the charts by question and time span."""
    result: dict[str, dict[str, dict[str, Any]]] = {}
    for section in questions(sections):
        question, *cards = section["cards"]
        if question["icon"] == "mdi:calendar-clock":
            # The recommended schedule has no charts, see test_cooling_schedule.py.
            continue
        spans = result.setdefault(question["heading"], {})
        for card in cards:
            if card["type"] in CHARTS:
                spans.setdefault(selections(card)["span"], {})[card["title"]] = card
        assert cards[-1]["type"] == "markdown"
    return result


@pytest.mark.parametrize("case", ["no_entity", "disabled", "off"])
async def test_same_dashboard_as_before_without_cooling(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry, case: str
) -> None:
    """Without the evaluation of cooling, the dashboard is the one in the outline."""
    add_extras(hass, entry, "de")
    if case != "no_entity":
        register(hass, disabled=case == "disabled", sources=SOURCES)
    if case == "off":
        with_options(hass, entry, cooling="off", **DEW)
    await setup(hass, entry)
    built = async_build_dashboard(hass, entry)
    assert outline(built) == json.loads(OUTLINE_1_16.read_text(encoding="utf-8"))
    # No condition on the view anywhere, so nothing can hide because of cooling.
    assert view_conditions(built) == []


async def test_heating_view_stays_the_same(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """In the heating view, overview and history show what they showed before."""
    built = await cooling_setup(hass, pump, entry)
    await change_options(hass, entry, cooling="off")
    before = async_build_dashboard(hass, entry)
    # Also while the sensor has no state: one of the two versions always shows.
    for state in ("off", "unknown", "unavailable"):
        for index in (0, 2):
            assert page(built, index, state) == before["views"][index]["sections"]


async def test_history_in_the_cooling_view(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The same four questions in the same order, with charts for cooling."""
    config = await cooling_setup(hass, pump, entry)
    view = entity_id(hass, entry, "binary_sensor", "cooling_view")
    buttons, *topics = config["views"][2]["sections"]
    # The buttons for the time span show in both views.
    assert "visibility" not in buttons
    conditions = [section["visibility"] for section in topics]
    assert (
        conditions
        == [[{"condition": "state", "entity": view, "state_not": "on"}]] * 4
        + [[{"condition": "state", "entity": view, "state": "on"}]] * 5
    )

    _buttons, *sections, schedule = page(config, 2, "on")
    assert_no_gaps([*sections, schedule])
    assert schedule["cards"][0]["heading"] == "Empfohlenes Zeitprogramm Kühlung"
    questions = charts(sections)
    assert list(questions) == [
        "Ist es kühl genug?",
        "Läuft sie ruhig?",
        "Wie viel Strom braucht sie?",
        "Fließt die Kälte gut ab?",
    ]
    for spans in questions.values():
        assert list(spans) == [DAY, WEEK, MONTH, YEAR]
    cool, calm, electricity, flow = questions.values()

    def rows(card: dict[str, Any]) -> list[str]:
        return [row["entity"] for row in card["entities"]]

    def own(key: str) -> str:
        return entity_id(hass, entry, "sensor", key)

    assert rows(flow[DAY]["Vorlauf und Rücklauf"]) == [
        ENTITIES["supply_actual"],
        COOLING_SUPPLY,
        ENTITIES["return_line"],
        own("cooling_supply_min"),
        own("dew_point"),
    ]
    # Lines only share a chart if they have the same unit.
    for card in (flow[DAY]["Vorlauf und Rücklauf"], calm[DAY]["Gradminuten"]):
        units = set()
        for entity in rows(card):
            state = hass.states.get(entity)
            assert state is not None
            if "wp_supply" not in entity and "wp_return" not in entity:
                units.add(state.attributes["unit_of_measurement"])
        assert len(units) == 1
    assert rows(calm[DAY]["Verdichterfrequenz"])[0] == ENTITIES["frequency"]
    assert rows(calm[DAY]["Gradminuten"]) == [own("degree_minutes"), ACTIVE_START]

    # The requested frequency would cover the actual one over 7 days.
    assert len(rows(calm[DAY]["Verdichterfrequenz"])) == 2
    assert rows(calm[WEEK]["Verdichterfrequenz"]) == [ENTITIES["frequency"]]
    assert calm[WEEK]["Gradminuten"]["hours_to_show"] == 168

    for span, days, period, step in (
        (MONTH, 30, "day", "(pro Tag)"),
        (YEAR, 365, "month", "(pro Monat)"),
    ):
        expected = {
            f"Kühlstarts und Abbrüche {step}": (calm, ["starts_today", "aborts_today"]),
            "Laufzeit pro Kühlstart": (calm, ["runtime_per_start"]),
            f"Kälte und Strom {step}": (
                electricity,
                ["cold_today", "electricity_today"],
            ),
            "Arbeitszahl Kühlen (Ø, Schätzung)": (electricity, ["performance"]),
            "Kühlgradtage (Ø pro Tag)": (cool, ["degree_days"]),
            "Spreizung beim Kühlen (Ø)": (flow, ["spread_today"]),
            "Durchfluss beim Kühlen (Ø)": (flow, ["flow_today"]),
        }
        for title, (question, keys) in expected.items():
            card = question[span][title]
            assert rows(card) == [own(f"cooling_{key}") for key in keys]
            assert (card["days_to_show"], card["period"]) == (days, period)
            for entity in rows(card):
                state = hass.states.get(entity)
                assert state is not None
                assert state.attributes["state_class"] == (
                    "total_increasing"
                    if card["stat_types"] == ["change"]
                    else "measurement"
                )


async def test_line_of_the_minimum_supply(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The line follows the setting. It is not read from the heat pump."""
    await cooling_setup(hass, pump, entry)
    entity = entity_id(hass, entry, "sensor", "cooling_supply_min")
    line = hass.states.get(entity)
    assert line is not None
    assert line.state == "18.0"
    await change_options(hass, entry, cooling_supply_min=19.5)
    line = hass.states.get(entity)
    assert line is not None
    assert line.state == "19.5"
    assert pump.writes == []


async def test_block_on_the_overview(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The overview names the targets from the settings, and whose they are."""
    config = await cooling_setup(hass, pump, entry)
    first = page(config, 0, "on")[1]["cards"]
    before = page(config, 0, "off")[1]["cards"]
    heading, hints, table = first[-3:]
    assert first[:-3] == before
    # Without hints, the frontend leaves the card out. This condition makes it
    # appear without a reload of the page, "show_empty" would not.
    view = entity_id(hass, entry, "binary_sensor", "cooling_view")
    assert "show_empty" not in hints
    assert hints["visibility"] == [
        {
            "condition": "state",
            "entity": view,
            "attribute": "has_hints",
            "state": "on",
        },
    ]
    state = hass.states.get(view)
    assert state is not None
    assert state.attributes["has_hints"] == "off"
    assert Template(hints["content"], hass).async_render(parse_result=False) == ""
    assert heading["heading"] == "Kühlung"

    def render() -> str:
        return Template(table["content"], hass).async_render(parse_result=False)

    text = render()
    assert "| Starts heute | 0 | höchstens 10 |" in text
    assert "| Laufzeit pro Start (7 Tage) | – | mind. 60 min |" in text
    assert "| Abbrüche an der Grenze heute | 0 | – |" in text
    assert "| Durchfluss heute | – | mind. 9,0 l/min |" in text
    assert "| Abstand zum Taupunkt | 3,2 K | mind. 2 K |" in text
    assert "unsere eigenen, keine Vorgabe von NIBE" in text
    assert "ein Wert aus einem NIBE-Handbuch" in text

    await change_options(
        hass,
        entry,
        cooling_starts_max=6,
        cooling_runtime_good=45,
        cooling_flow_min=10.5,
    )
    text = render()
    for target in ("höchstens 6", "mind. 45 min", "mind. 10,5 l/min"):
        assert target in text


async def test_every_reading_on_the_details_page(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The topic has a tile for each figure, only readings, and only shows in summer."""
    config = await cooling_setup(hass, pump, entry)
    (topic,) = [
        section
        for section in config["views"][1]["sections"]
        if section["cards"][0]["heading"] == "Kühlung"
    ]
    view = entity_id(hass, entry, "binary_sensor", "cooling_view")
    shown = [{"condition": "state", "entity": view, "state": "on"}]
    assert topic["visibility"] == shown
    assert json.dumps(config["views"][1]).count(view) == 1
    topic = {key: item for key, item in topic.items() if key != "visibility"}
    assert_no_gaps([topic])
    assert set(entities_in(topic)) == {
        COOLING_SUPPLY,
        HOURS,
        entity_id(hass, entry, "binary_sensor", "cooling_active"),
        entity_id(hass, entry, "binary_sensor", "cooling_season"),
        *(entity_id(hass, entry, "sensor", item.key) for item in COOLING_SENSORS),
    }
    assert "Am Taupunkt setzt sich Wasser" in topic["cards"][-1]["content"]
    # A tap on a number of the heat pump would allow to change it.
    assert not any(item.startswith("number.") for item in entities_in(topic))


async def test_cooling_dashboard_in_both_languages(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Both languages have the same structure, and nothing stays German."""
    german = await cooling_setup(hass, pump, entry)
    with_options(hass, entry, language="en")
    await hass.async_block_till_done()
    english = async_build_dashboard(hass, entry)
    for source, translated in zip(texts_in(german), texts_in(english), strict=True):
        for text in (source, translated):
            assert "||" not in text
            assert "[[" not in text
        assert_english(translated)
        assert "noch nicht" not in source or "Grafiken" not in source
    table = page(english, 0, "on")[1]["cards"][-1]["content"]
    rendered = Template(table, hass).async_render(parse_result=False)
    assert "| Water flow today | – | at least 9.0 l/min |" in rendered
    assert_english(rendered)


async def test_only_start_cooling(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """With the required entities alone, charts without a source are left out."""
    required = list(REQUIRED_ENTITIES)
    hass.config_entries.async_update_entry(
        entry, data={key: ENTITIES[key] for key in required}
    )
    register(hass)
    await setup(hass, entry)
    config = async_build_dashboard(hass, entry)
    sections = page(config, 2, "on")
    assert_no_gaps(sections)
    assert_no_gaps(
        [
            section
            for section in config["views"][1]["sections"]
            if section["cards"][0]["heading"] == "Kühlung"
        ]
    )
    assert all(hass.states.get(item) for item in entities_in(config))
    questions = charts(sections)
    # Without a meter there is nothing to say about the electricity.
    assert list(questions) == [
        "Ist es kühl genug?",
        "Läuft sie ruhig?",
        "Fließt die Kälte gut ab?",
    ]
    _cool, calm, flow = questions.values()
    assert list(calm[DAY]) == ["Kühlstarts und Abbrüche (pro Stunde)"]
    (supply,) = flow[DAY].values()
    assert [row["name"] for row in supply["entities"]] == [
        "Vorlauf Ist",
        "Mindestvorlauf",
    ]


@pytest.mark.parametrize(
    ("missing", "title"),
    [("energy", "Kälte"), ("cooling_energy", "Strom fürs Kühlen")],
)
async def test_one_meter_missing(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    missing: str,
    title: str,
) -> None:
    """The chart is named after what it shows, and the factor needs both."""
    await cooling_setup(hass, pump, entry)
    await change_options(hass, entry, **{missing: None})
    if missing == "energy":
        options = {key: item for key, item in entry.options.items() if key != missing}
        hass.config_entries.async_update_entry(entry, options=options)
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
    config = async_build_dashboard(hass, entry)
    electricity = charts(page(config, 2, "on"))["Wie viel Strom braucht sie?"]
    assert list(electricity[MONTH]) == [f"{title} (pro Tag)"]


async def test_source_turned_off_or_view_sensor_turned_off(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """A source that is off gives no line. Without the sensor, heating shows."""
    await cooling_setup(hass, pump, entry)
    with_options(hass, entry, cooling_supply_calc=COOLING_SUPPLY)
    registry = er.async_get(hass)
    registry.async_update_entity(
        COOLING_SUPPLY, disabled_by=er.RegistryEntryDisabler.USER
    )
    hass.states.async_remove(COOLING_SUPPLY)
    await hass.async_block_till_done()
    assert COOLING_SUPPLY not in set(entities_in(async_build_dashboard(hass, entry)))

    registry.async_update_entity(
        entity_id(hass, entry, "binary_sensor", "cooling_view"),
        disabled_by=er.RegistryEntryDisabler.USER,
    )
    config = async_build_dashboard(hass, entry)
    assert view_conditions(config) == []
    assert len(questions(config["views"][2]["sections"])) == 4
    # The readings do not depend on the view. The selection would change nothing.
    details = [item["cards"][0]["heading"] for item in config["views"][1]["sections"]]
    assert "Kühlung" in details
    assert "Ansicht" not in {
        item["cards"][0]["heading"] for item in config["views"][3]["sections"]
    }


async def test_unit_changed_by_the_user(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """A value in another unit keeps that unit and does not pass as minutes."""
    config = await cooling_setup(hass, pump, entry)
    table = page(config, 0, "on")[1]["cards"][-1]["content"]
    runtime = entity_id(hass, entry, "sensor", "cooling_runtime_per_start")

    def row(value: str, unit: str) -> str:
        hass.states.async_set(runtime, value, {"unit_of_measurement": unit})
        text = Template(table, hass).async_render(parse_result=False)
        (line,) = [item for item in text.splitlines() if "Laufzeit pro Start" in item]
        return line.split("|")[2].strip()

    assert row("45", "min") == "45 min"
    assert row("0.75", "h") == "0,75 h"


@pytest.mark.parametrize(
    ("source", "keys"),
    [
        (COLD, ("cooling_cold_today", "cooling_performance")),
        (DEW["humidity"], ("dew_point", "dew_point_margin")),
        (DEW["dew_room"], ("dew_point", "dew_point_margin")),
    ],
)
async def test_no_cards_while_a_source_is_turned_off(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    source: str,
    keys: tuple[str, ...],
) -> None:
    """Figures that lost their source leave the pages, and come back with it."""
    with_options(hass, entry, cooling_energy=COLD)
    registry = er.async_get(hass)
    if source != COLD:
        domain, object_id = source.split(".")
        registry.async_get_or_create(
            domain, "test", object_id, suggested_object_id=object_id
        )
    before = await cooling_setup(hass, pump, entry)
    figures = {entity_id(hass, entry, "sensor", key) for key in keys}
    assert figures <= set(entities_in(before))

    registry.async_update_entity(source, disabled_by=er.RegistryEntryDisabler.USER)
    known = hass.states.get(source)
    assert known is not None
    hass.states.async_remove(source)
    await hass.async_block_till_done()
    config = async_build_dashboard(hass, entry)
    text = json.dumps(config, ensure_ascii=False)
    assert [item for item in figures if item in text] == []
    assert_no_gaps(page(config, 2, "on"))
    assert ("Am Taupunkt" in text) == (source == COLD)

    registry.async_update_entity(source, disabled_by=None)
    hass.states.async_set(source, known.state, known.attributes)
    await hass.async_block_till_done()
    assert async_build_dashboard(hass, entry) == before


def test_differences_are_no_temperatures() -> None:
    """3 K of difference are 3 °C of difference, not -270 °C."""
    kelvin = [
        item
        for item in COOLING_SENSORS
        if item.native_unit_of_measurement == UnitOfTemperature.KELVIN
    ]
    assert {item.key for item in kelvin} == {"cooling_spread_today", "dew_point_margin"}
    for item in kelvin:
        assert item.device_class is SensorDeviceClass.TEMPERATURE_DELTA
