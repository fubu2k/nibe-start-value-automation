"""The look of the dashboard: own card, theme and the buttons of the history page."""

from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any
from unittest.mock import patch

import pytest
from pytest_homeassistant.common import MockConfigEntry, mock_restore_cache
from pytest_homeassistant.typing import ClientSessionGenerator

from homeassistant.components.frontend import DATA_EXTRA_MODULE_URL
from homeassistant.config_entries import ConfigEntryDisabler, ConfigEntryState
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import entity_registry as er

from custom_components.nibe_gm.const import (
    DASHBOARD_CARDS_URL,
    DASHBOARD_THEME,
    HERO_CARD,
    REQUIRED_ENTITIES,
)
from custom_components.nibe_gm.dashboard import THEME
from custom_components.nibe_gm.dashboard_cards import (
    _charts,
    _hero,
    _main,
    _one_span,
    _span_switch,
)
from custom_components.nibe_gm.dashboard_config import async_build_dashboard
from custom_components.nibe_gm.select import DETAILS, SPANS
from custom_components.nibe_gm.texts import GERMAN

from .conftest import ENTITIES, HeatPump
from .test_control import entity_id, setup
from .test_dashboard import CHARTS, as_selected, questions, selections
from .test_languages import add_extras

CARDS = Path("custom_components/nibe_gm/frontend/nibe-gm-cards.js")
CODE = CARDS.read_text(encoding="utf-8")
THEMES = "frontend_themes"
EMPTY = "Keine Grafik"


def chart(title: str) -> dict[str, Any]:
    """Return a chart as the builders hand it over."""
    return {"type": "history-graph", "title": title}


async def select(hass: HomeAssistant, entity: str, option: str) -> None:
    """Choose an option, as a tap on a button does."""
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": entity, "option": option},
        blocking=True,
    )


async def test_buttons_of_the_history_page(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Time span and amount are selections that only change the display."""
    coordinator = await setup(hass, entry)
    span = entity_id(hass, entry, "select", "history_span")
    detail = entity_id(hass, entry, "select", "history_detail")
    for entity, options in ((span, SPANS), (detail, DETAILS)):
        state = hass.states.get(entity)
        assert state is not None
        # A new setup starts with the last 24 hours and the key charts.
        assert state.state == options[0]
        assert state.attributes["options"] == list(options)

    log = entity_id(hass, entry, "sensor", "change_log")
    before = hass.states.get(log)
    assert before is not None
    await select(hass, span, "year")
    await select(hass, detail, "all")
    await hass.async_block_till_done()
    assert hass.states.get(span).state == "year"  # type: ignore[union-attr]
    assert hass.states.get(detail).state == "all"  # type: ignore[union-attr]
    # Nothing goes to the heat pump, and the change log stays as it is.
    assert pump.writes == []
    after = hass.states.get(log)
    assert after is not None
    assert after.attributes["history"] == before.attributes["history"]
    assert coordinator.data.writes == 18

    buttons, *_topics = async_build_dashboard(hass, entry)["views"][2]["sections"]
    assert [card["entity"] for card in buttons["cards"]] == [span, detail]
    for card in buttons["cards"]:
        assert card["features"] == [{"type": "select-options", "style": "buttons"}]


async def test_selection_survives_a_restart(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The page opens the way it was left. An unknown value is ignored."""
    mock_restore_cache(
        hass,
        [
            State("select.nibe_startwert_automatik_zeitraum_im_verlauf", "month"),
            State("select.nibe_startwert_automatik_umfang_im_verlauf", "everything"),
        ],
    )
    await setup(hass, entry)
    span = hass.states.get(entity_id(hass, entry, "select", "history_span"))
    detail = hass.states.get(entity_id(hass, entry, "select", "history_detail"))
    assert span is not None
    assert detail is not None
    assert (span.state, detail.state) == ("month", "main")


async def test_key_charts_and_all_charts(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """With "key charts", every question shows its most important chart.

    The compressor and the outdoor temperature are two, because one chart of the
    long-term statistics has only one unit.
    """
    add_extras(hass, entry, "de")
    await setup(hass, entry)
    history = questions(async_build_dashboard(hass, entry)["views"][2]["sections"])
    key_charts: dict[str, list[str]] = {}
    for section in history:
        for span in SPANS:
            few = as_selected(section["cards"], span, "main")
            everything = as_selected(section["cards"], span, "all")
            titles = [card["title"] for card in few if card["type"] in CHARTS]
            assert len(titles) == (
                2 if titles[0].startswith("Laufzeit des Verdichters") else 1
            )
            key_charts.setdefault(span, []).extend(titles)
            # "All charts" only adds charts, it takes none away.
            assert [card for card in few if card not in everything] == []
            assert len(everything) > len(few)
            # A key chart takes the whole row.
            for card in few:
                if card["type"] in CHARTS:
                    assert card["grid_options"]["columns"] == "full"
    assert key_charts["day"] == [
        "Temperaturen",
        "Verdichter und Außentemperatur",
        "Strom (pro Stunde)",
        "Vorlauf und Rücklauf",
    ]
    assert key_charts["week"] == [
        "Temperaturen",
        "Verdichter und Außentemperatur",
        "Strom (pro Tag)",
        "Vorlauf und Rücklauf",
    ]
    assert key_charts["month"] == [
        title.replace("pro Monat", "pro Tag") for title in key_charts["year"]
    ]
    assert key_charts["year"] == [
        "Temperaturen (Ø)",
        "Laufzeit des Verdichters (pro Monat)",
        "Außentemperatur zum Vergleich (Ø)",
        "Strom (pro Monat)",
        "Vorlauf und Rücklauf (Ø)",
    ]
    # No key of the builders reaches the frontend, which would refuse the card.
    text = str(history)
    assert "'main'" not in text
    assert "'tall'" not in text


async def test_headings_show_the_current_values(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Next to each question stands what the heat pump reports right now."""
    add_extras(hass, entry, "de")
    await setup(hass, entry)
    history = questions(async_build_dashboard(hass, entry)["views"][2]["sections"])
    badges = [
        [badge["entity"] for badge in section["cards"][0]["badges"]]
        for section in history
    ]
    assert badges == [
        ["sensor.room", ENTITIES["outdoor_raw"]],
        [ENTITIES["frequency"], entity_id(hass, entry, "sensor", "cold_today")],
        [entity_id(hass, entry, "sensor", "energy_today")],
        [ENTITIES["supply_actual"], ENTITIES["return_line"]],
    ]
    for section in history:
        for badge in section["cards"][0]["badges"]:
            assert hass.states.get(badge["entity"]) is not None
            assert badge["show_state"] is True


def test_one_time_span_at_a_time() -> None:
    """Charts get the condition of their time span, and the headings go."""
    day = {"type": "heading", "heading": "Tag", "icon": "mdi:calendar-today"}
    month = {"type": "heading", "heading": "Monat", "icon": "mdi:calendar-month"}
    note = {"type": "markdown", "content": "Normal ist"}
    section = {
        "type": "grid",
        "cards": [
            {"type": "heading", "heading": "Frage", "icon": "mdi:help"},
            day,
            *_charts([_main(chart("A")), chart("B"), chart("C")]),
            month,
            *_charts([chart("D")]),
            note,
        ],
    }
    built = _one_span(section, "select.span", "select.detail", EMPTY)
    assert built is not None
    question, no_week, no_year, *cards, last = built["cards"]
    assert question["heading"] == "Frage"
    assert last == note
    assert [card["title"] for card in cards] == ["A", "B", "C", "D"]
    assert [selections(card) for card in cards] == [
        {"span": "day"},
        {"span": "day", "detail": "all"},
        {"span": "day", "detail": "all"},
        # Without a marked chart, the first one is the key chart.
        {"span": "month"},
    ]
    # Two time spans have no chart here, and the page says so instead of staying empty.
    assert no_week["content"] == no_year["content"] == EMPTY
    assert selections(no_week) == {"span": "week"}
    assert selections(no_year) == {"span": "year"}

    # Without the selections, everything stays below each other, as before.
    plain = _one_span(section, None, None, EMPTY)
    assert plain is not None
    assert [card["type"] for card in plain["cards"]].count("heading") == 3
    assert "visibility" not in str(plain)
    assert "main" not in str(plain["cards"])
    assert _one_span(None, "select.span", "select.detail", EMPTY) is None


@pytest.mark.parametrize("count", range(1, 9))
@pytest.mark.parametrize("marked", [0, 1, 2])
def test_charts_fill_rows(count: int, marked: int) -> None:
    """Key charts take a row, the others pair up. No row ends early."""
    given = [
        _main(chart(str(index))) if index < marked else chart(str(index))
        for index in range(count)
    ]
    built = _charts(given)
    used = 0
    for card in built:
        width = card["grid_options"]["columns"]
        used = 0 if width == "full" else (used + width) % 24
        assert width in ("full", 12)
    assert used == 0
    assert sum(1 for card in built if card.get("main")) == max(1, min(marked, count))
    assert _charts([None]) == []


def test_tall_chart() -> None:
    """Two units give two graphs in one card, which get more rows."""
    tall, normal = _charts([_main({**chart("A"), "tall": True}), _main(chart("B"))])
    assert tall["grid_options"]["rows"] > normal["grid_options"]["rows"]
    assert "tall" not in tall


def test_buttons_without_entities() -> None:
    """If a selection was turned off, its buttons are left out."""
    names = ("Zeitraum", "Umfang")
    assert _span_switch(None, None, names) is None
    alone = _span_switch("select.span", None, names)
    assert alone is not None
    (tile,) = alone["cards"]
    assert tile["grid_options"] == {"columns": "full"}
    both = _span_switch("select.span", "select.detail", names)
    assert both is not None
    assert [card["name"] for card in both["cards"]] == list(names)


async def test_history_without_the_selections(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """With both selections turned off, the page shows everything, as before 1.31."""
    await setup(hass, entry)
    registry = er.async_get(hass)
    for key in ("history_span", "history_detail"):
        registry.async_update_entity(
            entity_id(hass, entry, "select", key),
            disabled_by=er.RegistryEntryDisabler.USER,
        )
    history = async_build_dashboard(hass, entry)["views"][2]["sections"]
    # Only the badges next to a long heading depend on the width of the screen.
    assert not any("visibility" in card for part in history for card in part["cards"])
    assert "'condition': 'state'" not in str(history)
    assert history == questions(history)
    spans = [
        card["heading"] for card in history[0]["cards"][1:] if card["type"] == "heading"
    ]
    assert spans == [
        "Letzte 24 Stunden",
        "Letzte 7 Tage",
        "Letzte 30 Tage (pro Tag)",
        "Letzte 12 Monate (pro Monat)",
    ]


async def test_status_card(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The overview starts with the own card, which gets every text from here."""
    add_extras(hass, entry, "de")
    await setup(hass, entry)
    first = async_build_dashboard(hass, entry)["views"][0]["sections"][0]
    # Over the whole page and without a panel
    assert (first["column_span"], first["background"]) == (3, False)
    # The second one is the help for an alarm.
    card, _alarm = first["cards"]
    assert card["type"] == HERO_CARD
    assert card["entity"] == entity_id(hass, entry, "sensor", "summary")
    assert card["frequency"] == ENTITIES["frequency"]
    assert card["defrost"] == ENTITIES["defrost"]
    # With a local connection the defrost is a word. The card has to know them.
    assert card["defrost_words"] == [
        "active",
        "active defrost",
        "passive",
        "passive defrost",
    ]
    assert "defrost_words" in CODE
    assert [chip["name"] for chip in card["chips"]] == [
        "Draußen",
        "Im Haus",
        "Verdichter",
        "Vorlauf",
    ]
    assert all(hass.states.get(chip["entity"]) for chip in card["chips"])
    # Everything the card can say: the four levels and the texts it asks for by name
    levels = {"good", "notice", "problem", "unknown"}
    assert set(card["labels"]) == levels | set(re.findall(r"labels\.(\w+)", CODE))


async def test_status_card_with_the_required_sources(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Without the optional sources, the card has fewer values and still works."""
    hass.config_entries.async_update_entry(
        entry, data={key: ENTITIES[key] for key in REQUIRED_ENTITIES}
    )
    await setup(hass, entry)
    card, _alarm = async_build_dashboard(hass, entry)["views"][0]["sections"][0][
        "cards"
    ]
    assert card["frequency"] is None
    assert [chip["name"] for chip in card["chips"]] == ["Draußen", "Vorlauf"]
    assert _hero(None, GERMAN, frequency=None, defrost=None, chips=()) is None


async def test_card_and_theme_are_offered(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    hass_client: ClientSessionGenerator,
) -> None:
    """The browser can load the card, and the pages find their theme."""
    await setup(hass, entry)
    client = await hass_client()
    response = await client.get(DASHBOARD_CARDS_URL)
    assert response.status == 200
    assert "nibe-gm-hero" in await response.text()
    urls = hass.data[DATA_EXTRA_MODULE_URL].urls
    assert [url for url in urls if url.startswith(DASHBOARD_CARDS_URL)] != []

    assert hass.data[THEMES][DASHBOARD_THEME] == THEME
    views = async_build_dashboard(hass, entry)["views"]
    assert [view["theme"] for view in views] == [DASHBOARD_THEME] * 4

    # A reload of the integration registers nothing twice.
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    urls = hass.data[DATA_EXTRA_MODULE_URL].urls
    assert len([url for url in urls if url.startswith(DASHBOARD_CARDS_URL)]) == 1

    # Reloading the themes of Home Assistant keeps the one of the dashboard.
    hass.data[THEMES] = {"Eigenes": {"primary-color": "red"}}
    hass.bus.async_fire("themes_updated")
    await hass.async_block_till_done()
    assert set(hass.data[THEMES]) == {"Eigenes", DASHBOARD_THEME}

    # Removing the integration takes both away again, for the next page load.
    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert set(hass.data[THEMES]) == {"Eigenes"}
    urls = hass.data[DATA_EXTRA_MODULE_URL].urls
    assert [url for url in urls if url.startswith(DASHBOARD_CARDS_URL)] == []


async def test_look_without_our_own_dashboard(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """A copy of the dashboard needs card and theme, but not a disabled entry."""
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "show_dashboard": False}
    )
    await setup(hass, entry)

    def offered() -> tuple[bool, bool]:
        """Return whether the theme and the card are there."""
        urls = hass.data[DATA_EXTRA_MODULE_URL].urls
        return DASHBOARD_THEME in hass.data[THEMES], any(
            url.startswith(DASHBOARD_CARDS_URL) for url in urls
        )

    assert offered() == (True, True)
    await hass.config_entries.async_set_disabled_by(
        entry.entry_id, ConfigEntryDisabler.USER
    )
    await hass.async_block_till_done()
    assert offered() == (False, False)
    await hass.config_entries.async_set_disabled_by(entry.entry_id, None)
    await hass.async_block_till_done()
    assert offered() == (True, True)


async def test_own_averages_are_bars_per_month(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """A line with the single point of the first month would show nothing."""
    add_extras(hass, entry, "de")
    await setup(hass, entry)
    charts = {
        (card["title"], card["period"]): card
        for section in async_build_dashboard(hass, entry)["views"][2]["sections"]
        for card in section["cards"]
        if card["type"] == "statistics-graph"
    }
    for title in (
        "Laufzeit pro Kaltstart",
        "Arbeitszahl (Ø, Schätzung)",
        "Spreizung (Ø)",
        "Durchfluss beim Heizen (Ø)",
    ):
        assert charts[title, "month"]["chart_type"] == "bar"
        assert charts[title, "month"]["stat_types"] == ["mean"]
        assert charts[title, "day"]["chart_type"] == "line"
    # Home Assistant knows the sources for longer.
    assert charts["Temperaturen (Ø)", "month"]["chart_type"] == "line"


async def test_control_runs_without_the_look(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """If Home Assistant refuses the card or the theme, only the look is missing."""
    with patch(
        "custom_components.nibe_gm.dashboard.add_extra_js_url",
        side_effect=KeyError("frontend_extra_module_url"),
    ):
        await setup(hass, entry)
    assert "Could not add the look of the dashboard" in caplog.text
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get(entity_id(hass, entry, "sensor", "status")) is not None
    assert len(async_build_dashboard(hass, entry)["views"]) == 4


def test_card_is_safe() -> None:
    """The card sets texts as plain text and loads or runs nothing."""
    code = CODE
    for word in ("innerHTML", "outerHTML", "insertAdjacentHTML", "eval(", "fetch("):
        assert word not in code
    assert "Function(" not in code
    # The only address is the name of the SVG format, which is never loaded.
    assert set(re.findall(r"https?://[^\"']+", code)) == {"http://www.w3.org/2000/svg"}
    # People who turned animations off in their system get none.
    assert "prefers-reduced-motion" in code


def rgb(color: str) -> list[float]:
    """Return the three parts of a color such as #0b7a52."""
    return [int(color[index : index + 2], 16) for index in (1, 3, 5)]


def contrast(first: list[float], second: list[float]) -> float:
    """Return the contrast of two colors as WCAG 2 defines it."""

    def brightness(color: list[float]) -> float:
        parts = [part / 255 for part in color]
        red, green, blue = (
            part / 12.92 if part <= 0.04045 else ((part + 0.055) / 1.055) ** 2.4
            for part in parts
        )
        return 0.2126 * red + 0.7152 * green + 0.0722 * blue

    dark, light = sorted((brightness(first), brightness(second)))
    return (light + 0.05) / (dark + 0.05)


@pytest.mark.parametrize("level", ["good", "notice", "problem", "unknown"])
def test_text_on_the_card_is_easy_to_read(level: str) -> None:
    """Text has a contrast of at least 4.5 to 1, also on the values (chips)."""
    look: dict[str, str] = {}
    for rules in re.findall(rf"ha-card(?:\.{level})? {{([^}}]*)}}", CODE):
        look |= dict(re.findall(r"--([\w-]+): ([^;]+);", rules))
    ink = rgb(look["ink"])
    for name in "abc":
        below = rgb(look[name])
        assert contrast(ink, below) >= 4.5
        for chip in ("chip", "chip-hover"):
            *over, alpha = map(float, re.findall(r"[\d.]+", look[chip]))
            mixed = [
                low * (1 - alpha) + high * alpha
                for low, high in zip(below, over, strict=True)
            ]
            assert contrast(ink, mixed) >= 4.5
    # Nothing makes the text paler again.
    assert "opacity" not in re.findall(r"\.mode {([^}]*)}", CODE)[0]


def test_card_in_action() -> None:
    """The card shows the level, what the compressor does and what is off.

    It runs in Node.js with a few stand-ins for the browser.
    """
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is not installed")
    result = subprocess.run(  # noqa: S603
        [node, str(Path(__file__).parent / "frontend" / "hero.mjs"), str(CARDS)],
        capture_output=True,
        check=True,
        text=True,
        timeout=30,
    )
    shown = json.loads(result.stdout)

    # The space bar works as well, without scrolling the page.
    assert shown["keys"] == {"Enter": [1, True], " ": [1, True], "a": [0, False]}
    # Only a change of an own entity or of the way to write it draws the card again.
    assert shown["draws"] == [1, 1, 1, 2, 3]
    running = shown["running"]
    assert (running["level"], running["title"]) == ("good", "GOOD")
    assert (running["mode"], running["icon"]) == ("RUNNING", "mdi:fan")
    assert (running["text"], running["chip"]) == ("Fine.", "3.5 °C")
    assert (running["aside"], running["rows"]) == ("", [])
    assert shown["resting"]["mode"] == "IDLE"
    # myUplink reports the defrost as a number, a local connection as a word.
    for case in ("defrost_number", "defrost_word"):
        assert shown[case]["mode"] == "DEFROSTING"
        assert shown[case]["icon"] == "mdi:snowflake-melt"
    assert shown["no_defrost_word"]["mode"] == "RUNNING"
    # Without a reading, the card claims nothing about the compressor.
    offline = shown["offline"]
    assert (offline["level"], offline["title"]) == ("unknown", "UNKNOWN")
    assert (offline["mode"], offline["text"]) == ("", "WAITING")
    assert offline["chip"] == "–"
    assert shown["no_frequency"]["mode"] == ""
    assert shown["no_frequency"]["title"] == "NOTICE"

    # What is off is listed. Text of a sensor stays text, it never becomes a tag.
    odd = shown["odd"]
    script = "<img src=x onerror=alert(1)>"
    assert (odd["title"], odd["aside"], odd["text"]) == ("PROBLEM", "OFF", script)
    assert odd["rows"] == [
        "❗ B: 3 · 4. Do this",
        f"⚠️ {script}: 5 · 6",
    ]
