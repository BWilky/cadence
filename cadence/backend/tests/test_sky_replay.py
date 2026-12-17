"""Two recorded days at the building, replayed through the tracker with the default settings.

The expected moves are the owner-facing acceptance figures, worked out by hand from the same readings.
"""

import csv
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from cadence.engine.sky import SkyTracker
from cadence.engine.suntimes import Sun
from cadence.models import SkyConfig

CSV = Path(__file__).parent / "data" / "sensor-lux-2026-12-14-and-15.csv"
TZ = timezone(timedelta(hours=-7))
SUN = Sun(49.4078, -123.4509, "UTC")


def changes(column: str, day: date) -> list[tuple[str, str]]:
    with CSV.open(newline="") as f:
        rows = list(csv.DictReader(f))
    tracker = SkyTracker(SkyConfig())
    out: list[tuple[str, str]] = []
    prev: str | None = None
    for row in rows:
        hh, mm = (int(x) for x in row["time"].split(":"))
        when = datetime(day.year, day.month, day.day, hh, mm, tzinfo=TZ)
        r = tracker.update(when, float(row[column]), 0, SUN.elevation_now(when), when.hour < 13)
        if prev is not None and r.state != prev:
            out.append((row["time"], r.state))
        prev = r.state
    return out


def test_the_clear_15th_moves_four_times():
    assert changes("lux_2026_12_15_clear", date(2026, 12, 15)) == [("09:10", "cloudy"), ("13:55", "sunny"), ("16:25", "cloudy"), ("17:20", "dark")]


def test_the_heavy_14th_moves_twice():
    assert changes("lux_2026_12_14_heavy_cloud", date(2026, 12, 14)) == [("11:10", "cloudy"), ("16:55", "dark")]
