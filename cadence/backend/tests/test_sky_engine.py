"""The engine follows the sky tracker: looks change with its level, and a light sensor going offline is said."""

from __future__ import annotations

from datetime import datetime

from cadence.engine.engine import KIND_RUNTIME, KIND_TEMPLATE
from cadence.models import SkyLevel, Variant, VariantCondition
from tests.conftest import make_engine
from tests.test_engine import TZ, _configure, _freeze


def quick(engine):
    s = engine.settings()
    s.sky.smooth_minutes = 0
    s.sky.min_stay_minutes = 0
    engine.save_settings(s)


def _light_dark_variants(engine):
    """Daytime's variants become one for the first level and one for any other."""
    tmpl = engine.templates()[engine.settings().default_template_id]
    ch = next(c for c in tmpl.chapters if c.id == "daytime_am")
    ch.variants = [
        Variant(key="dim", label="Dim", when=VariantCondition(light="dark"), scene_ids=["evening_dark"]),
        Variant(key="bright", label="Bright", when=VariantCondition(light="light"), scene_ids=["day_cloudy"]),
    ]
    engine.store.put(KIND_TEMPLATE, tmpl.id, tmpl.model_dump())


async def test_unavailable_sensor_in_daylight_changes_nothing_and_says_so(engine, fake_ha):
    _configure(engine, fake_ha)
    quick(engine)
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await engine.tick()  # sunny
    n = len(fake_ha.calls)
    fake_ha.set("sensor.lux", "unavailable")
    _freeze(engine, datetime(2026, 9, 22, 9, 5, tzinfo=TZ))
    await engine.tick()
    assert len(fake_ha.calls) == n
    assert engine.last_status.sky["sensor"] == "offline" and engine.last_status.variant["key"] == "sunny"
    assert any("light sensor offline, following the sun" in e["message"] for e in engine.store.recent_log())


async def test_the_sensor_going_offline_and_back_is_one_line_each_way_and_journaled(engine, fake_ha):
    _configure(engine, fake_ha)
    quick(engine)
    for minute in range(0, 4):
        if minute == 1:
            fake_ha.set("sensor.lux", "unavailable")
        _freeze(engine, datetime(2026, 9, 22, 9, minute, tzinfo=TZ))
        await engine.tick()
    fake_ha.set("sensor.lux", "500")
    for minute in range(4, 8):
        _freeze(engine, datetime(2026, 9, 22, 9, minute, tzinfo=TZ))
        await engine.tick()
    said = [e["message"] for e in engine.store.recent_log() if e["kind"] == "sky"]
    assert sorted(said) == ["light sensor back", "light sensor offline, following the sun"]
    sensor = [(e["which"], e["down"]) for e in engine.journal.events if e["type"] == "sensor"]
    assert sensor == [("sky", True), ("sky", False)]


async def test_restart_keeps_the_level_and_sends_nothing(store, fake_ha, tmp_path, engine):
    _configure(engine, fake_ha)
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await engine.tick()
    assert engine.store.get(KIND_RUNTIME, "state")["sky"]["level"] == "sunny"  # the first pick is saved
    fake_ha.set("sensor.lux", "100")
    n = len(fake_ha.calls)
    again = make_engine(store, fake_ha, tmp_path)
    _freeze(again, datetime(2026, 9, 22, 9, 1, tzinfo=TZ))
    await again.tick()
    assert again.sky.state == "sunny" and len(fake_ha.calls) == n  # one low reading, 15-minute median, restored level


async def test_a_level_change_is_saved(engine, fake_ha):
    _configure(engine, fake_ha)
    quick(engine)
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await engine.tick()
    fake_ha.set("sensor.lux", "100")
    _freeze(engine, datetime(2026, 9, 22, 9, 5, tzinfo=TZ))
    await engine.tick()
    saved = engine.store.get(KIND_RUNTIME, "state")["sky"]
    assert saved["level"] == "cloudy" and saved["last_move"] == datetime(2026, 9, 22, 9, 5, tzinfo=TZ).isoformat()


async def test_a_variant_naming_a_level_that_is_gone_never_matches(engine, fake_ha):
    _configure(engine, fake_ha)
    tmpl = engine.templates()[engine.settings().default_template_id]
    ch = next(c for c in tmpl.chapters if c.id == "daytime_am")
    ch.variants[0].when.sky = ["hazy"]
    engine.store.put(KIND_TEMPLATE, tmpl.id, tmpl.model_dump())
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await engine.tick()
    assert engine.last_status.variant["key"] != ch.variants[0].key


async def test_light_condition_means_any_level_but_the_first(engine, fake_ha):
    _configure(engine, fake_ha)
    quick(engine)
    _light_dark_variants(engine)
    fake_ha.set("sensor.lux", "5")
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await engine.tick()
    assert engine.last_status.variant["key"] == "dim"
    fake_ha.set("sensor.lux", "200")
    _freeze(engine, datetime(2026, 9, 22, 9, 5, tzinfo=TZ))
    await engine.tick()
    assert engine.last_status.variant["key"] == "bright"


async def test_light_condition_follows_the_level_list_not_its_names(engine, fake_ha):
    _configure(engine, fake_ha)
    s = engine.settings()
    s.sky.levels = [SkyLevel(key="night", name="Night"), SkyLevel(key="overcast", name="Overcast", low=10, high=90, slide=True)]
    s.sky.no_sensor_level = "overcast"
    engine.save_settings(s)
    _light_dark_variants(engine)
    fake_ha.set("sensor.lux", "200")
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await engine.tick()
    assert engine.last_status.sky["state"] == "overcast" and engine.last_status.variant["key"] == "bright"


async def test_status_carries_mode_sensor_and_smoothed(engine, fake_ha):
    _configure(engine, fake_ha)
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await engine.tick()
    sky = engine.last_status.sky
    assert (sky["state"], sky["level"], sky["name"], sky["mode"], sky["sensor"], sky["smoothed"]) == ("sunny", 2, "Sunny", "day", "live", 500)


async def test_the_sun_says_whether_it_is_rising(engine):
    assert engine.sun.rising(datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    assert not engine.sun.rising(datetime(2026, 9, 22, 16, 0, tzinfo=TZ))


async def test_the_sun_entity_s_rising_attribute_is_used_first(engine, fake_ha):
    _configure(engine, fake_ha)
    quick(engine)
    fake_ha.set("sun.sun", "above_horizon", elevation=5.0, rising=False)  # in the low-sun window, in the morning
    _freeze(engine, datetime(2026, 9, 22, 7, 30, tzinfo=TZ))
    await engine.tick()
    assert engine.last_status.sky["mode"] == "dusk"
