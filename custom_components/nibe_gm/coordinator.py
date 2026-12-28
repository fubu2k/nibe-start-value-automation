"""Coordinator: collects readings, checks on schedule and writes rarely."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from enum import StrEnum
from functools import partial
import logging
import math
from operator import itemgetter
from time import monotonic
from typing import Any, override

import probatio as vol

from homeassistant.components.automation import automations_with_entity
from homeassistant.components.number import (
    ATTR_MAX,
    ATTR_MIN,
    ATTR_VALUE,
    DOMAIN as NUMBER_DOMAIN,
    SERVICE_SET_VALUE,
)
from homeassistant.components.recorder import get_instance, history
from homeassistant.components.weather import (
    DOMAIN as WEATHER_DOMAIN,
    SERVICE_GET_FORECASTS,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_UNIT_OF_MEASUREMENT,
    STATE_OFF,
    STATE_ON,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfTemperature,
)
from homeassistant.core import (
    CALLBACK_TYPE,
    Context,
    CoreState,
    Event,
    EventStateChangedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import (
    config_validation as cv,
    entity_registry as er,
    issue_registry as ir,
)
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.script import Script, async_validate_actions_config
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey
from homeassistant.util.unit_conversion import (
    EnergyConverter,
    PowerConverter,
    TemperatureConverter,
)

from .compare import (
    CompareZone,
    Comparison,
    compare,
    describe,
    fits,
)
from .const import (
    ALARM_CODE_DEFROST,
    CHANGE_LOG_SIZE,
    CONF_ADD_HEAT,
    CONF_ALARM,
    CONF_ALARM_COUNT,
    CONF_BLOCK,
    CONF_COMPARE_VALUE,
    CONF_COMPRESSOR_STATUS,
    CONF_CONNECTIVITY,
    CONF_COOLING,
    CONF_COOLING_ENERGY,
    CONF_COOLING_START,
    CONF_COOLING_SUPPLY_CALC,
    CONF_DEFROST,
    CONF_DEGREE_MINUTES,
    CONF_DEW_ROOM,
    CONF_ENERGY,
    CONF_EVALUATE_ZONES,
    CONF_FREQUENCY,
    CONF_HEAT_OUTPUT,
    CONF_HEATING_STOP,
    CONF_HOT_WATER_CHARGING,
    CONF_HOT_WATER_TOP,
    CONF_HUMIDITY,
    CONF_INITIAL_WRITES,
    CONF_LEGIONELLA,
    CONF_NIBE_AVG,
    CONF_NOTIFY_ACTIONS,
    CONF_NUMBER_OF_STARTS,
    CONF_OUTDOOR,
    CONF_PRIORITY,
    CONF_PUMP_TYPE,
    CONF_PV_SURPLUS,
    CONF_REFERENCE_ROOM,
    CONF_RETURN,
    CONF_ROOM,
    CONF_STAGE_COLD,
    CONF_STAGE_MILD,
    CONF_STAGE_WARM,
    CONF_START_VALUE,
    CONF_SUPPLY,
    CONF_SUPPLY_CALC,
    CONF_USE_FORECAST,
    CONF_WEATHER,
    CONVERTED_KEYS,
    COOLING_AUTO,
    COOLING_DAYS,
    COOLING_ENTITIES,
    COOLING_MODES,
    COOLING_ON,
    COOLING_PARAMETER_IDS,
    COOLING_PERMITTED_PARAMETER_ID,
    DATA_AGE_STEP,
    DEW_ENTITIES,
    DEW_POINT_MARGIN,
    DOMAIN,
    ENERGY_LIMITS,
    EXTRA_ENTITIES,
    FORECAST_MAX_AGE,
    FORECAST_REFRESH,
    FORECAST_RETRY,
    FORECAST_TIMEOUT,
    FREQUENCY_KEEP,
    FREQUENCY_VERY_HIGH,
    FREQUENCY_WINDOW,
    FRESH_KEYS,
    GAP_AFTER,
    GAP_RECENT,
    ISSUE_CONFLICT,
    ISSUE_COOLING_SOURCE,
    ISSUE_DEW_SOURCE,
    ISSUE_SELF_DISABLED,
    MEAN_MIN_COVERAGE,
    MEAN_WINDOW,
    MILD_DEFROST_FROM,
    MYUPLINK_DOMAIN,
    OPTIONAL_ENTITIES,
    PAUSE_DAYS,
    PAUSE_OFF,
    POWER_LIMITS,
    REFERENCE_ROOM_COVERAGE,
    REFERENCE_ROOM_WINDOW,
    REFRESH_COOLDOWN,
    REQUIRED_ENTITIES,
    RUNTIME_KEEP,
    SAVE_RETRY,
    SHORT_OUTAGE,
    STALE_AFTER,
    STARTS_WINDOW,
    STORAGE_KEY,
    STORAGE_SAVE_DELAY,
    STORAGE_VERSION,
    UPDATE_INTERVAL,
    VIEW_AUTO,
    WRITES_MAX,
    ZONE_KEYS,
    ZONES_BACKFILL,
    ZONES_SAVE_INTERVAL,
)
from .cooling import (
    CoolingDetector,
    CoolingFigures,
    CoolingRuns,
    CoolingSeason,
    Readings as CoolingReadings,
    RunEvent,
    compressor_state,
    cooling_view,
    dew_point,
    other_mode,
    valid_view,
)
from .cooling_hints import (
    WARM_DAYS_WINDOW,
    WARM_HOURS,
    Hint,
    HintValues,
    cooling_hints,
)
from .cooling_schedule import CoolingSchedule, Reason, ScheduleView
from .history import (
    COOLING_RECENT,
    DEFROST_ON,
    CompressorDay,
    CompressorTracker,
    StartKind,
    StepHistory,
    compressor_day,
    defrost_signal,
    energy_between,
    frequency_mean_max,
    hours_above_zero,
    stored_number,
    stored_time,
)
from .logic import (
    CheckResult,
    Evaluation,
    Settings,
    Settling,
    Snapshot,
    evaluate,
    expected_temperature,
    plausible,
    repaired,
    stage_errors,
)
from .monitor import (
    MAX_GAP,
    CoolingTick,
    Day,
    HotWaterStarts,
    MildDefrosts,
    Monitor,
    band_of,
)
from .ratings import (
    DAYS_PER_YEAR,
    MARGIN_PROBLEM,
    CurveAdvice,
    Values as RatingValues,
    checks as rate_checks,
    curve_advice,
    mild_defrosts_hint,
    mild_defrosts_unusual,
    summary as build_summary,
)
from .texts import Texts, select_texts
from .zones import Event as ZoneEvent, ZoneEvaluation, replay

PRIORITY_HOT_WATER = 20
# BT6 may be this much below the legionella temperature while it heats up.
LEGIONELLA_BAND = 10.0
ADD_HEAT_ON = 0.05
DEFROST_ALERT_GAP = timedelta(hours=6)
# The clock and the timer of the lock may differ by this much (our own value).
CLOCK_JUMP = timedelta(minutes=1)
# Not part of the coordinator, so that it survives a reload of the integration
LOCK_TIMER: HassKey[float | None] = HassKey(f"{DOMAIN}_lock_timer")
ALERT_DELAYS: dict[str, timedelta] = {
    "alarm": timedelta(minutes=5),
    "stale": timedelta(minutes=30),
    "add_heat": timedelta(minutes=15),
    "add_heat_margin": timedelta(minutes=10),
    "hot_water_cold": timedelta(hours=2),
    "dew_point": timedelta(minutes=10),
}
COMPARED_KEYS = (
    CONF_STAGE_WARM,
    CONF_STAGE_MILD,
    CONF_STAGE_COLD,
    CONF_COMPARE_VALUE,
)
_LOGGER = logging.getLogger(__name__)

type NibeGmConfigEntry = ConfigEntry[NibeGmCoordinator]


class DecisionBasis(StrEnum):
    """Temperature that decides about the stage."""

    MEASURED = "measured"
    FORECAST = "forecast"
    FORECAST_MISSING = "forecast_missing"


@dataclass(frozen=True, slots=True)
class Monitoring:
    """Values of the long-term monitoring. None means unknown."""

    alarm: bool | None = None
    blocked: bool | None = None
    data_age: float | None = None
    add_heat_threshold: float | None = None
    add_heat_margin: float | None = None
    gm_min_today: float | None = None
    add_heat_margin_min: float | None = None
    spread_today: float | None = None
    spread_low_today: float | None = None
    spread_high_today: float | None = None
    spread_high_minutes: float = 0.0
    flow_today: float | None = None
    flow_minutes: float = 0.0
    hw_charges_today: int | None = None
    hw_starts_today: int | None = None
    hw_soon_today: int | None = None
    hw_starts_week: HotWaterStarts | None = None
    hw_runtime_today: float | None = None
    hw_energy_today: float | None = None
    hw_share_today: float | None = None
    hot_water_top: float | None = None
    legionella_last: datetime | None = None
    legionella_days: float | None = None
    defrost_duration: float | None = None
    defrost_longest: float | None = None
    defrost_interval: float | None = None
    defrost_bands: list[dict[str, Any]] = field(default_factory=list)
    months: list[dict[str, Any]] = field(default_factory=list)
    cop_bands: list[dict[str, Any]] = field(default_factory=list)
    cop_month: float | None = None
    cop_earlier: float | None = None
    cop_band: int | None = None
    kwh_per_kd: float | None = None
    kwh_per_kd_previous: float | None = None
    room_7d: float | None = None
    outdoor_7d: float | None = None
    curve_advice: CurveAdvice | None = None
    cold_per_year: int | None = None
    days: int = 0
    changes: list[dict[str, Any]] = field(default_factory=list)
    # Empty unless cooling is evaluated
    cooling: CoolingFigures = field(default_factory=CoolingFigures)


@dataclass(frozen=True, slots=True)
class NibeGmData:
    """Calculated values for the entities."""

    status: CheckResult
    target: int | None
    mean: float | None
    next_check: datetime | None
    last_attempt: datetime | None
    last_check: datetime | None
    last_result: CheckResult | None
    errors: int
    writes: int
    enabled: bool
    degree_minutes: float | None
    day: CompressorDay
    frequency_mean: float | None
    frequency_max: float | None
    very_high_heating: bool | None
    very_high_hot_water: bool | None
    starts_today: int | None
    starts_week: int | None
    starts_14_days: int | None
    starts_per_day: float | None
    cold_today: int
    cold_week: int
    after_defrost_today: int
    after_defrost_week: int
    switch_today: int
    switch_week: int
    defrosts_today: int
    defrosts_week: int
    cold_per_day: float | None
    after_defrost_per_day: float | None
    switch_per_day: float | None
    defrosts_per_day: float | None
    # Average length of a run: compressor runtime per cold start, in minutes
    runtime_per_start: float | None
    runtime_per_start_today: float | None
    pause: str
    paused_until: datetime | None
    forecast: float | None
    basis: DecisionBasis
    zone_days: float
    zones: list[dict[str, Any]]
    zone_comparison: list[dict[str, Any]]
    compare_zone: str
    compare_text: str
    # Mean supply above its target while heating, for the estimated runtime
    supply_above_target: float | None
    energy_today: float | None
    add_heat_today: float | None
    add_heat_energy_today: float | None
    cop_today: float | None
    summary: str
    summary_text: str
    checks: list[dict[str, Any]]
    pump_type: str
    monitoring: Monitoring
    # Cooling. None means unknown or that cooling is not evaluated.
    cooling_active: bool | None = None
    cooling_season: bool | None = None
    cooling_view: bool | None = None
    cooling_schedule: ScheduleView | None = None
    cooling_hints: list[Hint] = field(default_factory=list)
    view: str = VIEW_AUTO


def parse_number(state: State | None) -> float | None:
    """Return the finite numeric value of a state or None."""
    if state is None:
        return None
    try:
        value = float(state.state)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def parse_attribute(state: State | None, attribute: str) -> float | None:
    """Return a numeric attribute or None."""
    value = state.attributes.get(attribute) if state else None
    return float(value) if isinstance(value, (int, float)) else None


def unit_of(state: State | None) -> str | None:
    """Return the unit of a state. Anything but a text counts as no unit."""
    unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT) if state else None
    return unit if isinstance(unit, str) else None


@callback
def async_detect_cooling(
    hass: HomeAssistant, device_id: str | None
) -> tuple[dict[str, str], dict[str, str]]:
    """Find the myUplink entities for cooling on the heat pump device.

    They are found by the end of their unique ID, so names and language do not
    matter. Returns the enabled and the disabled entities per key.
    """
    found: dict[str, str] = {}
    disabled: dict[str, str] = {}
    if device_id is None:
        return found, disabled
    for entity in er.async_entries_for_device(
        er.async_get(hass), device_id, include_disabled_entities=True
    ):
        if entity.platform != MYUPLINK_DOMAIN:
            continue
        for key, parameter_id in COOLING_PARAMETER_IDS.items():
            if entity.domain in COOLING_ENTITIES[key] and entity.unique_id.endswith(
                f"-{parameter_id}"
            ):
                (disabled if entity.disabled else found).setdefault(
                    key, entity.entity_id
                )
    return found, disabled


@callback
def async_cooling_permitted(hass: HomeAssistant, device_id: str | None) -> str | None:
    """Return what myUplink reports as "cooling permitted", for the diagnostics.

    It is unclear what this value shows, so nothing depends on it.
    """
    if device_id is None:
        return None
    for entity in er.async_entries_for_device(
        er.async_get(hass), device_id, include_disabled_entities=True
    ):
        if entity.platform == MYUPLINK_DOMAIN and entity.unique_id.endswith(
            f"-{COOLING_PERMITTED_PARAMETER_ID}"
        ):
            if entity.disabled:
                return "disabled"
            state = hass.states.get(entity.entity_id)
            return state.state if state else None
    return None


@callback
def async_heat_pump_device(hass: HomeAssistant, start_value: str) -> str | None:
    """Return the device the start value belongs to."""
    start = er.async_get(hass).async_get(start_value)
    return start.device_id if start else None


async def async_create_notify_script(
    hass: HomeAssistant, actions: list[dict[str, Any]]
) -> Script | None:
    """Validate the notification actions and turn them into a script."""
    if not actions:
        return None
    sequence = await async_validate_actions_config(hass, cv.SCRIPT_SCHEMA(actions))
    return Script(
        hass, sequence, "Notification", DOMAIN, script_mode="queued", logger=_LOGGER
    )


class NibeGmCoordinator(DataUpdateCoordinator[NibeGmData]):
    """Holds all state of the start value automation."""

    config_entry: NibeGmConfigEntry

    def __init__(self, hass: HomeAssistant, entry: NibeGmConfigEntry) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass, _LOGGER, config_entry=entry, name=DOMAIN, always_update=False
        )
        self.settings = Settings.from_options(entry.options)
        self.entities: dict[str, str] = {
            key: entry.data[key]
            for key in (*REQUIRED_ENTITIES, *OPTIONAL_ENTITIES)
            if entry.data.get(key)
        }
        # Optional sources for efficiency and comfort live in the options.
        self.entities.update(
            {
                key: entry.options[key]
                for key in EXTRA_ENTITIES
                if entry.options.get(key)
            }
        )
        self._setup_cooling(entry)
        # Factor to kWh (meter) or kW (power), set up once the states are known
        self._factors: dict[str, float] = {}
        self.energy_kind: str | None = None
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self._script: Script | None = None
        self._busy = False
        self._check_task: asyncio.Task[None] | None = None
        # Many readings arrive at the same moment. One recalculation is enough.
        self._refresh: Debouncer[None] = Debouncer(
            hass,
            _LOGGER,
            cooldown=REFRESH_COOLDOWN,
            immediate=True,
            function=self.async_refresh_data,
            background=True,
        )

        self.enabled = False
        self.errors = 0
        self.writes = 0
        self.last_attempt: datetime | None = None
        self.last_check: datetime | None = None
        self.last_result: CheckResult | None = None

        self.pause = PAUSE_OFF
        self.paused_until: datetime | None = None

        self.weather: str | None = entry.options.get(CONF_WEATHER)
        self._forecast: list[tuple[datetime, float]] = []
        self._forecast_fetched: datetime | None = None
        self._forecast_tried: datetime | None = None
        # Whether the first forecast after a start has arrived or failed
        self._forecast_known = False

        self.evaluates_zones = bool(
            entry.options.get(CONF_EVALUATE_ZONES, True)
            and all(key in self.entities for key in ZONE_KEYS)
        )
        self.pump_type: str = entry.options.get(CONF_PUMP_TYPE, "air_water")
        self._zones = ZoneEvaluation()
        self._monitor = Monitor()
        self._settling = Settling()
        # Guided comparison of two start values, and the last one that ended
        self._comparison: Comparison | None = None
        self._compared: Comparison | None = None
        # After a failed save, nothing is tried again before this time
        self._not_before: datetime | None = None
        # Alert name -> since when its condition holds; names already sent
        self._alert_since: dict[str, datetime] = {}
        self._alerts_sent: set[str] = set()
        # Since when the heat pump is offline or still reports incomplete readings
        self._outage_since: datetime | None = None
        # When readings were last missing, also if myUplink reports "connected"
        self._gap_seen: datetime | None = None
        # Whether the heat pump delivered readings at the last look, for the log
        self._reachable = True
        self._zones_saved = dt_util.utcnow()

        self._outdoor = StepHistory(MEAN_WINDOW)
        self._frequency = StepHistory(RUNTIME_KEEP)
        self._priority = StepHistory(FREQUENCY_KEEP)
        self._energy = StepHistory(FREQUENCY_KEEP)
        self._add_heat = StepHistory(FREQUENCY_KEEP)
        self._heat = StepHistory(FREQUENCY_KEEP)
        self._reference_room = StepHistory(REFERENCE_ROOM_WINDOW)
        self._tracker = CompressorTracker()
        self._histories: dict[str, tuple[StepHistory, timedelta]] = {
            CONF_OUTDOOR: (self._outdoor, MEAN_WINDOW),
            CONF_FREQUENCY: (self._frequency, RUNTIME_KEEP),
            CONF_PRIORITY: (self._priority, FREQUENCY_KEEP),
            CONF_ENERGY: (self._energy, FREQUENCY_KEEP),
            CONF_ADD_HEAT: (self._add_heat, FREQUENCY_KEEP),
            CONF_HEAT_OUTPUT: (self._heat, FREQUENCY_KEEP),
            CONF_REFERENCE_ROOM: (self._reference_room, REFERENCE_ROOM_WINDOW),
        }

    def _find_cooling(
        self, entry: NibeGmConfigEntry
    ) -> tuple[dict[str, str], set[str]]:
        """Return the sources for cooling and the entities to watch.

        Sources for cooling are a group of their own. They are only read. A
        source that was never set is taken from the heat pump device, a field
        that was cleared stays empty.
        """
        detected, detected_off = async_detect_cooling(
            self.hass, async_heat_pump_device(self.hass, entry.data[CONF_START_VALUE])
        )
        sources: dict[str, str] = {
            key: entity_id
            for key in COOLING_ENTITIES
            if isinstance(
                entity_id := (
                    entry.options[key] if key in entry.options else detected.get(key)
                ),
                str,
            )
            and entity_id
        }
        # Turning one of these on or off reloads the integration. That includes
        # entities that are still turned off and were never set or cleared.
        watched: set[str] = {
            *sources.values(),
            *(
                entity_id
                for key, entity_id in detected_off.items()
                if key not in entry.options
            ),
        }
        return sources, watched

    def cooling_changed(self) -> bool:
        """Return whether other sources would be found now than at the start."""
        return self._find_cooling(self.config_entry) != (
            self.cooling_sources,
            self.cooling_watched,
        )

    def _setup_cooling(self, entry: NibeGmConfigEntry) -> None:
        """Take over the sources and decide whether cooling is evaluated."""
        self.cooling_sources, self.cooling_watched = self._find_cooling(entry)
        self.evaluates_cooling = self._cooling_wanted()
        # Humidity and temperature in a room. The dew point needs both.
        dew = {key: entry.options.get(key) for key in DEW_ENTITIES}
        self.dew_sources: dict[str, str] = (
            {key: value for key, value in dew.items() if isinstance(value, str)}
            if self.evaluates_cooling
            and all(isinstance(value, str) and value for value in dew.values())
            else {}
        )
        self._detector = CoolingDetector()
        self._season = CoolingSeason()
        self._runs = CoolingRuns()
        # Optional sensor for the suggested schedule. It is only read.
        surplus = entry.options.get(CONF_PV_SURPLUS)
        self.pv_surplus: str | None = (
            surplus if self.evaluates_cooling and isinstance(surplus, str) else None
        )
        self._schedule = CoolingSchedule()
        self._compressor: bool | None = None
        self._schedule_tick: datetime | None = None
        self._cooling_tick: CoolingTick | None = None
        # When cooling was last detected or a cooling run was going
        self._cooling_seen: datetime | None = None
        self._was_cooling = False
        self.view: str = VIEW_AUTO

    # --- Setup and teardown -------------------------------------------------

    @override
    async def _async_setup(self) -> None:
        """Load stored data, read the recorder and start the listeners."""
        stored = await self._store.async_load()
        if stored is None:
            self.writes = int(self.config_entry.data.get(CONF_INITIAL_WRITES, 0))
        else:
            self._restore(stored if isinstance(stored, dict) else {})

        if self.evaluates_cooling:
            self._schedule.configure(
                longest=self.settings.cooling_hours_max,
                night=self.settings.cooling_at_night,
                sun_source=self.pv_surplus,
            )

        await self._async_setup_notifications()
        self._setup_units()

        for key, (target, keep) in self._histories.items():
            for state in await self._async_recorded(key, keep):
                target.add(state.last_updated, self._reading(key, state))
        if stored is None or self._tracker.classified_since is None:
            # Data of version 1.4 and older has no kinds for recorded starts.
            await self._async_seed_tracker()
        self._zones.energy_kind = self.energy_kind
        self._monitor.energy_kind = self.energy_kind
        seed_zones = self.evaluates_zones and (
            stored is None
            or "zones" not in stored
            or self._zones.sources != self._zone_sources()
        )
        # The monitor keeps months. It is only filled once, never replaced.
        seed_monitor = stored is None or "monitor" not in stored
        if seed_zones or seed_monitor:
            await self._async_seed_history(zones=seed_zones, monitor=seed_monitor)

        self._monitor.set_charging_source(self.entities.get(CONF_HOT_WATER_CHARGING))

        now = dt_util.utcnow()
        for key in self.entities:
            self._process(key, None, self._state(key), now)
        self._async_start_listeners()
        self._resume_interrupted_write()

    @callback
    def _async_start_listeners(self) -> None:
        """Follow the readings and the clock."""
        entry = self.config_entry
        entry.async_on_unload(self._refresh.async_shutdown)
        keys = self._listened()

        @callback
        def state_changed(event: Event[EventStateChangedData]) -> None:
            """Process a new reading."""
            new_state = event.data["new_state"]
            timestamp = new_state.last_updated if new_state else dt_util.utcnow()
            affected = keys[event.data["entity_id"]]
            if self.evaluates_cooling and CONF_NUMBER_OF_STARTS in affected:
                # The kind of a start depends on whether a cooling run is going
                # on. The recalculation that finds out may still be waiting.
                now = dt_util.utcnow()
                self._cooling(now, self._snapshot(now))
            for key in affected:
                self._process(key, event.data["old_state"], new_state, timestamp)
            self._refresh.async_schedule_call()

        entry.async_on_unload(
            async_track_state_change_event(self.hass, list(keys), state_changed)
        )
        entry.async_on_unload(
            async_track_time_interval(
                self.hass, self._async_tick, UPDATE_INTERVAL, cancel_on_shutdown=True
            )
        )

    def _listened(self) -> dict[str, list[str]]:
        """Return the keys per entity whose state changes are followed.

        One sensor can serve several purposes, for example room and outdoor.
        """
        keys: dict[str, list[str]] = {}
        for key, entity_id in self.entities.items():
            keys.setdefault(entity_id, []).append(key)
        if self.evaluates_cooling and (
            start_cooling := self.cooling_sources.get(CONF_COOLING_START)
        ):
            keys.setdefault(start_cooling, []).append(CONF_COOLING_START)
        for key, entity_id in self.dew_sources.items():
            keys.setdefault(entity_id, []).append(key)
        return keys

    async def _async_setup_notifications(self) -> None:
        """Prepare the notifications. Errors here never stop the control."""
        actions = self.config_entry.options.get(CONF_NOTIFY_ACTIONS) or []
        try:
            self._script = await async_create_notify_script(self.hass, actions)
        except (vol.Invalid, HomeAssistantError) as err:
            _LOGGER.warning("Notification actions are invalid and not used: %s", err)

    async def async_close(self) -> None:
        """Stop a running check and save the data when the entry is unloaded."""
        if self._check_task is not None and not self._check_task.done():
            self._check_task.cancel()
            await asyncio.wait([self._check_task])
        if self._script is not None:
            await self._script.async_stop()
        # Saving right away also drops a pending delayed save. Otherwise it
        # could overwrite the data of the next instance after a reload.
        await self._store.async_save(self._stored_data())

    def _restore(self, stored: dict[str, Any]) -> None:
        """Take over stored data. Damaged parts never lead to a write."""
        self._restore_control(stored)
        # Without a tracker, the starts are counted again from the recorder.
        self._tracker = self._restore_part(
            stored.get("tracker"), CompressorTracker.from_dict, CompressorTracker
        )
        # These keys are missing in data stored before version 1.19.
        self._comparison = self._restore_part(
            stored.get("comparison", {}), Comparison.from_dict, lambda: None
        )
        self._compared = self._restore_part(
            stored.get("compared", {}), Comparison.from_dict, lambda: None
        )
        self._drop_unfit_comparison()
        # This key is missing in data stored before version 1.18.
        if "settling" in stored:
            self._settling = self._restore_part(
                stored["settling"],
                partial(Settling.from_dict, now=dt_util.utcnow()),
                Settling,
            )
        if "zones" in stored:
            self._zones = self._restore_part(
                stored["zones"], ZoneEvaluation.from_dict, ZoneEvaluation
            )
        if "monitor" in stored:
            self._monitor = self._restore_part(
                stored["monitor"], Monitor.from_dict, Monitor
            )
        # This key is missing in data stored before version 1.17.
        cooling = stored.get("cooling")
        if isinstance(cooling, dict):
            self._season = CoolingSeason.from_dict(cooling.get("season"))
            self.view = valid_view(cooling.get("view"))
            self._schedule = CoolingSchedule.from_dict(cooling.get("schedule"))

    @staticmethod
    def _restore_part[T](
        data: Any, restore: Callable[[Any], T], empty: Callable[[], T]
    ) -> T:
        """Restore one evaluation or start it again if the data is unusable."""
        try:
            return restore(data)
        except AttributeError, KeyError, TypeError, ValueError, OverflowError:
            _LOGGER.warning("Stored data is damaged, an evaluation starts again")
            return empty()

    def _restore_control(self, stored: dict[str, Any]) -> None:
        """Take over the state of the automation.

        If something is unreadable, the automation stays off and the lock time
        starts now. So damaged data can only prevent a write, never cause one.
        """
        damaged: list[str] = []

        def count(key: str, fallback: int) -> int:
            """Return a stored counter."""
            try:
                return abs(int(stored_number(stored.get(key), WRITES_MAX)))
            except ValueError:
                damaged.append(key)
                return fallback

        def moment(key: str) -> datetime | None:
            """Return a stored time, None if there was none or it is damaged."""
            value = stored.get(key)
            if value is None and (key in stored or key == "paused_until"):
                return None
            try:
                return stored_time(value or "")
            except TypeError, ValueError:
                damaged.append(key)
                return None

        now = dt_util.utcnow()
        self.errors = count("errors", 0)
        self.writes = count(
            "writes", int(self.config_entry.data.get(CONF_INITIAL_WRITES, 0))
        )
        self.last_attempt = moment("last_attempt")
        if "last_attempt" in damaged:
            self.last_attempt = now
            self._lock_timer = monotonic()
        # These keys are missing in data stored before version 1.2.
        self.paused_until = moment("paused_until")
        self.pause = stored.get("pause", PAUSE_OFF)
        if self.pause not in (PAUSE_OFF, *PAUSE_DAYS):
            self._clear_pause()
            damaged.append("pause")
        if not isinstance(stored.get("enabled"), bool):
            damaged.append("enabled")
        self.enabled = stored.get("enabled") is True and not damaged
        if damaged:
            _LOGGER.warning(
                "Stored data is damaged (%s). The automation is off now, please "
                "turn it on again",
                ", ".join(damaged),
            )
        # Only shown, so damaged values have no consequence.
        self.last_check = moment("last_check")
        result = stored.get("last_result")
        self.last_result = CheckResult(result) if result in list(CheckResult) else None

    @callback
    def _stored_data(self) -> dict[str, Any]:
        """Return everything that has to survive a restart."""
        data = {
            "enabled": self.enabled,
            "errors": self.errors,
            "writes": self.writes,
            "last_attempt": (
                self.last_attempt.isoformat() if self.last_attempt else None
            ),
            "last_check": self.last_check.isoformat() if self.last_check else None,
            "last_result": self.last_result,
            "tracker": self._tracker.as_dict(),
            "settling": self._settling.as_dict(),
            "comparison": self._comparison.as_dict() if self._comparison else {},
            "compared": self._compared.as_dict() if self._compared else {},
            "pause": self.pause,
            "paused_until": (
                self.paused_until.isoformat() if self.paused_until else None
            ),
        }
        # Without the key, the evaluation is filled from the recorder once it is
        # switched on.
        if self.evaluates_zones or self._zones.buckets:
            data["zones"] = self._zones.as_dict()
        data["monitor"] = self._monitor.as_dict()
        if (
            self.evaluates_cooling
            or self.view != VIEW_AUTO
            or self._season != CoolingSeason()
            or self._schedule != CoolingSchedule()
        ):
            data["cooling"] = {
                "season": self._season.as_dict(),
                "view": self.view,
                "schedule": self._schedule.as_dict(),
            }
        return data

    async def _async_recorded(self, key: str, span: timedelta) -> list[State]:
        """Return the recorded states of an entity, empty without recorder."""
        entity_id = self.entities.get(key)
        if entity_id is None or "recorder" not in self.hass.config.components:
            return []
        result = await get_instance(self.hass).async_add_executor_job(
            history.state_changes_during_period,
            self.hass,
            dt_util.utcnow() - span,
            None,
            entity_id,
            True,
        )
        return result.get(entity_id, [])

    async def _async_seed_tracker(self) -> None:
        """Count and classify the recorded starts and defrosts.

        Defrost and compressor status are replayed in time order, so every
        recorded start gets its kind just like a live one.
        """
        events: list[tuple[datetime, int, str, float | None]] = []
        for order, key in enumerate(
            (
                CONF_DEFROST,
                CONF_ALARM_COUNT,
                CONF_PRIORITY,
                CONF_COMPRESSOR_STATUS,
                CONF_NUMBER_OF_STARTS,
            )
        ):
            events.extend(
                (state.last_updated, order, key, self._reading(key, state))
                for state in await self._async_recorded(key, STARTS_WINDOW)
            )
        tracker = CompressorTracker()
        signals: dict[str, float | None] = {}
        gap: datetime | None = None
        for timestamp, _order, key, value in sorted(events, key=itemgetter(0, 1)):
            tracker.resolve_running(timestamp)
            known = signals.get(key) is not None or key not in signals
            signals[key] = value
            if value is None:
                gap = timestamp
            elif key in (CONF_DEFROST, CONF_ALARM_COUNT):
                signal = defrost_signal(
                    signals.get(CONF_DEFROST),
                    signals.get(CONF_ALARM_COUNT),
                    has_code=CONF_ALARM_COUNT in self.entities,
                )
                if signal is not None:
                    tracker.update_defrost(timestamp, signal)
            elif key == CONF_PRIORITY:
                tracker.update_mode(timestamp, value)
            elif key == CONF_COMPRESSOR_STATUS:
                tracker.update_status(timestamp, value)
            else:
                tracker.update_count(
                    timestamp,
                    value,
                    classify=known,
                    gapless=gap is None or timestamp - gap > GAP_RECENT,
                )
        tracker.resolve_running(dt_util.utcnow())
        if tracker.classified_since is None:
            # Nothing recorded: classification starts with the first reading.
            tracker.classified_since = dt_util.utcnow()
        self._tracker = tracker

    def _zone_keys(self) -> list[str]:
        """Return every source the evaluation per start value reads.

        The reference room is only shown. As a source of the evaluation it would
        discard the days counted so far when it is added or changed.
        """
        optional = (CONF_DEGREE_MINUTES, *EXTRA_ENTITIES)
        return [
            *ZONE_KEYS,
            *(
                key
                for key in optional
                if key in self.entities and key != CONF_REFERENCE_ROOM
            ),
        ]

    def _zone_sources(self) -> str:
        """Return a fingerprint of the optional sources of the evaluation."""
        keys = [key for key in self._zone_keys() if key not in ZONE_KEYS]
        return ",".join(f"{key}={self.entities[key]}" for key in keys)

    def _monitor_keys(self) -> list[str]:
        """Return the numeric sources the monitor reads."""
        skip = (CONF_CONNECTIVITY, CONF_ALARM, CONF_BLOCK, CONF_REFERENCE_ROOM)
        return [key for key in self.entities if key not in skip]

    async def _async_seed_history(self, *, zones: bool, monitor: bool) -> None:
        """Evaluate the recorded days, so the first result is there at once."""
        keys = set(self._monitor_keys()) | set(self._zone_keys())
        events: list[ZoneEvent] = [
            (state.last_updated, key, self._reading(key, state))
            for key in keys
            if key in self.entities and key != CONF_REFERENCE_ROOM
            for state in await self._async_recorded(key, ZONES_BACKFILL)
        ]
        now = dt_util.utcnow()
        seeded = Monitor(
            energy_kind=self.energy_kind,
            charging_source=self.entities.get(CONF_HOT_WATER_CHARGING),
        )
        evaluation = ZoneEvaluation(energy_kind=self.energy_kind)
        if events:
            evaluation = await self.hass.async_add_executor_job(
                partial(
                    replay,
                    events,
                    now - ZONES_BACKFILL,
                    now,
                    self.energy_kind,
                    monitor=seeded,
                    time_zone=dt_util.get_default_time_zone(),
                    legionella_temp=self.legionella_temp,
                    high_output_from=self.settings.high_output_from,
                )
            )
        if zones:
            self._zones = evaluation
            self._zones.sources = self._zone_sources()
        if monitor:
            self._monitor = seeded

    def _setup_units(self) -> None:
        """Find out the units of the energy and power sources."""
        for key in (CONF_ENERGY, CONF_ADD_HEAT, CONF_HEAT_OUTPUT):
            state = self._state(key)
            unit = unit_of(state)
            if key == CONF_ENERGY and unit in EnergyConverter.VALID_UNITS:
                self.energy_kind = "energy"
                self._factors[key] = EnergyConverter.convert(
                    1, unit, UnitOfEnergy.KILO_WATT_HOUR
                )
            elif unit in PowerConverter.VALID_UNITS:
                if key == CONF_ENERGY:
                    self.energy_kind = "power"
                self._factors[key] = PowerConverter.convert(
                    1, unit, UnitOfPower.KILO_WATT
                )
            elif key in self.entities:
                _LOGGER.warning(
                    "%s has no energy or power unit and is ignored", self.entities[key]
                )

    def _convert(self, key: str, value: float | None) -> float | None:
        """Convert energy to kWh and power to kW. Unknown units give None."""
        if (
            value is None
            or key not in self._histories
            or key
            in (
                CONF_OUTDOOR,
                CONF_FREQUENCY,
                CONF_PRIORITY,
                CONF_REFERENCE_ROOM,
            )
        ):
            return value
        factor = self._factors.get(key)
        if factor is None:
            return None
        metered = key == CONF_ENERGY and self.energy_kind == "energy"
        low, high = ENERGY_LIMITS if metered else POWER_LIMITS
        converted = value * factor
        return converted if low <= converted <= high else None

    def _reading(self, key: str, state: State | None) -> float | None:
        """Return a state as a plausible reading in kWh, kW or its own unit."""
        return self._convert(key, self._plausible(key, state))

    @staticmethod
    def _plausible(key: str, state: State | None) -> float | None:
        """Return the number of a state, None if it cannot be real."""
        value = parse_number(state)
        # The unit decides how big these may be, see "_convert".
        return value if key in CONVERTED_KEYS else plausible(key, value)

    def value(self, key: str) -> float | None:
        """Return the current value of a source in kWh, kW or its own unit."""
        if key == CONF_DEFROST:
            return self.number(key)
        return self._reading(key, self._state(key))

    # --- Readings -----------------------------------------------------------

    def _state(self, key: str) -> State | None:
        """Return the current state of a source entity."""
        entity_id = self.entities.get(key)
        return self.hass.states.get(entity_id) if entity_id else None

    def number(self, key: str) -> float | None:
        """Return the current numeric value of a source entity."""
        value = self._plausible(key, self._state(key))
        if key == CONF_DEFROST:
            return defrost_signal(
                value,
                self.number(CONF_ALARM_COUNT),
                has_code=CONF_ALARM_COUNT in self.entities,
            )
        return value

    @callback
    def _process(
        self, key: str, old: State | None, new: State | None, timestamp: datetime
    ) -> None:
        """Feed a reading into the histories and counters."""
        value = self._plausible(key, new)
        if key in self._histories:
            self._histories[key][0].add(timestamp, self._convert(key, value))
        if value is None:
            return
        changed = False
        if key in (CONF_DEFROST, CONF_ALARM_COUNT):
            changed = self._follow_defrost(timestamp, startup=old is None)
        elif key == CONF_PRIORITY:
            since = new.last_changed if old is None and new else timestamp
            self._tracker.update_mode(since, value)
        elif key == CONF_COMPRESSOR_STATUS:
            # At startup the state may have been valid for a while already.
            since = new.last_changed if old is None and new else timestamp
            self._tracker.update_status(since, value)
        elif key == CONF_NUMBER_OF_STARTS:
            changed = self._tracker.update_count(
                timestamp,
                value,
                # After an outage the kind of the missed starts is unknown.
                classify=self._plausible(key, old) is not None,
                cooling=self._cooling_hint(),
                gapless=(
                    self._gap_seen is None or timestamp - self._gap_seen > GAP_RECENT
                ),
            )
            if changed and self.evaluates_zones:
                for _ in range(self._tracker.new_cold_starts(timestamp)):
                    self._zones.add_start(timestamp)
        if changed:
            self._store.async_delay_save(self._stored_data, STORAGE_SAVE_DELAY)

    @callback
    def _follow_defrost(self, timestamp: datetime, *, startup: bool) -> bool:
        """Count a defrost and warn if there are too many. True if it changed.

        At startup the end of a defrost that ran during a restart is unknown.
        Counting it would add the downtime to its length.
        """
        signal = self.number(CONF_DEFROST)
        if signal is None or not self._tracker.update_defrost(timestamp, signal):
            return False
        active = signal >= DEFROST_ON
        self._monitor.defrost(
            timestamp, active, self.number(CONF_OUTDOOR), known_end=not startup
        )
        if active and not startup:
            self._async_defrost_alert(timestamp)
        return True

    @callback
    def _async_tick(self, _now: datetime) -> None:
        """Recalculate time-dependent values every minute."""
        self._async_check_conflicts()
        self._async_check_cooling_sources()
        now = dt_util.utcnow()
        if not self._is_on(CONF_CONNECTIVITY) or self._data_age(now) > GAP_AFTER:
            self._gap_seen = now
        waiting = len(self._tracker.running)
        for timestamp in self._tracker.resolve_running(now):
            self._monitor.missed_defrost(timestamp, self.number(CONF_OUTDOOR))
        if len(self._tracker.running) != waiting:
            self._store.async_delay_save(self._stored_data, STORAGE_SAVE_DELAY)
        if self.paused_until is not None and now >= self.paused_until:
            self._clear_pause()
            self._store.async_delay_save(self._stored_data, STORAGE_SAVE_DELAY)
        if self.evaluates_zones:
            self._zones.tick(now, {key: self.value(key) for key in self._zone_keys()})
        self._monitor.tick(
            now,
            dt_util.now(),
            {key: self.value(key) for key in self._monitor_keys()},
            self.legionella_temp,
            self.settings.high_output_from,
            cooling=self._cooling_tick if self.evaluates_cooling else None,
        )
        if self.evaluates_cooling:
            self._update_schedule(now)
        if now - self._zones_saved >= ZONES_SAVE_INTERVAL:
            self._zones_saved = now
            self._store.async_delay_save(self._stored_data, STORAGE_SAVE_DELAY)
        self._async_log_availability(now)
        self._async_check_alerts(now)
        self._async_follow_comparison(now)
        self._async_follow_target(now)
        if self._forecast_due(now):
            self.config_entry.async_create_background_task(
                self.hass, self._async_update_forecast(), f"{DOMAIN} forecast"
            )
        self.async_refresh_data()

    @callback
    def _async_log_availability(self, now: datetime) -> None:
        """Log once when the readings stop and once when they are back."""
        reachable = (
            self._is_on(CONF_CONNECTIVITY) and self._data_age(now) <= STALE_AFTER
        )
        if reachable == self._reachable:
            return
        self._reachable = reachable
        if reachable:
            _LOGGER.info("The heat pump delivers readings again")
        else:
            _LOGGER.info(
                "The heat pump is offline or delivers no new readings. "
                "Nothing is written until they are back"
            )

    @callback
    def async_refresh_data(self) -> None:
        """Recalculate all values and update the entities."""
        self.async_set_updated_data(self._calculate())

    @override
    async def _async_update_data(self) -> NibeGmData:
        """Return the calculated values."""
        self._async_check_conflicts()
        self._async_check_cooling_sources()
        return self._calculate()

    # --- Weather forecast ---------------------------------------------------

    @property
    def uses_forecast(self) -> bool:
        """Return whether the forecast takes part in the decision."""
        return self.weather is not None and bool(
            self.config_entry.options.get(CONF_USE_FORECAST, False)
        )

    def _forecast_due(self, now: datetime) -> bool:
        """Return whether a new forecast should be fetched."""
        if not self.uses_forecast:
            return False
        if self._forecast_tried is None:
            return True
        failed = self._forecast_fetched != self._forecast_tried
        interval = FORECAST_RETRY if failed else FORECAST_REFRESH
        return now - self._forecast_tried >= interval

    async def _async_update_forecast(self) -> None:
        """Fetch the hourly forecast. Errors only disable the forecast."""
        weather = self.weather
        if weather is None:
            return
        now = dt_util.utcnow()
        self._forecast_tried = now
        try:
            async with asyncio.timeout(FORECAST_TIMEOUT):
                response = await self.hass.services.async_call(
                    WEATHER_DOMAIN,
                    SERVICE_GET_FORECASTS,
                    {ATTR_ENTITY_ID: weather, "type": "hourly"},
                    blocking=True,
                    return_response=True,
                )
            self._forecast = self._parse_forecast(weather, response)
            self._forecast_fetched = now
        except Exception as err:  # noqa: BLE001
            # Weather integrations can raise anything. Without a forecast the
            # measured mean decides alone.
            _LOGGER.debug("No forecast available: %s", err)
        finally:
            self._forecast_known = True
        self.async_refresh_data()

    def _parse_forecast(
        self, weather: str, response: Any
    ) -> list[tuple[datetime, float]]:
        """Return the valid points of a forecast in degrees Celsius."""
        state = self.hass.states.get(weather)
        unit = state.attributes.get("temperature_unit") if state else None
        points: list[tuple[datetime, float]] = []
        for item in response[weather]["forecast"]:
            timestamp = dt_util.parse_datetime(str(item.get("datetime")))
            value = item.get("temperature")
            if timestamp is None or not isinstance(value, (int, float)):
                continue
            celsius = plausible(
                CONF_OUTDOOR,
                TemperatureConverter.convert(
                    value, unit or UnitOfTemperature.CELSIUS, UnitOfTemperature.CELSIUS
                ),
            )
            if celsius is not None:
                points.append((dt_util.as_utc(timestamp), celsius))
        if not points:
            raise ValueError("The forecast contains no temperatures")
        return points

    def _expected_temperature(self, now: datetime) -> float | None:
        """Return the expected temperature if the forecast is usable."""
        if (
            not self.uses_forecast
            or self._forecast_fetched is None
            or now - self._forecast_fetched > FORECAST_MAX_AGE
        ):
            return None
        return expected_temperature(
            self._forecast, self.number(CONF_OUTDOOR), now, self.settings.forecast
        )

    def _defrost_for_check(self) -> float | None:
        """Return the defrost signal for a decision.

        Without a reading of the alarm number, the other sensor is shown alone, so
        that the target stays visible. "protection_known" forbids the write then.
        """
        signal = self.number(CONF_DEFROST)
        if signal is None:
            return self._plausible(CONF_DEFROST, self._state(CONF_DEFROST))
        return signal

    @property
    def _lock_timer(self) -> float | None:
        """Return the start of the lock on a timer that does not follow the clock."""
        return self.hass.data.get(LOCK_TIMER)

    @_lock_timer.setter
    def _lock_timer(self, started: float | None) -> None:
        self.hass.data[LOCK_TIMER] = started

    def _lock_end(self, now: datetime) -> datetime | None:
        """Return when the lock after the last write is over, None without one.

        The clock can be wrong after a start and jump later. So the lock also has to
        be over by a timer that does not follow the clock.
        """
        ends = []
        if self.last_attempt is not None:
            if self.last_attempt <= now:
                ends.append(self.last_attempt + self.settings.lock)
            elif self._lock_timer is None:
                # The clock is behind, or it was ahead at the write. Nobody knows
                # which, so the whole lock time starts now.
                self._lock_timer = monotonic()
        if self._lock_timer is not None:
            passed = timedelta(seconds=monotonic() - self._lock_timer)
            end = now + self.settings.lock - passed
            # Both run at slightly different speeds. That is no jump.
            if not ends or end - ends[0] > CLOCK_JUMP:
                ends.append(end)
        return max(ends, default=None)

    def _snapshot(self, now: datetime) -> Snapshot:
        """Collect all readings for a decision."""
        lock_end = self._lock_end(now)
        start_state = self._state(CONF_START_VALUE)
        current = self.number(CONF_START_VALUE)
        connectivity = self._state(CONF_CONNECTIVITY)
        return Snapshot(
            now=now,
            mean=self._outdoor.mean(now - MEAN_WINDOW, now, MEAN_MIN_COVERAGE),
            current=int(current) if current is not None else None,
            heating_stop=self.number(CONF_HEATING_STOP),
            connected=connectivity is not None and connectivity.state == STATE_ON,
            outdoor=self.number(CONF_OUTDOOR),
            nibe_avg=self.number(CONF_NIBE_AVG),
            priority=self.number(CONF_PRIORITY),
            compressor_status=self.number(CONF_COMPRESSOR_STATUS),
            defrost=self._defrost_for_check(),
            supply=self.number(CONF_SUPPLY),
            supply_calc=self.number(CONF_SUPPLY_CALC),
            last_attempt=lock_end - self.settings.lock if lock_end else None,
            minimum=parse_attribute(start_state, ATTR_MIN),
            maximum=parse_attribute(start_state, ATTR_MAX),
            forecast=self._expected_temperature(now),
            alarm=self.has_alarm(),
            stale=self._data_age(now) > STALE_AFTER,
            blocked=self._is_on(CONF_BLOCK),
            protection_known=self._protection_known(),
        )

    def _calculate(self) -> NibeGmData:
        """Calculate the values of all entities."""
        now = dt_util.utcnow()
        today = dt_util.start_of_local_day()
        week = dt_util.start_of_local_day(
            today.date() - timedelta(days=today.weekday())
        )
        snapshot = self._snapshot(now)
        # First of all, because it sorts the starts that wait for their kind.
        cooling_active, cooling_season = self._cooling(now, snapshot)
        evaluation = evaluate(snapshot, self._active_settings(now))
        status = evaluation.result
        self._follow_outage(now, status)
        if self._busy:
            status = CheckResult.WAITING
        elif not self.enabled:
            status = CheckResult.DISABLED
        elif self._is_paused(now):
            status = CheckResult.PAUSED
        elif status is CheckResult.READY and not self._settling.over(
            now, self.settings.settle, evaluation.target
        ):
            status = CheckResult.SETTLING

        basis = DecisionBasis.MEASURED
        if snapshot.forecast_decides:
            basis = DecisionBasis.FORECAST
        elif self.uses_forecast and snapshot.forecast is None:
            basis = DecisionBasis.FORECAST_MISSING

        mean, maximum = frequency_mean_max(self._frequency, now - FREQUENCY_WINDOW, now)
        frequency = self.number(CONF_FREQUENCY)
        very_high = None if frequency is None else frequency > FREQUENCY_VERY_HIGH
        mode = None if snapshot.priority is None else round(snapshot.priority)
        mode_known = very_high is not None and mode is not None

        energy = energy_between(self._energy, self.energy_kind, today, now)
        heat = energy_between(self._heat, "power", today, now)
        add_heat = None
        add_heat_energy = None
        if CONF_ADD_HEAT in self._factors:
            add_heat = round(hours_above_zero(self._add_heat, today, now), 2)
            add_heat_energy = energy_between(self._add_heat, "power", today, now)

        cop_today = (
            round(heat / energy, 1)
            if heat is not None and energy and energy >= 1
            else None
        )

        day = compressor_day(self._frequency, self._priority, today, now)
        tracker = self._tracker
        run_length = self._run_length_window(now)
        cold_per_day = tracker.per_day(now, StartKind.COLD)
        defrosts_per_day = tracker.per_day(now, defrosts=True)
        counted = tracker.last_count is not None
        reference_room = self._reference_room.mean(
            now - REFERENCE_ROOM_WINDOW, now, REFERENCE_ROOM_COVERAGE
        )
        monitoring = self._monitoring(now, snapshot, energy, reference_room)
        measured, long = self._monitor.long_defrosts(now)
        mild = self._mild_defrosts(now)
        per_day = tracker.starts_per_day(now)
        return NibeGmData(
            status=status,
            target=evaluation.target,
            mean=None if snapshot.mean is None else round(snapshot.mean, 2),
            next_check=self._next_change(),
            last_attempt=self.last_attempt,
            last_check=self.last_check,
            last_result=self.last_result,
            errors=self.errors,
            writes=self.writes,
            enabled=self.enabled,
            degree_minutes=self.number(CONF_DEGREE_MINUTES),
            day=day,
            frequency_mean=None if mean is None else round(mean, 1),
            frequency_max=maximum,
            very_high_heating=(very_high and mode == 30) if mode_known else None,
            very_high_hot_water=(very_high and mode == 20) if mode_known else None,
            starts_today=tracker.count_starts(today) if counted else None,
            starts_week=tracker.count_starts(week) if counted else None,
            starts_14_days=(
                tracker.count_starts(now - STARTS_WINDOW) if counted else None
            ),
            starts_per_day=None if per_day is None else round(per_day, 1),
            cold_today=tracker.count_starts(today, StartKind.COLD),
            cold_week=tracker.count_starts(week, StartKind.COLD),
            after_defrost_today=tracker.count_starts(today, StartKind.AFTER_DEFROST),
            after_defrost_week=tracker.count_starts(week, StartKind.AFTER_DEFROST),
            switch_today=tracker.count_starts(today, StartKind.MODE_SWITCH),
            switch_week=tracker.count_starts(week, StartKind.MODE_SWITCH),
            defrosts_today=tracker.count_defrosts(today),
            defrosts_week=tracker.count_defrosts(week),
            cold_per_day=cold_per_day,
            after_defrost_per_day=tracker.per_day(now, StartKind.AFTER_DEFROST),
            switch_per_day=tracker.per_day(now, StartKind.MODE_SWITCH),
            defrosts_per_day=defrosts_per_day,
            runtime_per_start=run_length,
            runtime_per_start_today=self._run_length(
                # Cooling runs have their own figure, see "_cooling_figures".
                max(day.runtime - self._cooling_seconds_today(), 0.0),
                tracker.count_starts(today, StartKind.COLD),
            ),
            pause=self.pause,
            paused_until=self.paused_until,
            forecast=(
                None if snapshot.forecast is None else round(snapshot.forecast, 1)
            ),
            basis=basis,
            zone_days=self._zones.days,
            zones=self._zones.by_start_value(),
            zone_comparison=self._zones.comparison(),
            compare_zone=(
                self._comparison.zone if self._comparison else CompareZone.OFF
            ),
            compare_text=self._compare_text(now),
            supply_above_target=self._monitor.supply_above_target(today.date()),
            energy_today=None if energy is None else round(energy, 2),
            add_heat_today=add_heat,
            add_heat_energy_today=(
                None if add_heat_energy is None else round(add_heat_energy, 2)
            ),
            cop_today=cop_today,
            monitoring=monitoring,
            cooling_active=cooling_active,
            cooling_season=cooling_season,
            cooling_view=(
                cooling_view(self.view, cooling_season)
                if self.evaluates_cooling
                else None
            ),
            cooling_schedule=(
                self._schedule.view(today.date(), sun=self.pv_surplus_usable)
                if self.evaluates_cooling
                else None
            ),
            cooling_hints=self._cooling_hints(monitoring.cooling),
            view=self.view,
            **self._summary(
                snapshot,
                status,
                RatingValues(
                    cold_per_day=cold_per_day,
                    run_length=run_length,
                    runtime_min=self.settings.runtime_min,
                    runtime_good=self.settings.runtime_good,
                    outdoor_mean=snapshot.mean,
                    mild_from=self.settings.thresholds[0],
                    defrosts_per_day=defrosts_per_day,
                    defrost_longest=monitoring.defrost_longest,
                    defrosts_measured=measured,
                    defrosts_long=long,
                    defrosts_mild=mild.total,
                    defrosts_mild_per_day=mild.most_per_day,
                    defrosts_above_limit=mild.above_limit,
                    mild_defrost_limit=self.settings.mild_defrost_limit,
                    room=self.value(CONF_ROOM),
                    room_7d=monitoring.room_7d,
                    room_target=self.settings.room_target,
                    reference_room=reference_room,
                    reference_room_target=self.settings.reference_room_target,
                    cop_today=cop_today,
                    cop_month=monitoring.cop_month,
                    cop_earlier=monitoring.cop_earlier,
                    cop_band=monitoring.cop_band,
                    add_heat_hours=add_heat,
                    add_heat_margin_min=monitoring.add_heat_margin_min,
                    spread_low=monitoring.spread_low_today,
                    spread_high=monitoring.spread_high_today,
                    spread_high_minutes=monitoring.spread_high_minutes,
                    high_output_from=self.settings.high_output_from,
                    flow=monitoring.flow_today,
                    flow_minutes=monitoring.flow_minutes,
                    flow_min=self.settings.flow_min,
                    hot_water_top=monitoring.hot_water_top,
                    hot_water_min=self.settings.hot_water_min,
                    legionella_days=monitoring.legionella_days,
                    legionella_every=self.settings.legionella_days,
                    legionella_recorded_days=(
                        self._monitor.charging_days(dt_util.now().date())
                        if CONF_HOT_WATER_CHARGING in self.entities
                        else 0
                    ),
                    hot_water_share=monitoring.hw_share_today,
                    hot_water_starts=monitoring.hw_starts_week,
                    kwh_per_kd=monitoring.kwh_per_kd,
                    kwh_per_kd_previous=monitoring.kwh_per_kd_previous,
                    alarm=monitoring.alarm,
                    pump_type=self.pump_type,
                ),
            ),
        )

    def _follow_outage(self, now: datetime, result: CheckResult) -> None:
        """Remember since when the connection to the heat pump is gone."""
        if result is CheckResult.OFFLINE:
            self._outage_since = self._outage_since or now
        elif result is not CheckResult.MISSING_DATA:
            # Right after an outage, some readings come back a moment later.
            self._outage_since = None

    # --- Cooling (read only) -------------------------------------------------

    def _cooling_wanted(self) -> bool:
        """Return whether cooling is evaluated.

        "Automatic" means: as soon as the entity for "start cooling" is turned on
        in myUplink, or if the user selected a source for it. A source that was
        selected and is turned off later is named under "Repairs". Anything
        unexpected in the options counts as "automatic".
        """
        mode = self.config_entry.options.get(CONF_COOLING, COOLING_AUTO)
        if mode == COOLING_ON:
            return True
        if mode != COOLING_AUTO and mode in COOLING_MODES:
            return False
        # Sources that were found by themselves are always turned on.
        return CONF_COOLING_START in self.cooling_sources

    def cooling_missing(self) -> dict[str, str]:
        """Return the selected sources for cooling that are gone or turned off."""
        return {
            key: entity_id
            for key, entity_id in self.cooling_sources.items()
            if self._source_gone(entity_id)
        }

    def _source_gone(self, entity_id: str) -> bool:
        """Return whether an entity is turned off or no longer exists."""
        registered = er.async_get(self.hass).async_get(entity_id)
        if registered is not None:
            return registered.disabled
        # Entities without a registry entry appear a little later than this
        # integration while Home Assistant starts.
        return (
            self.hass.state is CoreState.running
            and self.hass.states.get(entity_id) is None
        )

    def cooling_source_available(self, key: str) -> bool:
        """Return whether a source for cooling is selected and usable."""
        return key in self.cooling_sources and key not in self.cooling_missing()

    def cooling_source(self, key: str) -> str | None:
        """Return a source for cooling unless it is gone or turned off."""
        return self.cooling_sources[key] if self.cooling_source_available(key) else None

    def cooling_figure_usable(self, source: str | None) -> bool:
        """Return whether a figure for cooling still has its source.

        The dew point needs the humidity and the temperature of the room.
        """
        if source is None:
            return True
        if source in self.dew_sources:
            return not any(map(self._source_gone, self.dew_sources.values()))
        return self.cooling_source_available(source)

    @callback
    def _async_check_cooling_sources(self) -> None:
        """Name the entities to turn on if a source for cooling is missing."""
        missing = self.cooling_missing() if self.evaluates_cooling else {}
        self._async_name_missing(ISSUE_COOLING_SOURCE, missing.values())
        # Empty unless cooling is evaluated and both sensors are selected
        self._async_name_missing(
            ISSUE_DEW_SOURCE, filter(self._source_gone, self.dew_sources.values())
        )

    @callback
    def _async_name_missing(self, issue: str, missing: Iterable[str]) -> None:
        """Show a repair issue that names the missing entities, or remove it."""
        entities = sorted(set(missing))
        if not entities:
            ir.async_delete_issue(self.hass, DOMAIN, issue)
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=issue,
            translation_placeholders={
                "entities": "\n".join(f"- `{item}`" for item in entities)
            },
        )

    def _cooling(
        self, now: datetime, snapshot: Snapshot
    ) -> tuple[bool | None, bool | None]:
        """Return whether cooling is running and whether it is cooling season."""
        if not self.evaluates_cooling:
            return None, None
        readings = CoolingReadings(
            priority=snapshot.priority,
            frequency=self.number(CONF_FREQUENCY),
            has_frequency=CONF_FREQUENCY in self.entities,
            compressor_status=snapshot.compressor_status,
            supply=snapshot.supply,
            return_line=self.number(CONF_RETURN),
            defrost=snapshot.defrost,
            outdoor_avg=snapshot.nibe_avg,
            heating_stop=snapshot.heating_stop,
        )
        active = self._detector.update(now, readings)
        self._compressor = compressor_state(readings)
        self._follow_runs(now, snapshot, active, self._compressor)
        source = self.cooling_sources.get(CONF_COOLING_START)
        if source is None:
            return active, None
        cooling = active is True
        before = self._season.active
        season = self._season.update(
            now,
            snapshot.nibe_avg,
            self._cooling_number(CONF_COOLING_START),
            cooling=cooling,
        )
        if season != before or cooling != self._was_cooling:
            self._store.async_delay_save(self._stored_data, STORAGE_SAVE_DELAY)
        self._was_cooling = cooling
        return active, season

    def _follow_runs(
        self,
        now: datetime,
        snapshot: Snapshot,
        active: bool | None,
        compressor: bool | None,
    ) -> None:
        """Follow the cooling runs and sort the starts that wait for their kind."""
        switched = other_mode(snapshot.priority)
        event = self._runs.update(
            now,
            cooling=active,
            compressor=compressor,
            switched=switched,
            supply=snapshot.supply,
            supply_min=self.settings.cooling_supply_min,
        )
        if event is not None:
            self._monitor.cooling_run(
                dt_util.as_local(now),
                started=event is RunEvent.STARTED,
                ended=event is not RunEvent.STARTED,
                aborted=event is RunEvent.ABORTED,
            )
        # A run that hands over to hot water or heating says nothing about the hour.
        if event in (RunEvent.ENDED, RunEvent.ABORTED) and not switched:
            self._schedule.add_run(
                dt_util.as_local(now),
                self._runs.length,
                aborted=event is RunEvent.ABORTED,
            )
        if active is True or self._runs.running:
            self._cooling_seen = now
        seen = self._cooling_seen
        sorted_now = self._tracker.resolve_pending(
            now,
            cooling=self._runs.running,
            other_mode=switched,
            detected=seen is not None and timedelta(0) <= now - seen <= COOLING_RECENT,
        )
        if event is not None or sorted_now:
            self._store.async_delay_save(self._stored_data, STORAGE_SAVE_DELAY)
        start = self._cooling_number(CONF_COOLING_START)
        _dew, margin = self._dew_point(snapshot.supply)
        self._cooling_tick = CoolingTick(
            active=active is True,
            # Without a reading of the compressor, no runtime is added.
            running=self._runs.running and compressor is True,
            cold_meter=self._cold_meter(),
            target=self._cooling_number(CONF_COOLING_SUPPLY_CALC),
            dew_close=margin is not None and margin < DEW_POINT_MARGIN,
            warm=(
                snapshot.nibe_avg is not None
                and start is not None
                and snapshot.nibe_avg >= start
            ),
        )

    def _cooling_number(self, key: str) -> float | None:
        """Return the current value of a source for cooling."""
        entity_id = self.cooling_sources.get(key)
        state = self.hass.states.get(entity_id) if entity_id else None
        return self._plausible(key, state)

    @property
    def pv_surplus_usable(self) -> bool:
        """Return whether the sensor for solar surplus is selected and there."""
        return self.pv_surplus is not None and not self._source_gone(self.pv_surplus)

    def _surplus(self) -> float | None:
        """Return the solar surplus in kW."""
        state = self.hass.states.get(self.pv_surplus) if self.pv_surplus else None
        value = parse_number(state)
        unit = unit_of(state)
        if value is None or unit not in PowerConverter.VALID_UNITS:
            return None
        surplus = PowerConverter.convert(value, unit, UnitOfPower.KILO_WATT)
        low, high = POWER_LIMITS
        return surplus if low <= surplus <= high else None

    def _update_schedule(self, now: datetime) -> None:
        """Collect the readings for the suggested schedule. Nothing is written."""
        local = dt_util.as_local(now)
        previous, self._schedule_tick = self._schedule_tick, now
        surplus = self._surplus()
        if (
            surplus is not None
            and previous is not None
            and self._compressor is False
            and timedelta(0) < now - previous <= MAX_GAP
        ):
            seconds = (now - previous).total_seconds()
            self._schedule.add_sun(local, seconds, surplus)
        if self._schedule.update(
            local.date(),
            self.settings.cooling_runtime_good,
            use_sun=self.pv_surplus_usable,
        ):
            self._store.async_delay_save(self._stored_data, STORAGE_SAVE_DELAY)

    def _cooling_hint(self) -> bool | None:
        """Tell the start counter whether a new start can belong to cooling.

        True: a cooling run is going on. False: the heat pump may be about to
        cool, because it is too warm for heating and it makes no hot water.
        None: cooling is not evaluated or out of the question.
        """
        if not self.evaluates_cooling:
            return None
        if self._runs.running:
            return True
        average = self.number(CONF_NIBE_AVG)
        stop = self.number(CONF_HEATING_STOP)
        if average is None or stop is None or average <= stop:
            return None
        return None if other_mode(self.number(CONF_PRIORITY)) else False

    def _cold_meter(self) -> float | None:
        """Return the counter of the cooling energy in kWh."""
        entity_id = self.cooling_sources.get(CONF_COOLING_ENERGY)
        state = self.hass.states.get(entity_id) if entity_id else None
        value = parse_number(state)
        if state is None or value is None:
            return None
        # Without a unit, the counter is in kWh.
        if state.attributes.get(ATTR_UNIT_OF_MEASUREMENT) is not None:
            unit = unit_of(state)
            if unit not in EnergyConverter.VALID_UNITS:
                return None
            value = EnergyConverter.convert(value, unit, UnitOfEnergy.KILO_WATT_HOUR)
        low, high = ENERGY_LIMITS
        return value if low <= value <= high else None

    def _cooling_seconds_today(self) -> float:
        """Return how long the compressor cooled today."""
        day = self._monitor.days.get(dt_util.now().date().isoformat())
        return 0.0 if day is None else day.get("cool_runtime")

    def _dew_point(self, supply: float | None) -> tuple[float | None, float | None]:
        """Return the dew point in the room and how far the supply is above it."""
        if not self.dew_sources:
            return None, None
        humidity = parse_number(self.hass.states.get(self.dew_sources[CONF_HUMIDITY]))
        room = self.hass.states.get(self.dew_sources[CONF_DEW_ROOM])
        temperature = self._plausible(CONF_DEW_ROOM, room)
        unit = unit_of(room)
        if temperature is not None and unit in TemperatureConverter.VALID_UNITS:
            temperature = TemperatureConverter.convert(
                temperature, unit, UnitOfTemperature.CELSIUS
            )
        dew = dew_point(temperature, humidity)
        if dew is None:
            return None, None
        margin = None if supply is None else round(supply - dew, 1)
        return round(dew, 1), margin

    def _cooling_starts(self, local_day: date) -> int:
        """Return the cooling starts of a day.

        The start counter of the heat pump also sees runs that are over before
        myUplink reports them. The runs seen here also count a start that the
        counter gave another kind. The higher one counts.
        """
        day = self._monitor.days.get(local_day.isoformat())
        return max(
            self._tracker.count_starts(
                dt_util.start_of_local_day(local_day),
                StartKind.COOLING,
                dt_util.start_of_local_day(local_day + timedelta(days=1)),
            ),
            round(day.get("cool_runs")) if day else 0,
        )

    def _cooling_figures(self, snapshot: Snapshot) -> CoolingFigures:
        """Work out the figures for cooling. Empty unless cooling is evaluated."""
        if not self.evaluates_cooling:
            return CoolingFigures()
        monitor = self._monitor
        today = dt_util.now().date()
        starts = [0] * COOLING_DAYS
        sums = dict.fromkeys(
            ("cool_runtime", "cool_ends", "cool_aborts", "cool_cold", "cool_energy"),
            0.0,
        )
        for offset in range(COOLING_DAYS):
            date = today - timedelta(days=offset)
            day = monitor.days.get(date.isoformat())
            starts[offset] = self._cooling_starts(date)
            for key in sums:
                sums[key] += day.get(key) if day else 0.0
        day = monitor.days.get(today.isoformat())
        yesterday = monitor.days.get((today - timedelta(days=1)).isoformat())

        def mean(key: str) -> float | None:
            if day is None or day.get(f"{key}_s") <= 0:
                return None
            return round(day.get(key) / day.get(f"{key}_s"), 1)

        def today_sum(key: str) -> float:
            return 0.0 if day is None else day.get(key)

        def per_start(seconds: float, count: int) -> float | None:
            return round(seconds / count / 60) if count else None

        metered = self.cooling_source_available(CONF_COOLING_ENERGY)
        electricity = self.energy_kind is not None
        degree_days = None if yesterday is None else yesterday.cooling_degree_days
        dew, margin = self._dew_point(snapshot.supply)
        return CoolingFigures(
            starts_today=starts[0],
            runtime_today=round(today_sum("cool_runtime") / 3600, 2),
            runtime_per_start_today=per_start(today_sum("cool_runtime"), starts[0]),
            runtime_per_start=per_start(sums["cool_runtime"], sum(starts)),
            aborts_today=round(today_sum("cool_aborts")),
            abort_share=(
                round(sums["cool_aborts"] / sums["cool_ends"] * 100)
                if sums["cool_ends"]
                else None
            ),
            spread_today=mean("cool_spread"),
            flow_today=mean("cool_flow"),
            frequency_today=mean("cool_frequency"),
            cold_today=round(today_sum("cool_cold"), 1) if metered else None,
            electricity_today=(
                round(today_sum("cool_energy"), 2) if electricity else None
            ),
            # The counter of the cooling energy counts in coarse steps. Over
            # several days the steps matter less.
            performance=(
                round(sums["cool_cold"] / sums["cool_energy"], 1)
                if metered and sums["cool_energy"] >= 1 and sums["cool_cold"] > 0
                else None
            ),
            degree_days=None if degree_days is None else round(degree_days, 1),
            supply_min=self.settings.cooling_supply_min,
            dew_point=dew,
            dew_point_margin=margin,
        )

    def _cooling_hints(self, figures: CoolingFigures) -> list[Hint]:
        """Return the hints for cooling. Empty unless cooling is evaluated."""
        if not self.evaluates_cooling:
            return []
        today = dt_util.now().date()
        dates = [
            today - timedelta(days=offset) for offset in range(WARM_DAYS_WINDOW + 1)
        ]
        days = [self._monitor.days.get(item.isoformat(), Day()) for item in dates]
        starts = [self._cooling_starts(item) for item in dates]
        week = days[:COOLING_DAYS]
        # Today is not over yet, so only the days before it count for the mean.
        cooled_starts = [count for count in starts[1:COOLING_DAYS] if count]
        target_time = sum(day.get("cool_target_s") for day in week)
        # The counter of the cooling energy also sees what the detection misses,
        # and the detection works without a reading of the compressor.
        cooled = any(starts) or any(
            day.get(key) > 0
            for day in days
            for key in ("cool_active_s", "cool_runtime", "cool_ends", "cool_cold")
        )
        warm = sum(day.get("cool_warm_s") >= WARM_HOURS * 3600 for day in days[1:])
        settings = self.settings
        return cooling_hints(
            HintValues(
                supply_min=settings.cooling_supply_min,
                runtime_good=settings.cooling_runtime_good,
                starts_max=settings.cooling_starts_max,
                flow_min=settings.cooling_flow_min,
                runs=round(sum(day.get("cool_ends") for day in week)),
                abort_share=figures.abort_share,
                runtime_per_start=figures.runtime_per_start,
                starts_per_day=(
                    sum(cooled_starts) / len(cooled_starts) if cooled_starts else None
                ),
                supply_target=(
                    sum(day.get("cool_target") for day in week) / target_time
                    if target_time > 0
                    else None
                ),
                flow=figures.flow_today,
                flow_minutes=days[0].get("cool_flow_s") / 60,
                dew_minutes=days[0].get("cool_dew_s") / 60,
                idle_warm_days=0 if cooled else warm,
                curve_first=self._schedule.reason is Reason.EVERYWHERE,
            ),
            self.texts,
        )

    async def async_set_view(self, view: str) -> None:
        """Choose which charts the dashboard shows. Nothing is written."""
        self.view = valid_view(view)
        await self._store.async_save(self._stored_data())
        self.async_refresh_data()

    def _summary(
        self,
        snapshot: Snapshot,
        status: CheckResult,
        values: RatingValues,
    ) -> dict[str, Any]:
        """Rate the values and describe the situation in simple sentences."""
        rows = rate_checks(values, self.texts)
        level, text = build_summary(
            now=dt_util.now(),
            enabled=self.enabled,
            short_outage=(
                self._outage_since is not None
                and snapshot.now - self._outage_since < SHORT_OUTAGE
            ),
            status=status,
            last_result=self.last_result,
            paused_until=(
                dt_util.as_local(self.paused_until) if self.paused_until else None
            ),
            mean=snapshot.mean,
            heating_stop=snapshot.heating_stop,
            current=snapshot.current,
            stages=self._active_settings(snapshot.now).stages,
            next_change=(
                dt_util.as_local(change)
                if (change := self._next_change()) is not None
                else None
            ),
            rows=rows,
            t=self.texts,
        )
        return {
            "summary": level.key,
            "summary_text": text,
            "checks": [row.as_dict() for row in rows],
            "pump_type": self.pump_type,
        }

    def _monitoring(
        self,
        now: datetime,
        snapshot: Snapshot,
        energy: float | None,
        reference_room: float | None,
    ) -> Monitoring:
        """Evaluate the long-term monitoring."""
        monitor = self._monitor
        local = dt_util.now()
        today = local.date()
        day = monitor.days.get(today.isoformat())
        settings = self.settings

        threshold = margin = margin_min = None
        if snapshot.current is not None:
            threshold = snapshot.current - settings.add_heat_diff
            gm = self.number(CONF_DEGREE_MINUTES)
            margin = None if gm is None else gm - threshold
            if day is not None and day.gm_min is not None:
                margin_min = day.gm_min - threshold

        def today_mean(key: str) -> float | None:
            if day is None or day.get(f"{key}_s") <= 0:
                return None
            return round(day.get(key) / day.get(f"{key}_s"), 1)

        hw_energy = day.get("hw_energy") if day else None
        share = (
            round(hw_energy / energy, 2)
            if hw_energy is not None and energy and energy >= 1
            else None
        )
        legionella_days = None
        if monitor.legionella is not None:
            legionella_days = round((now - monitor.legionella) / timedelta(days=1), 1)
        defrost = monitor.defrost_stats(now)
        months = monitor.months(cooling=self.evaluates_cooling)
        this_month = local.strftime("%Y-%m")
        current = next((row for row in months if row["month"] == this_month), None)
        previous = next((row for row in months if row["month"] < this_month), None)
        cop_month = cop_earlier = cop_band = None
        outdoor_7d = monitor.mean_of(today, 7, "outdoor")
        band_source = snapshot.mean if snapshot.mean is not None else outdoor_7d
        if band_source is not None:
            cop_band = band_of(band_source)
            cop_month, cop_earlier = monitor.cop_compared(this_month, cop_band)
        room_7d = monitor.mean_of(today, 7, "room")
        cold_per_day = self._tracker.per_day(now, StartKind.COLD)
        return Monitoring(
            alarm=self.has_alarm(),
            blocked=self._is_on(CONF_BLOCK),
            data_age=self._data_age(now)
            // timedelta(minutes=DATA_AGE_STEP)
            * DATA_AGE_STEP,
            add_heat_threshold=threshold,
            add_heat_margin=margin,
            gm_min_today=None if day is None else day.gm_min,
            add_heat_margin_min=margin_min,
            spread_today=today_mean("spread"),
            spread_low_today=today_mean("spread_low"),
            spread_high_today=today_mean("spread_high"),
            spread_high_minutes=(0.0 if day is None else day.get("spread_high_s") / 60),
            flow_today=today_mean("flow"),
            flow_minutes=0.0 if day is None else day.get("flow_s") / 60,
            hw_charges_today=None if day is None else round(day.get("hw_charges")),
            hw_starts_today=None if day is None else round(day.get("hw_starts")),
            hw_soon_today=None if day is None else round(day.get("hw_soon")),
            hw_starts_week=monitor.hot_water_starts(today),
            hw_runtime_today=(
                None if day is None else round(day.get("hw_runtime") / 60)
            ),
            hw_energy_today=None if hw_energy is None else round(hw_energy, 2),
            hw_share_today=share,
            hot_water_top=self.number(CONF_HOT_WATER_TOP),
            legionella_last=monitor.legionella,
            legionella_days=legionella_days,
            defrost_duration=defrost["duration_min"],
            defrost_longest=defrost["longest_min"],
            defrost_interval=defrost["interval_min"],
            defrost_bands=monitor.defrost_bands(now, today),
            months=months,
            cop_bands=monitor.cop_bands(),
            cop_month=cop_month,
            cop_earlier=cop_earlier,
            cop_band=cop_band,
            kwh_per_kd=None if current is None else current["kwh_per_kd"],
            kwh_per_kd_previous=None if previous is None else previous["kwh_per_kd"],
            room_7d=room_7d,
            outdoor_7d=outdoor_7d,
            curve_advice=curve_advice(
                room_7d,
                settings.room_target,
                reference_room,
                settings.reference_room_target,
            ),
            cold_per_year=(
                None if cold_per_day is None else round(cold_per_day * DAYS_PER_YEAR)
            ),
            changes=list(reversed(monitor.changes)),
            days=len(monitor.days),
            cooling=self._cooling_figures(snapshot),
        )

    @property
    def texts(self) -> Texts:
        """Return the texts in the configured language."""
        return select_texts(self.config_entry.options, self.hass.config.language)

    @property
    def legionella_temp(self) -> float:
        """Return the legionella temperature, from the heat pump if known."""
        value = self.number(CONF_LEGIONELLA)
        return value if value is not None else self.settings.legionella_temp

    def has_alarm(self) -> bool:
        """Return True if the heat pump reports an alarm.

        During a defrost it reports the alarm number 183. That is no alarm.
        """
        return self._is_on(CONF_ALARM) or self._alarm_code() is not None

    def _alarm_code(self) -> int | None:
        """Return the number of the active alarm, None without an alarm."""
        code = self.number(CONF_ALARM_COUNT)
        if code is None or code <= 0 or round(code) == ALARM_CODE_DEFROST:
            return None
        return round(code)

    def _protection_known(self) -> bool:
        """Return whether every selected sensor for a protection says something.

        A sensor for the alarm or the utility lock that is gone or unavailable
        must not count as "no alarm" or "not locked".
        """
        return all(
            (state := self._state(key)) is not None
            and state.state in (STATE_ON, STATE_OFF)
            for key in (CONF_ALARM, CONF_BLOCK)
            if key in self.entities
        ) and (
            CONF_ALARM_COUNT not in self.entities
            or self.number(CONF_ALARM_COUNT) is not None
        )

    # --- Push messages ------------------------------------------------------

    def _alert_conditions(self, now: datetime) -> dict[str, tuple[bool, str, str]]:
        """Return each alert with its condition, title and text."""
        gm = self.number(CONF_DEGREE_MINUTES)
        current = self.number(CONF_START_VALUE)
        threshold = None if current is None else current - self.settings.add_heat_diff
        add_heat = self.value(CONF_ADD_HEAT)
        priority = self.number(CONF_PRIORITY)
        charging = self.number(CONF_HOT_WATER_CHARGING)
        # During the legionella run the heater is meant to help. Without the
        # charging sensor every hot water run counts as such.
        legionella = (
            priority is not None
            and round(priority) == PRIORITY_HOT_WATER
            and (charging is None or charging >= self.legionella_temp - LEGIONELLA_BAND)
        )
        top = self.number(CONF_HOT_WATER_TOP)
        connected = self._is_on(CONF_CONNECTIVITY)
        code = self._alarm_code()
        dew, margin = self._dew_point(self.number(CONF_SUPPLY))
        return {
            "dew_point": (
                # Only while the heat pump cools. A cold floor in winter is no
                # risk, the air is dry then.
                self._cooling_tick is not None
                and self._cooling_tick.active
                and margin is not None
                and margin < DEW_POINT_MARGIN,
                self.texts("💧 Nibe: Taupunkt zu nah", "💧 Nibe: dew point too close"),
                self.texts(
                    f"Das Wasser zum Fußboden ist nur {self.texts.number(margin)} K "
                    f"wärmer als der Taupunkt im Raum ({self.texts.number(dew)} °C). "
                    f"Unter {DEW_POINT_MARGIN:.0f} K kann der Boden feucht werden. "
                    "Stell den Mindestvorlauf für die Kühlung höher (VVM 320: Menü "
                    "1.9.3.2) oder lüfte bei schwülem Wetter weniger.",
                    f"The water to the floor is only {self.texts.number(margin)} K "
                    f"warmer than the dew point in the room "
                    f"({self.texts.number(dew)} °C). Below {DEW_POINT_MARGIN:.0f} K "
                    "the floor can get damp. Raise the minimum supply temperature "
                    "for cooling (VVM 320: menu 1.9.3.2) or air the house less in "
                    "humid weather.",
                ),
            ),
            "alarm": (
                self.has_alarm(),
                self.texts("❗ Nibe: Alarm der Wärmepumpe", "❗ Nibe: heat pump alarm"),
                self.texts(
                    "Die Wärmepumpe meldet einen Alarm",
                    "The heat pump reports an alarm",
                )
                + (
                    self.texts(f" (Nummer {code})", f" (number {code})")
                    if code is not None
                    else ""
                )
                + self.texts(
                    ". Details in der myUplink-App. Die GM-Automatik schreibt "
                    "solange nichts.",
                    ". You find details in the myUplink app. Until it is "
                    "solved, the automation writes nothing.",
                ),
            ),
            "stale": (
                connected and self._data_age(now) > STALE_AFTER,
                self.texts("⚠️ Nibe: keine neuen Messwerte", "⚠️ Nibe: no new readings"),
                (
                    self.texts(
                        "Seit über einer Stunde kommen keine neuen Werte von myUplink. "
                        "Die GM-Automatik schreibt solange nichts. Prüfe myUplink und "
                        "das Internet.",
                        "No new values from myUplink for more than an hour. "
                        "Until they come back, the automation writes nothing. "
                        "Check myUplink and your internet.",
                    )
                ),
            ),
            "add_heat": (
                add_heat is not None and add_heat > ADD_HEAT_ON and not legionella,
                self.texts(
                    "⚠️ Nibe: Heizstab läuft", "⚠️ Nibe: additional heat is running"
                ),
                (
                    self.texts(
                        "Der elektrische Heizstab hilft außerhalb des "
                        "Legionellenschutzes "
                        "aus. Das kostet viel Strom. Prüfe Schmutzfilter und "
                        "Heizkurve.",
                        "The electric immersion heater is helping out, and not "
                        "for the legionella protection. That uses a lot of "
                        "electricity. Check the dirt filter and the heating "
                        "curve.",
                    )
                ),
            ),
            "add_heat_margin": (
                gm is not None
                and threshold is not None
                and gm - threshold < MARGIN_PROBLEM,
                self.texts(
                    "⚠️ Nibe: Heizstab kurz vor dem Einsatz",
                    "⚠️ Nibe: additional heat about to start",
                ),
                (
                    self.texts(
                        f"Die Gradminuten ({self.texts.number(gm)} GM) liegen "
                        "weniger als "
                        f"{MARGIN_PROBLEM} GM "
                        f"über dem Einsatzpunkt des Heizstabs "
                        f"({self.texts.number(threshold)} GM). An sehr "
                        "kalten Tagen kann das vorkommen. Passiert es öfter, prüfe "
                        "Schmutzfilter und Heizkurve oder frag deinen Heizungsbauer.",
                        f"The degree minutes ({self.texts.number(gm)} DM) are less "
                        "than "
                        f"{MARGIN_PROBLEM} DM above the point where the "
                        f"additional heat starts ({self.texts.number(threshold)} DM). "
                        "This can happen on very cold days. If it happens more often, "
                        "check the dirt filter and the heating curve or ask your "
                        "heating installer.",
                    )
                ),
            ),
            "hot_water_cold": (
                top is not None and top < self.settings.hot_water_min,
                self.texts(
                    "🚿 Nibe: Warmwasser zu kalt", "🚿 Nibe: hot water too cold"
                ),
                (
                    self.texts(
                        f"Oben im Speicher (BT7) sind nur {self.texts.number(top)} "
                        "°C, seit über 2 "
                        "Stunden "
                        f"unter {self.settings.hot_water_min:.0f} °C. Prüfe die "
                        "Warmwasser-Einstellungen in der myUplink-App.",
                        f"The top of the tank (BT7) is only "
                        f"{self.texts.number(top)} °C, below "
                        f"{self.settings.hot_water_min:.0f} °C "
                        "for more than 2 hours. Check the hot water settings in "
                        "the myUplink app.",
                    )
                ),
            ),
        }

    @callback
    def _async_check_alerts(self, now: datetime) -> None:
        """Send a push once a condition holds long enough. Once per episode."""
        if self._script is None:
            return
        for name, (active, title, text) in self._alert_conditions(now).items():
            if not active or name not in self.settings.alerts:
                if name in self._alerts_sent and name == "alarm":
                    self._send(
                        self.texts("✅ Nibe: Alarm beendet", "✅ Nibe: alarm ended"),
                        self.texts(
                            "Die Wärmepumpe meldet keinen Alarm.",
                            "The heat pump no longer reports an alarm.",
                        ),
                    )
                self._alert_since.pop(name, None)
                self._alerts_sent.discard(name)
                continue
            since = self._alert_since.setdefault(name, now)
            if name not in self._alerts_sent and now - since >= ALERT_DELAYS[name]:
                self._alerts_sent.add(name)
                self._send(title, text)

    def _mild_defrosts(self, now: datetime) -> MildDefrosts:
        """Count the defrosts in mild weather, by local day."""
        return self._monitor.mild_defrosts(
            now, dt_util.get_default_time_zone(), self.settings.mild_defrost_limit
        )

    @callback
    def _async_defrost_alert(self, timestamp: datetime) -> None:
        """Warn when a defrost begins and there are too many in mild weather.

        Same rules as in the overview. But the overview looks back 14 days, while a
        message needs a new reason: this defrost itself has to be one of them.
        """
        if "defrost" not in self.settings.alerts or self._script is None:
            return
        last = self._alert_since.get("defrost")
        if last is not None and timestamp - last < DEFROST_ALERT_GAP:
            return
        outdoor = self.number(CONF_OUTDOOR)
        if outdoor is None or outdoor <= MILD_DEFROST_FROM:
            return
        mild = self._mild_defrosts(timestamp)
        above_limit = (
            mild.above_limit if outdoor > self.settings.mild_defrost_limit else 0
        )
        if mild_defrosts_unusual(mild.today, above_limit):
            self._alert_since["defrost"] = timestamp
            self._send(
                self.texts("❄️ Nibe: auffällige Abtauung", "❄️ Nibe: unusual defrost"),
                mild_defrosts_hint(self.texts),
            )

    def _send(self, title: str, text: str) -> None:
        """Send a notification in the background."""
        self.config_entry.async_create_background_task(
            self.hass, self._async_notify(title, text), f"{DOMAIN} alert"
        )

    def _is_on(self, key: str) -> bool:
        """Return True if a binary source is on."""
        state = self._state(key)
        return state is not None and state.state == STATE_ON

    def _data_age(self, now: datetime) -> timedelta:
        """Return how old the freshest fast reading is.

        myUplink reports every minute. If even the freshest of these readings is
        old, the connection is stuck although it reports itself as online.
        """
        ages = [
            now - state.last_reported
            for key in FRESH_KEYS
            if (state := self._state(key)) is not None
        ]
        return min(ages, default=timedelta(0))

    @staticmethod
    def _run_length(runtime: float, cold_starts: int) -> float | None:
        """Return the minutes per cold start or None without a start."""
        return round(runtime / cold_starts / 60) if cold_starts else None

    def _run_length_window(self, now: datetime) -> float | None:
        """Return the average run length of the last 14 days.

        Starts after a defrost or a mode switch continue a run, so only cold
        starts count. The window is cut to the readings that are available.
        """
        start = self._tracker.window_start(now)
        first = self._frequency.first
        if start is None or first is None:
            return None
        start = max(start, first)
        if now - start < timedelta(days=1):
            return None
        runtime = hours_above_zero(self._frequency, start, now) * 3600
        if self.evaluates_cooling:
            # Cooling runs have their own figure and their own starts.
            runtime = max(
                runtime
                - self._monitor.cooling_runtime(dt_util.as_local(start), dt_util.now()),
                0.0,
            )
        return self._run_length(
            runtime, self._tracker.count_starts(start, StartKind.COLD)
        )

    def _next_change(self) -> datetime | None:
        """Return when a new value may be written, None if none is needed."""
        if not self.enabled or self._settling.since is None:
            return None
        times = [self._settling.since + self.settings.settle]
        if (lock_end := self._lock_end(dt_util.utcnow())) is not None:
            times.append(lock_end)
        times += [time for time in (self.paused_until, self._not_before) if time]
        return max(times)

    # --- Control ------------------------------------------------------------

    async def async_set_enabled(self, enabled: bool) -> None:
        """Turn the automation on or off."""
        self.enabled = enabled
        if enabled:
            self.errors = 0
            ir.async_delete_issue(self.hass, DOMAIN, ISSUE_SELF_DISABLED)
        self._async_check_conflicts()
        await self._store.async_save(self._stored_data())
        self.async_refresh_data()

    def _is_paused(self, now: datetime) -> bool:
        """Return whether a pause is active."""
        return self.paused_until is not None and now < self.paused_until

    @callback
    def _clear_pause(self) -> None:
        """End the pause."""
        self.pause = PAUSE_OFF
        self.paused_until = None

    async def async_set_pause(self, option: str) -> None:
        """Start a pause of the given length or end it."""
        if option == PAUSE_OFF:
            self._clear_pause()
        else:
            self.pause = option
            self.paused_until = dt_util.utcnow() + timedelta(days=PAUSE_DAYS[option])
        await self._store.async_save(self._stored_data())
        self.async_refresh_data()

    async def async_set_use_forecast(self, enabled: bool) -> None:
        """Let the forecast take part in the decision or not."""
        self.async_change_setting(CONF_USE_FORECAST, enabled)
        if enabled:
            await self._async_update_forecast()

    # --- Guided comparison of two start values ------------------------------

    def _active_settings(self, now: datetime) -> Settings:
        """Return the settings with the start value that has its turn this week."""
        if self._comparison is None:
            return self.settings
        index = self._comparison.zone.position
        active = self._comparison.value(now)
        resting = (
            self._comparison.second
            if active == self._comparison.normal
            else self._comparison.normal
        )
        warm, mild, cold = (
            active if position == index else value
            for position, value in enumerate(self.settings.stages)
        )
        return replace(
            self.settings, stages=(warm, mild, cold), resting=(resting, index)
        )

    def _drop_unfit_comparison(self) -> None:
        """Forget a comparison that does not fit the settings any more."""
        item = self._comparison
        if item is not None and (
            not self.evaluates_zones
            or self.settings.stages[item.zone.position] != item.normal
            or not fits(item.zone, item.second, self.settings.stages)
            or not item.plausible(dt_util.utcnow())
        ):
            self._comparison = None

    async def async_set_comparison(self, option: str) -> None:
        """Start or end a comparison. This alone never writes to the heat pump."""
        zone = CompareZone(option)
        second = self.settings.compare_value
        if zone is not CompareZone.OFF and not fits(zone, second, self.settings.stages):
            # A comparison that is already running goes on.
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="compare_value_unfit"
            )
        self._end_comparison(finished=False)
        if zone is not CompareZone.OFF:
            self._comparison = Comparison(
                zone,
                self.settings.stages[zone.position],
                second,
                dt_util.utcnow().replace(microsecond=0),
            )
        await self._store.async_save(self._stored_data())
        self.async_refresh_data()

    @callback
    def _end_comparison(self, *, finished: bool) -> None:
        """End a comparison. The normal start value counts again."""
        if (item := self._comparison) is None:
            return
        self._comparison, self._compared = None, item
        self._store.async_delay_save(self._stored_data, STORAGE_SAVE_DELAY)
        if finished:
            self._send(
                self.texts(
                    "Nibe: Vergleich der Startwerte fertig",
                    "Nibe: comparison of the start values finished",
                ),
                self._compare_text(dt_util.utcnow()).replace("**", ""),
            )

    @callback
    def _async_follow_comparison(self, now: datetime) -> None:
        """End the comparison once there is enough data or its time is over."""
        if (item := self._comparison) is None:
            return
        if not item.plausible(now):
            self._end_comparison(finished=False)
        elif item.over(now, compare(self._zones.buckets, item.normal, item.second)):
            self._end_comparison(finished=True)

    def _compare_text(self, now: datetime) -> str:
        """Describe the running or the last comparison in simple sentences."""
        item = self._comparison or self._compared
        if item is None:
            return ""
        return describe(
            item,
            compare(self._zones.buckets, item.normal, item.second),
            dt_util.as_local(now),
            running=self._comparison is not None,
            t=self.texts,
        )

    async def async_reset_zones(self) -> None:
        """Start the evaluation per start value from scratch."""
        self._zones = ZoneEvaluation(
            energy_kind=self.energy_kind, sources=self._zone_sources()
        )
        await self._store.async_save(self._stored_data())
        self.async_refresh_data()

    @callback
    def async_change_setting(self, key: str, value: float | bool | str) -> None:
        """Save a setting. This alone never writes to the heat pump.

        The options stay the only source, so form and sliders always agree.
        """
        options = {**repaired(self.config_entry.options), key: value}
        if errors := stage_errors(options):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key=errors["base"]
            )
        self.hass.config_entries.async_update_entry(self.config_entry, options=options)
        self.settings = Settings.from_options(options)
        if key in COMPARED_KEYS:
            # The comparison was about other values.
            self._end_comparison(finished=False)
        self.async_refresh_data()
        # The calculated data may be unchanged, but the limits have moved.
        self.async_update_listeners()

    @callback
    def _async_follow_target(self, now: datetime) -> None:
        """Start a check as soon as a new target has settled and may be written.

        This runs every minute. It only starts a check when every safety check
        allows a write, so a write waits for hot water or a defrost by itself.
        """
        if self.uses_forecast and not self._forecast_known:
            # Right after a start, the target could look different for a moment.
            return
        snapshot = self._snapshot(now)
        evaluation = evaluate(snapshot, self._active_settings(now))
        self._settling.update(now, snapshot, evaluation)
        if (
            self.last_result is CheckResult.NOT_SAVED
            and evaluation.target is not None
            and self._settling.target is None
        ):
            # The write that could not be saved is not needed any more.
            self.last_result = evaluation.result
        if (
            self.enabled
            and not self._is_paused(now)
            and evaluation.result is CheckResult.READY
            and self._settling.over(now, self.settings.settle, evaluation.target)
            and (self._not_before is None or now >= self._not_before)
        ):
            self.async_start_check(by_hand=False)

    @callback
    def async_start_check(self, *, by_hand: bool = True) -> bool:
        """Check in the background. Return False if a check is already running.

        "By hand" skips the wait for a stable target, but no safety check.
        """
        if self._busy:
            return False
        # Set right here so that two triggers in a row cannot both get through.
        self._busy = True
        self._check_task = self.config_entry.async_create_background_task(
            self.hass, self._async_check(by_hand=by_hand), f"{DOMAIN} check"
        )
        return True

    async def _async_check(self, *, by_hand: bool) -> None:
        """Run all safety checks and write if necessary."""
        try:
            if self.uses_forecast:
                await self._async_update_forecast()
            now = dt_util.utcnow()
            snapshot = self._snapshot(now)
            evaluation = evaluate(snapshot, self._active_settings(now))
            self.last_check = now
            self.last_result = evaluation.result
            if evaluation.result is CheckResult.READY:
                if not self.enabled:
                    self.last_result = CheckResult.DISABLED
                elif self._is_paused(now):
                    self.last_result = CheckResult.PAUSED
                elif not by_hand and not self._settling.over(
                    now, self.settings.settle, evaluation.target
                ):
                    # The new forecast changed the target.
                    self.last_result = CheckResult.SETTLING
                else:
                    await self._async_write(snapshot, evaluation)
            _LOGGER.debug(
                "Check finished: %s (target %s)", self.last_result, evaluation.target
            )
        finally:
            self._finish_check()

    async def _async_write(self, snapshot: Snapshot, evaluation: Evaluation) -> None:
        """Send exactly one write command and wait for the confirmation."""
        target = evaluation.target
        assert target is not None
        # Persist the lock before writing: neither an error nor a crash may
        # lead to a second write within the lock time.
        before = (self.last_attempt, self.writes, self._lock_timer)
        self.last_attempt = snapshot.now
        self._lock_timer = monotonic()
        self.last_result = CheckResult.WAITING
        self.writes += 1
        self._monitor.log_change(
            {
                "time": snapshot.now.isoformat(),
                "from": snapshot.current,
                "to": target,
                "outdoor": None if snapshot.mean is None else round(snapshot.mean, 1),
                "forecast": snapshot.forecast_decides,
                "result": CheckResult.WAITING,
            },
            CHANGE_LOG_SIZE,
        )
        await self._store.async_save(self._stored_data())
        saved = await self._async_lock_saved()
        # Somebody may have turned the automation off while the lock was saved.
        # From here on, nothing waits any more until the command is out.
        paused = self._is_paused(dt_util.utcnow())
        if not saved or not self.enabled or paused:
            self.last_attempt, self.writes, self._lock_timer = before
            self._monitor.changes.pop()
            self.last_result = CheckResult.PAUSED if paused else CheckResult.DISABLED
            if not saved:
                self.last_result = CheckResult.NOT_SAVED
                if self._not_before is None:
                    # Only once, not after every try
                    self._send_not_saved()
                self._not_before = dt_util.utcnow() + SAVE_RETRY
            return
        self._not_before = None
        self.async_refresh_data()

        if await self._async_confirmed(
            target, partial(self._async_set_start_value, target)
        ):
            self._rate_write(CheckResult.CHANGED, self._monitor.changes[-1])
            reason = self.texts(
                f"Außentemperatur 6-h-Mittel {snapshot.mean:.1f} °C",
                f"outdoor temperature 6 h average {snapshot.mean:.1f} °C",
            )
            if snapshot.forecast_decides:
                hours = round(self.settings.forecast / timedelta(hours=1))
                reason += self.texts(
                    f", Prognose nächste {hours} h entscheidet: "
                    f"{snapshot.forecast:.1f} °C",
                    f", forecast for the next {hours} h decides: "
                    f"{snapshot.forecast:.1f} °C",
                )
            self._send(
                self.texts(
                    "Nibe: Start Verdichter geändert",
                    "Nibe: compressor start value changed",
                ),
                self.texts(
                    f"{snapshot.current} → {target} GM ({reason})",
                    f"{snapshot.current} → {target} DM ({reason})",
                ),
            )
            return

        await self._async_report_failure(target, self._monitor.changes[-1])

    def _rate_write(self, result: CheckResult, change: dict[str, Any] | None) -> None:
        """Remember whether a write was confirmed, also in its log entry."""
        self.errors = 0 if result is CheckResult.CHANGED else self.errors + 1
        self.last_result = result
        if change is not None:
            change["result"] = result

    async def _async_report_failure(
        self, target: int | None, change: dict[str, Any] | None
    ) -> None:
        """Count a write that was not confirmed and stop after too many."""
        self._rate_write(CheckResult.NOT_CONFIRMED, change)
        reported = self._reported_start_value()
        shown = "?" if target is None else str(target)
        max_errors = self.settings.max_errors
        if self.errors < max_errors:
            self._send(
                self.texts(
                    "⚠️ Nibe: GM-Startwert NICHT bestätigt",
                    "⚠️ Nibe: start value NOT confirmed",
                ),
                self.texts(
                    f"Soll {shown} GM, Wärmepumpe meldet weiter {reported}. "
                    f"Fehler {self.errors} von {max_errors}. Kein erneuter Versuch vor "
                    "Ablauf der Sperrzeit – bitte in myUplink oder am Display prüfen.",
                    f"Target {shown} DM, the heat pump still reports "
                    f"{reported}. Error {self.errors} of {max_errors}. No new "
                    "attempt before the lock time is over."
                    " Please check myUplink or the display.",
                ),
            )
            return

        self._turn_off_after_errors(target)
        await self._store.async_save(self._stored_data())

    @callback
    def _resume_interrupted_write(self) -> None:
        """Go on waiting for a confirmation if a restart came in between.

        Otherwise repeated errors would go unnoticed if a restart always came
        first. The readings of myUplink need a moment after a start.
        """
        if self.last_result is not CheckResult.WAITING:
            return
        self._busy = True
        self._check_task = self.config_entry.async_create_background_task(
            self.hass, self._async_resume_write(), f"{DOMAIN} confirmation"
        )

    async def _async_resume_write(self) -> None:
        """Wait for the confirmation of a write from before the restart."""
        try:
            change = self._monitor.changes[-1] if self._monitor.changes else None
            # The entry of this write may have been damaged and left out.
            if change is not None and (
                self.last_attempt is None
                or change["result"] != CheckResult.WAITING
                or change["time"] != self.last_attempt.isoformat()
            ):
                change = None
            target = None if change is None else int(change["to"])
            if await self._async_confirmed(target):
                self._rate_write(CheckResult.CHANGED, change)
            else:
                await self._async_report_failure(target, change)
        finally:
            self._finish_check()

    @callback
    def _finish_check(self) -> None:
        """Allow the next check and save the result."""
        self._busy = False
        self._store.async_delay_save(self._stored_data, STORAGE_SAVE_DELAY)
        self.async_refresh_data()

    async def _async_lock_saved(self) -> bool:
        """Return whether the lock time is really in the storage.

        The storage only logs an error if it cannot save, for example because the
        disk is full. Then a restart would forget the lock.
        """
        store: Store[dict[str, Any]] = Store(self.hass, STORAGE_VERSION, STORAGE_KEY)
        try:
            stored = await store.async_load()
        except (HomeAssistantError, OSError) as err:
            _LOGGER.debug("Cannot read the stored data: %s", err)
            return False
        assert self.last_attempt is not None
        return (
            isinstance(stored, dict)
            and stored.get("last_attempt") == self.last_attempt.isoformat()
        )

    def _send_not_saved(self) -> None:
        """Tell the user that nothing was written because saving failed."""
        self._send(
            self.texts("⚠️ Nibe: Speichern geht nicht", "⚠️ Nibe: cannot save"),
            self.texts(
                "Home Assistant konnte die Sperrzeit nicht speichern. Deshalb "
                "wurde nichts an die Wärmepumpe geschrieben. Prüfe den freien "
                "Speicherplatz und das Protokoll von Home Assistant.",
                "Home Assistant could not save the lock time. That is why nothing "
                "was written to the heat pump. Check the free disk space and the "
                "log of Home Assistant.",
            ),
        )

    def _reported_start_value(self) -> str:
        """Return what the heat pump reports as start value, for messages."""
        state = self._state(CONF_START_VALUE)
        return state.state if state else self.texts("nichts", "nothing")

    def _turn_off_after_errors(self, target: int | None) -> None:
        """Turn the automation off after repeated errors and report it."""
        reported = self._reported_start_value()
        shown = "?" if target is None else str(target)
        self.enabled = False
        self.last_result = CheckResult.SELF_DISABLED
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            ISSUE_SELF_DISABLED,
            is_fixable=False,
            is_persistent=True,
            severity=ir.IssueSeverity.ERROR,
            translation_key=ISSUE_SELF_DISABLED,
            translation_placeholders={
                "errors": str(self.errors),
                "target": shown,
                "reported": reported,
            },
        )
        self._send(
            self.texts(
                "⛔ Nibe: GM-Automatik deaktiviert", "⛔ Nibe: automation turned off"
            ),
            self.texts(
                f"{self.errors} Schreibfehler in Folge (Soll {shown} GM, Wärmepumpe "
                f"meldet {reported}). Die Automatik hat sich selbst "
                "abgeschaltet. Bitte "
                "myUplink/Display prüfen und danach von Hand wieder einschalten.",
                f"{self.errors} write errors in a row (target {shown} DM, the "
                f"heat pump reports {reported}). The automation turned itself "
                "off. Please "
                "check myUplink or the display and then turn it on again by hand.",
            ),
        )

    async def _async_set_start_value(self, target: int) -> None:
        """Send the write command. This is the only place that writes."""
        try:
            await self.hass.services.async_call(
                NUMBER_DOMAIN,
                SERVICE_SET_VALUE,
                {
                    ATTR_ENTITY_ID: self.entities[CONF_START_VALUE],
                    ATTR_VALUE: target,
                },
                blocking=True,
                context=Context(),
            )
        except Exception as err:  # noqa: BLE001
            # Whatever went wrong in the cloud integration: the command may have
            # arrived anyway, so keep waiting. A missing confirmation is counted
            # as an error afterwards.
            _LOGGER.warning("Writing the start value failed: %s", err)

    async def _async_confirmed(
        self, target: int | None, command: Callable[[], Awaitable[None]] | None = None
    ) -> bool:
        """Run the command, if any, and wait until the heat pump reports the target.

        Without a known target, nothing can confirm it.
        """
        entity_id = self.entities[CONF_START_VALUE]
        confirmed = asyncio.Event()

        @callback
        def check_state(event: Event[EventStateChangedData]) -> None:
            """Compare the reported value with the target."""
            reported = parse_number(event.data["new_state"])
            if reported is not None and reported == target:
                confirmed.set()

        unsubscribe: CALLBACK_TYPE = async_track_state_change_event(
            self.hass, entity_id, check_state
        )
        try:
            async with asyncio.timeout(self.settings.confirm_timeout.total_seconds()):
                if command is not None:
                    await command()
                if target is None or self.number(CONF_START_VALUE) != target:
                    await confirmed.wait()
        except TimeoutError:
            return False
        finally:
            unsubscribe()
        return True

    async def _async_notify(self, title: str, message: str) -> None:
        """Run the notification actions. Errors never stop the control."""
        if self._script is None:
            return
        try:
            await self._script.async_run(
                {
                    "title": title,
                    "message": message,
                    # Names of the blueprint, still used in existing actions
                    "nachricht_titel": title,
                    "nachricht_text": message,
                },
                Context(),
            )
        except Exception:
            # User-defined actions can raise anything.
            _LOGGER.exception("Notification failed")

    @callback
    def _async_check_conflicts(self) -> None:
        """Warn if another active automation also uses the start value."""
        automations = [
            entity_id
            for entity_id in automations_with_entity(
                self.hass, self.entities[CONF_START_VALUE]
            )
            if self.hass.states.is_state(entity_id, STATE_ON)
        ]
        if not self.enabled or not automations:
            ir.async_delete_issue(self.hass, DOMAIN, ISSUE_CONFLICT)
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            ISSUE_CONFLICT,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_CONFLICT,
            translation_placeholders={
                "automations": "\n".join(f"- `{item}`" for item in sorted(automations))
            },
        )
