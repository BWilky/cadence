"""Two recorded days at the building, replayed through the tracker with the default settings.

The expected moves are the owner-facing acceptance figures, worked out by hand from the same readings.
"""

import csv
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from cadence.engine.engine import KIND_TEMPLATE
from cadence.engine.sky import SkyTracker
from cadence.engine.suntimes import Sun
from cadence.models import SkyConfig
from tests.test_engine import _configure, _freeze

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


# ---- the same two days through the whole engine --------------------------------------------------------------------

LOOKS = {"scene.day_sunny": "sunny", "scene.day_cloudy": "cloudy", "scene.evening": "dark"}


def _daytime_to_evening(engine) -> None:
    """One chapter, Daytime from 08:30 with a look for each light level, then the Evening at 18:30. No Lutron Scene Fade."""
    raw = engine.store.get(KIND_TEMPLATE, "standard_day")
    day = next(c for c in raw["chapters"] if c["id"] == "daytime_am")
    evening = next(c for c in raw["chapters"] if c["id"] == "evening")
    day["variants"] = [
        {"key": "dark", "label": "Dark", "when": {"sky": ["dark"]}, "scene_ids": ["evening_dark"]},
        {"key": "cloudy", "label": "Cloudy", "when": {"sky": ["cloudy"]}, "scene_ids": ["day_cloudy"]},
        {"key": "sunny", "label": "Sunny", "when": {"sky": ["sunny"]}, "scene_ids": ["day_sunny"]},
    ]
    raw["chapters"] = [day, evening]
    engine.store.put(KIND_TEMPLATE, "standard_day", raw)


async def replay(engine, fake_ha, column: str, day: date) -> list[tuple[str, str]]:
    """Tick the engine once per row from 08:30 on, with the row's lux and the sun's elevation, and list each look sent."""
    _configure(engine, fake_ha)
    _daytime_to_evening(engine)
    with CSV.open(newline="") as f:
        rows = [r for r in csv.DictReader(f) if r["time"] >= "08:30"]
    out: list[tuple[str, str]] = []
    for row in rows:
        hh, mm = (int(x) for x in row["time"].split(":"))
        when = datetime(day.year, day.month, day.day, hh, mm, tzinfo=TZ)
        fake_ha.set("sensor.lux", row[column])
        fake_ha.set("sun.sun", "above_horizon", elevation=SUN.elevation_now(when))
        _freeze(engine, when)
        n = len(fake_ha.calls)
        await engine.tick()
        for domain, service, target, _ in fake_ha.calls[n:]:
            if (domain, service) == ("scene", "turn_on") and target["entity_id"] in LOOKS:
                out.append((row["time"], LOOKS[target["entity_id"]]))
    return out


async def test_engine_on_the_clear_15th(engine, fake_ha):
    assert await replay(engine, fake_ha, "lux_2026_12_15_clear", date(2026, 12, 15)) == [
        ("08:30", "dark"),
        ("09:10", "cloudy"),
        ("13:55", "sunny"),
        ("16:25", "cloudy"),
        ("17:20", "dark"),
    ]


async def test_engine_on_the_heavy_14th(engine, fake_ha):
    assert await replay(engine, fake_ha, "lux_2026_12_14_heavy_cloud", date(2026, 12, 14)) == [
        ("08:30", "dark"),
        ("11:10", "cloudy"),
        ("16:55", "dark"),
    ]
