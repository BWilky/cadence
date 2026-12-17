from datetime import UTC, datetime, timedelta

from cadence.engine.sky import SkyClassifier
from cadence.models import SkyConfig


def t(minutes=0):
    return datetime(2026, 9, 22, 12, 0, tzinfo=UTC) + timedelta(minutes=minutes)


def test_basic_thresholds():
    c = SkyClassifier(SkyConfig())
    assert c.classify(t(), 500, 0, 30).state == "sunny"
    assert c.classify(t(), 200, 0, 30).state == "cloudy"
    assert c.classify(t(), 10, 0, 30).state == "dark"


def test_sun_below_horizon_is_dark_regardless_of_lux():
    c = SkyClassifier(SkyConfig())
    r = c.classify(t(), 5000, 0, -6)
    assert r.state == "dark"
    assert "sun" in r.reason


def test_stale_lux_falls_back_to_sun():
    c = SkyClassifier(SkyConfig(stale_minutes=30))
    r = c.classify(t(), 5, 3600, 40)  # lux says dark but is an hour old
    assert r.state == "sunny"
    assert r.lux is None
