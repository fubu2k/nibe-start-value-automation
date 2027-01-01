"""Limits around a write: two in 24 hours, the start lock, the additional heat."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from typing import Any
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.template import Template
from homeassistant.util import dt as dt_util

from custom_components.nibe_gm.const import DEFAULT_OPTIONS, DOMAIN
from custom_components.nibe_gm.coordinator_write import refusal
from custom_components.nibe_gm.dashboard_cards import _with_macro
from custom_components.nibe_gm.dashboard_texts import _heating_bands
from custom_components.nibe_gm.history import CompressorTracker
from custom_components.nibe_gm.logic import (
    CheckResult,
    Settings,
    evaluate,
    repaired,
    stage_errors,
    stage_form_errors,
)
from custom_components.nibe_gm.texts import select_texts

from .conftest import START, HeatPump
from .test_control import press, setup, switch, value
from .test_logic import GOOD, SETTINGS
from .test_safety import notifications


def later(freezer: FrozenDateTimeFactory, pump: HeatPump, **span: float) -> None:
    """Let time pass while the heat pump goes on reporting new readings."""
    freezer.tick(timedelta(**span))
    pump.set("outdoor_raw", "0.1")
    pump.set("outdoor_raw", "0.0")
    pump.poll()


async def test_two_writes_in_24_hours_with_changes_from_outside(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A change in the app uses up one of the two writes."""
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    assert value(hass, entry, "writes_24h") == "0"
    await press(hass, entry)
    assert pump.writes == [-220]
    assert value(hass, entry, "writes_24h") == "1"

    later(freezer, pump, hours=1)
    pump.set("start_value", -300.0)
    coordinator._async_tick(dt_util.utcnow())
    assert value(hass, entry, "writes_24h") == "2"
    assert value(hass, entry, "writes") == "20"

    # The lock is over, but not the 24 hours.
    later(freezer, pump, hours=12)
    await press(hass, entry)
    assert value(hass, entry, "last_result") == "daily_limit"
    assert pump.writes == [-220]
    # The day begins with the first of the two writes.
    assert coordinator._budget_end(dt_util.utcnow()) == (
        coordinator.last_attempt + timedelta(hours=24)
    )

    later(freezer, pump, hours=11, minutes=1)
    await press(hass, entry)
    assert pump.writes == [-220, -220]
    assert value(hass, entry, "writes_24h") == "2"


async def test_a_reload_keeps_the_writes_of_the_day(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The counter of the day is stored."""
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await press(hass, entry)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert value(hass, entry, "writes_24h") == "1"


@pytest.mark.parametrize(
    ("change", "count"),
    [
        # Data of version 1.22 has no list. The change log knows the writes.
        (None, 1),
        # Damaged data can only prevent a write.
        ("damaged", 2),
        (["x"], 2),
        (5, 2),
    ],
)
async def test_stored_writes_of_the_day(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    hass_storage: dict[str, Any],
    change: Any,
    count: int,
) -> None:
    """Old and damaged data never allow more writes."""
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await press(hass, entry)
    assert await hass.config_entries.async_unload(entry.entry_id)
    stored = hass_storage[DOMAIN]["data"]
    if change is None:
        del stored["recent_writes"]
    else:
        stored["recent_writes"] = change
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert value(hass, entry, "writes_24h") == str(count)


def test_limit_without_a_lock() -> None:
    """The limit holds on its own."""
    assert evaluate(replace(GOOD, writes_24h=1), SETTINGS).result is CheckResult.READY
    full = evaluate(replace(GOOD, writes_24h=2), SETTINGS)
    assert full.result is CheckResult.DAILY_LIMIT


@pytest.mark.parametrize(
    ("minutes", "result"),
    [
        (0, CheckResult.START_LOCK),
        (29, CheckResult.START_LOCK),
        (30, CheckResult.READY),
        # The clock was ahead. That must not block for ages.
        (-60, CheckResult.READY),
    ],
)
def test_nothing_is_written_right_after_a_stop(
    minutes: int, result: CheckResult
) -> None:
    """NIBE keeps the compressor off for a while after a stop."""
    stopped = GOOD.now - timedelta(minutes=minutes)
    snap = replace(GOOD, compressor_status=20.0, stopped=stopped)
    assert evaluate(snap, SETTINGS).result is result
    # While it runs, an earlier stop does not matter.
    runs = replace(snap, compressor_status=60.0, supply=30.0, supply_calc=30.0)
    assert evaluate(runs, SETTINGS).result is CheckResult.READY


def test_only_a_running_compressor_can_stop() -> None:
    """The first reading after a start of Home Assistant is no stop."""
    tracker = CompressorTracker()
    tracker.update_status(GOOD.now, 20)
    assert tracker.stopped is None
    tracker.update_status(GOOD.now, 40)
    tracker.update_status(GOOD.now, 20)
    assert tracker.stopped is None
    tracker.update_status(GOOD.now, 60)
    tracker.update_status(GOOD.now, 20)
    assert tracker.stopped == GOOD.now
    assert CompressorTracker.from_dict(tracker.as_dict()).stopped == GOOD.now


@pytest.mark.parametrize(
    ("degree_minutes", "result"),
    [
        # -300 to -220 with a difference of 700: the heater would start at -920.
        (-819.0, CheckResult.READY),
        (-821.0, CheckResult.ADD_HEAT_NEAR),
        # Without a reading, nobody knows. It is an optional source.
        (None, CheckResult.READY),
    ],
)
def test_a_new_value_never_starts_the_additional_heat(
    degree_minutes: float | None, result: CheckResult
) -> None:
    """The start point of the additional heat moves along with the start value."""
    snap = replace(
        GOOD, current=-300, degree_minutes_now=degree_minutes, add_heat_diff=700.0
    )
    evaluation = evaluate(snap, SETTINGS)
    assert evaluation.target == -220
    assert evaluation.result is result


def test_a_lower_value_moves_the_additional_heat_away() -> None:
    """Going further from zero is always allowed."""
    snap = replace(
        GOOD,
        mean=8.0,
        outdoor=8.0,
        nibe_avg=8.0,
        current=-220,
        degree_minutes_now=-900.0,
        add_heat_diff=700.0,
    )
    evaluation = evaluate(snap, SETTINGS)
    assert (evaluation.target, evaluation.result) == (-300, CheckResult.READY)


def test_never_closer_to_zero_than_the_factory_setting() -> None:
    """Not from the settings, not from old settings, not in the decision."""
    old = {**DEFAULT_OPTIONS, "stage_cold": -30}
    assert repaired(old)["stage_cold"] == -60
    # The order of the three values has to stay.
    squeezed = {**DEFAULT_OPTIONS, "stage_mild": -50, "stage_cold": -40}
    assert Settings.from_options(squeezed).stages == (-300, -70, -60)
    close = replace(SETTINGS, stages=(-300, -220, -50))
    snap = replace(GOOD, mean=-9.0, outdoor=-9.0, nibe_avg=-9.0, current=-220)
    evaluation = evaluate(snap, close)
    assert evaluation.target == -50
    assert evaluation.result is CheckResult.OUT_OF_RANGE


def test_form_refuses_values_between_two_steps() -> None:
    """The form follows the same rule as the sliders."""
    assert stage_form_errors(DEFAULT_OPTIONS) == {}
    assert stage_form_errors({**DEFAULT_OPTIONS, "stage_mild": -224.7}) == {
        "stage_mild": "between_steps"
    }


class RefusedError(Exception):
    """An answer of a server with a code."""

    def __init__(self, status: Any) -> None:
        self.status = status


@pytest.mark.parametrize(
    ("status", "code"),
    [(400, 400), (403, 403), (429, 429), (408, None), (500, None), ("403", None)],
)
def test_which_answers_are_a_refusal(status: Any, code: int | None) -> None:
    """Only a clear refusal ends the wait. The rest may have arrived."""
    err = HomeAssistantError("no")
    err.__cause__ = RefusedError(status)
    assert refusal(err) == code


@pytest.mark.parametrize(("status", "words"), [(403, "Premium"), (400, "Code 400")])
async def test_refused_command(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    status: int,
    words: str,
) -> None:
    """No wait for a confirmation, a clear reason, and off after two of them."""
    calls = notifications(hass)
    actions = [{"action": "notify.test", "data": {"message": "{{ message }}"}}]
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "notify_actions": actions}
    )
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    pump.error = HomeAssistantError("refused")
    pump.error.__cause__ = RefusedError(status)
    pump.confirms = False
    # The clock stands still, so a wait would never end.
    await press(hass, entry)
    assert value(hass, entry, "last_result") == "not_confirmed"
    assert words in calls[-1].data["message"]
    later(freezer, pump, hours=12, minutes=1)
    await press(hass, entry)
    assert len(pump.writes) == 2
    assert not coordinator.enabled
    assert value(hass, entry, "last_result") == "self_disabled"
    assert words in calls[-1].data["message"]


async def test_text_of_a_source_never_gets_into_a_message(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Markup or emojis from outside stay outside."""
    coordinator = await setup(hass, entry)
    hass.states.async_set(START, "<b>x</b>😀")
    assert coordinator._reported_start_value() == "keine Zahl"


async def test_message_about_many_starts(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Above 5,500 a year. Around the limit, the state stays as it is."""
    coordinator = await setup(hass, entry)
    for per_day, expected in ((16.0, True), (12.0, None), (10.0, False), (None, None)):
        monkeypatch.setattr(
            coordinator, "_cold_starts_per_day", lambda _now, result=per_day: result
        )
        active, _title, text = coordinator._alert_conditions(dt_util.utcnow())[
            "many_starts"
        ]
        assert active is expected
        assert "5.500" in text


async def test_a_change_while_a_write_is_prepared_is_not_lost(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Somebody uses the app in the moment in which the lock is saved."""
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    original = coordinator._async_lock_saved

    async def saved() -> bool:
        """Change the start value from outside during the saving."""
        pump.set("start_value", -400.0)
        return await original()

    with patch.object(coordinator, "_async_lock_saved", saved):
        await press(hass, entry)
    assert pump.writes == []

    coordinator._async_tick(dt_util.utcnow())
    assert value(hass, entry, "writes_24h") == "1"
    assert value(hass, entry, "writes") == "19"


@pytest.mark.parametrize("language", ["de", "en"])
async def test_table_by_outdoor_temperature(hass: HomeAssistant, language: str) -> None:
    """The table shows a row, and marks a flow that is too low."""
    row = {
        "from": 6,
        "to": 9,
        "hours": 2.0,
        "supply": 27.3,
        "return": 23.3,
        "spread": 4.0,
        "flow": 6.0,
        "flow_ok": False,
    }
    hass.states.async_set("sensor.bands", "x", {"heating_bands": [row]})
    texts = select_texts({"language": language}, "en")
    card = _with_macro("sensor.bands", _heating_bands(flow=True), texts)
    assert card is not None
    shown = Template(card["content"], hass).async_render(parse_result=False)
    lines = shown.strip().splitlines()
    assert "[[" not in shown
    assert len({line.count("|") for line in lines if line.startswith("|")}) == 1
    assert ("27,3" if language == "de" else "27.3") in lines[-1]
    assert "⚠️" in lines[-1]


@pytest.mark.parametrize(
    ("saved", "expected"),
    [
        ((-100, -50, -30), (-100, -70, -60)),
        ((-60, -50, -40), (-80, -70, -60)),
        ((-300, -220, -50), (-300, -220, -60)),
        ((-300, -220, -150), (-300, -220, -150)),
    ],
)
def test_old_start_values_stay_close_to_the_choice(
    saved: tuple[int, int, int], expected: tuple[int, int, int]
) -> None:
    """The update does not replace them with the defaults."""
    keys = ("stage_warm", "stage_mild", "stage_cold")
    options = {**DEFAULT_OPTIONS, **dict(zip(keys, saved, strict=True))}
    assert Settings.from_options(options).stages == expected


def test_a_wrong_order_is_still_refused() -> None:
    """The form must not repair in silence what the user enters."""
    options = {**DEFAULT_OPTIONS, "stage_mild": -100, "stage_cold": -150}
    assert stage_errors(options) == {"base": "stages_not_ascending"}


def test_selected_degree_minutes_that_say_nothing() -> None:
    """Nobody knows how close the additional heat is, so no value nearer to zero."""
    snap = replace(GOOD, current=-300, counts_degree_minutes=True, add_heat_diff=700.0)
    assert evaluate(snap, SETTINGS).result is CheckResult.MISSING_DATA
    known = replace(snap, degree_minutes_now=-100.0)
    assert evaluate(known, SETTINGS).result is CheckResult.READY


async def test_a_change_while_the_forecast_loads_is_counted(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Otherwise it would be the third write within 24 hours."""
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await press(hass, entry)
    assert pump.writes == [-220]
    later(freezer, pump, hours=13)

    async def slow_forecast() -> None:
        """Change the start value from outside in the meantime."""
        pump.set("start_value", -300.0)

    with (
        patch.object(type(coordinator), "uses_forecast", True),
        patch.object(coordinator, "_async_update_forecast", slow_forecast),
    ):
        await press(hass, entry)
    assert pump.writes == [-220]
    assert value(hass, entry, "writes_24h") == "2"


async def test_damaged_storage_counts_as_two_writes(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Nobody knows what was written before."""
    coordinator = await setup(hass, entry)
    coordinator._restore({})
    assert len(coordinator._writes_24h(dt_util.utcnow())) == 2
