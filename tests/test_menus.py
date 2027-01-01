"""Tests for the menus of the two NIBE series."""

from __future__ import annotations

import json
import re
from typing import Any

import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er

from custom_components.nibe_gm.const import SERIES_CHOICES
from custom_components.nibe_gm.coordinator_data import sensor_code
from custom_components.nibe_gm.dashboard_config import async_build_dashboard
from custom_components.nibe_gm.menus import (
    MENUS,
    OPTIONS,
    Series,
    options_table,
    series_of_model,
)
from custom_components.nibe_gm.texts import ENGLISH, GERMAN, Texts

from .conftest import START, HeatPump
from .test_cooling import change_options, with_options
from .test_languages import assert_english

CLASSIC, S = Series.CLASSIC, Series.S


@pytest.mark.parametrize(
    ("model", "series"),
    [
        ("VVM 320 E", CLASSIC),
        ("VVM 500", CLASSIC),
        ("VVM225_VVM320_VVM325", CLASSIC),
        ("SMO 20", CLASSIC),
        ("F1255-12 R", CLASSIC),
        ("F750", CLASSIC),
        ("VVM S320", S),
        ("vvm s325", S),
        ("SMO S40", S),
        ("SMO_S40", S),
        ("S1155_S1255", S),
        ("S735C", S),
        # An outdoor unit of the S type at an older indoor unit
        ("VVM 320 + S2125", CLASSIC),
        ("Something else 320", None),
        ("", None),
        (None, None),
    ],
)
def test_series_of_a_model(model: str | None, series: Series | None) -> None:
    """The name of the model says which menus it has, or nothing is assumed."""
    assert series_of_model(model) is series


def test_menu_for_one_or_both_series() -> None:
    """With a known series, there is only one number."""
    assert GERMAN.menu("degree_minutes") == "Menü 4.9.3, S-Serie: Menü 7.1.10.3"
    assert ENGLISH.menu("degree_minutes") == "menu 4.9.3, S series: menu 7.1.10.3"
    # The same number in both series is not named twice.
    assert GERMAN.menu("hot_water_comfort") == "Menü 2.2"
    classic, s = (Texts(german=True, series=item) for item in (CLASSIC, S))
    assert classic.menu("degree_minutes") == "Menü 4.9.3"
    assert s.menu("degree_minutes") == "Menü 7.1.10.3"
    for key, menu in MENUS.items():
        assert classic.menu(key).endswith(f"Menü {menu.classic}")
        assert s.menu(key).endswith(f"Menü {menu.s}")


def test_a_number_that_does_not_fit_every_model_names_its_model() -> None:
    """5.11.1.2 is another pump on the VVM 500, the SMO S40 has no 7.1.2.2."""
    for series in (None, CLASSIC):
        text = Texts(german=True, series=series).menu("pump_speed")
        assert text.startswith("VVM 320: Menü 5.11.1.2")
    text = Texts(german=True, series=S).menu("pump_speed")
    assert text == "VVM S320/S1155: Menü 7.1.2.2"
    text = Texts(german=True, series=S).menu("cooling_release")
    assert text == "F2040: Menü 7.3.2.1"


@pytest.mark.parametrize("series", list(Series))
def test_table_of_the_options(series: Series) -> None:
    """Every row has a menu, a name and values, and one value is written."""
    for texts in (GERMAN, ENGLISH):
        table = options_table(series, texts, cooling=True)
        _head, _line, *rows = table.split("\n")
        assert len(rows) == len(OPTIONS[series])
        for row in rows:
            assert re.fullmatch(r"\| \d+(\.\d+)+ \| [^|]+ \| [^|]+ \|", row), row
        assert sum("**" in row for row in rows) == 1
        assert "**" in rows[0]
        assert "-1000" in rows[0]
        without = options_table(series, texts, cooling=False).split("\n")
        assert 0 < len(without) - 2 < len(rows)
    assert_english(options_table(series, ENGLISH, cooling=True))


def test_choices_match_the_series() -> None:
    """The form offers "automatic" and every series."""
    assert ("auto", *Series) == SERIES_CHOICES


def register_start(
    hass: HomeAssistant,
    platform: str,
    number: str,
    model: str | None,
    manufacturer: str | None = None,
) -> None:
    """Create the start value on a device with this model."""
    source = MockConfigEntry(domain=platform)
    source.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=source.entry_id,
        identifiers={(platform, "x")},
        manufacturer=manufacturer,
        model=model,
    )
    state = hass.states.get(START)
    assert state is not None
    hass.states.async_remove(START)
    er.async_get(hass).async_get_or_create(
        "number",
        platform,
        f"x-{number}",
        suggested_object_id=START.split(".")[1],
        config_entry=source,
        device_id=device.id,
    )
    hass.states.async_set(START, state.state, state.attributes)


def menus(hass: HomeAssistant, entry: MockConfigEntry) -> dict[str, Any]:
    """Return the section with the menus on the page Settings."""
    (section,) = [
        section
        for section in async_build_dashboard(hass, entry)["views"][3]["sections"]
        if section["cards"][0]["heading"]
        in ("Menüs an deiner Wärmepumpe", "Menus of your heat pump")
    ]
    return section


@pytest.mark.parametrize(
    ("platform", "number", "model", "series"),
    [
        ("myuplink", "47206", "VVM 320 E", CLASSIC),
        ("myuplink", "47206", "VVM S320", S),
        ("myuplink", "47206", None, None),
        # With Modbus the register says it, whatever the model is called.
        ("nibe_heatpump", "47206", "Unknown", CLASSIC),
        ("nibe_heatpump", "40098", "Unknown", S),
        # A helper of the user says nothing about the heat pump.
        ("template", "1", "VVM 320", None),
    ],
)
async def test_series_is_detected(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    platform: str,
    number: str,
    model: str | None,
    series: Series | None,
) -> None:
    """The dashboard shows the menus of the heat pump, or both without a clue."""
    register_start(hass, platform, number, model)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.series is series
    text = json.dumps(menus(hass, entry), ensure_ascii=False)
    assert ("| 4.9.3 |" in text) is (series is not S)
    assert ("| 7.1.10.3 |" in text) is (series is not CLASSIC)
    assert ("nicht erkennen" in text) is (series is None)
    assert pump.writes == []


@pytest.mark.parametrize(
    ("manufacturer", "model", "series"),
    [
        # How myUplink names a VVM 320 E
        ("VVM", "320 E", CLASSIC),
        ("VVM", "S320", S),
        ("SMO", "40", CLASSIC),
        ("NIBE", "VVM S320", S),
        ("NIBE", "320 E", None),
        (None, "320 E", None),
        ("VVM", None, None),
    ],
)
async def test_name_split_into_manufacturer_and_model(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    manufacturer: str | None,
    model: str | None,
    series: Series | None,
) -> None:
    """The series is also found if the name of the heat pump is split in two."""
    register_start(hass, "myuplink", "47206", model, manufacturer)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.series is series


@pytest.mark.parametrize("language", ["de", "en"])
async def test_the_choice_wins(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry, language: str
) -> None:
    """The user can choose the series, and then no other menu is named anywhere."""
    register_start(hass, "myuplink", "47206", "VVM 320 E")
    with_options(hass, entry, series="s", language=language)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.series is S
    text = json.dumps(async_build_dashboard(hass, entry), ensure_ascii=False)
    word = "Menü" if language == "de" else "menu"
    assert f"{word} 7.1.10.3" in text
    assert "4.9.3" not in text
    if language == "en":
        assert_english(" ".join(str(card) for card in menus(hass, entry)["cards"]))

    # A saved value that does not exist counts as "automatic".
    await change_options(hass, entry, series="other")
    assert entry.runtime_data.series is CLASSIC


@pytest.mark.parametrize(
    ("platform", "name", "code"),
    [
        ("myuplink", "Room temperature (BT50)", "BT50"),
        ("myuplink", "Exhaust air (AZ30-BT20)", "BT20"),
        ("nibe_heatpump", "BT50 Room Temp S1", "BT50"),
        ("myuplink", "Room temperature", None),
        ("myuplink", None, None),
        # A thermometer of the user is no sensor of the heat pump.
        ("zha", "BT50", None),
    ],
)
async def test_sensor_code(
    hass: HomeAssistant, platform: str, name: str | None, code: str | None
) -> None:
    """The number of a NIBE sensor comes from the name of its entity."""
    item = er.async_get(hass).async_get_or_create(
        "sensor", platform, "x", original_name=name
    )
    assert sensor_code(hass, item.entity_id) == code
    assert sensor_code(hass, "sensor.without_entry") is None
    assert sensor_code(hass, None) is None
