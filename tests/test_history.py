"""Mean values, runtimes and start counters."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json

import pytest

from custom_components.nibe_gm.history import (
    CompressorTracker,
    StartKind,
    StepHistory,
    compressor_day,
    frequency_mean_max,
)

T0 = datetime(2026, 12, 16, tzinfo=UTC)


def at(minutes: float) -> datetime:
    """Return a point in time."""
    return T0 + timedelta(minutes=minutes)


def test_mean_is_time_weighted() -> None:
    """Long readings count more than short ones."""
    history = StepHistory(timedelta(hours=6))
    history.add(at(0), 0.0)
    history.add(at(300), 6.0)
    assert history.mean(at(0), at(360), timedelta(hours=3)) == pytest.approx(1.0)


def test_mean_needs_enough_readings() -> None:
    """An outage is not bridged with old values."""
    history = StepHistory(timedelta(hours=6))
    history.add(at(0), 5.0)
    history.add(at(170), None)
    assert history.mean(at(0), at(360), timedelta(hours=3)) is None
    history.add(at(349), 5.0)
    assert history.mean(at(0), at(360), timedelta(hours=3)) == 5.0


def test_value_at_window_start_is_kept() -> None:
    """Pruning keeps the value that is valid at the start of the window."""
    history = StepHistory(timedelta(hours=6))
    history.add(at(0), 2.0)
    history.add(at(600), 8.0)
    history.add(at(1000), 8.5)
    assert history.mean(at(640), at(1000), timedelta(hours=3)) == 8.0


def test_compressor_day() -> None:
    """Runtimes are split by frequency and operating mode."""
    frequency = StepHistory(timedelta(hours=26))
    priority = StepHistory(timedelta(hours=26))
    for minute, value in ((-30, 30), (30, 60), (60, 80), (100, 0), (120, None)):
        frequency.add(at(minute), value)
    priority.add(at(-60), 30)
    priority.add(at(80), 20)
    day = compressor_day(frequency, priority, at(0), at(200))
    assert day.runtime == 100 * 60
    assert day.low == 30 * 60
    assert day.peak == 70 * 60
    assert day.very_high_heating == 20 * 60
    assert day.very_high_hot_water == 20 * 60
    mean, maximum = frequency_mean_max(frequency, at(0), at(200))
    assert mean == pytest.approx((30 * 30 + 30 * 60 + 40 * 80) / 100)
    assert maximum == 80


def test_start_kinds() -> None:
    """Starts are classified like in the former automation."""
    tracker = CompressorTracker()
    tracker.update_count(at(0), 100, classify=True)
    tracker.update_status(at(0), 20)
    tracker.update_defrost(at(0), 0)

    tracker.update_count(at(10), 101, classify=True)
    assert tracker.starts[-1][2] is StartKind.COLD
    tracker.update_status(at(10), 60)
    tracker.update_count(at(18), 102, classify=True)
    assert tracker.starts[-1][2] is StartKind.MODE_SWITCH
    tracker.update_defrost(at(30), 1)
    tracker.update_defrost(at(35), 0)
    tracker.update_count(at(46), 103, classify=True)
    assert tracker.starts[-1][2] is StartKind.AFTER_DEFROST
    tracker.update_status(at(47), 20)
    tracker.update_count(at(48), 104, classify=True)
    assert tracker.starts[-1][2] is StartKind.COLD

    assert tracker.count_starts(at(0)) == 4
    assert tracker.count_defrosts(at(0)) == 1
    assert tracker.starts_per_day(at(60)) is None
    assert tracker.starts_per_day(at(2 * 1440)) == 2


def test_counter_jumps() -> None:
    """A replaced counter creates no starts, an outage loses none."""
    tracker = CompressorTracker()
    tracker.update_count(at(0), 21945, classify=True)
    tracker.update_count(at(1), 5, classify=True)
    tracker.update_count(at(2), 21945, classify=True)
    assert tracker.count_starts(at(0)) == 0
    tracker.update_count(at(3), 21953, classify=True)
    assert tracker.count_starts(at(0)) == 8
    assert tracker.count_starts(at(0), StartKind.COLD) == 0


def test_tracker_survives_storage() -> None:
    """The counters are stored without loss."""
    tracker = CompressorTracker()
    tracker.update_count(at(0), 1, classify=True)
    tracker.update_count(at(1), 2, classify=True)
    tracker.update_count(at(2), 3, classify=False)
    tracker.update_defrost(at(3), 0)
    tracker.update_defrost(at(4), 1)
    tracker.update_defrost(at(5), 0)
    data = json.loads(json.dumps(tracker.as_dict()))
    assert CompressorTracker.from_dict(data) == tracker
