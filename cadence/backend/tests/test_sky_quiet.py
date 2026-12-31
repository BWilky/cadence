"""When the sky moves nothing: during a deliberate transition, and near the end of a chapter."""

from __future__ import annotations

from datetime import datetime

from cadence.engine.engine import KIND_PLAN, KIND_SCENE, KIND_TEMPLATE
from cadence.models import AwayRuntime, CadenceScene, ChapterHold, ChapterStart, DayPlan, SceneLink, SkyLevel
from tests.test_engine import TZ, _configure, _freeze
from tests.test_presence import SENSOR
from tests.test_presence import _setup as _presence_setup
from tests.test_sky_engine import _light_dark_variants, quick

LIGHTS = ["light.bar", "light.lounge"]


def _press(entity_id: str) -> tuple:
    return ("scene", "turn_on", {"entity_id": entity_id}, None)


def _fade(entity_id: str, seconds: int) -> tuple:
    return ("lutron_scene_fade", "fade_to_scene", None, {"scene": entity_id, "duration": seconds})


def _link(engine, *scene_ids: str) -> None:
    """Give starter scenes a Home Assistant scene of their own name, so what is sent can be seen."""
    for sid in scene_ids:
        sc = CadenceScene(**engine.store.get(KIND_SCENE, sid))
        sc.ha_scenes = [SceneLink(entity_id=f"scene.{sid}")]
        engine.store.put(KIND_SCENE, sid, sc.model_dump())


def _edit_template(engine, fn) -> None:
    raw = engine.store.get(KIND_TEMPLATE, "standard_day")
    fn(raw)
    engine.store.put(KIND_TEMPLATE, "standard_day", raw)


def _chapter(raw: dict, chapter_id: str) -> dict:
    return next(c for c in raw["chapters"] if c["id"] == chapter_id)


async def _at(engine, hour: int, minute: int) -> None:
    _freeze(engine, datetime(2026, 9, 22, hour, minute, tzinfo=TZ))
    await engine.tick()


async def test_no_sky_step_during_a_chapter_fade_then_one_straight_after(engine, fake_ha):
    _configure(engine, fake_ha)
    quick(engine)
    fake_ha.lutron_scenes = {"scene.day_sunny": LIGHTS, "scene.day_cloudy": LIGHTS, "scene.evening": LIGHTS}
    await _at(engine, 8, 30)  # Daytime starts: a 20-minute fade to Sunny
    assert _fade("scene.day_sunny", 1200) in fake_ha.calls and engine.look_on.transition
    n = len(fake_ha.calls)
    fake_ha.set("sensor.lux", "100")
    await _at(engine, 8, 40)
    assert len(fake_ha.calls) == n
    st = engine.last_status
    assert st.sky["state"] == "cloudy" and st.sky["held"] == "transition" and st.variant["key"] == "sunny"
    await _at(engine, 8, 52)  # the fade has landed
    assert _fade("scene.day_cloudy", 1200) in fake_ha.calls[n:]
    assert engine.last_status.variant["key"] == "cloudy" and engine.last_status.sky["held"] is None


async def test_no_sky_step_near_the_end_of_a_chapter(engine, fake_ha):
    _configure(engine, fake_ha)
    quick(engine)
    _link(engine, "meal_sunny", "meal_cloudy", "meal_dark")
    await _at(engine, 11, 0)  # Daytime, Sunny; Daytime Meal starts at 11:45
    assert _press("scene.day_sunny") in fake_ha.calls
    n = len(fake_ha.calls)
    fake_ha.set("sensor.lux", "100")
    await _at(engine, 11, 20)
    assert len(fake_ha.calls) == n
    st = engine.last_status
    assert st.sky["state"] == "cloudy" and st.sky["held"] == "chapter_end" and st.variant["key"] == "sunny"
    await _at(engine, 11, 45)
    assert fake_ha.calls[n:] == [_press("scene.meal_cloudy")]
    st = engine.last_status
    assert st.chapter["id"] == "meal_lunch" and st.variant["key"] == "cloudy" and st.sky["held"] is None


async def test_the_quiet_time_counts_from_the_end(engine, fake_ha):
    """Daytime ends at 10:00, long before Daytime Meal (11:45): the quiet time counts from whichever comes first."""
    _configure(engine, fake_ha)
    quick(engine)
    _edit_template(engine, lambda raw: _chapter(raw, "daytime_am").update(end={"kind": "clock", "time": "10:00"}))
    await _at(engine, 9, 0)
    assert _press("scene.day_sunny") in fake_ha.calls
    n = len(fake_ha.calls)
    fake_ha.set("sensor.lux", "100")
    await _at(engine, 9, 40)  # twenty minutes before the end
    assert len(fake_ha.calls) == n
    st = engine.last_status
    assert st.sky["held"] == "chapter_end" and st.variant["key"] == "sunny" and st.next_chapter["id"] == "meal_lunch"


async def test_the_quiet_time_does_not_count_from_an_end_a_start_comes_before(engine, fake_ha):
    """An end after the next start is never used: the quiet time counts from the start, as before."""
    _configure(engine, fake_ha)
    quick(engine)
    _edit_template(engine, lambda raw: _chapter(raw, "daytime_am").update(end={"kind": "clock", "time": "12:00"}))
    await _at(engine, 9, 0)
    n = len(fake_ha.calls)
    fake_ha.set("sensor.lux", "100")
    await _at(engine, 9, 40)
    assert fake_ha.calls[n:] == [_press("scene.day_cloudy")]
    assert engine.last_status.sky["held"] is None


async def test_a_waiting_end_does_not_quiet_the_sky(engine, fake_ha):
    """When an end that waits on a sensor will come is not known: the quiet time counts from the next start alone."""
    _configure(engine, fake_ha)
    quick(engine)
    door = {"kind": "sensor", "entity_id": "binary_sensor.door", "to_state": "off", "earliest": "09:00", "latest": "10:00"}
    _edit_template(engine, lambda raw: _chapter(raw, "daytime_am").update(end=door))
    fake_ha.set("binary_sensor.door", "on")
    await _at(engine, 9, 0)
    n = len(fake_ha.calls)
    fake_ha.set("sensor.lux", "100")
    await _at(engine, 9, 40)
    assert fake_ha.calls[n:] == [_press("scene.day_cloudy")]
    assert engine.last_status.sky["held"] is None


async def test_the_longer_of_quiet_end_and_the_fade_counts(engine, fake_ha):
    _configure(engine, fake_ha)
    quick(engine)
    _edit_template(engine, lambda raw: _chapter(raw, "daytime_am").update(fade_minutes=45))
    await _at(engine, 10, 55)
    n = len(fake_ha.calls)
    fake_ha.set("sensor.lux", "100")
    await _at(engine, 11, 5)  # 40 minutes before Daytime Meal: inside the 45-minute fade, outside quiet_end's 30
    assert len(fake_ha.calls) == n
    assert engine.last_status.sky["held"] == "chapter_end" and engine.last_status.variant["key"] == "sunny"


async def test_motion_is_never_held_back(engine, fake_ha):
    _configure(engine, fake_ha)
    quick(engine)
    _link(engine, "nightlight_motion", "nightlight_quiet")
    await _at(engine, 6, 0)  # Nightlight, nobody about; Coffee Bar starts at 06:46
    assert _press("scene.nightlight_quiet") in fake_ha.calls
    fake_ha.set("sensor.lux", "100")
    await _at(engine, 6, 30)  # sixteen minutes before Coffee Bar: the sky is quiet
    # Nightlight's looks do not depend on the light level, so nothing is said to be held.
    assert engine.daylight.sky.state == "cloudy" and engine.last_status.sky["held"] is None
    n = len(fake_ha.calls)
    fake_ha.set("binary_sensor.motion", "on")
    await _at(engine, 6, 36)
    assert fake_ha.calls[n:] == [_press("scene.nightlight_motion")]
    assert engine.last_status.variant["key"] == "motion"


async def test_someone_walking_in_near_the_end_gets_the_look_for_the_sky_now(engine, fake_ha):
    _presence_setup(engine, fake_ha, datetime(2026, 9, 22, 10, 0, tzinfo=TZ), led="off", sensor="on", lutron=False)
    quick(engine)
    await engine.tick()  # in use: Daytime, Sunny
    assert engine.only_occupied.record.state == "in_use" and _press("scene.day_sunny") in fake_ha.calls
    await fake_ha.fire(SENSOR, "off")
    await _at(engine, 11, 1)  # an hour quiet: lights off
    assert engine.only_occupied.record.state == "empty"
    fake_ha.set("sensor.lux", "100")
    await _at(engine, 11, 20)  # the level changes while the building is empty
    assert engine.daylight.sky.state == "cloudy"
    n = len(fake_ha.calls)
    await fake_ha.fire(SENSOR, "on")
    await _at(engine, 11, 35)  # ten minutes before Daytime Meal
    assert fake_ha.calls[n:] == [_press("scene.day_cloudy")]
    assert engine.last_status.variant["key"] == "cloudy" and engine.last_status.sky["held"] is None


async def test_no_next_chapter_does_not_raise(engine, fake_ha):
    # The template's only chapter runs, and nothing runs tomorrow.
    _configure(engine, fake_ha)
    quick(engine)
    _edit_template(engine, lambda raw: raw.update(chapters=[_chapter(raw, "daytime_am")]))
    engine.store.put(KIND_PLAN, "2026-09-23", DayPlan(date="2026-09-23", chapters=[]).model_dump())
    await _at(engine, 9, 0)
    assert engine.last_status.next_chapter is None
    n = len(fake_ha.calls)
    fake_ha.set("sensor.lux", "100")
    await _at(engine, 9, 10)
    assert fake_ha.calls[n:] == [_press("scene.day_cloudy")]
    assert engine.last_status.sky["held"] is None


async def test_a_chapter_held_past_the_next_one_s_start_follows_the_sky(engine, fake_ha):
    # While a chapter hold keeps Daytime on past Daytime Meal's start, the chapter's end is unknown. (The hard end
    # keeps yesterday's Daytime from holding all night too.)
    _configure(engine, fake_ha)
    quick(engine)
    hold = ChapterHold(entity_id="binary_sensor.lounge", while_state="on", latest="13:00").model_dump()
    _edit_template(engine, lambda raw: _chapter(raw, "daytime_am").update(hold=hold))
    fake_ha.set("binary_sensor.lounge", "on")
    await _at(engine, 12, 0)
    st = engine.last_status
    assert st.chapter["id"] == "daytime_am" and st.chapter_hold and st.next_chapter["id"] == "meal_lunch"
    n = len(fake_ha.calls)
    fake_ha.set("sensor.lux", "100")
    await _at(engine, 12, 5)
    assert fake_ha.calls[n:] == [_press("scene.day_cloudy")]
    assert engine.last_status.sky["held"] is None


async def test_the_fade_back_to_the_away_lights_is_a_transition(engine):
    now = datetime(2026, 9, 22, 9, 0, tzinfo=TZ)
    ch = next(c for c in engine.templates()["standard_day"].chapters if c.id == "daytime_am")
    assert engine.look_wanted._sky_quiet(now, ch, None, engine.settings()) is None
    engine.away_mode.record = AwayRuntime(state="returning", since=now.isoformat(), last_activity=now.isoformat())
    assert engine.look_wanted._sky_quiet(now, ch, None, engine.settings()) == "transition"


def _meal_waits_on_the_door(engine, fake_ha, latest: str | None) -> None:
    """Daytime Meal waits for the door from 11:00, with `latest` as its hard start."""
    start = ChapterStart(kind="sensor", entity_id="binary_sensor.door", to_state="on", earliest="11:00", latest=latest).model_dump()
    _edit_template(engine, lambda raw: _chapter(raw, "meal_lunch").update(start=start))
    fake_ha.set("binary_sensor.door", "off")


async def test_an_armed_next_chapter_counts_from_its_hard_start(engine, fake_ha):
    _configure(engine, fake_ha)
    quick(engine)
    _meal_waits_on_the_door(engine, fake_ha, "12:30")
    await _at(engine, 11, 10)
    assert engine.last_status.next_chapter["id"] == "meal_lunch" and engine.last_status.next_chapter["pending_condition"]
    n = len(fake_ha.calls)
    fake_ha.set("sensor.lux", "100")
    await _at(engine, 11, 20)  # armed since 11:00, 70 minutes before the hard start
    assert fake_ha.calls[n:] == [_press("scene.day_cloudy")]
    assert engine.last_status.sky["held"] is None


async def test_an_armed_next_chapter_near_its_hard_start_keeps_the_sky_quiet(engine, fake_ha):
    _configure(engine, fake_ha)
    quick(engine)
    _meal_waits_on_the_door(engine, fake_ha, "12:30")
    await _at(engine, 11, 10)
    n = len(fake_ha.calls)
    fake_ha.set("sensor.lux", "100")
    await _at(engine, 12, 10)  # 20 minutes before the hard start
    assert len(fake_ha.calls) == n
    st = engine.last_status
    assert st.chapter["id"] == "daytime_am" and st.sky["held"] == "chapter_end" and st.variant["key"] == "sunny"


async def test_an_armed_next_chapter_with_no_hard_start_does_not_quiet_the_sky(engine, fake_ha):
    _configure(engine, fake_ha)
    quick(engine)
    _meal_waits_on_the_door(engine, fake_ha, None)
    await _at(engine, 11, 10)
    n = len(fake_ha.calls)
    fake_ha.set("sensor.lux", "100")
    await _at(engine, 11, 20)  # armed since 11:00; when it starts is unknown
    assert fake_ha.calls[n:] == [_press("scene.day_cloudy")]
    assert engine.last_status.sky["held"] is None


async def test_a_level_taken_out_of_settings_is_not_held(engine, fake_ha):
    """The applied look's level is replaced in Settings in the last half hour of a chapter whose looks have no
    fallback: the look follows the level the sky is at now, not the first look of the chapter."""
    _configure(engine, fake_ha)
    quick(engine)
    _light_dark_variants(engine)
    _link(engine, "evening_dark", "day_cloudy")
    fake_ha.set("sensor.lux", "100")
    await _at(engine, 11, 0)
    assert engine.look_on.record["sky"] == "cloudy" and engine.look_on.record["variant_key"] == "bright"
    n = len(fake_ha.calls)
    s = engine.settings()
    s.sky.levels = [SkyLevel(key="dark", name="Dark"), SkyLevel(key="overcast", name="Overcast", low=10, high=90, slide=True)]
    s.sky.no_sensor_level = "overcast"
    engine.save_settings(s)
    await _at(engine, 11, 20)
    assert engine.daylight.sky.state == "overcast" and fake_ha.calls[n:] == []
    assert engine.last_status.variant["key"] == "bright" and engine.last_status.sky["held"] is None


async def test_holding_is_not_said_when_both_levels_give_the_same_look(engine, fake_ha):
    _configure(engine, fake_ha)
    quick(engine)
    _light_dark_variants(engine)  # Daytime has only a Dim look and a Bright one
    await _at(engine, 11, 0)  # sunny: Bright
    fake_ha.set("sensor.lux", "100")
    await _at(engine, 11, 20)  # cloudy, inside the chapter's last half hour: Bright either way
    st = engine.last_status
    assert st.sky["state"] == "cloudy" and st.variant["key"] == "bright" and st.sky["held"] is None
    fake_ha.set("sensor.lux", "5")
    await _at(engine, 11, 25)  # dark would choose Dim: that is held back, and said
    assert engine.last_status.sky["held"] == "chapter_end" and engine.last_status.variant["key"] == "bright"


async def test_holding_is_not_said_while_the_building_is_empty(engine, fake_ha):
    _presence_setup(engine, fake_ha, datetime(2026, 9, 22, 10, 0, tzinfo=TZ), led="off", sensor="on", lutron=False)
    quick(engine)
    await engine.tick()  # in use: Daytime, Sunny
    await fake_ha.fire(SENSOR, "off")
    await _at(engine, 11, 1)  # an hour quiet: lights off
    assert engine.only_occupied.record.state == "empty"
    fake_ha.set("sensor.lux", "100")
    await _at(engine, 11, 20)
    assert engine.daylight.sky.state == "cloudy" and engine.last_status.sky["held"] is None
