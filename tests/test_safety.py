"""Write protection, push messages, change log and long-term monitoring."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import logging

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.util import dt as dt_util

from custom_components.nibe_gm.coordinator import NibeGmCoordinator
from custom_components.nibe_gm.coordinator_messages import ALERT_GAP_MAX
from custom_components.nibe_gm.monitor import HEATING, HOT_WATER, Day, Monitor
from custom_components.nibe_gm.ratings import Values, checks

from .conftest import HeatPump
from .test_control import entity_id, press, setup, switch, value

ALARM = "binary_sensor.wp_alarm"
BLOCK = "input_boolean.evu_sperre"
TOP = "sensor.wp_bt7"
ADD_HEAT = "sensor.wp_add_heat"


def notifications(hass: HomeAssistant) -> list[ServiceCall]:
    """Collect the push messages of the integration."""
    calls: list[ServiceCall] = []

    async def record(call: ServiceCall) -> None:
        calls.append(call)

    hass.services.async_register("notify", "test", record)
    return calls


async def minutes(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, count: int
) -> None:
    """Let minutes pass, minute by minute."""
    for _ in range(count):
        freezer.tick(60)
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.parametrize(
    ("entity", "state", "result"),
    [(ALARM, "on", "alarm"), (BLOCK, "on", "blocked")],
)
async def test_no_write_on_alarm_or_lock(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    entity: str,
    state: str,
    result: str,
) -> None:
    """An alarm or a utility lock stops the write, the target stays visible."""
    hass.states.async_set(ALARM, "off")
    hass.states.async_set(BLOCK, "off")
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "alarm": ALARM, "block": BLOCK}
    )
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    hass.states.async_set(entity, state)
    await press(hass, entry)
    assert pump.writes == []
    assert value(hass, entry, "last_result") == result
    assert value(hass, entry, "target") == "-220"
    assert value(hass, entry, "summary") != "good"

    hass.states.async_set(entity, "off")
    await press(hass, entry)
    assert pump.writes == [-220]


async def test_no_write_with_old_readings(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Readings that stopped coming block the write, even when online."""
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    freezer.tick(timedelta(minutes=31))
    await press(hass, entry)
    assert pump.writes == []
    assert value(hass, entry, "last_result") == "stale"
    assert value(hass, entry, "data_age") == "30"

    pump.poll()
    await press(hass, entry)
    assert pump.writes == [-220]


async def test_alerts(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Each push message comes once per event and only after its delay."""
    calls = notifications(hass)
    hass.states.async_set(ALARM, "off")
    hass.states.async_set(TOP, "45", {"unit_of_measurement": "°C"})
    hass.states.async_set(ADD_HEAT, "0", {"unit_of_measurement": "kW"})
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            "alarm": ALARM,
            "hot_water_top": TOP,
            "add_heat": ADD_HEAT,
            "notify_actions": [
                {
                    "action": "notify.test",
                    "data": {
                        "title": "{{ nachricht_titel }}",
                        "message": "{{ nachricht_text }}",
                    },
                }
            ],
        },
    )
    await setup(hass, entry)

    hass.states.async_set(ALARM, "on")
    await minutes(hass, freezer, 4)
    assert calls == []
    await minutes(hass, freezer, 2)
    assert [call.data["title"] for call in calls] == ["❗ Nibe: Alarm der Wärmepumpe"]
    await minutes(hass, freezer, 10)
    assert len(calls) == 1
    hass.states.async_set(ALARM, "off")
    await minutes(hass, freezer, 1)
    assert calls[-1].data["title"] == "✅ Nibe: Alarm beendet"

    # The heater while heating: warn after 15 minutes.
    pump.set("priority", 30)
    hass.states.async_set(ADD_HEAT, "3", {"unit_of_measurement": "kW"})
    await minutes(hass, freezer, 16)
    assert calls[-1].data["title"] == "⚠️ Nibe: Heizstab läuft"
    hass.states.async_set(ADD_HEAT, "0", {"unit_of_measurement": "kW"})

    # During hot water without BT6 every run counts as legionella protection.
    pump.set("priority", 20)
    hass.states.async_set(ADD_HEAT, "3", {"unit_of_measurement": "kW"})
    count = len(calls)
    await minutes(hass, freezer, 20)
    assert len(calls) == count

    hass.states.async_set(TOP, "35", {"unit_of_measurement": "°C"})
    await minutes(hass, freezer, 121)
    assert calls[-1].data["title"] == "🚿 Nibe: Warmwasser zu kalt"


NOTIFY = [
    {
        "action": "notify.test",
        "data": {"title": "{{ title }}", "message": "{{ message }}"},
    }
]


async def alert_setup(hass: HomeAssistant, entry: MockConfigEntry) -> list[ServiceCall]:
    """Set up with a sensor for the alarm and one for the hot water."""
    calls = notifications(hass)
    hass.states.async_set(ALARM, "off")
    hass.states.async_set(TOP, "45", {"unit_of_measurement": "°C"})
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            "alarm": ALARM,
            "hot_water_top": TOP,
            "notify_actions": NOTIFY,
        },
    )
    await setup(hass, entry)
    return calls


async def test_no_all_clear_without_a_reading(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A sensor that is gone for a moment does not end an alarm."""
    calls = await alert_setup(hass, entry)
    hass.states.async_set(ALARM, "on")
    await minutes(hass, freezer, 6)
    assert [call.data["title"] for call in calls] == ["❗ Nibe: Alarm der Wärmepumpe"]
    hass.states.async_set(ALARM, "unavailable")
    await minutes(hass, freezer, 3)
    hass.states.async_set(ALARM, "on")
    await minutes(hass, freezer, 10)
    # Neither an all-clear nor the same alarm a second time
    assert len(calls) == 1
    hass.states.async_set(ALARM, "off")
    await minutes(hass, freezer, 1)
    assert calls[-1].data["title"] == "✅ Nibe: Alarm beendet"
    assert len(calls) == 2


async def test_short_outages_do_not_restart_the_wait(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Hot water that is too cold is reported, also with a gap every hour."""
    calls = await alert_setup(hass, entry)
    cold = {"unit_of_measurement": "°C"}
    for _ in range(3):
        hass.states.async_set(TOP, "35", cold)
        await minutes(hass, freezer, 59)
        hass.states.async_set(TOP, "unavailable", cold)
        await minutes(hass, freezer, 1)
    hass.states.async_set(TOP, "35", cold)
    await minutes(hass, freezer, 1)
    assert [call.data["title"] for call in calls] == ["🚿 Nibe: Warmwasser zu kalt"]
    # Warm again: the wait starts again the next time.
    hass.states.async_set(TOP, "45", cold)
    await minutes(hass, freezer, 1)
    hass.states.async_set(TOP, "35", cold)
    await minutes(hass, freezer, 60)
    assert len(calls) == 1


async def test_alerts_survive_a_restart(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A running alarm is not reported again, and its end is still reported."""
    calls = await alert_setup(hass, entry)
    hass.states.async_set(ALARM, "on")
    await minutes(hass, freezer, 6)
    assert len(calls) == 1
    assert await hass.config_entries.async_unload(entry.entry_id)
    await setup(hass, entry)
    await minutes(hass, freezer, 10)
    assert len(calls) == 1
    # It ends while Home Assistant is down.
    assert await hass.config_entries.async_unload(entry.entry_id)
    hass.states.async_set(ALARM, "off")
    await setup(hass, entry)
    await minutes(hass, freezer, 1)
    assert [call.data["title"] for call in calls][1:] == ["✅ Nibe: Alarm beendet"]


async def test_no_all_clear_for_a_message_that_was_turned_off(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Turning the message off during an alarm does not report its end."""
    calls = await alert_setup(hass, entry)
    hass.states.async_set(ALARM, "on")
    await minutes(hass, freezer, 6)
    assert await hass.config_entries.async_unload(entry.entry_id)
    alerts = [name for name in entry.options["alerts"] if name != "alarm"]
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "alerts": alerts}
    )
    await setup(hass, entry)
    await minutes(hass, freezer, 3)
    assert len(calls) == 1
    assert "alarm" not in entry.runtime_data._alerts_sent


async def test_a_wait_starts_again_after_a_long_gap(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A message must not claim hours that nobody has seen."""
    calls = await alert_setup(hass, entry)
    cold = {"unit_of_measurement": "°C"}
    hass.states.async_set(TOP, "35", cold)
    await minutes(hass, freezer, 5)
    hass.states.async_set(TOP, "unavailable", cold)
    await minutes(hass, freezer, 150)
    hass.states.async_set(TOP, "35", cold)
    await minutes(hass, freezer, 5)
    assert calls == []
    # The same after a long break: the wait has not led to a message yet.
    assert "hot_water_cold" in entry.runtime_data._alert_since
    assert await hass.config_entries.async_unload(entry.entry_id)
    freezer.tick(ALERT_GAP_MAX + timedelta(minutes=1))
    await setup(hass, entry)
    assert "hot_water_cold" not in entry.runtime_data._alert_since
    await minutes(hass, freezer, 121)
    assert [call.data["title"] for call in calls] == ["🚿 Nibe: Warmwasser zu kalt"]


def test_damaged_alerts_are_left_out(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """Stored messages are checked like everything else from the storage."""
    entry.add_to_hass(hass)
    coordinator = NibeGmCoordinator(hass, entry)
    coordinator._restore_alerts("nothing")
    coordinator._restore_alerts(
        {
            "since": {"alarm": "2026-12-01T10:00:00+00:00", "stale": 5, "x": "y"},
            "sent": ["alarm", "unknown", 7],
        }
    )
    assert list(coordinator._alert_since) == ["alarm"]
    assert coordinator._alerts_sent == {"alarm"}
    coordinator._restore_alerts({"since": {"alarm": 5}, "sent": ["alarm"]})
    coordinator._restore_alerts({"since": [], "sent": "alarm"})
    assert coordinator._alerts_sent == set()


async def test_alerts_without_optional_sensors(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Push messages also work without hot water sensor and degree minutes.

    Their texts are put together on every look. A missing reading must not
    stop the alarm message or the update every minute.
    """
    calls = notifications(hass)
    hass.states.async_set(ALARM, "off")
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            "alarm": ALARM,
            "notify_actions": [{"action": "notify.test"}],
        },
    )
    await setup(hass, entry)
    pump.set("degree_minutes", "unavailable")

    hass.states.async_set(ALARM, "on")
    await minutes(hass, freezer, 6)
    assert len(calls) == 1
    # The update every minute went through: the age of the readings stays small.
    assert int(value(hass, entry, "data_age")) <= 1


async def test_offline_is_logged_once(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Going offline and coming back each give one line in the log."""
    caplog.set_level(logging.INFO, logger="custom_components.nibe_gm")

    def logged(text: str) -> int:
        """Count the lines of the integration that contain the text."""
        return sum(
            text in record.getMessage()
            for record in caplog.records
            if record.name.startswith("custom_components.nibe_gm")
        )

    await setup(hass, entry)
    await minutes(hass, freezer, 3)
    assert logged("offline") == 0

    pump.set("connectivity", "off")
    await minutes(hass, freezer, 5)
    assert logged("offline") == 1
    assert logged("readings again") == 0

    pump.set("connectivity", "on")
    await minutes(hass, freezer, 5)
    assert logged("offline") == 1
    assert logged("readings again") == 1


async def test_change_log(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """Every write is logged with its result, newest first."""
    await setup(hass, entry)
    await switch(hass, entry, "turn_on")
    await press(hass, entry)
    state = hass.states.get(entity_id(hass, entry, "sensor", "change_log"))
    assert state is not None
    (change,) = state.attributes["changes"]
    assert change["from"] == -300
    assert change["to"] == -220
    assert change["result"] == "changed"
    assert change["forecast"] is False


@pytest.mark.parametrize(
    ("priorities", "charges"),
    [
        # An outage during a charge: still the same charge
        ([30, 20, 20, None, None, 20, 20], 1),
        # The charge began during the outage
        ([30, 30, None, 20, 20], 1),
        # The charge ended during the outage, a new one follows later
        ([30, 20, None, 30, 20], 2),
        # A real break between two charges, without an outage
        ([30, 20, 10, 20], 2),
        # Unknown since the start: nobody knows when this charge began
        ([None, None, 20, 20], 0),
    ],
)
def test_hot_water_charges_with_outage(
    priorities: list[int | None], charges: int
) -> None:
    """A charge that goes on after an outage counts only once."""
    monitor = Monitor()
    start = datetime(2026, 12, 1, 6, tzinfo=UTC)
    # The first tick only sets the time.
    for minute, priority in enumerate([priorities[0], *priorities]):
        now = start + timedelta(minutes=minute)
        frequency = None if priority is None else 40
        monitor.tick(now, now, {"priority": priority, "frequency": frequency}, 55.0)
    assert monitor.days["2026-12-01"].get("hw_charges") == charges


def test_monitor_days_and_months() -> None:
    """Degree days, performance per mode and band, spread and hot water."""
    monitor = Monitor(energy_kind="energy")
    start = datetime(2026, 12, 1, tzinfo=UTC)
    meter = 1000.0
    for minute in range(2 * 24 * 60 + 1):
        now = start + timedelta(minutes=minute)
        hot_water = now.hour == 6
        meter += 2.4 / 60 if hot_water else 1.2 / 60
        monitor.tick(
            now,
            now,
            {
                "outdoor_raw": 0.5,
                "priority": 20 if hot_water else 30,
                "frequency": 40,
                "energy": meter,
                "heat_output": 6.0 if hot_water else 4.2,
                "supply_actual": 32.0,
                "return_line": 26.0,
                "flow": 7.0,
                "hot_water_charging": 56.0 if hot_water else 48.0,
                "degree_minutes": -250 if now.hour < 12 else -180,
            },
            55.0,
        )
    day = monitor.days["2026-12-01"]
    assert day.degree_days == pytest.approx(19.5)
    assert day.get("spread") / day.get("spread_s") == pytest.approx(6.0)
    assert day.get("hw_charges") == 1
    assert day.get("hw_runtime") == pytest.approx(3600)
    assert day.gm_min == -250
    (month,) = monitor.months()
    assert month["days"] == 2
    assert month["degree_days"] == 39
    # 23 hours heating at 1.2 kW and one hour hot water at 2.4 kW a day
    assert month["kwh"] == pytest.approx(60.0, abs=0.1)
    assert month["heating_kwh"] == pytest.approx(55.2, abs=0.1)
    assert month["kwh_per_kd"] == pytest.approx(27.6 / 19.5, abs=0.01)
    assert month["cop_heating"] == 3.5
    assert month["cop_hot_water"] == 2.5
    assert monitor.cop_bands()[0]["from"] == 0
    assert monitor.cop_compared("2026-12", 0) == (pytest.approx(3.5), None)
    assert monitor.legionella is not None
    assert {key[2] for key in monitor.cop} == {HEATING, HOT_WATER}

    restored = Monitor.from_dict(monitor.as_dict())
    assert restored.months() == monitor.months()


@pytest.mark.parametrize("frequency", [40.0, 0.0, None])
def test_degree_days_without_hot_water(frequency: float | None) -> None:
    """Hot water does not count as heating.

    This also applies while only the immersion heater makes hot water (0 Hz) and
    without a sensor for the frequency.
    """

    def heating_per_degree_day(hot_water_kw: float) -> float:
        monitor = Monitor(energy_kind="power")
        start = datetime(2026, 12, 1, tzinfo=UTC)
        for minute in range(24 * 60 + 1):
            now = start + timedelta(minutes=minute)
            hot_water = now.hour in (6, 18)
            readings = {
                "outdoor_raw": 10.0,
                "priority": 20 if hot_water else 30,
                "frequency": frequency,
                "energy": hot_water_kw if hot_water else 0.2,
            }
            monitor.tick(now, now, readings, 55.0)
        (month,) = monitor.months()
        return month["kwh_per_kd"]

    # 22 hours heating at 0.2 kW and 10 degree days
    assert heating_per_degree_day(3.0) == pytest.approx(0.44)
    assert heating_per_degree_day(3.0) == heating_per_degree_day(1.0)


@pytest.mark.parametrize(("charging", "days"), [(48.0, 2), (None, 0)])
def test_days_with_charging_sensor(charging: float | None, days: int) -> None:
    """Only full days with readings of BT6 count, also after a restart."""
    monitor = Monitor()
    start = datetime(2026, 12, 1, tzinfo=UTC)
    # Two full days and most of today, which does not count yet
    for minute in range(int(2.95 * 24 * 60)):
        now = start + timedelta(minutes=minute)
        monitor.tick(now, now, {"hot_water_charging": charging}, 55.0)
    today = now.date()
    assert monitor.charging_days(today) == days
    assert Monitor.from_dict(monitor.as_dict()).charging_days(today) == days
    assert monitor.legionella is None


async def test_legionella_protection_not_detected(
    hass: HomeAssistant, pump: HeatPump, entry: MockConfigEntry
) -> None:
    """The overview shows the row, and another sensor starts the count again."""

    def row() -> dict[str, str] | None:
        entry.runtime_data.async_refresh_data()
        rows = entry.runtime_data.data.checks
        return next((row for row in rows if row["name"].startswith("Legion")), None)

    hass.states.async_set("sensor.bt6", "48", {"unit_of_measurement": "°C"})
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "hot_water_charging": "sensor.bt6"}
    )
    await setup(hass, entry)
    days = entry.runtime_data._monitor.days
    for number in range(1, 15):
        days[f"2026-11-{number:02}"] = Day(values={"charging_s": 86400.0})
    assert row() is None
    days["2026-11-15"] = Day(values={"charging_s": 86400.0})
    found = row()
    assert found is not None
    assert (found["icon"], found["value"]) == ("⚠️", "noch nicht erkannt")
    assert entry.runtime_data.data.summary == "good"

    async def reload(sensor: str) -> None:
        """Save, select a sensor and set the integration up again."""
        await entry.runtime_data._store.async_save(entry.runtime_data._stored_data())
        hass.states.async_set(sensor, "48", {"unit_of_measurement": "°C"})
        hass.config_entries.async_update_entry(
            entry, options={**entry.options, "hot_water_charging": sensor}
        )
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()

    await reload("sensor.bt6")
    assert row() is not None
    # The hint says to check the sensor. With another one, the warning is gone.
    await reload("sensor.bt6_new")
    assert row() is None


def test_defrosts() -> None:
    """Length, spacing and outdoor bands of the defrosts."""
    monitor = Monitor()
    start = datetime(2026, 12, 1, 6, tzinfo=UTC)
    for number, outdoor in enumerate((-1.0, -1.0, 8.0)):
        begin = start + timedelta(minutes=60 * number)
        monitor.defrost(begin, True, outdoor)
        monitor.defrost(begin + timedelta(minutes=4, seconds=30), False, outdoor)
    stats = monitor.defrost_stats(start + timedelta(hours=3))
    assert stats == {"duration_min": 4.5, "longest_min": 4.5, "interval_min": 60}


def test_defrost_without_known_end_is_dropped() -> None:
    """A restart or a gap during a defrost must not count as a long defrost."""
    monitor = Monitor()
    start = datetime(2026, 12, 1, 6, tzinfo=UTC)
    monitor.defrost(start, True, -1.0)
    monitor.defrost(start + timedelta(minutes=20), False, -1.0, known_end=False)
    assert monitor.defrosts == []
    monitor.defrost(start + timedelta(hours=1), True, -1.0)
    monitor.defrost(start + timedelta(hours=1, minutes=40), False, -1.0)
    assert monitor.defrosts == []
    stats = monitor.defrost_stats(start + timedelta(hours=2))
    assert stats["longest_min"] is None


async def test_restart_during_defrost(
    hass: HomeAssistant,
    pump: HeatPump,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """After a restart during a defrost no length and no alert is recorded."""
    calls = notifications(hass)
    hass.config_entries.async_update_entry(
        entry,
        options={**entry.options, "notify_actions": [{"action": "notify.test"}]},
    )
    await setup(hass, entry)
    pump.set("defrost", 1)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    # Short enough to pass as a real defrost if the restart were counted
    freezer.tick(timedelta(minutes=5))
    pump.set("defrost", 0)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    coordinator = entry.runtime_data
    assert coordinator._monitor.defrosts == []
    assert coordinator._monitor.defrost_stats(dt_util.utcnow())["longest_min"] is None
    assert calls == []


def test_cop_without_earlier_heat() -> None:
    """Earlier months without heat give no comparison instead of a crash."""
    monitor = Monitor()
    monitor.cop[("2026-11", 0, HEATING)] = [0.0, 30.0]
    monitor.cop[("2026-12", 0, HEATING)] = [35.0, 10.0]
    assert monitor.cop_compared("2026-12", 0) == (pytest.approx(3.5), None)
    rows = checks(Values(cop_month=3.5, cop_earlier=0.0, cop_band=0))
    assert rows[0].level is None
