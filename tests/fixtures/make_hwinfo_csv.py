"""Generate synthetic HWiNFO64-style CSV logs for tests.

The output mimics the layout of a real log: a Date and Time column, one column per
sensor, and two label rows at the end that are not data. Every value is made up.
"""

from __future__ import annotations

import csv
import io
import random
from datetime import datetime, timedelta

POWER = "CPU Package Power [W]"
CPU_TEMP = "Core Max [\u00b0C]"
GPU_TEMP = "GPU Temperature [\u00b0C]"
UNMAPPED = "Synthetic Board ID [-]"

SPIKE_START = 100
SPIKE_ROWS = 3
RAMP_START = 300
RAMP_ROWS = 300


def build_csv(
    *,
    start: datetime = datetime(2026, 1, 15, 12, 0, 0),
    rows: int = 900,
    interval_s: float = 2.0,
    seed: int = 1,
    gap_after_row: int | None = None,
    gap_rows: int = 20,
    duplicate_row: int | None = None,
    rename: dict[str, str] | None = None,
    footer: bool = True,
) -> str:
    """Return the text of a synthetic log.

    The CPU temperature has a short spike (rows 100 to 102) and a long ramp
    (rows 300 to 599). gap_after_row skips gap_rows intervals after that row.
    duplicate_row repeats one data row. rename changes column headers.
    """
    rng = random.Random(seed)
    names = rename or {}
    header = ["Date", "Time", POWER, CPU_TEMP, GPU_TEMP, UNMAPPED]
    header = [names.get(h, h) for h in header]

    data: list[list[str]] = []
    for i in range(rows):
        skipped = gap_rows if gap_after_row is not None and i > gap_after_row else 0
        when = start + timedelta(seconds=(i + skipped) * interval_s)
        cpu = 45.0 + rng.uniform(-0.3, 0.3)
        if SPIKE_START <= i < SPIKE_START + SPIKE_ROWS:
            cpu += 25.0
        if RAMP_START <= i < RAMP_START + RAMP_ROWS:
            cpu += 30.0 * (i - RAMP_START) / RAMP_ROWS
        power = 30.0 + (cpu - 45.0) * 2.0 + rng.uniform(-0.5, 0.5)
        gpu = 40.0 + rng.uniform(-0.3, 0.3)
        data.append(
            [
                when.strftime("%d.%m.%Y"),
                when.strftime("%H:%M:%S.") + f"{when.microsecond // 1000:03d}",
                f"{power:.1f}",
                f"{cpu:.1f}",
                f"{gpu:.1f}",
                "SYNTH-0001",
            ]
        )
    if duplicate_row is not None:
        data.insert(duplicate_row + 1, list(data[duplicate_row]))

    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(data)
    if footer:
        writer.writerow(["Sensor", "", *["Synthetic sensor"] * (len(header) - 2)])
        writer.writerow(["Value", "", *["Synthetic value"] * (len(header) - 2)])
    return out.getvalue()
