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
from homeassistant.exceptions import (
    ConfigEntryError,
    HomeAssistantError,
    ServiceValidationError,
)
from homeassistant.helpers import (
    config_validation as cv,
    entity_registry as er,
    issue_registry as ir,
)
from homeassistant.helpers.entity_registry import EventEntityRegistryUpdatedData
from homeassistant.helpers.event import async_track_entity_registry_updated_event
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType

from .binary_sensor import BINARY_SENSORS
from .const import (
    CONF_COMPARE_VALUE,
    CONF_COOLING_START,
    CONF_FREQUENCY,
    CONF_INITIAL_WRITES,
    CONF_LOG_ENTITIES,
    CONF_REFERENCE_ROOM,
    CONF_REFERENCE_ROOM_TARGET,
    CONF_ROOM,
    CONF_ROOM_TARGET,
    CONF_SHOW_DASHBOARD,
    CONF_START_VALUE,
    DOMAIN,
    ISSUE_CONFLICT,
    ISSUE_COOLING_SOURCE,
    ISSUE_DEW_SOURCE,
    ISSUE_FOREIGN,
    ISSUE_SELF_DISABLED,
    ISSUE_SOURCE,
    OLD_TIME_KEYS,
    SERVICE_GET_DASHBOARD,
    STORAGE_KEY,
    STORAGE_VERSION,
)
from .coordinator import (
    NibeGmConfigEntry,
    NibeGmCoordinator,
    kept_after_removal,
    worth_keeping,
)
from .coordinator_data import start_value_error
from .dashboard_config import async_build_dashboard
from .sensor import (
    COOLING_SENSORS,
    MONITORING_SENSORS,
    SCHEDULE_SENSOR,
    SENSORS,
    cooling_sensors,
)

async_register_dashboard: Callable[[HomeAssistant, NibeGmConfigEntry], None] | None
try:
    from .dashboard import (
        async_register_cards,
        async_register_dashboard,
        async_remove_cards,
    )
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
    if error := start_value_error(hass, entry.data[CONF_START_VALUE]):
        raise ConfigEntryError(translation_domain=DOMAIN, translation_key=error)
    coordinator = NibeGmCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    _async_remove_unused(hass, entry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    _async_follow_renames(hass, entry)
    # Also without our own dashboard: a copy of it needs the card and the theme.
    await _async_add_look(hass)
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
    # Every sensor whose source was removed. Otherwise it stays "unavailable".
    unused += [
        (Platform.SENSOR, item.key)
        for item in (*SENSORS, *MONITORING_SENSORS)
        if item.source is not None and item.source not in sources
    ]
    if CONF_FREQUENCY not in sources:
        unused += [(Platform.BINARY_SENSOR, item.key) for item in BINARY_SENSORS]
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


async def _async_add_look(hass: HomeAssistant) -> None:
    """Offer the own card and the theme. Problems here never stop the control."""
    if async_register_dashboard is None:
        return
    try:
        await async_register_cards(hass)
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError) as err:
        _LOGGER.warning("Could not add the look of the dashboard: %s", err)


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
        entry.runtime_data.async_source_renamed(old_entity_id, event.data["entity_id"])
        data = {
            key: event.data["entity_id"] if value == old_entity_id else value
            for key, value in entry.data.items()
        }
        options = {
            key: event.data["entity_id"] if value == old_entity_id else value
            for key, value in entry.options.items()
        }
        if logged := entry.options.get(CONF_LOG_ENTITIES):
            options[CONF_LOG_ENTITIES] = [
                event.data["entity_id"] if item == old_entity_id else item
                for item in logged
            ]
        hass.config_entries.async_update_entry(entry, data=data, options=options)
        hass.config_entries.async_schedule_reload(entry.entry_id)

    tracked = [
        *entry.runtime_data.entities.values(),
        *watched,
        *entry.runtime_data.dew_sources.values(),
        *(entry.options.get(CONF_LOG_ENTITIES) or ()),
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
    if entry.disabled_by is not None and async_register_dashboard is not None:
        # A reload keeps the look, so that the pages do not flicker.
        async_remove_cards(hass)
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
        initial = int(entry.data.get(CONF_INITIAL_WRITES, 0))
        if stored is None or not worth_keeping(data, initial):
            await store.async_remove()
        else:
            await store.async_save(kept_after_removal(data))
    for issue_id in (
        ISSUE_CONFLICT,
        ISSUE_COOLING_SOURCE,
        ISSUE_DEW_SOURCE,
        ISSUE_FOREIGN,
        ISSUE_SELF_DISABLED,
        ISSUE_SOURCE,
    ):
        ir.async_delete_issue(hass, DOMAIN, issue_id)
    if async_register_dashboard is not None:
        async_remove_cards(hass)
