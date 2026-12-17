import pytest

from cadence.migrate import migrate_settings
from cadence.models import Settings, SkyConfig


def test_defaults():
    c = SkyConfig()
    got = [(lv.key, lv.low, lv.high, lv.slide) for lv in c.levels]
    assert got == [("dark", None, None, False), ("cloudy", 10, 90, True), ("sunny", 300, 500, False)]
    assert (c.smooth_minutes, c.min_stay_minutes, c.quiet_end_minutes) == (15, 30, 30)
    assert (c.dark_elevation, c.light_elevation, c.window_elevation, c.no_sensor_level) == (-3, 3, 10, "cloudy")
    assert c.levels[1].mid == pytest.approx(30.0)
    assert c.index("sunny") == 2 and c.index("nope") is None


def test_settings_round_trip_through_a_dump():
    s = Settings()
    assert Settings(**s.model_dump()) == s


@pytest.mark.parametrize(
    "levels, said",
    [
        ([{"key": "dark", "name": "Dark"}], "at least two"),
        ([{"key": "dark", "name": "Dark", "low": 1, "high": 2}, {"key": "cloudy", "name": "C", "low": 10, "high": 90}], "first"),
        ([{"key": "dark", "name": "Dark"}, {"key": "cloudy", "name": "C", "low": 90, "high": 10}], "begins"),
        (
            [
                {"key": "dark", "name": "Dark"},
                {"key": "cloudy", "name": "C", "low": 10, "high": 400},
                {"key": "sunny", "name": "S", "low": 300, "high": 500},
            ],
            "overlap",
        ),
        ([{"key": "dark", "name": "Dark"}, {"key": "dark", "name": "D2", "low": 10, "high": 90}], "twice"),
    ],
)
def test_bad_level_lists_are_refused(levels, said):
    with pytest.raises(ValueError, match=said):
        SkyConfig(levels=levels)


def test_no_sensor_level_must_be_a_daylight_level():
    for bad in ("dark", "nope"):
        with pytest.raises(ValueError, match="no-sensor"):
            SkyConfig(no_sensor_level=bad)


def test_migration_from_0_11(store):
    store.put(
        "settings",
        "main",
        {"schema_version": 1, "sky": {"lux_entity": "sensor.lux", "dark_lux": 30, "sunny_lux": 400, "hysteresis_pct": 15, "min_dwell_minutes": 10}},
    )
    assert migrate_settings(store) is True
    s = Settings(**store.get("settings", "main"))
    assert s.schema_version == 2 and s.sky.lux_entity == "sensor.lux"
    assert [(lv.key, lv.low, lv.high) for lv in s.sky.levels] == [("dark", None, None), ("cloudy", 10, 90), ("sunny", 300, 500)]


def test_migration_never_yields_overlapping_bands(store):
    store.put("settings", "main", {"schema_version": 1, "sky": {"dark_lux": 200, "sunny_lux": 400}})
    migrate_settings(store)
    lv = Settings(**store.get("settings", "main")).sky.levels
    assert lv[1].low < lv[1].high <= lv[2].low < lv[2].high
