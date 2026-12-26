from __future__ import annotations

from datetime import UTC, datetime

import polars as pl
import pytest

from fixtures.make_hwinfo_csv import build_csv
from stayfrosty.slate.build_slate_gold import GoldError, build_gold
from stayfrosty.slate.ingest_clean import ingest, load_config
from stayfrosty.slate.metrics import SensorProtect

# Synthetic test values. They are not guidance for any real component.
PARAMS = SensorProtect(
    threshold_c=60.0,
    reference_c=45.0,
    persistence_s=60.0,
    filter_tau_s=10.0,
    hysteresis_c=2.0,
)
SENSOR = "cpu_core_max_temp_c"
FIXED_TS = datetime(2026, 1, 1, 0, 0, 0)
LOG_START = datetime(2026, 1, 15, 12, 0, 0, tzinfo=UTC)


def make_silver(tmp_path, write_config, dirs):
    csv_path = tmp_path / "log.csv"
    csv_path.write_text(build_csv(), encoding="utf-8")
    config = load_config(write_config())
    private_dir, public_dir = dirs
    report = ingest(csv_path, config, private_dir, public_dir, ingest_ts=FIXED_TS)
    return report.silver_path, public_dir


def test_gold_tables_are_written_under_the_public_directory(tmp_path, write_config, dirs):
    silver_path, public_dir = make_silver(tmp_path, write_config, dirs)
    report = build_gold(silver_path, public_dir, {SENSOR: PARAMS})
    for path in (report.minute_stats_path, report.breach_events_path, report.degree_hours_path):
        assert path.exists()
        assert public_dir in path.parents
    assert report.file_id == silver_path.stem
    assert report.sensors == ("cpu_core_max_temp_c", "cpu_package_power_w", "gpu_temp_c")


def test_the_spike_gives_no_event_and_the_ramp_gives_one(tmp_path, write_config, dirs):
    silver_path, public_dir = make_silver(tmp_path, write_config, dirs)
    report = build_gold(silver_path, public_dir, {SENSOR: PARAMS})
    events = pl.read_parquet(report.breach_events_path)
    assert report.breach_events == 1
    assert events.height == 1
    assert events["sensor"][0] == SENSOR
    assert 280.0 <= events["duration_s"][0] <= 320.0
    assert events["start"][0] > LOG_START.replace(minute=15)
    assert events["peak"][0] > 74.0


def test_degree_hours_are_summed_per_day(tmp_path, write_config, dirs):
    silver_path, public_dir = make_silver(tmp_path, write_config, dirs)
    report = build_gold(silver_path, public_dir, {SENSOR: PARAMS})
    daily = pl.read_parquet(report.degree_hours_path)
    assert daily.columns == ["date", "sensor", "degree_hours"]
    assert daily.height == 1
    assert daily["degree_hours"][0] > 0.0


def test_minute_stats_cover_every_sensor(tmp_path, write_config, dirs):
    silver_path, public_dir = make_silver(tmp_path, write_config, dirs)
    report = build_gold(silver_path, public_dir, {})
    stats = pl.read_parquet(report.minute_stats_path)
    assert stats.columns == ["sensor", "ts_minute", "mean", "min", "max", "p95"]
    assert stats.height == 3 * 30
    assert report.breach_events == 0


def test_an_unknown_sensor_is_rejected(tmp_path, write_config, dirs):
    silver_path, public_dir = make_silver(tmp_path, write_config, dirs)
    with pytest.raises(GoldError):
        build_gold(silver_path, public_dir, {"no_such_sensor": PARAMS})


def test_rerun_gives_identical_gold(tmp_path, write_config, dirs):
    silver_path, public_dir = make_silver(tmp_path, write_config, dirs)
    first = build_gold(silver_path, tmp_path / "gold1", {SENSOR: PARAMS})
    second = build_gold(silver_path, tmp_path / "gold2", {SENSOR: PARAMS})
    for a, b in (
        (first.minute_stats_path, second.minute_stats_path),
        (first.breach_events_path, second.breach_events_path),
        (first.degree_hours_path, second.degree_hours_path),
    ):
        assert pl.read_parquet(a).equals(pl.read_parquet(b))
