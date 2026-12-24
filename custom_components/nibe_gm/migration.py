"""Take over the settings of an existing automation for the start value.

Works with the former blueprint of this repository and with the hand-written
automation it was derived from. Values that cannot be read safely are left out,
the defaults apply for them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import time
import json
import logging
import math
import re
from typing import Any

from homeassistant.components.automation import DOMAIN as AUTOMATION_DOMAIN
from homeassistant.core import HomeAssistant

from .const import (
    CONF_CONFIRM_MINUTES,
    CONF_HYSTERESIS,
    CONF_LOCK_HOURS,
    CONF_MAX_DEVIATION,
    CONF_MAX_ERRORS,
    CONF_STAGE_COLD,
    CONF_STAGE_MILD,
    CONF_STAGE_WARM,
    CONF_SUPPLY_TOLERANCE,
    CONF_T_HIGH,
    CONF_T_LOW,
    DEFAULT_OPTIONS,
    HYSTERESIS_RANGE,
    STAGE_RANGE,
    T_HIGH_RANGE,
    T_LOW_RANGE,
    TIME_KEYS,
    WRITES_MAX,
)
from .logic import stage_errors

_LOGGER = logging.getLogger(__name__)

STAGE_KEYS = (CONF_STAGE_WARM, CONF_STAGE_MILD, CONF_STAGE_COLD)
# Limits of every value that is taken over: (lowest, highest)
LIMITS: dict[str, tuple[float, float]] = {
    CONF_STAGE_WARM: STAGE_RANGE[:2],
    CONF_STAGE_MILD: STAGE_RANGE[:2],
    CONF_STAGE_COLD: STAGE_RANGE[:2],
    CONF_T_HIGH: T_HIGH_RANGE[:2],
    CONF_T_LOW: T_LOW_RANGE[:2],
    CONF_HYSTERESIS: HYSTERESIS_RANGE[:2],
    CONF_LOCK_HOURS: (1, 24),
    CONF_MAX_ERRORS: (1, 5),
    CONF_CONFIRM_MINUTES: (1, 30),
    CONF_MAX_DEVIATION: (2, 15),
    CONF_SUPPLY_TOLERANCE: (2, 15),
}
LOCK_PATTERN = re.compile(r"timedelta\(\s*hours\s*=\s*(\d+(?:\.\d+)?)\s*\)")
DEVIATION_PATTERN = re.compile(r"\|\s*abs\s*<\s*(\d+(?:\.\d+)?)")
TOLERANCE_PATTERN = re.compile(r"\|\s*abs\s*<=\s*(\d+(?:\.\d+)?)")
WAIT_PATTERN = re.compile(r"^(\d{1,2}):(\d{2}):(\d{2})$")
PAIR = 2


@dataclass(slots=True)
class Imported:
    """Settings found in an automation."""

    automation: str
    options: dict[str, Any] = field(default_factory=dict)
    writes: int | None = None


def _number(value: Any) -> float | None:
    """Return a finite number or None."""
    try:
        number = float(value)
    except TypeError, ValueError, OverflowError:
        return None
    return number if math.isfinite(number) else None


def _time(value: Any) -> str | None:
    """Return a time as HH:MM:SS or None."""
    try:
        return time.fromisoformat(str(value)).isoformat()
    except ValueError:
        return None


def _times(triggers: list[Any]) -> dict[str, str]:
    """Map the time triggers to the two checks and their repetitions."""
    found = sorted(
        {
            parsed
            for trigger in triggers
            if isinstance(trigger, dict)
            and trigger.get("trigger", trigger.get("platform")) == "time"
            and isinstance(trigger.get("at"), str)
            and (parsed := _time(trigger["at"])) is not None
        }
    )
    if len(found) != len(TIME_KEYS):
        return {}
    return dict(zip(TIME_KEYS, found, strict=True))


def _from_inline(config: dict[str, Any]) -> dict[str, Any]:
    """Read the variables and limits of the hand-written automation."""
    options: dict[str, Any] = {}
    variables = config.get("variables") or {}
    stages = variables.get("stufen")
    if isinstance(stages, list) and len(stages) == len(STAGE_KEYS):
        options.update(zip(STAGE_KEYS, stages, strict=True))
    thresholds = variables.get("schwellen")
    if isinstance(thresholds, list) and len(thresholds) == PAIR:
        options[CONF_T_HIGH], options[CONF_T_LOW] = thresholds
    if "hyst" in variables:
        options[CONF_HYSTERESIS] = variables["hyst"]
    options.update(_times(config.get("triggers") or config.get("trigger") or []))
    conditions = json.dumps(config.get("conditions") or config.get("condition") or [])
    for key, pattern in (
        (CONF_LOCK_HOURS, LOCK_PATTERN),
        (CONF_MAX_DEVIATION, DEVIATION_PATTERN),
        (CONF_SUPPLY_TOLERANCE, TOLERANCE_PATTERN),
    ):
        if match := pattern.search(conditions):
            options[key] = match.group(1)
    actions = config.get("actions") or config.get("action") or []
    for action in actions if isinstance(actions, list) else []:
        timeout = action.get("timeout") if isinstance(action, dict) else None
        if isinstance(timeout, str) and (match := WAIT_PATTERN.match(timeout)):
            hours, minutes, seconds = (int(part) for part in match.groups())
            options[CONF_CONFIRM_MINUTES] = hours * 60 + minutes + seconds / 60
    return options


def _write_counter(config: dict[str, Any]) -> str | None:
    """Return the counter of the writes of a hand-written automation."""
    for action in config.get("actions") or config.get("action") or []:
        if not isinstance(action, dict) or action.get("action") != "counter.increment":
            continue
        target = (action.get("target") or {}).get("entity_id")
        if isinstance(target, str) and "schreibzugriff" in target:
            return target
    return None


def _clean(options: dict[str, Any]) -> dict[str, Any]:
    """Keep only values in range that fit together."""
    result: dict[str, Any] = {}
    for key, value in options.items():
        if key in TIME_KEYS:
            if (parsed := _time(value)) is not None:
                result[key] = parsed
            continue
        if key not in LIMITS or (number := _number(value)) is None:
            continue
        low, high = LIMITS[key]
        if low <= number <= high:
            result[key] = int(number) if number.is_integer() else number
    if stage_errors({**DEFAULT_OPTIONS, **result}):
        for key in (*STAGE_KEYS, CONF_T_HIGH, CONF_T_LOW, CONF_HYSTERESIS):
            result.pop(key, None)
    return result


def async_import_settings(hass: HomeAssistant, start_value: str) -> Imported | None:
    """Return the settings of the first automation that writes the start value."""
    # The entity component of the automations. Its key is the domain in every
    # supported version, the typed key has moved between modules.
    component = hass.data.get(AUTOMATION_DOMAIN)
    if component is None:
        return None
    for automation in component.entities:
        try:
            # Public from HA 2026.11 on, before that only as a private field
            inputs_raw = getattr(automation, "raw_blueprint_inputs", None) or getattr(
                automation, "_blueprint_inputs", None
            )
            blueprint = (inputs_raw or {}).get("use_blueprint")
            config = getattr(automation, "raw_config", None) or {}
            if blueprint is not None:
                inputs = dict(blueprint.get("input") or {})
                if start_value not in json.dumps(inputs):
                    continue
                options = _clean(inputs)
                counter = inputs.get("write_counter")
            else:
                if start_value not in json.dumps(config):
                    continue
                options = _clean(_from_inline(config))
                counter = _write_counter(config)
        except AttributeError, TypeError, ValueError:
            _LOGGER.debug("Cannot read %s", automation.entity_id, exc_info=True)
            continue
        if not options:
            continue
        writes = None
        if isinstance(counter, str) and (state := hass.states.get(counter)):
            number = _number(state.state)
            writes = (
                int(number)
                if number is not None and 0 <= number <= WRITES_MAX
                else None
            )
        return Imported(automation.entity_id, options, writes)
    return None
