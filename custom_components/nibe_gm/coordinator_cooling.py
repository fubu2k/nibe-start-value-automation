"""Evaluation of cooling. It only reads and never writes to the heat pump."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING

from homeassistant.const import (
    ATTR_UNIT_OF_MEASUREMENT,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfTemperature,
)
from homeassistant.core import (
    CoreState,
    HomeAssistant,
    callback,
)
from homeassistant.helpers import (
    entity_registry as er,
    issue_registry as ir,
)
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import (
    EnergyConverter,
    PowerConverter,
    TemperatureConverter,
)

from .const import (
    CONF_COOLING,
    CONF_COOLING_CURVE,
    CONF_COOLING_ENERGY,
    CONF_COOLING_START,
    CONF_COOLING_SUPPLY_CALC,
    CONF_DEW_ROOM,
    CONF_FREQUENCY,
    CONF_HEATING_STOP,
    CONF_HUMIDITY,
    CONF_NIBE_AVG,
    CONF_NUMBER_OF_STARTS,
    CONF_PRIORITY,
    CONF_PV_SURPLUS,
    CONF_RETURN,
    CONF_START_VALUE,
    COOLING_AUTO,
    COOLING_DAYS,
    COOLING_ENTITIES,
    COOLING_MODES,
    COOLING_ON,
    COOLING_PARAMETER_IDS,
    COOLING_PERMITTED_PARAMETER_ID,
    DEW_ENTITIES,
    DEW_POINT_MARGIN,
    DOMAIN,
    ENERGY_LIMITS,
    ISSUE_COOLING_SOURCE,
    ISSUE_DEW_SOURCE,
    ISSUE_SOURCE,
    MYUPLINK_DOMAIN,
    POWER_LIMITS,
    VIEW_AUTO,
)
from .cooling import (
    CoolingDetector,
    CoolingFigures,
    CoolingRuns,
    CoolingSeason,
    Readings as CoolingReadings,
    RunEvent,
    compressor_state,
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
from .cooling_schedule import CoolingSchedule, Reason
from .coordinator_base import ReadingsCoordinator
from .coordinator_data import (
    app_name,
    parse_number,
    unit_of,
)
from .history import (
    COOLING_RECENT,
    RunSplit,
    StartKind,
    hours_above_zero,
    split_runs,
    unseen_time,
)
from .logic import (
    Snapshot,
)
from .monitor import (
    MAX_GAP,
    CoolingTick,
    Day,
)

if TYPE_CHECKING:
    from .coordinator import NibeGmConfigEntry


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


class CoolingCoordinator(ReadingsCoordinator):
    """Adds everything about cooling."""

    def __init__(self, hass: HomeAssistant, entry: NibeGmConfigEntry) -> None:
        """Initialize the coordinator."""
        super().__init__(hass, entry)
        self._setup_cooling(entry)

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
        self._cooling_unknown = False
        # When cooling was last detected or a cooling run was going
        self._cooling_seen: datetime | None = None
        self._was_cooling = False
        self.view: str = VIEW_AUTO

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
        """Name the entities to turn on if a source is missing."""
        missing = self.cooling_missing() if self.evaluates_cooling else {}
        self._async_name_missing(ISSUE_COOLING_SOURCE, missing.values())
        selected = [
            entity_id
            for entity_id in (*self.entities.values(), self.weather, self.pv_surplus)
            if entity_id
        ]
        self._async_name_missing(ISSUE_SOURCE, filter(self._source_gone, selected))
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
                "app": app_name(self.hass, self.entities.get(CONF_START_VALUE)),
                "entities": "\n".join(f"- `{item}`" for item in entities),
            },
        )

    def _cooling(
        self, now: datetime, snapshot: Snapshot
    ) -> tuple[bool | None, bool | None]:
        """Return whether cooling is running and whether it is cooling season."""
        if not self.evaluates_cooling:
            return None, None
        if self.silent(CONF_PRIORITY):
            # Only the last values from before are left. They say nothing.
            snapshot = replace(
                snapshot,
                priority=None,
                compressor_status=None,
                supply=None,
                defrost=None,
                nibe_avg=None,
            )
        readings = CoolingReadings(
            priority=snapshot.priority,
            frequency=self.live(CONF_FREQUENCY),
            has_frequency=CONF_FREQUENCY in self.entities,
            compressor_status=snapshot.compressor_status,
            supply=snapshot.supply,
            return_line=self.live(CONF_RETURN),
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
            self._save_later()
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
            unseen=self.live(CONF_PRIORITY) is None,
        )
        if event is not None or sorted_now:
            self._save_later()
        start = self._cooling_number(CONF_COOLING_START)
        _dew, margin = self._dew_point(snapshot.supply)
        # Without a reading, nobody knows whether the heat pump cools.
        self._cooling_unknown = active is None
        self._cooling_tick = CoolingTick(
            active=active is True,
            # Without a reading of the compressor, no runtime is added.
            running=self._runs.running and compressor is True,
            cold_meter=None if self.silent(CONF_PRIORITY) else self._cold_meter(),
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

    def _own_cooling_curve(self) -> bool | None:
        """Return whether the heat pump uses an own cooling curve.

        NIBE numbers the curves. Curve 0 is the one the user draws point by point.
        """
        curve = self._cooling_number(CONF_COOLING_CURVE)
        return None if curve is None else round(curve) == 0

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
            self._save_later()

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
            (
                "cool_runtime",
                "cool_ends",
                "cool_aborts",
                "cool_cold",
                "cool_energy",
                "cool_cold_alone",
                "cool_energy_alone",
            ),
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

        # Only times with a reading of both belong into the performance factor.
        cold = sums["cool_cold"] - sums["cool_cold_alone"]
        used = sums["cool_energy"] - sums["cool_energy_alone"]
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
                round(cold / used, 1) if metered and used >= 1 and cold > 0 else None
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
                own_curve=self._own_cooling_curve(),
                curve_first=self._schedule.reason is Reason.EVERYWHERE,
            ),
            self.texts,
        )

    async def async_set_view(self, view: str) -> None:
        """Choose which charts the dashboard shows. Nothing is written."""
        if (view := valid_view(view)) == self.view:
            return
        self.view = view
        self._save_now.async_schedule_call()
        self._refresh.async_schedule_call()

    def _unseen_time(self, now: datetime) -> timedelta:
        """Return for how long nobody saw the heat pump in the last 14 days."""
        start = self._tracker.window_start(now)
        if start is None:
            return timedelta(0)
        return unseen_time(self._priority, start, now, self._outages)

    def _run_split(self, now: datetime) -> RunSplit | None:
        """Sort the runs of the last 14 days by what they began with.

        The start value only decides when a run for heating begins.
        """
        start = self._tracker.window_start(now)
        if start is None or CONF_NUMBER_OF_STARTS not in self.entities:
            # Without the counter, old starts would take all runs that follow.
            return None
        return split_runs(
            self._frequency,
            self._priority,
            self._tracker.starts,
            start,
            now,
            unseen=self._tracker.unseen,
            waiting=self._tracker.running,
        )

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
        # Cooling runs have their own figure and their own starts. That also applies
        # to runs from before the evaluation of cooling was turned off.
        runtime = max(
            runtime
            - self._monitor.cooling_runtime(dt_util.as_local(start), dt_util.now()),
            0.0,
        )
        return self._run_length(
            runtime, self._tracker.count_starts(start, StartKind.COLD)
        )
