"""A switch into a template that runs only when occupied, when it waits for the sensors: templates that share chapter
ids (one made with Duplicate), the three ways the lights can be on with a hold pending, and someone seen afterwards."""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest

from cadence.engine.engine import KIND_PLAN, KIND_TEMPLATE, Engine
from cadence.models import DayPlan, MusicAction, PresenceRuntime
from cadence.services import commands

from .test_engine import _freeze
from .test_template_command import DAY, NINE, OCC, _on_a_chosen_day, _outcome, _templates, _vacant_mode

MOTION = "binary_sensor.motion"
HALL = [MusicAction(kind="play_playlist", entity_id="media_player.hall", media_content_id="spotify:playlist:A")]


def _scenes(fake_ha) -> list[str]:
    return [c[2]["entity_id"] for c in fake_ha.calls if c[0] == "scene"]


def _music(fake_ha) -> list[tuple]:
    return [c for c in fake_ha.calls if c[0] == "media_player"]


async def _settle():
    for _ in range(5):
        await asyncio.sleep(0)


def _to_default(**kw) -> dict:
    """Switch today to the default template, which runs only when occupied."""
    return {"command": "template", "template_id": "default", "fade_minutes": 0, **kw}


def _motion_looks(engine, *, same_ids: bool) -> None:
    """The Daytime chapter of both templates may switch mid-chapter and has a look for motion (each template its own)."""
    for tid, lit in (("occupied", "occ_day"), ("standard_day", "day_sunny")):
        t = engine.store.get(KIND_TEMPLATE, tid)
        for c in t["chapters"]:
            if c["id"] == ("daytime_am" if same_ids or tid == "standard_day" else "daytime_am_o"):
                c["reevaluate"] = True
                c["variants"] = [
                    {"key": "motion", "label": "Motion", "when": {"motion": True}, "scene_ids": [lit]},
                    {"key": "plain", "label": "Plain", "when": {}, "scene_ids": ["day_cloudy"]},
                ]
        engine.store.put(KIND_TEMPLATE, tid, t)


def _both_occupied_only(engine) -> None:
    """Make "Occupied Day" run only when occupied too, with the default's settings."""
    t = engine.store.get(KIND_TEMPLATE, "occupied")
    t["presence"] = engine.store.get(KIND_TEMPLATE, "standard_day")["presence"]
    engine.store.put(KIND_TEMPLATE, "occupied", t)


# ----------------------------------------------------------------------------- templates that share chapter ids
@pytest.mark.parametrize("same_ids", [True, False])
async def test_the_hold_a_waiting_switch_began_does_not_time_out(engine, fake_ha, same_ids):
    """The hold begun on lights found on is not a change by hand: it is never timed, so it cannot run out before the
    quiet time and send a look into a building nobody was seen in. (A timed hold: `test_hold_for`.) Every chapter holds
    for 30 minutes after a change by hand, so a hold taken for one would end before the quiet time does."""
    _templates(engine, fake_ha, same_ids=same_ids)
    _vacant_mode(engine, fake_ha)  # the default runs only when occupied, with a quiet time of 60 minutes
    _motion_looks(engine, same_ids=same_ids)
    for tid in ("occupied", "standard_day"):
        t = engine.store.get(KIND_TEMPLATE, tid)
        for c in t["chapters"]:
            c.update(on_hand_change="hold_for", hold_minutes=30)
        engine.store.put(KIND_TEMPLATE, tid, t)
    fake_ha.set("switch.led_all_off", "off")  # lights on
    engine.store.put(KIND_PLAN, "2026-09-22", DayPlan(date="2026-09-22", template_id="occupied").model_dump())
    await engine.tick()
    fake_ha.calls.clear()
    assert await commands.handle(engine, _to_default())
    assert _outcome(engine) == "quiet" and engine.hold.active
    _freeze(engine, NINE + timedelta(minutes=31))  # nobody has ever been on the sensor
    await engine.tick()
    await engine.tick()
    assert engine.hold.active and not engine.hold.timed and engine.only_occupied.record.state == "in_use"
    assert _scenes(fake_ha) == []


@pytest.mark.parametrize("same_ids", [True, False])
async def test_the_first_person_into_an_empty_building_gets_the_new_templates_music(engine, fake_ha, same_ids):
    _templates(engine, fake_ha, same_ids=same_ids, music=HALL)  # the default's Daytime has music, Occupied Day's none
    _vacant_mode(engine, fake_ha)  # dark and empty
    engine.store.put(KIND_PLAN, "2026-09-22", DayPlan(date="2026-09-22", template_id="occupied").model_dump())
    await engine.tick()
    await _settle()
    fake_ha.calls.clear()
    assert await commands.handle(engine, _to_default())
    assert _outcome(engine) == "empty" and fake_ha.calls == []
    await fake_ha.fire(MOTION, "on")
    await engine.tick()
    await _settle()
    assert _scenes(fake_ha) == ["scene.day_sunny"] and _music(fake_ha)


async def test_music_keep_leaves_the_music_for_the_first_person_in(engine, fake_ha):
    _templates(engine, fake_ha, music=HALL)
    _vacant_mode(engine, fake_ha)
    engine.store.put(KIND_PLAN, "2026-09-22", DayPlan(date="2026-09-22", template_id="occupied").model_dump())
    await engine.tick()
    await _settle()
    fake_ha.calls.clear()
    assert await commands.handle(engine, _to_default(music="keep"))
    assert _outcome(engine) == "empty"
    await fake_ha.fire(MOTION, "on")
    await engine.tick()
    await _settle()
    assert _scenes(fake_ha) == ["scene.day_sunny"] and _music(fake_ha) == []


# ----------------------------------------------------------------------------- the other two ways to "quiet"
async def test_a_light_switched_on_by_hand_on_the_switchs_tick_keeps_its_hold(engine, fake_ha):
    _templates(engine, fake_ha)
    _vacant_mode(engine, fake_ha)
    _both_occupied_only(engine)
    await engine.tick()  # today runs the default, only when occupied: empty, dark
    assert engine.only_occupied.record.state == "empty" and engine.only_occupied.record.led_confirmed
    fake_ha.calls.clear()
    fake_ha.set("switch.led_all_off", "off")  # someone switched a light on at the wall, just before the switch
    assert await commands.handle(engine, {"command": "template", "template_id": "occupied", "fade_minutes": 0})
    assert _outcome(engine) == "quiet"
    assert fake_ha.calls == [] and engine.hold.active and engine.only_occupied.record.state == "in_use"
    assert engine.look_on.record["noted"] and engine.look_on.record["music"]["key"] is None
    assert "by hand" in engine.last_command["message"] and "new look" not in engine.last_command["message"]
    # Their lights are theirs: being seen afterwards does not replace them.
    _freeze(engine, NINE + timedelta(minutes=10))
    await fake_ha.fire(MOTION, "on")
    await engine.tick()
    assert fake_ha.calls == [] and engine.hold.active


async def test_a_light_touched_during_the_fade_off_on_the_switchs_tick_keeps_its_hold(engine, fake_ha):
    _templates(engine, fake_ha)
    _vacant_mode(engine, fake_ha)
    _both_occupied_only(engine)
    fake_ha.set("switch.led_all_off", "off")
    fake_ha.lutron_scenes = {"scene.all_off": ["light.bar"]}
    fake_ha.set("light.bar", "on", brightness=200)
    await fake_ha.fire(MOTION, "on")
    await engine.tick()
    await fake_ha.fire(MOTION, "off")
    _freeze(engine, NINE + timedelta(minutes=61))
    await engine.tick()
    assert engine.only_occupied.record.state == "fading_off"
    touched = NINE + timedelta(minutes=65)
    _freeze(engine, touched)
    await fake_ha.emit_event("lutron_scene_fade_released", {"job_id": 1, "entity_id": "light.bar", "reason": "override"})
    _freeze(engine, touched + timedelta(seconds=3))
    fake_ha.calls.clear()
    assert await commands.handle(engine, {"command": "template", "template_id": "occupied", "fade_minutes": 0})
    assert _outcome(engine) == "quiet"
    assert engine.hold.active and engine.only_occupied.record.state == "in_use"
    assert OCC not in fake_ha.calls and DAY not in fake_ha.calls
    assert engine.look_on.record["noted"] and engine.look_on.record["music"]["key"] is None
    assert "by hand" in engine.last_command["message"] and "new look" not in engine.last_command["message"]


# ----------------------------------------------------------------------------- someone seen after "quiet"
async def _quiet_switch(engine, fake_ha):
    """Lights on, nobody on the sensor: today switched to the default, which runs only when occupied."""
    await _on_a_chosen_day(engine, fake_ha, lights_on=True)
    assert await commands.handle(engine, _to_default())
    assert _outcome(engine) == "quiet" and engine.hold.active and fake_ha.calls == []
    m = engine.last_command["message"]
    assert "fade off after the quiet time" in m and "new look" in m


async def test_someone_seen_after_a_quiet_switch_gets_the_new_look_at_once(engine, fake_ha):
    await _quiet_switch(engine, fake_ha)
    _freeze(engine, NINE + timedelta(minutes=10))
    await fake_ha.fire(MOTION, "on")
    await engine.tick()
    assert fake_ha.calls == [DAY] and not engine.hold.active and engine.only_occupied.record.state == "in_use"
    assert not engine.only_occupied.record.awaits_arrival
    _freeze(engine, NINE + timedelta(minutes=90))  # still there
    await engine.tick()
    assert fake_ha.calls == [DAY]


async def test_the_first_person_in_after_a_quiet_switch_gets_its_music(engine, fake_ha):
    _templates(engine, fake_ha, music=HALL)
    _vacant_mode(engine, fake_ha)
    fake_ha.set("switch.led_all_off", "off")
    engine.store.put(KIND_PLAN, "2026-09-22", DayPlan(date="2026-09-22", template_id="occupied").model_dump())
    await engine.tick()
    await _settle()
    fake_ha.calls.clear()
    assert await commands.handle(engine, _to_default())
    assert _outcome(engine) == "quiet"
    _freeze(engine, NINE + timedelta(minutes=10))
    await fake_ha.fire(MOTION, "on")
    await engine.tick()
    await _settle()
    assert _scenes(fake_ha) == ["scene.day_sunny"] and _music(fake_ha)


async def test_nobody_seen_after_a_quiet_switch_still_fades_off(engine, fake_ha):
    await _quiet_switch(engine, fake_ha)
    _freeze(engine, NINE + timedelta(minutes=30))
    await engine.tick()
    _freeze(engine, NINE + timedelta(minutes=61))
    await engine.tick()
    assert engine.only_occupied.record.state != "in_use" and not engine.only_occupied.record.awaits_arrival
    assert DAY not in fake_ha.calls


async def test_a_restart_between_the_switch_and_the_sighting_still_brings_the_look_up(engine, fake_ha, store):
    await _quiet_switch(engine, fake_ha)
    again = Engine(fake_ha, store, engine.opts, lambda e: None)  # type: ignore[arg-type]
    again._on_connection(True)
    assert again.only_occupied.record.awaits_arrival and again.hold.active
    _freeze(again, NINE + timedelta(minutes=10))
    fake_ha.set(MOTION, "on")
    await again.tick()
    assert fake_ha.calls == [DAY] and not again.hold.active


async def test_a_light_touched_by_hand_after_the_switch_keeps_its_hold(engine, fake_ha):
    await _quiet_switch(engine, fake_ha)
    _freeze(engine, NINE + timedelta(minutes=5))
    await fake_ha.fire("switch.led_evening", "on")  # someone pressed a keypad button
    assert not engine.only_occupied.record.awaits_arrival
    _freeze(engine, NINE + timedelta(minutes=10))
    await fake_ha.fire(MOTION, "on")
    await engine.tick()
    assert fake_ha.calls == [] and engine.hold.active


async def test_a_later_switch_settles_it(engine, fake_ha):
    await _quiet_switch(engine, fake_ha)
    assert await commands.handle(engine, _to_default(when="next_chapter"))
    assert not engine.only_occupied.record.awaits_arrival


def test_a_stored_presence_record_without_the_flag_loads():
    p = PresenceRuntime(state="in_use", since=NINE.isoformat(), last_activity=NINE.isoformat())
    assert p.awaits_arrival is False
