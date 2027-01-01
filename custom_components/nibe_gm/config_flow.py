"""Configuration through the user interface."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any, override

import probatio as vol

from homeassistant.components.binary_sensor import DOMAIN as BINARY_SENSOR_DOMAIN
from homeassistant.components.weather import DOMAIN as WEATHER_DOMAIN
from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, State, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.selector import (
    ActionSelector,
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .const import (
    ADD_HEAT_DIFF_RANGE,
    ALERTS,
    ALERTS_OFF_BY_DEFAULT,
    CONF_ADD_HEAT,
    CONF_ADD_HEAT_DIFF,
    CONF_ALARM,
    CONF_ALARM_COUNT,
    CONF_ALERTS,
    CONF_BLOCK,
    CONF_CONFIRM_MINUTES,
    CONF_CONNECTIVITY,
    CONF_COOLING,
    CONF_COOLING_AT_NIGHT,
    CONF_COOLING_FLOW_MIN,
    CONF_COOLING_HOURS_MAX,
    CONF_COOLING_RUNTIME_GOOD,
    CONF_COOLING_STARTS_MAX,
    CONF_COOLING_SUPPLY_MIN,
    CONF_DEFROST_FLOW_MIN,
    CONF_DEW_ROOM,
    CONF_ENERGY,
    CONF_EVALUATE_ZONES,
    CONF_FLOW_MIN,
    CONF_FORECAST_HOURS,
    CONF_HEAT_OUTPUT,
    CONF_HIGH_OUTPUT_FROM,
    CONF_HOT_WATER_CHARGING,
    CONF_HOT_WATER_MIN,
    CONF_HOT_WATER_TOP,
    CONF_HUMIDITY,
    CONF_HYSTERESIS,
    CONF_INITIAL_WRITES,
    CONF_LANGUAGE,
    CONF_LEGIONELLA,
    CONF_LEGIONELLA_DAYS,
    CONF_LEGIONELLA_TEMP,
    CONF_LOCK_HOURS,
    CONF_LOG_ENTITIES,
    CONF_MAX_DEVIATION,
    CONF_MAX_ERRORS,
    CONF_MILD_DEFROST_LIMIT,
    CONF_NOTIFY_ACTIONS,
    CONF_PUMP_TYPE,
    CONF_PV_SURPLUS,
    CONF_REFERENCE_ROOM,
    CONF_REFERENCE_ROOM_TARGET,
    CONF_ROOM,
    CONF_ROOM_TARGET,
    CONF_RUNTIME_GOOD,
    CONF_RUNTIME_MIN,
    CONF_SERIES,
    CONF_SETTLE_HOURS,
    CONF_SHOW_DASHBOARD,
    CONF_STAGE_COLD,
    CONF_STAGE_MILD,
    CONF_STAGE_WARM,
    CONF_START_VALUE,
    CONF_SUPPLY_TOLERANCE,
    CONF_T_HIGH,
    CONF_T_LOW,
    CONF_WEATHER,
    COOLING_ENTITIES,
    COOLING_HOURS_MAX_RANGE,
    COOLING_MODES,
    COOLING_RUNTIME_GOOD_RANGE,
    COOLING_SHOWN,
    COOLING_STARTS_MAX_RANGE,
    COOLING_SUPPLY_MIN_RANGE,
    DEFAULT_OPTIONS,
    DEW_ENTITIES,
    DOMAIN,
    EXTRA_DOMAINS,
    EXTRA_ENTITIES,
    EXTRA_PARAMETER_IDS,
    FLOW_MIN_RANGE,
    HIGH_OUTPUT_RANGE,
    HYSTERESIS_RANGE,
    LANGUAGES,
    LOCK_RANGE,
    LOG_DOMAINS,
    MILD_DEFROST_LIMIT_RANGE,
    MODBUS_DOMAIN,
    MODBUS_NUMBERS,
    MODBUS_REGISTERS,
    MYUPLINK_DOMAIN,
    OPTIONAL_ENTITIES,
    PARAMETER_IDS,
    PUMP_TYPES,
    REQUIRED_ENTITIES,
    ROOM_PLAUSIBLE,
    ROOM_TARGET_RANGE,
    SERIES_CHOICES,
    SETTLE_RANGE,
    STAGE_RANGE,
    T_HIGH_RANGE,
    T_LOW_RANGE,
    UNIT_DEGREE_MINUTES,
    WRITES_MAX,
)
from .coordinator_cooling import async_detect_cooling, async_heat_pump_device
from .coordinator_data import (
    app_name,
    plausible_reading,
    source_number,
    start_value_error,
)
from .coordinator_messages import async_create_notify_script
from .logic import repaired, stage_form_errors
from .migration import Imported, async_import_settings
from .texts import select_texts

TITLE = ("NIBE Startwert-Automatik", "NIBE Start Value Automation")


def _number(
    minimum: float, maximum: float, step: float, unit: str | None = None
) -> NumberSelector:
    """Build an input field for numbers."""
    config = NumberSelectorConfig(
        min=minimum, max=maximum, step=step, mode=NumberSelectorMode.BOX
    )
    if unit:
        config["unit_of_measurement"] = unit
    return NumberSelector(config)


STAGE = _number(*STAGE_RANGE, UNIT_DEGREE_MINUTES)

STAGES_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_STAGE_WARM): STAGE,
        vol.Required(CONF_STAGE_MILD): STAGE,
        vol.Required(CONF_STAGE_COLD): STAGE,
        vol.Required(CONF_T_HIGH): _number(*T_HIGH_RANGE, "°C"),
        vol.Required(CONF_T_LOW): _number(*T_LOW_RANGE, "°C"),
        vol.Required(CONF_HYSTERESIS): _number(*HYSTERESIS_RANGE, "K"),
    }
)
INITIAL_STAGES_SCHEMA = STAGES_SCHEMA.extend(
    {vol.Required(CONF_INITIAL_WRITES, default=0): _number(0, WRITES_MAX, 1)}
)
TIMING_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_SETTLE_HOURS): _number(*SETTLE_RANGE, "h"),
        vol.Required(CONF_LOCK_HOURS): _number(*LOCK_RANGE, "h"),
        vol.Required(CONF_MAX_ERRORS): _number(1, 5, 1),
        vol.Required(CONF_CONFIRM_MINUTES): _number(1, 30, 1, "min"),
        vol.Required(CONF_MAX_DEVIATION): _number(2, 15, 1, "K"),
        vol.Required(CONF_SUPPLY_TOLERANCE): _number(2, 15, 1, "K"),
    }
)
NOTIFY_SCHEMA = vol.Schema({vol.Optional(CONF_NOTIFY_ACTIONS): ActionSelector()})
EXTRAS_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_PUMP_TYPE): SelectSelector(
            SelectSelectorConfig(
                options=list(PUMP_TYPES),
                translation_key=CONF_PUMP_TYPE,
                mode=SelectSelectorMode.LIST,
            )
        ),
        vol.Required(CONF_EVALUATE_ZONES): BooleanSelector(),
        vol.Optional(CONF_WEATHER): EntitySelector(
            EntitySelectorConfig(
                filter={
                    "domain": WEATHER_DOMAIN,
                    "supported_features": [
                        "weather.WeatherEntityFeature.FORECAST_HOURLY"
                    ],
                }
            )
        ),
        vol.Required(CONF_FORECAST_HOURS): _number(6, 24, 1, "h"),
        vol.Optional(CONF_ENERGY): EntitySelector(
            EntitySelectorConfig(domain="sensor", device_class=["energy", "power"])
        ),
        vol.Optional(CONF_HEAT_OUTPUT): EntitySelector(
            EntitySelectorConfig(domain="sensor", device_class="power")
        ),
        vol.Optional(CONF_ADD_HEAT): EntitySelector(
            EntitySelectorConfig(domain="sensor", device_class="power")
        ),
        vol.Optional(CONF_ROOM): EntitySelector(
            EntitySelectorConfig(domain="sensor", device_class="temperature")
        ),
        vol.Optional(CONF_REFERENCE_ROOM): EntitySelector(
            EntitySelectorConfig(domain="sensor", device_class="temperature")
        ),
        vol.Optional(CONF_HOT_WATER_CHARGING): EntitySelector(
            EntitySelectorConfig(domain="sensor", device_class="temperature")
        ),
        vol.Optional(CONF_HOT_WATER_TOP): EntitySelector(
            EntitySelectorConfig(domain="sensor", device_class="temperature")
        ),
        vol.Optional(CONF_LEGIONELLA): EntitySelector(
            EntitySelectorConfig(domain=EXTRA_DOMAINS[CONF_LEGIONELLA])
        ),
        vol.Optional(CONF_ALARM): EntitySelector(
            EntitySelectorConfig(domain=EXTRA_DOMAINS[CONF_ALARM])
        ),
        vol.Optional(CONF_ALARM_COUNT): EntitySelector(
            EntitySelectorConfig(domain="sensor")
        ),
        vol.Optional(CONF_BLOCK): EntitySelector(
            EntitySelectorConfig(domain=EXTRA_DOMAINS[CONF_BLOCK])
        ),
        vol.Optional(CONF_LOG_ENTITIES): EntitySelector(
            EntitySelectorConfig(domain=list(LOG_DOMAINS), multiple=True)
        ),
    }
)
MONITORING_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_ADD_HEAT_DIFF): _number(
            *ADD_HEAT_DIFF_RANGE, UNIT_DEGREE_MINUTES
        ),
        vol.Required(CONF_ROOM_TARGET): _number(*ROOM_TARGET_RANGE, "°C"),
        vol.Required(CONF_REFERENCE_ROOM_TARGET): _number(*ROOM_TARGET_RANGE, "°C"),
        vol.Required(CONF_HOT_WATER_MIN): _number(30, 55, 1, "°C"),
        vol.Required(CONF_LEGIONELLA_TEMP): _number(50, 70, 1, "°C"),
        vol.Required(CONF_LEGIONELLA_DAYS): _number(1, 90, 1, "d"),
        vol.Optional(CONF_ALERTS): SelectSelector(
            SelectSelectorConfig(
                options=list(ALERTS),
                translation_key=CONF_ALERTS,
                multiple=True,
                mode=SelectSelectorMode.LIST,
            )
        ),
    }
)
DASHBOARD_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_SHOW_DASHBOARD): BooleanSelector(),
        vol.Required(CONF_LANGUAGE): SelectSelector(
            SelectSelectorConfig(
                options=list(LANGUAGES),
                translation_key=CONF_LANGUAGE,
                mode=SelectSelectorMode.LIST,
            )
        ),
        vol.Required(CONF_SERIES): SelectSelector(
            SelectSelectorConfig(
                options=list(SERIES_CHOICES),
                translation_key=CONF_SERIES,
                mode=SelectSelectorMode.LIST,
            )
        ),
        vol.Required(CONF_RUNTIME_MIN): _number(15, 480, 5, "min"),
        vol.Required(CONF_RUNTIME_GOOD): _number(15, 480, 5, "min"),
        vol.Required(CONF_FLOW_MIN): _number(*FLOW_MIN_RANGE, "l/min"),
        vol.Required(CONF_DEFROST_FLOW_MIN): _number(*FLOW_MIN_RANGE, "l/min"),
        vol.Required(CONF_HIGH_OUTPUT_FROM): _number(*HIGH_OUTPUT_RANGE, "Hz"),
        vol.Required(CONF_MILD_DEFROST_LIMIT): _number(*MILD_DEFROST_LIMIT_RANGE, "°C"),
    }
)
# Everything here is only read. The integration writes nothing for cooling.
COOLING_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_COOLING): SelectSelector(
            SelectSelectorConfig(
                options=list(COOLING_MODES),
                translation_key=CONF_COOLING,
                mode=SelectSelectorMode.LIST,
            )
        ),
        **{
            vol.Optional(key): EntitySelector(EntitySelectorConfig(domain=domains))
            for key, domains in COOLING_ENTITIES.items()
        },
        vol.Required(CONF_COOLING_SUPPLY_MIN): _number(*COOLING_SUPPLY_MIN_RANGE, "°C"),
        vol.Required(CONF_COOLING_FLOW_MIN): _number(*FLOW_MIN_RANGE, "l/min"),
        vol.Required(CONF_COOLING_RUNTIME_GOOD): _number(
            *COOLING_RUNTIME_GOOD_RANGE, "min"
        ),
        vol.Required(CONF_COOLING_STARTS_MAX): _number(*COOLING_STARTS_MAX_RANGE),
        vol.Required(CONF_COOLING_HOURS_MAX): _number(*COOLING_HOURS_MAX_RANGE, "h"),
        vol.Required(CONF_COOLING_AT_NIGHT): BooleanSelector(),
        vol.Optional(CONF_PV_SURPLUS): EntitySelector(
            EntitySelectorConfig(domain="sensor", device_class="power")
        ),
        vol.Optional(CONF_HUMIDITY): EntitySelector(
            EntitySelectorConfig(domain="sensor", device_class="humidity")
        ),
        vol.Optional(CONF_DEW_ROOM): EntitySelector(
            EntitySelectorConfig(domain="sensor", device_class="temperature")
        ),
    }
)


def _entity_schema(
    entities: Mapping[str, str], marker: type[vol.Required | vol.Optional]
) -> vol.Schema:
    """Build one entity selector per source entity."""
    return vol.Schema(
        {
            marker(key): EntitySelector(
                EntitySelectorConfig(
                    domain=[domain, "number"] if key in MODBUS_NUMBERS else domain
                )
            )
            for key, domain in entities.items()
        }
    )


# myUplink offers some readings as text, and as a number with this at the end.
RAW_SUFFIX = "-raw"

REQUIRED_SCHEMA = _entity_schema(
    {key: item for key, item in REQUIRED_ENTITIES.items() if key != CONF_CONNECTIVITY},
    vol.Required,
).extend(
    # A local connection has no sensor for it. "_missing" asks for it otherwise.
    _entity_schema(
        {CONF_CONNECTIVITY: REQUIRED_ENTITIES[CONF_CONNECTIVITY]}, vol.Optional
    ).schema
)
OPTIONAL_SCHEMA = _entity_schema(OPTIONAL_ENTITIES, vol.Optional)


# Their state is a word by nature.
WITHOUT_NUMBER = (BINARY_SENSOR_DOMAIN, "input_boolean", "switch", WEATHER_DOMAIN)


def _shows_text(key: str, state: State | None) -> bool:
    """Return whether an entity shows a text where a number is needed."""
    return (
        state is not None
        and state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)
        and source_number(key, state) is None
    )


def _entity_error(hass: HomeAssistant, key: str, entity_id: str) -> str | None:
    """Return what is wrong with an entity, None if it can be used."""
    state = hass.states.get(entity_id)
    if state is None:
        return "entity_missing"
    if key == CONF_START_VALUE and (error := start_value_error(hass, entity_id)):
        return error
    entity = er.async_get(hass).async_get(entity_id)
    if key == CONF_LEGIONELLA and entity is not None and entity.platform == DOMAIN:
        # Our own sensor repeats this source, so it would only read itself.
        return "own_entity"
    if entity_id.partition(".")[0] not in WITHOUT_NUMBER and _shows_text(key, state):
        return "entity_not_a_number"
    return None


@callback
def async_detect_entities(hass: HomeAssistant) -> tuple[dict[str, str], list[str]]:
    """Find the entities of the heat pump: myUplink by parameter ID, else Modbus.

    Returns the enabled entities per key and the IDs of the disabled ones. With
    several heat pumps, the device with the most matches wins.
    """
    devices: dict[str | None, dict[str, er.RegistryEntry]] = {}
    numbers: dict[str, er.RegistryEntry] = {}
    for entity in er.async_get(hass).entities.values():
        if entity.platform != MYUPLINK_DOMAIN:
            continue
        for key, parameter_id in PARAMETER_IDS.items():
            domain = REQUIRED_ENTITIES.get(key) or OPTIONAL_ENTITIES[key]
            if entity.domain == domain and entity.unique_id.endswith(
                f"-{parameter_id}"
            ):
                devices.setdefault(entity.device_id, {})[key] = entity
        if entity.unique_id.endswith(RAW_SUFFIX):
            numbers[entity.unique_id.removesuffix(RAW_SUFFIX)] = entity
    if not devices:
        return _detect_registers(hass)
    best = max(devices.values(), key=len)
    for key, item in best.items():
        state = hass.states.get(item.entity_id)
        if (
            key != CONF_CONNECTIVITY
            and _shows_text(key, state)
            and item.unique_id in numbers
        ):
            # Some models show the operating mode as text, next to its number.
            best[key] = numbers[item.unique_id]
    found = {key: item.entity_id for key, item in best.items() if not item.disabled}
    disabled = sorted(item.entity_id for item in best.values() if item.disabled)
    return found, disabled


def _detect_registers(hass: HomeAssistant) -> tuple[dict[str, str], list[str]]:
    """Find the entities of "nibe_heatpump" by the address and name of the register."""
    devices: dict[str | None, dict[str, tuple[int, er.RegistryEntry]]] = {}
    for entity in er.async_get(hass).entities.values():
        if entity.platform != MODBUS_DOMAIN:
            continue
        register = (entity.unique_id.rpartition("-")[2], entity.original_name or "")
        for key, registers in MODBUS_REGISTERS.items():
            domain = REQUIRED_ENTITIES.get(key) or OPTIONAL_ENTITIES[key]
            if key in MODBUS_NUMBERS:
                domain = "number"
            if register not in registers or entity.domain != domain:
                continue
            found = devices.setdefault(entity.device_id, {})
            # An entity that is turned on comes first, then the order of the list.
            rank = registers.index(register) + len(registers) * bool(entity.disabled)
            if key not in found or rank < found[key][0]:
                found[key] = (rank, entity)
    if not devices:
        return {}, []
    best = max(devices.values(), key=len)
    items = {key: item for key, (_rank, item) in best.items()}
    return (
        {key: item.entity_id for key, item in items.items() if not item.disabled},
        sorted(item.entity_id for item in items.values() if item.disabled),
    )


@callback
def async_suggest_extras(hass: HomeAssistant, device_id: str | None) -> dict[str, str]:
    """Suggest the optional sources of the heat pump device.

    A meter in kWh on the same device (e.g. an integral helper) beats the
    current power of myUplink, because it does not depend on polling.
    """
    suggestions: dict[str, str] = {}
    if device_id is None:
        return suggestions
    for entity in er.async_entries_for_device(er.async_get(hass), device_id):
        if entity.disabled:
            continue
        device_class = entity.device_class or entity.original_device_class
        if (
            # The meters of the heat pump itself count heat, not electricity.
            entity.platform not in (MYUPLINK_DOMAIN, MODBUS_DOMAIN)
            and entity.domain == "sensor"
            and device_class == "energy"
        ):
            suggestions[CONF_ENERGY] = entity.entity_id
            continue
        for key, parameter_id in EXTRA_PARAMETER_IDS.items():
            domains = EXTRA_DOMAINS.get(key, ["sensor"])
            if (
                entity.platform == MYUPLINK_DOMAIN
                and entity.domain == domains[0]
                and entity.unique_id.endswith(f"-{parameter_id}")
            ):
                suggestions.setdefault(key, entity.entity_id)
    return suggestions


class NibeGmConfigFlow(ConfigFlow, domain=DOMAIN):
    """Initial setup and later change of the source entities."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the flow."""
        self._data: dict[str, Any] = {}
        self._imported: Imported | None = None

    @staticmethod
    @callback
    @override
    def async_get_options_flow(config_entry: ConfigEntry) -> NibeGmOptionsFlow:
        """Return the options flow."""
        return NibeGmOptionsFlow()

    def _show_entities(
        self,
        step_id: str,
        schema: vol.Schema,
        values: Mapping[str, Any],
        errors: dict[str, str] | None = None,
        *,
        suggest: bool = True,
    ) -> ConfigFlowResult:
        """Show an entity form, prefilled with detected entities.

        Without "suggest", only the given values are filled in. A field that the
        user cleared earlier then stays empty.
        """
        found, disabled = async_detect_entities(self.hass)
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(
                schema, {**found, **values} if suggest else values
            ),
            errors=errors,
            description_placeholders={
                "app": app_name(
                    self.hass, values.get(CONF_START_VALUE) or self._start_value()
                ),
                "disabled": "\n".join(f"- `{item}`" for item in disabled) or "–",
            },
        )

    def _start_value(self) -> str | None:
        """Return the start value that was selected earlier, if there is one."""
        if self.source == SOURCE_RECONFIGURE:
            return self._get_reconfigure_entry().data.get(CONF_START_VALUE)
        return self._data.get(CONF_START_VALUE)

    def _missing(self, user_input: Mapping[str, Any]) -> dict[str, str]:
        """Return an error for every entity that cannot be used."""
        errors = {
            key: error
            for key, entity_id in user_input.items()
            if (error := _entity_error(self.hass, key, entity_id)) is not None
        }
        start = user_input.get(CONF_START_VALUE)
        entry = er.async_get(self.hass).async_get(start) if start else None
        if (
            start is not None
            and CONF_CONNECTIVITY not in user_input
            and (entry is None or entry.platform != MODBUS_DOMAIN)
        ):
            # Other sources, above all myUplink, can go on showing the last values
            # while the heat pump is offline.
            errors[CONF_CONNECTIVITY] = "connectivity_needed"
        return errors

    @override
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 1: entities the control depends on."""
        errors: dict[str, str] = {}
        if user_input is not None and not (errors := self._missing(user_input)):
            self._data = dict(user_input)
            return await self.async_step_statistics()
        return self._show_entities(
            "user",
            REQUIRED_SCHEMA,
            user_input or {},
            errors,
            suggest=user_input is None,
        )

    async def async_step_statistics(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 2: entities for statistics and dashboard."""
        errors: dict[str, str] = {}
        if user_input is not None and not (errors := self._missing(user_input)):
            self._data.update(user_input)
            return await self.async_step_stages()
        return self._show_entities(
            "statistics",
            OPTIONAL_SCHEMA,
            user_input or {},
            errors,
            suggest=user_input is None,
        )

    async def async_step_stages(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 3: stages and thresholds."""
        errors: dict[str, str] = {}
        if user_input is None:
            # Take over what the existing automation uses: same times, same lock.
            self._imported = async_import_settings(
                self.hass, self._data[CONF_START_VALUE]
            )
        imported = self._imported.options if self._imported else {}
        if user_input is not None and not (errors := stage_form_errors(user_input)):
            options = {**DEFAULT_OPTIONS, **imported, **user_input}
            self._data[CONF_INITIAL_WRITES] = int(options.pop(CONF_INITIAL_WRITES))
            if room := self._room_sensor():
                options.setdefault(CONF_ROOM, room)
            return self.async_create_entry(
                title=select_texts({}, self.hass.config.language)(*TITLE),
                data=self._data,
                options=options,
            )
        suggested: dict[str, Any] = {**DEFAULT_OPTIONS, **imported}
        if self._imported is not None and self._imported.writes is not None:
            suggested[CONF_INITIAL_WRITES] = self._imported.writes
        current = self.hass.states.get(self._data[CONF_START_VALUE])
        return self.async_show_form(
            step_id="stages",
            data_schema=self.add_suggested_values_to_schema(
                INITIAL_STAGES_SCHEMA, user_input or suggested
            ),
            errors=errors,
            description_placeholders={
                "current": current.state if current else "–",
                "imported": (
                    f"`{self._imported.automation}`" if self._imported else "–"
                ),
            },
        )

    def _room_sensor(self) -> str | None:
        """Return the room sensor of the heat pump if it is connected."""
        start = er.async_get(self.hass).async_get(self._data[CONF_START_VALUE])
        room = async_suggest_extras(self.hass, start.device_id if start else None).get(
            CONF_ROOM
        )
        state = self.hass.states.get(room) if room else None
        value = plausible_reading(CONF_ROOM, state)
        low, high = ROOM_PLAUSIBLE
        return room if value is not None and low <= value <= high else None

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the entities of the control."""
        errors: dict[str, str] = {}
        if user_input is not None and not (errors := self._missing(user_input)):
            self._data = dict(user_input)
            return await self.async_step_reconfigure_statistics()
        return self._show_entities(
            "reconfigure",
            REQUIRED_SCHEMA,
            user_input or self._get_reconfigure_entry().data,
            errors,
            suggest=False,
        )

    async def async_step_reconfigure_statistics(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the entities for statistics and dashboard."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None and not (errors := self._missing(user_input)):
            # Replace instead of merge: fields that were cleared must go.
            return self.async_update_reload_and_abort(
                entry,
                data={
                    **self._data,
                    **user_input,
                    CONF_INITIAL_WRITES: entry.data.get(CONF_INITIAL_WRITES, 0),
                },
            )
        return self._show_entities(
            "reconfigure_statistics",
            OPTIONAL_SCHEMA,
            user_input or entry.data,
            errors,
            suggest=False,
        )


class NibeGmOptionsFlow(OptionsFlowWithReload):
    """Change the settings."""

    # Sources for cooling that the form showed filled in or suggested
    _cooling_offered: frozenset[str] = frozenset()
    # The same for the other sources
    _extras_offered: frozenset[str] = frozenset()

    def _source_errors(
        self, user_input: Mapping[str, Any], keys: Iterable[str]
    ) -> dict[str, str]:
        """Return an error for every source that cannot be used.

        A saved source that is gone for now does not keep other changes from being
        saved. It is named under "Repairs". Sources that are only shown may
        be a text.
        """
        errors: dict[str, str] = {}
        for key in keys:
            if not (entity_id := user_input.get(key)):
                continue
            error = _entity_error(self.hass, key, entity_id)
            saved = self.config_entry.options.get(key) == entity_id
            unread = key in COOLING_SHOWN and error == "entity_not_a_number"
            if unread or (saved and error == "entity_missing"):
                continue
            if error is not None:
                errors[key] = error
        return errors

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the menu."""
        return self.async_show_menu(
            step_id="init",
            menu_options=[
                "stages",
                "timing",
                "extras",
                "monitoring",
                "cooling",
                "notify",
                "dashboard",
            ],
        )

    def _show(
        self,
        step_id: str,
        schema: vol.Schema,
        user_input: dict[str, Any] | None,
        errors: dict[str, str] | None = None,
    ) -> ConfigFlowResult:
        """Show a form with the current settings."""
        values = user_input or {
            **DEFAULT_OPTIONS,
            **repaired(self.config_entry.options),
        }
        if user_input is None and CONF_ALERTS not in self.config_entry.options:
            # Setups from before version 1.6: show what really applies. Messages
            # that were added later are off until they are selected.
            values[CONF_ALERTS] = [
                alert for alert in ALERTS if alert not in ALERTS_OFF_BY_DEFAULT
            ]
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(schema, values),
            errors=errors,
        )

    def _save(self, changes: Mapping[str, Any]) -> ConfigFlowResult:
        """Save the changes without losing the other settings."""
        return self.async_create_entry(data={**self.config_entry.options, **changes})

    async def async_step_stages(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change stages and thresholds."""
        errors: dict[str, str] = {}
        if user_input is not None and not (errors := stage_form_errors(user_input)):
            return self._save(user_input)
        return self._show("stages", STAGES_SCHEMA, user_input, errors)

    async def async_step_timing(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change waiting times and safety limits."""
        if user_input is not None:
            return self._save(user_input)
        return self._show("timing", TIMING_SCHEMA, None)

    async def async_step_extras(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the evaluation and the weather forecast."""
        errors = self._source_errors(user_input or {}, (CONF_WEATHER, *EXTRA_ENTITIES))
        if user_input is not None and not errors:
            # A cleared field is missing in the input and has to stay empty. A field
            # that was never filled is not stored, so that it can still be suggested
            # once its entity is turned on in myUplink.
            cleared = dict.fromkeys(
                key
                for key in (CONF_WEATHER, *EXTRA_ENTITIES)
                if key in self.config_entry.options or key in self._extras_offered
            )
            return self._save({**cleared, CONF_LOG_ENTITIES: [], **user_input})
        # Suggest only what has never been set. A cleared field stays empty.
        start = er.async_get(self.hass).async_get(
            self.config_entry.data[CONF_START_VALUE]
        )
        suggestions = {
            key: entity_id
            for key, entity_id in async_suggest_extras(
                self.hass, start.device_id if start else None
            ).items()
            if key not in self.config_entry.options
        }
        # Keep what was offered when the form comes back with an error.
        if user_input is None:
            self._extras_offered = frozenset(suggestions)
        values = {**DEFAULT_OPTIONS, **suggestions, **self.config_entry.options}
        return self.async_show_form(
            step_id="extras",
            data_schema=self.add_suggested_values_to_schema(
                EXTRAS_SCHEMA, user_input or values
            ),
            errors=errors,
        )

    async def async_step_monitoring(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the limits of the monitoring and the push messages."""
        if user_input is not None:
            return self._save({CONF_ALERTS: [], **user_input})
        return self._show("monitoring", MONITORING_SCHEMA, None)

    async def async_step_cooling(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change whether cooling is evaluated, and its sources."""
        errors: dict[str, str] = {}
        if user_input is not None and (
            bool(user_input.get(CONF_HUMIDITY)) != bool(user_input.get(CONF_DEW_ROOM))
        ):
            # The dew point needs the humidity and the temperature of one room.
            errors["base"] = "dew_point_sources"
        elif user_input is not None:
            errors = self._source_errors(
                user_input, (*COOLING_ENTITIES, *DEW_ENTITIES, CONF_PV_SURPLUS)
            )
        if user_input is not None and not errors:
            # A cleared field is missing in the input and has to stay empty.
            # A field that was never filled is not stored: its entity may still
            # be turned off in myUplink and is taken over once it is turned on.
            cleared = dict.fromkeys(
                [
                    *(
                        key
                        for key in COOLING_ENTITIES
                        if key in self.config_entry.options
                        or key in self._cooling_offered
                    ),
                    *DEW_ENTITIES,
                    CONF_PV_SURPLUS,
                ]
            )
            return self._save({**cleared, **user_input})
        found, disabled = async_detect_cooling(
            self.hass,
            async_heat_pump_device(self.hass, self.config_entry.data[CONF_START_VALUE]),
        )
        # Suggest only what has never been set. A cleared field stays empty.
        suggestions = {
            key: entity_id
            for key, entity_id in found.items()
            if key not in self.config_entry.options
        }
        # Keep what was offered when the form comes back with an error.
        if user_input is None:
            self._cooling_offered = frozenset(suggestions)
        values = user_input or {
            **DEFAULT_OPTIONS,
            **suggestions,
            **self.config_entry.options,
        }
        return self.async_show_form(
            step_id="cooling",
            data_schema=self.add_suggested_values_to_schema(COOLING_SCHEMA, values),
            errors=errors,
            description_placeholders={
                "app": app_name(
                    self.hass, self.config_entry.data.get(CONF_START_VALUE)
                ),
                "disabled": "\n".join(
                    f"- `{item}`" for item in sorted(set(disabled.values()))
                )
                or "–",
            },
        )

    async def async_step_notify(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the notification actions."""
        errors: dict[str, str] = {}
        if user_input is not None:
            actions = user_input.get(CONF_NOTIFY_ACTIONS) or []
            try:
                await async_create_notify_script(self.hass, actions)
            except vol.Invalid, HomeAssistantError:
                errors["base"] = "invalid_actions"
            else:
                return self._save({CONF_NOTIFY_ACTIONS: actions})
        return self._show("notify", NOTIFY_SCHEMA, user_input, errors)

    async def async_step_dashboard(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the dashboard settings and the guide values."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input[CONF_RUNTIME_GOOD] < user_input[CONF_RUNTIME_MIN]:
                errors["base"] = "runtime_order"
            else:
                return self._save(user_input)
        return self._show("dashboard", DASHBOARD_SCHEMA, user_input, errors)
