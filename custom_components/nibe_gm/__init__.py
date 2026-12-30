"""Adapts the compressor start value of a NIBE heat pump to the outdoor temperature."""

from __future__ import annotations

from collections.abc import Callable
import logging
from typing import Any

from homeassistant.const import Platform
from homeassistant.core import (
    Event,
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import (
    config_validation as cv,
    entity_registry as er,
    issue_registry as ir,
)
from homeassistant.helpers.entity_registry import EventEntityRegistryUpdatedData
from homeassistant.helpers.event import async_track_entity_registry_updated_event
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType

from .const import (
    CONF_ADD_HEAT,
    CONF_COMPARE_VALUE,
    CONF_COOLING_START,
    CONF_ENERGY,
    CONF_FLOW,
    CONF_HEAT_OUTPUT,
    CONF_HOT_WATER_CHARGING,
    CONF_REFERENCE_ROOM,
    CONF_REFERENCE_ROOM_TARGET,
    CONF_RETURN,
    CONF_ROOM,
    CONF_ROOM_TARGET,
    CONF_SHOW_DASHBOARD,
    DOMAIN,
    ISSUE_CONFLICT,
    ISSUE_COOLING_SOURCE,
    ISSUE_DEW_SOURCE,
    ISSUE_SELF_DISABLED,
    OLD_TIME_KEYS,
    SERVICE_GET_DASHBOARD,
    STORAGE_KEY,
    STORAGE_VERSION,
)
from .coordinator import NibeGmConfigEntry, NibeGmCoordinator, kept_after_removal
from .dashboard_config import async_build_dashboard
from .sensor import COOLING_SENSORS, SCHEDULE_SENSOR, cooling_sensors

async_register_dashboard: Callable[[HomeAssistant, NibeGmConfigEntry], None] | None
try:
    from .dashboard import async_register_dashboard
except ImportError:
    # Lovelace internals changed. The control must keep working regardless.
    async_register_dashboard = None

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the action."""

    @callback
    def get_dashboard(call: ServiceCall) -> ServiceResponse:
        """Return the dashboard configuration for copying."""
        entries = hass.config_entries.async_loaded_entries(DOMAIN)
        if not entries:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="not_loaded"
            )
        return async_build_dashboard(hass, entries[0])

    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_DASHBOARD,
        get_dashboard,
        supports_response=SupportsResponse.ONLY,
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: NibeGmConfigEntry) -> bool:
    """Set up the integration."""
    coordinator = NibeGmCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    _async_remove_unused(hass, entry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    _async_follow_renames(hass, entry)
    if entry.options.get(CONF_SHOW_DASHBOARD, True):
        _async_add_dashboard(hass, entry)
    return True


@callback
def _async_remove_unused(hass: HomeAssistant, entry: NibeGmConfigEntry) -> None:
    """Remove the entities of extras that have been switched off."""
    # Replaced in 1.6 by the cold starts per year
    unused: list[tuple[Platform, str]] = [(Platform.SENSOR, "limit_date")]
    # Replaced in 1.18 by one continuous check
    unused += [(Platform.TIME, key) for key in OLD_TIME_KEYS]
    if entry.runtime_data.weather is None:
        unused += [
            (Platform.SWITCH, "forecast"),
            (Platform.SENSOR, "forecast_mean"),
            (Platform.SENSOR, "decision_basis"),
        ]
    sources = entry.runtime_data.entities
    if CONF_ENERGY not in sources:
        unused.append((Platform.SENSOR, "energy_today"))
    if CONF_ADD_HEAT not in sources:
        unused += [
            (Platform.SENSOR, "add_heat_today"),
            (Platform.SENSOR, "add_heat_energy_today"),
        ]
    if CONF_HEAT_OUTPUT not in sources:
        unused += [
            (Platform.SENSOR, "cop_today"),
            (Platform.SENSOR, "cop_heating_band"),
        ]
    unused += [
        (Platform.SENSOR, key)
        for key, source in (
            ("spread_today", CONF_RETURN),
            ("flow_today", CONF_FLOW),
            ("hot_water_energy_today", CONF_ENERGY),
            ("hot_water_share", CONF_ENERGY),
            ("kwh_per_degree_day", CONF_ENERGY),
            ("legionella_last", CONF_HOT_WATER_CHARGING),
            ("room_7d", CONF_ROOM),
            ("heating_curve", CONF_ROOM),
        )
        if source not in sources
    ]
    unused += [
        (Platform.NUMBER, key)
        for key, source in (
            (CONF_ROOM_TARGET, CONF_ROOM),
            (CONF_REFERENCE_ROOM_TARGET, CONF_REFERENCE_ROOM),
        )
        if source not in sources
    ]
    if not entry.runtime_data.evaluates_cooling:
        unused += [
            (Platform.BINARY_SENSOR, "cooling_active"),
            (Platform.BINARY_SENSOR, "cooling_view"),
            (Platform.SELECT, "view"),
            (Platform.SENSOR, SCHEDULE_SENSOR.key),
        ]
    if (
        not entry.runtime_data.evaluates_cooling
        or CONF_COOLING_START not in entry.runtime_data.cooling_sources
    ):
        unused.append((Platform.BINARY_SENSOR, "cooling_season"))
    wanted = {item.key for item in cooling_sensors(entry.runtime_data)}
    unused += [
        (Platform.SENSOR, item.key)
        for item in COOLING_SENSORS
        if item.key not in wanted
    ]
    if not entry.runtime_data.evaluates_zones:
        unused += [
            (Platform.SENSOR, "zone_evaluation"),
            (Platform.BUTTON, "reset_zones"),
            (Platform.SELECT, "compare"),
            (Platform.NUMBER, CONF_COMPARE_VALUE),
        ]
    registry = er.async_get(hass)
    for platform, key in unused:
        entity_id = registry.async_get_entity_id(
            platform, DOMAIN, f"{entry.entry_id}_{key}"
        )
        if entity_id is not None:
            registry.async_remove(entity_id)


@callback
def _async_add_dashboard(hass: HomeAssistant, entry: NibeGmConfigEntry) -> None:
    """Register the dashboard. Problems here never stop the control."""
    if async_register_dashboard is None:
        _LOGGER.warning("This Home Assistant version does not support the dashboard")
        return
    try:
        async_register_dashboard(hass, entry)
    except (AttributeError, KeyError, TypeError, ValueError) as err:
        _LOGGER.warning("Could not add the dashboard: %s", err)


@callback
def _async_follow_renames(hass: HomeAssistant, entry: NibeGmConfigEntry) -> None:
    """Adjust the configuration when a source entity gets a new entity ID.

    Turning a source for cooling on or off reloads the integration, so that
    "automatic" follows the entity for "start cooling" at once.
    """
    watched = set(entry.runtime_data.cooling_watched)
    if (add_heat_diff := entry.runtime_data.add_heat_diff_source) is not None:
        watched.add(add_heat_diff)

    @callback
    def registry_updated(event: Event[EventEntityRegistryUpdatedData]) -> None:
        """Take over the new entity ID."""
        if event.data["action"] != "update":
            return
        old_entity_id = event.data.get("old_entity_id")
        if old_entity_id is None:
            if event.data["entity_id"] in watched and (
                "disabled_by" in event.data["changes"]
            ):
                hass.config_entries.async_schedule_reload(entry.entry_id)
            return
        data = {
            key: event.data["entity_id"] if value == old_entity_id else value
            for key, value in entry.data.items()
        }
        options = {
            key: event.data["entity_id"] if value == old_entity_id else value
            for key, value in entry.options.items()
        }
        hass.config_entries.async_update_entry(entry, data=data, options=options)
        hass.config_entries.async_schedule_reload(entry.entry_id)

    tracked = [
        *entry.runtime_data.entities.values(),
        *watched,
        *entry.runtime_data.dew_sources.values(),
    ]
    if entry.runtime_data.pv_surplus is not None:
        tracked.append(entry.runtime_data.pv_surplus)
    if entry.runtime_data.weather is not None:
        tracked.append(entry.runtime_data.weather)
    entry.async_on_unload(
        async_track_entity_registry_updated_event(hass, tracked, registry_updated)
    )
    # Something may have been turned on or off while the setup was still running,
    # before anyone listened.
    if entry.runtime_data.cooling_changed():
        hass.config_entries.async_schedule_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: NibeGmConfigEntry) -> bool:
    """Unload the integration."""
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    await entry.runtime_data.async_close()
    return True


async def async_remove_entry(hass: HomeAssistant, entry: NibeGmConfigEntry) -> None:
    """Delete the stored data and open repair issues.

    The lock and the counter of writes stay. The heat pump has not forgotten its
    writes, and a new setup must not write again too early.
    """
    store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
    try:
        stored = await store.async_load()
    except (HomeAssistantError, OSError) as err:
        _LOGGER.warning("The stored data cannot be read and stays: %s", err)
    else:
        data = stored if isinstance(stored, dict) else {}
        if stored is None or data.get("last_attempt", "") is None:
            await store.async_remove()
        else:
            await store.async_save(kept_after_removal(data))
    for issue_id in (
        ISSUE_CONFLICT,
        ISSUE_COOLING_SOURCE,
        ISSUE_DEW_SOURCE,
        ISSUE_SELF_DISABLED,
    ):
        ir.async_delete_issue(hass, DOMAIN, issue_id)
