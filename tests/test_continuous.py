"""The continuous check: wait for stable weather, lock time and few writes."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from typing import Any

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    State,
    SupportsResponse,
)
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from homeassistant.util.json import JsonValueType

from custom_components.nibe_gm import (
    coordinator as coordinator_module,
    coordinator_base,
    coordinator_write,
)
from custom_components.nibe_gm.const import (
    DEFAULT_OPTIONS,
    DOMAIN,
    OFF_BY_DEFAULT,
    OLD_TIME_KEYS,
)
from custom_components.nibe_gm.coordinator import NibeGmCoordinator
from custom_components.nibe_gm.logic import (
    CheckResult,
    Evaluation,
    Settings,
    Settling,
    Snapshot,
    compute_target,
)

from .conftest import ENTITIES, HeatPump
from .test_control import entity_id, press, setup, switch, value
from .test_safety import notifications

T0 = datetime(2026, 12, 1, tzinfo=UTC)
WAIT = timedelta(hours=6)


async def pass_time(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, hours: float, step: int = 10
) -> None:
    """Let hours pass. A look every few minutes is enough here."""
    for _ in range(round(hours * 60 / step)):
        freezer.tick(timedelta(minutes=step))
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)


async def test_waits_for_stable_weather(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A new target is written after 6 hours, without any fixed time of day."""
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await pass_time(hass, freezer, 0.5)
    assert value(hass, entry, "status") == "settling"
    planned = dt_util.parse_datetime(value(hass, entry, "next_check"))
    assert planned is not None
    assert timedelta(hours=5) < planned - dt_util.utcnow() < WAIT
    text = entry.runtime_data.data.summary_text
    assert "frühestens heute um 16:40 Uhr" in text
    await pass_time(hass, freezer, 5)
    assert pump.writes == []
    await pass_time(hass, freezer, 1)
    assert pump.writes == [-220]
    assert value(hass, entry, "last_result") == "changed"
    assert value(hass, entry, "next_check") == "unknown"
    assert entry.runtime_data.data.summary == "good"


async def test_waits_for_hot_water(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """When the time has come, the write waits for the end of the hot water."""
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await pass_time(hass, freezer, 5)
    pump.set("priority", 20)
    await pass_time(hass, freezer, 3)
    assert pump.writes == []
    assert value(hass, entry, "status") == "hot_water"
    assert "sobald die Wärmepumpe bereit ist" in entry.runtime_data.data.summary_text
    pump.set("priority", 30)
    await pass_time(hass, freezer, 0.2)
    assert pump.writes == [-220]


async def test_check_by_hand_does_not_wait(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The button skips the wait, but not the safety checks."""
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    pump.set("defrost", 1)
    await press(hass, entry)
    assert pump.writes == []
    pump.set("defrost", 0)
    await press(hass, entry)
    assert pump.writes == [-220]


async def test_never_more_than_two_writes_a_day(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Not even with an old, much too short lock and weather that jumps."""
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "lock_hours": 1}
    )
    await setup(hass, entry)
    assert value_of_lock(hass, entry) == "12.0"
    # Without the wait, only the lock is left.
    monkeypatch.setattr(Settling, "over", lambda self, now, wait, target: True)
    await switch(hass, entry, "turn_on")
    times: list[datetime] = []
    for _ in range(6 * 48):
        before = len(pump.writes)
        # Always another target than the current value
        current = float(hass.states.get(ENTITIES["start_value"]).state)
        cold = current < -200
        monkeypatch.setattr(
            entry.runtime_data._outdoor,
            "mean",
            lambda *_args, cold=cold: -5.0 if cold else 5.9,
        )
        await pass_time(hass, freezer, 1 / 6)
        if len(pump.writes) > before:
            times.append(dt_util.utcnow())
    assert len(times) >= 3
    assert all(
        later - earlier >= timedelta(hours=12) for earlier, later in pairwise(times)
    )


def value_of_lock(hass: HomeAssistant, entry: MockConfigEntry) -> str:
    """Return the state of the slider for the lock."""
    state = hass.states.get(entity_id(hass, entry, "number", "lock_hours"))
    assert state is not None
    return state.state


def test_shorter_times_are_raised() -> None:
    """Saved values from before version 1.18 never allow more writes."""
    settings = Settings.from_options({"lock_hours": 1, "settle_hours": 0})
    assert settings.lock == timedelta(hours=12)
    assert settings.settle == WAIT
    settings = Settings.from_options({"lock_hours": 99, "settle_hours": 99})
    assert settings.lock == settings.settle == timedelta(hours=24)


def snapshot(moment: datetime, current: int = -300) -> Snapshot:
    """Return readings with the parts that matter here."""
    values: dict[str, Any] = dict.fromkeys(Snapshot.__dataclass_fields__)
    return Snapshot(**{**values, "now": moment, "current": current})


def follow(
    settling: Settling,
    hours: float,
    target: int | None,
    result: CheckResult = CheckResult.READY,
) -> bool:
    """Process one evaluation and return whether the wait is over."""
    moment = T0 + timedelta(hours=hours)
    settling.update(moment, snapshot(moment), Evaluation(result, target))
    return settling.over(moment, WAIT, target)


def test_settling() -> None:
    """The wait starts again if the target changes or was not needed any more."""
    settling = Settling()
    assert not follow(settling, 0, -220)
    for hour in range(1, 6):
        assert not follow(settling, hour, -220)
    assert follow(settling, 6, -220)
    # Another target
    assert not follow(settling, 7, -150)
    assert not follow(settling, 8, -300)
    assert settling.target is None
    # Too warm to heat
    follow(settling, 9, -220)
    assert settling.since is not None
    moment = T0 + timedelta(hours=10)
    warm = replace(snapshot(moment), mean=12.0, heating_stop=11.0)
    # Also during an alarm, which is reported first
    settling.update(moment, warm, Evaluation(CheckResult.ALARM, -220))
    assert settling.since is None


def test_settling_with_gaps() -> None:
    """A short gap does not matter, a long one starts the wait again."""
    settling = Settling()
    follow(settling, 0, -220)
    follow(settling, 0.5, None, CheckResult.OFFLINE)
    follow(settling, 0.9, -220)
    assert settling.since == T0
    follow(settling, 3, -220)
    assert settling.since == T0 + timedelta(hours=3)


@pytest.mark.parametrize("result", [CheckResult.STALE, CheckResult.IMPLAUSIBLE])
def test_old_readings_do_not_count(result: CheckResult) -> None:
    """A frozen value is no proof that the weather stayed the same."""
    settling = Settling()
    follow(settling, 0, -220)
    for hour in range(1, 6):
        follow(settling, hour, -220, result)
    assert not follow(settling, 6, -220)
    assert settling.since == T0 + timedelta(hours=6)


def test_settling_survives_a_restart() -> None:
    """The stored wait goes on. Anything unusable starts it again."""
    settling = Settling()
    assert Settling.from_dict(settling.as_dict(), T0 + WAIT) == settling
    follow(settling, 0, -220)
    follow(settling, 1, -220)
    assert Settling.from_dict(settling.as_dict(), T0 + WAIT) == settling
    data = settling.as_dict()
    for broken in ({"seen": "2026-12-01T00:00:00"}, {"since": data["seen"][:-6]}):
        with pytest.raises(ValueError, match="wait"):
            Settling.from_dict({**data, **broken}, T0 + WAIT)


async def test_reload_keeps_the_wait(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A restart of Home Assistant does not start the 6 hours again."""
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await pass_time(hass, freezer, 4)
    planned = value(hass, entry, "next_check")
    assert await hass.config_entries.async_unload(entry.entry_id)
    freezer.tick(timedelta(minutes=5))
    pump.poll()
    await setup(hass, entry)
    await pass_time(hass, freezer, 0.2)
    assert value(hass, entry, "next_check") == planned
    await pass_time(hass, freezer, 2)
    assert pump.writes == [-220]


@pytest.mark.parametrize("warm", [False, True])
async def test_no_storm_if_saving_fails(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
    warm: bool,
) -> None:
    """After a failed save, the next try follows an hour later, not a minute."""
    tries: list[datetime] = []
    calls = notifications(hass)
    hass.config_entries.async_update_entry(
        entry,
        options={**entry.options, "notify_actions": [{"action": "notify.test"}]},
    )

    async def not_saved(_self: NibeGmCoordinator) -> bool:
        tries.append(dt_util.utcnow())
        return False

    monkeypatch.setattr(NibeGmCoordinator, "_async_lock_saved", not_saved)
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await pass_time(hass, freezer, 8.3)
    assert pump.writes == []
    assert value(hass, entry, "last_result") == "not_saved"
    assert value(hass, entry, "summary") == "problem"
    assert len(tries) == 3
    assert len(calls) == 1
    # Once nothing has to change any more, the problem is gone.
    if warm:
        pump.set("heating_stop", -5.0)
    else:
        pump.set("start_value", -220.0)
    await pass_time(hass, freezer, 0.2)
    expected = "above_heating_stop" if warm else "no_change"
    assert value(hass, entry, "last_result") == expected
    assert value(hass, entry, "summary") == "good"


def test_short_swings_cost_no_write() -> None:
    """Weather that crosses a threshold for a few hours a day changes nothing."""
    settings = Settings.from_options(DEFAULT_OPTIONS)
    settling = Settling()
    for hour in range(30 * 24):
        moment = T0 + timedelta(hours=hour)
        mean = 3.5 if hour % 24 in range(3, 9) else 6.5
        target = compute_target(mean, -300, settings)
        assert target == (-220 if mean < 4 else -300)
        settling.update(moment, snapshot(moment), Evaluation(CheckResult.READY, target))
        assert not settling.over(moment, WAIT, target)


async def test_old_time_entities_are_removed(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The four check times of older versions disappear."""
    registry = er.async_get(hass)
    for key in OLD_TIME_KEYS:
        registry.async_get_or_create(
            "time", DOMAIN, f"{entry.entry_id}_{key}", config_entry=entry
        )
    await setup(hass, entry)
    assert not [
        item
        for item in er.async_entries_for_config_entry(registry, entry.entry_id)
        if item.domain == "time"
    ]


@pytest.mark.own_choice
async def test_rarely_used_entities_start_turned_off(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """New setups create them turned off, existing ones keep them."""
    registry = er.async_get(hass)
    kept = registry.async_get_or_create(
        "sensor", DOMAIN, f"{entry.entry_id}_cold_week", config_entry=entry
    )
    await setup(hass, entry)
    off = {
        item.unique_id.removeprefix(f"{entry.entry_id}_")
        for item in er.async_entries_for_config_entry(registry, entry.entry_id)
        if item.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    }
    assert off == OFF_BY_DEFAULT - {"cold_week"}
    assert isinstance(hass.states.get(kept.entity_id), State)


async def test_reload_keeps_the_wait_with_forecast(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The first forecast after a restart comes before the first look."""
    pump.set("outdoor_raw", 8.0)
    pump.set("nibe_avg", 8.0)
    hass.states.async_set("weather.home", "cloudy", {"temperature_unit": "°C"})

    async def forecast(_call: ServiceCall) -> ServiceResponse:
        begin = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
        points: list[JsonValueType] = [
            {
                "datetime": (begin + timedelta(hours=hour)).isoformat(),
                "temperature": 8.0 if hour < 2 else 0.0,
            }
            for hour in range(20)
        ]
        return {"weather.home": {"forecast": points}}

    hass.services.async_register(
        "weather", "get_forecasts", forecast, supports_response=SupportsResponse.ONLY
    )
    hass.config_entries.async_update_entry(
        entry,
        options={**entry.options, "weather": "weather.home", "use_forecast": True},
    )
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await pass_time(hass, freezer, 3)
    planned = value(hass, entry, "next_check")
    assert planned != "unknown"
    assert await hass.config_entries.async_unload(entry.entry_id)
    await setup(hass, entry)
    await pass_time(hass, freezer, 0.5)
    assert value(hass, entry, "next_check") == planned


async def test_start_with_a_wait_from_the_future(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    hass_storage: dict[str, Any],
) -> None:
    """A damaged time starts the wait again instead of stopping the setup."""
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    assert await hass.config_entries.async_unload(entry.entry_id)
    far = "9999-12-31T23:00:00+00:00"
    hass_storage[DOMAIN]["data"]["settling"] = {
        "target": -220,
        "since": far,
        "seen": far,
    }
    coordinator = await setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert coordinator.enabled
    assert coordinator._settling.since != dt_util.parse_datetime(far)
    assert pump.writes == []


async def test_next_change_with_a_wrong_clock(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The next change follows a jump of the clock, but not a small drift."""
    timer = 1000.0
    for module in (coordinator_module, coordinator_base, coordinator_write):
        monkeypatch.setattr(module, "monotonic", lambda: timer)
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await press(hass, entry)
    assert pump.writes == [-220]
    written = coordinator.last_attempt
    assert written is not None
    coordinator._settling = Settling(-150, T0, T0)
    lock = coordinator.settings.lock

    for minute in range(1, 6):
        # The timer is a little slower than the clock.
        freezer.move_to(written + timedelta(minutes=minute))
        timer = 1000.0 + minute * 59
        # Rounded up to a full minute, so it does not change all the time
        assert coordinator._next_change() == written + lock + timedelta(minutes=1)

    timer = 1000.0 + 3600
    freezer.move_to(written + timedelta(days=2))
    left = timedelta(hours=11)
    assert coordinator._next_change() == written + timedelta(days=2) + left
