"""The `template` command: swap the template today runs on, from Home Assistant, mid-day."""

from __future__ import annotations

import asyncio
import copy
from datetime import datetime, timedelta
from pathlib import Path

from cadence.engine.engine import KIND_PLAN, KIND_SCENE, KIND_TEMPLATE
from cadence.engine.publish import CHAPTER_ENTITY, STATUS_ENTITY
from cadence.models import CadenceScene, DayPlan, MusicAction, SceneLink, TimeWindow, WeeklySchedule
from cadence.seed import load_seed
from cadence.store import Store

from .conftest import FakeHA, make_engine
from .test_engine import TZ, _configure, _freeze

NINE = datetime(2026, 9, 22, 9, 0, tzinfo=TZ)  # Daytime (08:30, 20 min fade), sunny
DAY = ("scene", "turn_on", {"entity_id": "scene.day_sunny"}, None)
OCC = ("scene", "turn_on", {"entity_id": "scene.occupied_day"}, None)


def _swap(**kw) -> dict:
    return {"command": "template", "template_id": "occupied", **kw}


def _templates(engine, fake_ha, *, same_ids=True, music=None, occ_music=None):
    """Standard day is the default; "Occupied Day" runs a different look in the Daytime chapter.
    `music` is the Daytime chapter's music on the standard day, `occ_music` on the occupied one."""
    from cadence.models import ChapterMusic

    _configure(engine, fake_ha)
    occ = CadenceScene(id="occ_day", name="Occupied day", ha_scenes=[SceneLink(entity_id="scene.occupied_day")])
    engine.store.put(KIND_SCENE, "occ_day", occ.model_dump())
    std = engine.store.get(KIND_TEMPLATE, "standard_day")
    t = copy.deepcopy(std)
    for c in std["chapters"]:
        if c["id"] == "daytime_am":
            c["music"] = ChapterMusic(plays=music).model_dump() if music else None
    engine.store.put(KIND_TEMPLATE, "standard_day", std)
    t["id"], t["name"], t["presence"] = "occupied", "Occupied Day", None
    for c in t["chapters"]:
        if c["id"] == "daytime_am":
            for v in c["variants"]:
                v["scene_ids"] = ["occ_day"]
            c["music"] = ChapterMusic(plays=occ_music).model_dump() if occ_music else None
        if not same_ids:
            c["id"] += "_o"
    engine.store.put(KIND_TEMPLATE, "occupied", t)
    _freeze(engine, NINE)


async def _running(engine, fake_ha, **kw):
    _templates(engine, fake_ha, **kw)
    await engine.tick()
    for _ in range(3):
        await asyncio.sleep(0)
    fake_ha.calls.clear()


def _plan(engine):
    raw = engine.store.get(KIND_PLAN, "2026-09-22")
    return DayPlan(**raw) if raw else None


async def test_template_command_sets_todays_template(engine, fake_ha):
    await _running(engine, fake_ha)
    assert await engine.handle_command(_swap())
    assert _plan(engine).template_id == "occupied"
    await engine.tick()
    st = engine.last_status
    assert st.template_kind == "custom" and st.template_reason == "chosen for this day" and st.template_name == "Occupied Day"


async def test_swap_to_a_different_chapter_fires_its_scenes(engine, fake_ha):
    await _running(engine, fake_ha, same_ids=False)
    assert await engine.handle_command(_swap(fade_minutes=0))
    assert fake_ha.calls == [OCC]
    assert engine.applied["chapter_id"] == "daytime_am_o"


async def test_swap_with_the_same_chapter_id_still_fires(engine, fake_ha):
    await _running(engine, fake_ha)
    assert await engine.handle_command(_swap(fade_minutes=0))
    assert fake_ha.calls == [OCC]
    await engine.tick()
    assert fake_ha.calls == [OCC]  # and the tick does not fire it again


async def test_next_chapter_changes_nothing_until_the_boundary(engine, fake_ha):
    await _running(engine, fake_ha)
    assert await engine.handle_command(_swap(when="next_chapter"))
    await engine.tick()
    assert fake_ha.calls == []
    assert engine.last_status.template_name == "Occupied Day"
    _freeze(engine, datetime(2026, 9, 22, 13, 20, tzinfo=TZ))  # Daytime again after lunch: the Occupied one
    await engine.tick()
    assert engine.applied["chapter_id"] == "daytime_pm" and engine.applied["scenes"]


async def test_fade_is_instant_timed_or_the_chapters_own(engine, fake_ha):
    for given, want in (({"fade_minutes": 0}, OCC), ({"fade_minutes": 5}, 300), ({}, 1200), ({"fade_minutes": ""}, 1200)):
        engine.applied = None
        engine.store.delete(KIND_PLAN, "2026-09-22")
        await _running(engine, fake_ha)
        fake_ha.lutron_scenes = {"scene.occupied_day": ["light.bar"], "scene.day_sunny": ["light.bar"]}
        assert await engine.handle_command(_swap(**given))
        if want is OCC:
            assert fake_ha.calls == [OCC]
        else:
            assert ("lutron_scene_fade", "fade_to_scene", None, {"scene": "scene.occupied_day", "duration": want}) in fake_ha.calls
            assert OCC not in fake_ha.calls
        engine.exec.forget_lutron_fades()


async def test_swap_releases_a_hold(engine, fake_ha):
    await _running(engine, fake_ha)
    engine._begin_hold("dimmer moved")
    assert await engine.handle_command(_swap(fade_minutes=0))
    assert not engine.hold.active and fake_ha.calls == [OCC]


async def test_auto_off_saves_and_applies_nothing(engine, fake_ha):
    await _running(engine, fake_ha)
    engine.set_auto_override("off")
    assert await engine.handle_command(_swap())
    assert _plan(engine).template_id == "occupied" and fake_ha.calls == []
    assert engine.last_command["ok"] and "auto mode is off" in engine.last_command["message"]


async def test_detached_day_is_refused_without_replace_own(engine, fake_ha):
    await _running(engine, fake_ha)
    plan = engine.detach_day(NINE.date())
    plan.notes, plan.auto, plan.occupied = "wedding", "on", True
    engine.store.put(KIND_PLAN, plan.date, plan.model_dump())
    assert not await engine.handle_command(_swap())
    assert _plan(engine).chapters is not None and _plan(engine).template_id is None and fake_ha.calls == []
    assert not engine.last_command["ok"]
    assert await engine.handle_command(_swap(replace_own="true", fade_minutes=0))
    p = _plan(engine)
    assert p.chapters is None and p.template_id == "occupied" and p.presence is None
    assert (p.notes, p.auto, p.occupied) == ("wedding", "on", True)
    assert fake_ha.calls == [OCC]


async def test_replace_own_drops_the_days_own_default_with_its_chapters(engine, fake_ha):
    """A day with chapters of its own can have a default of its own and its own choice for lamps no look names. Sending a
    template with `replace_own` drops them with the chapters: the day follows the template, whose default is its own."""
    await _running(engine, fake_ha)
    plan = engine.detach_day(NINE.date())
    plan.default_chapter, plan.unnamed_lamps, plan.notes = "night", "default", "wedding"
    engine.store.put(KIND_PLAN, plan.date, plan.model_dump())
    assert await engine.handle_command(_swap(replace_own="true", fade_minutes=0))
    p = _plan(engine)
    assert p.chapters is None and p.template_id == "occupied" and p.notes == "wedding"
    assert (p.default_chapter, p.unnamed_lamps) == (None, None)
    assert engine.store.get(KIND_PLAN, p.date)["default_chapter"] is None


async def test_default_clears_the_choice(engine, fake_ha):
    await _running(engine, fake_ha)
    assert await engine.handle_command(_swap(fade_minutes=0))
    fake_ha.calls.clear()
    assert await engine.handle_command({"command": "template", "template_id": "default", "fade_minutes": 0})
    assert _plan(engine) is None
    assert fake_ha.calls == [DAY]
    await engine.tick()
    assert engine.last_status.template_id == "standard_day" and engine.last_status.template_kind == "default"


async def test_unknown_template_changes_nothing(engine, fake_ha):
    await _running(engine, fake_ha)
    assert not await engine.handle_command({"command": "template", "template_id": "nope"})
    assert _plan(engine) is None and fake_ha.calls == []
    assert engine.last_command["ok"] is False and "nope" in engine.last_command["message"]
    assert not await engine.handle_command(_swap(when="tomorrow"))
    assert not await engine.handle_command(_swap(fade_minutes="soon"))
    assert _plan(engine) is None


async def test_dry_run_saves_the_plan_and_calls_nothing(engine, fake_ha):
    await _running(engine, fake_ha)
    s = engine.settings()
    s.dry_run = True
    engine.save_settings(s)
    assert await engine.handle_command(_swap(fade_minutes=0))
    assert _plan(engine).template_id == "occupied" and fake_ha.calls == []


async def test_music_auto_keep_restart(engine, fake_ha):
    same = [MusicAction(kind="play_playlist", entity_id="media_player.hall", media_content_id="spotify:playlist:A")]
    other = [MusicAction(kind="play_playlist", entity_id="media_player.hall", media_content_id="spotify:playlist:B")]

    async def played(occ_music, **given):
        engine.applied = None  # each case starts from a fresh morning on the default template
        engine.store.delete(KIND_PLAN, "2026-09-22")
        await _running(engine, fake_ha, music=same, occ_music=occ_music)
        assert await engine.handle_command(_swap(fade_minutes=0, **given))
        for _ in range(3):
            await asyncio.sleep(0)
        return [c for c in fake_ha.calls if c[0] == "media_player"]

    assert await played(same) == []  # auto: the same playlist keeps playing
    assert await played(other)  # auto: a different playlist starts
    assert await played(same, music="restart")
    assert await played(other, music="keep") == []


async def test_template_by_name_any_case(engine, fake_ha):
    await _running(engine, fake_ha)
    assert await engine.handle_command({"command": "template", "template_id": "occupied DAY", "fade_minutes": 0})
    assert _plan(engine).template_id == "occupied"


async def test_future_date_is_only_stored(engine, fake_ha):
    await _running(engine, fake_ha)
    assert await engine.handle_command(_swap(date="2026-09-25", fade_minutes=0))
    assert fake_ha.calls == [] and _plan(engine) is None
    assert DayPlan(**engine.store.get(KIND_PLAN, "2026-09-25")).template_id == "occupied"


async def test_overrides_for_missing_chapters_and_variants_are_dropped(engine, fake_ha):
    await _running(engine, fake_ha)
    plan = DayPlan(date="2026-09-22", chapter_overrides=[{"chapter_id": "gone", "enabled": False}, {"chapter_id": "evening", "enabled": False}])
    engine.store.put(KIND_PLAN, plan.date, plan.model_dump())
    t = engine.store.get(KIND_TEMPLATE, "occupied")
    t["chapters"] = [c for c in t["chapters"] if c["id"] != "gone"]
    assert await engine.handle_command(_swap(fade_minutes=0))
    assert [o.chapter_id for o in _plan(engine).chapter_overrides] == ["evening"]


async def test_status_lists_templates_and_the_last_command(engine, fake_ha):
    await _running(engine, fake_ha)
    assert await engine.handle_command(_swap(fade_minutes=0), {"user_id": "u1"})
    await engine.tick()
    for _ in range(5):
        await asyncio.sleep(0)
    attrs = next(p for p in reversed(fake_ha.posted) if p[0] == STATUS_ENTITY)[2]
    assert attrs["template_id"] == "occupied" and attrs["day_detached"] is False
    assert [(t["id"], t["default"]) for t in attrs["templates"]] == [("occupied", False), ("standard_day", True)]
    assert set(attrs["templates"][0]) == {"id", "name", "color", "description", "default", "occupied_only", "auto_now", "auto_at"}
    lc = attrs["last_command"]
    assert lc["command"] == "template" and lc["ok"] and lc["user_id"] == "u1" and "Occupied Day" in lc["message"] and lc["at"]
    assert next(p for p in reversed(fake_ha.posted) if p[0] == CHAPTER_ENTITY)[2]["template_id"] == "occupied"
    assert not await engine.handle_command({"command": "dance"})
    assert engine.last_command["ok"] is False and engine.last_command["command"] == "dance"


# ----------------------------------------------------------------------------- with run only when occupied
def _vacant_mode(engine, fake_ha):
    """The default template runs only when occupied; the building is empty and dark."""
    off = CadenceScene(id="all_off", name="All Off", ha_scenes=[SceneLink(entity_id="scene.all_off", led_entity="switch.led_all_off")])
    engine.store.put(KIND_SCENE, "all_off", off.model_dump())
    t = engine.store.get(KIND_TEMPLATE, "standard_day")
    t["presence"] = {
        "enabled": True,
        "sensor": "binary_sensor.motion",
        "timeouts": [{"start": "00:00", "minutes": 60}],
        "off_scene_id": "all_off",
        "fade_off_minutes": 10,
    }
    engine.store.put(KIND_TEMPLATE, "standard_day", t)
    fake_ha.set("switch.led_all_off", "on")
    fake_ha.set("binary_sensor.motion", "off", _age_s=7200)


async def test_swap_out_of_an_empty_vacant_day_lights_the_building(engine, fake_ha):
    _templates(engine, fake_ha)
    _vacant_mode(engine, fake_ha)
    await engine.tick()
    assert engine.presence.state == "empty" and fake_ha.calls == []
    fake_ha.lutron_scenes = {"scene.occupied_day": ["light.bar"]}
    assert await engine.handle_command(_swap(fade_minutes=5))
    await engine.tick()
    assert engine.presence is None
    assert [c[1] for c in fake_ha.calls if c[0] == "lutron_scene_fade"] == ["fade_to_scene"]  # and the tick does not stop it


def _outcome(engine) -> str | None:
    """What the last template command's tick did with it, as its log line records."""
    return next((e["detail"].get("outcome") for e in engine.store.recent_log() if e["kind"] == "plan" and e["detail"]), None)


async def _on_a_chosen_day(engine, fake_ha, *, lights_on: bool):
    """Today runs "Occupied Day" (not run only when occupied), chosen for the day; the default runs only when occupied."""
    _templates(engine, fake_ha)
    _vacant_mode(engine, fake_ha)
    if lights_on:
        fake_ha.set("switch.led_all_off", "off")
    engine.store.put(KIND_PLAN, "2026-09-22", DayPlan(date="2026-09-22", template_id="occupied").model_dump())
    await engine.tick()
    assert engine.presence is None
    fake_ha.calls.clear()


async def test_swap_into_a_vacant_day_with_lights_on_and_nobody_sends_nothing(engine, fake_ha):
    await _on_a_chosen_day(engine, fake_ha, lights_on=True)
    assert await engine.handle_command({"command": "template", "template_id": "default", "fade_minutes": 0})
    assert _outcome(engine) == "quiet"
    await engine.tick()
    assert fake_ha.calls == []
    assert engine.presence.state == "in_use" and engine.hold.active  # lights already on: the usual quiet time
    _freeze(engine, NINE + timedelta(minutes=61))
    await engine.tick()
    assert engine.presence.state != "in_use"


async def test_swap_into_a_vacant_day_dark_and_empty_stays_dark(engine, fake_ha):
    await _on_a_chosen_day(engine, fake_ha, lights_on=False)
    assert await engine.handle_command({"command": "template", "template_id": "default", "fade_minutes": 0})
    assert _outcome(engine) == "empty"
    await engine.tick()
    assert fake_ha.calls == [] and engine.presence.state == "empty"
    await fake_ha.fire("binary_sensor.motion", "on")
    await engine.tick()
    assert fake_ha.calls == [DAY]  # whoever walks in gets the new template's look at once


async def test_swap_into_a_vacant_day_with_someone_there_applies(engine, fake_ha):
    await _on_a_chosen_day(engine, fake_ha, lights_on=False)
    fake_ha.set("binary_sensor.motion", "on")
    assert await engine.handle_command({"command": "template", "template_id": "default", "fade_minutes": 0})
    assert fake_ha.calls == [DAY] and engine.presence.state == "in_use"
    assert _outcome(engine) == "applied"


async def test_swap_into_a_vacant_day_with_someone_there_uses_the_fade_asked_for(engine, fake_ha):
    await _on_a_chosen_day(engine, fake_ha, lights_on=False)
    fake_ha.set("binary_sensor.motion", "on")
    fake_ha.lutron_scenes = {"scene.day_sunny": ["light.bar"]}
    assert await engine.handle_command({"command": "template", "template_id": "default", "fade_minutes": 5})
    assert _outcome(engine) == "applied" and engine.presence.state == "in_use"
    assert ("lutron_scene_fade", "fade_to_scene", None, {"scene": "scene.day_sunny", "duration": 300}) in fake_ha.calls
    assert DAY not in fake_ha.calls


async def test_a_long_fade_keeps_expecting_led_changes_until_it_is_over(engine, fake_ha):
    import time

    _templates(engine, fake_ha)
    fake_ha.set("switch.led_day_sunny", "on")  # the running look has landed
    await engine.tick()
    assert await engine.handle_command(_swap(fade_minutes=45))  # the chapter's own fade is 20 minutes
    want, until = engine.expected_leds["switch.led_day_sunny"]
    assert want == "off" and until - time.time() > 45 * 60


# ----------------------------------------------------------------------------- what the answer says
async def test_answer_names_the_new_templates_next_chapter(engine, fake_ha):
    await _running(engine, fake_ha, same_ids=False)
    t = engine.store.get(KIND_TEMPLATE, "occupied")
    for c in t["chapters"]:
        if c["id"] == "meal_lunch_o":  # the chapter after daytime_am_o; the standard day's starts at 11:45
            c["name"], c["start"] = "Late lunch", {"kind": "clock", "time": "13:15"}
    engine.store.put(KIND_TEMPLATE, "occupied", t)
    await engine.handle_command(_swap(when="next_chapter"))
    m = engine.last_command["message"]
    assert "Late lunch" in m and "13:15" in m


async def test_answer_says_when_auto_mode_comes_back(engine, fake_ha):
    _templates(engine, fake_ha)
    _vacant_mode(engine, fake_ha)  # today runs the standard day, only when occupied: auto mode is on all day
    s = engine.settings()
    s.auto_source = "schedule"
    s.auto_schedule = WeeklySchedule(windows={str(d): [TimeWindow(start="06:00", end="23:30")] for d in range(7)})
    engine.save_settings(s)
    _freeze(engine, datetime(2026, 9, 22, 4, 40, tzinfo=TZ))
    await engine.tick()
    fake_ha.calls.clear()
    assert await engine.handle_command(_swap())  # "Occupied Day" runs on the schedule: off until 06:00
    assert _outcome(engine) == "auto_off"
    assert "06:00" in engine.last_command["message"] and fake_ha.calls == []


async def test_answer_for_an_empty_building(engine, fake_ha):
    await _on_a_chosen_day(engine, fake_ha, lights_on=False)
    assert await engine.handle_command({"command": "template", "template_id": "default", "fade_minutes": 0})
    assert _outcome(engine) == "empty"
    assert "stay off" in engine.last_command["message"]


def _another_building(tmp_path: Path):
    """A second engine and Home Assistant, as the `engine` and `fake_ha` fixtures give them."""
    ha = FakeHA()
    ha.set("sun.sun", "above_horizon", elevation=30.0)
    ha.set("sensor.lux", "500", device_class="illuminance")
    ha.set("binary_sensor.motion", "off", _age_s=3600)
    for led in ("switch.led_day_sunny", "switch.led_day_cloudy", "switch.led_evening"):
        ha.set(led, "off")
    (tmp_path / "second").mkdir()
    store = Store(tmp_path / "second" / "t.db")
    load_seed(store, "starter")
    return make_engine(store, ha, tmp_path / "second"), ha, store


async def test_answers_for_lights_on_with_nobody_and_for_a_fade_off(engine, fake_ha, tmp_path):
    # Lights on with nobody on the sensors: the usual quiet time runs.
    await _on_a_chosen_day(engine, fake_ha, lights_on=True)
    assert await engine.handle_command({"command": "template", "template_id": "default", "fade_minutes": 0})
    assert _outcome(engine) == "quiet"
    first = engine.last_command["message"]

    # A fade-off under way, into a template that also runs only when occupied: it carries on.
    engine, fake_ha, store = _another_building(tmp_path)
    try:
        _templates(engine, fake_ha)
        _vacant_mode(engine, fake_ha)
        t = engine.store.get(KIND_TEMPLATE, "occupied")
        t["presence"] = engine.store.get(KIND_TEMPLATE, "standard_day")["presence"]
        engine.store.put(KIND_TEMPLATE, "occupied", t)
        fake_ha.set("switch.led_all_off", "off")
        fake_ha.lutron_scenes = {"scene.all_off": ["light.bar"]}
        fake_ha.set("light.bar", "on", brightness=200)
        await fake_ha.fire("binary_sensor.motion", "on")
        await engine.tick()
        await fake_ha.fire("binary_sensor.motion", "off")
        _freeze(engine, NINE + timedelta(minutes=61))
        await engine.tick()
        assert engine.presence.state == "fading_off"
        assert await engine.handle_command(_swap(fade_minutes=0))
        assert _outcome(engine) == "fading_off"
        second = engine.last_command["message"]
    finally:
        await engine.stop()
        store.close()

    assert "quiet time" in first and "fading off" in second


async def test_answer_when_home_assistant_is_not_connected(engine, fake_ha):
    await _running(engine, fake_ha)
    fake_ha.connected.clear()
    assert await engine.handle_command(_swap())
    assert engine.last_command["ok"] is True and "not connected" in engine.last_command["message"]
    assert _plan(engine).template_id == "occupied"


async def test_log_line_names_where_the_change_came_from(engine, fake_ha):
    await _running(engine, fake_ha)
    await engine.swap_template({"template_id": "occupied"}, source="the app")
    assert "from the app" in engine.store.recent_log(1)[0]["message"]
