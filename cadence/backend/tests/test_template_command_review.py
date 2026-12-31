"""The `template` command against the rest of the engine: chapter holds, carry-over, rules, music that is
already playing, run only when occupied. Cases found in review."""

from __future__ import annotations

import asyncio
import copy
from datetime import datetime, timedelta

from cadence.engine.engine import KIND_PLAN, KIND_SCENE, KIND_TEMPLATE
from cadence.models import Chapter, ChapterStart, DayPlan, MusicAction, SceneLink, Template, TemplateRule, Variant
from cadence.services import commands

from .test_engine import TZ, _configure, _freeze, _hold_template
from .test_template_command import NINE, OCC, _outcome, _plan, _running, _swap, _templates, _vacant_mode


def _scene_calls(fake_ha):
    return [c[2]["entity_id"] for c in fake_ha.calls if c[0] == "scene"]


async def _settle():
    for _ in range(5):
        await asyncio.sleep(0)


# 1 ---------------------------------------------------------------- chapter hold ignored
async def test_f1_swap_respects_a_chapter_hold(engine, fake_ha):
    """'late' (20:00) holds 'wind' (22:00) back while the lounge is busy. A swap at 22:30 must bring up
    the new template's 'late', as the tick would, not the held 'wind'."""
    _configure(engine, fake_ha)
    _hold_template(engine)
    t = copy.deepcopy(engine.store.get(KIND_TEMPLATE, "standard_day"))
    t["id"], t["name"] = "occupied", "Occupied Day"
    engine.store.put(KIND_TEMPLATE, "occupied", t)
    fake_ha.set("binary_sensor.lounge", "on")
    _freeze(engine, datetime(2026, 9, 22, 22, 30, tzinfo=TZ))
    await engine.tick()
    assert engine.last_status.chapter["id"] == "late"
    fake_ha.calls.clear()
    assert await commands.handle(engine, _swap(fade_minutes=0))
    after_swap = _scene_calls(fake_ha)
    await engine.tick()
    assert after_swap == ["scene.evening"], after_swap  # 'late' look; 'wind' is scene.day_cloudy
    assert _scene_calls(fake_ha) == ["scene.evening"]


# 2 ---------------------------------------------------------------- before the new template's first chapter
def _late_start_template(engine):
    t = copy.deepcopy(engine.store.get(KIND_TEMPLATE, "standard_day"))
    t["id"], t["name"] = "occupied", "Occupied Day"
    t["chapters"] = [c for c in t["chapters"] if c["id"] in ("daytime_am", "evening")]  # first chapter 08:30
    engine.store.put(KIND_TEMPLATE, "occupied", t)


async def _six_am(engine, fake_ha, when):
    _configure(engine, fake_ha)
    _late_start_template(engine)
    sc = engine.store.get(KIND_SCENE, "late_night")
    sc["ha_scenes"] = [SceneLink(entity_id="scene.late_night").model_dump()]
    engine.store.put(KIND_SCENE, "late_night", sc)
    _freeze(engine, datetime(2026, 9, 22, 6, 0, tzinfo=TZ))  # default template: nightlight_early since 00:00
    await engine.tick()
    await _settle()
    assert engine.look_on.record["chapter_id"] == "nightlight_early"
    fake_ha.calls.clear()
    assert await commands.handle(engine, _swap(when=when))
    msg = engine.last_command["message"]
    await engine.tick()
    await _settle()
    return msg


async def test_f2a_now_before_first_chapter_applies_nothing(engine, fake_ha):
    msg = await _six_am(engine, fake_ha, "now")
    assert "not started" in msg
    assert fake_ha.calls == []  # spec: nothing to apply


async def test_f2b_next_chapter_before_first_chapter_changes_nothing(engine, fake_ha):
    await _six_am(engine, fake_ha, "next_chapter")
    assert fake_ha.calls == []  # "changes nothing visible until the next chapter starts"


# 3 ---------------------------------------------------------------- music: auto with spotify_context
async def test_f3_music_auto_same_spotify_context_keeps_playing(engine, fake_ha):
    same = [MusicAction(kind="spotify_context", entity_id="media_player.sp", media_content_id="spotify:playlist:A")]
    await _running(engine, fake_ha, music=same, occ_music=same)
    assert await commands.handle(engine, _swap(fade_minutes=0))
    await _settle()
    music = [c for c in fake_ha.calls if c[0] in ("spotifyplus", "media_player")]
    assert music == []


async def test_f3b_music_auto_same_playlist_keeps_playing(engine, fake_ha):
    same = [MusicAction(kind="play_playlist", entity_id="media_player.hall", media_content_id="spotify:playlist:A")]
    await _running(engine, fake_ha, music=same, occ_music=same)
    assert await commands.handle(engine, _swap(fade_minutes=0))
    await _settle()
    music = [c for c in fake_ha.calls if c[0] == "media_player"]
    assert music == []


# 4 ---------------------------------------------------------------- a fade that is not a real number
async def test_f4a_fade_inf_is_refused_cleanly(engine, fake_ha):
    await _running(engine, fake_ha)
    fake_ha.lutron_scenes = {"scene.occupied_day": ["light.bar"]}
    for bad in ("inf", "nan"):
        assert await commands.handle(engine, _swap(fade_minutes=bad)) is False
        assert _plan(engine) is None and engine.last_command["ok"] is False


# 5 ---------------------------------------------------------------- "default" while a rule can still take the day
async def test_f5_default_hands_the_day_to_a_matching_rule_and_shows_its_look(engine, fake_ha):
    await _running(engine, fake_ha)  # "occupied" has the same chapter ids as the default
    s = engine.settings()
    s.rules = [TemplateRule(id="always", name="Always", template_id="occupied", conditions=[])]
    s.rule_scan_until = "23:00"
    engine.save_settings(s)
    # the morning's manual choice kept the rule from scanning
    engine.store.put(KIND_PLAN, "2026-09-22", DayPlan(date="2026-09-22", template_id="standard_day").model_dump())
    await engine.tick()
    fake_ha.calls.clear()
    assert await commands.handle(engine, {"command": "template", "template_id": "default", "fade_minutes": 0})
    msg = engine.last_command["message"]
    await engine.tick()
    assert engine.last_status.template_id == "occupied"
    assert _scene_calls(fake_ha)[-1] == "scene.occupied_day"  # the look of the template the day now runs
    assert "Occupied" in msg


# 6 ---------------------------------------------------------------- next_chapter + variant change before the boundary
async def test_f6_next_chapter_survives_a_sky_change(engine, fake_ha):
    await _running(engine, fake_ha)
    s = engine.settings()
    s.sky.smooth_minutes = 0
    s.sky.min_stay_minutes = 0
    engine.save_settings(s)
    t = engine.store.get(KIND_TEMPLATE, "occupied")
    for c in t["chapters"]:
        if c["id"] == "daytime_am":
            c["variants"][1]["scene_ids"] = ["occ_day"]  # cloudy too
    engine.store.put(KIND_TEMPLATE, "occupied", t)
    assert await commands.handle(engine, _swap(when="next_chapter"))
    await engine.tick()
    assert fake_ha.calls == []
    fake_ha.set("sensor.lux", "100")  # goes cloudy at 09:20, chapter boundary is 11:45
    _freeze(engine, datetime(2026, 9, 22, 9, 20, tzinfo=TZ))
    await engine.tick()
    assert OCC not in fake_ha.calls  # the new template's look must wait for the next chapter


# 7 ---------------------------------------------------------------- next_chapter out of a vacant day
async def test_f7_next_chapter_out_of_fading_off(engine, fake_ha):
    _templates(engine, fake_ha)
    _vacant_mode(engine, fake_ha)
    fake_ha.set("switch.led_all_off", "off")
    fake_ha.lutron_scenes = {"scene.all_off": ["light.bar"]}
    fake_ha.set("light.bar", "on", brightness=200)
    await fake_ha.fire("binary_sensor.motion", "on")
    await engine.tick()
    await fake_ha.fire("binary_sensor.motion", "off")
    _freeze(engine, NINE + timedelta(minutes=61))
    await engine.tick()
    assert engine.only_occupied.record.state == "fading_off"
    fake_ha.calls.clear()
    assert await commands.handle(engine, _swap(when="next_chapter"))
    await engine.tick()
    # lights are now stopped part-way down with nothing to finish or restore them until 11:45
    assert not any(c[0] == "lutron_scene_fade" and c[1] == "stop" for c in fake_ha.calls) or any(c[0] in ("light", "scene") for c in fake_ha.calls)


# 8 ---------------------------------------------------------------- switched off, then on again
async def test_f8_switched_back_on_brings_up_the_new_template(engine, fake_ha):
    await _running(engine, fake_ha)
    await engine.switch.off()
    await engine.tick()
    assert await commands.handle(engine, _swap())
    await engine.switch.on()
    await engine.tick()
    await engine.tick()
    assert OCC in fake_ha.calls


# 9 ---------------------------------------------------------------- a conditional chapter due right now
async def test_f9_conditional_chapter_due_now_one_apply(engine, fake_ha):
    _configure(engine, fake_ha)
    s = engine.settings()
    s.asleep_entity = "binary_sensor.asleep"
    engine.save_settings(s)
    fake_ha.set("binary_sensor.asleep", "on")
    base = engine.store.get(KIND_TEMPLATE, "standard_day")
    base["chapters"] = [c for c in base["chapters"] if c["id"] in ("daytime_am", "evening")]
    engine.store.put(KIND_TEMPLATE, "standard_day", base)
    t = Template(
        id="occupied",
        name="Occupied Day",
        chapters=[
            Chapter(
                id="d", name="Day", start=ChapterStart(kind="clock", time="08:30"), variants=[Variant(key="a", label="A", scene_ids=["day_sunny"])]
            ),
            Chapter(
                id="n",
                name="Night",
                start=ChapterStart(kind="asleep", earliest="21:00", latest="23:30"),
                variants=[Variant(key="a", label="A", scene_ids=["day_cloudy"])],
            ),
        ],
    )
    engine.store.put(KIND_TEMPLATE, "occupied", t.model_dump())
    _freeze(engine, datetime(2026, 9, 22, 22, 0, tzinfo=TZ))
    await engine.tick()
    fake_ha.calls.clear()
    assert await commands.handle(engine, _swap(fade_minutes=0))
    await engine.tick()
    assert len(_scene_calls(fake_ha)) == 1


# 10 --------------------------------------------------------------- a template whose id is "default"
async def test_f10_template_with_id_default_can_be_chosen(engine, fake_ha):
    await _running(engine, fake_ha)
    t = copy.deepcopy(engine.store.get(KIND_TEMPLATE, "occupied"))
    t["id"], t["name"] = "default", "Default"  # what the editor's slug() gives a template named "Default"
    engine.store.put(KIND_TEMPLATE, "default", t)
    assert await commands.handle(engine, {"command": "template", "template_id": "default", "fade_minutes": 0})
    assert _plan(engine) is not None and _plan(engine).template_id == "default"


# 11 --------------------------------------------------------------- what "is playing" after next_chapter
async def test_f11_music_auto_after_a_next_chapter_swap(engine, fake_ha):
    same = [MusicAction(kind="play_playlist", entity_id="media_player.hall", media_content_id="spotify:playlist:A")]
    await _running(engine, fake_ha, music=same, occ_music=same)
    assert await commands.handle(engine, _swap(when="next_chapter"))
    assert await commands.handle(engine, _swap(when="now", fade_minutes=0))  # changed their mind: now, please
    await _settle()
    music = [c for c in fake_ha.calls if c[0] == "media_player"]
    assert music == []  # playlist A has been playing all along


# 12 --------------------------------------------------------------- override on an extra chapter
async def test_f12_override_of_an_extra_chapter_is_kept(engine, fake_ha):
    await _running(engine, fake_ha)
    extra = Chapter(
        id="party", name="Party", start=ChapterStart(kind="clock", time="15:00"), variants=[Variant(key="a", label="A", scene_ids=["day_sunny"])]
    )
    plan = DayPlan(date="2026-09-22", extra_chapters=[extra], chapter_overrides=[{"chapter_id": "party", "enabled": False}])
    engine.store.put(KIND_PLAN, plan.date, plan.model_dump())
    assert await commands.handle(engine, _swap(fade_minutes=0))
    p = _plan(engine)
    assert [o.chapter_id for o in p.chapter_overrides] == ["party"]  # else the disabled extra chapter runs at 15:00


# 13 --------------------------------------------------------------- variant change then swap: what is playing
async def test_f13_music_auto_after_a_variant_change(engine, fake_ha):
    a = [MusicAction(kind="play_playlist", entity_id="media_player.hall", media_content_id="spotify:playlist:A")]
    b = [MusicAction(kind="play_playlist", entity_id="media_player.hall", media_content_id="spotify:playlist:B")]
    _templates(engine, fake_ha, music=a, occ_music=b)
    s = engine.settings()
    s.sky.smooth_minutes = 0
    s.sky.min_stay_minutes = 0
    engine.save_settings(s)
    await engine.tick()  # the chapter comes on: playlist A starts
    await _settle()
    fake_ha.set("sensor.lux", "100")
    _freeze(engine, datetime(2026, 9, 22, 9, 20, tzinfo=TZ))
    await engine.tick()  # cloudy variant: lights change, A keeps playing (a look has no music)
    await _settle()
    assert [c[3]["media_content_id"] for c in fake_ha.calls if c[1] == "play_media"] == ["spotify:playlist:A"]
    fake_ha.calls.clear()
    assert await commands.handle(engine, _swap(fade_minutes=0))  # Occupied plays B; A is what is playing
    await _settle()
    played = [c[3]["media_content_id"] for c in fake_ha.calls if c[1] == "play_media"]
    assert played == ["spotify:playlist:B"]


# 14 --------------------------------------------------------------- last_command for an unknown exception
async def test_f14_last_command_set_when_a_command_raises(engine, fake_ha):
    await _running(engine, fake_ha)
    assert await commands.handle(engine, {"command": "recompute"})

    async def boom(*a, **k):
        raise RuntimeError("boom")

    engine.sender.apply = boom  # type: ignore[method-assign]
    try:
        await commands.handle(engine, _swap(fade_minutes=0))
    except RuntimeError:
        pass
    assert engine.last_command["command"] == "template" and engine.last_command["ok"] is False


# ---------------------------------------------------------------- behaviours that must keep holding
def _both_vacant(engine):
    t = engine.store.get(KIND_TEMPLATE, "occupied")
    t["presence"] = engine.store.get(KIND_TEMPLATE, "standard_day")["presence"]
    engine.store.put(KIND_TEMPLATE, "occupied", t)


async def test_presence_to_presence_from_empty(engine, fake_ha):
    _templates(engine, fake_ha)
    _vacant_mode(engine, fake_ha)
    _both_vacant(engine)
    await engine.tick()
    assert engine.only_occupied.record.state == "empty"
    fake_ha.calls.clear()
    assert await commands.handle(engine, _swap(fade_minutes=0))
    assert fake_ha.calls == [] and engine.only_occupied.record.state == "empty" and _outcome(engine) == "empty"
    await fake_ha.fire("binary_sensor.motion", "on")
    await engine.tick()
    assert fake_ha.calls == [OCC]
    await fake_ha.fire("switch.led_all_off", "off")
    await fake_ha.fire("binary_sensor.motion", "off")
    await engine.tick()
    assert fake_ha.calls == [OCC] and not engine.hold.active and engine.only_occupied.record.state == "in_use"
    _freeze(engine, NINE + timedelta(minutes=61))
    await engine.tick()
    assert engine.only_occupied.record.state != "in_use"


async def test_presence_to_presence_from_fading_off(engine, fake_ha):
    _templates(engine, fake_ha)
    _vacant_mode(engine, fake_ha)
    _both_vacant(engine)
    fake_ha.set("switch.led_all_off", "off")
    fake_ha.lutron_scenes = {"scene.all_off": ["light.bar"]}
    fake_ha.set("light.bar", "on", brightness=200)
    await fake_ha.fire("binary_sensor.motion", "on")
    await engine.tick()
    await fake_ha.fire("binary_sensor.motion", "off")
    _freeze(engine, NINE + timedelta(minutes=61))
    await engine.tick()
    assert engine.only_occupied.record.state == "fading_off"
    fake_ha.calls.clear()
    assert await commands.handle(engine, _swap(fade_minutes=0))
    assert _outcome(engine) == "fading_off"
    await engine.tick()
    assert engine.only_occupied.record.state == "fading_off" and OCC not in fake_ha.calls  # the fade-off carries on


async def _empty_and_dark(engine, fake_ha):
    """Both templates run only when occupied; the building is empty and dark."""
    _templates(engine, fake_ha)
    _vacant_mode(engine, fake_ha)
    _both_vacant(engine)
    await engine.tick()
    assert engine.only_occupied.record.state == "empty"


async def test_swap_into_an_empty_vacant_day_keeps_a_manual_hold(engine, fake_ha):
    await _empty_and_dark(engine, fake_ha)
    engine.hold.begin("test")
    await _settle()
    fake_ha.calls.clear()
    assert await commands.handle(engine, _swap(fade_minutes=0))
    assert _outcome(engine) == "empty"
    await engine.tick()
    assert fake_ha.calls == [] and engine.hold.active


async def test_next_chapter_into_an_empty_vacant_day_then_a_walk_in(engine, fake_ha):
    await _empty_and_dark(engine, fake_ha)
    fake_ha.calls.clear()
    assert await commands.handle(engine, _swap(when="next_chapter"))
    await engine.tick()
    assert fake_ha.calls == [] and engine.only_occupied.record.state == "empty"
    await fake_ha.fire("binary_sensor.motion", "on")  # before the next chapter starts
    await engine.tick()
    assert fake_ha.calls == [OCC]  # the new template's look, not the old one's


async def test_two_swaps_last_wins(engine, fake_ha):
    await _running(engine, fake_ha)
    fake_ha.lutron_scenes = {"scene.occupied_day": ["light.bar"], "scene.day_sunny": ["light.bar"]}
    a = commands.handle(engine, _swap(fade_minutes=5))
    b = commands.handle(engine, {"command": "template", "template_id": "default", "fade_minutes": 5})
    assert await asyncio.gather(a, b) == [True, True]
    await engine.tick()
    assert _plan(engine) is None and [j.scene for j in engine.exec.lutron_fades.values()] == ["scene.day_sunny"]


async def test_swap_during_chapter_fade_and_led_events(engine, fake_ha):
    _templates(engine, fake_ha)
    fake_ha.lutron_scenes = {"scene.occupied_day": ["light.bar"], "scene.day_sunny": ["light.bar"]}
    s = engine.settings()
    s.lutron_fade = True
    engine.save_settings(s)
    _freeze(engine, datetime(2026, 9, 22, 8, 31, tzinfo=TZ))
    await engine.tick()  # entering daytime with its 20 min fade
    fake_ha.calls.clear()
    assert await commands.handle(engine, _swap(fade_minutes=30))
    await engine.tick()
    assert [c[1] for c in fake_ha.calls if c[0] == "lutron_scene_fade"] == ["stop", "fade_to_scene"]


async def test_lutron_fade_setting_off(engine, fake_ha):
    await _running(engine, fake_ha)
    fake_ha.lutron_scenes = {"scene.occupied_day": ["light.bar"]}
    s = engine.settings()
    s.lutron_fade = False
    engine.save_settings(s)
    assert await commands.handle(engine, _swap(fade_minutes=5))
    assert fake_ha.calls == [OCC]


async def test_hold_then_next_chapter(engine, fake_ha):
    await _running(engine, fake_ha, same_ids=False)
    engine.hold.begin("dimmer moved")
    assert await commands.handle(engine, _swap(when="next_chapter"))
    await engine.tick()
    assert engine.hold.active and fake_ha.calls == []
    _freeze(engine, datetime(2026, 9, 22, 11, 50, tzinfo=TZ))
    await engine.tick()
    assert not engine.hold.active and engine.look_on.record["chapter_id"] == "meal_lunch_o" and engine.look_on.record["scenes"]
