"""The bundled dashboard."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from unittest.mock import patch

import pytest
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.typing import WebSocketGenerator

from homeassistant.components.frontend import DATA_PANELS
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.nibe_gm.const import DASHBOARD_URL_PATH, DOMAIN
from custom_components.nibe_gm.diagnostics import async_get_config_entry_diagnostics

from .conftest import ENTITIES, HeatPump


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
    assert [len(view["sections"]) for view in config["views"]] == [3, 9, 3, 4]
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
    required = list(ENTITIES)[:10]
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
