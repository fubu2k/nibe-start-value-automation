"""Decision logic, including a comparison with the original blueprint."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml

from homeassistant.core import HomeAssistant
from homeassistant.helpers.template import Template
from homeassistant.util import dt as dt_util

from custom_components.nibe_gm.const import DEFAULT_OPTIONS
from custom_components.nibe_gm.logic import (
    CheckResult,
    Settings,
    Snapshot,
    compute_target,
    evaluate,
    stage_errors,
)

SETTINGS = Settings.from_options({})
NOW = dt_util.utcnow()
GOOD = Snapshot(
    now=NOW,
    mean=0.0,
    current=-300,
    heating_stop=11.0,
    connected=True,
    outdoor=0.0,
    nibe_avg=0.5,
    priority=10.0,
    compressor_status=20.0,
    defrost=0.0,
    supply=30.0,
    supply_calc=31.0,
    last_attempt=None,
    minimum=-1000.0,
    maximum=-30.0,
)


def load_blueprint() -> dict[str, Any]:
    """Load the blueprint of this repository."""

    class Loader(yaml.SafeLoader):
        """Loader that keeps !input as plain text."""

    Loader.add_constructor("!input", lambda loader, node: node.value)
    path = Path("blueprints/automation/nibe_gm/startwert_verdichter.yaml")
    return yaml.load(path.read_text(encoding="utf-8"), Loader)  # noqa: S506


@pytest.mark.parametrize("t_low", [-3.0, 2.0])
def test_same_target_as_blueprint(hass: HomeAssistant, t_low: float) -> None:
    """The Python formula gives the result of the blueprint template."""
    template = Template(load_blueprint()["variables"]["ziel"], hass)
    settings = Settings.from_options({"t_low": t_low})
    compared = 0
    for tenths in range(-120, 121):
        temp = tenths / 10
        # Include the exact edges of the hysteresis (x.25 and x.75) as well.
        for temperature in (temp, temp + 0.05, temp + 0.25, temp + 0.75):
            for current in (-300, -220, -150, -60, -400):
                expected = template.async_render(
                    {
                        "temp": temperature,
                        "aktuell": current,
                        "hyst": 0.75,
                        "schwellen": [5.0, t_low],
                        "stufen": [-300, -220, -150],
                    }
                )
                assert compute_target(temperature, current, settings) == expected
                compared += 1
    assert compared == 4820


def test_same_defaults_as_blueprint() -> None:
    """Defaults must not drift apart from the blueprint."""
    sections = load_blueprint()["blueprint"]["input"]
    for section in ("stages", "timing"):
        for key, item in sections[section]["input"].items():
            assert DEFAULT_OPTIONS[key] == item["default"], key


@pytest.mark.parametrize(
    ("change", "result"),
    [
        ({}, CheckResult.READY),
        ({"connected": False}, CheckResult.OFFLINE),
        ({"mean": None}, CheckResult.MISSING_DATA),
        ({"current": None}, CheckResult.MISSING_DATA),
        ({"heating_stop": None}, CheckResult.MISSING_DATA),
        ({"outdoor": None}, CheckResult.MISSING_DATA),
        ({"nibe_avg": None}, CheckResult.MISSING_DATA),
        ({"priority": None}, CheckResult.MISSING_DATA),
        ({"compressor_status": None}, CheckResult.MISSING_DATA),
        ({"defrost": None}, CheckResult.MISSING_DATA),
        ({"outdoor": -40.0}, CheckResult.IMPLAUSIBLE),
        ({"outdoor": 3276.7}, CheckResult.IMPLAUSIBLE),
        ({"nibe_avg": 6.0}, CheckResult.IMPLAUSIBLE),
        ({"nibe_avg": 5.9}, CheckResult.READY),
        ({"heating_stop": 0.0}, CheckResult.ABOVE_HEATING_STOP),
        ({"current": -150}, CheckResult.NO_CHANGE),
        ({"priority": 20.0}, CheckResult.HOT_WATER),
        ({"priority": 30.0}, CheckResult.READY),
        ({"priority": 40.0}, CheckResult.IMPLAUSIBLE),
        ({"defrost": 1.0}, CheckResult.DEFROST),
        ({"compressor_status": 40.0}, CheckResult.COMPRESSOR_STARTING),
        ({"compressor_status": 60.0}, CheckResult.READY),
        (
            {"compressor_status": 60.0, "supply": 25.9},
            CheckResult.SUPPLY_DEVIATION,
        ),
        ({"compressor_status": 60.0, "supply": 26.0}, CheckResult.READY),
        (
            {"compressor_status": 60.0, "supply": None},
            CheckResult.SUPPLY_DEVIATION,
        ),
        ({"compressor_status": 20.0, "supply": None}, CheckResult.READY),
        ({"last_attempt": NOW - timedelta(hours=11)}, CheckResult.LOCKED),
        (
            {"last_attempt": NOW - timedelta(hours=11, seconds=1)},
            CheckResult.READY,
        ),
        ({"minimum": -200.0}, CheckResult.OUT_OF_RANGE),
        ({"maximum": None}, CheckResult.OUT_OF_RANGE),
    ],
)
def test_safety_checks(change: dict[str, Any], result: CheckResult) -> None:
    """Every single safety check blocks on its own."""
    assert evaluate(replace(GOOD, **change), SETTINGS).result is result


def test_only_one_stage_per_change() -> None:
    """Deep frost still moves by one stage only."""
    assert compute_target(-15, -300, SETTINGS) == -220
    assert compute_target(-15, -220, SETTINGS) == -150
    assert compute_target(15, -150, SETTINGS) == -220


def test_stage_errors() -> None:
    """Settings that cannot work are rejected."""
    assert stage_errors({}) == {}
    assert stage_errors({"stage_mild": -300}) == {"base": "stages_not_ascending"}
    assert stage_errors({"t_high": 2, "t_low": 5}) == {"base": "thresholds_too_close"}
    assert stage_errors({"t_high": 0.5, "t_low": -1}) == {
        "base": "thresholds_too_close"
    }
