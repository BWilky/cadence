"""Resume puts the lights back: a person releasing a manual hold (the `resume` command from Home Assistant and the cards,
and **Resume automation now** on the Now page) has the running chapter's look put back at once, as a look applied by hand
is, by the path a timed hold takes when its minutes are up (`test_hold_for.py`), with that path's limits; the timed hold's
own fade back keeps the chapter's fade. Every other way a hold ends is as before."""

from __future__ import annotations

import asyncio
import time
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cadence.api.routes import build_router
from cadence.engine.by_hand import hands
from cadence.engine.engine import KIND_SCENE
from cadence.models import CadenceScene, SceneLink
from cadence.services import commands

from . import test_chapter_ends as ends
from .conftest import make_engine, quick_lamp_checks
from .test_after_midnight import LATE_FADE, _night
from .test_chapter_ends import CLOUDY, D, _ch, _journal, _tick, at, clock
from .test_default_chapter import _evening_then_night, _grounds, _lamps
from .test_engine import _configure, _freeze
from .test_hands import _hear, call
from .test_hold_for import FADE_BACK, SUNNY, _by_hand, _chapter, _lit_and_held, _logged, _settle, _touching
from .test_lamps_engine import CT
from .test_lamps_presence import START
from .test_lamps_presence import _setup as _lamps_setup
from .test_presence import NINE, SENSOR, _setup
from .test_storylines import _storyline

RESUMED = "Resumed: back to 'Daytime' · Sunny"
AT_ONCE = ("scene", "turn_on", {"entity_id": SUNNY}, None)  # Daytime's look at once: the keypad scene pressed, no fade


LATE_AT_ONCE = ("scene", "turn_on", {"entity_id": "scene.late"}, None)
X_NIGHT = ("scene", "turn_on", {"entity_id": "scene.x_night"}, None)  # the other storyline's look
MEAL_FADE = ("lutron_scene_fade", "fade_to_scene", None, {"scene": "scene.meal_sunny", "duration": 1200})  # Daytime Meal's own 20 minutes
EVENING = "scene.evening"
EVENING_LED = "switch.led_evening"
EVENING_AT_ONCE = ("scene", "turn_on", {"entity_id": EVENING}, None)


def _meal_linked(engine, fake_ha) -> None:
    """Daytime Meal's looks get scenes of their own (`scene.meal_*`, a Lutron keypad scene each, with an LED), so that its
    look can be told from Daytime's."""
    for sid in ("meal_sunny", "meal_cloudy", "meal_dark"):
        sc = CadenceScene(**engine.store.get(KIND_SCENE, sid))
        sc.ha_scenes = [SceneLink(entity_id=f"scene.{sid}", led_entity=f"switch.led_{sid}")]
        engine.store.put(KIND_SCENE, sid, sc.model_dump())
        fake_ha.set(f"switch.led_{sid}", "off")
    fake_ha.lutron_scenes = {**fake_ha.lutron_scenes, "scene.meal_sunny": ["light.bar"], "scene.meal_cloudy": ["light.bar"]}


def _expire(engine) -> None:
    """The grace after Cadence's own sends is over (it runs on the real clock)."""
    for k in list(engine.look_watch.expected_leds):
        engine.look_watch.expected_leds[k] = (engine.look_watch.expected_leds[k][0], time.time() - 1)


async def _lit(engine, fake_ha) -> None:
    """Daytime at nine, its look up and landed (its LED lit), with no hold."""
    _configure(engine, fake_ha)
    fake_ha.lutron_scenes = {SUNNY: ["light.bar"], EVENING: ["light.bar"]}
    _freeze(engine, NINE)
    await engine.tick()
    await _settle()
    await fake_ha.fire("switch.led_day_sunny", "on")
    engine.exec.forget_lutron_fades()
    _expire(engine)
    fake_ha.calls.clear()


async def _resume(engine) -> None:
    """A person presses Resume on a card: the `resume` command, as Home Assistant hands it over."""
    assert await commands.handle(engine, {"command": "resume"})


def _fades(fake_ha) -> list:
    """The looks sent: scenes pressed or faded to (not a fade stopped, as a hold does)."""
    return [c for c in fake_ha.calls if (c[0], c[1]) in (("scene", "turn_on"), ("lutron_scene_fade", "fade_to_scene"))]


# ----------------------------------------------------------------------------- the look put back
async def test_resume_puts_the_chapters_look_back_at_once(engine, fake_ha):
    """As on the building: a chapter that holds until the next chapter, its look changed by hand, then Resume a few minutes
    later. The look's scene is sent once, at once (not over Daytime's 20-minute fade, though the hold began during the
    look's own fade in), and no slow fade is under way."""
    await _lit_and_held(engine, fake_ha, None)
    assert engine.hold.active and not engine.hold.timed
    _freeze(engine, NINE + timedelta(minutes=5))
    await _resume(engine)
    assert not engine.hold.active
    await engine.tick()
    await _settle()
    assert fake_ha.calls.count(AT_ONCE) == 1 and FADE_BACK not in fake_ha.calls
    assert _logged(engine, "Manual hold released from Home Assistant")
    assert _logged(engine, RESUMED) == [RESUMED]
    assert [e["why"] for e in _journal(engine, "hold_released")] == ["resume"]  # as before: the cards read it
    assert engine.look_on.record["chapter_id"] == "daytime_am" and engine.look_on.transition is None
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
    assert fake_ha.calls.count(AT_ONCE) == 1
    assert _logged(engine, "Manual hold released from the panel")
    assert _logged(engine, RESUMED) == [RESUMED]
    assert [e["why"] for e in _journal(engine, "hold_released")] == ["resume"]


async def test_resume_does_not_start_the_music_again(engine, fake_ha):
    await _lit_and_held(engine, fake_ha, None, music=True)
    # The chapter's music not settled (as after a template change that kept what played): a look applied as a look change
    # would start it; Resume must not.
    engine.look_on.record["music"] = {**engine.look_on.record["music"], "key": None}
    engine.kept.save()
    await _resume(engine)
    await engine.tick()
    await _settle()
    assert AT_ONCE in fake_ha.calls
    assert not [c for c in fake_ha.calls if c[0] == "media_player"]


async def test_resume_sends_nothing_while_cadence_is_off(engine, fake_ha):
    await _lit_and_held(engine, fake_ha, None)
    await engine.switch.off()
    await engine.tick()
    fake_ha.calls.clear()
    await _resume(engine)
    await engine.tick()
    await _settle()
    assert not engine.hold.active and _fades(fake_ha) == []
    assert not _logged(engine, "Resumed")
    await engine.tick()  # nothing is tried again later, as for a timed hold
    await engine.switch.on()
    await engine.tick()
    await _settle()
    assert _fades(fake_ha) == [AT_ONCE]  # switched on again: the look, once, for the switch


async def test_resume_sends_nothing_into_a_building_fading_off(engine, fake_ha):
    """A day that runs only when occupied: someone changes the look by hand, then everyone leaves; the quiet time runs out
    and the building is fading off when Resume is pressed. The hold ends and nothing of the look is sent."""
    _setup(engine, fake_ha, NINE, led="off", sensor="on")
    await engine.tick()
    engine.exec.forget_lutron_fades()
    await _by_hand(engine, fake_ha)
    await fake_ha.fire(SENSOR, "off")
    await engine.tick()
    assert engine.hold.active and engine.only_occupied.record.state == "in_use"
    _freeze(engine, NINE + timedelta(minutes=61))
    await engine.tick()
    assert engine.only_occupied.record.state == "fading_off"
    fake_ha.calls.clear()
    await _resume(engine)
    await engine.tick()
    await engine.tick()
    assert not engine.hold.active and engine.only_occupied.record.state == "fading_off"
    assert _touching(fake_ha, SUNNY) == []
    assert not _logged(engine, "Resumed")


async def test_resume_sends_nothing_after_a_lamp_switched_on_in_an_empty_building(engine, fake_ha, monkeypatch):
    """The building is empty and dark, the look only noted; a lamp switched on at its own switch brings it into use under a
    hold. Resume: the look was never on, so there is nothing to go back to (as for a timed hold)."""
    quick_lamp_checks(monkeypatch)
    _lamps_setup(engine, fake_ha, [START])
    try:
        await engine.tick()
        assert engine.only_occupied.record.state == "empty" and engine.look_on.record["noted"]
        n = len(fake_ha.calls)
        await fake_ha.fire("light.b", "on", **fake_ha.lamps["light.b"], brightness=255, **CT)
        await engine.tick()
        assert engine.hold.active and engine.only_occupied.record.state == "in_use"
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
    assert engine.only_occupied.record.state == "in_use" and engine.hold.active and engine.look_on.record["noted"]
    await _resume(engine)
    await engine.tick()
    await _settle()
    assert not engine.hold.active and _fades(fake_ha) == [] and not _logged(engine, "Resumed")


async def test_resume_on_lights_found_on_after_the_look_was_sent_puts_it_back(engine, fake_ha):
    """The look was sent before run only when occupied was switched on for the day; it starts with the lights on and nobody
    on the sensors: a hold that is not a change by hand. Resume, pressed by a person: the building is in use and its lights
    are on, and the look recorded was really sent, so it is put back, as for any hold."""
    _setup(engine, fake_ha, led="off")
    t = engine.store.get("template", "standard_day")
    block, t["presence"] = t["presence"], None
    engine.store.put("template", "standard_day", t)
    await engine.tick()  # no presence yet: the look is sent
    assert FADE_BACK in fake_ha.calls and not engine.look_on.record.get("noted")
    engine.exec.forget_lutron_fades()
    t["presence"] = block
    engine.store.put("template", "standard_day", t)
    _freeze(engine, NINE + timedelta(minutes=30))
    await engine.tick()  # switched on: the lights are on, nobody is on the sensors
    assert engine.only_occupied.record.state == "in_use" and engine.hold.active and not engine.hold.timed
    fake_ha.calls.clear()
    await _resume(engine)
    await engine.tick()
    await _settle()
    assert not engine.hold.active and fake_ha.calls.count(AT_ONCE) == 1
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
    assert [m for m in lines if m.startswith("DRY RUN — would call scene.turn_on") and SUNNY in m]


async def test_the_look_put_back_is_not_a_change_by_hand(engine, fake_ha):
    """The look's LED lighting as the look lands, and the lights' reports, begin no new hold."""
    await _lit_and_held(engine, fake_ha, None)
    await _resume(engine)
    await engine.tick()
    await _settle()
    assert AT_ONCE in fake_ha.calls
    assert "switch.led_day_sunny" in engine.look_watch.expected_leds  # expected for the grace (the chapter's fade and a minute)
    for level in (60, 120, 200):
        await fake_ha.fire("light.bar", "on", brightness=level)
    await fake_ha.fire("switch.led_day_sunny", "on")  # the look lands
    await engine.tick()
    await _settle()
    assert not engine.hold.active and not _logged(engine, "holding until")[1:]
    assert fake_ha.calls.count(AT_ONCE) == 1


# ----------------------------------------------------------------------------- what is not a person's Resume
async def test_a_hold_that_ends_at_the_next_chapter_is_as_before(engine, fake_ha):
    await _lit_and_held(engine, fake_ha, None)
    when = NINE.replace(hour=11, minute=46)  # Daytime Meal
    _freeze(engine, when)
    await engine.tick()
    await _settle()
    assert not engine.hold.active and _logged(engine, "Manual hold released at chapter change")
    assert engine.look_on.record["chapter_id"] == "meal_lunch"
    assert _touching(fake_ha, SUNNY) == []  # no extra send beyond the next chapter's own
    assert not _logged(engine, "fading back") and not _logged(engine, "Resumed")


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
    """`Hold.release` itself is unchanged: only the two places a person resumes put the look back."""
    await _lit_and_held(engine, fake_ha, None)
    engine.hold.release("released from Home Assistant", "resume")
    await engine.tick()
    await _settle()
    assert not engine.hold.active and _fades(fake_ha) == []


async def test_resume_with_no_hold_sends_nothing(engine, fake_ha):
    await _lit_and_held(engine, fake_ha, None)
    engine.hold.release("released by manual apply", "other")
    await engine.tick()
    fake_ha.calls.clear()
    said = len(engine.events)
    await _resume(engine)
    await engine.tick()
    await _settle()
    assert _fades(fake_ha) == []
    assert not [e for e in engine.events[said:] if e.get("type") == "log" and "Manual hold" in e["entry"]["message"]]


async def test_resume_pressed_twice_puts_the_look_back_once(engine, fake_ha):
    await _lit_and_held(engine, fake_ha, None)
    await _resume(engine)
    await _resume(engine)  # the second finds no hold: it changes nothing
    await engine.tick()
    await engine.tick()
    await _settle()
    assert fake_ha.calls.count(AT_ONCE) == 1


async def test_a_hold_begun_again_before_the_tick_stands(engine, fake_ha):
    """Resume, then the lights changed by hand again before the tick: the new hold stands, and nothing fades back, then or
    when it ends at the next chapter."""
    await _lit_and_held(engine, fake_ha, None)
    await _resume(engine)
    engine.hold.begin("The lights were changed by hand")
    await engine.tick()
    await _settle()
    assert engine.hold.active and _fades(fake_ha) == [] and not _logged(engine, "Resumed")
    _freeze(engine, NINE.replace(hour=11, minute=46))
    await engine.tick()
    await _settle()
    assert not engine.hold.active and _touching(fake_ha, SUNNY) == [] and not _logged(engine, "Resumed")


async def test_a_look_applied_by_hand_after_resume_stands(engine, fake_ha):
    """Resume, then a look picked by hand before the tick: what follows is what follows a look picked by hand today; Resume's
    look is not sent over it."""
    await _lit_and_held(engine, fake_ha, None)
    await _resume(engine)
    assert await commands.handle(engine, {"command": "apply", "chapter_id": "daytime_am", "variant_key": "cloudy"})
    await engine.tick()
    await engine.tick()
    await _settle()
    assert _logged(engine, "Manual apply 'Daytime' · Cloudy")
    assert not _logged(engine, "Resumed")


async def test_resume_as_the_next_chapter_starts_sends_only_its_look(engine, fake_ha):
    await _lit_and_held(engine, fake_ha, None)
    _meal_linked(engine, fake_ha)
    _freeze(engine, NINE.replace(hour=11, minute=45, second=59))
    await _resume(engine)
    _freeze(engine, NINE.replace(hour=11, minute=46))  # the tick after it finds Daytime Meal begun
    await engine.tick()
    await engine.tick()
    await _settle()
    assert engine.look_on.record["chapter_id"] == "meal_lunch" and _logged(engine, "Entering 'Daytime Meal'")
    assert _touching(fake_ha, SUNNY) == [] and not _logged(engine, "Resumed")
    assert _fades(fake_ha) == [MEAL_FADE]  # the new chapter's look, once, over its own fade


# ----------------------------------------------------------------------------- Home Assistant away, a restart
async def test_resume_while_home_assistant_is_away_puts_the_look_back_once_it_is_back(engine, fake_ha):
    """Resume from the panel while Home Assistant is not connected: the hold ends at once, and the look waits for a tick
    that can send it, as a timed hold's fade back does."""
    await _lit_and_held(engine, fake_ha, None)
    fake_ha.connected.clear()
    engine.on_connection(False)
    app = FastAPI()
    app.include_router(build_router(engine))
    assert TestClient(app).post("/api/engine/hold/release").json() == {"ok": True}
    await engine.tick()
    assert not engine.hold.active and _fades(fake_ha) == []
    fake_ha.connected.set()
    engine.on_connection(True)
    await engine.tick()
    await engine.tick()
    await _settle()
    assert fake_ha.calls.count(AT_ONCE) == 1


async def test_a_restart_between_resume_and_the_tick_leaves_the_lights(engine, fake_ha, store, tmp_path):
    """The look asked for is kept in memory only: a restart before the next tick loses it. The hold stays released and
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
async def test_resume_on_a_chapter_carried_from_yesterday_puts_its_look_back(engine, fake_ha):
    _configure(engine, fake_ha)
    ends._template(engine, _ch("morning", clock("07:00")), _ch("overnight", clock("23:30"), "day_cloudy"))
    assert CLOUDY in await _tick(engine, at(23, 35))
    await _tick(engine, at(0, 30, day=23))
    assert engine.last_status.carry_over.chapter_id == "overnight"
    engine.hold.begin("The lights were changed by hand")
    await _resume(engine)
    calls = await _tick(engine, at(0, 35, day=23))
    assert CLOUDY in calls
    assert (engine.look_on.record["chapter_id"], engine.look_on.record["date"]) == ("overnight", D)  # dated as it is: yesterday's
    assert _logged(engine, "Resumed: back to 'Overnight'")


async def test_resume_on_a_chapter_after_midnight_puts_its_look_back(engine, fake_ha):
    _night(engine, fake_ha)
    fake_ha.lutron_scenes = {"scene.late": ["light.bar"]}
    await _tick(engine, at(23, 35))
    assert LATE_FADE in await _tick(engine, at(1, 0, day=23))
    _freeze(engine, at(1, 10, day=23))
    engine.hold.begin("The lights were changed by hand")
    await _resume(engine)
    calls = await _tick(engine, at(1, 15, day=23))
    assert calls.count(LATE_AT_ONCE) == 1 and LATE_FADE not in calls
    assert (engine.look_on.record["chapter_id"], engine.look_on.record["date"]) == ("late", D)  # of its own day
    assert _logged(engine, "Resumed: back to 'Late'")


async def test_resume_under_the_default_puts_the_defaults_look_back(engine, fake_ha):
    await _evening_then_night(engine, fake_ha)
    _freeze(engine, at(23, 10))
    engine.hold.begin("The lights were changed by hand")
    await _resume(engine)
    calls = await _tick(engine, at(23, 15))
    assert CLOUDY in calls
    assert engine.look_on.record["chapter_id"] == "default:night"
    assert _logged(engine, "Resumed: back to 'Night'")


async def test_resume_with_nothing_running_sends_nothing(engine, fake_ha):
    _configure(engine, fake_ha)
    ends._template(engine, _ch("day", clock("08:00"), end=clock("12:00")), _ch("evening", clock("18:00"), "evening_dark"))
    await _tick(engine, at(9, 0))
    await _tick(engine, at(12, 5))
    _freeze(engine, at(13, 0))
    engine.hold.begin("The lights were changed by hand")
    await _resume(engine)
    assert await _tick(engine, at(13, 15)) == []
    assert not engine.hold.active and not _logged(engine, "Resumed")


# ----------------------------------------------------------------------------- storylines
async def test_resume_on_one_storyline_leaves_the_other(engine, store, fake_ha, tmp_path):
    """The main storyline is lit with no hold, the other held. Resume on the other: the main engine, ticked first, sends
    nothing and asks for nothing (were the request shared by every engine, it would put its own look back here)."""
    await _lit(engine, fake_ha)
    assert not engine.hold.active
    ext = _storyline(store, fake_ha, tmp_path)
    _freeze(ext, NINE)
    await ext.tick()
    ext.hold.begin("The lights were changed by hand")
    fake_ha.calls.clear()
    await _resume(ext)
    assert ext.look_back.resumed and not engine.look_back.resumed
    await engine.tick()
    await _settle()
    assert fake_ha.calls == [] and not engine.look_back.resumed
    await ext.tick()
    await _settle()
    assert _fades(fake_ha) == [X_NIGHT]
    assert _touching(fake_ha, SUNNY) == [] and not engine.look_back.resumed


# ----------------------------------------------------------------------------- the keypads answering
async def test_a_wall_press_then_resume_with_the_keypads_answering(engine, fake_ha):
    """As on the building: another keypad scene pressed at the wall (its LED lights, the look's goes dark) holds; Resume ten
    minutes later puts the look back at once; the keypads answer (the other scene's LED goes dark, the look's lights)
    and nothing of that is a change by hand. Once the look's LED has landed, a real change is one again."""
    await _lit(engine, fake_ha)
    _freeze(engine, NINE + timedelta(minutes=30))
    await fake_ha.fire(EVENING_LED, "on")
    await fake_ha.fire("switch.led_day_sunny", "off")
    await engine.tick()
    assert engine.hold.active
    fake_ha.calls.clear()
    _freeze(engine, NINE + timedelta(minutes=40))
    await _resume(engine)
    await engine.tick()
    await _settle()
    assert _fades(fake_ha) == [AT_ONCE]
    await fake_ha.fire(EVENING_LED, "off")
    await fake_ha.fire("switch.led_day_sunny", "on")
    await engine.tick()
    await _settle()
    assert not engine.hold.active and "switch.led_day_sunny" in engine.look_watch.active_leds
    assert _logged(engine, "holding until") == _logged(engine, "holding until")[:1]  # only the wall press's
    assert _fades(fake_ha) == [AT_ONCE]
    await fake_ha.fire("switch.led_day_sunny", "off")  # someone switches the look off again
    assert engine.hold.active


async def test_the_reports_after_resumes_look_fall_in_the_grace_of_a_look_applied_by_hand(engine, fake_ha):
    """The grace after Resume's look is a look applied by hand's: the chapter's fade and a minute (Daytime: 20 minutes and
    60 seconds), counted from the press. The keypad LEDs and the lights' reports that follow the press inside it are
    Cadence's own and begin no hold."""
    await _lit(engine, fake_ha)
    _freeze(engine, NINE + timedelta(minutes=30))
    await fake_ha.fire(EVENING_LED, "on")
    await fake_ha.fire("switch.led_day_sunny", "off")
    await engine.tick()
    assert engine.hold.active
    fake_ha.calls.clear()
    await _resume(engine)
    await engine.tick()
    await _settle()
    assert _fades(fake_ha) == [AT_ONCE]
    want, until = engine.look_watch.expected_leds["switch.led_day_sunny"]
    assert want == "on" and 1200 < until - time.time() <= 1260
    # the reports, in the order Home Assistant gives them: the press's lights, in the press's own context, then the LEDs
    pressed = next(cid for done, cid in reversed(fake_ha.call_contexts) if done == AT_ONCE)
    own = {"id": pressed, "parent_id": None, "user_id": None}
    await fake_ha.fire("light.bar", "on", context=own, brightness=128)
    await fake_ha.fire(EVENING_LED, "off")
    await fake_ha.fire("switch.led_day_sunny", "on")
    await asyncio.sleep(hands.SETTLE_S + 0.1)
    await engine.tick()
    await _settle()
    assert not engine.hold.active
    assert _logged(engine, "holding until") == _logged(engine, "holding until")[:1]  # only the wall press's
    assert _fades(fake_ha) == [AT_ONCE]
    # the same look applied by hand has the same grace (its LED taken as dark again, so that it is waited for)
    fake_ha.set("switch.led_day_sunny", "off")
    assert await engine.by_request.look("daytime_am", "sunny")
    _, by_hand = engine.look_watch.expected_leds["switch.led_day_sunny"]
    assert abs(by_hand - until) < 5


# ----------------------------------------------------------------------------- timed holds
async def test_resume_on_a_timed_hold_with_minutes_left_puts_the_look_back_once(engine, fake_ha):
    """Resume ten minutes into a 30-minute hold: the look at once; when the hold's minutes would have been up nothing more
    is sent (the hold was ended by the Resume)."""
    await _lit_and_held(engine, fake_ha, 30)
    assert engine.hold.active and engine.hold.timed
    _freeze(engine, NINE + timedelta(minutes=10))
    await _resume(engine)
    await engine.tick()
    await _settle()
    assert _fades(fake_ha) == [AT_ONCE] and not engine.hold.active
    for minutes in (29, 31, 32, 45):
        _freeze(engine, NINE + timedelta(minutes=minutes))
        await engine.tick()
    await _settle()
    assert _fades(fake_ha) == [AT_ONCE]
    assert [e["why"] for e in _journal(engine, "hold_released")] == ["resume"] and not _logged(engine, "Hold over after")


async def test_resume_just_after_a_timed_holds_own_fade_back_sends_nothing(engine, fake_ha):
    """The hold's minutes ran out and its fade back went, over the chapter's fade; a Resume a minute later finds no hold."""
    await _lit_and_held(engine, fake_ha, 5)
    _freeze(engine, NINE + timedelta(minutes=6))
    await engine.tick()
    await _settle()
    assert _fades(fake_ha) == [FADE_BACK]
    _freeze(engine, NINE + timedelta(minutes=7))
    await _resume(engine)
    assert not engine.look_back.resumed
    await engine.tick()
    await engine.tick()
    await _settle()
    assert _fades(fake_ha) == [FADE_BACK]
    assert [e["why"] for e in _journal(engine, "hold_released")] == ["timeout"] and not _logged(engine, "Resumed")


# ----------------------------------------------------------------------------- the next chapter
async def test_resume_one_second_before_the_next_chapter(engine, fake_ha):
    """Resume at 11:44:59, its tick in the same second: Daytime's look at once. At 11:45 Daytime Meal begins: its own look,
    over its own fade. Each once."""
    await _lit_and_held(engine, fake_ha, None)
    _meal_linked(engine, fake_ha)
    _freeze(engine, NINE.replace(hour=11, minute=44, second=59))
    await _resume(engine)
    await engine.tick()
    await _settle()
    assert _fades(fake_ha) == [AT_ONCE]
    _freeze(engine, NINE.replace(hour=11, minute=45))
    await engine.tick()
    await engine.tick()
    await _settle()
    assert _fades(fake_ha) == [AT_ONCE, MEAL_FADE]
    assert engine.look_on.record["chapter_id"] == "meal_lunch" and _logged(engine, RESUMED) == [RESUMED]
    assert [e["why"] for e in _journal(engine, "hold_released")] == ["resume"]


# ----------------------------------------------------------------------------- what the chapter does with a change by hand
async def test_resume_on_a_chapter_that_carries_on_sends_nothing(engine, fake_ha, monkeypatch):
    """A chapter that carries on: a change by hand begins no hold, so Resume has nothing to end and sends nothing."""
    monkeypatch.setattr(hands, "SETTLE_S", 0.03)
    _chapter(engine, on_hand_change="carry_on")
    await _lit_and_held(engine, fake_ha, None)
    await asyncio.sleep(0.1)
    await engine.tick()
    assert not engine.hold.active and _logged(engine, "carrying on")
    fake_ha.calls.clear()
    await _resume(engine)
    assert not engine.look_back.resumed
    await engine.tick()
    await _settle()
    assert _fades(fake_ha) == [] and not _logged(engine, "Resumed")


async def test_resume_on_a_chapter_that_puts_its_lights_back(engine, fake_ha, monkeypatch):
    """A chapter that puts its lights back: a change made through Home Assistant is not put back, it holds. Resume puts the
    look back at once, once, and nothing is put back on top of it."""
    monkeypatch.setattr(hands, "SETTLE_S", 0.03)
    monkeypatch.setattr(hands, "BLIND_S", 0)
    _chapter(engine, on_hand_change="put_back")
    await _lit(engine, fake_ha)
    _freeze(engine, NINE + timedelta(minutes=30))
    await _hear(fake_ha, call("light", "turn_off", "c1", user="u1", entity_id="light.bar"))
    await fake_ha.fire("light.bar", "off", context={"id": "c1", "user_id": "u1", "parent_id": None})
    await fake_ha.fire("switch.led_day_sunny", "off")
    await asyncio.sleep(0.15)
    await _settle()
    await engine.tick()
    assert engine.hold.active
    fake_ha.calls.clear()
    _freeze(engine, NINE + timedelta(minutes=33))
    await _resume(engine)
    await engine.tick()
    await asyncio.sleep(0.2)
    await _settle()
    await engine.tick()
    assert _fades(fake_ha) == [AT_ONCE] and not engine.hold.active
    assert _logged(engine, RESUMED) == [RESUMED]


# ----------------------------------------------------------------------------- lamps
@pytest.mark.usefixtures("slow_checks")
async def test_a_lamp_left_alone_stays_left_across_resume(engine, fake_ha):
    """Evening's look gives its lamps 40%. The door lamp (in a group left alone once changed) and a path lamp are changed by
    hand, and the look's keypad scene too: a hold. Resume puts the look back at once, though Evening has a 20-minute fade:
    the path lamp goes back to its level, the door lamp is left as it was set."""
    _grounds(engine, fake_ha)
    _lamps(engine, "evening", "day_sunny", {"light.a": 40, "light.b": 40})
    fake_ha.lutron_scenes = {SUNNY: ["light.bar"]}
    ends._template(engine, _ch("morning", clock("07:00"), "evening_dark"), _ch("evening", clock("18:00"), "day_sunny"))
    _freeze(engine, at(19, 0))
    await engine.tick()
    await engine.lamps.settle()
    await _settle()
    assert fake_ha.attr("light.a", "brightness") == 102 and fake_ha.attr("light.b", "brightness") == 102
    # (Evening's look came up at once; from now on its fade is 20 minutes)
    ends._template(engine, _ch("morning", clock("07:00"), "evening_dark"), _ch("evening", clock("18:00"), "day_sunny", fade_minutes=20))
    await engine.tick()
    await fake_ha.fire("switch.led_day_sunny", "on")
    _expire(engine)
    await fake_ha.fire("light.a", "on", **{**fake_ha.lamps["light.a"], "brightness": 230}, **CT)
    await fake_ha.fire("light.b", "on", **{**fake_ha.lamps["light.b"], "brightness": 230}, **CT)
    await asyncio.sleep(0.05)
    assert "light.a" in engine.lamps.left
    await fake_ha.fire("switch.led_day_sunny", "off")
    assert engine.hold.active
    await engine.tick()
    fake_ha.calls.clear()
    _freeze(engine, at(19, 5))
    await _resume(engine)
    await engine.tick()
    await engine.lamps.settle()
    await _settle()
    assert _fades(fake_ha) == [AT_ONCE]
    assert [c for c in fake_ha.calls if c[0] in ("light", "switch") and "light.a" in str(c[2])] == []
    assert fake_ha.attr("light.a", "brightness") == 230 and "light.a" in engine.lamps.left
    assert fake_ha.attr("light.b", "brightness") == 102
    assert not [c for c in fake_ha.calls if c[0] == "light" and "transition" in (c[3] or {}) and (c[3] or {})["transition"] > 1]
    assert engine.lamps.fade is None  # at once: no slow lamp fade


# ----------------------------------------------------------------------------- the command event, with a storyline
async def test_the_command_event_with_a_storyline_resumes_that_storyline(engine, store, fake_ha, tmp_path):
    """`cadence_command` with `storyline: exterior` and `command: resume`, as an automation or a card sends it: the other
    storyline's hold ends and its look is put back at once; the main storyline, held too, is left held."""
    await _lit_and_held(engine, fake_ha, None)
    ext = _storyline(store, fake_ha, tmp_path)
    _freeze(ext, NINE)
    await ext.tick()
    ext.hold.begin("The lights were changed by hand")
    fake_ha.calls.clear()
    await fake_ha.emit_event("cadence_command", {"command": "resume", "storyline": "exterior"})
    await asyncio.sleep(0.05)
    await _settle()
    assert ext.look_back.resumed and not ext.hold.active and not engine.look_back.resumed and engine.hold.active
    await engine.tick()
    await ext.tick()
    await _settle()
    assert _fades(fake_ha) == [X_NIGHT]
    assert engine.hold.active and not ext.hold.active and _logged(ext, "Resumed: back to 'Night'")
