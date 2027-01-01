"""The change log: what was changed, when and by whom."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.auth.const import GROUP_ID_ADMIN
from homeassistant.core import Context, HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.template import Template
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.nibe_gm.activity import (
    CHANGES_PER_DAY,
    LOG_SIZE,
    ROWS_SHOWN,
    ActivityLog,
    Actor,
    history_rows,
    plain,
)
from custom_components.nibe_gm.dashboard_cards import _with_macro
from custom_components.nibe_gm.dashboard_texts import CHANGES
from custom_components.nibe_gm.diagnostics import async_get_config_entry_diagnostics
from custom_components.nibe_gm.texts import ENGLISH, GERMAN, select_texts

from .conftest import START, HeatPump
from .test_control import entity_id, press, setup, switch

T0 = datetime(2026, 12, 16, 9, tzinfo=UTC)
FAN = "select.fan_speed"


def shown(hass: HomeAssistant, entry: MockConfigEntry) -> list[tuple[str, ...]]:
    """Return the rows without the time, the newest first."""
    state = hass.states.get(entity_id(hass, entry, "sensor", "change_log"))
    assert state is not None
    return [
        (row["what"], row["from"], row["to"], row["by"])
        for row in state.attributes["history"]
    ]


async def by_user(
    hass: HomeAssistant, entry: MockConfigEntry, service: str, key: str, **data: Any
) -> None:
    """Call an action like a person on the dashboard."""
    domain = service.split(".", maxsplit=1)[0]
    user = await hass.auth.async_create_user("Somebody", group_ids=[GROUP_ID_ADMIN])
    await hass.services.async_call(
        *service.split("."),
        {"entity_id": entity_id(hass, entry, domain, key), **data},
        blocking=True,
        context=Context(user_id=user.id),
    )
    await hass.async_block_till_done()


def heat_pump_setting(
    hass: HomeAssistant, name: str, parameter: str, state: str, domain: str = "select"
) -> str:
    """Create a setting of the heat pump as myUplink offers it."""
    cloud = hass.config_entries.async_entries("myuplink")
    if not cloud:
        cloud = [MockConfigEntry(domain="myuplink")]
        cloud[0].add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=cloud[0].entry_id, identifiers={("myuplink", "x")}
    )
    registry = er.async_get(hass)
    start = hass.states.get(START)
    if start is not None and registry.async_get(START) is None:
        hass.states.async_remove(START)
        registry.async_get_or_create(
            "number",
            "myuplink",
            "x-47206",
            suggested_object_id=START.split(".")[1],
            config_entry=cloud[0],
            device_id=device.id,
        )
        hass.states.async_set(START, start.state, start.attributes)
    item = registry.async_get_or_create(
        domain,
        "myuplink",
        f"x-{parameter}",
        original_name=name,
        config_entry=cloud[0],
        device_id=device.id,
    )
    hass.states.async_set(item.entity_id, state)
    return item.entity_id


def watch(hass: HomeAssistant, entry: MockConfigEntry, *entities: str) -> None:
    """Select entities for the change log."""
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "log_entities": list(entities)}
    )


async def test_switch_and_pause(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """On, off and the pause are listed, also a pause that ends by itself."""
    coordinator = await setup(hass, entry)
    # What applies after the setup is no change.
    assert shown(hass, entry) == []
    await by_user(hass, entry, "switch.turn_on", "automation")
    await by_user(hass, entry, "select.select_option", "pause", option="1_day")
    freezer.tick(timedelta(days=1, minutes=1))
    coordinator._async_tick(dt_util.utcnow())
    assert shown(hass, entry) == [
        ("Automatik pausieren", "1 Tag", "aus", "🤖 von selbst"),
        ("Automatik pausieren", "aus", "1 Tag", "👤 von Hand"),
        ("Automatik", "aus", "an", "👤 von Hand"),
    ]
    # Turning on what is on already changes nothing.
    await by_user(hass, entry, "switch.turn_on", "automation")
    assert len(shown(hass, entry)) == 3
    assert pump.writes == []


async def test_writes_name_check_now(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The start value is in the same list, own writes and those from outside."""
    coordinator = await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    freezer.tick(60)
    await press(hass, entry)
    assert pump.writes == [-220]
    freezer.tick(timedelta(hours=1))
    pump.set("start_value", -400.0)
    coordinator._async_tick(dt_util.utcnow())
    name = "Startwert Wärmepumpe"
    assert shown(hass, entry)[:2] == [
        (name, "-220 GM", "-400 GM", "✋ von außen, außen 0,0 °C"),
        (name, "-300 GM", "-220 GM", "✅ Jetzt prüfen, außen 0,0 °C"),
    ]


async def test_script_behind_a_new_start_value(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A script that sets the start value is named, but not in the diagnostics."""
    coordinator = await setup(hass, entry)
    freezer.tick(60)
    coordinator._async_tick(dt_util.utcnow())
    assert await async_setup_component(
        hass,
        "script",
        {
            "script": {
                "night": {"alias": "Night", "sequence": [{"event": "night_begins"}]}
            }
        },
    )
    await hass.services.async_call("script", "night", blocking=True)
    script = hass.states.get("script.night")
    old = hass.states.get(START)
    assert script is not None
    assert old is not None
    hass.states.async_set(START, "-400", old.attributes, context=script.context)
    freezer.tick(60)
    coordinator._async_tick(dt_util.utcnow())
    assert shown(hass, entry) == [
        ("Startwert Wärmepumpe", "-300 GM", "-400 GM", "⚙️ Night, außen 0,0 °C")
    ]
    assert "Night" not in str(await async_get_config_entry_diagnostics(hass, entry))
    # The name survives a restart.
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert shown(hass, entry)[0][3].startswith("⚙️ Night")
    assert pump.writes == []


async def test_automation_behind_a_change(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """An automation is named, also if somebody started it by hand."""
    await setup(hass, entry)
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": {
                "alias": "Winter | <b>x</b>",
                "trigger": {"platform": "event", "event_type": "cold"},
                "action": {
                    "action": "switch.turn_on",
                    "target": {
                        "entity_id": entity_id(hass, entry, "switch", "automation")
                    },
                },
            }
        },
    )
    hass.bus.async_fire("cold", context=Context(user_id="somebody"))
    await hass.async_block_till_done()
    # The name comes from outside, so it cannot break the table.
    assert shown(hass, entry) == [("Automatik", "aus", "an", "⚙️ Winter b x /b")]


async def test_form_is_noticed_after_the_reload(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """A form changes the same settings as the sliders."""
    await setup(hass, entry)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "stages"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "stage_warm": -310,
            "stage_mild": -220,
            "stage_cold": -150,
            "t_high": 5.0,
            "t_low": -3.0,
            "hysteresis": 0.75,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert shown(hass, entry)[0] == (
        "Startwert mild",
        "-300 GM",
        "-310 GM",
        "📝 Formular",
    )
    assert pump.writes == []


async def test_end_of_a_long_run_and_a_listener(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A run keeps its name while it waits. Who only listens is not named."""
    fan = heat_pump_setting(hass, "Lüftung", "50221", "Normal")
    coordinator = await setup(hass, entry)

    def report(value: str) -> None:
        """Report a change like myUplink, later and without a context."""
        freezer.tick(60)
        hass.states.async_set(fan, value, context=Context())
        coordinator._async_tick(dt_util.utcnow())

    hass.services.async_register("select", "select_option", lambda call: None)

    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": {
                "alias": "Tell me",
                "trigger": {"platform": "state", "entity_id": fan},
                "action": {"event": "told"},
            }
        },
    )
    # A script with a wait in the middle, started by a person
    run = Context(user_id="somebody")
    hass.bus.async_fire("script_started", {"name": "Boost"}, context=run)

    async def command(option: str, context: Context) -> None:
        """Set the ventilation."""
        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": fan, "option": option},
            blocking=True,
            context=context,
        )

    await command("Speed 4", run)
    report("Speed 4")
    await hass.async_block_till_done()
    freezer.tick(timedelta(minutes=30))
    await command("Normal", run)
    report("Normal")
    await hass.async_block_till_done()
    # In the app, right after the automation that only listens has run
    report("Speed 1")
    # By hand in Home Assistant, but reported without the user
    user = await hass.auth.async_create_user("Somebody", group_ids=[GROUP_ID_ADMIN])
    await command("Normal", Context(user_id=user.id))
    # A broken command is refused by Home Assistant and changes nothing.
    hass.bus.async_fire(
        "call_service",
        {"domain": "select", "service": "x", "service_data": {"entity_id": [{}]}},
    )
    await hass.async_block_till_done()
    report("Normal")
    assert [row[2:] for row in shown(hass, entry)] == [
        ("Normal", "👤 von Hand"),
        ("Speed 1", "✋ von außen"),
        ("Normal", "⚙️ Boost"),
        ("Speed 4", "⚙️ Boost"),
    ]


async def test_form_ends_a_comparison(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """A comparison that no longer fits after the form does not end by itself."""
    coordinator = await setup(hass, entry)
    await by_user(hass, entry, "select.select_option", "compare", option="transition")
    assert coordinator._comparison is not None
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "stage_mild": -230}
    )
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert {row[3] for row in shown(hass, entry)[:2]} == {"📝 Formular"}


@pytest.mark.parametrize("minutes", [2, 20])
async def test_ventilation_changed_by_an_automation(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    minutes: int,
) -> None:
    """MyUplink reports a change later, without saying who made it."""
    fan = heat_pump_setting(hass, "Lüftung", "50221", "Normal")
    # These move all the time or have their own entries.
    heat_pump_setting(hass, "degree minutes", "40940", "-100", "number")
    heat_pump_setting(hass, "degree minutes 16 bit", "43005", "-100", "number")
    coordinator = await setup(hass, entry)
    assert coordinator._watched() == {fan: "Lüftung"}
    called = []
    hass.services.async_register("select", "select_option", called.append)
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": {
                "alias": "Lüftungsstopp",
                "trigger": {"platform": "event", "event_type": "warm"},
                "action": {
                    "action": "select.select_option",
                    "target": {"entity_id": fan},
                    "data": {"option": "Speed 1"},
                },
            }
        },
    )
    hass.bus.async_fire("warm")
    await hass.async_block_till_done()
    assert called
    freezer.tick(timedelta(minutes=minutes))
    # An outage in between is no change.
    hass.states.async_set(fan, "unavailable")
    coordinator._async_tick(dt_util.utcnow())
    hass.states.async_set(fan, "Speed 1")
    coordinator._async_tick(dt_util.utcnow())
    by = "⚙️ Lüftungsstopp" if minutes == 2 else "✋ von außen"
    assert shown(hass, entry) == [("Lüftung", "Normal", "Speed 1", by)]
    assert pump.writes == []


async def test_change_while_home_assistant_was_off(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The log survives a restart and notices what happened in between."""
    hass.states.async_set(FAN, "Normal")
    watch(hass, entry, FAN)
    await setup(hass, entry)
    await by_user(hass, entry, "switch.turn_on", "automation")
    assert await hass.config_entries.async_unload(entry.entry_id)
    hass.states.async_set(FAN, "Speed 2")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert [row[2] for row in shown(hass, entry)] == ["Speed 2", "an"]

    # No longer selected: what happened stays in the log, but nothing is added.
    watch(hass, entry)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    hass.states.async_set(FAN, "Normal")
    entry.runtime_data._async_tick(dt_util.utcnow())
    assert len(shown(hass, entry)) == 2


async def test_change_in_the_app(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Every setting of the heat pump counts, without selecting anything."""
    coordinator = await setup(hass, entry)
    # Turned on later, while the integration already runs
    stop = heat_pump_setting(hass, "stop heating", "47375", "11.0", "number")
    coordinator._async_tick(dt_util.utcnow())
    assert shown(hass, entry) == []
    hass.states.async_set(stop, "13.0", {"unit_of_measurement": "°C"})
    coordinator._async_tick(dt_util.utcnow())
    assert shown(hass, entry) == [("stop heating", "11 °C", "13 °C", "✋ von außen")]
    assert pump.writes == []


def test_a_restless_value_is_no_setting() -> None:
    """It must not push everything else out of the log."""
    log = ActivityLog(seen={"number.x": "0"})
    for minute in range(1, 60):
        now = T0 + timedelta(minutes=minute)
        log.note(now, {"number.x": str(minute)}, Actor.OUTSIDE)
    assert len(log.entries) == CHANGES_PER_DAY
    log.note(T0 + timedelta(days=2), {"number.x": "x"}, Actor.OUTSIDE)
    assert len(log.entries) == CHANGES_PER_DAY + 1


@pytest.mark.parametrize("actors", [(Actor.USER,), (Actor.USER, Actor.AUTOMATION)])
def test_a_restless_setting_keeps_the_other_changes(actors: tuple[Actor, ...]) -> None:
    """Nobody can push the changes of others out of the log with a switch."""
    log = ActivityLog(seen={"t_low": 2.0, "enabled": True, "lock_hours": 24})
    log.note(T0, {"enabled": False}, Actor.FORM)
    log.note(T0, {"t_low": 3.0}, Actor.USER)
    for number in range(1, LOG_SIZE * 2):
        now = T0 + timedelta(minutes=2 * number)
        actor = actors[number % len(actors)]
        log.note(now, {"enabled": number % 2 == 1, "lock_hours": number}, actor)
    assert [item["key"] for item in log.entries[:2]] == ["enabled", "t_low"]
    assert log.entries[0]["actor"] is Actor.FORM
    assert len(log.entries) <= 2 * CHANGES_PER_DAY * len(actors) + 2
    # The list still ends with what is set now.
    for key in ("enabled", "lock_hours"):
        newest = [item for item in log.entries if item["key"] == key][-1]
        assert newest["to"] == log.seen[key]


async def test_selection_in_the_form(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The field is saved, can be cleared, and follows a new entity ID."""
    registry = er.async_get(hass)
    item = registry.async_get_or_create(
        "select", "myuplink", "x-fan", suggested_object_id="fan_speed"
    )
    hass.states.async_set(item.entity_id, "Normal")
    await setup(hass, entry)
    for given in ({"log_entities": [FAN]}, {}):
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": "extras"}
        )
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            {
                "pump_type": "air_water",
                "evaluate_zones": True,
                "forecast_hours": 12,
                **given,
            },
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
        assert entry.options["log_entities"] == given.get("log_entities", [])
        if given:
            registry.async_update_entity(FAN, new_entity_id="select.speed")
            await hass.async_block_till_done()
            assert entry.options["log_entities"] == ["select.speed"]


async def test_diagnostics_without_names(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Names of automations stay out of a bug report."""
    await setup(hass, entry)
    await by_user(hass, entry, "switch.turn_on", "automation")
    result = await async_get_config_entry_diagnostics(hass, entry)
    assert result["data"]["monitoring"]["history"] == "**REDACTED**"


def test_moving_a_slider_is_one_change() -> None:
    """Several steps in a row become one, and back to the start none."""
    log = ActivityLog(seen={"t_low": 2.0})
    for minute, value in ((0, 2.5), (1, 3.0), (2, 3.5)):
        log.note(T0 + timedelta(minutes=minute), {"t_low": value}, Actor.USER)
    (entry,) = log.entries
    assert (entry["from"], entry["to"]) == (2.0, 3.5)
    log.note(T0 + timedelta(minutes=3), {"t_low": 2.0}, Actor.USER)
    assert log.entries == []
    log.note(T0 + timedelta(minutes=4), {"t_low": 4.0}, Actor.USER)
    log.note(T0 + timedelta(minutes=10), {"t_low": 5.0}, Actor.USER)
    log.note(T0 + timedelta(minutes=11), {"t_low": 6.0}, Actor.FORM)
    assert len(log.entries) == 3


def test_log_has_a_limit_and_survives_damage() -> None:
    """Old entries go, damaged ones are left out."""
    log = ActivityLog(seen={"enabled": False})
    for hour in range(0, 3 * (LOG_SIZE + 5), 3):
        now = T0 + timedelta(hours=hour)
        log.note(now, {"enabled": hour % 2 == 0}, Actor.USER)
    assert len(log.entries) == LOG_SIZE
    stored = log.as_dict()
    assert ActivityLog.from_dict(stored).entries == log.entries
    good = stored["entries"][0]
    broken = [
        {**good, "time": "x"},
        {**good, "actor": "nobody"},
        {**good, "key": 5},
        {**good, "by": 5},
        {**good, "to": float("nan")},
        {**good, "to": None},
        "x",
    ]
    data = {"entries": [good, *broken], "seen": {"pause": "off", "t_low": None}}
    restored = ActivityLog.from_dict(data)
    assert restored.entries == [good]
    assert restored.seen == {"pause": "off"}


@pytest.mark.parametrize("language", ["de", "en"])
async def test_table(hass: HomeAssistant, language: str) -> None:
    """Every row has three cells, also with odd texts from outside."""
    log = ActivityLog(seen={"stage_mild": -220, "number.x": "1", "enabled": False})
    log.note(T0, {"stage_mild": -230.0}, Actor.USER)
    log.note(
        T0,
        {"number.x": "2 | [a](b)"},
        Actor.AUTOMATION,
        by="{{ x }}\n**y**",
        name="A|B",
        unit="l/h",
    )
    changes = [
        {
            "time": (T0 + timedelta(minutes=1)).isoformat(),
            "from": -300,
            "to": -220,
            "outdoor": 1.5,
            "forecast": True,
            "expected": -2.0,
            "result": "not_confirmed",
        }
    ]
    texts = select_texts({"language": language}, "en")
    rows = history_rows(log.entries, changes, texts)
    assert rows[0]["by"].startswith("❗")
    assert ("-2,0 °C" if language == "de" else "-2.0 °C") in rows[0]["by"]
    hass.states.async_set("sensor.log", "x", {"history": rows})
    card = _with_macro("sensor.log", CHANGES, texts)
    assert card is not None
    text = Template(card["content"], hass).async_render(parse_result=False)
    lines = [line for line in text.splitlines() if line.startswith("|")]
    assert len(lines) == 5
    assert {line.count("|") for line in lines} == {4}
    assert "[[" not in text
    assert "<<" not in text


def test_plain_text() -> None:
    """Long and formatted texts are tamed."""
    assert plain("a|b <i>*c*") == "a b i c"
    assert len(plain("x" * 200)) == 60


def test_every_setting_has_a_name() -> None:
    """No key is shown as it is."""
    log = ActivityLog(seen={"compare": "off", "use_forecast": False})
    log.note(T0, {"compare": "mild", "use_forecast": True}, Actor.USER)
    for texts in (GERMAN, ENGLISH):
        for row in history_rows(log.entries, [], texts):
            assert "_" not in row["what"]
            assert row["what"] != "compare"


def test_nobody_hides_changes_with_many_others() -> None:
    """Toggling everything leaves room for others and for an own change before."""
    log = ActivityLog(
        seen={"t_low": 2.0, "enabled": True, "pause": "off", "compare": "off"}
        | {"use_forecast": False, "lock_hours": 24}
    )
    log.note(T0, {"lock_hours": 20}, Actor.AUTOMATION, by="Night")
    log.note(T0 + timedelta(minutes=1), {"t_low": 3.0}, Actor.USER)
    write = {
        "time": (T0 + timedelta(minutes=2)).isoformat(),
        "from": -300,
        "to": -220,
        "outdoor": None,
        "forecast": False,
        "result": "changed",
    }
    for number in range(40):
        now = T0 + timedelta(minutes=10, seconds=number)
        on = number % 2 == 1
        log.note(
            now,
            {
                "enabled": on,
                "use_forecast": not on,
                "pause": "off" if on else "1_day",
                "compare": "off" if on else "mild",
            },
            Actor.USER,
        )
    rows = history_rows(log.entries, [write], ENGLISH)
    assert len(rows) == ROWS_SHOWN
    names = [row["what"] for row in rows[-3:]]
    assert names == ["Start value heat pump", "Threshold cold", "Lock"]
    assert [row["time"] for row in rows] == sorted(
        (row["time"] for row in rows), reverse=True
    )


@pytest.mark.parametrize("hour", [9, 23])
def test_midnight_gives_no_second_chance(hour: int) -> None:
    """Many changes before and after midnight hide nothing either."""
    start = T0.replace(hour=hour, minute=50)
    log = ActivityLog(
        seen={"lock_hours": 24, **{f"switch.{n}": "off" for n in range(10)}}
    )
    log.note(start - timedelta(hours=3), {"lock_hours": 20}, Actor.FORM)
    for number in range(10):
        moment = start + timedelta(minutes=number * 2)
        values = {f"switch.{n}": str(number) for n in range(10)}
        log.note(moment, values, Actor.USER)
    rows = history_rows(log.entries, [], ENGLISH)
    assert len(rows) == ROWS_SHOWN
    assert rows[-1]["what"] == "Lock"


def test_the_newest_changes_are_shown_as_long_as_nobody_floods() -> None:
    """On normal days, the list is simply the newest changes."""
    log = ActivityLog(seen={"enabled": False})
    for hour in range(0, 300, 3):
        now = T0 + timedelta(hours=hour)
        log.note(now, {"enabled": hour % 2 == 0}, Actor.USER)
    rows = history_rows(log.entries, [], GERMAN)
    newest = [item["time"] for item in reversed(log.entries)][:ROWS_SHOWN]
    assert [row["time"] for row in rows] == newest


def test_one_sender_never_fills_the_whole_list() -> None:
    """Over many days, the changes of others stay stored as well."""
    log = ActivityLog(seen={"t_low": 2.0, **{f"switch.{n}": "off" for n in range(9)}})
    log.note(T0, {"t_low": 3.0}, Actor.FORM)
    for hour in range(24 * 10):
        values = {f"switch.{n}": str(hour) for n in range(9)}
        log.note(T0 + timedelta(hours=hour), values, Actor.USER)
    assert len(log.entries) <= LOG_SIZE
    assert log.entries[0]["key"] == "t_low"


def test_one_sender_does_not_use_up_the_changes_of_others() -> None:
    """The limit of an entity counts for everybody separately."""
    log = ActivityLog(seen={"switch.pump": "0"})
    for number in range(1, 50):
        now = T0 + timedelta(minutes=number)
        log.note(now, {"switch.pump": str(number)}, Actor.USER)
    log.note(T0 + timedelta(hours=2), {"switch.pump": "x"}, Actor.OUTSIDE)
    assert log.entries[-1]["actor"] is Actor.OUTSIDE


def test_texts_from_outside_are_kept_short() -> None:
    """A name of several megabytes is neither stored nor looked at again."""
    log = ActivityLog(seen={"number.x": "1"})
    long = "x" * 1_000_000
    log.note(T0, {"number.x": "2"}, Actor.AUTOMATION, by=long, name=long, unit=long)
    (entry,) = log.entries
    assert {len(entry[key]) for key in ("by", "name", "unit")} == {60}
    # Stored by an older version
    old = {**entry, "by": long, "name": long, "unit": None}
    (restored,) = ActivityLog.from_dict({"entries": [old], "seen": {}}).entries
    assert (len(restored["by"]), len(restored["name"])) == (60, 60)


@pytest.mark.parametrize(
    "text",
    [
        "see https://evil.example/fix",
        "HTTP://evil.example",
        "WWW.evil.example",
        "xwww.evil.example",
        "ftp://evil.example",
        "me@evil.example",
        "http:\\//evil.example",
    ],
)
def test_no_address_becomes_a_link(text: str) -> None:
    """The table would show a web or mail address as a link."""
    shown = plain(text).lower()
    assert "evil.example" in shown
    assert not {item for item in ("://", "www.", "@") if item in shown}


async def test_choosing_the_same_again_is_listed(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A pause that lasts longer, and a comparison that begins anew."""
    coordinator = await setup(hass, entry)
    for key, option in (("pause", "30_days"), ("compare", "transition")):
        for _ in range(2):
            freezer.tick(3600)
            await by_user(hass, entry, "select.select_option", key, option=option)
    assert coordinator.paused_until == dt_util.utcnow() - timedelta(
        hours=2
    ) + timedelta(days=30)
    hand = "👤 von Hand"
    assert shown(hass, entry) == [
        ("Vergleich", "Übergang", "Übergang, neu begonnen", hand),
        ("Vergleich", "aus", "Übergang", hand),
        ("Automatik pausieren", "30 Tage", "30 Tage, neu begonnen", hand),
        ("Automatik pausieren", "aus", "30 Tage", hand),
    ]


def test_several_senders_together_hide_nothing() -> None:
    """Two busy senders, also over days, leave the changes of others in the list."""
    log = ActivityLog(
        seen={"lock_hours": 24, **{f"switch.{n}": "off" for n in range(20)}}
    )
    log.note(T0, {"lock_hours": 20}, Actor.FORM)
    for number in range(40):
        moment = T0 + timedelta(hours=1 + number)
        for actor, by in ((Actor.USER, None), (Actor.AUTOMATION, "Night")):
            values = {f"switch.{n}": f"{actor}{number}" for n in range(20)}
            log.note(moment, values, actor, by=by)
    assert len(log.entries) == LOG_SIZE
    assert log.entries[0]["key"] == "lock_hours"
    rows = history_rows(log.entries, [], ENGLISH)
    assert len(rows) == ROWS_SHOWN
    assert rows[-1]["what"] == "Lock"


def test_the_newest_change_is_never_missing() -> None:
    """Many older changes of other settings do not hide the one of today."""
    log = ActivityLog(
        seen={"select.fan": "1", **dict.fromkeys(("t_low", "t_high"), 1.0)}
    )
    for day in range(40):
        key = ("t_low", "t_high")[day % 2]
        log.note(T0 + timedelta(days=day), {key: 2.0 + day}, Actor.USER)
    log.note(T0 + timedelta(days=45), {"select.fan": "2"}, Actor.USER, name="Fan")
    rows = history_rows(log.entries, [], ENGLISH)
    assert len(rows) == ROWS_SHOWN
    assert [row["time"] for row in rows[:10]] == [
        item["time"] for item in reversed(log.entries[-10:])
    ]
    assert rows[0]["what"] == "Fan"
