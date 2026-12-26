"""Sustained-heating metrics on plain Python sequences (design section 6).

No data-frame library is used here, so the maths is easy to test. Times are seconds from any
fixed epoch and temperatures are degrees C. Every threshold is an argument and none has a
default, because safe values must come from policy and component specifications (OD-7).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime


class MetricsError(ValueError):
    """The inputs to a metric are not usable."""


@dataclass(frozen=True)
class SensorProtect:
    """Protection parameters for one sensor. They come from policy, never from code."""

    threshold_c: float
    reference_c: float
    persistence_s: float
    filter_tau_s: float
    hysteresis_c: float

    def validate(self) -> None:
        if self.filter_tau_s <= 0:
            raise MetricsError("filter_tau_s must be greater than 0")
        if self.persistence_s < 0:
            raise MetricsError("persistence_s must not be negative")
        if self.hysteresis_c < 0:
            raise MetricsError("hysteresis_c must not be negative")


@dataclass(frozen=True)
class Breach:
    """One sustained-breach event (M-2). Times are seconds."""

    start_s: float
    end_s: float
    peak_c: float
    peak_filtered_c: float
    degree_hours: float

    @property
    def duration_s(self) -> float:
        return self.end_s - self.start_s


@dataclass(frozen=True)
class MinuteStat:
    """Summary of one sensor over one UTC minute."""

    minute_s: float
    mean: float
    minimum: float
    maximum: float
    p95: float


def _check_same_length(*series: Sequence[object]) -> None:
    if len({len(s) for s in series}) > 1:
        raise MetricsError("all series must have the same length")


def filter_series(times_s: Sequence[float], values_c: Sequence[float], tau_s: float) -> list[float]:
    """First-order low-pass filter for irregular sampling (M-1).

    The weight of each new sample is 1 - exp(-dt / tau). A long gap therefore resets the
    filter towards the new value.
    """
    if tau_s <= 0:
        raise MetricsError("tau_s must be greater than 0")
    _check_same_length(times_s, values_c)
    out: list[float] = []
    for i, value in enumerate(values_c):
        if i == 0:
            out.append(value)
            continue
        alpha = 1.0 - math.exp(-(times_s[i] - times_s[i - 1]) / tau_s)
        out.append(out[-1] + alpha * (value - out[-1]))
    return out


def _spans(
    filtered_c: Sequence[float],
    gaps: Sequence[bool],
    params: SensorProtect,
) -> list[tuple[int, int]]:
    """Index ranges where the filtered value is in breach, with hysteresis and gap handling."""
    exit_c = params.threshold_c - params.hysteresis_c
    spans: list[tuple[int, int]] = []
    start: int | None = None
    for i, value in enumerate(filtered_c):
        if start is not None and gaps[i]:
            spans.append((start, i - 1))
            start = None
        if start is None:
            if value > params.threshold_c:
                start = i
        elif value < exit_c:
            spans.append((start, i - 1))
            start = None
    if start is not None:
        spans.append((start, len(filtered_c) - 1))
    return spans


def _degree_hours(
    times_s: Sequence[float],
    values_c: Sequence[float],
    gaps: Sequence[bool],
    reference_c: float,
    first: int,
    last: int,
) -> float:
    total = 0.0
    for j in range(first + 1, last + 1):
        if gaps[j]:
            continue
        total += max(0.0, values_c[j] - reference_c) * (times_s[j] - times_s[j - 1])
    return total / 3600.0


def find_breaches(
    times_s: Sequence[float],
    raw_c: Sequence[float],
    filtered_c: Sequence[float],
    gaps: Sequence[bool],
    params: SensorProtect,
) -> list[Breach]:
    """Sustained-breach events (M-2).

    An event starts at the first sample whose filtered value is above the threshold. It lasts
    until the filtered value falls below threshold minus hysteresis, or until a gap in the
    log. It counts only if it lasts at least persistence_s. Degree-hours use the raw
    values above the reference, one interval per sample after the first.
    """
    _check_same_length(times_s, raw_c, filtered_c, gaps)
    params.validate()
    events: list[Breach] = []
    for first, last in _spans(filtered_c, gaps, params):
        if times_s[last] - times_s[first] < params.persistence_s:
            continue
        events.append(
            Breach(
                start_s=times_s[first],
                end_s=times_s[last],
                peak_c=max(raw_c[first : last + 1]),
                peak_filtered_c=max(filtered_c[first : last + 1]),
                degree_hours=_degree_hours(times_s, raw_c, gaps, params.reference_c, first, last),
            )
        )
    return events


def degree_hours_by_day(
    times_s: Sequence[float],
    values_c: Sequence[float],
    gaps: Sequence[bool],
    reference_c: float,
) -> dict[date, float]:
    """Degree-hours above the reference temperature per UTC day (M-5).

    Each sample after the first adds its excess times the time since the previous sample.
    Intervals that end on a gap are skipped.
    """
    _check_same_length(times_s, values_c, gaps)
    totals: dict[date, float] = {}
    for j in range(1, len(times_s)):
        if gaps[j]:
            continue
        day = datetime.fromtimestamp(times_s[j], tz=UTC).date()
        excess = max(0.0, values_c[j] - reference_c) * (times_s[j] - times_s[j - 1])
        totals[day] = totals.get(day, 0.0) + excess / 3600.0
    return totals


def _quantile(sorted_values: Sequence[float], q: float) -> float:
    position = q * (len(sorted_values) - 1)
    low = math.floor(position)
    high = math.ceil(position)
    return sorted_values[low] + (sorted_values[high] - sorted_values[low]) * (position - low)


def minute_stats(times_s: Sequence[float], values_c: Sequence[float]) -> list[MinuteStat]:
    """Mean, minimum, maximum and 95th percentile per UTC minute, in time order."""
    _check_same_length(times_s, values_c)
    groups: dict[int, list[float]] = {}
    for t, v in zip(times_s, values_c, strict=True):
        groups.setdefault(math.floor(t / 60.0), []).append(v)
    stats: list[MinuteStat] = []
    for minute in sorted(groups):
        values = sorted(groups[minute])
        stats.append(
            MinuteStat(
                minute_s=minute * 60.0,
                mean=math.fsum(values) / len(values),
                minimum=values[0],
                maximum=values[-1],
                p95=_quantile(values, 0.95),
            )
        )
    return stats
