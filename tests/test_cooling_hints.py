"""Hints for cooling, and the repair hint for the sensors of the dew point."""

from __future__ import annotations

from datetime import date, timedelta
import re
from typing import Any

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er, issue_registry as ir
from homeassistant.helpers.template import Template
from homeassistant.util import dt as dt_util

from custom_components.nibe_gm.const import DOMAIN, ISSUE_DEW_SOURCE
from custom_components.nibe_gm.cooling_hints import Hint, HintValues, cooling_hints
from custom_components.nibe_gm.cooling_schedule import Reason
from custom_components.nibe_gm.dashboard_config import async_build_dashboard
from custom_components.nibe_gm.monitor import Day
from custom_components.nibe_gm.texts import ENGLISH, GERMAN

from .conftest import HeatPump
from .test_control import entity_id, setup
from .test_cooling import (
    COOLING_DAY,
    START_COOLING,
    change_options,
    register,
    with_options,
)
from .test_cooling_dashboard import DEW, cooling_setup, page
from .test_languages import assert_english
from .test_safety import minutes

DEW_POINT = "Der Fußboden kann feucht werden"
NO_COOLING = "Warm genug, aber keine Kühlung"
FLOW = "Beim Kühlen fließt zu wenig Wasser"
CURVE = "Die Kühlkurve liegt zu nah an der Grenze"
ABORTS = "Viele Läufe enden an der Grenze"
SHORT = "Die Kühlläufe sind kurz"
STARTS = "Viele Starts beim Kühlen"
# Everything is fine with these.
GOOD: dict[str, Any] = {
    "supply_min": 18.0,
    "runtime_good": 60,
    "starts_max": 10,
    "flow_min": 9.0,
    "runs": 10,
    "abort_share": 0,
    "runtime_per_start": 60,
    "starts_per_day": 5.0,
    "supply_target": 21.0,
    "flow": 12.0,
    "flow_minutes": 60,
}
BAD: dict[str, dict[str, Any]] = {
    DEW_POINT: {"dew_minutes": 10},
    NO_COOLING: {"idle_warm_days": 3},
    FLOW: {"flow": 8.9},
    CURVE: {"supply_target": 19.9},
    ABORTS: {"abort_share": 50, "runtime_per_start": 59},
    SHORT: {"runtime_per_start": 44},
    STARTS: {"starts_per_day": 10.5},
}


def hints(**changes: Any) -> list[Hint]:
    """Return the German hints for good values with some changes."""
    return cooling_hints(HintValues(**{**GOOD, **changes}), GERMAN)


def titles(**changes: Any) -> list[str]:
    """Return their titles."""
    return [hint["title"] for hint in hints(**changes)]


def everything(hint: Hint) -> str:
    """Return all texts of a hint."""
    return " ".join([hint["title"], hint["text"], *hint["steps"]])


# --- Without Home Assistant ----------------------------------------------------


def test_no_hint_while_everything_is_fine() -> None:
    """Good values and missing values give no hint."""
    assert titles() == []
    unknown = dict.fromkeys(
        ("abort_share", "runtime_per_start", "starts_per_day", "supply_target", "flow")
    )
    assert titles(**unknown) == []


@pytest.mark.parametrize(("title", "changes"), BAD.items())
def test_each_hint_alone(title: str, changes: dict[str, Any]) -> None:
    """Each one says what is wrong, what to do and in which menus."""
    (hint,) = hints(**changes)
    assert hint["title"] == title
    assert hint["text"]
    text = " ".join(hint["steps"])
    assert re.search(r"(\(|VVM 320: |F2040: )Menü \d", text)
    assert re.search(r"(S-Serie|VVM S320/S1155): Menü \d", text)
    # Times belong to the card with the schedule.
    assert "Uhr" not in everything(hint)


@pytest.mark.parametrize(
    "changes",
    [
        {"dew_minutes": 9.9},
        {"idle_warm_days": 2},
        {"flow": 9.0},
        {"flow": 5.0, "flow_minutes": 29},
        # 2 K above 18 °C, also with the rounding of a mean
        {"supply_target": 20.0},
        {"supply_target": 19.96},
        {"abort_share": 49, "runtime_per_start": 59},
        # Long runs that the schedule ends near the limit are fine.
        {"abort_share": 100, "runtime_per_start": 60},
        {"abort_share": 100, "runtime_per_start": 240},
        # Three quarters of the target, as for the schedule
        {"runtime_per_start": 45},
        {"starts_per_day": 10.0},
    ],
)
def test_thresholds(changes: dict[str, Any]) -> None:
    """Right at the threshold there is no hint yet."""
    assert titles(**changes) == []


def test_only_after_enough_runs() -> None:
    """With fewer than 10 runs nothing is rated, except where runs do not matter."""
    bad = {key: value for changes in BAD.values() for key, value in changes.items()}
    assert titles(**bad, runs=9) == [DEW_POINT, NO_COOLING]
    # Runs that end at the limit are short too, that is one hint and not two.
    assert titles(**bad) == [DEW_POINT, NO_COOLING, FLOW, CURVE, ABORTS]
    (hint,) = hints(abort_share=60, runtime_per_start=22)
    assert "im Mittel nur 22 Minuten. Dein Ziel sind 60." in hint["text"]


def test_targets_come_from_the_settings() -> None:
    """The owner's targets decide, not fixed numbers."""
    assert titles(runtime_per_start=44, runtime_good=45) == []
    assert titles(starts_per_day=10.5, starts_max=12) == []
    assert titles(flow=8.0, flow_min=7.0) == []
    assert titles(supply_target=20.0, supply_min=18.5) == [CURVE]
    (hint,) = hints(supply_target=20.0, supply_min=18.5)
    assert "Bei 18,5 °C schaltet" in hint["text"]
    assert "mindestens 20,5 °C" in hint["steps"][0]


@pytest.mark.parametrize("changes", [BAD[ABORTS], BAD[SHORT], BAD[STARTS]])
def test_never_against_the_card_with_the_schedule(changes: dict[str, Any]) -> None:
    """If the card says to check the curve first, the hints say so too."""
    (hint,) = hints(**changes, curve_first=True)
    assert "Kühlkurve" in hint["steps"][0]
    assert "Lass die Pausen, wie sie sind" in hint["steps"][1]
    (hint,) = hints(**changes)
    assert "Lass die Pausen" not in " ".join(hint["steps"])
    assert any("„Empfohlenes Zeitprogramm Kühlung“" in step for step in hint["steps"])
    # The word "higher" would be misleading: a higher number of the curve can mean
    # colder water.
    for step in hint["steps"]:
        assert "Kühlkurve höher" not in step


def test_the_curve_is_only_explained_once() -> None:
    """The second hint points to the first one."""
    first, second = hints(abort_share=70, runtime_per_start=50, supply_target=19.0)
    assert first["title"] == CURVE
    assert "Menü 1.9.1.2" in first["steps"][0]
    assert second["steps"][0] == "Stell zuerst die Kühlkurve ein, wie oben beschrieben."


@pytest.mark.parametrize(
    ("own", "wanted", "unwanted"),
    [(True, "1.9.7.2", "1.9.1.2"), (False, "1.9.1.2", "1.9.7.2")],
)
def test_the_curve_in_use_names_its_menu(own: bool, wanted: str, unwanted: str) -> None:
    """Curve 0 is the own one. With the number, only one menu is left."""
    (hint,) = hints(supply_target=19.0, own_curve=own)
    assert wanted in hint["steps"][0]
    assert unwanted not in hint["steps"][0]


def test_curve_above_the_limit() -> None:
    """If the target is fine but runs still end at the limit, warmer is the way."""
    (hint,) = hints(abort_share=70, runtime_per_start=50, supply_target=20.5)
    assert "etwas wärmer bleibt als jetzt" in hint["steps"][0]
    (hint,) = hints(abort_share=70, runtime_per_start=None, supply_target=None)
    assert "mindestens 20 °C" in hint["steps"][0]


def test_hints_in_english() -> None:
    """No German remains, and the same number of steps."""
    for changes in [*BAD.values(), {"abort_share": 60, "runtime_per_start": 20}]:
        for curve_first in (False, True):
            values = HintValues(**{**GOOD, **changes, "curve_first": curve_first})
            (german,), (english,) = (
                cooling_hints(values, texts) for texts in (GERMAN, ENGLISH)
            )
            assert len(german["steps"]) == len(english["steps"])
            assert_english(everything(english))


# --- In Home Assistant --------------------------------------------------------


def shown(hass: HomeAssistant, entry: MockConfigEntry) -> list[str]:
    """Return the titles of the hints on the sensor."""
    state = hass.states.get(entity_id(hass, entry, "binary_sensor", "cooling_view"))
    assert state is not None
    return [hint["title"] for hint in state.attributes["hints"]]


def fill(entry: MockConfigEntry, days: range, **sums: float) -> None:
    """Replace the sums of some days before today, and calculate again."""
    coordinator = entry.runtime_data
    today: date = dt_util.now().date()
    for offset in days:
        key = (today - timedelta(days=offset)).isoformat()
        coordinator._monitor.days[key] = Day(dict(sums))
    coordinator.async_refresh_data()


async def test_hints_on_the_overview(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Readings of several days lead to hints, in the block for cooling only."""
    config = await cooling_setup(hass, pump, entry)
    assert shown(hass, entry) == []
    # 12 runs of 20 minutes, 9 of them at the limit, with a target of 19 °C
    fill(
        entry,
        range(1, 4),
        cool_runs=4,
        cool_ends=4,
        cool_aborts=3,
        cool_runtime=4800,
        cool_target=19 * 4800,
        cool_target_s=4800,
    )
    await hass.async_block_till_done()
    assert shown(hass, entry) == [CURVE, ABORTS]
    view = hass.states.get(entity_id(hass, entry, "binary_sensor", "cooling_view"))
    assert view is not None
    assert view.attributes["has_hints"] == "on"

    (card,) = [
        card for card in page(config, 0, "on")[1]["cards"] if "has_hints" in str(card)
    ]
    assert card not in page(config, 0, "off")[1]["cards"]
    text = Template(card["content"], hass).async_render(parse_result=False)
    assert text.startswith(f"**💡 {CURVE}**\n\nDas Wasser soll")
    assert f"**💡 {ABORTS}**\n\n75 % der Kühlläufe" in text
    assert "\n- Stell die Kühlkurve so ein" in text
    assert text.endswith("Ändere immer nur einen Wert auf einmal.")

    # The schedule says to check the curve first: the hint follows it.
    entry.runtime_data._schedule.reason = Reason.EVERYWHERE
    entry.runtime_data.async_refresh_data()
    await hass.async_block_till_done()
    text = Template(card["content"], hass).async_render(parse_result=False)
    assert "Lass die Pausen, wie sie sind" in text

    # The traffic light only looks at heating.
    state = hass.states.get(entity_id(hass, entry, "sensor", "summary"))
    assert state is not None
    assert "Kühl" not in str(state.attributes["checks"])

    await change_options(hass, entry, language="en")
    english = async_build_dashboard(hass, entry)
    (card,) = [
        card for card in page(english, 0, "on")[1]["cards"] if "has_hints" in str(card)
    ]
    assert_english(Template(card["content"], hass).async_render(parse_result=False))


async def test_starts_per_day_leave_today_and_days_without_cooling_out(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The mean only covers full days on which the heat pump cooled."""
    register(hass)
    await setup(hass, entry)
    run = 3600.0
    fill(entry, range(2, 4), cool_runs=11, cool_ends=11, cool_runtime=11 * run)
    await hass.async_block_till_done()
    assert shown(hass, entry) == [STARTS]
    # Days before the window do not count.
    fill(entry, range(2, 4))
    fill(entry, range(7, 10), cool_runs=11, cool_ends=11, cool_runtime=11 * run)
    await hass.async_block_till_done()
    assert shown(hass, entry) == []


async def test_warm_but_no_cooling(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Three warm days without a run lead to a hint, any cooling removes it."""
    register(hass)
    hass.states.async_set(START_COOLING, "23.0")
    pump.set("nibe_avg", "23.0")
    await setup(hass, entry)
    await minutes(hass, freezer, 3)
    today = entry.runtime_data._monitor.days[dt_util.now().date().isoformat()]
    assert today.get("cool_warm_s") > 0
    counted = today.get("cool_warm_s")
    pump.set("nibe_avg", "22.9")
    await minutes(hass, freezer, 3)
    assert today.get("cool_warm_s") <= counted + 60

    six_hours = 6 * 3600.0
    fill(entry, range(1, 3), cool_warm_s=six_hours)
    fill(entry, range(3, 4), cool_warm_s=six_hours - 1)
    await hass.async_block_till_done()
    assert shown(hass, entry) == []
    fill(entry, range(3, 4), cool_warm_s=six_hours)
    await hass.async_block_till_done()
    assert shown(hass, entry) == [NO_COOLING]
    # The counter of the cooling energy also shows that it cooled.
    fill(entry, range(5, 6), cool_cold=3.0)
    await hass.async_block_till_done()
    assert shown(hass, entry) == []


async def test_detected_cooling_counts_without_a_reading_of_the_compressor(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The heat pump reports cooling, so it cannot be "warm, but no cooling"."""
    register(hass)
    for key, item in {**COOLING_DAY, "frequency": "unavailable"}.items():
        pump.set(key, item)
    await setup(hass, entry)
    fill(entry, range(1, 4), cool_warm_s=6 * 3600.0)
    await minutes(hass, freezer, 3)
    today = entry.runtime_data._monitor.days[dt_util.now().date().isoformat()]
    assert today.get("cool_runtime") == today.get("cool_runs") == 0
    assert today.get("cool_active_s") > 0
    assert shown(hass, entry) == []


async def test_dew_point_and_target_are_counted_while_it_cools(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Ten minutes too close to the dew point today, and only while cooling."""
    await cooling_setup(hass, pump, entry)
    pump.set("supply_actual", "17.0")
    await minutes(hass, freezer, 14)
    # 24 °C at 60 % give a dew point of 15.8 °C.
    assert shown(hass, entry) == [DEW_POINT]
    today = entry.runtime_data._monitor.days[dt_util.now().date().isoformat()]
    assert today.get("cool_target") == pytest.approx(20 * today.get("cool_target_s"))
    assert today.get("cool_target_s") >= 600
    seconds = today.get("cool_dew_s")

    for key, item in {
        "frequency": "0",
        "compressor_status": "20.0",
        "priority": "10.0",
    }.items():
        pump.set(key, item)
    await minutes(hass, freezer, 5)
    assert today.get("cool_dew_s") <= seconds + 60
    # It stays for the rest of the day.
    assert shown(hass, entry) == [DEW_POINT]


async def test_nothing_is_counted_or_shown_without_cooling(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Without the evaluation there are no hints, no sums and no repair hint."""
    register(hass)
    with_options(hass, entry, cooling="off", **DEW)
    for key, item in COOLING_DAY.items():
        pump.set(key, item)
    await setup(hass, entry)
    fill(entry, range(1, 5), cool_warm_s=36000.0)
    await minutes(hass, freezer, 5)
    assert entry.runtime_data.data.cooling_hints == []
    today = entry.runtime_data._monitor.days[dt_util.now().date().isoformat()]
    assert not [key for key in today.values if key.startswith("cool_")]
    assert not ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_DEW_SOURCE)
    assert pump.writes == []


# --- Repair hint for the dew point ---------------------------------------------


async def test_dew_sensor_turned_off_is_named(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A selected sensor that is turned off or gone is named under repairs."""
    registry = er.async_get(hass)
    humidity = registry.async_get_or_create(
        "sensor", "other", "humidity", suggested_object_id="bad_feuchte"
    ).entity_id
    assert humidity == DEW["humidity"]
    await cooling_setup(hass, pump, entry)
    issues = ir.async_get(hass)
    assert not issues.async_get_issue(DOMAIN, ISSUE_DEW_SOURCE)

    registry.async_update_entity(humidity, disabled_by=er.RegistryEntryDisabler.USER)
    hass.states.async_remove(humidity)
    await minutes(hass, freezer, 1)
    issue = issues.async_get_issue(DOMAIN, ISSUE_DEW_SOURCE)
    assert issue is not None
    assert issue.translation_placeholders == {
        "app": "myUplink",
        "entities": f"- `{humidity}`",
    }

    # The other one is gone as well: both are named.
    hass.states.async_remove(DEW["dew_room"])
    await minutes(hass, freezer, 1)
    issue = issues.async_get_issue(DOMAIN, ISSUE_DEW_SOURCE)
    assert issue is not None
    assert issue.translation_placeholders == {
        "app": "myUplink",
        "entities": f"- `{humidity}`\n- `{DEW['dew_room']}`",
    }

    # A sensor without a reading is not missing.
    registry.async_update_entity(humidity, disabled_by=None)
    hass.states.async_set(humidity, "unavailable")
    hass.states.async_set(DEW["dew_room"], "24")
    await minutes(hass, freezer, 1)
    assert not issues.async_get_issue(DOMAIN, ISSUE_DEW_SOURCE)

    # Cleared fields and a removed integration leave no hint behind.
    hass.states.async_remove(DEW["dew_room"])
    await minutes(hass, freezer, 1)
    assert issues.async_get_issue(DOMAIN, ISSUE_DEW_SOURCE)
    await change_options(hass, entry, humidity=None, dew_room=None)
    assert not issues.async_get_issue(DOMAIN, ISSUE_DEW_SOURCE)
    await change_options(hass, entry, **DEW)
    assert issues.async_get_issue(DOMAIN, ISSUE_DEW_SOURCE)
    await hass.config_entries.async_remove(entry.entry_id)
    assert not issues.async_get_issue(DOMAIN, ISSUE_DEW_SOURCE)
