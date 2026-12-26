"""Ingest a HWiNFO64 CSV log into bronze (private) and silver (public) Parquet.

This is the only crossing for sensor data between the private and public zones (Z-2).

- bronze: the log exactly as received, every column as text, plus file_id, row_n and
  ingest_ts. Written under the private directory.
- silver: UTC timestamps and typed values for allowlisted sensors only, with a gap flag.
  Written under the public directory. Every unmapped column is dropped.
"""

from __future__ import annotations

import argparse
import hashlib
import io
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import polars as pl
import yaml


class ConfigError(ValueError):
    """The sensor configuration is missing or invalid."""


class IngestError(ValueError):
    """The input log or the output locations are not usable."""


@dataclass(frozen=True)
class Sensor:
    label: str
    name: str
    unit: str


@dataclass(frozen=True)
class SensorConfig:
    timezone: str
    datetime_format: str
    date_column: str
    time_column: str
    gap_factor: float
    sensors: tuple[Sensor, ...]


@dataclass(frozen=True)
class IngestReport:
    file_id: str
    rows_in: int
    rows_unparsable: int
    rows_duplicate: int
    rows_out: int
    gaps: int
    mapped: tuple[str, ...]
    missing_labels: tuple[str, ...]
    unmapped_labels: tuple[str, ...]
    bronze_path: Path
    silver_path: Path


def load_config(path: Path) -> SensorConfig:
    """Read and validate the sensor allowlist."""
    try:
        data: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"cannot read {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError("config must be a mapping")
    try:
        sensors = tuple(
            Sensor(str(s["label"]), str(s["name"]), str(s["unit"])) for s in data["sensors"]
        )
        config = SensorConfig(
            timezone=str(data["timezone"]),
            datetime_format=str(data["datetime_format"]),
            date_column=str(data["date_column"]),
            time_column=str(data["time_column"]),
            gap_factor=float(data["gap_factor"]),
            sensors=sensors,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ConfigError(f"invalid config: {exc!r}") from exc
    labels = [s.label for s in sensors]
    names = [s.name for s in sensors]
    if len(set(labels)) != len(labels):
        raise ConfigError("duplicate sensor label in config")
    if len(set(names)) != len(names):
        raise ConfigError("duplicate canonical sensor name in config")
    if not sensors:
        raise ConfigError("config lists no sensors")
    if config.gap_factor <= 1:
        raise ConfigError("gap_factor must be greater than 1")
    return config


def _decode(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252")


def _file_id(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def _ensure_separate(private_dir: Path, public_dir: Path) -> None:
    a = private_dir.resolve()
    b = public_dir.resolve()
    if a == b or a in b.parents or b in a.parents:
        raise IngestError("private and public directories must be separate and not nested")


def _read_raw(text: str, config: SensorConfig) -> pl.DataFrame:
    raw = pl.read_csv(
        io.BytesIO(text.encode("utf-8")),
        infer_schema_length=0,
        truncate_ragged_lines=True,
    )
    for column in (config.date_column, config.time_column):
        if column not in raw.columns:
            raise IngestError(f"column {column!r} not found in the log")
    return raw


def build_bronze(raw: pl.DataFrame, file_id: str, ingest_ts: datetime) -> pl.DataFrame:
    """The log as received, with provenance columns first."""
    meta = raw.with_row_index("row_n").with_columns(
        pl.lit(file_id).alias("file_id"),
        pl.lit(ingest_ts.isoformat()).alias("ingest_ts"),
    )
    return meta.select(["file_id", "row_n", "ingest_ts", *raw.columns])


def build_silver(raw: pl.DataFrame, config: SensorConfig) -> tuple[pl.DataFrame, int, int, int]:
    """Typed, allowlisted readings. Returns (silver, unparsable, duplicates, gaps)."""
    present = [s for s in config.sensors if s.label in raw.columns]
    timestamp = (
        pl.concat_str([pl.col(config.date_column), pl.col(config.time_column)], separator=" ")
        .str.strip_chars()
        .str.strptime(pl.Datetime("us"), config.datetime_format, strict=False)
        .dt.replace_time_zone(config.timezone, ambiguous="earliest", non_existent="null")
        .dt.convert_time_zone("UTC")
        .alias("ts_utc")
    )
    values = [
        pl.col(s.label).str.strip_chars().cast(pl.Float64, strict=False).alias(s.name)
        for s in present
    ]
    parsed = raw.select([timestamp, *values])
    good = parsed.filter(pl.col("ts_utc").is_not_null())
    unparsable = parsed.height - good.height

    ordered = good.sort("ts_utc", maintain_order=True)
    deduped = ordered.unique(subset=["ts_utc"], keep="first", maintain_order=True)
    duplicates = ordered.height - deduped.height

    dt_s = pl.col("ts_utc").diff().dt.total_microseconds().cast(pl.Float64) / 1_000_000
    silver = deduped.with_columns(dt_s.alias("dt_s"))
    median = silver.get_column("dt_s").median()
    if isinstance(median, int | float):
        gap = (pl.col("dt_s") > config.gap_factor * float(median)).fill_null(False)
    else:
        gap = pl.lit(False)
    silver = silver.with_columns(gap.alias("gap"))
    gaps = silver.filter(pl.col("gap")).height
    return silver, unparsable, duplicates, gaps


def ingest(
    csv_path: Path,
    config: SensorConfig,
    private_dir: Path,
    public_dir: Path,
    *,
    ingest_ts: datetime | None = None,
) -> IngestReport:
    """Write bronze under private_dir and silver under public_dir."""
    _ensure_separate(private_dir, public_dir)
    data = csv_path.read_bytes()
    file_id = _file_id(data)
    raw = _read_raw(_decode(data), config)

    bronze = build_bronze(raw, file_id, ingest_ts or datetime.now(UTC))
    silver, unparsable, duplicates, gaps = build_silver(raw, config)

    bronze_path = private_dir / "bronze" / "hwinfo_raw" / f"{file_id}.parquet"
    silver_path = public_dir / "silver" / "sensors" / f"{file_id}.parquet"
    for path, frame in ((bronze_path, bronze), (silver_path, silver)):
        path.parent.mkdir(parents=True, exist_ok=True)
        frame.write_parquet(path)

    known = {config.date_column, config.time_column, *(s.label for s in config.sensors)}
    return IngestReport(
        file_id=file_id,
        rows_in=raw.height,
        rows_unparsable=unparsable,
        rows_duplicate=duplicates,
        rows_out=silver.height,
        gaps=gaps,
        mapped=tuple(s.name for s in config.sensors if s.label in raw.columns),
        missing_labels=tuple(s.label for s in config.sensors if s.label not in raw.columns),
        unmapped_labels=tuple(c for c in raw.columns if c not in known),
        bronze_path=bronze_path,
        silver_path=silver_path,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ingest a HWiNFO64 CSV log.")
    parser.add_argument("--csv", type=Path, required=True)
    parser.add_argument("--config", type=Path, default=Path("config/sensors.yaml"))
    parser.add_argument("--private-dir", type=Path, required=True)
    parser.add_argument("--public-dir", type=Path, required=True)
    parser.add_argument(
        "--show-labels",
        action="store_true",
        help="print unmapped and missing column labels (they may identify the machine)",
    )
    args = parser.parse_args(argv)

    report = ingest(args.csv, load_config(args.config), args.private_dir, args.public_dir)
    print(
        f"file {report.file_id}: {report.rows_in} rows in, {report.rows_out} rows out, "
        f"{report.rows_unparsable} unparsable, {report.rows_duplicate} duplicates, "
        f"{report.gaps} gaps"
    )
    print(
        f"{len(report.mapped)} sensors mapped, {len(report.missing_labels)} configured "
        f"labels missing from the log, {len(report.unmapped_labels)} columns dropped"
    )
    if args.show_labels:
        print("missing:", list(report.missing_labels))
        print("dropped:", list(report.unmapped_labels))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
