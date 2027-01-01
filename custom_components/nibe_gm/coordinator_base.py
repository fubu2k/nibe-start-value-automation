"""Readings of the heat pump, weather forecast and recorder history. Never writes."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timedelta
from functools import partial
import logging
from operator import itemgetter
from time import monotonic
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from sqlalchemy.exc import SQLAlchemyError

from homeassistant.components.number import (
    ATTR_MAX,
    ATTR_MIN,
    ATTR_STEP,
    DOMAIN as NUMBER_DOMAIN,
)
from homeassistant.components.recorder import get_instance, history
from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.components.weather import (
    DOMAIN as WEATHER_DOMAIN,
    SERVICE_GET_FORECASTS,
)
from homeassistant.const import (
    ATTR_ENTITY_ID,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfTemperature,
)
from homeassistant.core import (
    HomeAssistant,
    State,
    callback,
)
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.script import Script
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey
from homeassistant.util.unit_conversion import (
    EnergyConverter,
    PowerConverter,
    TemperatureConverter,
)

from .alarm_help import AlarmHelp, alarm_help
from .compare import (
    Comparison,
)
from .const import (
    ADD_HEAT_DIFF_PARAMETER_ID,
    ADD_HEAT_DIFF_RANGE,
    ALARM_CODE_DEFROST,
    CONF_ADD_HEAT,
    CONF_ALARM,
    CONF_ALARM_COUNT,
    CONF_BLOCK,
    CONF_COMPRESSOR_STATUS,
    CONF_CONNECTIVITY,
    CONF_DEFROST,
    CONF_DEGREE_MINUTES,
    CONF_ENERGY,
    CONF_EVALUATE_ZONES,
    CONF_FLOW,
    CONF_FREQUENCY,
    CONF_HEAT_OUTPUT,
    CONF_HEATING_STOP,
    CONF_HOT_WATER_CHARGING,
    CONF_LEGIONELLA,
    CONF_NIBE_AVG,
    CONF_NUMBER_OF_STARTS,
    CONF_OUTDOOR,
    CONF_PRIORITY,
    CONF_PUMP_TYPE,
    CONF_REFERENCE_ROOM,
    CONF_SERIES,
    CONF_START_VALUE,
    CONF_SUPPLY,
    CONF_SUPPLY_CALC,
    CONF_USE_FORECAST,
    CONF_WEATHER,
    CONVERTED_KEYS,
    DOMAIN,
    DOWNTIMES_MAX,
    ENERGY_LIMITS,
    EXTRA_ENTITIES,
    EXTRA_PARAMETER_IDS,
    FAHRENHEIT_KEYS,
    FORECAST_AGAIN,
    FORECAST_MAX_AGE,
    FORECAST_REFRESH,
    FORECAST_RETRY,
    FORECAST_TIMEOUT,
    FREQUENCY_KEEP,
    FRESH_KEYS,
    FROZEN_AFTER,
    GAP_AFTER,
    GAP_RECENT,
    MEAN_MIN_COVERAGE,
    MEAN_WINDOW,
    METER_MONTHS,
    METER_REFRESH,
    MODBUS_DOMAIN,
    MYUPLINK_DOMAIN,
    OPTIONAL_ENTITIES,
    OUTDOOR_STALE_AFTER,
    PAUSE_OFF,
    POWER_LIMITS,
    READING_LIMITS,
    REFERENCE_ROOM_WINDOW,
    REFRESH_COOLDOWN,
    REQUIRED_ENTITIES,
    RUNTIME_KEEP,
    SERIES_AUTO,
    STALE_AFTER,
    STARTS_WINDOW,
    STORAGE_KEY,
    STORAGE_SAVE_DELAY,
    STORAGE_VERSION,
    WRITES_KEPT,
    WRITES_PER_DAY,
    WRITES_WINDOW,
    ZONE_KEYS,
    ZONE_OPTIONAL_KEYS,
    ZONES_BACKFILL,
)
from .coordinator_data import (
    NibeGmData,
    detect_series,
    parse_attribute,
    parse_number,
    plausible_reading,
    shows_degree_minutes,
    unit_of,
)
from .history import (
    SAME_REPORT,
    CompressorTracker,
    DayTotals,
    KeptCounter,
    Reading,
    StepHistory,
    cut,
    defrost_signal,
    restore_items,
    stored_number,
    stored_time,
    without_downtimes,
)
from .logic import (
    CheckResult,
    Settings,
    Settling,
    Snapshot,
    expected_temperature,
    plausible,
)
from .menus import Series
from .monitor import (
    MildDefrosts,
    Monitor,
)
from .texts import Texts, select_texts
from .zones import Event as ZoneEvent, ZoneEvaluation, replay

if TYPE_CHECKING:
    from .coordinator import NibeGmConfigEntry
_LOGGER = logging.getLogger(__name__)

# Longer than any lock, so more is not worth storing
LOCK_PASSED_MAX = timedelta(days=7).total_seconds()
SCOPE_PUMP, SCOPE_OUTDOOR = "pump", "outdoor"
# The heat pump goes on reporting, but the same readings for hours. Nothing is
# written then. Once they move again, the 6-hour average leaves that time out. In
# summer, readings can stand still by themselves, so the evaluations keep it.
SCOPE_FROZEN = "frozen"
SCOPES = (SCOPE_PUMP, SCOPE_OUTDOOR, SCOPE_FROZEN)
# Not part of the coordinator, so that it survives a reload of the integration
LOCK_TIMER: HassKey[float | None] = HassKey(f"{DOMAIN}_lock_timer")


def _recorded_cooling(signals: Mapping[str, float | None]) -> bool | None:
    """Tell whether a recorded start can belong to cooling, as "_cooling_hint".

    The two readings are only there while cooling is evaluated.
    """
    average = signals.get(CONF_NIBE_AVG)
    stop = signals.get(CONF_HEATING_STOP)
    return (
        False if average is not None and stop is not None and average > stop else None
    )


def _replay_defrost(
    tracker: CompressorTracker,
    timestamp: datetime,
    signals: Mapping[str, float | None],
    *,
    has_code: bool,
) -> None:
    """Feed a recorded defrost signal into the tracker if it says something."""
    signal = defrost_signal(
        signals.get(CONF_DEFROST), signals.get(CONF_ALARM_COUNT), has_code=has_code
    )
    if signal is not None:
        tracker.update_defrost(timestamp, signal)


def _replay_starts(
    events: list[tuple[datetime, int, str, float | None]],
    frequency: StepHistory,
    now: datetime,
) -> CompressorTracker:
    """Count and classify recorded starts and defrosts in the order of their time.

    There can be very many of them, so this does not run in the event loop.
    """
    tracker = CompressorTracker()
    signals: dict[str, float | None] = {}
    gap: datetime | None = None
    code_known = False
    counter = KeptCounter()
    for timestamp, _order, key, value in sorted(events, key=itemgetter(0, 1)):
        tracker.resolve_running(timestamp)
        tracker.resolve_recorded(timestamp)
        known = signals.get(key) is not None or key not in signals
        signals[key] = value
        if not known:
            # Until the readings are back, as in the live evaluation
            gap = timestamp
        if value is None:
            gap = timestamp
        elif key in (CONF_DEFROST, CONF_ALARM_COUNT):
            code_known = code_known or key == CONF_ALARM_COUNT
            # Before its first reading, the sensor was not there yet.
            _replay_defrost(tracker, timestamp, signals, has_code=code_known)
        elif key == CONF_PRIORITY:
            tracker.update_mode(timestamp, value)
            tracker.resolve_recorded(timestamp)
        elif key == CONF_COMPRESSOR_STATUS:
            tracker.update_status(timestamp, value)
        elif key == CONF_NUMBER_OF_STARTS:
            tracker.update_count(
                timestamp,
                value,
                classify=counter.seen(
                    timestamp, value, tracker.last_count, known=known
                ),
                cooling=_recorded_cooling(signals),
                gapless=gap is None or timestamp - gap > GAP_RECENT,
                standstill=frequency.last_valid(timestamp - SAME_REPORT) == 0,
            )
    tracker.resolve_recorded(now)
    tracker.resolve_running(now)
    if tracker.classified_since is None:
        # Nothing recorded: classification starts with the first reading.
        tracker.classified_since = now
    return tracker


class ReadingsCoordinator(DataUpdateCoordinator[NibeGmData]):
    """Knows every source and turns its states into readings."""

    config_entry: NibeGmConfigEntry
    # Whether late sources are being loaded, and whether that failed before
    _late_loading: bool = False
    _late_failed: bool = False
    # Start value of the heat pump as far as known, to notice changes from outside
    _known_start: float | None = None
    # Start values the heat pump reported since the last look. There can be several
    # within a minute, and each one is a write.
    _start_reports: tuple[State, ...] = ()
    # When something was written within the last 24 hours, also from outside
    _recent_writes: tuple[datetime, ...] = ()
    # When the last write was confirmed
    _confirmed_at: datetime | None = None
    # Totals since midnight, so that they never fall during the day
    _totals: DayTotals
    # Notices a start counter that kept its value during an outage
    _kept: KeptCounter
    # When a fast reading of the heat pump last had another number
    _moved_at: datetime | None = None
    _fresh_readings: Mapping[str, float] = MappingProxyType({})
    _busy: bool = False
    _closed: bool = False
    _script: Script | None = None
    # When the statistics about the electricity per month were last read
    _meter_read: datetime | None = None
    # When the data was saved for the last time before this start
    _saved_at: datetime | None = None
    # Since when the electricity source is a meter instead of a power sensor, or the
    # other way round
    _kind_changed: datetime | None = None
    # When Home Assistant was off: from the last save to the restart
    _downtimes: tuple[tuple[datetime, datetime], ...] = ()
    # Sources that stand still since when, and earlier times like that. Both with
    # "pump" for myUplink or "outdoor" for an outdoor sensor of its own.
    _silent_since: Mapping[str, datetime] = MappingProxyType({})
    _silences: tuple[tuple[str, datetime, datetime], ...] = ()
    # Evaluations that still have to be filled from the recorder. They are not
    # stored, or the next start would take them for complete.
    _unfilled: frozenset[str] = frozenset()
    # Whether the heat pump has left the second value since the last comparison
    _second_left: bool = False
    evaluates_cooling: bool
    # The long outages of the last weeks, for the averages per day
    _outages: tuple[tuple[datetime, datetime], ...] = ()

    # When the last forecast was asked for, and when that was over
    _forecast_tried: datetime | None = None
    _forecast_ended: datetime | None = None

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
        # Factor to kWh (meter) or kW (power), set up once the states are known
        self._factors: dict[str, float] = {}
        # Sources with a reading, but without a unit that fits
        self._without_unit: set[str] = set()
        self.energy_kind: str | None = None
        # Entity for the start difference of the additional heat, also if it is
        # turned off. Turning it on reloads the integration.
        self.add_heat_diff_source = self._find_add_heat_diff()
        self._meter_months: list[dict[str, Any]] = []
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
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
        # Everybody with a login can send commands. They are saved at once, but not
        # more often than once a second.
        self._save_now: Debouncer[None] = Debouncer(
            hass,
            _LOGGER,
            cooldown=REFRESH_COOLDOWN,
            immediate=True,
            function=self._save_at_once,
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
        self._forecast_lock = asyncio.Lock()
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
        self._priority = StepHistory(RUNTIME_KEEP)
        self._energy = StepHistory(FREQUENCY_KEEP)
        self._add_heat = StepHistory(FREQUENCY_KEEP)
        self._heat = StepHistory(FREQUENCY_KEEP)
        self._reference_room = StepHistory(REFERENCE_ROOM_WINDOW)
        self._tracker = CompressorTracker()
        self._histories: dict[str, tuple[StepHistory, timedelta]] = {
            CONF_OUTDOOR: (self._outdoor, MEAN_WINDOW),
            CONF_FREQUENCY: (self._frequency, RUNTIME_KEEP),
            CONF_PRIORITY: (self._priority, RUNTIME_KEEP),
            CONF_ENERGY: (self._energy, FREQUENCY_KEEP),
            CONF_ADD_HEAT: (self._add_heat, FREQUENCY_KEEP),
            CONF_HEAT_OUTPUT: (self._heat, FREQUENCY_KEEP),
            CONF_REFERENCE_ROOM: (self._reference_room, REFERENCE_ROOM_WINDOW),
        }

    def _find_add_heat_diff(self) -> str | None:
        """Find the start difference of the additional heat on the heat pump."""
        registry = er.async_get(self.hass)
        start = registry.async_get(self.entities[CONF_START_VALUE])
        if start is None or start.device_id is None:
            return None
        return next(
            (
                item.entity_id
                for item in er.async_entries_for_device(
                    registry, start.device_id, include_disabled_entities=True
                )
                if item.platform == MYUPLINK_DOMAIN
                and item.domain == NUMBER_DOMAIN
                and item.unique_id.endswith(f"-{ADD_HEAT_DIFF_PARAMETER_ID}")
            ),
            None,
        )

    @property
    def add_heat_diff(self) -> float:
        """Return the start difference of the additional heat.

        The value of the heat pump counts if myUplink reports it, else the setting.
        """
        source = self.add_heat_diff_source
        value = parse_number(self.hass.states.get(source)) if source else None
        low, high, _step = ADD_HEAT_DIFF_RANGE
        if value is None or not low <= value <= high:
            return self.settings.add_heat_diff
        return value

    async def _async_read_meter_months(self) -> None:
        """Read the electricity per month from the long-term statistics.

        They also know the time before this integration was set up. Without them,
        the table is left out.
        """
        entity_id = self.entities.get(CONF_ENERGY)
        self._meter_read = dt_util.utcnow()
        if (
            entity_id is None
            or self.energy_kind != "energy"
            or "recorder" not in self.hass.config.components
        ):
            self._meter_months = []
            return
        today = dt_util.start_of_local_day()
        month = today.year * 12 + today.month - METER_MONTHS
        first = today.replace(year=month // 12, month=month % 12 + 1, day=1)
        try:
            rows = await get_instance(self.hass).async_add_executor_job(
                statistics_during_period,
                self.hass,
                dt_util.as_utc(first),
                None,
                {entity_id},
                "day",
                {"energy": UnitOfEnergy.KILO_WATT_HOUR},
                {"change"},
            )
        except SQLAlchemyError as err:
            _LOGGER.debug("Could not read the statistics: %s", type(err).__name__)
            return
        months: dict[str, list[float]] = {}
        for row in rows.get(entity_id, []):
            if (change := row.get("change")) is not None:
                local = dt_util.as_local(dt_util.utc_from_timestamp(row["start"]))
                months.setdefault(local.strftime("%Y-%m"), []).append(change)
        self._meter_months = [
            {"month": key, "days": len(days), "kwh": round(sum(days), 1)}
            for key, days in sorted(months.items(), reverse=True)
        ]

    def _meter_due(self, now: datetime) -> bool:
        """Return whether the electricity per month should be read again."""
        return self._meter_read is None or now - self._meter_read >= METER_REFRESH

    @callback
    def _stored_data(self) -> dict[str, Any]:
        """Return everything that has to survive a restart."""
        raise NotImplementedError

    def _calculate(self) -> NibeGmData:
        """Calculate the values of all entities."""
        raise NotImplementedError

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

    @staticmethod
    def _plausible(key: str, state: State | None) -> float | None:
        """Return the number of a state, None if it cannot be real."""
        return plausible_reading(key, state)

    def _reading(self, key: str, state: State | None) -> float | None:
        """Return a state as a plausible reading in kWh, kW or its own unit."""
        return self._convert(key, self._plausible(key, state), state)

    def value(self, key: str) -> float | None:
        """Return the current value of a source in kWh, kW or its own unit."""
        if key == CONF_DEFROST:
            return self.number(key)
        return self._reading(key, self._state(key))

    def _convert(
        self, key: str, value: float | None, state: State | None
    ) -> float | None:
        """Convert energy to kWh and power to kW. Unknown units give None.

        Every state is read with its own unit. Somebody can change it at any time,
        and the recorder still knows the states from before.
        """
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
        kind = self.energy_kind if key == CONF_ENERGY else "power"
        if unit_of(state) is not None:
            own = self._unit_in(key, state)
            if own is None or own[1] != kind:
                return None
            factor = own[0]
        metered = kind == "energy"
        low, high = ENERGY_LIMITS if metered else POWER_LIMITS
        converted = value * factor
        return converted if low <= converted <= high else None

    def _unit(self, key: str) -> tuple[float, str] | None:
        """Return the factor to kWh or kW and the kind, None if no unit fits."""
        return self._unit_in(key, self._state(key))

    @staticmethod
    def _unit_in(key: str, state: State | None) -> tuple[float, str] | None:
        """Return the same for a given state."""
        unit = unit_of(state)
        if key == CONF_ENERGY and unit in EnergyConverter.VALID_UNITS:
            factor = EnergyConverter.convert(1, unit, UnitOfEnergy.KILO_WATT_HOUR)
            return factor, "energy"
        if unit in PowerConverter.VALID_UNITS:
            return PowerConverter.convert(1, unit, UnitOfPower.KILO_WATT), "power"
        return None

    def _new_units(self) -> dict[str, tuple[float, str]]:
        """Return the units of sources whose unit was unknown until now.

        Right after a start of Home Assistant, a source may not be ready yet.
        """
        found: dict[str, tuple[float, str]] = {}
        for key in CONVERTED_KEYS:
            if key in self._factors or key not in self.entities:
                continue
            if (unit := self._unit(key)) is not None:
                found[key] = unit
            elif key not in self._without_unit and self._has_number(key):
                self._without_unit.add(key)
                _LOGGER.warning(
                    "%s has no energy or power unit and is ignored", self.entities[key]
                )
        return found

    def _has_number(self, key: str) -> bool:
        """Return True if a source shows a number."""
        return parse_number(self._state(key)) is not None

    def _use_units(self, units: dict[str, tuple[float, str]]) -> None:
        """Use these sources from now on."""
        for key, (factor, kind) in units.items():
            self._factors[key] = factor
            if key == CONF_ENERGY:
                self.energy_kind = kind

    async def _async_add_late_sources(
        self, units: dict[str, tuple[float, str]]
    ) -> None:
        """Use sources that were not ready at the start, with their earlier readings.

        Until everything is loaded, their figures stay unknown. A 0 in between
        would look like a new day to the long-term statistics.
        """
        try:
            recorded = {
                key: await self._async_recorded(key, self._histories[key][1])
                for key in units
            }
        except SQLAlchemyError as err:
            # The next check tries again.
            if not self._late_failed:
                self._late_failed = True
                _LOGGER.warning(
                    "Could not read the recorded values: %s", type(err).__name__
                )
            return
        finally:
            self._late_loading = False
        # No "await" from here on, so nobody sees half of the values.
        self._late_failed = False
        self._use_units(units)
        # The electricity per month could not be read without the unit.
        self._meter_read = None
        self._zones.energy_kind = self.energy_kind
        self._monitor.energy_kind = self.energy_kind
        now = dt_util.utcnow()
        for key, states in recorded.items():
            target = self._histories[key][0]
            if states:
                target.clear()
            self._forget_unrecorded(key, states)
            self._fill(key, target, states)
            target.add(now, self.live(key))
        self.async_refresh_data()

    def _forget_unrecorded(self, key: str, states: Sequence[State]) -> None:
        """Forget the total of a source whose recorded readings begin today.

        The recorder is off, leaves the source out or started a new database. The
        total since midnight then really begins again, and the old one would stand
        still until the new one has caught up.
        """
        if not states or states[0].last_updated > dt_util.start_of_local_day():
            self._totals.forget(self.entities.get(key, ""))

    def _fill(self, key: str, target: StepHistory, states: Sequence[State]) -> None:
        """Fill a history from the recorder."""
        for moment, value in self._marked(key, states):
            target.add(moment, value)

    def _marked(self, key: str, states: Iterable[State]) -> list[Reading]:
        """Return recorded readings with a mark where nobody saw the heat pump.

        Nothing is recorded while Home Assistant is off, and an offline heat pump
        leaves its last values behind. Without a mark, the last reading before
        would count for all of that time.
        """
        readings = without_downtimes(
            ((state.last_updated, self._reading(key, state)) for state in states),
            self._downtimes,
            GAP_AFTER,
        )
        scopes = self._scopes(key)
        for silent, begin, end in self._silences:
            if silent in scopes:
                readings = cut(readings, begin, end)
        if (since := self._silent_since.get(self._scope(key))) is not None:
            readings = cut(readings, since, None)
        return readings

    def _scopes(self, key: str) -> tuple[str, ...]:
        """Return everything whose silence leaves a gap in the history of a source."""
        scope = self._scope(key)
        if key == CONF_OUTDOOR and scope == SCOPE_PUMP:
            return (scope, SCOPE_FROZEN)
        return (scope,)

    def _restarted_at(self) -> datetime | None:
        """Return when Home Assistant began to record this time."""
        if "recorder" not in self.hass.config.components:
            return None
        return get_instance(self.hass).recorder_runs_manager.recording_start

    @callback
    def _note_downtime(self) -> None:
        """Remember that Home Assistant was off before this start.

        The times are stored: after a reload or a second restart, the histories
        are filled from the recorder again and need the same marks.
        """
        now = dt_util.utcnow()
        saved, restart = self._saved_at, self._restarted_at()
        items = {end: (begin, end) for begin, end in self._downtimes}
        if (
            saved is not None
            and restart is not None
            and restart - saved > GAP_AFTER
            and restart <= now
        ):
            items.setdefault(restart, (saved, restart))
        recent = sorted(
            item for item in items.values() if item[1] >= now - RUNTIME_KEEP
        )
        self._downtimes = tuple(recent[-DOWNTIMES_MAX:])

    # --- Readings that stand still ---------------------------------------------

    def _platform(self, key: str) -> str | None:
        """Return the integration a source belongs to, if the registry knows it."""
        entry = er.async_get(self.hass).async_get(self.entities.get(key, ""))
        return entry.platform if entry else None

    def _scope(self, key: str) -> str:
        """Return with what a source falls silent: heat pump, outdoor sensor, alone.

        myUplink keeps the last values while the heat pump is offline. A source of
        another integration goes on reporting then.
        """
        pump = self._platform(CONF_START_VALUE)
        if pump is None or self._platform(key) == pump:
            return SCOPE_PUMP
        return SCOPE_OUTDOOR if key == CONF_OUTDOOR else ""

    def silent(self, key: str) -> bool:
        """Return whether a source only shows what it reported long ago."""
        return self._scope(key) in self._silent_since

    def was_silent(self, key: str, moment: datetime) -> bool:
        """Return whether a source stands still or did so a moment ago.

        myUplink reports its sources one after the other when it is back.
        """
        scope = self._scope(key)
        return scope in self._silent_since or any(
            item == scope and abs(moment - end) <= GAP_RECENT
            for item, _begin, end in self._silences
        )

    def live(self, key: str) -> float | None:
        """Return the current value of a source, None if it stands still."""
        return None if self.silent(key) else self.value(key)

    def _outdoor_age(self, now: datetime) -> timedelta:
        """Return how old the reading of an outdoor sensor of its own is.

        The one of the heat pump is part of "_data_age".
        """
        state = self._state(CONF_OUTDOOR)
        if state is None or self._scope(CONF_OUTDOOR) != SCOPE_OUTDOOR:
            return timedelta(0)
        return now - state.last_reported

    def _standstill(self, now: datetime) -> dict[str, datetime]:
        """Return what stands still right now, and since when."""
        result: dict[str, datetime] = {}
        age = self._data_age(now)
        connected, since = self._connection()
        if connected is False and since is not None:
            result[SCOPE_PUMP] = since
        elif age > STALE_AFTER:
            result[SCOPE_PUMP] = now - age
        if (age := self._outdoor_age(now)) > OUTDOOR_STALE_AFTER:
            result[SCOPE_OUTDOOR] = now - age
        if (
            self._scope(CONF_OUTDOOR) == SCOPE_PUMP
            and self._frozen(now)
            and self._moved_at is not None
        ):
            result[SCOPE_FROZEN] = self._moved_at
        return result

    @callback
    def _follow_silence(self, now: datetime) -> None:
        """Stop counting the last values of a source that stands still.

        Otherwise they would go into the 6-hour average, the runtimes and the
        evaluation as if they were real readings.
        """
        current = self._standstill(now)
        for scope in SCOPES:
            since, known = current.get(scope), self._silent_since.get(scope)
            histories = [
                (key, readings)
                for key, (readings, _keep) in self._histories.items()
                if key in self.entities and scope in self._scopes(key)
            ]
            if since is not None and known is None and now - since > GAP_AFTER:
                self._silent_since = {**self._silent_since, scope: since}
                for _key, readings in histories if scope != SCOPE_FROZEN else ():
                    readings.interrupt(since)
            elif since is None and known is not None:
                self._silent_since = {
                    key: item
                    for key, item in self._silent_since.items()
                    if key != scope
                }
                recent = now - RUNTIME_KEEP
                self._silences = (
                    *(item for item in self._silences if item[2] >= recent),
                    (scope, known, now),
                )[-DOWNTIMES_MAX:]
                for key, readings in histories:
                    if scope == SCOPE_FROZEN:
                        readings.forget_still(known)
                    readings.add(now, self.live(key))
            else:
                continue
            self._save_later()

    def _silence_sources(self) -> dict[str, str | None]:
        """Return the entities that stand for the heat pump and the outdoor sensor."""
        return {
            SCOPE_PUMP: self.entities.get(CONF_START_VALUE),
            SCOPE_OUTDOOR: self.entities.get(CONF_OUTDOOR),
            SCOPE_FROZEN: self.entities.get(CONF_OUTDOOR),
        }

    def _silence_as_dict(self) -> dict[str, Any]:
        """Return when sources stood still, in a form that can be stored."""
        return {
            # Another sensor was not silent only because the one before was.
            "sources": self._silence_sources(),
            # Otherwise a reload would take frozen readings for new ones.
            "moved": self._moved_at.isoformat() if self._moved_at else None,
            "readings": dict(self._fresh_readings),
            "over": [
                [scope, begin.isoformat(), end.isoformat()]
                for scope, begin, end in self._silences
            ],
            "since": [
                [scope, since.isoformat()]
                for scope, since in self._silent_since.items()
            ],
        }

    def _restore_silence(self, stored: Any) -> None:
        """Take over when sources stood still. Damaged parts are left out."""
        if not isinstance(stored, dict):
            # This key is missing in data stored before version 1.22.1.
            return

        def scope(value: Any) -> str:
            """Return a known name or raise an error."""
            if value not in SCOPES:
                raise ValueError("Unknown source")
            return str(value)

        sources = stored.get("sources")
        replaced = [
            name
            for name, entity_id in self._silence_sources().items()
            if isinstance(sources, dict) and sources.get(name) != entity_id
        ]

        self._restore_moved(stored)

        def items(key: str) -> list[Any]:
            """Return a stored list without the sources that were replaced."""
            value = stored.get(key)
            return [
                item
                for item in (value if isinstance(value, list) else [])
                if not (isinstance(item, list) and item and item[0] in replaced)
            ]

        self._silences = tuple(
            restore_items(
                "silence",
                items("over"),
                lambda item: (
                    scope(item[0]),
                    stored_time(item[1]),
                    stored_time(item[2]),
                ),
            )
        )
        self._silent_since = dict(
            restore_items(
                "silence",
                items("since"),
                lambda item: (scope(item[0]), stored_time(item[1])),
            )
        )

    def _restore_moved(self, stored: dict[str, Any]) -> None:
        """Take over when a fast reading last had another number.

        If the readings are different now, "_frozen" notices that by itself.
        """
        # These keys are missing in data stored before version 1.22.3.
        if stored.get("moved") is None:
            return
        try:
            moved = stored_time(stored["moved"])
            readings = {
                key: stored_number(stored["readings"][key], READING_LIMITS[key][1])
                for key in FRESH_KEYS
                if key in stored["readings"]
            }
        except KeyError, TypeError, ValueError:
            _LOGGER.warning("Stored data about the last readings is damaged")
            return
        # The clock may have been ahead.
        self._moved_at = min(moved, dt_util.utcnow())
        self._fresh_readings = readings

    def _connection(self) -> tuple[bool | None, datetime | None]:
        """Return whether the heat pump is connected and since when.

        None means that nobody knows. A local connection has no sensor for it. There,
        the start value is unavailable while the heat pump cannot be reached.
        """
        if CONF_CONNECTIVITY in self.entities:
            state = self._state(CONF_CONNECTIVITY)
            known = state is not None and state.state in (STATE_ON, STATE_OFF)
            return (
                state.state == STATE_ON if state is not None and known else None,
                state.last_changed if state is not None else None,
            )
        state = self._state(CONF_START_VALUE)
        if state is None or state.state == STATE_UNKNOWN:
            return None, None
        return state.state != STATE_UNAVAILABLE, state.last_changed

    @property
    def _connected(self) -> bool:
        """Return True if the heat pump is certainly connected."""
        return self._connection()[0] is True

    def _writes_24h(self, now: datetime) -> list[datetime]:
        """Return the writes of the last 24 hours, the oldest first.

        A write that seems to lie in the near future counts too: the clock was ahead.
        """
        return sorted(
            moment
            for moment in self._recent_writes
            if abs(now - moment) < WRITES_WINDOW
        )

    def _count_write(self, moment: datetime) -> None:
        """Count a write to the memory of the heat pump."""
        self.writes += 1
        self._recent_writes = (*self._writes_24h(moment), moment)[-WRITES_KEPT:]

    def _budget_end(self, now: datetime) -> datetime | None:
        """Return when the next write fits into the 24 hours, None if it does now."""
        recent = self._writes_24h(now)
        if len(recent) < WRITES_PER_DAY:
            return None
        return recent[-WRITES_PER_DAY] + WRITES_WINDOW

    def _is_on(self, key: str) -> bool:
        """Return True if a binary source is on."""
        state = self._state(key)
        return state is not None and state.state == STATE_ON

    def _data_age(self, now: datetime) -> timedelta:
        """Return how old the freshest fast reading is.

        myUplink reports every minute. If even the freshest of these readings is
        old, the connection is stuck although it reports itself as online.

        Only readings of the heat pump count. An outdoor sensor of another
        integration goes on reporting while myUplink is stuck.
        """
        ages = [
            now - state.last_reported
            for key in self._own_fresh_keys() or FRESH_KEYS
            if (state := self._state(key)) is not None
        ]
        return min(ages, default=timedelta(0))

    def _own_fresh_keys(self) -> list[str]:
        """Return the fast readings that come from the heat pump itself."""
        pump = self._platform(CONF_START_VALUE)
        return [key for key in FRESH_KEYS if pump and self._platform(key) == pump]

    def _frozen(self, now: datetime) -> bool:
        """Return whether the heat pump reports the same readings for hours.

        The degree minutes move most of the time. Without them, the other readings
        can stand still for a long time by themselves, so nothing is concluded.
        A short outage is no movement, so the numbers count and not the states.
        """
        keys = self._own_fresh_keys()
        readings = {
            key: number for key in keys if (number := self.number(key)) is not None
        }
        moved = any(
            self._fresh_readings.get(key) != number for key, number in readings.items()
        )
        self._fresh_readings = {**self._fresh_readings, **readings}
        if moved or self._moved_at is None:
            self._moved_at = now
        # Once noticed, it only ends with another number.
        known = CONF_DEGREE_MINUTES in readings or SCOPE_FROZEN in self._silent_since
        return known and now - self._moved_at > FROZEN_AFTER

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

    def _alarm_help(self) -> AlarmHelp | None:
        """Return what the user can do about an alarm, None without an alarm.

        Only the parameter 45001 carries the numbers of the F series. The S series
        and an own sensor can mean something else with the same number.
        """
        if not self.has_alarm():
            return None
        code = self._alarm_code()
        entity_id = self.entities.get(CONF_ALARM_COUNT)
        entry = er.async_get(self.hass).async_get(entity_id) if entity_id else None
        return alarm_help(
            code,
            f_series=entry is not None
            and entry.platform in (MYUPLINK_DOMAIN, MODBUS_DOMAIN)
            and entry.unique_id.endswith(f"-{EXTRA_PARAMETER_IDS[CONF_ALARM_COUNT]}"),
            outdoor_unit=self.pump_type == "air_water",
            t=self.texts,
        )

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

    @property
    def series(self) -> Series | None:
        """Return which menus the texts name: as selected, else as detected."""
        choice = self.config_entry.options.get(CONF_SERIES, SERIES_AUTO)
        if choice in list(Series):
            return Series(choice)
        return detect_series(self.hass, self.entities.get(CONF_START_VALUE))

    @property
    def texts(self) -> Texts:
        """Return the texts in the configured language."""
        return select_texts(
            self.config_entry.options,
            self.hass.config.language,
            local=self._platform(CONF_START_VALUE) == MODBUS_DOMAIN,
            series=self.series,
        )

    @property
    def legionella_temp(self) -> float:
        """Return the legionella temperature, from the heat pump if known."""
        value = self.number(CONF_LEGIONELLA)
        return value if value is not None else self.settings.legionella_temp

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
            # These can have different units, so the attributes are needed.
            key not in FAHRENHEIT_KEYS
            and key not in CONVERTED_KEYS
            and key != CONF_FLOW,
        )
        return result.get(entity_id, [])

    async def _async_seed_tracker(self) -> None:
        """Count and classify the recorded starts and defrosts.

        Defrost and compressor status are replayed in time order, so every
        recorded start gets its kind just like a live one.
        """
        events: list[tuple[datetime, int, str, float | None]] = []
        cooling_keys = (
            (CONF_NIBE_AVG, CONF_HEATING_STOP) if self.evaluates_cooling else ()
        )
        for order, key in enumerate(
            (
                *cooling_keys,
                CONF_DEFROST,
                CONF_ALARM_COUNT,
                CONF_PRIORITY,
                CONF_COMPRESSOR_STATUS,
                CONF_NUMBER_OF_STARTS,
            )
        ):
            events.extend(
                (moment, order, key, value)
                for moment, value in self._marked(
                    key, await self._async_recorded(key, STARTS_WINDOW)
                )
            )
        self._tracker = await self.hass.async_add_executor_job(
            _replay_starts, events, self._frequency, dt_util.utcnow()
        )

    def _zone_keys(self) -> list[str]:
        """Return every source the evaluation per start value reads.

        The reference room is only shown. As a source of the evaluation it would
        discard the days counted so far when it is added or changed. The same
        goes for every other source that it does not read.
        """
        return [
            *ZONE_KEYS,
            *(key for key in ZONE_OPTIONAL_KEYS if key in self.entities),
        ]

    def _zone_sources(self) -> str:
        """Return a fingerprint of the optional sources of the evaluation."""
        keys = [key for key in self._zone_keys() if key not in ZONE_KEYS]
        return ",".join(f"{key}={self.entities[key]}" for key in keys)

    def _same_zone_sources(self) -> bool:
        """Return whether the stored evaluation comes from the same sources.

        Up to version 1.22.2, sources that it never read were part of them.
        """
        stored = [
            part
            for part in self._zones.sources.split(",")
            if part.partition("=")[0] in ZONE_OPTIONAL_KEYS
        ]
        if ",".join(stored) != self._zone_sources():
            return False
        self._zones.sources = self._zone_sources()
        return True

    @callback
    def async_source_renamed(self, old: str, new: str) -> None:
        """Keep the evaluations when a source entity gets a new entity ID.

        The readings are the same, so nothing has to be evaluated again.
        """
        # What is stored next belongs to the new entity ID.
        self.entities = {
            key: new if entity_id == old else entity_id
            for key, entity_id in self.entities.items()
        }
        parts = (part.partition("=") for part in self._zones.sources.split(","))
        self._zones.sources = ",".join(
            f"{key}={new if entity_id == old else entity_id}" if sign else key
            for key, sign, entity_id in parts
        )
        if self._monitor.charging_source == old:
            self._monitor.charging_source = new
        if self._monitor.energy_source == old:
            self._monitor.energy_source = new
        if self._monitor.cold_source == old:
            self._monitor.cold_source = new

    def _monitor_keys(self) -> list[str]:
        """Return the numeric sources the monitor reads."""
        skip = (CONF_CONNECTIVITY, CONF_ALARM, CONF_BLOCK, CONF_REFERENCE_ROOM)
        return [key for key in self.entities if key not in skip]

    @property
    def _confirms_at_once(self) -> bool:
        """Return whether the start value shows a command before it is confirmed.

        "nibe_heatpump" shows the new value right away, also if the heat pump refused
        it. Only the next poll tells the truth.
        """
        return self._platform(CONF_START_VALUE) == MODBUS_DOMAIN

    async def _async_seed_history(
        self, *, zones: bool, monitor: bool, bands: bool = False
    ) -> None:
        """Evaluate the recorded days, so the first result is there at once."""
        keys = set(self._monitor_keys()) | set(self._zone_keys())
        events: list[ZoneEvent] = [
            (moment, key, value)
            for key in keys
            if key in self.entities and key != CONF_REFERENCE_ROOM
            for moment, value in self._marked(
                key, await self._async_recorded(key, ZONES_BACKFILL)
            )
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
        elif bands:
            # Added in 1.30. Older data has everything else already.
            self._monitor.heating_bands = seeded.heating_bands
            self._monitor.bands_missing = False

    # --- Weather forecast ------------------------------------------------------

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
        """Get a new forecast, or wait for the one that is being fetched.

        A check must never decide while the forecast is still on its way.
        """
        async with self._forecast_lock:
            failed = self._forecast_fetched != self._forecast_tried
            pause = timedelta(seconds=REFRESH_COOLDOWN) if failed else FORECAST_AGAIN
            ended = self._forecast_ended
            if ended and abs(dt_util.utcnow() - ended) < pause:
                return
            await self._async_fetch_forecast()
            self._forecast_ended = dt_util.utcnow()

    async def _async_fetch_forecast(self) -> None:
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
        # Not called right here: an error in the figures must not stop the check
        # that waits for the forecast.
        self.hass.loop.call_soon(self._refresh.async_schedule_call)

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

    @callback
    def _save_later(self, delay: float = STORAGE_SAVE_DELAY) -> None:
        """Save in a moment, unless the data was already saved for the last time."""
        if not self._closed:
            self._store.async_delay_save(self._stored_data, delay)

    @callback
    def _save_at_once(self) -> None:
        """Save right away, unless the data was already saved for the last time."""
        if not self._closed:
            self.hass.async_create_task(
                self._store.async_save(self._stored_data()), f"{DOMAIN} save"
            )

    @property
    def _lock_timer(self) -> float | None:
        """Return the start of the lock on a timer that does not follow the clock."""
        return self.hass.data.get(LOCK_TIMER)

    @_lock_timer.setter
    def _lock_timer(self, started: float | None) -> None:
        self.hass.data[LOCK_TIMER] = started

    @property
    def _lock_passed(self) -> float | None:
        """Return the seconds on the timer of the lock, for the storage."""
        if self._lock_timer is None:
            return None
        return min(monotonic() - self._lock_timer, LOCK_PASSED_MAX)

    def _lock_end(self, now: datetime) -> datetime | None:
        """Return when the lock after the last write is over, None without one.

        The clock can be wrong at a write or after a start, and it can jump. So a
        timer decides that only counts while Home Assistant runs. It never runs
        ahead of the real time. Data stored before version 1.20 has none.
        """
        if self._lock_timer is None:
            if self.last_attempt is None:
                return None
            if self.last_attempt <= now:
                return self.last_attempt + self.settings.lock
            # The clock is behind, or it was ahead at the write. Nobody knows
            # which, so the whole lock time starts now.
            self._lock_timer = monotonic()
        passed = timedelta(seconds=monotonic() - self._lock_timer)
        end = now + self.settings.lock - passed
        # Full minutes, so that the shown time does not change all the time
        rounded = end.replace(second=0, microsecond=0)
        return end if rounded == end else rounded + timedelta(minutes=1)

    def _snapshot(self, now: datetime) -> Snapshot:
        """Collect all readings for a decision."""
        lock_end = self._lock_end(now)
        start_state = self._state(CONF_START_VALUE)
        current = self.number(CONF_START_VALUE)
        return Snapshot(
            now=now,
            mean=self._outdoor.mean(now - MEAN_WINDOW, now, MEAN_MIN_COVERAGE),
            current=int(current) if current is not None else None,
            heating_stop=self.number(CONF_HEATING_STOP),
            connected=self._connected,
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
            step=parse_attribute(start_state, ATTR_STEP),
            forecast=self._expected_temperature(now),
            alarm=self.has_alarm(),
            stale=self._data_age(now) > STALE_AFTER,
            outdoor_stale=self._outdoor_age(now) > OUTDOOR_STALE_AFTER,
            degree_minutes=shows_degree_minutes(
                self.hass, self.entities[CONF_START_VALUE]
            ),
            frozen=self._frozen(now),
            blocked=self._is_on(CONF_BLOCK),
            writes_24h=len(self._writes_24h(now)),
            stopped=self._tracker.stopped,
            degree_minutes_now=self.live(CONF_DEGREE_MINUTES),
            counts_degree_minutes=CONF_DEGREE_MINUTES in self.entities,
            add_heat_diff=self.add_heat_diff,
            protection_known=self._protection_known(),
        )

    def _mild_defrosts(self, now: datetime) -> MildDefrosts:
        """Count the defrosts in mild weather, by local day."""
        return self._monitor.mild_defrosts(
            now, dt_util.get_default_time_zone(), self.settings.mild_defrost_limit
        )

    @staticmethod
    def _run_length(runtime: float, cold_starts: int) -> float | None:
        """Return the minutes per cold start or None without a start."""
        return round(runtime / cold_starts / 60) if cold_starts else None

    @callback
    def async_refresh_data(self) -> None:
        """Recalculate all values and update the entities."""
        self.async_set_updated_data(self._calculate())
