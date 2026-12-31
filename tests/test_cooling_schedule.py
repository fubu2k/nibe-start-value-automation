"""The suggested cooling schedule: first times, calm changes, and only reading."""

from __future__ import annotations

import ast
from datetime import date, datetime, timedelta
import json
import random
from typing import Any

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.template import Template

from custom_components.nibe_gm.const import COOLING_HOURS_MAX_RANGE, DOMAIN
from custom_components.nibe_gm.cooling_schedule import (
    DAYS_KEPT,
    FIRST_HOUR,
    LAST_HOUR,
    NIGHT,
    SHORTEST,
    SHORTEST_PAUSE,
    START,
    CoolingSchedule,
    Reason,
    Schedule,
    Verdict,
    first_suggestion,
    hours_of,
    points,
    possible,
    suggest,
)
from custom_components.nibe_gm.dashboard_config import async_build_dashboard
from custom_components.nibe_gm.texts import ENGLISH, GERMAN

from .conftest import HeatPump
from .test_control import entity_id, setup
from .test_cooling import (
    COMPONENT,
    COOLING_DAY,
    START_COOLING,
    TARGETS,
    change_options,
    register,
    with_options,
)
from .test_cooling_dashboard import cooling_setup, page
from .test_languages import assert_english
from .test_safety import minutes

DAY1 = date(2027, 7, 1)
HOUR = timedelta(hours=1)
PV = "sensor.pv_surplus"
LONG = dict.fromkeys(hours_of(START), Verdict.LONG)
ALL_HOURS = range(FIRST_HOUR, LAST_HOUR)


def sunny(start: int, end: int) -> dict[int, bool]:
    """Return a day with solar surplus between two hours."""
    return {hour: start <= hour < end for hour in ALL_HOURS}


def score(windows: Schedule, *args: Any) -> int:
    """Add up the points of the present suggestion or of another one."""
    per_hour = points(START, *args)
    return sum(per_hour[hour] for hour in hours_of(windows))


# --- The rule, without Home Assistant ------------------------------------------


def test_example_stops_at_the_limit() -> None:
    """The first example of the guide: the last hour of both periods goes."""
    verdicts = {**LONG, 11: Verdict.LIMIT, 21: Verdict.LIMIT}
    best = ((8, 11), (18, 21))
    assert suggest(START, verdicts, {}, 4, night=False) == (best, Reason.CHANGED_LIMIT)
    assert score(START, verdicts, {}) == 4
    assert score(best, verdicts, {}) == 12


def test_example_solar_surplus() -> None:
    """The second example of the guide: the morning moves to the sun."""
    best = ((10, 14), (18, 22))
    sun = sunny(10, 17)
    assert suggest(START, LONG, sun, 4, night=False) == (best, Reason.CHANGED_SUN)
    assert score(START, LONG, sun) == 16
    assert score(best, LONG, sun) == 18


@pytest.mark.parametrize(
    ("verdicts", "sun"),
    [
        ({}, {}),
        (LONG, {}),
        # Another hour is just as good. That is not clearly better.
        ({**LONG, 22: Verdict.LONG}, {}),
        ({}, dict.fromkeys(ALL_HOURS, False)),
        # Sun in the same hours confirms them.
        (LONG, sunny(8, 12)),
    ],
)
def test_stays_without_a_clear_reason(
    verdicts: dict[int, Verdict], sun: dict[int, bool]
) -> None:
    """Small differences change nothing."""
    assert suggest(START, verdicts, sun, 4, night=False) == (START, Reason.CONFIRMED)


@pytest.mark.parametrize("verdict", [Verdict.LIMIT, Verdict.SHORT])
def test_bad_runs_everywhere_keep_the_times(verdict: Verdict) -> None:
    """If most hours are bad, other times are not the answer."""
    verdicts = dict.fromkeys(sorted(hours_of(START))[:5], verdict)
    assert suggest(START, verdicts, sunny(10, 17), 4, night=False) == (
        START,
        Reason.EVERYWHERE,
    )


def test_every_possible_schedule_fits_the_menu() -> None:
    """At most two periods, full hours, never too long, with a real pause."""
    low, high, _step = COOLING_HOURS_MAX_RANGE
    for longest in range(low, high + 1):
        for night in (False, True):
            schedules = possible(longest, night=night)
            assert first_suggestion(longest, night=night) in schedules
            for schedule in schedules:
                shown = (*schedule, NIGHT) if night else schedule
                assert len(shown) == 2
                assert shown[1][0] - shown[0][1] >= SHORTEST_PAUSE
                for start, end in schedule:
                    assert SHORTEST <= end - start <= longest
                    assert start >= FIRST_HOUR
                    assert end <= LAST_HOUR


def test_same_readings_never_swing_back_and_forth() -> None:
    """With readings that stay the same, the suggestion settles."""
    rng = random.Random(7)  # noqa: S311
    for _ in range(60):
        verdicts = {
            hour: verdict
            for hour in ALL_HOURS
            if (verdict := rng.choice([None, *Verdict])) is not None
        }
        start = rng.randint(7, 14)
        sun = rng.choice([{}, sunny(start, start + rng.randint(3, 9))])
        current, seen = START, [START]
        while (new := suggest(current, verdicts, sun, 4, night=False)[0]) != current:
            assert new not in seen
            seen.append(new)
            current = new


# --- Collecting days ------------------------------------------------------------


def local(day: date, hour: int, minute: int = 0) -> datetime:
    """Return a local time. The module never looks at the time zone."""
    return datetime(day.year, day.month, day.day, hour, minute)  # noqa: DTZ001


def cool(
    schedule: CoolingSchedule,
    day: date,
    *,
    limit: tuple[int, ...] = (),
    hours: tuple[int, ...] = (8, 9, 10, 11, 18, 19, 20, 21),
    length: timedelta | None = 1.5 * HOUR,
    sun: dict[int, float] | None = None,
) -> None:
    """Add one day with a run that ends in each hour."""
    for hour in hours:
        schedule.add_run(local(day, hour, 40), length, aborted=hour in limit)
    for hour, surplus in (sun or {}).items():
        schedule.add_sun(local(day, hour, 10), 1200, surplus)


def after(
    schedule: CoolingSchedule,
    first: date,
    count: int,
    *,
    use_sun: bool = False,
    **day: Any,
) -> date:
    """Let days pass, each with the daily look at the readings after it."""
    for offset in range(count):
        cool(schedule, first + timedelta(days=offset), **day)
        schedule.update(first + timedelta(days=offset + 1), 60, use_sun=use_sun)
    return first + timedelta(days=count)


def test_changes_only_after_seven_days_with_cooling() -> None:
    """Six clear days change nothing, the seventh does, with a sentence."""
    schedule = CoolingSchedule()
    day = after(schedule, DAY1, 6, limit=(11, 21))
    assert (schedule.windows, schedule.reason) == (START, Reason.START)
    view = schedule.view(day, sun=False)
    assert view.days == 6
    assert view.text(GERMAN) == (
        "Kühlen 8–12 Uhr und 18–22 Uhr, Pause 12–18 Uhr und 22–8 Uhr"
    )
    assert "Bisher: 6" in view.sentence(GERMAN)
    assert "nicht von NIBE" in view.sentence(GERMAN)
    # Days without cooling do not count.
    for _ in range(5):
        day += timedelta(days=1)
        schedule.add_sun(local(day, 12), 60, 2.0)
        schedule.update(day, 60, use_sun=False)
    assert schedule.windows == START

    day = after(schedule, day, 1, limit=(11, 21))
    assert schedule.windows == ((8, 11), (18, 21))
    view = schedule.view(day, sun=False)
    assert view.sentence(GERMAN) == (
        "Geändert am 13.07.: In den Stunden 11–12 Uhr und 21–22 Uhr endeten viele "
        "Läufe an der Grenze."
    )
    assert view.sentence(ENGLISH) == (
        "Changed on 13 Jul: In the hours 11:00–12:00 and 21:00–22:00, many runs "
        "ended at the limit."
    )
    # From here on, new days are needed.
    assert view.days == 0


def test_hours_at_the_limit_stay_out_until_new_runs_or_a_new_year() -> None:
    """Without runs in an hour, nothing speaks against it any more. It stays out."""
    schedule = CoolingSchedule()
    day = after(schedule, DAY1, 7, limit=(11, 21))
    shorter = ((8, 11), (18, 21))
    assert schedule.windows == shorter
    # The sun would speak for 11 o'clock, but the runs there ended at the limit.
    sun = {hour: 2.0 if 8 <= hour < 12 else 0.0 for hour in ALL_HOURS}
    calm = (8, 9, 10, 18, 19, 20)
    day = after(schedule, day, 20, hours=calm, sun=sun, use_sun=True)
    assert 11 not in hours_of(schedule.windows)
    assert schedule.limited[11] == 2027
    # New runs that are fine lift it.
    after(schedule, day, 7, hours=(*calm, 11), sun=sun, use_sun=True)
    assert 11 not in schedule.limited

    schedule = CoolingSchedule(windows=shorter, limited={11: 2027})
    after(schedule, date(2028, 7, 1), 7, hours=calm)
    assert schedule._verdicts(list(schedule.days.values()), 60, 2028).get(11) is None


def test_short_runs_change_the_times() -> None:
    """Runs below the target count against an hour, the target is the user's."""
    schedule = CoolingSchedule()
    for offset in range(7):
        day = DAY1 + timedelta(days=offset)
        cool(schedule, day, hours=(8, 9, 10, 18, 19, 20))
        cool(schedule, day, hours=(11, 21), length=timedelta(minutes=40))
    same = CoolingSchedule.from_dict(schedule.as_dict())
    assert same == schedule
    today = DAY1 + timedelta(days=7)
    schedule.update(today, 60, use_sun=False)
    assert schedule.windows == ((8, 11), (18, 21))
    assert "waren die Läufe zu kurz" in schedule.view(today, sun=False).sentence(GERMAN)
    same.update(today, 30, use_sun=False)
    assert (same.windows, same.reason) == (START, Reason.CONFIRMED)
    assert "bleibt" in same.view(today, sun=False).sentence(GERMAN)


def test_solar_surplus_counts_only_while_the_sensor_is_there() -> None:
    """The same days give other times with and without the sensor."""
    sun = {hour: 2.0 if 10 <= hour < 17 else -1.0 for hour in ALL_HOURS}
    schedule = CoolingSchedule()
    day = after(schedule, DAY1, 7, sun=sun, use_sun=False)
    assert schedule.windows == START
    copy = CoolingSchedule.from_dict(schedule.as_dict())
    copy.update(day + timedelta(days=1), 60, use_sun=True)
    assert copy.windows == ((10, 14), (18, 22))
    text = copy.view(day, sun=True).sentence(GERMAN)
    assert "PV-Überschuss" in text
    # Then the sensor goes away: the suggestion stays and goes on with the runs.
    day = after(copy, day + timedelta(days=2), 8, hours=(10, 11, 12, 13, 19, 20))
    assert copy.windows == ((10, 14), (18, 22))
    assert copy.view(day, sun=False).sentence(GERMAN) == text

    # Another sensor starts afresh. The runs stay.
    schedule.configure(longest=4, night=False, sun_source="sensor.new")
    assert schedule._sunny(list(schedule.days.values())) == {}
    assert len(schedule.cooling_days(day)) == 7


@pytest.mark.parametrize("night", [False, True])
@pytest.mark.parametrize("sunrise", [8, 9, 10])
@pytest.mark.parametrize("sunset", [15, 16, 17, 18, 20])
def test_sun_that_is_hidden_by_long_runs(
    night: bool, sunrise: int, sunset: int
) -> None:
    """A heat pump that cools without a break hides the surplus of these hours.

    The user follows every suggestion. It must still settle, not swing back and
    forth between the hours that are measured and those that are not.
    """
    schedule = CoolingSchedule()
    schedule.configure(longest=4, night=night, sun_source=PV)
    seen = [schedule.windows]
    for offset in range(70):
        day = DAY1 + timedelta(days=offset)
        busy = hours_of(schedule.windows)
        ends = tuple(end - 1 for _start, end in schedule.windows)
        surplus = {
            hour: 2.0 if sunrise <= hour < sunset else 0.0
            for hour in ALL_HOURS
            if hour not in busy
        }
        cool(schedule, day, hours=ends, length=4 * HOUR, sun=surplus)
        schedule.update(day + timedelta(days=1), 60, use_sun=True)
        if schedule.windows != seen[-1]:
            assert schedule.windows not in seen
            seen.append(schedule.windows)


def season(
    schedule: CoolingSchedule,
    length: int,
    *,
    limit: bool,
    sunny_days: float = 0,
    spread: int = 8,
) -> list[Schedule]:
    """Let a summer pass in which the user follows every suggestion.

    Runs follow each other with a break of 30 minutes, and the schedule cuts off
    the last one. On sunny days there is surplus from 10 to 17, which can only be
    seen while the compressor is off. On cloudy days the runs are half as long.
    """
    rng = random.Random(3)  # noqa: S311
    seen = [schedule.windows]
    for offset in range(100):
        day = DAY1 + timedelta(days=offset)
        sun = rng.random() < sunny_days
        busy: set[int] = set()
        for first, last in schedule.shown():
            start = first * 60
            while start < last * 60:
                end = start + rng.gauss(
                    length if sun or not sunny_days else 100, spread
                )
                cut_off = end >= last * 60
                end = int(last * 60 + 3 if cut_off else end)
                busy.update(range(int(start), end))
                schedule.add_run(
                    local(day, end // 60, end % 60),
                    timedelta(minutes=end - start),
                    aborted=limit and not cut_off,
                )
                start = end + 30
        for hour in range(24):
            idle = sum(60 * hour + minute not in busy for minute in range(60))
            surplus = 2.0 if sun and 10 <= hour < 17 else 0.0
            schedule.add_sun(local(day, hour), idle * 60, surplus)
        schedule.update(day + timedelta(days=1), 60, use_sun=sunny_days > 0)
        if schedule.windows != seen[-1]:
            seen.append(schedule.windows)
    return seen


@pytest.mark.parametrize("length", [60, 75, 90, 110])
def test_every_run_at_the_limit_keeps_the_times(length: int) -> None:
    """Long runs do not end in every hour. The advice has to come all the same."""
    schedule = CoolingSchedule()
    assert season(schedule, length, limit=True) == [START]
    assert schedule.reason is Reason.EVERYWHERE


@pytest.mark.parametrize("length", [140, 180, 210])
def test_late_stops_at_the_limit_make_the_periods_shorter(length: int) -> None:
    """The floor only gets too cold after a while. Then a shorter period helps."""
    schedule = CoolingSchedule()
    seen = season(schedule, length, limit=True)
    assert 2 <= len(seen) <= 3
    assert len(hours_of(schedule.windows)) < len(hours_of(START))
    assert [start for start, _end in schedule.windows] == [8, 18]


@pytest.mark.parametrize("length", [60, 65, 70, 75, 90])
def test_runs_near_the_target_change_nothing(length: int) -> None:
    """A run that ends in the first hour of a period cannot last an hour.

    So this hour must not count as short, or good runs would shrink the periods.
    """
    schedule = CoolingSchedule()
    assert season(schedule, length, limit=False, spread=15) == [START]
    assert schedule.reason is Reason.CONFIRMED


@pytest.mark.parametrize(
    ("length", "verdict"),
    [
        (60, Verdict.LONG),
        (59, Verdict.NEARLY),
        (45, Verdict.NEARLY),
        (44, Verdict.SHORT),
    ],
)
def test_when_a_run_is_short(length: int, verdict: Verdict) -> None:
    """Below three quarters of the target, but never in the first hour."""
    schedule = CoolingSchedule()
    for offset in range(7):
        day = DAY1 + timedelta(days=offset)
        cool(schedule, day, hours=(8, 10), length=timedelta(minutes=length))
    rated = schedule._verdicts(list(schedule.days.values()), 60, 2027)
    assert rated[10] is verdict
    assert rated[8] is (verdict if length >= 60 else Verdict.NEARLY)


def test_one_bad_hour_is_not_everywhere() -> None:
    """A perfect evening has no rating, because the schedule ends its runs.

    The one bad hour in the morning must not count as "most of the hours".
    """
    schedule = CoolingSchedule()
    for offset in range(7):
        day = DAY1 + timedelta(days=offset)
        schedule.add_run(local(day, 11, 30), 3.4 * HOUR, aborted=True)
        schedule.add_run(local(day, 22, 3), 4 * HOUR, aborted=False)
        schedule.update(day + timedelta(days=1), 60, use_sun=False)
    assert schedule.windows == ((8, 11), (18, 22))
    assert schedule.reason is Reason.CHANGED_LIMIT


def test_a_change_by_the_runs_leaves_the_sun_its_turn() -> None:
    """Only a change that needed the surplus uses it up."""
    schedule = CoolingSchedule()
    schedule.configure(longest=4, night=False, sun_source=PV)
    dark = dict.fromkeys(ALL_HOURS, 0.0)
    day = after(schedule, DAY1, 7, limit=(11,), sun=dark, use_sun=True)
    assert schedule.windows == ((8, 11), (18, 22))
    assert not schedule.sun_used
    sun = {hour: 2.0 if 12 <= hour < 17 else 0.0 for hour in ALL_HOURS}
    after(schedule, day, 7, hours=(9, 10, 19, 20, 21), sun=sun, use_sun=True)
    assert schedule.reason is Reason.CHANGED_SUN
    assert schedule.sun_used


@pytest.mark.parametrize("sunny_days", [0.5, 0.6, 0.7, 0.9])
def test_changing_weather_moves_the_times_only_once(sunny_days: float) -> None:
    """The surplus of the suggested hours is mostly seen on cloudy days."""
    schedule = CoolingSchedule()
    schedule.configure(longest=4, night=False, sun_source=PV)
    seen = season(schedule, 240, limit=False, sunny_days=sunny_days)
    assert len(seen) == 2
    assert schedule.sun_used
    # Another sensor may move them once more.
    schedule.configure(longest=4, night=False, sun_source="sensor.new")
    assert not schedule.sun_used


def test_the_sentence_about_bad_hours_everywhere() -> None:
    """It names the menu of the cooling curve and goes away again."""
    schedule = CoolingSchedule()
    day = after(schedule, DAY1, 7, limit=(8, 9, 10, 11, 20, 21))
    assert (schedule.windows, schedule.reason) == (START, Reason.EVERYWHERE)
    for t in (GERMAN, ENGLISH):
        text = schedule.view(day, sun=False).sentence(t)
        assert "1.9.1.2" in text
        assert "1.30.2" in text
    after(schedule, day, 14)
    assert schedule.reason is Reason.CONFIRMED


def test_advice_goes_away_once_the_runs_are_good() -> None:
    """After a new cooling curve, runs that fill the period end only with it."""
    schedule = CoolingSchedule()
    day = after(schedule, DAY1, 8, limit=(8, 9, 10, 18, 19))
    assert schedule.reason is Reason.EVERYWHERE
    for offset in range(DAYS_KEPT):
        for hour in (12, 22):
            end = local(day + timedelta(days=offset), hour, 3)
            schedule.add_run(end, 4 * HOUR, aborted=False)
        schedule.update(day + timedelta(days=offset + 1), 60, use_sun=False)
    assert (schedule.windows, schedule.reason) == (START, Reason.CONFIRMED)
    assert schedule.limited == {}


def test_readings_of_last_year_do_not_count() -> None:
    """The first look in January must not renew what was seen in September."""
    schedule = CoolingSchedule()
    after(schedule, date(2027, 9, 1), 8, limit=(8, 9, 10, 18, 19))
    schedule.update(date(2028, 1, 1), 60, use_sun=False)
    assert schedule.cooling_days(date(2028, 1, 1)) == []
    assert 2028 not in schedule.limited.values()


def test_a_reset_by_the_settings_needs_new_days() -> None:
    """The times the user may just have entered do not change the next day."""
    schedule = CoolingSchedule()
    day = after(schedule, DAY1, 8, hours=(9, 10, 18, 19))
    schedule.configure(longest=3, night=False, sun_source=None)
    assert schedule.windows == ((8, 11), (18, 21))
    assert schedule.view(day, sun=False).days == 0


def test_which_hour_a_run_belongs_to() -> None:
    """A late report belongs to the hour before. A run that was cut off is left out."""
    schedule = CoolingSchedule()
    schedule.add_run(local(DAY1, 10, 3), None, aborted=True)
    # The suggested period ends at 12, so the schedule ended this run.
    schedule.add_run(local(DAY1, 12, 2), HOUR, aborted=True)
    schedule.add_run(local(DAY1, 12, 20), HOUR, aborted=False)
    day = schedule.days[DAY1.isoformat()]
    assert day.runs == 3
    assert day.hours == {9: [1, 1, 0, 0, 0, 0], 12: [1, 0, 3600, 1, 0, 0]}


def test_night_and_the_longest_period() -> None:
    """The settings shape the suggestion. One that still fits stays."""
    schedule = CoolingSchedule()
    schedule.configure(longest=4, night=True, sun_source=None)
    view = schedule.view(DAY1, sun=False)
    assert view.text(GERMAN) == (
        "Kühlen 8–12 Uhr und 22–24 Uhr, Pause 12–22 Uhr und 0–8 Uhr"
    )
    assert view.text(ENGLISH) == (
        "Cool 8:00–12:00 and 22:00–24:00, pause 12:00–22:00 and 0:00–8:00"
    )
    schedule.configure(longest=4, night=False, sun_source=None)
    assert schedule.windows == START
    schedule.configure(longest=3, night=False, sun_source=None)
    assert schedule.windows == ((8, 11), (18, 21))
    schedule.configure(longest=5, night=False, sun_source=None)
    assert schedule.windows == ((8, 11), (18, 21))


def test_the_amount_of_data_is_limited() -> None:
    """Old days go, also days without cooling."""
    schedule = CoolingSchedule()
    sun = dict.fromkeys(range(24), 1.0)
    day = after(schedule, DAY1, 40, sun=sun, use_sun=True, hours=tuple(range(24)))
    cool(schedule, day)
    assert len(schedule.days) <= DAYS_KEPT + 1
    assert len(json.dumps(schedule.as_dict())) < 25_000


def test_storage() -> None:
    """The state survives, and damaged data gives the first suggestion."""
    schedule = CoolingSchedule()
    after(schedule, DAY1, 9, limit=(11, 21), sun={12: 1.0}, use_sun=True)
    schedule.sun_source = PV
    schedule.sun_used = True
    data = json.loads(json.dumps(schedule.as_dict()))
    assert CoolingSchedule.from_dict(data) == schedule
    empty = CoolingSchedule()
    changes: list[dict[str, Any]] = [
        {"windows": [[0, 24]]},
        {"windows": [[8, "x"]]},
        {"longest": 99},
        {"reason": "?"},
        {"changed": "soon"},
        {"days": {"2027-07-01": {"runs": 1, "hours": {"25": [0] * 6}}}},
        {"days": {"2027-07-01": {"runs": 1, "hours": {"5": [0, 1]}}}},
        {"days": {"2027-07-01": {"runs": 1, "hours": {"5": [-1] * 6}}}},
        {"days": []},
        {"limited": None},
        {"sun_used": None, "limited": {"x": 1}},
    ]
    for change in changes:
        assert CoolingSchedule.from_dict({**data, **change}) == empty, change
    for broken in (None, [], "x", {}):
        assert CoolingSchedule.from_dict(broken) == empty


# --- In Home Assistant ----------------------------------------------------------


def state_of(hass: HomeAssistant, entry: MockConfigEntry) -> Any:
    """Return the state of the sensor."""
    state = hass.states.get(entity_id(hass, entry, "sensor", "cooling_schedule"))
    assert state is not None
    return state


async def test_sensor_collects_and_survives_a_restart(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A run and the solar surplus are counted per hour. Nothing is written."""
    register(hass)
    hass.states.async_set(PV, "1500", {"unit_of_measurement": "W"})
    with_options(hass, entry, pv_surplus=PV)
    pump.set("nibe_avg", "25.0")
    await setup(hass, entry)
    state = state_of(hass, entry)
    assert state.state == "Kühlen 8–12 Uhr und 18–22 Uhr, Pause 12–18 Uhr und 22–8 Uhr"
    assert state.attributes["cooling"] == ["8–12 Uhr", "18–22 Uhr"]
    assert state.attributes["pause"] == ["12–18 Uhr", "22–8 Uhr"]
    assert state.attributes["cooling_days"] == 0
    assert state.attributes["solar_surplus"] is True

    # It is 10:30. The compressor is off for 5 minutes, then it cools.
    await minutes(hass, freezer, 5)
    for key, item in {**COOLING_DAY, "supply_actual": "18.1"}.items():
        pump.set(key, item)
    await minutes(hass, freezer, 10)
    pump.set("frequency", "0")
    pump.set("compressor_status", "20.0")
    await minutes(hass, freezer, 1)
    schedule = entry.runtime_data._schedule
    (day,) = schedule.days.values()
    ends, aborts, length, timed, sun, sun_time = day.hours[10]
    assert (day.runs, ends, aborts, timed) == (1, 1, 1, 1)
    assert length == pytest.approx(600, abs=61)
    # While the compressor runs, it uses the surplus itself.
    assert sun_time == pytest.approx(300, abs=61)
    assert sun == pytest.approx(1.5 * sun_time)

    # A run that hands over to hot water does not count.
    pump.set("frequency", "40")
    await minutes(hass, freezer, 2)
    pump.set("priority", "20.0")
    await minutes(hass, freezer, 1)
    assert day.runs == 1

    # A changed suggestion is still there after a restart.
    schedule.windows, schedule.reason = ((8, 11), (18, 21)), Reason.CHANGED_LIMIT
    schedule.changed, schedule.dropped = DAY1, ((11, 12), (21, 22))
    before = schedule.as_dict()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data._schedule is not schedule
    assert entry.runtime_data._schedule.as_dict() == before
    assert state_of(hass, entry).state.startswith("Kühlen 8–11 Uhr und 18–21 Uhr")
    assert state_of(hass, entry).attributes["reason"].startswith("Geändert am 01.07.")
    assert pump.writes == []


async def test_solar_sensor_goes_away(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Without a usable sensor, the card goes on and says so."""
    register(hass)
    registry = er.async_get(hass)
    pv = registry.async_get_or_create(
        "sensor", "pv", "surplus", suggested_object_id="pv_surplus"
    ).entity_id
    hass.states.async_set(pv, "2", {"unit_of_measurement": "kW"})
    with_options(hass, entry, pv_surplus=pv)
    coordinator = await setup(hass, entry)
    assert coordinator._surplus() == 2
    assert "zählt mit" in json.dumps(card(hass, entry), ensure_ascii=False)

    for value, unit in (("unavailable", "W"), ("5", "°C"), ("5", None)):
        hass.states.async_set(pv, value, {"unit_of_measurement": unit} if unit else {})
        assert coordinator._surplus() is None
    registry.async_update_entity(pv, disabled_by=er.RegistryEntryDisabler.USER)
    hass.states.async_remove(pv)
    await minutes(hass, freezer, 2)
    state = state_of(hass, entry)
    assert state.attributes["solar_surplus"] is False
    assert state.state.startswith("Kühlen 8–12 Uhr")
    assert "fehlt oder ist deaktiviert" in json.dumps(
        card(hass, entry), ensure_ascii=False
    )

    # A renamed sensor is followed.
    registry.async_update_entity(pv, disabled_by=None, new_entity_id="sensor.pv_neu")
    await hass.async_block_till_done()
    assert entry.options["pv_surplus"] == "sensor.pv_neu"


def card(hass: HomeAssistant, entry: MockConfigEntry) -> dict[str, Any]:
    """Return the section with the suggestion, which is the last one."""
    section = async_build_dashboard(hass, entry)["views"][2]["sections"][-1]
    assert section["cards"][0]["heading"] in (
        "Empfohlenes Zeitprogramm Kühlung",
        "Recommended cooling schedule",
    )
    return section


async def test_card_in_both_languages(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The card names both, the times for cooling and the pauses, and the menus."""
    config = await cooling_setup(hass, pump, entry)
    german = page(config, 2, "on")[-1]
    assert all(section["cards"] != german["cards"] for section in page(config, 2, "x"))
    text = Template(german["cards"][1]["content"], hass).async_render(
        parse_result=False
    )
    assert (
        "| 1 | **8–12 Uhr** | **12–18 Uhr** |\n| 2 | **18–22 Uhr** | **22–8 Uhr** |"
        in text
    )
    for part in (
        "Trag die **Pausen** ein (Menü 1.3.2). S-Serie (Menü 6.2): Lies zuerst",
        "schreibt und schaltet nichts",
        "NIBE",
    ):
        assert part in text
    notes = " ".join(item["content"] for item in german["cards"][2:])
    for part in ("nicht eindeutig", "S-Serie", "wieder Wärme auf", "weniger Abbrüche"):
        assert part in notes
    assert "Nachts kühlen" not in notes
    assert "PV" not in notes

    await change_options(hass, entry, language="en", cooling_at_night=True)
    english = card(hass, entry)
    rendered = Template(english["cards"][1]["content"], hass).async_render(
        parse_result=False
    )
    assert "| 2 | **22:00–24:00** | **0:00–8:00** |" in rendered
    for item in (rendered, *(item["content"] for item in english["cards"][2:])):
        assert_english(item)
    assert "cooling in the afternoon helps more" in json.dumps(english)


@pytest.mark.parametrize("series", ["classic", "s"])
async def test_pauses_are_not_confirmed_for_the_s_series(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry, series: str
) -> None:
    """The manual of the S series does not say if a period blocks cooling."""
    await cooling_setup(hass, pump, entry)
    for language, confirmed, enter in (
        ("de", "nicht bestätigt", "Trag die **Pausen** ein"),
        ("en", "not confirmed", "Enter the **pauses**"),
    ):
        await change_options(hass, entry, language=language, series=series)
        text = json.dumps(card(hass, entry), ensure_ascii=False)
        assert (confirmed in text) is (series == "s")
        assert (enter in text) is (series == "classic")
        assert ("1.3.2" in text) is (series == "classic")


async def test_card_goes_with_its_sensor(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """If the user turns the sensor off, there is no card without content."""
    config = await cooling_setup(hass, pump, entry)
    er.async_get(hass).async_update_entity(
        entity_id(hass, entry, "sensor", "cooling_schedule"),
        disabled_by=er.RegistryEntryDisabler.USER,
    )
    fewer = async_build_dashboard(hass, entry)
    assert len(fewer["views"][2]["sections"]) == len(config["views"][2]["sections"]) - 1


async def test_options_of_the_form(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Both options are saved, and the cleared sensor stays empty."""
    register(hass)
    hass.states.async_set(
        PV, "0", {"unit_of_measurement": "W", "device_class": "power"}
    )
    await setup(hass, entry)
    form = {"cooling": "auto", "cooling_supply_min": 18.0, **TARGETS}
    form["cooling_start"] = START_COOLING

    async def save(**values: Any) -> None:
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": "cooling"}
        )
        await hass.config_entries.options.async_configure(
            result["flow_id"], {**form, **values}
        )
        await hass.async_block_till_done()

    assert entry.options["cooling_at_night"] is False
    assert entry.runtime_data.pv_surplus is None
    await save(cooling_at_night=True, pv_surplus=PV, cooling_hours_max=3)
    assert entry.runtime_data.pv_surplus == PV
    assert state_of(hass, entry).attributes["cooling"] == ["8–11 Uhr", "22–24 Uhr"]
    await save()
    assert entry.options["pv_surplus"] is None
    assert entry.runtime_data.pv_surplus is None
    assert state_of(hass, entry).attributes["cooling"] == ["8–12 Uhr", "18–22 Uhr"]


async def test_nothing_new_without_cooling(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """No sensor, no readings collected, and the sensor goes with the evaluation."""
    hass.states.async_set(PV, "1500", {"unit_of_measurement": "W"})
    with_options(hass, entry, pv_surplus=PV, cooling_at_night=True)
    coordinator = await setup(hass, entry)
    await minutes(hass, freezer, 3)
    registry = er.async_get(hass)
    unique_id = f"{entry.entry_id}_cooling_schedule"
    assert registry.async_get_entity_id("sensor", DOMAIN, unique_id) is None
    assert coordinator._schedule == CoolingSchedule()
    assert coordinator.data.cooling_schedule is None
    assert "cooling" not in coordinator._stored_data()

    await change_options(hass, entry, cooling="on")
    assert registry.async_get_entity_id("sensor", DOMAIN, unique_id) is not None
    await change_options(hass, entry, cooling="off")
    assert registry.async_get_entity_id("sensor", DOMAIN, unique_id) is None


@pytest.mark.parametrize("module", ["cooling_schedule.py", "cooling_hints.py"])
def test_the_module_cannot_write(module: str) -> None:
    """It knows nothing of Home Assistant, so it cannot call an action."""
    tree = ast.parse((COMPONENT / module).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert not any("homeassistant" in name.name for name in node.names)
        if isinstance(node, ast.ImportFrom):
            assert "homeassistant" not in (node.module or "")
        if isinstance(node, ast.Attribute):
            assert node.attr not in ("async_call", "services", "hass")
