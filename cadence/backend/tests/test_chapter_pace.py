"""A chapter's own times for following the sky, in place of the building's: how long a light level is kept, and how
long before the chapter's end the look is left alone."""

from __future__ import annotations

from datetime import datetime

from fastapi import FastAPI
from fastapi.testclient import TestClient

from cadence.api.routes import STALE_PAGE, build_router
from cadence.engine.engine import KIND_TEMPLATE
from cadence.models import Chapter, ChapterPace, SkyConfig
from tests.test_engine import TZ, _configure, _freeze
from tests.test_sky import mk, t
from tests.test_sky_engine import quick


def _pace(engine, chapter_id: str, **pace) -> None:
    raw = engine.store.get(KIND_TEMPLATE, "standard_day")
    next(c for c in raw["chapters"] if c["id"] == chapter_id)["pace"] = pace
    engine.store.put(KIND_TEMPLATE, "standard_day", raw)


async def _at(engine, hour: int, minute: int) -> None:
    _freeze(engine, datetime(2026, 9, 22, hour, minute, tzinfo=TZ))
    await engine.tick()


# ---- the tracker -----------------------------------------------------------------------------------------------


def test_a_stay_given_with_the_reading_is_used_in_place_of_the_settings():
    k = mk(smooth_minutes=0)  # the building keeps a level 30 minutes
    k.update(t(0), 600, 0, 40, None)
    k.update(t(1), 100, 0, 40, None)  # cloudy
    assert k.update(t(10), 600, 0, 40, None, min_stay=5).state == "sunny"  # a chapter that follows closely

    k = mk(smooth_minutes=0)
    k.update(t(0), 600, 0, 40, None)
    k.update(t(1), 100, 0, 40, None)
    r = k.update(t(40), 600, 0, 40, None, min_stay=60)  # a chapter that keeps a look an hour
    assert r.state == "cloudy" and "staying" in r.reason
    assert k.update(t(62), 600, 0, 40, None, min_stay=60).state == "sunny"


def test_without_one_the_settings_decide():
    k = mk(smooth_minutes=0)
    k.update(t(0), 600, 0, 40, None)
    k.update(t(1), 100, 0, 40, None)
    assert k.update(t(10), 600, 0, 40, None, min_stay=None).state == "cloudy"
    assert SkyConfig().min_stay_minutes == 30


# ---- the engine ------------------------------------------------------------------------------------------------


async def test_a_chapter_keeps_its_look_as_long_as_it_says(engine, fake_ha):
    _configure(engine, fake_ha)
    quick(engine)  # the building: no stay at all
    _pace(engine, "daytime_am", stay_minutes=60, quiet_end_minutes=0)
    await _at(engine, 9, 0)  # Daytime, Sunny
    assert engine.last_status.variant["key"] == "sunny"
    fake_ha.set("sensor.lux", "100")
    await _at(engine, 9, 5)
    assert engine.last_status.variant["key"] == "cloudy"
    fake_ha.set("sensor.lux", "600")
    await _at(engine, 9, 30)  # 25 minutes on: the building would go back to Sunny, this chapter waits its hour
    assert engine.last_status.variant["key"] == "cloudy" and engine.last_status.sky["state"] == "cloudy"
    await _at(engine, 10, 6)
    assert engine.last_status.variant["key"] == "sunny"


async def test_a_chapter_can_follow_more_closely_than_the_building(engine, fake_ha):
    _configure(engine, fake_ha)
    s = engine.settings()
    s.sky.smooth_minutes = 0  # the building keeps a level 30 minutes
    engine.save_settings(s)
    _pace(engine, "daytime_am", stay_minutes=2, quiet_end_minutes=0)
    await _at(engine, 9, 0)
    fake_ha.set("sensor.lux", "100")
    await _at(engine, 9, 5)
    fake_ha.set("sensor.lux", "600")
    await _at(engine, 9, 10)
    assert engine.last_status.variant["key"] == "sunny"


async def test_the_next_chapter_goes_back_to_the_buildings_stay(engine, fake_ha):
    _configure(engine, fake_ha)
    quick(engine)
    _pace(engine, "daytime_am", stay_minutes=240, quiet_end_minutes=0)
    await _at(engine, 11, 0)
    fake_ha.set("sensor.lux", "100")
    await _at(engine, 11, 5)  # cloudy
    await _at(engine, 11, 45)  # Daytime Meal, which has no times of its own
    fake_ha.set("sensor.lux", "600")
    await _at(engine, 11, 50)  # this tick still judged with the chapter before; the next does not
    await _at(engine, 11, 51)
    assert engine.last_status.chapter["id"] == "meal_lunch" and engine.last_status.sky["state"] == "sunny"


async def test_a_chapters_own_quiet_time_before_its_end(engine, fake_ha):
    _configure(engine, fake_ha)
    quick(engine)
    _pace(engine, "daytime_am", stay_minutes=0, quiet_end_minutes=10)
    await _at(engine, 11, 0)  # Daytime, Sunny; Daytime Meal starts at 11:45
    fake_ha.set("sensor.lux", "100")
    await _at(engine, 11, 20)  # 25 minutes before the end: the building would hold, this chapter follows
    assert engine.last_status.variant["key"] == "cloudy" and engine.last_status.sky["held"] is None
    fake_ha.set("sensor.lux", "600")
    await _at(engine, 11, 38)  # inside its own 10 minutes
    assert engine.last_status.variant["key"] == "cloudy" and engine.last_status.sky["held"] == "chapter_end"


async def test_a_longer_quiet_time_holds_sooner(engine, fake_ha):
    _configure(engine, fake_ha)
    quick(engine)
    _pace(engine, "daytime_am", stay_minutes=0, quiet_end_minutes=60)
    await _at(engine, 10, 30)
    fake_ha.set("sensor.lux", "100")
    await _at(engine, 10, 50)  # 55 minutes before the end
    assert engine.last_status.variant["key"] == "sunny" and engine.last_status.sky["held"] == "chapter_end"


async def test_the_chapters_fade_still_counts_when_it_is_longer(engine, fake_ha):
    _configure(engine, fake_ha)
    quick(engine)
    raw = engine.store.get(KIND_TEMPLATE, "standard_day")
    next(c for c in raw["chapters"] if c["id"] == "daytime_am").update(fade_minutes=45, pace={"stay_minutes": 0, "quiet_end_minutes": 5})
    engine.store.put(KIND_TEMPLATE, "standard_day", raw)
    await _at(engine, 10, 55)
    fake_ha.set("sensor.lux", "100")
    await _at(engine, 11, 5)  # 40 minutes before the end: a 45-minute fade begun now would be cut short
    assert engine.last_status.sky["held"] == "chapter_end"


# ---- the model and the API -------------------------------------------------------------------------------------


def test_a_chapter_has_no_times_of_its_own_unless_given():
    assert Chapter(id="c", name="C").pace is None
    assert Chapter(id="c", name="C", pace={}).pace == ChapterPace(stay_minutes=30, quiet_end_minutes=30)


def _client(engine) -> TestClient:
    app = FastAPI()
    app.include_router(build_router(engine))
    return TestClient(app)


def test_a_page_from_before_chapters_had_their_own_times_cannot_wipe_them(engine, store, fake_ha):
    _configure(engine, fake_ha)
    _pace(engine, "daytime_am", stay_minutes=60, quiet_end_minutes=10)
    body = store.get(KIND_TEMPLATE, "standard_day")
    for c in body["chapters"]:
        c.pop("pace", None)
    assert _client(engine).put("/api/templates/standard_day", json=body).status_code == 200
    kept = next(c for c in engine.store.get(KIND_TEMPLATE, "standard_day")["chapters"] if c["id"] == "daytime_am")
    assert kept["pace"] == {"stay_minutes": 60, "quiet_end_minutes": 10}
    for c in body["chapters"]:
        c["pace"] = None  # whole chapters again, now that they are shared: the page is from before, and is told to reload
    r = _client(engine).put("/api/templates/standard_day", json=body)
    assert r.status_code == 409 and r.json()["detail"] == STALE_PAGE
    kept = next(c for c in engine.store.get(KIND_TEMPLATE, "standard_day")["chapters"] if c["id"] == "daytime_am")
    assert kept["pace"] == {"stay_minutes": 60, "quiet_end_minutes": 10}
