"""Lutron keypad scenes are handed to the Lutron Scene Fade integration for the chapter's fade time."""

from __future__ import annotations

import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo

from cadence.engine.engine import KIND_SCENE
from cadence.models import CadenceScene, SceneLink

from .conftest import press
from .test_engine import _configure, _freeze

TZ = ZoneInfo("America/Vancouver")
NINE = datetime(2026, 9, 22, 9, 0, tzinfo=TZ)  # Daytime (08:30, 20 min fade), lux 500 -> sunny
LIGHTS = ["light.bar", "light.lounge"]
FADE = ("lutron_scene_fade", "fade_to_scene", None, {"scene": "scene.day_sunny", "duration": 1200})
PRESS = ("scene", "turn_on", {"entity_id": "scene.day_sunny"}, None)


def _setup(engine, fake_ha, when=NINE):
    _configure(engine, fake_ha)
    fake_ha.lutron_scenes = {"scene.day_sunny": LIGHTS, "scene.day_cloudy": ["light.bar"]}
    _freeze(engine, when)


def _fade_is_over(engine):
    for job in engine.exec.lutron_fades.values():
        job.started -= job.duration + 60


async def _settle(engine):
    while engine.exec._tasks:
        await asyncio.gather(*list(engine.exec._tasks))


async def test_lutron_scene_fades_over_the_chapter_fade(engine, fake_ha):
    _setup(engine, fake_ha)
    await engine.tick()
    assert FADE in fake_ha.calls
    assert PRESS not in fake_ha.calls
    assert engine.look_watch.expected_leds["switch.led_day_sunny"][0] == "on"
    assert [j.scene for j in engine.exec.lutron_fades.values()] == ["scene.day_sunny"]


async def test_finished_fade_lands_on_the_scene(engine, fake_ha):
    _setup(engine, fake_ha)
    await engine.tick()
    _fade_is_over(engine)
    await fake_ha.emit_event("lutron_scene_fade_finished", {"job_id": 1, "scene": "x", "entity_ids": LIGHTS})
    await _settle(engine)
    assert PRESS in fake_ha.calls  # exact levels, and the keypad LED lights
    assert engine.exec.lutron_fades == {}


async def test_finished_early_waits_for_the_last_glide(engine, fake_ha):
    _setup(engine, fake_ha)
    await engine.tick()
    await fake_ha.emit_event("lutron_scene_fade_finished", {"job_id": 1, "scene": "x", "entity_ids": LIGHTS})
    await asyncio.sleep(0.05)
    assert PRESS not in fake_ha.calls  # 20 minutes are not up: the dimmers are still gliding
    for t in list(engine.exec._tasks):
        t.cancel()


async def test_hand_changed_light_is_not_overridden_at_the_end(engine, fake_ha):
    _setup(engine, fake_ha)
    await engine.tick()
    await fake_ha.emit_event("lutron_scene_fade_released", {"job_id": 1, "entity_id": "light.bar", "reason": "override", "scene": "x"})
    _fade_is_over(engine)
    await fake_ha.emit_event("lutron_scene_fade_finished", {"job_id": 1, "scene": "x", "entity_ids": ["light.lounge"]})
    await _settle(engine)
    assert PRESS not in fake_ha.calls
    assert any("changed by hand" in e["message"] for e in engine.store.recent_log())


async def test_other_scenes_and_missing_integration_fire_directly(engine, fake_ha):
    _setup(engine, fake_ha)
    fake_ha.lutron_scenes = {}
    await engine.tick()
    assert PRESS in fake_ha.calls
    assert not [c for c in fake_ha.calls if c[0] == "lutron_scene_fade"]


async def test_lights_already_at_level_fire_directly(engine, fake_ha):
    _setup(engine, fake_ha)
    fake_ha.lutron_at_level = {"scene.day_sunny"}
    await engine.tick()
    assert PRESS in fake_ha.calls
    assert engine.exec.lutron_fades == {}


async def test_setting_off_fires_directly(engine, fake_ha):
    _setup(engine, fake_ha)
    s = engine.settings()
    s.lutron_fade = False
    engine.save_settings(s)
    await engine.tick()
    assert PRESS in fake_ha.calls
    assert FADE not in fake_ha.calls


async def test_short_fade_fires_directly(engine, fake_ha):
    _setup(engine, fake_ha, datetime(2026, 9, 22, 3, 0, tzinfo=TZ))  # Nightlight: a 6-second fade
    sc = CadenceScene(**engine.store.get(KIND_SCENE, "nightlight_quiet"))
    sc.ha_scenes = [SceneLink(entity_id="scene.night")]
    engine.store.put(KIND_SCENE, "nightlight_quiet", sc.model_dump())
    fake_ha.lutron_scenes["scene.night"] = LIGHTS
    await engine.tick()
    assert ("scene", "turn_on", {"entity_id": "scene.night"}, None) in fake_ha.calls
    assert not [c for c in fake_ha.calls if c[0] == "lutron_scene_fade"]


async def test_manual_apply_is_immediate(engine, fake_ha):
    _setup(engine, fake_ha)
    assert await press(engine, "daytime_am", "sunny")
    assert PRESS in fake_ha.calls
    assert FADE not in fake_ha.calls


async def test_new_look_stops_the_running_fade_first(engine, fake_ha):
    _setup(engine, fake_ha)
    await engine.tick()
    _freeze(engine, datetime(2026, 9, 22, 11, 46, tzinfo=TZ))  # Daytime Meal takes over mid-fade
    await engine.tick()
    assert ("lutron_scene_fade", "stop", None, {"entity_id": sorted(LIGHTS)}) in fake_ha.calls
    assert engine.exec.lutron_fades == {}


async def test_manual_hold_stops_the_fade(engine, fake_ha):
    _setup(engine, fake_ha)
    await engine.tick()
    await fake_ha.fire("switch.led_evening", "on")  # someone pressed Evening on a keypad
    assert engine.hold.active
    await _settle(engine)
    assert ("lutron_scene_fade", "stop", None, {"entity_id": sorted(LIGHTS)}) in fake_ha.calls
    await fake_ha.emit_event("lutron_scene_fade_finished", {"job_id": 1, "scene": "x", "entity_ids": LIGHTS})
    await _settle(engine)
    assert PRESS not in fake_ha.calls


async def test_dry_run_logs_the_fade_without_calling(engine, fake_ha):
    _setup(engine, fake_ha)
    s = engine.settings()
    s.dry_run = True
    engine.save_settings(s)
    await engine.tick()
    assert fake_ha.calls == []
    assert any("DRY RUN" in e["message"] and "fade_to_scene" in e["message"] for e in engine.store.recent_log())
    assert engine.exec.lutron_fades == {}


async def test_reconnect_forgets_fades(engine, fake_ha):
    _setup(engine, fake_ha)
    await engine.tick()
    engine.on_connection(True)  # Home Assistant restarted: its fades are gone and job ids start over
    await fake_ha.emit_event("lutron_scene_fade_finished", {"job_id": 1, "scene": "x", "entity_ids": LIGHTS})
    await _settle(engine)
    assert PRESS not in fake_ha.calls
