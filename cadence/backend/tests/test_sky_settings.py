import pytest

from cadence.migrate import migrate_settings
from cadence.models import Settings, SkyConfig, SkyLevel
from cadence.seed import load_seed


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


def _owner_levels() -> list[SkyLevel]:
    return [
        SkyLevel(key="dark", name="Dark"),
        SkyLevel(key="overcast", name="Overcast", low=10, high=90, slide=True),
        SkyLevel(key="level_3", name="Bright overcast", low=150, high=250),
        SkyLevel(key="sunny", name="Sunny", low=300, high=500),
    ]


def _stored_at_schema_1(store, **sky) -> None:
    """Settings of today's shape, marked as version 1: a 0.11 page still open saved them, or a file was put back."""
    s = Settings()
    s.sky.levels = _owner_levels()
    s.sky.no_sensor_level = "overcast"
    raw = s.model_dump()
    raw["schema_version"] = 1
    raw["sky"].update(sky)
    store.put("settings", "main", raw)


def test_migration_run_again_keeps_the_owner_s_levels(store):
    _stored_at_schema_1(store, dark_lux=30, sunny_lux=400)
    migrate_settings(store)  # the engine runs this at every start
    s = Settings(**store.get("settings", "main"))
    assert [lv.key for lv in s.sky.levels] == ["dark", "overcast", "level_3", "sunny"]
    assert (s.schema_version, s.sky.no_sensor_level) == (2, "overcast")


@pytest.mark.parametrize("bad", [None, 0, -5, "", "lots", True, [30], {"lux": 30}, "nan", "inf"])
def test_a_threshold_that_is_no_use_gives_its_band_the_default(store, bad):
    store.put("settings", "main", {"schema_version": 1, "sky": {"dark_lux": bad, "sunny_lux": bad}})
    migrate_settings(store)
    lv = Settings(**store.get("settings", "main")).sky.levels
    assert [(x.low, x.high) for x in lv[1:]] == [(10, 90), (300, 500)]


def test_one_threshold_that_is_no_use_leaves_the_other(store):
    store.put("settings", "main", {"schema_version": 1, "sky": {"dark_lux": -1, "sunny_lux": "800"}})
    migrate_settings(store)
    lv = Settings(**store.get("settings", "main")).sky.levels
    assert [(x.low, x.high) for x in lv[1:]] == [(10, 90), (600, 1000)]


# ----------------------------------------------------------------------------- removing a level in use
def _client(engine):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from cadence.api.routes import build_router

    app = FastAPI()
    app.include_router(build_router(engine))
    return TestClient(app)


def _without(engine, key):
    s = engine.settings()
    s.sky.levels = [lv for lv in s.sky.levels if lv.key != key]
    if s.sky.no_sensor_level == key:
        s.sky.no_sensor_level = "cloudy"
    return s.model_dump()


def test_a_level_a_template_uses_cannot_be_removed(engine):
    c = _client(engine)
    r = c.put("/api/settings", json=_without(engine, "sunny"))
    assert r.status_code == 409
    msg = r.json()["detail"]
    assert msg.startswith("light level is used by chapter(s): ") and "Daytime" in msg
    names = msg.split(": ", 1)[1].split(", ")
    assert len(names) == len(set(names))  # a name shared by several templates is said once
    assert "sunny" in {lv.key for lv in engine.settings().sky.levels}  # nothing was saved


def test_a_level_nothing_uses_can_be_removed(engine):
    from cadence.engine.engine import KIND_TEMPLATE

    for t in engine.store.list(KIND_TEMPLATE):
        for ch in t["chapters"]:
            for v in ch["variants"]:
                v["when"]["sky"] = [k for k in (v["when"].get("sky") or []) if k != "sunny"] or None
        engine.store.put(KIND_TEMPLATE, t["id"], t)
    assert _client(engine).put("/api/settings", json=_without(engine, "sunny")).status_code == 200
    assert [lv.key for lv in engine.settings().sky.levels] == ["dark", "cloudy"]


def test_a_day_plans_own_chapters_count_too(engine):
    from cadence.engine.engine import KIND_PLAN, KIND_TEMPLATE

    for t in engine.store.list(KIND_TEMPLATE):
        for ch in t["chapters"]:
            for v in ch["variants"]:
                v["when"]["sky"] = None
        engine.store.put(KIND_TEMPLATE, t["id"], t)
    own = {"id": "x", "name": "Garden party", "variants": [{"key": "v", "label": "V", "when": {"sky": ["sunny"]}}]}
    engine.store.put(KIND_PLAN, "2026-12-20", {"date": "2026-12-20", "chapters": [own]})
    r = _client(engine).put("/api/settings", json=_without(engine, "sunny"))
    assert r.status_code == 409 and "Garden party" in r.json()["detail"]


# ----------------------------------------------------------------------------- what is written is today's shape
def _0_11_body(engine) -> dict:
    """What a 0.11 page still open in a browser sends: schema 1, the old thresholds, no levels."""
    body = engine.settings().model_dump()
    body["schema_version"] = 1
    for k in ("levels", "smooth_minutes", "min_stay_minutes", "quiet_end_minutes", "no_sensor_level", "light_elevation", "window_elevation"):
        body["sky"].pop(k)
    body["sky"].update(dark_lux=30, sunny_lux=400, hysteresis_pct=15, min_dwell_minutes=10)
    return body


def test_settings_are_stored_at_the_current_schema_whatever_the_body_says(engine):
    body = engine.settings().model_dump()
    body["schema_version"] = 1
    r = _client(engine).put("/api/settings", json=body)
    assert r.status_code == 200 and r.json()["schema_version"] == 2
    assert engine.store.get("settings", "main")["schema_version"] == 2


def test_a_0_11_page_saving_keeps_the_light_levels(engine):
    s = engine.settings()
    s.sky.levels = _owner_levels()
    s.sky.no_sensor_level = "overcast"
    s.sky.smooth_minutes = 20
    engine.save_settings(s)
    body = _0_11_body(engine)
    body["sky"]["lux_entity"] = "sensor.porch_lux"  # what the old page does know is taken
    r = _client(engine).put("/api/settings", json=body)
    assert r.status_code == 200
    stored = engine.store.get("settings", "main")
    assert stored["schema_version"] == 2
    assert [lv["key"] for lv in stored["sky"]["levels"]] == ["dark", "overcast", "level_3", "sunny"]
    assert (stored["sky"]["no_sensor_level"], stored["sky"]["smooth_minutes"], stored["sky"]["lux_entity"]) == ("overcast", 20, "sensor.porch_lux")


def test_save_settings_and_a_seed_import_write_the_current_schema(engine):
    s = engine.settings()
    s.schema_version = 1
    engine.save_settings(s)
    assert engine.store.get("settings", "main")["schema_version"] == 2
    raw = engine.store.get("settings", "main")
    raw["schema_version"] = 1
    engine.store.put("settings", "main", raw)
    load_seed(engine.store, "starter")
    assert engine.store.get("settings", "main")["schema_version"] == 2


def test_a_starter_set_up_keeps_the_sites_name(engine):
    """A name is the building's, not a set-up's: neither "Add missing" nor "Replace" changes it. The rest of the settings the
    set-up has, "Replace" takes from it, as before."""
    s = engine.settings()
    assert s.site_name == "Cadence"  # a first start takes the set-up's
    s.site_name, s.auto_source = "Example Hall", "always"
    engine.save_settings(s)
    load_seed(engine.store, "starter")
    assert (engine.settings().site_name, engine.settings().auto_source) == ("Example Hall", "always")
    load_seed(engine.store, "starter", replace=True)
    assert (engine.settings().site_name, engine.settings().auto_source) == ("Example Hall", "either")
