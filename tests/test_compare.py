"""Guided comparison of two start values and the estimated runtime."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from typing import Any
from unittest.mock import PropertyMock, patch

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.template import Template
from homeassistant.util import dt as dt_util

from custom_components.nibe_gm.compare import (
    ENOUGH_DAYS,
    PHASE,
    CompareResult,
    CompareZone,
    Comparison,
    compare,
    describe,
    fits,
)
from custom_components.nibe_gm.const import DOMAIN
from custom_components.nibe_gm.dashboard_config import async_build_dashboard
from custom_components.nibe_gm.logic import Settings, compute_target
from custom_components.nibe_gm.monitor import Monitor
from custom_components.nibe_gm.texts import ENGLISH, GERMAN
from custom_components.nibe_gm.zones import Bucket

from .conftest import HeatPump
from .test_continuous import pass_time
from .test_control import entity_id, press, setup, switch, value
from .test_safety import notifications

STAGES = (-300, -220, -150)
T0 = datetime(2026, 12, 1, 9, tzinfo=UTC)
DAY = 86400.0


async def choose(hass: HomeAssistant, entry: MockConfigEntry, option: str) -> None:
    """Choose a zone in the selection."""
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": entity_id(hass, entry, "select", "compare"), "option": option},
        blocking=True,
    )


def bucket(days: float, **values: Any) -> Bucket:
    """Return an evaluation of some days."""
    return Bucket(seconds=days * DAY, outdoor=days * DAY * 7, **values)


@pytest.mark.parametrize(
    ("zone", "second", "result"),
    [
        (CompareZone.MILD, -250, True),
        (CompareZone.MILD, -400, True),
        (CompareZone.MILD, -300, False),
        (CompareZone.MILD, -220, False),
        (CompareZone.MILD, -200, False),
        (CompareZone.TRANSITION, -250, True),
        (CompareZone.TRANSITION, -300, False),
        (CompareZone.TRANSITION, -150, False),
        (CompareZone.COLD, -100, True),
        (CompareZone.COLD, -250, False),
        (CompareZone.COLD, -20, False),
    ],
)
def test_second_value_has_to_fit(zone: CompareZone, second: int, result: bool) -> None:
    """The order of the three zones is always kept."""
    assert fits(zone, second, STAGES) is result


def test_values_take_turns() -> None:
    """The normal value goes first, one week each."""
    item = Comparison(CompareZone.MILD, -300, -250, T0)
    values = [item.value(T0 + PHASE * week) for week in range(4)]
    assert values == [-300, -250, -300, -250]
    # Also if nobody ended it in time, for example while Home Assistant was off
    assert item.value(T0 + PHASE * 8) == -300
    assert not item.over(T0 + PHASE * 7, None)
    assert item.over(T0 + PHASE * 8, None)
    enough = CompareResult({}, {}, ENOUGH_DAYS)
    assert not item.over(T0 + PHASE, enough)
    assert item.over(T0 + PHASE * 2, enough)
    assert item.plausible(T0)
    assert not item.plausible(T0 - timedelta(days=1))
    assert item.value(T0 - timedelta(hours=1)) == -300
    assert item.next_change(T0 + timedelta(days=8)) == T0 + PHASE * 2
    assert item.latest_end == T0 + timedelta(weeks=8)
    assert Comparison.from_dict(item.as_dict()) == item
    assert Comparison.from_dict({}) is None


def test_running_comparison_keeps_its_order_after_the_update() -> None:
    """Up to version 1.20 the second value went first."""
    stored = Comparison(CompareZone.MILD, -300, -250, T0).as_dict()
    del stored["second_first"]
    old = Comparison.from_dict(stored)
    assert old is not None
    assert [old.value(T0 + PHASE * week) for week in (0, 1, 8)] == [-250, -300, -300]
    assert Comparison.from_dict(old.as_dict()) == old


def test_stored_start_values() -> None:
    """The start values of the beginning are kept, old data has none."""
    item = Comparison(CompareZone.MILD, -300, -250, None, stages=(-300, -220, -150))
    assert Comparison.from_dict(item.as_dict()) == item
    old = {key: part for key, part in item.as_dict().items() if key != "stages"}
    restored = Comparison.from_dict(old)
    assert restored is not None
    assert restored.stages is None
    for damaged in ([-300, -220], [-300, -220, 5], "abc"):
        with pytest.raises((TypeError, ValueError)):
            Comparison.from_dict({**item.as_dict(), "stages": damaged})


def test_waiting_for_the_weather() -> None:
    """Without a beginning, the normal value stays and no week passes."""
    item = Comparison(CompareZone.TRANSITION, -220, -290, None)
    assert item.value(T0) == -220
    assert item.next_change(T0) is None
    assert item.latest_end is None
    assert item.plausible(T0)
    assert not item.over(T0, CompareResult({}, {}, ENOUGH_DAYS))
    assert Comparison.from_dict(item.as_dict()) == item
    text = describe(item, None, T0, running=True, t=GERMAN)
    assert "Er beginnt von selbst, sobald das Wetter zur Zone passt" in text
    assert "-220 GM eingestellt" in text
    assert "goes first" in describe(item, None, T0, running=True, t=ENGLISH)


@pytest.mark.parametrize(
    "change", [{"zone": "off"}, {"zone": "x"}, {"second": 5}, {"start": "2026-12-01"}]
)
def test_damaged_comparison(change: dict[str, Any]) -> None:
    """Stored data that cannot be right is not used."""
    data = Comparison(CompareZone.MILD, -300, -250, T0).as_dict()
    with pytest.raises(ValueError, match=r"."):
        Comparison.from_dict({**data, **change})


def test_the_other_value_belongs_to_the_same_zone() -> None:
    """Changing turns keeps the buffer and moves at most one stage."""
    settings = replace(
        Settings.from_options({}), stages=(-250, -220, -150), resting=(-300, 0)
    )
    # 4.5 °C is within the buffer of the threshold of 5 °C.
    assert compute_target(4.5, -300, settings) == -250
    assert compute_target(4.5, -250, settings) == -250
    assert compute_target(3.0, -300, settings) == -220
    assert compute_target(-9.0, -300, settings) == -220
    assert compute_target(4.5, -999, settings) == -220


def test_only_the_same_weather_is_compared() -> None:
    """A range where only one value ran does not count."""
    buckets = {
        (-300, 6): bucket(4, starts=8, runtime=8 * 6000, energy=20, energy_seconds=DAY),
        (-250, 6): bucket(2, starts=6, runtime=6 * 4800),
        (-300, 0): bucket(9, starts=90, runtime=90 * 600),
        (-250, 3): bucket(0.5, starts=9),
        (-300, 3): bucket(5, starts=9),
    }
    result = compare(buckets, -300, -250)
    assert result is not None
    assert result.days == 2.0
    assert result.normal["starts_per_day"] == 2.0
    assert result.second["starts_per_day"] == 3.0
    assert result.normal["runtime_per_start"] == 100
    assert result.second["runtime_per_start"] == 80
    assert result.second["kwh_per_day"] is None
    assert compare({(-300, 6): bucket(9)}, -300, -250) is None


def test_ranges_count_equally_for_both() -> None:
    """More days in the cold do not make one value look worse."""
    buckets = {
        (-300, 6): bucket(1, starts=2),
        (-300, 0): bucket(9, starts=90),
        (-250, 6): bucket(3, starts=6),
        (-250, 0): bucket(1, starts=10),
    }
    result = compare(buckets, -300, -250)
    assert result is not None
    assert result.normal["starts_per_day"] == result.second["starts_per_day"] == 6.0


def test_runtime_has_the_same_weights() -> None:
    """Two values that behave the same get the same runtime."""

    def ran(days: float, starts: float, minutes: float) -> Bucket:
        return bucket(days, starts=days * starts, runtime=days * starts * minutes * 60)

    buckets = {
        (-300, 6): ran(1, 2, 100),
        (-300, 0): ran(9, 10, 20),
        (-250, 6): ran(9, 2, 100),
        (-250, 0): ran(1, 10, 20),
    }
    result = compare(buckets, -300, -250)
    assert result is not None
    assert result.normal["runtime_per_start"] == result.second["runtime_per_start"]


def test_sentences() -> None:
    """The text is there in both languages, running and finished."""
    item = Comparison(CompareZone.MILD, -300, -250, T0)
    now = T0 + timedelta(days=2)
    text = describe(item, None, now, running=True, t=GERMAN)
    assert text == (
        "Verglichen werden die Startwerte -300 und -250 GM bei mildem Wetter. "
        "Diese Woche ist -300 dran, ab 08.12. -250. Bei gleichem Wetter gibt es "
        "bisher von beiden 0,0 Tage. Der Vergleich endet nach 7 solchen Tagen, "
        "frühestens nach zwei Wochen, oder spätestens am 26.01. von selbst."
    )
    end = T0 + timedelta(days=55)
    text = describe(item, None, end, running=True, t=GERMAN)
    assert "Das ist die letzte Woche, -250 ist dran." in text
    assert "ab 26.01." not in text
    text = describe(item, None, now, running=False, t=ENGLISH)
    assert "too few days with the same weather" in text
    buckets = {
        (-300, 6): bucket(4, starts=8, runtime=8 * 6000),
        (-250, 6): bucket(4, starts=12, runtime=12 * 4800),
    }
    result = compare(buckets, -300, -250)
    text = describe(item, result, now, running=False, t=GERMAN)
    assert "- **-300 GM:** 2,0 Starts pro Tag, 100 min pro Start" in text
    assert "- **-250 GM:** 3,0 Starts pro Tag, 80 min pro Start" in text


async def test_comparison_in_home_assistant(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The values take turns through the normal, protected way of writing."""
    calls = notifications(hass)
    data = {"message": "{{ message }}"}
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            "notify_actions": [{"action": "notify.test", "data": data}],
        },
    )
    pump.set("start_value", -220.0)
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    entry.runtime_data.async_change_setting("compare_value", -190.0)
    await choose(hass, entry, "transition")
    assert pump.writes == []
    # Not even "check now" gets around the safety checks.
    pump.set("priority", 20)
    await press(hass, entry)
    assert pump.writes == []
    pump.set("priority", 10)

    times: list[datetime] = []
    for _ in range(8 * 7 * 24 + 24):
        before = len(pump.writes)
        await pass_time(hass, freezer, 1, step=20)
        if len(pump.writes) > before:
            times.append(dt_util.utcnow())
    # Seven turns and, after 8 weeks, back to the normal value.
    assert pump.writes == [-190, -220, -190, -220, -190, -220, -190, -220]
    assert all(b - a >= timedelta(days=6, hours=23) for a, b in pairwise(times))
    state = hass.states.get(entity_id(hass, entry, "select", "compare"))
    assert state is not None
    assert state.state == "off"
    messages = [call.data["message"] for call in calls]
    assert sum("Verglichen wurden" in message for message in messages) == 1


async def test_enough_days_end_the_comparison(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """With enough days in the same weather, the normal value comes back."""
    pump.set("start_value", -220.0)
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    entry.runtime_data.async_change_setting("compare_value", -190.0)
    await choose(hass, entry, "transition")
    # The normal value goes first, so the beginning costs no write.
    await press(hass, entry)
    assert pump.writes == []
    await pass_time(hass, freezer, 7.5 * 24, step=20)
    assert pump.writes == [-190]
    assert "Stufe für die Übergangszeit" in entry.runtime_data.data.summary_text
    days = ENOUGH_DAYS + 0.1
    entry.runtime_data._zones.buckets.update(
        {(-220, 0): bucket(days, starts=20), (-190, 0): bucket(days, starts=30)}
    )
    # Both had a turn, although there was enough data from the beginning.
    await pass_time(hass, freezer, 6.4 * 24, step=20)
    assert entry.runtime_data.data.compare_zone == "transition"
    await pass_time(hass, freezer, 24, step=20)
    assert entry.runtime_data.data.compare_zone == "off"
    assert pump.writes == [-190, -220]
    assert "Verglichen wurden" in entry.runtime_data.data.compare_text


async def test_comparison_waits_for_the_zone(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """In mild weather, a comparison of the transition zone waits without a write."""
    pump.set("outdoor_raw", 9.0)
    pump.set("nibe_avg", 9.0)
    await setup(hass, entry)
    await choose(hass, entry, "transition")
    await switch(hass, entry, "turn_on")
    await pass_time(hass, freezer, 24 * 9, step=60)
    assert pump.writes == []
    assert entry.runtime_data._comparison.start is None
    assert "wartet noch" in entry.runtime_data.data.compare_text
    # Colder: first the normal value of the zone, then the weeks begin.
    pump.set("outdoor_raw", 1.0)
    pump.set("nibe_avg", 4.0)
    await pass_time(hass, freezer, 24, step=20)
    assert pump.writes == [-220]
    begin = entry.runtime_data._comparison.start
    assert begin is not None
    assert "Diese Woche ist -220 dran" in entry.runtime_data.data.compare_text
    await pass_time(hass, freezer, 24 * 7, step=20)
    assert pump.writes == [-220, -250]


async def test_comparison_does_not_begin_while_off(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """No week passes while the automation is off or paused."""
    pump.set("start_value", -220.0)
    await setup(hass, entry)
    await choose(hass, entry, "transition")
    assert entry.runtime_data._comparison.start is None
    await switch(hass, entry, "turn_on")
    entry.runtime_data._async_tick(dt_util.utcnow())
    assert entry.runtime_data._comparison.start is not None


async def test_comparison_waits_for_the_forecast(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Right after a start, the forecast is not loaded and the target can differ."""
    pump.set("start_value", -220.0)
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await choose(hass, entry, "transition")
    coordinator = entry.runtime_data
    coordinator._comparison = replace(coordinator._comparison, start=None)
    with patch.object(
        type(coordinator), "uses_forecast", new_callable=PropertyMock
    ) as uses:
        uses.return_value = True
        coordinator._forecast_known = False
        coordinator._begin_comparison(dt_util.utcnow())
        assert coordinator._comparison.start is None
        coordinator._forecast_known = True
        coordinator._begin_comparison(dt_util.utcnow())
        assert coordinator._comparison.start is not None


async def test_restart_and_changed_settings(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
) -> None:
    """A comparison survives a restart, but not another start value."""
    await setup(hass, entry)
    with pytest.raises(ServiceValidationError):
        await choose(hass, entry, "cold")
    assert entry.runtime_data.data.compare_zone == "off"
    await choose(hass, entry, "mild")
    assert await hass.config_entries.async_unload(entry.entry_id)
    await setup(hass, entry)
    assert entry.runtime_data.data.compare_zone == "mild"
    # The form saves the options and reloads.
    assert await hass.config_entries.async_unload(entry.entry_id)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "stage_warm": -280}
    )
    await setup(hass, entry)
    assert entry.runtime_data.data.compare_zone == "off"
    # Like a slider, the form also ends it with another second value or another
    # start value of a different zone.
    second = entry.options["compare_value"]
    for change in ({"compare_value": second - 10}, {"stage_cold": -140}):
        await choose(hass, entry, "mild")
        assert await hass.config_entries.async_unload(entry.entry_id)
        hass.config_entries.async_update_entry(
            entry, options={**entry.options, **change}
        )
        await setup(hass, entry)
        assert entry.runtime_data.data.compare_zone == "off"

    await choose(hass, entry, "mild")
    entry.runtime_data.async_change_setting("stage_mild", -210.0)
    assert entry.runtime_data.data.compare_zone == "off"
    await choose(hass, entry, "mild")
    # A zone that does not fit is refused, the comparison goes on.
    with pytest.raises(ServiceValidationError):
        await choose(hass, entry, "cold")
    assert entry.runtime_data._comparison is not None
    assert entry.runtime_data.data.compare_zone == "mild"
    await choose(hass, entry, "off")
    assert entry.runtime_data.data.compare_zone == "off"


@pytest.mark.parametrize("start", ["9999-12-31T00:00:00+00:00", None])
async def test_start_in_the_future(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    start: str | None,
) -> None:
    """After a wrong clock or with damaged data, no comparison goes on forever."""
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await choose(hass, entry, "mild")
    coordinator = entry.runtime_data
    if start is None:
        # The clock was a year ahead when it started.
        coordinator._comparison = replace(
            coordinator._comparison, start=dt_util.utcnow() + timedelta(days=365)
        )
    else:
        stored = coordinator._stored_data()
        stored["comparison"]["start"] = start
        coordinator._restore(stored)
    await pass_time(hass, freezer, 0.2)
    assert coordinator.data.compare_zone == "off"
    await pass_time(hass, freezer, 6)
    assert pump.writes == [-220]


async def test_no_comparison_without_evaluation(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Without the evaluation there is nothing to compare."""
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "evaluate_zones": False}
    )
    await setup(hass, entry)
    registry = er.async_get(hass)
    for domain, key in (("select", "compare"), ("number", "compare_value")):
        unique_id = f"{entry.entry_id}_{key}"
        assert registry.async_get_entity_id(domain, DOMAIN, unique_id) is None
    headings = [
        card.get("heading")
        for section in async_build_dashboard(hass, entry)["views"][3]["sections"]
        for card in section["cards"]
    ]
    assert "Zwei Startwerte vergleichen" not in headings


def heat(monitor: Monitor, start: datetime, hours: float, **readings: float) -> None:
    """Let the heat pump run with the same readings."""
    values: dict[str, float | None] = {
        "priority": 30,
        "frequency": 30,
        "supply_actual": 27,
        "supply_calc": 24,
        **readings,
    }
    for minute in range(round(hours * 60) + 1):
        moment = start + timedelta(minutes=minute)
        monitor.tick(moment, moment, values, 55.0)


def test_supply_above_target() -> None:
    """Only runs that began with heating count, and only with enough of them."""
    monitor = Monitor()
    today = T0.date()
    heat(monitor, T0, 2)
    assert monitor.supply_above_target(today) is None
    heat(monitor, T0 + timedelta(hours=2), 1.1)
    assert monitor.supply_above_target(today) == 3.0
    # After hot water, the supply is still hot.
    heat(monitor, T0 + timedelta(hours=4), 0.1, frequency=0)
    heat(monitor, T0 + timedelta(hours=4.1), 0.5, priority=20, supply_actual=45)
    heat(monitor, T0 + timedelta(hours=4.6), 1, supply_actual=35)
    assert monitor.supply_above_target(today) == 3.0
    # The mode is reported a few minutes after the start.
    late = Monitor()
    heat(late, T0, 0.1, priority=10)
    heat(late, T0 + timedelta(hours=0.1), 4)
    assert late.supply_above_target(today) == 3.0
    # Too close to the target: the estimate would be endless.
    cold = Monitor()
    heat(cold, T0, 5, supply_actual=24.2)
    assert cold.supply_above_target(today) is None


@pytest.mark.parametrize(
    ("language", "expected"),
    [
        ("de", "Startwert −300, geschätzt 100 Minuten pro Lauf"),
        ("en", "start value −300, estimated 100 minutes per run"),
    ],
)
async def test_estimate_next_to_the_sliders(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    language: str,
    expected: str,
) -> None:
    """The dashboard shows the estimate as soon as there is one."""
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "language": language}
    )
    await setup(hass, entry)

    def note() -> str:
        """Render the explanation of the zones."""
        section = async_build_dashboard(hass, entry)["views"][3]["sections"][1]
        return str(Template(section["cards"][-1]["content"], hass).async_render())

    assert expected.split(",", maxsplit=1)[0] in note()
    assert "pro Lauf" not in note()
    assert "per run" not in note()
    heat(entry.runtime_data._monitor, dt_util.utcnow() - timedelta(hours=4), 3.5)
    entry.runtime_data.async_refresh_data()
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert expected in note()
    assert "[[" not in note()
    assert value(hass, entry, "target") == "-220"
