"""Electricity, room temperature, additional heat and performance factor."""

from __future__ import annotations

from datetime import timedelta
import json

from freezegun.api import FrozenDateTimeFactory
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.template import Template

from custom_components.nibe_gm.config_flow import async_suggest_extras
from custom_components.nibe_gm.dashboard_config import async_build_dashboard
from custom_components.nibe_gm.zones import ZoneEvaluation, replay

from .conftest import HeatPump
from .test_control import setup, value
from .test_zones import T0, winter

METER = "sensor.wp_energy"
POWER = "sensor.wp_power"
ROOM = "sensor.wohnzimmer"
ADD_HEAT = "sensor.wp_add_heat"
HEAT = "sensor.wp_heat"


def with_extras(events: list, kind: str) -> list:
    """Add 1 kW electricity, 3 kW heat, 21 °C and 2 h of add heat per day."""
    start = events[0][0]
    end = start + timedelta(days=2)
    result = [*events, (start, "room", 21.0), (start, "degree_minutes", -120)]
    result += [(start, "heat_output", 3.0), (start, "add_heat", 0.0)]
    minute = start
    while minute <= end:
        hours = (minute - start).total_seconds() / 3600
        if kind == "energy":
            result.append((minute, "energy", 1000 + hours))
        if minute.minute == 0 and minute.hour % 12 == 6:
            off = minute + timedelta(hours=1)
            result += [(minute, "add_heat", 3.0), (off, "add_heat", 0.0)]
        minute += timedelta(minutes=10)
    if kind == "power":
        result.append((start, "energy", 1.0))
    result.append((start + timedelta(hours=30), "degree_minutes", -410))
    return result


def test_extras_with_meter_and_power() -> None:
    """A kWh meter and a kW power give the same figures."""
    for kind in ("energy", "power"):
        events = with_extras(winter(T0, 2, -300, 4.0, 6), kind)
        result = replay(events, T0, T0 + timedelta(days=2), kind)
        row = result.by_start_value()[0]
        assert 23.5 <= row["kwh_per_day"] <= 24.5, kind
        assert row["cop"] == 3.0
        assert row["room"] == 21.0
        assert row["add_heat_min_per_day"] == 120
        assert row["add_heat_kwh_per_day"] == 6.0
        assert row["gm_min"] == -410


def test_meter_reset_is_ignored() -> None:
    """A meter that jumps back does not create negative energy."""
    events = winter(T0, 2, -300, 4.0, 6)
    events += [(T0, "energy", 500.0), (T0 + timedelta(hours=12), "energy", 0.0)]
    events += [(T0 + timedelta(hours=36), "energy", 10.0)]
    row = replay(events, T0, T0 + timedelta(days=2), "energy").by_start_value()[0]
    assert row["kwh_per_day"] == 5.0


def test_storage_of_version_1_2() -> None:
    """Data stored by version 1.2 still loads."""
    old = {"buckets": [[-300, 3, 86400.0, 345600.0, 3600.0, 4]]}
    loaded = ZoneEvaluation.from_dict(old)
    assert loaded.by_start_value()[0]["starts_per_day"] == 4.0
    again = ZoneEvaluation.from_dict(json.loads(json.dumps(loaded.as_dict())))
    assert again.buckets == loaded.buckets


async def test_live_extras_and_dashboard(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Day values, columns and the re-evaluation when sources change."""
    hass.states.async_set(METER, "100.0", {"unit_of_measurement": "Wh"})
    hass.states.async_set(ROOM, "21.5", {"unit_of_measurement": "°C"})
    hass.states.async_set(ADD_HEAT, "0", {"unit_of_measurement": "W"})
    hass.states.async_set(HEAT, "3", {"unit_of_measurement": "kW"})
    await setup(hass, entry)
    zones = entry.runtime_data._zones
    assert zones.sources == "degree_minutes=sensor.wp_degree_minutes"

    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            "energy": METER,
            "room": ROOM,
            "add_heat": ADD_HEAT,
            "heat_output": HEAT,
        },
    )
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data
    assert coordinator.energy_kind == "energy"
    assert "energy=sensor.wp_energy" in coordinator._zones.sources

    for minute in range(1, 121):
        freezer.tick(60)
        hass.states.async_set(
            METER, str(100 + 1000 * minute / 60), {"unit_of_measurement": "Wh"}
        )
        if minute == 60:
            hass.states.async_set(ADD_HEAT, "3000", {"unit_of_measurement": "W"})
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert value(hass, entry, "energy_today") == "2.0"
    assert value(hass, entry, "add_heat_today") == "1.0"
    assert value(hass, entry, "add_heat_energy_today") == "3.0"
    assert value(hass, entry, "cop_today") == "3.0"

    content = "\n".join(
        card["content"]
        for section in async_build_dashboard(hass, entry)["views"][1]["sections"]
        for card in section["cards"]
        if card["type"] == "markdown" and "by_start_value" in card["content"]
    )
    for header in ("kWh/Tag", "AZ", "Raum °C", "Heizstab min/Tag", "tiefste GM"):
        assert header in content
    Template(content, hass).async_render(parse_result=False)


async def test_suggestions(hass: HomeAssistant) -> None:
    """A kWh meter on the heat pump device beats the myUplink power."""
    registry = er.async_get(hass)
    config = MockConfigEntry(domain="myuplink")
    config.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=config.entry_id, identifiers={("x", "1")}
    )

    def add(platform: str, unique_id: str, device_class: str | None = None) -> str:
        return registry.async_get_or_create(
            "sensor",
            platform,
            unique_id,
            device_id=device.id,
            original_device_class=device_class,
        ).entity_id

    power = add("myuplink", "emmy-1-32486", "power")
    room = add("myuplink", "emmy-1-40033", "temperature")
    add_heat = add("myuplink", "emmy-1-43084", "power")
    heat = add("myuplink", "emmy-1-50312", "power")
    assert async_suggest_extras(hass, device.id) == {
        "energy": power,
        "room": room,
        "add_heat": add_heat,
        "heat_output": heat,
    }
    meter = add("integration", "abc", "energy")
    assert async_suggest_extras(hass, device.id)["energy"] == meter
    assert async_suggest_extras(hass, None) == {}
