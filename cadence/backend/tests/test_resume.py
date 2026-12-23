"""Resume puts the lights back: a person releasing a manual hold (the `resume` command from Home Assistant and the cards,
and **Resume automation now** on the Now page) has the lights fade back to the running chapter's look, by the path a timed
hold takes when its minutes are up (`test_hold_for.py`), with that path's limits. Every other way a hold ends is as
before."""

from __future__ import annotations

from datetime import timedelta

from fastapi import FastAPI
from fastapi.testclient import TestClient

from cadence.api.routes import build_router
from cadence.engine import lamp_runner

from . import test_chapter_ends as ends
from .conftest import make_engine
from .test_after_midnight import LATE_FADE, _night
from .test_chapter_ends import CLOUDY, D, _ch, _journal, _tick, at, clock
from .test_default_chapter import _evening_then_night
from .test_engine import _configure, _freeze
from .test_hold_for import FADE_BACK, SUNNY, _by_hand, _lit_and_held, _logged, _settle, _touching
from .test_lamps_engine import CT
from .test_lamps_presence import START
from .test_lamps_presence import _setup as _lamps_setup
from .test_presence import NINE, SENSOR, _setup
from .test_storylines import _storyline

RESUMED = "Resumed: fading back to 'Daytime' · Sunny"


async def _resume(engine) -> None:
    """A person presses Resume on a card: the `resume` command, as Home Assistant hands it over."""
    assert await engine.handle_command({"command": "resume"})


def _fades(fake_ha) -> list:
    """The looks sent: scenes pressed or faded to (not a fade stopped, as a hold does)."""
    return [c for c in fake_ha.calls if (c[0], c[1]) in (("scene", "turn_on"), ("lutron_scene_fade", "fade_to_scene"))]


# ----------------------------------------------------------------------------- the fade back
async def test_resume_fades_the_lights_back_to_the_chapters_look(engine, fake_ha):
    """As on the building: a chapter that holds until the next chapter, its look changed by hand, then Resume a few minutes
    later. The look's scene is sent once, over the chapter's own fade (Daytime's 20 minutes, the whole of it again, though
    the hold began during the look's own fade in: as a timed hold's fade back does)."""
    await _lit_and_held(engine, fake_ha, None)
    assert engine.hold.active and not engine.hold.timed
    _freeze(engine, NINE + timedelta(minutes=5))
    await _resume(engine)
    assert not engine.hold.active
    await engine.tick()
    await _settle()
    assert fake_ha.calls.count(FADE_BACK) == 1
    assert _logged(engine, "Manual hold released from Home Assistant")
    assert _logged(engine, RESUMED) == [RESUMED]
    assert [e["why"] for e in _journal(engine, "hold_released")] == ["resume"]  # as before: the cards read it
    assert engine.applied["chapter_id"] == "daytime_am" and engine.transition and engine.transition["label"] == "Daytime"
    n = len(fake_ha.calls)
    await engine.tick()  # once only
    assert len(fake_ha.calls) == n


async def test_resume_from_the_panel_does_the_same(engine, fake_ha):
    await _lit_and_held(engine, fake_ha, None)
    _freeze(engine, NINE + timedelta(minutes=5))
    app = FastAPI()
    app.include_router(build_router(engine))
    assert TestClient(app).post("/api/engine/hold/release").json() == {"ok": True}
    assert not engine.hold.active
    await engine.tick()
    await _settle()
    assert fake_ha.calls.count(FADE_BACK) == 1
    assert _logged(engine, "Manual hold released from the panel")
    assert _logged(engine, RESUMED) == [RESUMED]
    assert [e["why"] for e in _journal(engine, "hold_released")] == ["resume"]


async def test_resume_does_not_start_the_music_again(engine, fake_ha):
    await _lit_and_held(engine, fake_ha, None, music=True)
    # The chapter's music not settled (as after a template change that kept what played): a look applied as a look change
    # would start it; the fade back must not.
    engine.applied["music"] = {**engine.applied["music"], "key": None}
    engine._persist_runtime()
    await _resume(engine)
    await engine.tick()
    await _settle()
    assert FADE_BACK in fake_ha.calls
    assert not [c for c in fake_ha.calls if c[0] == "media_player"]


async def test_resume_sends_nothing_with_auto_off(engine, fake_ha):
    await _lit_and_held(engine, fake_ha, None)
    engine.set_auto_override("off")
    await engine.tick()
    fake_ha.calls.clear()
    await _resume(engine)
    await engine.tick()
    await _settle()
    assert not engine.hold.active and _fades(fake_ha) == []
    assert not _logged(engine, "Resumed")
    engine.set_auto_override("none")  # auto mode back on: nothing is tried again later, as for a timed hold
    await engine.tick()
    await _settle()
    assert _fades(fake_ha) == []


async def test_resume_sends_nothing_into_a_building_fading_off(engine, fake_ha):
    """A day that runs only when occupied: someone changes the look by hand, then everyone leaves; the quiet time runs out
    and the building is fading off when Resume is pressed. The hold ends and nothing of the look is sent."""
    _setup(engine, fake_ha, NINE, led="off", sensor="on")
    await engine.tick()
    engine.exec.forget_lutron_fades()
    await _by_hand(engine, fake_ha)
    await fake_ha.fire(SENSOR, "off")
    await engine.tick()
    assert engine.hold.active and engine.presence.state == "in_use"
    _freeze(engine, NINE + timedelta(minutes=61))
    await engine.tick()
    assert engine.presence.state == "fading_off"
    fake_ha.calls.clear()
    await _resume(engine)
    await engine.tick()
    await engine.tick()
    assert not engine.hold.active and engine.presence.state == "fading_off"
    assert _touching(fake_ha, SUNNY) == []
    assert not _logged(engine, "Resumed")


async def test_resume_sends_nothing_after_a_lamp_switched_on_in_an_empty_building(engine, fake_ha, monkeypatch):
    """The building is empty and dark, the look only noted; a lamp switched on at its own switch brings it into use under a
    hold. Resume: the look was never on, so there is nothing to go back to (as for a timed hold)."""
    monkeypatch.setattr(lamp_runner, "CHECK_AT", (0.05, 0.10, 0.15))
    monkeypatch.setattr(lamp_runner, "FINAL_LOOK_S", 0.05)
    _lamps_setup(engine, fake_ha, [START])
    try:
        await engine.tick()
        assert engine.presence.state == "empty" and engine.applied["noted"]
        n = len(fake_ha.calls)
        await fake_ha.fire("light.b", "on", **fake_ha.lamps["light.b"], brightness=255, **CT)
        await engine.tick()
        assert engine.hold.active and engine.presence.state == "in_use"
        await _resume(engine)
        await engine.tick()
        await engine.tick()
        await _settle()
        assert not engine.hold.active
        assert [c for c in fake_ha.calls[n:] if SUNNY in str(c) or "light.a" in str(c)] == []
        assert not _logged(engine, "Resumed")
    finally:
        engine.lamps.stop_all()
        await engine.lamps.settle()


async def test_resume_on_lights_found_on_with_nothing_sent_yet_sends_nothing(engine, fake_ha):
    """Run only when occupied starts with the lights on and nobody on the sensors: a hold, the look only noted. Resume: the
    look was never on, so nothing is sent (the building's own lights stay until the quiet time, as before)."""
    _setup(engine, fake_ha, led="off")
    await engine.tick()
    assert engine.presence.state == "in_use" and engine.hold.active and engine.applied["noted"]
    await _resume(engine)
    await engine.tick()
    await _settle()
    assert not engine.hold.active and _fades(fake_ha) == [] and not _logged(engine, "Resumed")


async def test_resume_on_lights_found_on_after_the_look_was_sent_fades_back(engine, fake_ha):
    """The look was sent before run only when occupied was switched on for the day; it starts with the lights on and nobody
    on the sensors: a hold that is not a change by hand. Resume, pressed by a person: the building is in use and its lights
    are on, and the look recorded was really sent, so it fades back, as for any hold."""
    _setup(engine, fake_ha, led="off")
    t = engine.store.get("template", "standard_day")
    block, t["presence"] = t["presence"], None
    engine.store.put("template", "standard_day", t)
    await engine.tick()  # no presence yet: the look is sent
    assert FADE_BACK in fake_ha.calls and not engine.applied.get("noted")
    engine.exec.forget_lutron_fades()
    t["presence"] = block
    engine.store.put("template", "standard_day", t)
    _freeze(engine, NINE + timedelta(minutes=30))
    await engine.tick()  # switched on: the lights are on, nobody is on the sensors
    assert engine.presence.state == "in_use" and engine.hold.active and not engine.hold.timed
    fake_ha.calls.clear()
    await _resume(engine)
    await engine.tick()
    await _settle()
    assert not engine.hold.active and fake_ha.calls.count(FADE_BACK) == 1
    assert _logged(engine, RESUMED) == [RESUMED]


async def test_resume_in_a_dry_run_only_logs(engine, fake_ha):
    await _lit_and_held(engine, fake_ha, None)
    s = engine.settings()
    s.dry_run = True
    engine.save_settings(s)
    await _resume(engine)
    await engine.tick()
    await _settle()
    assert not engine.hold.active and _fades(fake_ha) == []
    assert _logged(engine, RESUMED) == [RESUMED]
    lines = [e["message"] for e in engine.store.recent_log()]
    assert [m for m in lines if m.startswith("DRY RUN — would call lutron_scene_fade.fade_to_scene") and SUNNY in m]


async def test_the_fade_back_is_not_a_change_by_hand(engine, fake_ha):
    """The look's LED lighting as the fade back lands, and the lights' reports along the way, begin no new hold."""
    await _lit_and_held(engine, fake_ha, None)
    await _resume(engine)
    await engine.tick()
    await _settle()
    assert FADE_BACK in fake_ha.calls
    assert "switch.led_day_sunny" in engine.expected_leds  # expected for as long as the fade
    for level in (60, 120, 200):
        await fake_ha.fire("light.bar", "on", brightness=level)
    await fake_ha.fire("switch.led_day_sunny", "on")  # the look lands
    await engine.tick()
    await _settle()
    assert not engine.hold.active and not _logged(engine, "holding until")[1:]
    assert fake_ha.calls.count(FADE_BACK) == 1


# ----------------------------------------------------------------------------- what is not a person's Resume
async def test_a_hold_that_ends_at_the_next_chapter_is_as_before(engine, fake_ha):
    await _lit_and_held(engine, fake_ha, None)
    when = NINE.replace(hour=11, minute=46)  # Daytime Meal
    _freeze(engine, when)
    await engine.tick()
    await _settle()
    assert not engine.hold.active and _logged(engine, "Manual hold released at chapter change")
    assert engine.applied["chapter_id"] == "meal_lunch"
    assert _touching(fake_ha, SUNNY) == []  # no extra send beyond the next chapter's own
    assert not _logged(engine, "fading back")


async def test_a_timed_hold_running_out_is_as_before(engine, fake_ha):
    """A timed hold's own timeout keeps its own words, and fades back once (`test_hold_for.py` has the rest)."""
    await _lit_and_held(engine, fake_ha, 30)
    _freeze(engine, NINE + timedelta(minutes=31))
    await engine.tick()
    await engine.tick()
    await _settle()
    assert fake_ha.calls.count(FADE_BACK) == 1
    assert [e["why"] for e in _journal(engine, "hold_released")] == ["timeout"]
    assert not _logged(engine, "Resumed")


async def test_a_release_by_code_is_not_a_resume(engine, fake_ha):
    """`release_hold` itself is unchanged: only the two places a person resumes fade back."""
    await _lit_and_held(engine, fake_ha, None)
    engine.release_hold("released from Home Assistant", "resume")
    await engine.tick()
    await _settle()
    assert not engine.hold.active and _fades(fake_ha) == []


async def test_resume_with_no_hold_sends_nothing(engine, fake_ha):
    await _lit_and_held(engine, fake_ha, None)
    engine.release_hold("released by manual apply", "other")
    await engine.tick()
    fake_ha.calls.clear()
    said = len(engine.events)
    await _resume(engine)
    await engine.tick()
    await _settle()
    assert _fades(fake_ha) == []
    assert not [e for e in engine.events[said:] if e.get("type") == "log" and "Manual hold" in e["entry"]["message"]]


async def test_resume_pressed_twice_fades_back_once(engine, fake_ha):
    await _lit_and_held(engine, fake_ha, None)
    await _resume(engine)
    await _resume(engine)  # the second finds no hold: it changes nothing
    await engine.tick()
    await engine.tick()
    await _settle()
    assert fake_ha.calls.count(FADE_BACK) == 1


async def test_a_hold_begun_again_before_the_tick_stands(engine, fake_ha):
    """Resume, then the lights changed by hand again before the tick: the new hold stands, and nothing fades back, then or
    when it ends at the next chapter."""
    await _lit_and_held(engine, fake_ha, None)
    await _resume(engine)
    engine._begin_hold("The lights were changed by hand")
    await engine.tick()
    await _settle()
    assert engine.hold.active and _fades(fake_ha) == [] and not _logged(engine, "Resumed")
    _freeze(engine, NINE.replace(hour=11, minute=46))
    await engine.tick()
    await _settle()
    assert not engine.hold.active and _touching(fake_ha, SUNNY) == [] and not _logged(engine, "Resumed")


async def test_a_look_applied_by_hand_after_resume_stands(engine, fake_ha):
    """Resume, then a look picked by hand before the tick: what follows is what follows a look picked by hand today; no fade
    back is sent over it."""
    await _lit_and_held(engine, fake_ha, None)
    await _resume(engine)
    assert await engine.handle_command({"command": "apply", "chapter_id": "daytime_am", "variant_key": "cloudy"})
    await engine.tick()
    await engine.tick()
    await _settle()
    assert _logged(engine, "Manual apply 'Daytime' · Cloudy")
    assert not _logged(engine, "Resumed")


async def test_resume_as_the_next_chapter_starts_sends_only_its_look(engine, fake_ha):
    await _lit_and_held(engine, fake_ha, None)
    _freeze(engine, NINE.replace(hour=11, minute=45, second=59))
    await _resume(engine)
    _freeze(engine, NINE.replace(hour=11, minute=46))  # the tick after it finds Daytime Meal begun
    await engine.tick()
    await _settle()
    assert engine.applied["chapter_id"] == "meal_lunch" and _logged(engine, "Entering 'Daytime Meal'")
    assert _touching(fake_ha, SUNNY) == [] and not _logged(engine, "Resumed")


# ----------------------------------------------------------------------------- Home Assistant away, a restart
async def test_resume_while_home_assistant_is_away_fades_back_once_it_is_back(engine, fake_ha):
    """Resume from the panel while Home Assistant is not answering: the hold ends at once, and the fade back waits for a
    tick that can send it, as a timed hold's does."""
    await _lit_and_held(engine, fake_ha, None)
    fake_ha.connected.clear()
    engine._on_connection(False)
    app = FastAPI()
    app.include_router(build_router(engine))
    assert TestClient(app).post("/api/engine/hold/release").json() == {"ok": True}
    await engine.tick()
    assert not engine.hold.active and _fades(fake_ha) == []
    fake_ha.connected.set()
    engine._on_connection(True)
    await engine.tick()
    await engine.tick()
    await _settle()
    assert fake_ha.calls.count(FADE_BACK) == 1


async def test_a_restart_between_resume_and_the_tick_leaves_the_lights(engine, fake_ha, store, tmp_path):
    """The fade back asked for is kept in memory only: a restart before the next tick loses it. The hold stays released and
    the lights stay as they are, as Resume left them before."""
    await _lit_and_held(engine, fake_ha, None)
    await _resume(engine)
    again = make_engine(store, fake_ha, tmp_path)
    _freeze(again, NINE + timedelta(minutes=1))
    await again.tick()
    await again.tick()
    await _settle()
    assert not again.hold.active and _fades(fake_ha) == []


# ----------------------------------------------------------------------------- which look: carried, after midnight, the default
async def test_resume_on_a_chapter_carried_from_yesterday_fades_back_to_its_look(engine, fake_ha):
    _configure(engine, fake_ha)
    ends._template(engine, _ch("morning", clock("07:00")), _ch("overnight", clock("23:30"), "day_cloudy"))
    assert CLOUDY in await _tick(engine, at(23, 35))
    await _tick(engine, at(0, 30, day=23))
    assert engine.last_status.carry_over.chapter_id == "overnight"
    engine._begin_hold("The lights were changed by hand")
    await _resume(engine)
    calls = await _tick(engine, at(0, 35, day=23))
    assert CLOUDY in calls
    assert (engine.applied["chapter_id"], engine.applied["date"]) == ("overnight", D)  # dated as it is: yesterday's
    assert _logged(engine, "Resumed: fading back to 'Overnight'")


async def test_resume_on_a_chapter_after_midnight_fades_back_to_its_look(engine, fake_ha):
    _night(engine, fake_ha)
    fake_ha.lutron_scenes = {"scene.late": ["light.bar"]}
    await _tick(engine, at(23, 35))
    assert LATE_FADE in await _tick(engine, at(1, 0, day=23))
    _freeze(engine, at(1, 10, day=23))
    engine._begin_hold("The lights were changed by hand")
    await _resume(engine)
    calls = await _tick(engine, at(1, 15, day=23))
    assert calls.count(LATE_FADE) == 1
    assert (engine.applied["chapter_id"], engine.applied["date"]) == ("late", D)  # of its own day
    assert _logged(engine, "Resumed: fading back to 'Late'")


async def test_resume_under_the_default_fades_back_to_the_defaults_look(engine, fake_ha):
    await _evening_then_night(engine, fake_ha)
    _freeze(engine, at(23, 10))
    engine._begin_hold("The lights were changed by hand")
    await _resume(engine)
    calls = await _tick(engine, at(23, 15))
    assert CLOUDY in calls
    assert engine.applied["chapter_id"] == "default:night"
    assert _logged(engine, "Resumed: fading back to 'Night'")


async def test_resume_with_nothing_running_sends_nothing(engine, fake_ha):
    _configure(engine, fake_ha)
    ends._template(engine, _ch("day", clock("08:00"), end=clock("12:00")), _ch("evening", clock("18:00"), "evening_dark"))
    await _tick(engine, at(9, 0))
    await _tick(engine, at(12, 5))
    _freeze(engine, at(13, 0))
    engine._begin_hold("The lights were changed by hand")
    await _resume(engine)
    assert await _tick(engine, at(13, 15)) == []
    assert not engine.hold.active and not _logged(engine, "Resumed")


# ----------------------------------------------------------------------------- storylines
async def test_resume_on_one_storyline_leaves_the_other(engine, store, fake_ha, tmp_path):
    await _lit_and_held(engine, fake_ha, None)
    ext = _storyline(store, fake_ha, tmp_path)
    _freeze(ext, NINE)
    await ext.tick()
    ext._begin_hold("The lights were changed by hand")
    fake_ha.calls.clear()
    await _resume(ext)
    await ext.tick()
    await engine.tick()
    await _settle()
    assert [c for c in fake_ha.calls if "scene.x_night" in str(c)]
    assert _touching(fake_ha, SUNNY) == []
    assert engine.hold.active and not ext.hold.active
