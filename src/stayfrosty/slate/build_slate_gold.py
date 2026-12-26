"""Build slate gold tables from one silver sensor file (C-2).

Reads a silver Parquet file written by ingest_clean and writes three gold tables under the
public directory: minute_stats, breach_events and degree_hours_daily. The maths is in
metrics.py. Protection parameters are passed in. They will come from policy/slate_protect.md
once that file and its loader exist.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import polars as pl

from stayfrosty.slate.metrics import (
    SensorProtect,
    degree_hours_by_day,
    filter_series,
    find_breaches,
    minute_stats,
)

NON_SENSOR_COLUMNS = frozenset({"ts_utc", "dt_s", "gap"})

MINUTE_SCHEMA: dict[str, Any] = {
    "sensor": pl.String,
    "ts_minute": pl.Datetime("us", "UTC"),
    "mean": pl.Float64,
    "min": pl.Float64,
    "max": pl.Float64,
    "p95": pl.Float64,
}
BREACH_SCHEMA: dict[str, Any] = {
    "sensor": pl.String,
    "start": pl.Datetime("us", "UTC"),
    "end": pl.Datetime("us", "UTC"),
    "duration_s": pl.Float64,
    "peak": pl.Float64,
    "peak_filtered": pl.Float64,
    "degree_hours": pl.Float64,
}
DAILY_SCHEMA: dict[str, Any] = {
    "date": pl.Date,
    "sensor": pl.String,
    "degree_hours": pl.Float64,
}


class GoldError(ValueError):
    """The silver file or the parameters are not usable."""


@dataclass(frozen=True)
class GoldReport:
    file_id: str
    sensors: tuple[str, ...]
    minute_rows: int
    breach_events: int
    degree_hour_rows: int
    minute_stats_path: Path
    breach_events_path: Path
    degree_hours_path: Path


def _dt(seconds: float) -> datetime:
    return datetime.fromtimestamp(seconds, tz=UTC)


def _readings(
    times_s: list[float],
    gaps: list[bool],
    values: list[Any],
) -> tuple[list[float], list[float], list[bool]]:
    """One sensor's samples, with missing values dropped."""
    times: list[float] = []
    kept: list[float] = []
    flags: list[bool] = []
    for t, v, g in zip(times_s, values, gaps, strict=True):
        if v is not None:
            times.append(t)
            kept.append(float(v))
            flags.append(g)
    return times, kept, flags


def _write(frame: pl.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.write_parquet(path)


def build_gold(
    silver_path: Path,
    public_dir: Path,
    protect: dict[str, SensorProtect],
) -> GoldReport:
    """Write the gold tables for one silver file under public_dir.

    Minute statistics cover every sensor in the file. Breach events and degree-hours cover
    the sensors named in protect.
    """
    silver = pl.read_parquet(silver_path)
    lacking = NON_SENSOR_COLUMNS - set(silver.columns)
    if lacking:
        raise GoldError(f"silver file lacks columns: {sorted(lacking)}")
    unknown = sorted(set(protect) - set(silver.columns))
    if unknown:
        raise GoldError(f"no such sensors in silver: {unknown}")

    ts = [t.timestamp() for t in silver.get_column("ts_utc").to_list()]
    gaps = [bool(g) for g in silver.get_column("gap").to_list()]
    sensors = sorted(set(silver.columns) - NON_SENSOR_COLUMNS)

    minutes: dict[str, list[Any]] = {name: [] for name in MINUTE_SCHEMA}
    for sensor in sensors:
        times, values, _ = _readings(ts, gaps, silver.get_column(sensor).to_list())
        for stat in minute_stats(times, values):
            minutes["sensor"].append(sensor)
            minutes["ts_minute"].append(_dt(stat.minute_s))
            minutes["mean"].append(stat.mean)
            minutes["min"].append(stat.minimum)
            minutes["max"].append(stat.maximum)
            minutes["p95"].append(stat.p95)

    breaches: dict[str, list[Any]] = {name: [] for name in BREACH_SCHEMA}
    daily: dict[str, list[Any]] = {name: [] for name in DAILY_SCHEMA}
    for sensor in sorted(protect):
        params = protect[sensor]
        times, values, flags = _readings(ts, gaps, silver.get_column(sensor).to_list())
        filtered = filter_series(times, values, params.filter_tau_s)
        for event in find_breaches(times, values, filtered, flags, params):
            breaches["sensor"].append(sensor)
            breaches["start"].append(_dt(event.start_s))
            breaches["end"].append(_dt(event.end_s))
            breaches["duration_s"].append(event.duration_s)
            breaches["peak"].append(event.peak_c)
            breaches["peak_filtered"].append(event.peak_filtered_c)
            breaches["degree_hours"].append(event.degree_hours)
        by_day = degree_hours_by_day(times, values, flags, params.reference_c)
        for day, hours in sorted(by_day.items()):
            daily["date"].append(day)
            daily["sensor"].append(sensor)
            daily["degree_hours"].append(hours)

    file_id = silver_path.stem
    gold_dir = public_dir / "gold" / "slate"
    paths = {
        "minute_stats": gold_dir / "minute_stats" / f"{file_id}.parquet",
        "breach_events": gold_dir / "breach_events" / f"{file_id}.parquet",
        "degree_hours_daily": gold_dir / "degree_hours_daily" / f"{file_id}.parquet",
    }
    _write(pl.DataFrame(minutes, schema=MINUTE_SCHEMA), paths["minute_stats"])
    _write(pl.DataFrame(breaches, schema=BREACH_SCHEMA), paths["breach_events"])
    _write(pl.DataFrame(daily, schema=DAILY_SCHEMA), paths["degree_hours_daily"])

    return GoldReport(
        file_id=file_id,
        sensors=tuple(sensors),
        minute_rows=len(minutes["sensor"]),
        breach_events=len(breaches["sensor"]),
        degree_hour_rows=len(daily["sensor"]),
        minute_stats_path=paths["minute_stats"],
        breach_events_path=paths["breach_events"],
        degree_hours_path=paths["degree_hours_daily"],
    )
