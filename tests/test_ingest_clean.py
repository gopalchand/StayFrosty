from __future__ import annotations

from datetime import datetime
from pathlib import Path

import polars as pl
import pytest

from fixtures.make_hwinfo_csv import CPU_TEMP, GPU_TEMP, UNMAPPED, build_csv
from stayfrosty.slate.ingest_clean import (
    ConfigError,
    IngestError,
    ingest,
    load_config,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXED_TS = datetime(2026, 1, 1, 0, 0, 0)


def run(tmp_path, write_config, dirs, text, timezone="UTC"):
    csv_path = tmp_path / "log.csv"
    csv_path.write_text(text, encoding="utf-8")
    config = load_config(write_config(timezone))
    private_dir, public_dir = dirs
    report = ingest(csv_path, config, private_dir, public_dir, ingest_ts=FIXED_TS)
    return report, pl.read_parquet(report.silver_path), pl.read_parquet(report.bronze_path)


def test_footer_rows_are_not_data(tmp_path, write_config, dirs):
    report, silver, _ = run(tmp_path, write_config, dirs, build_csv(rows=900))
    assert report.rows_in == 902
    assert report.rows_unparsable == 2
    assert silver.height == 900


def test_unmapped_columns_never_reach_silver(tmp_path, write_config, dirs):
    report, silver, _ = run(tmp_path, write_config, dirs, build_csv())
    assert UNMAPPED in report.unmapped_labels
    assert UNMAPPED not in silver.columns
    assert silver.columns == [
        "ts_utc",
        "cpu_package_power_w",
        "cpu_core_max_temp_c",
        "gpu_temp_c",
        "dt_s",
        "gap",
    ]


def test_bronze_is_raw_text_in_the_private_directory(tmp_path, write_config, dirs):
    report, _, bronze = run(tmp_path, write_config, dirs, build_csv())
    private_dir, public_dir = dirs
    assert private_dir in report.bronze_path.parents
    assert public_dir in report.silver_path.parents
    assert UNMAPPED in bronze.columns
    assert bronze.schema[CPU_TEMP] == pl.String
    assert bronze.height == report.rows_in


def test_timestamps_are_utc_and_values_are_typed(tmp_path, write_config, dirs):
    _, silver, _ = run(tmp_path, write_config, dirs, build_csv())
    assert silver.schema["ts_utc"] == pl.Datetime("us", "UTC")
    assert silver.schema["cpu_core_max_temp_c"] == pl.Float64


def test_local_time_is_converted_to_utc(tmp_path, write_config, dirs):
    text = build_csv(start=datetime(2026, 7, 1, 12, 0, 0), rows=10)
    _, silver, _ = run(tmp_path, write_config, dirs, text, timezone="Europe/London")
    assert silver["ts_utc"][0].hour == 11


def test_gap_is_flagged_once(tmp_path, write_config, dirs):
    report, silver, _ = run(tmp_path, write_config, dirs, build_csv(gap_after_row=700))
    assert report.gaps == 1
    assert silver.filter(pl.col("gap")).height == 1


def test_duplicate_timestamps_are_removed(tmp_path, write_config, dirs):
    report, silver, _ = run(tmp_path, write_config, dirs, build_csv(duplicate_row=50))
    assert report.rows_duplicate == 1
    assert silver.height == 900


def test_spike_and_ramp_survive_ingest(tmp_path, write_config, dirs):
    _, silver, _ = run(tmp_path, write_config, dirs, build_csv())
    temps = silver["cpu_core_max_temp_c"]
    assert temps[100] - temps[90] > 20
    assert temps[599] - temps[290] > 25


def test_renamed_sensor_is_reported(tmp_path, write_config, dirs):
    text = build_csv(rename={GPU_TEMP: "GPU Temp [\u00b0C]"})
    report, silver, _ = run(tmp_path, write_config, dirs, text)
    assert report.missing_labels == (GPU_TEMP,)
    assert "gpu_temp_c" not in silver.columns
    assert "GPU Temp [\u00b0C]" in report.unmapped_labels


def test_rerun_gives_identical_silver(tmp_path, write_config):
    text = build_csv()
    csv_path = tmp_path / "log.csv"
    csv_path.write_text(text, encoding="utf-8")
    config = load_config(write_config())
    first = ingest(csv_path, config, tmp_path / "p1", tmp_path / "q1", ingest_ts=FIXED_TS)
    second = ingest(csv_path, config, tmp_path / "p2", tmp_path / "q2", ingest_ts=FIXED_TS)
    assert first.file_id == second.file_id
    assert pl.read_parquet(first.silver_path).equals(pl.read_parquet(second.silver_path))


def test_nested_directories_are_rejected(tmp_path, write_config):
    csv_path = tmp_path / "log.csv"
    csv_path.write_text(build_csv(rows=5), encoding="utf-8")
    config = load_config(write_config())
    with pytest.raises(IngestError):
        ingest(csv_path, config, tmp_path / "data", tmp_path / "data" / "public")


def test_shipped_config_loads():
    config = load_config(REPO_ROOT / "config" / "sensors.yaml")
    assert config.sensors


def test_duplicate_names_are_rejected(tmp_path):
    path = tmp_path / "bad.yaml"
    path.write_text(
        "version: 1\ntimezone: UTC\ndatetime_format: x\ndate_column: Date\n"
        "time_column: Time\ngap_factor: 3.0\nsensors:\n"
        "  - {label: a, name: n, unit: C}\n  - {label: b, name: n, unit: C}\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError):
        load_config(path)
