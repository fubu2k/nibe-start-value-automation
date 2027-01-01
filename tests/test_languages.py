"""German and English: dashboard, sentences, ratings and push messages."""

from __future__ import annotations

import ast
from collections.abc import Iterator
from datetime import UTC, datetime
import json
from pathlib import Path
import re
from typing import Any

import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers.template import Template

from custom_components.nibe_gm.const import DOMAIN, REQUIRED_ENTITIES
from custom_components.nibe_gm.dashboard_config import async_build_dashboard
from custom_components.nibe_gm.logic import CheckResult
from custom_components.nibe_gm.ratings import PUMP_TYPES, Values, checks, summary
from custom_components.nibe_gm.texts import ENGLISH, GERMAN, select_texts

from .conftest import ENTITIES, HeatPump
from .test_control import press, setup, switch, value

COMPONENT = Path("custom_components/nibe_gm")
UMLAUT = re.compile("[äöüßÄÖÜ„]")
GERMAN_WORDS = re.compile(
    r"\b(und|der|die|das|ist|nicht|heute|Abtauung\w*|Heizstab|Vorlauf|Tag|Tage|bis"
    r"|Startwert|Strom|Raum|Warmwasser|Woche|Monat|mind|GM|Prognose)\b"
)
EXTRAS = {
    "energy": ("sensor.strom", "5", "kWh"),
    "heat_output": ("sensor.heat", "4", "kW"),
    "add_heat": ("sensor.add", "0", "kW"),
    "room": ("sensor.room", "21", "°C"),
    "reference_room": ("sensor.bath", "23", "°C"),
    "hot_water_charging": ("sensor.bt6", "48", "°C"),
    "hot_water_top": ("sensor.bt7", "46", "°C"),
    "alarm": ("binary_sensor.alarm", "off", None),
    "alarm_count": ("sensor.alarms", "0", None),
    "legionella": ("number.legionella", "57", "°C"),
    "block": ("binary_sensor.block", "off", None),
}


def add_extras(
    hass: HomeAssistant, entry: MockConfigEntry, language: str, **options: Any
) -> None:
    """Use every optional source, so nothing is missing on the dashboard."""
    for entity_id, state, unit in EXTRAS.values():
        attributes = {"unit_of_measurement": unit} if unit else {}
        if unit == "°C" and entity_id.startswith("sensor."):
            attributes["state_class"] = "measurement"
        hass.states.async_set(entity_id, state, attributes)
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            **{key: item[0] for key, item in EXTRAS.items()},
            "language": language,
            **options,
        },
    )


def texts_in(node: Any) -> Iterator[str]:
    """Yield every text a person can read."""
    if isinstance(node, dict):
        # Which tiles narrow columns get in another width depends on the language.
        if "'(max-width" in str(node.get("visibility")):
            return
        for key, item in node.items():
            if key in ("title", "heading", "name", "content"):
                if isinstance(item, str):
                    yield item
            elif key != "path":
                yield from texts_in(item)
    elif isinstance(node, list):
        for item in node:
            yield from texts_in(item)


def assert_english(text: str) -> None:
    """Fail on German remains."""
    # Entity IDs and Jinja code are no texts.
    plain = re.sub(r"\{%.*?%\}|\{\{.*?\}\}", "", text, flags=re.DOTALL)
    assert not UMLAUT.search(plain), plain
    assert not GERMAN_WORDS.search(plain), plain


async def test_dashboard_in_both_languages(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Both dashboards have the same structure, and nothing stays German."""
    add_extras(hass, entry, "de")
    await setup(hass, entry)
    german = async_build_dashboard(hass, entry)
    add_extras(hass, entry, "en")
    english = async_build_dashboard(hass, entry)
    assert [view["title"] for view in english["views"]] == [
        "Overview",
        "Details",
        "History",
        "Settings",
    ]
    # Links keep working after a change of the language.
    assert [view["path"] for view in english["views"]] == [
        view["path"] for view in german["views"]
    ]
    pairs = list(zip(texts_in(german), texts_in(english), strict=True))
    assert len(pairs) > 150
    for source, translated in pairs:
        for text in (source, translated):
            assert "||" not in text
            assert "[[" not in text
        assert_english(translated)
        if translated.startswith(("{%", "##")) or len(translated) > 60:
            assert source != translated

    def render(config: dict[str, Any]) -> str:
        return "\n".join(
            Template(card["content"], hass).async_render(parse_result=False)
            for view in config["views"]
            for section in view["sections"]
            for card in section["cards"]
            if card["type"] == "markdown"
        )

    # The sentences and rows come from the coordinator.
    entry.runtime_data.async_refresh_data()
    await hass.async_block_till_done()
    rendered = render(async_build_dashboard(hass, entry))
    assert "| Room temperature | 21.0&nbsp;°C | reference 21.0 °C | ✅ |" in rendered
    assert "piggy bank" in rendered
    assert_english(rendered)


def every_values() -> Iterator[Values]:
    """Yield values that trigger every rating text."""
    for length, outdoor in ((5, 0), (45, 0), (100, 0), (45, 8), (130, 0)):
        yield Values(run_length=length, outdoor_mean=outdoor)
    for low, high in ((1.0, 40.0), (6.0, 6.8)):
        for number in (low, high):
            yield Values(
                cold_per_day=number,
                defrosts_per_day=number,
                defrost_longest=number,
                defrosts_measured=4,
                defrosts_long=4 if number > low else 0,
                defrosts_mild=5,
                defrosts_mild_per_day=4 if number > low else 1,
                room=number,
                room_7d=number,
                reference_room=number,
                cop_today=number,
                cop_month=3.0,
                cop_earlier=number,
                cop_band=0,
                add_heat_hours=number,
                add_heat_margin_min=number,
                spread_low=number,
                spread_high=number,
                spread_high_minutes=60,
                flow=number,
                flow_minutes=60,
                hot_water_top=number,
                legionella_days=number,
                hot_water_share=0.2,
                kwh_per_kd=number,
                kwh_per_kd_previous=number if number > 1 else None,
                alarm=True,
            )
    yield Values(cop_month=3.0, cop_band=0, room_7d=21.0)
    yield Values(defrost_longest=5.0, defrosts_measured=1)
    yield Values(legionella_recorded_days=15)
    # A warm house with a reference room that is too cool
    yield Values(room_7d=23.0, reference_room=18.0)
    yield Values(spread_high=4.0, spread_high_minutes=10)
    yield Values(spread_high=9.0, spread_high_minutes=60, flow=9.0, flow_minutes=60)
    yield Values(flow=5.0, flow_minutes=10)
    yield Values(spread_high=9.0, spread_high_minutes=60)


def test_ratings_in_english() -> None:
    """All ratings exist in English and use the English number format."""
    for values in every_values():
        english = checks(values, ENGLISH)
        german = checks(values, GERMAN)
        assert [row.level for row in english] == [row.level for row in german]
        for row in english:
            for text in (row.name, row.value, row.guide, row.hint):
                assert_english(text)
                assert not re.search(r"\d,\d\b", text)
    rows = {row.name: row for row in checks(Values(cold_per_day=16), ENGLISH)}
    assert rows["Cold starts per year (projected)"].value == "5,840"
    for kind in PUMP_TYPES.values():
        for pair in (kind.name, kind.cop_guide, kind.source):
            assert_english(ENGLISH(*pair))


@pytest.mark.parametrize("status", list(CheckResult))
def test_sentences_in_english(status: CheckResult) -> None:
    """Every sentence of the traffic light exists in English."""
    now = datetime(2026, 12, 16, 10, 30, tzinfo=UTC)
    for current in (-300, -220, -150, -60):
        for enabled in (True, False):
            for mean in (None, 4.25, 15.0):
                for later in (None, now.replace(hour=12), now.replace(day=20)):
                    _, text = summary(
                        now=now,
                        enabled=enabled,
                        status=status,
                        last_result=status,
                        paused_until=later,
                        mean=mean,
                        heating_stop=11.0,
                        current=current,
                        stages=(-300, -220, -150),
                        next_change=now.replace(day=17),
                        rows=checks(Values(run_length=45), ENGLISH),
                        t=ENGLISH,
                    )
                    assert_english(text)


def test_example_sentence() -> None:
    """The sentences read naturally."""
    now = datetime(2026, 12, 16, 10, 30, tzinfo=UTC)
    _, text = summary(
        now=now,
        enabled=True,
        status=CheckResult.NO_CHANGE,
        last_result=None,
        paused_until=None,
        mean=4.2,
        heating_stop=11.0,
        current=-220,
        stages=(-300, -220, -150),
        next_change=now.replace(hour=12, minute=0),
        rows=[],
        t=ENGLISH,
    )
    assert text == (
        "Everything is fine. The outdoor average is 4.2 °C. The stage for the "
        "transition between mild and cold is set. The heat pump waits longer "
        "before it starts. Another start value fits the weather now. The automation "
        "sets it today at 12:00 at the earliest, if it stays that way."
    )


@pytest.mark.parametrize(
    ("option", "system", "german"),
    [
        ("auto", "de", True),
        ("auto", "de-CH", True),
        ("auto", "en", False),
        ("auto", "fr", False),
        ("de", "en", True),
        ("en", "de", False),
        (None, "de", True),
    ],
)
def test_language_choice(option: str | None, system: str, german: bool) -> None:
    """The option wins, otherwise the language of Home Assistant counts."""
    options = {} if option is None else {"language": option}
    assert select_texts(options, system).german is german


async def test_push_in_english(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Push messages follow the option, with English variable names."""
    calls: list[ServiceCall] = []
    hass.services.async_register("notify", "test", calls.append)
    data = {"title": "{{ title }}", "message": "{{ message }}"}
    add_extras(
        hass,
        entry,
        "en",
        notify_actions=[{"action": "notify.test", "data": data}],
    )
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    assert_english(value(hass, entry, "summary"))
    await press(hass, entry)
    assert calls[0].data == {
        "title": "Nibe: compressor start value changed",
        "message": "-300 → -220 DM (outdoor temperature 6 h average 0.0 °C)",
    }
    alerts = entry.runtime_data._alert_conditions(datetime.now(UTC))
    for _active, title, text in alerts.values():
        assert_english(title)
        assert_english(text)


@pytest.mark.parametrize(
    ("language", "title"),
    [("de", "NIBE Startwert-Automatik"), ("en", "NIBE Start Value Automation")],
)
async def test_title_of_new_entry(
    hass: HomeAssistant, language: str, title: str
) -> None:
    """The device gets a name in the language of Home Assistant."""
    HeatPump(hass)
    hass.config.language = language
    flow = hass.config_entries.flow
    result = await flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    required = {key: ENTITIES[key] for key in REQUIRED_ENTITIES}
    result = await flow.async_configure(result["flow_id"], required)
    result = await flow.async_configure(result["flow_id"], {})
    stages = {"stage_warm": -300, "stage_mild": -220, "stage_cold": -150}
    limits = {"t_high": 5, "t_low": 2, "hysteresis": 0.75, "initial_writes": 0}
    result = await flow.async_configure(result["flow_id"], {**stages, **limits})
    assert result["title"] == title


def test_no_german_without_english() -> None:
    """Each German text in the code stands next to its English version."""
    for path in COMPONENT.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        paired: set[ast.AST] = set()
        docstrings: set[ast.AST] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Expr):
                docstrings.add(node.value)
            items = node.args if isinstance(node, ast.Call) else None
            if isinstance(node, ast.Tuple):
                items = node.elts
            if items and len(items) == 2:
                paired.update(ast.walk(items[0]))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and UMLAUT.search(node.value)
                and node not in paired
                and node not in docstrings
                and "||" not in node.value
            ):
                pytest.fail(f"{path.name}:{node.lineno}: {node.value}")


def test_translation_files_match() -> None:
    """Both translation files have the same keys and no empty text."""

    def flat(node: dict[str, Any], path: str = "") -> Iterator[str]:
        for key, item in node.items():
            if isinstance(item, dict):
                yield from flat(item, f"{path}{key}.")
            else:
                assert item.strip(), f"{path}{key}"
                yield f"{path}{key}"

    folder = Path(__file__).parent.parent / "custom_components/nibe_gm/translations"
    german, english = (
        set(flat(json.loads((folder / f"{name}.json").read_text(encoding="utf-8"))))
        for name in ("de", "en")
    )
    assert german == english


@pytest.mark.parametrize("language", ["de", "en"])
def test_every_form_field_is_explained(language: str) -> None:
    """Each field of a form has a sentence that says what it is for."""
    path = COMPONENT / "translations" / f"{language}.json"
    content = json.loads(path.read_text(encoding="utf-8"))
    for flow in ("config", "options"):
        for step, texts in content[flow]["step"].items():
            fields = texts.get("data", {})
            assert list(texts.get("data_description", {})) == list(fields), (
                flow,
                step,
            )
