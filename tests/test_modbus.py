"""A heat pump behind "nibe_heatpump", without myUplink."""

from __future__ import annotations

import ast
import asyncio
from datetime import timedelta
import json
from pathlib import Path
import re
from typing import Any

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.nibe_gm import ratings
from custom_components.nibe_gm.config_flow import (
    async_detect_entities,
    async_suggest_extras,
)
from custom_components.nibe_gm.const import DOMAIN, MODBUS_REGISTERS, PARAMETER_IDS
from custom_components.nibe_gm.coordinator_data import (
    app_name,
    plausible_reading,
    start_value_error,
)
from custom_components.nibe_gm.dashboard_config import async_build_dashboard
from custom_components.nibe_gm.texts import select_texts

from .conftest import ENTITIES, START, HeatPump
from .test_config_flow import REQUIRED, STAGES, suggested
from .test_control import setup, switch, value

WORDS = {"priority": "OFF", "compressor_status": "STOPPED", "defrost": "NO"}
DEGREE_MINUTES = "number.wp_degree_minutes"
LOCAL = {key: item for key, item in REQUIRED.items() if key != "connectivity"}


def add(
    hass: HomeAssistant, entity_id: str, platform: str, address: str, **more: Any
) -> None:
    """Register an entity under this ID, also if it already has a state."""
    state = hass.states.get(entity_id)
    hass.states.async_remove(entity_id)
    domain, object_id = entity_id.split(".")
    er.async_get(hass).async_get_or_create(
        domain, platform, f"x-{address}", suggested_object_id=object_id, **more
    )
    if state is not None:
        hass.states.async_set(entity_id, state.state, state.attributes)


def register(hass: HomeAssistant, series: int = 0) -> str:
    """Create the registers of the F series (0) or the S series (1)."""
    entry = MockConfigEntry(domain="nibe_heatpump")
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("nibe_heatpump", "x")}
    )
    for key, registers in MODBUS_REGISTERS.items():
        address, name = registers[0] if series == 0 else registers[-1]
        add(
            hass,
            # The library allows writing them, so they are a number there.
            DEGREE_MINUTES if key == "degree_minutes" else ENTITIES[key],
            "nibe_heatpump",
            address,
            original_name=name,
            config_entry=entry,
            device_id=device.id,
        )
    return device.id


def local(hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry) -> None:
    """Turn the simulated heat pump into a local one."""
    register(hass)
    for key, word in WORDS.items():
        pump.set(key, word)
    data = {key: item for key, item in entry.data.items() if key != "connectivity"}
    hass.config_entries.async_update_entry(entry, data=data)


@pytest.mark.parametrize("series", [0, 1])
async def test_registers_are_found(hass: HomeAssistant, series: int) -> None:
    """Address and name have to fit. 40012 has two meanings."""
    register(hass, series)
    found, disabled = async_detect_entities(hass)
    expected = {key: ENTITIES[key] for key in MODBUS_REGISTERS}
    assert found == expected | {"degree_minutes": DEGREE_MINUTES}
    assert disabled == []


async def test_same_address_with_another_name(hass: HomeAssistant) -> None:
    """On the S series, 40067 is a setting for hot water."""
    er.async_get(hass).async_get_or_create(
        "sensor",
        "nibe_heatpump",
        "x-40067",
        original_name="Periodic hot water interval",
    )
    assert async_detect_entities(hass) == ({}, [])


async def test_myuplink_goes_first(hass: HomeAssistant) -> None:
    """Nothing changes for users of myUplink."""
    register(hass)
    er.async_get(hass).async_get_or_create(
        "number",
        "myuplink",
        f"m-{PARAMETER_IDS['start_value']}",
        suggested_object_id="cloud",
    )
    assert async_detect_entities(hass)[0] == {"start_value": "number.cloud"}


async def test_setup_without_a_sensor_for_the_connection(
    hass: HomeAssistant, pump: HeatPump
) -> None:
    """Words are fine, and the connection is not needed."""
    register(hass)
    for key, word in WORDS.items():
        pump.set(key, word)
    flow = hass.config_entries.flow
    result = await flow.async_init("nibe_gm", context={"source": SOURCE_USER})
    assert suggested(result) == LOCAL
    result = await flow.async_configure(result["flow_id"], LOCAL)
    assert result["step_id"] == "statistics"
    result = await flow.async_configure(result["flow_id"], {})
    result = await flow.async_configure(
        result["flow_id"], {**STAGES, "initial_writes": 0}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert result["result"].state is ConfigEntryState.LOADED


@pytest.mark.parametrize("platform", ["myuplink", "template", None])
async def test_other_sources_still_need_the_connection(
    hass: HomeAssistant, pump: HeatPump, platform: str | None
) -> None:
    """They can show the last values while the heat pump is offline."""
    if platform is not None:
        add(hass, START, platform, PARAMETER_IDS["start_value"])
    flow = hass.config_entries.flow
    result = await flow.async_init("nibe_gm", context={"source": SOURCE_USER})
    result = await flow.async_configure(result["flow_id"], LOCAL)
    assert result["errors"] == {"connectivity": "connectivity_needed"}


def test_unknown_words_are_no_reading(hass: HomeAssistant) -> None:
    """Then nothing is written."""
    hass.states.async_set("sensor.x", "SOMETHING")
    assert plausible_reading("priority", hass.states.get("sensor.x")) is None
    hass.states.async_set("sensor.x", "HOT WATER")
    assert plausible_reading("priority", hass.states.get("sensor.x")) == 20
    # Only for the sources that use words.
    assert plausible_reading("outdoor_raw", hass.states.get("sensor.x")) is None


@pytest.mark.parametrize(
    ("address", "error"),
    [
        ("47206", None),
        ("40098", None),
        # Start of the additional heat. Its range is below zero as well.
        ("40160", "not_the_start_value"),
        ("48072", "not_the_start_value"),
    ],
)
def test_only_the_start_value_can_be_written(
    hass: HomeAssistant, address: str, error: str | None
) -> None:
    """The number of the register decides, not only the range."""
    entity = er.async_get(hass).async_get_or_create(
        "number", "nibe_heatpump", f"x-{address}"
    )
    hass.states.async_set(entity.entity_id, "-400", {"min": -2000, "max": -30})
    assert start_value_error(hass, entity.entity_id) == error


async def test_heat_meter_is_no_electricity_meter(hass: HomeAssistant) -> None:
    """The meters of the heat pump count heat."""
    device = register(hass)
    er.async_get(hass).async_get_or_create(
        "sensor",
        "nibe_heatpump",
        "x-42403",
        original_device_class="energy",
        device_id=device,
    )
    assert "energy" not in async_suggest_extras(hass, device)


async def test_write_and_offline(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
) -> None:
    """While the entities are unavailable, the heat pump counts as offline."""
    local(hass, pump, entry)
    coordinator = await setup(hass, entry)
    assert value(hass, entry, "target") == "-220"
    pump.set("start_value", "unavailable")
    coordinator._async_tick(dt_util.utcnow())
    assert coordinator.data.status == "disabled"
    assert coordinator._connection()[0] is False
    pump.set("start_value", "unknown")
    assert coordinator._connection() == (None, None)


@pytest.mark.parametrize("accepted", [True, False])
async def test_only_a_later_report_confirms(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    accepted: bool,
) -> None:
    """The entity shows the new value at once, also if the heat pump refused it."""
    local(hass, pump, entry)
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    for count in (1, 2):
        assert coordinator.async_start_check()
        for _ in range(200):
            await asyncio.sleep(0)
        assert len(pump.writes) == count
        # The entity already shows -220, but nothing is confirmed.
        assert coordinator.data.status == "waiting"
        if accepted:
            pump.poll()
            await coordinator._check_task
            assert value(hass, entry, "last_result") == "changed"
            assert coordinator.errors == 0
            return
        pump.set("start_value", -300.0)
        freezer.tick(timedelta(minutes=5, seconds=1))
        await coordinator._check_task
        assert coordinator.errors == count
        freezer.tick(timedelta(hours=12, minutes=1))
        pump.set("outdoor_raw", "0.1")
        pump.set("outdoor_raw", "0.0")
        pump.poll()
        # Let the polls of these hours run now, not during the next command.
        for _ in range(200):
            await asyncio.sleep(0)
    # The heat pump refused twice, so the automation is off.
    assert not coordinator.enabled


async def test_wrong_register_does_not_start(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """A setup with another register says what to do and writes nothing."""
    add(hass, START, "nibe_heatpump", "40160")
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert entry.error_reason_translation_key == "not_the_start_value"


@pytest.mark.parametrize("language", ["de", "en"])
def test_a_local_connection_never_mentions_myuplink(language: str) -> None:
    """Whoever uses Modbus does not have the app of myUplink."""
    local = select_texts({"language": language}, "en", local=True)
    cloud = select_texts({"language": language}, "en")
    mentioned = 0
    for level, pair in ratings._STATUS_TEXTS.values():
        assert level
        text = local(*pair)
        assert "uplink" not in text.lower()
        assert "<<" not in text + cloud(*pair)
        mentioned += "myUplink" in cloud(*pair)
    assert mentioned == 3
    args = (12, (-300, -220, -150), (5.0, 2.5))
    assert "uplink" not in ratings.long_outage(*args, local).lower()
    text = ratings.long_outage(*args, cloud)
    assert "myUplink" in text
    assert ("unter 2,5 °C" if language == "de" else "below 2.5 °C") in text


def test_every_mention_of_myuplink_has_a_local_version() -> None:
    """Only the text about a refusal by myUplink itself may name it alone."""
    marked = re.compile(r"<<[^>]*>>")
    found = 0
    for file in Path(ratings.__file__).parent.glob("*.py"):
        for call in ast.walk(ast.parse(file.read_text())):
            if not isinstance(call, ast.Call) or len(call.args) != 2:
                continue
            for argument in map(ast.unparse, call.args):
                found += "myUplink" in argument
                left = marked.sub("", argument)
                assert "myUplink" not in left or re.search("abgelehnt|refused", left), (
                    left
                )
    assert found >= 20


async def test_forms_name_the_integration_in_use(
    hass: HomeAssistant, pump: HeatPump
) -> None:
    """The first form names the integration that is there."""
    assert app_name(hass, None) == "myUplink"
    add(hass, START, "nibe_heatpump", "47206", original_name="DM start heating")
    assert app_name(hass, None) == "Nibe Heat Pump"
    assert app_name(hass, START) == "Nibe Heat Pump"
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    assert result["description_placeholders"]["app"] == "Nibe Heat Pump"
    add(hass, "sensor.cloud", "myuplink", "40004")
    assert app_name(hass, None) == "myUplink"
    assert app_name(hass, START) == "Nibe Heat Pump"


@pytest.mark.parametrize("language", ["de", "en"])
async def test_the_local_dashboard_never_mentions_myuplink(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry, language: str
) -> None:
    """Neither the name nor its app, and no marker is left over."""
    local(hass, pump, entry)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "language": language}
    )
    await setup(hass, entry)
    shown = json.dumps(async_build_dashboard(hass, entry), ensure_ascii=False)
    assert "uplink" not in shown.lower()
    assert " App " not in shown
    assert " app " not in shown
    assert "<<" not in shown
    assert "(1 = " not in shown
