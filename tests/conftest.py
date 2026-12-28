"""Shared fixtures: a simulated heat pump."""

from __future__ import annotations

from collections.abc import Generator
from datetime import datetime, timedelta
from typing import Any

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.nibe_gm.const import DEFAULT_OPTIONS, DOMAIN

START = "number.wp_start_compressor"
ENTITIES = {
    "start_value": START,
    "heating_stop": "number.wp_stop_heating",
    "outdoor_raw": "sensor.wp_outdoor",
    "nibe_avg": "sensor.wp_outdoor_avg",
    "connectivity": "binary_sensor.wp_connectivity",
    "priority": "sensor.wp_priority",
    "compressor_status": "sensor.wp_status",
    "defrost": "sensor.wp_defrost",
    "supply_actual": "sensor.wp_supply",
    "supply_calc": "sensor.wp_supply_calc",
    "degree_minutes": "sensor.wp_degree_minutes",
    "frequency": "sensor.wp_frequency",
    "frequency_requested": "sensor.wp_frequency_requested",
    "number_of_starts": "sensor.wp_starts",
    "flow": "sensor.wp_flow",
    "pump_speed": "sensor.wp_pump",
    "return_line": "sensor.wp_return",
}
STATES = {
    "start_value": "-300.0",
    "heating_stop": "11.0",
    "outdoor_raw": "0.0",
    "nibe_avg": "0.5",
    "connectivity": "on",
    "priority": "10.0",
    "compressor_status": "20.0",
    "defrost": "0.0",
    "supply_actual": "30.0",
    "supply_calc": "31.0",
    "degree_minutes": "-50",
    "frequency": "0",
    "frequency_requested": "0",
    "number_of_starts": "21945.0",
    "flow": "5.7",
    "pump_speed": "20",
    "return_line": "23",
}


# myUplink gives these a state class, but not the water flow and the pump speed.
MEASURED = {
    "outdoor_raw",
    "nibe_avg",
    "supply_actual",
    "supply_calc",
    "return_line",
    "frequency",
    "frequency_requested",
}


class HeatPump:
    """Simulated heat pump behind the myUplink integration."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.writes: list[float] = []
        self.confirms = True
        self.error: Exception | None = None
        for key, value in STATES.items():
            self.set(key, value)
        hass.services.async_register("number", "set_value", self._set_value)
        # myUplink polls every minute and reports unchanged values as well.
        stop = async_track_time_interval(hass, self.poll, timedelta(minutes=1))
        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, lambda _: stop())

    @callback
    def poll(self, _now: datetime | None = None) -> None:
        """Report all values again, as a poll of myUplink does."""
        for entity_id in ENTITIES.values():
            if (state := self.hass.states.get(entity_id)) is not None:
                self.hass.states.async_set(entity_id, state.state, state.attributes)

    def set(self, key: str, value: Any) -> None:
        """Report a reading."""
        attributes: dict[str, Any] = {}
        if key == "start_value":
            attributes = {"min": -1000.0, "max": -30.0}
        elif key in MEASURED:
            attributes = {"state_class": "measurement"}
        self.hass.states.async_set(ENTITIES[key], str(value), attributes)

    async def _set_value(self, call: ServiceCall) -> None:
        """Accept a write command."""
        assert call.data["entity_id"] in (START, [START])
        self.writes.append(call.data["value"])
        if self.error:
            raise self.error
        if self.confirms:
            self.set("start_value", float(call.data["value"]))


@pytest.fixture(autouse=True)
def _custom_integrations(request: pytest.FixtureRequest) -> None:
    """Load custom integrations in tests."""
    # The recorder has to be ready before Home Assistant starts.
    if "recorder_mock" in request.fixturenames:
        request.getfixturevalue("recorder_mock")
    request.getfixturevalue("enable_custom_integrations")


@pytest.fixture(autouse=True)
def _no_cooldown(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Recalculate right after every reading, so that no test has to wait.

    Tests of the cooldown itself have the marker "cooldown".
    """
    if "cooldown" in request.keywords:
        return
    monkeypatch.setattr(
        Debouncer, "async_schedule_call", lambda self: self.function and self.function()
    )


@pytest.fixture(autouse=True)
def _all_entities(request: pytest.FixtureRequest) -> None:
    """Turn on every entity, also the rarely used ones.

    Tests of the choice for new setups have the marker "own_choice".
    """
    if "own_choice" not in request.keywords:
        request.getfixturevalue("entity_registry_enabled_by_default")


@pytest.fixture(autouse=True)
def _german(request: pytest.FixtureRequest) -> None:
    """Run in German unless a test chooses another language."""
    if "hass" in request.fixturenames:
        request.getfixturevalue("hass").config.language = "de"


@pytest.fixture
async def now(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> datetime:
    """Fix the time to a Wednesday, 10:30 in Berlin."""
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to("2026-12-16T09:30:00+00:00")
    return dt_util.utcnow()


@pytest.fixture
async def pump(hass: HomeAssistant, now: datetime) -> HeatPump:
    """Return the simulated heat pump."""
    # Load "number" first, otherwise it would replace the simulated action later.
    assert await async_setup_component(hass, "number", {})
    return HeatPump(hass)


@pytest.fixture
def entry(hass: HomeAssistant) -> Generator[MockConfigEntry]:
    """Return a config entry that is not set up yet."""
    item = MockConfigEntry(
        domain=DOMAIN,
        title="NIBE Startwert-Automatik",
        data={**ENTITIES, "initial_writes": 18},
        # The scenarios assume 0 °C in the middle zone, so the lower limit is -3.
        options={**DEFAULT_OPTIONS, "t_low": -3.0},
    )
    item.add_to_hass(hass)
    return item
