"""The engine follows the sky tracker: looks change with its level, and a light sensor going offline is said."""

from __future__ import annotations

from datetime import datetime

from cadence.engine.engine import KIND_TEMPLATE
from cadence.models import SkyLevel, Variant, VariantCondition
from cadence.seed import load_seed
from cadence.store import KIND_RUNTIME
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
    sensor = [(e["which"], e["down"]) for e in engine.day_journal.record.events if e["type"] == "sensor"]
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
    assert again.daylight.sky.state == "sunny" and len(fake_ha.calls) == n  # one low reading, 15-minute median, restored level


def _sky_lines(engine):
    return [e["message"] for e in engine.store.recent_log() if e["kind"] == "sky"]


async def test_a_tick_before_home_assistant_answers_keeps_the_restored_level(store, fake_ha, tmp_path, engine):
    _configure(engine, fake_ha)
    _light_dark_variants(engine)
    fake_ha.set("sensor.lux", "5")
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await engine.tick()
    assert engine.daylight.sky.state == "dark" and engine.last_status.variant["key"] == "dim"
    n = len(fake_ha.calls)
    # A restart as it really happens: the engine ticks at once, before the websocket is up and with no states.
    again = make_engine(store, fake_ha, tmp_path, connect=False)
    _freeze(again, datetime(2026, 9, 22, 9, 1, tzinfo=TZ))
    states, fake_ha.states = fake_ha.states, {}
    fake_ha.connected.clear()
    await again.tick()
    assert again.daylight.sky.state == "dark" and again.last_status.sky["state"] == "dark"  # the status builds, on the held level
    fake_ha.states = states
    fake_ha.connected.set()
    again.on_connection(True)
    _freeze(again, datetime(2026, 9, 22, 9, 2, tzinfo=TZ))
    await again.tick()
    assert again.daylight.sky.state == "dark" and again.last_status.variant["key"] == "dim"
    assert len(fake_ha.calls) == n
    assert _sky_lines(again) == []
    assert again.store.get(KIND_RUNTIME, "state")["sky"]["seen_offline"] is False


async def test_home_assistant_dropping_is_not_the_light_sensor_going_offline(engine, fake_ha):
    _configure(engine, fake_ha)
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await engine.tick()  # sunny
    states, fake_ha.states = fake_ha.states, {}
    fake_ha.connected.clear()
    for minute in (5, 10):
        _freeze(engine, datetime(2026, 9, 22, 9, minute, tzinfo=TZ))
        await engine.tick()
        assert engine.last_status.sky["state"] == "sunny"
    fake_ha.states = states
    fake_ha.connected.set()
    _freeze(engine, datetime(2026, 9, 22, 9, 15, tzinfo=TZ))
    await engine.tick()
    assert engine.daylight.sky.state == "sunny" and not engine.daylight.sky.seen_offline
    assert _sky_lines(engine) == []
    assert not [e for e in engine.day_journal.record.events if e["type"] == "sensor"]


async def test_a_first_start_before_home_assistant_answers_has_no_level_yet(store, fake_ha, tmp_path):
    load_seed(store, "starter")
    eng = make_engine(store, fake_ha, tmp_path, connect=False)
    fake_ha.connected.clear()
    _freeze(eng, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await eng.tick()
    assert eng.daylight.sky.state is None and eng.last_status.sky["state"] is None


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
    assert engine.place.sun().rising(datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    assert not engine.place.sun().rising(datetime(2026, 9, 22, 16, 0, tzinfo=TZ))


async def test_the_sun_entity_s_rising_attribute_is_used_first(engine, fake_ha):
    _configure(engine, fake_ha)
    quick(engine)
    fake_ha.set("sun.sun", "above_horizon", elevation=5.0, rising=False)  # in the low-sun window, in the morning
    _freeze(engine, datetime(2026, 9, 22, 7, 30, tzinfo=TZ))
    await engine.tick()
    assert engine.last_status.sky["mode"] == "dusk"


async def test_a_restart_long_after_a_sensor_dropout_sends_nothing(store, fake_ha, tmp_path, engine):
    _configure(engine, fake_ha)
    _light_dark_variants(engine)
    fake_ha.set("sun.sun", "above_horizon", elevation=12.0, rising=True)
    fake_ha.set("sensor.lux", "unavailable")
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await engine.tick()  # one offline moment
    fake_ha.set("sensor.lux", "5")
    for minute in range(1, 59):  # then a very dark hour
        _freeze(engine, datetime(2026, 9, 22, 9, minute, tzinfo=TZ))
        await engine.tick()
    assert engine.daylight.sky.state == "dark" and engine.last_status.variant["key"] == "dim"
    assert engine.store.get(KIND_RUNTIME, "state")["sky"]["seen_offline"] is False
    n = len(fake_ha.calls)
    again = make_engine(store, fake_ha, tmp_path)
    _freeze(again, datetime(2026, 9, 22, 10, 0, tzinfo=TZ))
    await again.tick()
    assert again.daylight.sky.state == "dark" and fake_ha.calls[n:] == []


async def test_home_assistant_restarting_with_the_light_sensor_slow_to_come_back_sends_nothing(engine, fake_ha):
    """A gloomy morning: Home Assistant's websocket is back before its lux integration is."""
    _configure(engine, fake_ha)
    _light_dark_variants(engine)
    fake_ha.set("sun.sun", "above_horizon", elevation=5.0, rising=True)
    fake_ha.set("sensor.lux", "8")
    for minute in range(0, 20):
        _freeze(engine, datetime(2026, 9, 22, 9, minute, tzinfo=TZ))
        await engine.tick()
    assert engine.daylight.sky.state == "dark"
    n = len(fake_ha.calls)
    states, fake_ha.states = fake_ha.states, {}
    fake_ha.connected.clear()
    _freeze(engine, datetime(2026, 9, 22, 9, 21, tzinfo=TZ))
    await engine.tick()
    fake_ha.states = dict(states)
    fake_ha.set("sensor.lux", "unavailable")
    fake_ha.connected.set()
    _freeze(engine, datetime(2026, 9, 22, 9, 22, tzinfo=TZ))
    await engine.tick()
    assert engine.daylight.sky.state == "dark" and engine.last_status.sky["reason"] == "sensor offline; waiting 15 min"
    fake_ha.set("sensor.lux", "8")
    for minute in range(23, 59):
        _freeze(engine, datetime(2026, 9, 22, 9, minute, tzinfo=TZ))
        await engine.tick()
    assert engine.daylight.sky.state == "dark" and fake_ha.calls[n:] == []


def _sensor_events(engine):
    return [(e["which"], e["down"]) for e in engine.day_journal.record.events if e["type"] == "sensor"]


async def test_a_dropout_shorter_than_the_wait_writes_nothing(engine, fake_ha):
    _configure(engine, fake_ha)
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await engine.tick()  # sunny
    fake_ha.set("sensor.lux", "unavailable")
    for minute in range(1, 6):
        _freeze(engine, datetime(2026, 9, 22, 9, minute, tzinfo=TZ))
        await engine.tick()
        assert engine.last_status.sky["sensor"] == "waiting"
    fake_ha.set("sensor.lux", "500")
    for minute in range(6, 30):
        _freeze(engine, datetime(2026, 9, 22, 9, minute, tzinfo=TZ))
        await engine.tick()
    assert _sky_lines(engine) == [] and _sensor_events(engine) == []


async def test_a_dropout_longer_than_the_wait_is_said_once_each_way(engine, fake_ha):
    _configure(engine, fake_ha)
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await engine.tick()  # sunny
    fake_ha.set("sensor.lux", "unavailable")
    for minute in range(1, 16):
        _freeze(engine, datetime(2026, 9, 22, 9, minute, tzinfo=TZ))
        await engine.tick()
    assert engine.last_status.sky["sensor"] == "waiting" and _sky_lines(engine) == [] and _sensor_events(engine) == []
    _freeze(engine, datetime(2026, 9, 22, 9, 16, tzinfo=TZ))
    await engine.tick()  # offline the whole wait: the sun leads now
    assert engine.last_status.sky["sensor"] == "offline"
    assert _sky_lines(engine) == ["light sensor offline, following the sun"] and _sensor_events(engine) == [("sky", True)]
    for minute in range(17, 25):
        _freeze(engine, datetime(2026, 9, 22, 9, minute, tzinfo=TZ))
        await engine.tick()
    fake_ha.set("sensor.lux", "500")
    for minute in range(25, 45):
        _freeze(engine, datetime(2026, 9, 22, 9, minute, tzinfo=TZ))
        await engine.tick()
    assert sorted(_sky_lines(engine)) == ["light sensor back", "light sensor offline, following the sun"]
    assert _sensor_events(engine) == [("sky", True), ("sky", False)]


async def _a_long_dropout(engine, fake_ha) -> list[str]:
    """Sunny, then the light sensor offline from 09:01 to 09:29: the sun leads from 09:16."""
    _configure(engine, fake_ha)
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await engine.tick()
    fake_ha.set("sensor.lux", "unavailable")
    seen = []
    for minute in range(1, 30):
        _freeze(engine, datetime(2026, 9, 22, 9, minute, tzinfo=TZ))
        await engine.tick()
        seen.append(engine.last_status.sky["sensor"])
    assert seen[-1] == "offline"
    return seen


def _never_offline_then_waiting(seen: list[str]) -> bool:
    return not any(a == "offline" and b == "waiting" for a, b in zip(seen, seen[1:], strict=False))


async def test_home_assistant_away_during_a_long_dropout_says_nothing_again(engine, fake_ha):
    seen = await _a_long_dropout(engine, fake_ha)
    fake_ha.connected.clear()
    for minute in range(30, 35):
        _freeze(engine, datetime(2026, 9, 22, 9, minute, tzinfo=TZ))
        await engine.tick()
    fake_ha.connected.set()
    for minute in range(35, 59):
        _freeze(engine, datetime(2026, 9, 22, 9, minute, tzinfo=TZ))
        await engine.tick()
        seen.append(engine.last_status.sky["sensor"])
    assert seen[-24:] == ["offline"] * 24 and _never_offline_then_waiting(seen)  # the sun still leads: no new wait
    assert _sky_lines(engine) == ["light sensor offline, following the sun"] and _sensor_events(engine) == [("sky", True)]


async def test_a_restart_during_a_long_dropout_says_nothing_again(store, fake_ha, tmp_path, engine):
    seen = await _a_long_dropout(engine, fake_ha)
    again = make_engine(store, fake_ha, tmp_path)
    for minute in range(30, 59):
        _freeze(again, datetime(2026, 9, 22, 9, minute, tzinfo=TZ))
        await again.tick()
        seen.append(again.last_status.sky["sensor"])
    assert seen[-29:] == ["offline"] * 29 and _never_offline_then_waiting(seen)
    assert _sky_lines(again) == ["light sensor offline, following the sun"]  # the one line, from before the restart
    assert _sensor_events(again) == [("sky", True)]
    fake_ha.set("sensor.lux", "500")
    for minute in range(0, 3):
        _freeze(again, datetime(2026, 9, 22, 10, minute, tzinfo=TZ))
        await again.tick()
    assert _sensor_events(again) == [("sky", True), ("sky", False)]  # back only once it is live


async def test_a_first_start_with_the_light_sensor_offline_says_so_once(engine, fake_ha):
    _configure(engine, fake_ha)
    fake_ha.set("sensor.lux", "unavailable")
    seen = []
    for minute in range(0, 30):
        _freeze(engine, datetime(2026, 9, 22, 9, minute, tzinfo=TZ))
        await engine.tick()
        seen.append(engine.last_status.sky["sensor"])
    assert seen == ["offline"] * 30  # the sun made the first pick: it leads from the start
    assert _sky_lines(engine) == ["light sensor offline, following the sun"] and _sensor_events(engine) == [("sky", True)]
