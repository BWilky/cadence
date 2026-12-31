"""After a restart Cadence watches the look that is on: the keypad LEDs of the look it had applied, lit when it comes back,
are its own again, as if it had just seen them land. So a light switched off by hand just after an update is noticed,
where before nothing was until the next look was sent."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

import pytest

from cadence.engine import hands
from cadence.engine.by_hand import put_back
from cadence.engine.engine import KIND_SCENE
from cadence.models import CadenceScene, SceneLink
from cadence.store import KIND_RUNTIME

from .conftest import make_engine
from .test_engine import TZ, _freeze
from .test_hand_changes import EVENING_LED, FAN, HALL, NINE, SUNNY, SUNNY_LED, _look_up, _said, _settle, _switch
from .test_presence import _fading
from .test_presence import _setup as _occupied_only

SETTLE = 0.03  # the judging's wait, in these tests
STILL = 0.25  # the still time before a put-back, in these tests
TEXT = "Hall Pots switched off at a wall control"
MEAL, MEAL_LED = "scene.meal", "switch.led_meal"


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    """Judge after three hundredths of a second, see from the moment the engine connected, and wait a short still time."""
    monkeypatch.setattr(hands, "SETTLE_S", SETTLE)
    monkeypatch.setattr(hands, "BLIND_S", 0)
    monkeypatch.setattr(put_back, "STILL_S", STILL)
    monkeypatch.setattr(put_back, "STILL_MAX_S", 3.0)


async def _judged() -> None:
    await asyncio.sleep(SETTLE + 0.07)
    await _settle()


async def _still() -> None:
    await asyncio.sleep(STILL + 0.12)
    await _settle()


async def _restart(engine, fake_ha, store, tmp_path, when: datetime = NINE + timedelta(minutes=10), *, connect: bool = True):
    """The add-on stops and starts again: the old engine is gone (its listeners with it), the new one reads the store."""
    await engine.stop()
    fake_ha._listeners.clear()
    fake_ha._conn.clear()
    fake_ha._events = {}
    if not connect:
        fake_ha.connected.clear()
    again = make_engine(store, fake_ha, tmp_path, connect=connect)
    _freeze(again, when)
    return again


def _holds(engine) -> list[dict]:
    return [e for e in engine.day_journal.record.events if e["type"] == "hold"]


# ----------------------------------------------------------------------------- the look's own LED going off
async def test_after_a_restart_a_light_switched_off_holds(engine, fake_ha, store, tmp_path):
    await _look_up(engine, fake_ha, "hold")
    again = await _restart(engine, fake_ha, store, tmp_path)
    await again.tick()
    await _settle()
    assert not again.hold.active
    await _switch(fake_ha, HALL, "off")
    await fake_ha.fire(SUNNY_LED, "off")
    assert again.hold.active  # at once, as on a chapter that holds
    await _judged()
    assert again.hold.reason == TEXT  # it names the lights: the look's lights were learned at the restart
    assert _said(again)[-1].startswith(f"{TEXT}: holding until")


async def test_after_a_restart_the_looks_switched_loads_are_watched(engine, fake_ha, store, tmp_path):
    """The look's lights are asked for at the restart, as an apply asks: a switched load changed at once is seen."""
    await _look_up(engine, fake_ha, lights=(HALL, FAN))
    again = await _restart(engine, fake_ha, store, tmp_path)
    await again.tick()
    await _settle()
    assert again.look_watch.lights == {HALL, FAN}
    await _switch(fake_ha, FAN, "off")
    await fake_ha.fire(SUNNY_LED, "off")
    await _judged()
    assert again.hold.reason == "Hall Fan switched off at a wall control"


async def test_after_a_restart_a_wall_change_is_put_back(engine, fake_ha, store, tmp_path):
    await _look_up(engine, fake_ha, "put_back")
    again = await _restart(engine, fake_ha, store, tmp_path)
    await again.tick()
    await _settle()
    fake_ha.calls.clear()
    await _switch(fake_ha, HALL, "off")
    await fake_ha.fire(SUNNY_LED, "off")
    assert not again.hold.active
    await _judged()
    await _still()
    assert fake_ha.calls == [("scene", "turn_on", {"entity_id": SUNNY}, None)]
    assert _said(again) == [f"{TEXT}: put back"] and not again.hold.active


async def test_a_change_before_the_first_tick_after_a_start_is_nobodys(engine, fake_ha, store, tmp_path):
    """Nothing has worked out yet what runs, nor what is still fading in from before: an LED that lights is no press."""
    await _look_up(engine, fake_ha, "hold")
    again = await _restart(engine, fake_ha, store, tmp_path)
    await fake_ha.fire(EVENING_LED, "on")
    await _judged()
    assert not again.hold.active and again.keypad_changes.pending is None and _said(again) == []
    assert again.overlays.why_not() == "Cadence has only just started"
    await fake_ha.fire(EVENING_LED, "off")
    await again.tick()
    await _settle()
    await fake_ha.fire(EVENING_LED, "on")  # and from then on it is one
    assert again.hold.active


# ----------------------------------------------------------------------------- what is not taken
async def test_an_led_that_is_off_is_not_taken(engine, fake_ha, store, tmp_path):
    await _look_up(engine, fake_ha, "carry_on")
    fake_ha.set(SUNNY_LED, "off")  # switched off while Cadence was stopped: nobody can say by whom
    again = await _restart(engine, fake_ha, store, tmp_path)
    await again.tick()
    await _settle()
    assert again.look_watch.active_leds == set() and not again.hold.active and _said(again) == []  # nothing judged for the past
    # Handled as before this change: the look's LED coming on is a keypad change, judged; going off again is not.
    await fake_ha.fire(SUNNY_LED, "on")
    await _judged()
    assert len(_said(again)) == 1 and _said(again)[0].endswith(": carrying on")
    await fake_ha.fire(SUNNY_LED, "off")
    await _judged()
    assert len(_said(again)) == 1 and not again.hold.active


async def test_a_look_only_noted_is_not_taken(engine, fake_ha, store, tmp_path):
    _occupied_only(engine, fake_ha)  # nobody on the sensor: the building is empty, the chapter only noted
    await engine.tick()
    assert engine.only_occupied.record.state == "empty" and engine.look_on.record.get("noted")
    fake_ha.set(SUNNY_LED, "on")
    again = await _restart(engine, fake_ha, store, tmp_path)
    await again.tick()
    await _settle()
    assert again.look_on.record.get("noted") and again.look_watch.active_leds == set()


async def test_a_chapter_that_changed_while_down_is_applied_as_usual(engine, fake_ha, store, tmp_path):
    meal = CadenceScene(**engine.store.get(KIND_SCENE, "meal_sunny"))
    meal.ha_scenes = [SceneLink(entity_id=MEAL, led_entity=MEAL_LED)]
    engine.store.put(KIND_SCENE, "meal_sunny", meal.model_dump())
    fake_ha.set(MEAL_LED, "off")
    await _look_up(engine, fake_ha, "hold")  # Daytime's Sunny, its LED lit
    fake_ha.calls.clear()
    again = await _restart(engine, fake_ha, store, tmp_path, datetime(2026, 9, 22, 12, 0, tzinfo=TZ))  # lunch began at 11:45
    await again.tick()
    await _settle()
    assert again.look_on.record["chapter_id"] == "meal_lunch" and any(MEAL in str(c) for c in fake_ha.calls)
    assert again.look_watch.active_leds == set() and again.look_watch.expected_leds[MEAL_LED][0] == "on"  # Daytime's LED is not the look's
    assert again.look_watch.asked == 1  # the look's lights asked for by the apply alone
    await fake_ha.fire(SUNNY_LED, "off")  # the old look's LED follows its lights out
    await _judged()
    assert not again.hold.active and _said(again) == []


async def test_a_look_no_longer_wanted_is_not_taken(engine, fake_ha, store, tmp_path):
    await _look_up(engine, fake_ha, "hold")  # Daytime's Sunny, its LED lit
    await engine.switch.off()
    again = await _restart(engine, fake_ha, store, tmp_path, datetime(2026, 9, 22, 12, 0, tzinfo=TZ))  # lunch now
    await again.tick()
    await _settle()
    assert again.look_on.record["chapter_id"] == "daytime_am"  # Cadence is off: nothing was sent
    assert again.look_watch.active_leds == set() and again.look_watch.asked == 0


# ----------------------------------------------------------------------------- what taking does and does not do
async def test_nothing_is_sent_or_said_by_taking_the_leds(engine, fake_ha, store, tmp_path):
    await _look_up(engine, fake_ha, "put_back")
    journal = len(engine.day_journal.record.events)
    fake_ha.calls.clear()
    again = await _restart(engine, fake_ha, store, tmp_path)
    logged = len(again.store.recent_log())
    await again.tick()
    await _settle()
    await asyncio.sleep(STILL)
    assert again.look_watch.active_leds == {SUNNY_LED}
    assert fake_ha.calls == [] and len(again.store.recent_log()) == logged and _said(again) == []
    assert not again.hold.active and not _holds(again) and len(again.day_journal.record.events) <= journal + 1  # (the start's own `state`)
    assert again.put_back.wait is None and again.keypad_changes.pending is None


async def test_it_happens_once(engine, fake_ha, store, tmp_path):
    await _look_up(engine, fake_ha, "hold")
    again = await _restart(engine, fake_ha, store, tmp_path)
    await again.tick()
    await _settle()
    assert again.look_watch.active_leds == {SUNNY_LED}
    asked = again.look_watch.asked
    again.look_watch.active_leds.clear()  # (to see whether anything takes it again)
    await again.tick()
    fake_ha.connected.clear()
    again.on_connection(False)
    fake_ha.connected.set()
    again.on_connection(True)
    await again.tick()
    await _settle()
    assert again.look_watch.active_leds == set() and again.look_watch.asked == asked


async def test_it_waits_for_home_assistant(engine, fake_ha, store, tmp_path):
    """The first tick after a start runs before Home Assistant has connected: the LEDs are taken on the first that has."""
    await _look_up(engine, fake_ha, "hold")
    again = await _restart(engine, fake_ha, store, tmp_path, connect=False)
    await again.tick()
    assert again.look_watch.active_leds == set()
    fake_ha.connected.set()
    again.on_connection(True)
    await again.tick()
    await _settle()
    assert again.look_watch.active_leds == {SUNNY_LED}


async def test_a_chapter_that_keeps_its_look_is_watched_whatever_its_conditions_pick_now(engine, fake_ha, store, tmp_path):
    """On a chapter that does not change look while it runs, the recorded look stays on all chapter: it is the look on."""
    s = engine.settings()
    s.sky.smooth_minutes = 0
    s.sky.min_stay_minutes = 0
    engine.save_settings(s)
    await _look_up(engine, fake_ha, "hold", reevaluate=False)  # Daytime's Sunny, its LED lit
    fake_ha.set("sensor.lux", "100")  # the sky now picks Cloudy
    fake_ha.calls.clear()
    again = await _restart(engine, fake_ha, store, tmp_path, NINE + timedelta(minutes=20))
    await again.tick()
    await _settle()
    assert again.last_status.variant["key"] == "cloudy" and again.look_on.record["variant_key"] == "sunny"
    assert fake_ha.calls == [] and again.look_watch.active_leds == {SUNNY_LED}
    await _switch(fake_ha, HALL, "off")
    await fake_ha.fire(SUNNY_LED, "off")
    await _judged()
    assert again.hold.active and again.hold.reason == TEXT


async def test_an_led_not_known_yet_is_waited_for(engine, fake_ha, store, tmp_path):
    """After a host reboot the Lutron integration may still be loading when Cadence connects: its LEDs read unavailable."""
    await _look_up(engine, fake_ha, "hold")
    fake_ha.set(SUNNY_LED, "unavailable")
    fake_ha.calls.clear()
    again = await _restart(engine, fake_ha, store, tmp_path)
    await again.tick()
    await again.tick()
    assert again.look_watch.active_leds == set() and again.look_watch.unwatched
    await fake_ha.fire(SUNNY_LED, "on")  # the integration has loaded
    await again.tick()
    await _settle()
    assert again.look_watch.active_leds == {SUNNY_LED} and not again.look_watch.unwatched and fake_ha.calls == []
    await _switch(fake_ha, HALL, "off")
    await fake_ha.fire(SUNNY_LED, "off")
    assert again.hold.active


async def test_a_look_sent_while_waiting_ends_the_wait(engine, fake_ha, store, tmp_path):
    await _look_up(engine, fake_ha, "hold")
    fake_ha.set(SUNNY_LED, "unavailable")
    again = await _restart(engine, fake_ha, store, tmp_path)
    await again.tick()
    assert again.look_watch.unwatched
    assert await again.by_request.look("daytime_am", "sunny")  # Re-apply: the look is sent, its LED expected to light
    assert not again.look_watch.unwatched and again.look_watch.expected_leds[SUNNY_LED][0] == "on"
    await fake_ha.fire(SUNNY_LED, "on")  # (from unavailable: no change to judge, nor a landing)
    await again.tick()
    await _settle()
    assert again.look_watch.active_leds == set()  # nothing taken up after the look was sent


async def test_a_tick_that_began_before_the_connection_takes_nothing(engine, fake_ha, store, tmp_path):
    """Home Assistant connects while the first tick is under way: that tick began with no states, and the next takes."""
    await _look_up(engine, fake_ha, "hold")
    again = await _restart(engine, fake_ha, store, tmp_path, connect=False)
    refresh = again.calendars.refresh

    async def connecting(day):
        fake_ha.connected.set()
        again.on_connection(True)
        await refresh(day)

    again.calendars.refresh = connecting  # type: ignore[method-assign]
    await again.tick()
    assert fake_ha.connected.is_set() and again.look_watch.active_leds == set()
    again.calendars.refresh = refresh  # type: ignore[method-assign]
    await again.tick()
    await _settle()
    assert again.look_watch.active_leds == {SUNNY_LED}


async def test_an_empty_building_still_judges_nothing(engine, fake_ha, store, tmp_path):
    await _fading(engine, fake_ha)  # someone left: the look that was sent is fading off
    fake_ha.set(SUNNY_LED, "on")
    again = await _restart(engine, fake_ha, store, tmp_path, NINE + timedelta(minutes=62))
    await again.tick()
    await _settle()
    assert again.only_occupied.record.state != "in_use" and SUNNY_LED in again.look_watch.active_leds  # taken, as if it had just landed
    await fake_ha.fire(SUNNY_LED, "off")
    await _judged()
    assert not again.hold.active and _said(again) == []


async def test_a_hold_across_the_restart_is_kept(engine, fake_ha, store, tmp_path):
    await _look_up(engine, fake_ha, "hold")
    await fake_ha.fire(EVENING_LED, "on")  # another scene pressed: a hold; the look's own LED stays lit
    await _judged()
    assert engine.hold.active
    hold = engine.hold.record.model_dump()
    said = _said(engine)
    again = await _restart(engine, fake_ha, store, tmp_path)
    await again.tick()
    await _settle()
    assert again.hold.record.model_dump() == hold and again.look_watch.active_leds == {SUNNY_LED}
    await _switch(fake_ha, HALL, "off")
    await fake_ha.fire(SUNNY_LED, "off")  # a change while it holds is not judged
    await _judged()
    assert again.hold.record.model_dump() == hold and _said(again) == said
    assert store.get(KIND_RUNTIME, "state")["hold"] == hold
