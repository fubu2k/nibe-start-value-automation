"""Detection of cooling, the cooling season and the view of the dashboard."""

from __future__ import annotations

import ast
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.core import CoreState, HomeAssistant
from homeassistant.helpers import (
    device_registry as dr,
    entity_registry as er,
    issue_registry as ir,
)

from custom_components.nibe_gm.const import (
    COOLING_ENTITIES,
    COOLING_PARAMETER_IDS,
    DEFAULT_OPTIONS,
    DOMAIN,
    EXTRA_ENTITIES,
    ISSUE_COOLING_SOURCE,
)
from custom_components.nibe_gm.cooling import (
    CoolingDetector,
    CoolingSeason,
    Readings,
    cooling_view,
    valid_view,
)
from custom_components.nibe_gm.coordinator import NibeGmCoordinator
from custom_components.nibe_gm.dashboard_config import async_build_dashboard
from custom_components.nibe_gm.diagnostics import async_get_config_entry_diagnostics

from .conftest import ENTITIES, START, HeatPump
from .test_control import entity_id, press, setup, switch
from .test_dashboard import assert_no_gaps, entities_in
from .test_safety import minutes

COMPONENT = Path(__file__).parent.parent / "custom_components" / "nibe_gm"
T0 = datetime(2027, 7, 1, 12, 0, tzinfo=UTC)
MINUTE = timedelta(minutes=1)
HOUR = timedelta(hours=1)

START_COOLING = "number.wp_start_cooling"
COOLING_SUPPLY = "sensor.wp_cooling_supply"
OWN = {
    "cooling_active": "binary_sensor",
    "cooling_season": "binary_sensor",
    "cooling_view": "binary_sensor",
    "view": "select",
}
# The guide values of the form, unchanged
TARGETS = {
    "cooling_flow_min": 9.0,
    "cooling_runtime_good": 60,
    "cooling_starts_max": 10,
    "cooling_hours_max": 4,
    "cooling_at_night": False,
}
# A warm day on which the heat pump cools
COOLING_DAY = {
    "outdoor_raw": "28.0",
    "nibe_avg": "25.0",
    "priority": "60.0",
    "compressor_status": "60.0",
    "frequency": "40",
    "supply_actual": "19.0",
    "return_line": "22.0",
}


def readings(**changes: Any) -> Readings:
    """Return readings of a cooling run that myUplink does not name as such."""
    values: dict[str, Any] = {
        "priority": 10.0,
        "frequency": 40.0,
        "has_frequency": True,
        "compressor_status": 60.0,
        "supply": 19.0,
        "return_line": 22.0,
        "defrost": 0.0,
        "outdoor_avg": 25.0,
        "heating_stop": 11.0,
    }
    return Readings(**{**values, **changes})


# --- Detection without Home Assistant ----------------------------------------


def test_priority_60_means_cooling() -> None:
    """The priority alone is enough, at once."""
    detector = CoolingDetector()
    idle = readings(priority=60.0, frequency=0.0, supply=22.0)
    assert detector.update(T0, idle) is True
    assert detector.update(T0, readings(priority=30.0, supply=22.0)) is False


def test_supply_below_return_needs_three_minutes() -> None:
    """Without the priority, a colder supply counts after 3 minutes."""
    detector = CoolingDetector()
    assert detector.update(T0, readings()) is False
    assert detector.update(T0 + 2 * MINUTE, readings()) is False
    assert detector.update(T0 + 3 * MINUTE, readings()) is True
    # A break starts the 3 minutes again.
    assert detector.update(T0 + 4 * MINUTE, readings(supply=21.6)) is False
    assert detector.update(T0 + 5 * MINUTE, readings(supply=21.5)) is False
    assert detector.update(T0 + 7 * MINUTE, readings()) is False
    assert detector.update(T0 + 8 * MINUTE, readings()) is True
    # A clock that jumps back does not count the time twice.
    assert detector.update(T0, readings()) is False


@pytest.mark.parametrize(
    "changes",
    [
        {"priority": 20.0},  # hot water
        {"defrost": 1.0},  # during a defrost the supply is colder as well
        {"outdoor_avg": 11.0},  # not above the heating stop
        {"frequency": 0.0},  # the compressor is off
        {"frequency": None},
        {"supply": 21.6},  # only 0.4 K colder
        {"supply": None},
        {"return_line": None},
        {"defrost": None},
        {"outdoor_avg": None},
        {"heating_stop": None},
    ],
)
def test_second_rule_has_guards(changes: dict[str, Any]) -> None:
    """Hot water, a defrost, the heating season and gaps never count as cooling."""
    detector = CoolingDetector()
    for minute in range(6):
        assert detector.update(T0 + minute * MINUTE, readings(**changes)) is False


def test_compressor_status_counts_without_a_frequency_sensor() -> None:
    """Only without a frequency sensor, the compressor status decides."""
    for status, expected in ((60.0, True), (40.0, False), (None, False)):
        detector = CoolingDetector()
        values = readings(frequency=None, has_frequency=False, compressor_status=status)
        detector.update(T0, values)
        assert detector.update(T0 + 3 * MINUTE, values) is expected
    # With a frequency sensor, a standing compressor wins over the status.
    detector = CoolingDetector()
    detector.update(T0, readings(frequency=0.0))
    assert detector.update(T0 + 3 * MINUTE, readings(frequency=0.0)) is False


def test_unknown_without_priority() -> None:
    """Without a priority the answer is "unknown", unless the second rule holds."""
    detector = CoolingDetector()
    assert detector.update(T0, readings(priority=None)) is None
    assert detector.update(T0 + 5 * MINUTE, readings(priority=None)) is None


def test_cooling_season() -> None:
    """On when it is warm or after cooling, off after 72 hours without."""
    season = CoolingSeason()
    assert season.update(T0, None, 23.0, cooling=False) is None
    assert season.update(T0, 22.9, 23.0, cooling=False) is False
    assert season.update(T0, 23.0, 23.0, cooling=False) is True
    # Cooler again, but there was never a cooling run: off.
    assert season.update(T0 + HOUR, 22.0, 23.0, cooling=False) is False

    assert season.update(T0 + 2 * HOUR, 22.0, 23.0, cooling=True) is True
    # Within 24 hours after cooling it stays on, also without readings.
    assert season.update(T0 + 26 * HOUR, 22.0, 23.0, cooling=False) is True
    assert season.update(T0 + 26 * HOUR, None, None, cooling=False) is True
    # Between 24 and 72 hours the state stays as it is.
    assert season.update(T0 + 73 * HOUR, 22.0, 23.0, cooling=False) is True
    assert season.update(T0 + 74 * HOUR, 22.0, 23.0, cooling=False) is False
    assert season.update(T0 + 75 * HOUR, None, 23.0, cooling=False) is False


def test_cooling_season_is_stored() -> None:
    """The season survives a restart, broken data gives an empty state."""
    season = CoolingSeason()
    season.update(T0, 22.0, 23.0, cooling=True)
    restored = CoolingSeason.from_dict(season.as_dict())
    assert restored == season
    assert restored.update(T0 + 30 * HOUR, 22.0, 23.0, cooling=False) is True

    assert CoolingSeason.from_dict(CoolingSeason().as_dict()) == CoolingSeason()
    for broken in (None, [], {"active": "yes", "last_cooling": "soon"}):
        assert CoolingSeason.from_dict(broken) == CoolingSeason()
    # A time without a time zone cannot be compared and is dropped.
    naive = {"active": True, "last_cooling": "2027-07-01T12:00:00"}
    assert CoolingSeason.from_dict(naive) == CoolingSeason(active=True)

    # A clock that was set wrong must not keep the season on for ages.
    future = CoolingSeason(active=True, last_cooling=T0 + timedelta(days=30))
    assert future.update(T0, 22.0, 23.0, cooling=False) is True
    assert future.last_cooling == T0


def test_view() -> None:
    """The cooling view is on for "cooling" or for "auto" in the season."""
    assert cooling_view("cooling", None)
    assert cooling_view("auto", True)
    assert not cooling_view("auto", False)
    assert not cooling_view("auto", None)
    assert not cooling_view("heating", True)
    assert valid_view("heating") == "heating"
    assert valid_view("summer") == "auto"
    assert valid_view(None) == "auto"


# --- In Home Assistant --------------------------------------------------------


def register(
    hass: HomeAssistant,
    *,
    disabled: bool = False,
    sources: dict[str, str] | None = None,
) -> None:
    """Put the heat pump of myUplink into the registries."""
    myuplink = MockConfigEntry(domain="myuplink")
    myuplink.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=myuplink.entry_id, identifiers={("myuplink", "pump")}
    )
    found = {"cooling_start": START_COOLING} if sources is None else sources
    registry = er.async_get(hass)
    for unique_id, entity in (
        ("pump-47206", START),
        *((f"pump-{COOLING_PARAMETER_IDS[key]}", item) for key, item in found.items()),
    ):
        domain, object_id = entity.split(".")
        # The registry gives an ID that already has a state to nobody.
        known = hass.states.get(entity)
        hass.states.async_remove(entity)
        registry.async_get_or_create(
            domain,
            "myuplink",
            unique_id,
            suggested_object_id=object_id,
            config_entry=myuplink,
            device_id=device.id,
            disabled_by=(
                er.RegistryEntryDisabler.USER if disabled and entity != START else None
            ),
        )
        if known is not None:
            hass.states.async_set(entity, known.state, known.attributes)
    if not disabled:
        hass.states.async_set(START_COOLING, "23.0")


def own(hass: HomeAssistant, entry: MockConfigEntry) -> dict[str, str]:
    """Return the entities for cooling that exist."""
    registry = er.async_get(hass)
    return {
        key: entity
        for key, domain in OWN.items()
        if (
            entity := registry.async_get_entity_id(
                domain, DOMAIN, f"{entry.entry_id}_{key}"
            )
        )
    }


def state(hass: HomeAssistant, entry: MockConfigEntry, key: str) -> str:
    """Return the state of an entity for cooling."""
    result = hass.states.get(entity_id(hass, entry, OWN[key], key))
    assert result is not None
    return result.state


def with_options(hass: HomeAssistant, entry: MockConfigEntry, **options: Any) -> None:
    """Change options before the setup."""
    hass.config_entries.async_update_entry(entry, options={**entry.options, **options})


async def change_options(
    hass: HomeAssistant, entry: MockConfigEntry, **options: Any
) -> None:
    """Change options of a running integration, as the settings form does."""
    with_options(hass, entry, **options)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()


@pytest.mark.parametrize("case", ["no_entity", "disabled", "off"])
async def test_nothing_new_without_cooling(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    hass_storage: dict[str, Any],
    case: str,
) -> None:
    """Without cooling there is no entity, no repair hint and no stored key."""
    if case != "no_entity":
        register(hass, disabled=case == "disabled")
    if case == "off":
        with_options(hass, entry, cooling="off", cooling_supply_calc=COOLING_SUPPLY)
    before = set(er.async_get(hass).entities)
    for key, value in COOLING_DAY.items():
        pump.set(key, value)
    coordinator = await setup(hass, entry)

    assert not coordinator.evaluates_cooling
    assert own(hass, entry) == {}
    created = {
        item.unique_id.removeprefix(f"{entry.entry_id}_")
        for entity, item in er.async_get(hass).entities.items()
        if entity not in before
    }
    assert not {key for key in created if "cooling" in key or key == "view"}
    assert not ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_COOLING_SOURCE)
    data = coordinator.data
    assert (data.cooling_active, data.cooling_season, data.cooling_view) == (
        None,
        None,
        None,
    )
    await hass.config_entries.async_unload(entry.entry_id)
    assert "cooling" not in hass_storage[DOMAIN]["data"]


async def test_automatic_follows_the_entity(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Cooling is evaluated as soon as "start cooling" is turned on in myUplink."""
    register(hass, disabled=True)
    coordinator = await setup(hass, entry)
    assert own(hass, entry) == {}
    assert coordinator.cooling_watched == {START_COOLING}

    er.async_get(hass).async_update_entity(START_COOLING, disabled_by=None)
    hass.states.async_set(START_COOLING, "23.0")
    await hass.async_block_till_done()
    assert set(own(hass, entry)) == set(OWN)
    assert state(hass, entry, "cooling_active") == "off"
    assert state(hass, entry, "cooling_season") == "off"
    assert state(hass, entry, "cooling_view") == "off"
    assert state(hass, entry, "view") == "auto"

    # Turned off again: the entities go, and nothing is left under "Repairs".
    er.async_get(hass).async_update_entity(
        START_COOLING, disabled_by=er.RegistryEntryDisabler.USER
    )
    await hass.async_block_till_done()
    assert own(hass, entry) == {}
    assert not ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_COOLING_SOURCE)


async def test_cooling_and_season_survive_a_restart(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    hass_storage: dict[str, Any],
) -> None:
    """Priority 60 means cooling. The season stays on after a restart."""
    register(hass)
    await setup(hass, entry)
    assert state(hass, entry, "cooling_season") == "off"

    for key, value in COOLING_DAY.items():
        pump.set(key, value)
    await hass.async_block_till_done()
    assert state(hass, entry, "cooling_active") == "on"
    assert state(hass, entry, "cooling_season") == "on"
    assert state(hass, entry, "cooling_view") == "on"

    # A cool evening: cooling ends, the season stays.
    pump.set("priority", "10.0")
    pump.set("frequency", "0")
    pump.set("nibe_avg", "18.0")
    await hass.async_block_till_done()
    assert state(hass, entry, "cooling_active") == "off"
    assert state(hass, entry, "cooling_season") == "on"

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert hass_storage[DOMAIN]["data"]["cooling"]["season"]["active"] is True
    freezer.tick(timedelta(hours=30))
    pump.poll()
    await setup(hass, entry)
    assert state(hass, entry, "cooling_season") == "on"

    # 72 hours after the last cooling run it is over.
    freezer.tick(timedelta(hours=43))
    pump.poll()
    await minutes(hass, freezer, 1)
    assert state(hass, entry, "cooling_season") == "off"
    assert state(hass, entry, "cooling_view") == "off"


async def test_cooling_without_priority_60(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A supply colder than the return counts after 3 minutes, not in a defrost."""
    register(hass)
    for key, value in {**COOLING_DAY, "priority": "10.0"}.items():
        pump.set(key, value)
    await setup(hass, entry)
    assert state(hass, entry, "cooling_active") == "off"
    await minutes(hass, freezer, 2)
    assert state(hass, entry, "cooling_active") == "off"
    await minutes(hass, freezer, 1)
    assert state(hass, entry, "cooling_active") == "on"

    pump.set("defrost", "1.0")
    await hass.async_block_till_done()
    assert state(hass, entry, "cooling_active") == "off"
    await minutes(hass, freezer, 5)
    assert state(hass, entry, "cooling_active") == "off"


async def test_view_is_kept(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The view decides about the cooling view and survives a restart."""
    register(hass)
    await setup(hass, entry)

    async def select(option: str) -> None:
        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": entity_id(hass, entry, "select", "view"), "option": option},
            blocking=True,
        )

    await select("cooling")
    assert state(hass, entry, "cooling_season") == "off"
    assert state(hass, entry, "cooling_view") == "on"

    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert state(hass, entry, "view") == "cooling"
    assert state(hass, entry, "cooling_view") == "on"

    pump.set("nibe_avg", "25.0")
    await hass.async_block_till_done()
    await select("heating")
    assert state(hass, entry, "cooling_season") == "on"
    assert state(hass, entry, "cooling_view") == "off"
    await select("auto")
    assert state(hass, entry, "cooling_view") == "on"


async def test_source_not_selected(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Without the source "start cooling" the season sensor does not exist."""
    register(hass)
    with_options(hass, entry, cooling="on", cooling_start=None)
    coordinator = await setup(hass, entry)
    assert coordinator.cooling_sources == {}
    assert set(own(hass, entry)) == set(OWN) - {"cooling_season"}
    assert state(hass, entry, "cooling_view") == "off"
    assert not ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_COOLING_SOURCE)

    # Selected later, the sensor appears. Cleared again, it goes.
    await change_options(hass, entry, cooling_start=START_COOLING)
    assert set(own(hass, entry)) == set(OWN)
    await change_options(hass, entry, cooling_start=None)
    assert set(own(hass, entry)) == set(OWN) - {"cooling_season"}


@pytest.mark.parametrize("mode", ["on", "auto"])
async def test_source_turned_off_is_named(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry, mode: str
) -> None:
    """A selected source that is turned off: unavailable, with a repair hint."""
    register(
        hass,
        disabled=True,
        sources={"cooling_start": START_COOLING, "cooling_supply_calc": COOLING_SUPPLY},
    )
    with_options(
        hass,
        entry,
        cooling=mode,
        cooling_start=START_COOLING,
        cooling_supply_calc=COOLING_SUPPLY,
    )
    await setup(hass, entry)
    assert state(hass, entry, "cooling_season") == "unavailable"
    assert state(hass, entry, "cooling_active") == "off"
    issue = ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_COOLING_SOURCE)
    assert issue is not None
    assert issue.translation_placeholders == {
        "app": "myUplink",
        "entities": f"- `{START_COOLING}`\n- `{COOLING_SUPPLY}`",
    }

    # Turned on in myUplink: the integration reloads and the hint is gone.
    registry = er.async_get(hass)
    registry.async_update_entity(COOLING_SUPPLY, disabled_by=None)
    registry.async_update_entity(START_COOLING, disabled_by=None)
    hass.states.async_set(START_COOLING, "23.0")
    hass.states.async_set(COOLING_SUPPLY, "20.0")
    await hass.async_block_till_done()
    assert state(hass, entry, "cooling_season") == "off"
    assert not ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_COOLING_SOURCE)


async def test_source_gone_is_named(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A selected source that no longer exists is treated the same way."""
    helper = "input_number.start_kuehlung"
    hass.states.async_set(helper, "23.0")
    with_options(hass, entry, cooling_start=helper)
    await setup(hass, entry)
    assert state(hass, entry, "cooling_season") == "off"

    hass.states.async_remove(helper)
    await minutes(hass, freezer, 1)
    assert state(hass, entry, "cooling_season") == "unavailable"
    issue = ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_COOLING_SOURCE)
    assert issue is not None
    assert issue.translation_placeholders == {
        "app": "myUplink",
        "entities": f"- `{helper}`",
    }

    hass.states.async_set(helper, "23.0")
    await minutes(hass, freezer, 1)
    assert state(hass, entry, "cooling_season") == "off"
    assert not ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_COOLING_SOURCE)

    # While Home Assistant starts, entities without a registry entry come late.
    hass.states.async_remove(helper)
    hass.set_state(CoreState.not_running)
    assert entry.runtime_data.cooling_missing() == {}
    hass.set_state(CoreState.running)
    assert entry.runtime_data.cooling_missing() == {"cooling_start": helper}

    await hass.config_entries.async_remove(entry.entry_id)
    assert not ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_COOLING_SOURCE)


async def test_renamed_source_is_followed(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """A selected source that gets a new entity ID stays selected."""
    register(hass)
    with_options(hass, entry, cooling_start=START_COOLING)
    await setup(hass, entry)
    renamed = "number.wp_start_kuehlung"
    er.async_get(hass).async_update_entity(START_COOLING, new_entity_id=renamed)
    hass.states.async_set(renamed, "23.0")
    await hass.async_block_till_done()
    assert entry.options["cooling_start"] == renamed
    assert entry.runtime_data.cooling_sources == {"cooling_start": renamed}
    assert state(hass, entry, "cooling_season") == "off"


async def test_nothing_is_written_for_cooling(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """While the heat pump cools, the integration writes nothing at all."""
    register(hass)
    for key, value in COOLING_DAY.items():
        pump.set(key, value)
    writes: list[Any] = []
    hass.bus.async_listen(
        "call_service",
        lambda event: (
            writes.append(event.data)
            if event.data["domain"] in ("number", "input_number", "myuplink")
            else None
        ),
    )
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    assert state(hass, entry, "cooling_active") == "on"

    await press(hass, entry)
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": entity_id(hass, entry, "select", "view"), "option": "cooling"},
        blocking=True,
    )
    await minutes(hass, freezer, 10)
    pump.set("priority", "10.0")
    pump.set("frequency", "0")
    await minutes(hass, freezer, 10)
    await press(hass, entry)
    assert pump.writes == []
    assert writes == []
    assert hass.states.get(START_COOLING).state == "23.0"


def test_only_the_start_value_can_be_written() -> None:
    """The detection has no way to write, and no new one was added elsewhere."""
    calls: dict[str, int] = {}
    for path in COMPONENT.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        count = sum(
            isinstance(node, ast.Attribute)
            and node.attr in ("async_call", "async_set", "call")
            for node in ast.walk(tree)
        )
        if count:
            calls[path.name] = count
        if path.name == "cooling.py":
            imported = {
                node.module
                for node in ast.walk(tree)
                if isinstance(node, ast.ImportFrom)
            } | {
                alias.name
                for node in ast.walk(tree)
                if isinstance(node, ast.Import)
                for alias in node.names
            }
            assert not {name for name in imported if "homeassistant" in str(name)}
    # The start value in its own module, the weather forecast with the readings
    assert calls == {"coordinator_write.py": 1, "coordinator_base.py": 1}
    base = (COMPONENT / "coordinator_base.py").read_text(encoding="utf-8")
    assert "SERVICE_SET_VALUE" not in base
    assert "SERVICE_GET_FORECASTS" in base


async def test_cooling_sources_keep_the_evaluation_per_start_value(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Sources for cooling are a group of their own, the counted days stay."""
    assert not set(COOLING_ENTITIES) & set(EXTRA_ENTITIES)
    assert set(COOLING_ENTITIES) == set(COOLING_PARAMETER_IDS)

    coordinator = await setup(hass, entry)
    fingerprint = coordinator._zone_sources()
    zone_keys = coordinator._zone_keys()
    monitor_keys = coordinator._monitor_keys()
    assert coordinator._zones.sources == fingerprint

    register(hass)
    hass.states.async_set(COOLING_SUPPLY, "20.0")
    await change_options(
        hass,
        entry,
        cooling="on",
        cooling_start=START_COOLING,
        cooling_supply_calc=COOLING_SUPPLY,
    )
    coordinator = entry.runtime_data
    assert coordinator.evaluates_cooling
    assert len(coordinator.cooling_sources) == 2
    assert coordinator._zone_sources() == fingerprint
    assert coordinator._zones.sources == fingerprint
    assert coordinator._zone_keys() == zone_keys
    assert coordinator._monitor_keys() == monitor_keys
    assert not set(coordinator.cooling_sources) & set(coordinator.entities)


async def test_menu_item_cooling(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The form suggests the entities by parameter ID and keeps cleared fields."""
    register(
        hass,
        sources={"cooling_start": START_COOLING, "cooling_supply_calc": COOLING_SUPPLY},
    )
    er.async_get(hass).async_get_or_create(
        "sensor",
        "myuplink",
        "pump-44302",
        suggested_object_id="wp_cooling_energy",
        device_id=er.async_get(hass).async_get(START).device_id,
        disabled_by=er.RegistryEntryDisabler.INTEGRATION,
    )
    await setup(hass, entry)

    async def open_form() -> dict[str, Any]:
        result = await hass.config_entries.options.async_init(entry.entry_id)
        assert "cooling" in result["menu_options"]
        return await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": "cooling"}
        )

    def suggested(result: dict[str, Any]) -> dict[str, Any]:
        return {
            str(marker): marker.description["suggested_value"]
            for marker in result["data_schema"].schema
            if marker.description
            and marker.description.get("suggested_value") is not None
        }

    result = await open_form()
    assert result["step_id"] == "cooling"
    assert suggested(result) == {
        "cooling": "auto",
        "cooling_start": START_COOLING,
        "cooling_supply_calc": COOLING_SUPPLY,
        "cooling_supply_min": 18.0,
        **TARGETS,
    }
    assert result["description_placeholders"] == {
        "app": "myUplink",
        "disabled": "- `sensor.wp_cooling_energy`",
    }

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "cooling": "on",
            "cooling_start": START_COOLING,
            "cooling_supply_min": 19.0,
            **TARGETS,
        },
    )
    await hass.async_block_till_done()
    # Only the field that was suggested and then cleared is stored as empty.
    assert entry.options == {
        **DEFAULT_OPTIONS,
        "t_low": -3.0,
        "cooling": "on",
        "cooling_supply_min": 19.0,
        "cooling_supply_calc": None,
        "cooling_start": START_COOLING,
        "humidity": None,
        "dew_room": None,
        "pv_surplus": None,
    }
    assert entry.runtime_data.cooling_sources == {"cooling_start": START_COOLING}

    # The cleared field stays empty and is not suggested again.
    result = await open_form()
    assert suggested(result) == {
        "cooling": "on",
        "cooling_start": START_COOLING,
        "cooling_supply_min": 19.0,
        **TARGETS,
    }


async def test_no_heat_pump_device(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Without a device nothing is suggested, and foreign entities do not count."""
    myuplink = MockConfigEntry(domain="myuplink")
    myuplink.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=myuplink.entry_id, identifiers={("myuplink", "pump")}
    )
    registry = er.async_get(hass)
    hass.states.async_remove(START)
    registry.async_get_or_create(
        "number", "myuplink", "pump-47206", suggested_object_id="wp_start_compressor"
    )
    pump.set("start_value", "-300.0")
    registry.async_get_or_create(
        "number",
        "template",
        "other-47374",
        suggested_object_id="wp_start_cooling",
        device_id=device.id,
    )
    coordinator = await setup(hass, entry)
    assert coordinator.cooling_sources == {}
    assert not coordinator.evaluates_cooling

    registry.async_update_entity(START, device_id=device.id)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.cooling_sources == {}


async def test_unexpected_options_count_as_automatic(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Stored options that make no sense fall back to the default."""
    register(hass)
    with_options(hass, entry, cooling="maybe", cooling_supply_calc=5)
    coordinator = await setup(hass, entry)
    assert coordinator.evaluates_cooling
    assert coordinator.cooling_sources == {"cooling_start": START_COOLING}
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["cooling_sources"] == {"cooling_start": START_COOLING}
    assert diagnostics["data"]["view"] == "auto"
    assert ENTITIES["nibe_avg"] in coordinator._listened()
    assert coordinator._listened()[START_COOLING] == ["cooling_start"]


async def test_form_saved_while_the_entity_is_off(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Saving the form does not switch "automatic" off for a disabled entity."""
    register(hass, disabled=True)
    await setup(hass, entry)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "cooling"}
    )
    assert result["description_placeholders"] == {
        "app": "myUplink",
        "disabled": f"- `{START_COOLING}`",
    }
    await hass.config_entries.options.async_configure(
        result["flow_id"], {"cooling": "auto", "cooling_supply_min": 19.0, **TARGETS}
    )
    await hass.async_block_till_done()
    assert "cooling_start" not in entry.options
    assert own(hass, entry) == {}
    assert entry.runtime_data.cooling_watched == {START_COOLING}

    er.async_get(hass).async_update_entity(START_COOLING, disabled_by=None)
    hass.states.async_set(START_COOLING, "23.0")
    await hass.async_block_till_done()
    assert set(own(hass, entry)) == set(OWN)
    assert entry.runtime_data.cooling_sources == {"cooling_start": START_COOLING}

    # A field the user cleared stays empty, also after saving the form again.
    await change_options(hass, entry, cooling_start=None)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "cooling"}
    )
    await hass.config_entries.options.async_configure(
        result["flow_id"], {"cooling": "auto", "cooling_supply_min": 19.0, **TARGETS}
    )
    await hass.async_block_till_done()
    assert entry.options["cooling_start"] is None
    assert own(hass, entry) == {}


@pytest.mark.parametrize("language", ["de", "en"])
async def test_view_on_the_settings_page(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry, language: str
) -> None:
    """The view can be changed on the dashboard, only while cooling is evaluated."""
    hass.config.language = language
    await setup(hass, entry)
    without = async_build_dashboard(hass, entry)

    register(hass)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    built = async_build_dashboard(hass, entry)
    settings = built["views"][3]["sections"]
    before = without["views"][3]["sections"]
    added = [section for section in settings if section not in before]
    # The table with the menus has more rows then.
    view, menus = added
    assert_no_gaps(added)
    assert set(entities_in(view)) == {entity_id(hass, entry, "select", "view")}
    assert not set(entities_in(menus))
    assert "1.9.3.2" in str(menus)
    assert "1.9.3.2" not in str(before)

    await change_options(hass, entry, cooling="off")
    assert async_build_dashboard(hass, entry) == without


@pytest.mark.parametrize("saved", [False, True])
async def test_every_source_is_taken_over_once_it_is_turned_on(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry, saved: bool
) -> None:
    """Turning a source on in myUplink counts at once, a cleared one stays out."""
    register(
        hass,
        disabled=True,
        sources={"cooling_start": START_COOLING, "cooling_supply_calc": COOLING_SUPPLY},
    )
    if saved:
        with_options(hass, entry, cooling_supply_calc=None)
    await setup(hass, entry)
    watched = {START_COOLING} if saved else {START_COOLING, COOLING_SUPPLY}
    assert entry.runtime_data.cooling_watched == watched

    registry = er.async_get(hass)
    registry.async_update_entity(START_COOLING, disabled_by=None)
    hass.states.async_set(START_COOLING, "23.0")
    await hass.async_block_till_done()
    registry.async_update_entity(COOLING_SUPPLY, disabled_by=None)
    hass.states.async_set(COOLING_SUPPLY, "20.0")
    await hass.async_block_till_done()
    expected = {"cooling_start": START_COOLING}
    if not saved:
        expected["cooling_supply_calc"] = COOLING_SUPPLY
    assert entry.runtime_data.cooling_sources == expected


async def test_source_turned_on_during_the_setup(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """An entity turned on while the setup still runs is not missed."""
    register(hass, disabled=True)
    original = NibeGmCoordinator._async_setup
    setups: list[bool] = []

    async def slow_setup(self: NibeGmCoordinator) -> None:
        """Turn the entity on after the sources were looked up."""
        await original(self)
        setups.append(self.evaluates_cooling)
        if len(setups) == 1:
            er.async_get(hass).async_update_entity(START_COOLING, disabled_by=None)
            hass.states.async_set(START_COOLING, "23.0")

    with patch.object(NibeGmCoordinator, "_async_setup", slow_setup):
        await setup(hass, entry)
        await hass.async_block_till_done()
    # Exactly one more setup, no loop
    assert setups == [False, True]
    assert set(own(hass, entry)) == set(OWN)
