"""Unit tests for the sustained-heating metrics. All values are synthetic."""

from __future__ import annotations

import math
from datetime import UTC, date, datetime

import pytest

from stayfrosty.slate.metrics import (
    MetricsError,
    SensorProtect,
    degree_hours_by_day,
    filter_series,
    find_breaches,
    minute_stats,
)

# Synthetic test values. They are not guidance for any real component.
PARAMS = SensorProtect(
    threshold_c=60.0,
    reference_c=45.0,
    persistence_s=60.0,
    filter_tau_s=10.0,
    hysteresis_c=2.0,
)
NOON = datetime(2026, 1, 15, 12, 0, 0, tzinfo=UTC).timestamp()


def spike_and_ramp(rows: int = 900, interval_s: float = 2.0) -> tuple[list[float], list[float]]:
    """The same shape as the ingest fixture: a 3 row spike and a 300 row ramp."""
    times = [NOON + i * interval_s for i in range(rows)]
    values = []
    for i in range(rows):
        value = 45.0
        if 100 <= i < 103:
            value += 25.0
        if 300 <= i < 600:
            value += 30.0 * (i - 300) / 300
        values.append(value)
    return times, values


def no_gaps(n: int) -> list[bool]:
    return [False] * n


def test_filter_leaves_a_constant_input_unchanged():
    times = [float(i) for i in range(20)]
    assert filter_series(times, [50.0] * 20, 10.0) == pytest.approx([50.0] * 20)


def test_filter_step_response_after_one_time_constant():
    times = [float(i) for i in range(11)]
    out = filter_series(times, [0.0] + [1.0] * 10, 10.0)
    assert out[-1] == pytest.approx(1.0 - math.exp(-1.0))


def test_filter_rejects_a_bad_time_constant_and_mismatched_lengths():
    with pytest.raises(MetricsError):
        filter_series([0.0, 1.0], [1.0, 2.0], 0.0)
    with pytest.raises(MetricsError):
        filter_series([0.0, 1.0], [1.0], 10.0)


def test_a_short_spike_is_not_a_breach():
    times, values = spike_and_ramp()
    spike_only = values[:200]
    filtered = filter_series(times[:200], spike_only, PARAMS.filter_tau_s)
    assert max(spike_only) > PARAMS.threshold_c
    assert max(filtered) < PARAMS.threshold_c
    assert find_breaches(times[:200], spike_only, filtered, no_gaps(200), PARAMS) == []


def test_a_long_ramp_is_one_breach():
    times, values = spike_and_ramp()
    filtered = filter_series(times, values, PARAMS.filter_tau_s)
    events = find_breaches(times, values, filtered, no_gaps(len(times)), PARAMS)
    assert len(events) == 1
    event = events[0]
    assert event.start_s > NOON + 300 * 2.0 + 150 * 2.0
    assert 280.0 <= event.duration_s <= 320.0
    assert event.peak_c > 74.0
    assert event.peak_filtered_c <= event.peak_c
    assert event.degree_hours > 0.0


def test_persistence_rejects_a_breach_that_is_too_short():
    times, values = spike_and_ramp()
    filtered = filter_series(times, values, PARAMS.filter_tau_s)
    strict = SensorProtect(60.0, 45.0, 1000.0, 10.0, 2.0)
    assert find_breaches(times, values, filtered, no_gaps(len(times)), strict) == []


def test_hysteresis_stops_chatter_around_the_threshold():
    times = [float(i) for i in range(20)]
    values = [61.0, 59.0] * 10
    loose = SensorProtect(60.0, 45.0, 0.0, 10.0, 0.0)
    tight = SensorProtect(60.0, 45.0, 0.0, 10.0, 2.0)
    assert len(find_breaches(times, values, values, no_gaps(20), loose)) == 10
    events = find_breaches(times, values, values, no_gaps(20), tight)
    assert len(events) == 1
    assert events[0].duration_s == 19.0


def test_a_gap_ends_the_event_before_it():
    times = [float(i) for i in range(40)]
    values = [70.0] * 40
    gaps = [False] * 40
    gaps[20] = True
    events = find_breaches(times, values, values, gaps, SensorProtect(60.0, 45.0, 5.0, 10.0, 2.0))
    assert [(e.start_s, e.end_s) for e in events] == [(0.0, 19.0), (20.0, 39.0)]


def test_degree_hours_match_a_hand_calculation():
    times = [NOON + i for i in range(3601)]
    totals = degree_hours_by_day(times, [50.0] * 3601, no_gaps(3601), 45.0)
    assert totals == {date(2026, 1, 15): pytest.approx(5.0)}


def test_degree_hours_ignore_temperatures_below_the_reference_and_gaps():
    times = [NOON + i for i in range(3601)]
    cold = degree_hours_by_day(times, [40.0] * 3601, no_gaps(3601), 45.0)
    assert cold == {date(2026, 1, 15): 0.0}
    gaps = [False] * 3601
    gaps[1800] = True
    totals = degree_hours_by_day(times, [50.0] * 3601, gaps, 45.0)
    assert totals[date(2026, 1, 15)] == pytest.approx(5.0 - 5.0 / 3600.0)


def test_degree_hours_split_at_midnight_utc():
    midnight = datetime(2026, 1, 16, 0, 0, 0, tzinfo=UTC).timestamp()
    times = [midnight - 1800.0 + i for i in range(3601)]
    totals = degree_hours_by_day(times, [50.0] * 3601, no_gaps(3601), 45.0)
    assert totals[date(2026, 1, 15)] == pytest.approx(2.5, rel=1e-3)
    assert totals[date(2026, 1, 16)] == pytest.approx(2.5, rel=1e-3)


def test_minute_stats_group_by_utc_minute():
    start = datetime(2026, 1, 15, 12, 0, 0, tzinfo=UTC).timestamp()
    times = [start + i for i in range(120)]
    values = [float(i) for i in range(120)]
    stats = minute_stats(times, values)
    assert [s.minute_s for s in stats] == [start, start + 60.0]
    assert stats[0].mean == pytest.approx(29.5)
    assert (stats[0].minimum, stats[0].maximum) == (0.0, 59.0)
    assert stats[0].p95 == pytest.approx(56.05)
    assert stats[1].mean == pytest.approx(89.5)


def test_invalid_parameters_are_rejected():
    times, values = [0.0, 1.0], [1.0, 2.0]
    bad = SensorProtect(60.0, 45.0, 0.0, 0.0, 0.0)
    with pytest.raises(MetricsError):
        find_breaches(times, values, values, [False, False], bad)
