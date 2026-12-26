from __future__ import annotations

from pathlib import Path

import pytest

CONFIG_TEMPLATE = """\
version: 1
timezone: {timezone}
datetime_format: "%d.%m.%Y %H:%M:%S%.3f"
date_column: Date
time_column: Time
gap_factor: 3.0
sensors:
  - {{label: "CPU Package Power [W]", name: cpu_package_power_w, unit: W}}
  - {{label: "Core Max [\u00b0C]", name: cpu_core_max_temp_c, unit: C}}
  - {{label: "GPU Temperature [\u00b0C]", name: gpu_temp_c, unit: C}}
"""


@pytest.fixture
def write_config(tmp_path: Path):
    def _write(timezone: str = "UTC") -> Path:
        path = tmp_path / "sensors.yaml"
        path.write_text(CONFIG_TEMPLATE.format(timezone=timezone), encoding="utf-8")
        return path

    return _write


@pytest.fixture
def dirs(tmp_path: Path) -> tuple[Path, Path]:
    return tmp_path / "private", tmp_path / "public"
