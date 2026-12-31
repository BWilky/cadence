"""Several storylines, one engine each: every engine keeps to its own documents, keypad LEDs, lamps, entities and
commands, and a site with only `main` behaves as before."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime

import pytest

from cadence.config import Options
from cadence.engine import lamp_runner
from cadence.engine.engine import Engine
from cadence.models import CadenceScene, LampColour, LampGroup, LampLevel, LampScene
from cadence.seed import load_seed
from cadence.services import commands, lamp_editing

from .conftest import make_engine, quick_lamp_checks
from .test_engine import TZ, _configure, _freeze  # main at 09:00 on 2026-09-22 is in Day, sunny

CT = {"color_mode": "color_temp", "color_temp_kelvin": 2700}  # a tunable white lamp's colour attributes


@pytest.fixture(autouse=True)
def _quick_checks(monkeypatch):
    quick_lamp_checks(monkeypatch)


def _storyline(store, fake_ha, tmp_path, sid="exterior", *, connect=True) -> Engine:
    """An engine for a second storyline with one template: a 00:00 chapter 'night' whose look is the Cadence
    Scene 'x_night' (Home Assistant scene scene.x_night, LED switch.led_x_night). It also has a scene 'x_late'
    (LED switch.led_x_late) that no chapter uses. Calling it again is a restart."""
    if store.get("storyline", sid) is None:
        store.put("storyline", sid, {"id": sid, "name": "Exterior"})
    events: list[dict] = []
    eng = Engine(fake_ha, store, Options(dry_run=False, data_dir=tmp_path), events.append, sid)  # type: ignore[arg-type]
    eng.events = events  # type: ignore[attr-defined]
    if not eng.templates():
        for sid_, name in (("x_night", "Night"), ("x_late", "Late")):
            links = [{"entity_id": f"scene.{sid_}", "led_entity": f"switch.led_{sid_}"}]
            eng.store.put("scene", sid_, {"id": sid_, "name": name, "ha_scenes": links})
            fake_ha.set(f"switch.led_{sid_}", "off")
        night = {
            "id": "night",
            "name": "Night",
            "start": {"kind": "clock", "time": "00:00"},
            "variants": [{"key": "on", "label": "On", "scene_ids": ["x_night"]}],
        }
        eng.store.put("template", "x_day", {"id": "x_day", "name": "Exterior day", "chapters": [night]})
        s = eng.settings()
        s.default_template_id = "x_day"
        eng.save_settings(s)
    if connect:
        eng._on_connection(True)
    return eng


def _posted(fake_ha) -> dict:
    return {eid: (state, attrs) for eid, state, attrs in getattr(fake_ha, "posted", [])}


def _lamp_scene(eng: Engine, group_id: str, scene_id: str, lamp: str) -> None:
    """Through the engine, as the lamp routes do: a group holding `lamp` and a lamp scene setting it to 60 %."""
    lamp_editing.save_lamp_group(eng, LampGroup(id=group_id, name=group_id, entities=[lamp]))
    lamp_editing.save_lamp_scene(eng, LampScene(id=scene_id, name=scene_id, tone=LampColour(kelvin=2700), levels={lamp: LampLevel(brightness=60)}))


async def test_each_storyline_applies_its_own_look(engine, store, fake_ha, tmp_path):
    ext = _storyline(store, fake_ha, tmp_path)
    await engine.tick()
    await ext.tick()
    assert any("scene.x_night" in str(t) for d, sv, t, _ in fake_ha.calls if (d, sv) == ("scene", "turn_on"))
    assert ext.look_on.record["chapter_id"] == "night"
    assert engine.look_on.record is None or engine.look_on.record["chapter_id"] != "night"
    assert store.get("runtime:exterior", "state")["applied"]["chapter_id"] == "night"
    assert (store.get("runtime", "state") or {}).get("applied") == engine.look_on.record  # main's record is main's


async def test_a_keypad_press_holds_only_its_own_storyline(engine, store, fake_ha, tmp_path):
    _configure(engine, fake_ha)
    ext = _storyline(store, fake_ha, tmp_path)
    now = datetime(2026, 9, 22, 9, 0, tzinfo=TZ)
    _freeze(engine, now)
    _freeze(ext, now)
    await engine.tick()
    await ext.tick()
    await fake_ha.fire("switch.led_day_sunny", "on")  # each storyline's own LED, inside its grace
    await fake_ha.fire("switch.led_x_night", "on")
    assert "switch.led_x_night" in ext.look_watch.active_leds and "switch.led_x_night" not in engine.look_watch.active_leds
    assert not engine.hold.active and not ext.hold.active
    for eng in (engine, ext):
        for k in list(eng.look_watch.expected_leds):
            eng.look_watch.expected_leds[k] = (eng.look_watch.expected_leds[k][0], time.time() - 1)
    await fake_ha.fire("switch.led_x_late", "on")  # someone presses the second storyline's other scene
    assert ext.hold.active and not engine.hold.active
    await fake_ha.fire("switch.led_evening", "on")  # and the building's Evening
    assert engine.hold.active and engine.hold.reason == "The lights of Daytime — Sunny were changed by hand"
    assert ext.hold.reason == "The lights of Night were changed by hand"


async def test_a_lamp_belongs_to_its_storylines_engine(engine, store, fake_ha, tmp_path):
    ext = _storyline(store, fake_ha, tmp_path)
    fake_ha.lamp("light.x_porch")
    # Through the engine, as the lamp routes do: ext gets lamp group 'x_lamps' holding light.x_porch, a lamp scene
    # 'x_glow' that sets the group to 60 %, and its Cadence Scene x_night lists 'x_glow' in lamp_scene_ids.
    _lamp_scene(ext, "x_lamps", "x_glow", "light.x_porch")
    night = CadenceScene(**ext.store.get("scene", "x_night"))
    night.lamp_scene_ids = ["x_glow"]
    ext.store.put("scene", "x_night", night.model_dump())
    assert [g.id for g in ext.lamp_groups()] == ["x_lamps"] and engine.lamp_groups() == []
    assert "light.x_porch" in ext.lamps.watched() and "light.x_porch" not in engine.lamps.watched()
    await engine.tick()
    await ext.tick()
    await ext.lamps.settle()  # the burst goes out in the background
    assert fake_ha.is_on("light.x_porch")
    # Once the lamp runner's checks are over (as tests/test_lamps_engine.py waits), someone dims it by hand:
    await engine.lamps.settle()
    await fake_ha.fire("light.x_porch", "on", **fake_ha.lamps["light.x_porch"], brightness=200, **CT)
    assert "light.x_porch" in ext.lamps.by_hand and not engine.lamps.by_hand


async def test_each_storyline_leaves_alone_its_own_lamps(engine, store, fake_ha, tmp_path):
    _configure(engine, fake_ha)
    ext = _storyline(store, fake_ha, tmp_path)
    for eid in ("light.m_door", "light.x_door"):
        fake_ha.lamp(eid)
    for eng, group, scene, lamp in ((engine, "m_door", "m_glow", "light.m_door"), (ext, "x_door", "x_glow", "light.x_door")):
        lamp_editing.save_lamp_group(eng, LampGroup(id=group, name=group, entities=[lamp], leave_alone=True))
        lamp_editing.save_lamp_scene(eng, LampScene(id=scene, name=scene, tone=LampColour(kelvin=2700), levels={lamp: LampLevel(brightness=60)}))
    for eng, look, glow in ((engine, "day_sunny", "m_glow"), (ext, "x_night", "x_glow")):
        sc = CadenceScene(**eng.store.get("scene", look))
        sc.lamp_scene_ids = [glow]
        eng.store.put("scene", look, sc.model_dump())
    now = datetime(2026, 9, 22, 9, 0, tzinfo=TZ)
    _freeze(engine, now)
    _freeze(ext, now)
    await engine.tick()
    await ext.tick()
    await engine.lamps.settle()
    await ext.lamps.settle()
    await fake_ha.fire("light.x_door", "off")  # at its own switch
    assert set(ext.lamps.left) == {"light.x_door"} and engine.lamps.left == {}
    await fake_ha.fire("light.m_door", "off")
    assert set(engine.lamps.left) == {"light.m_door"} and set(ext.lamps.left) == {"light.x_door"}
    _freeze(ext, datetime(2026, 9, 23, 9, 0, tzinfo=TZ))  # a look of a later night in the second storyline only
    await ext.tick()
    await ext.lamps.settle()
    assert ext.lamps.left == {} and set(engine.lamps.left) == {"light.m_door"}
    await fake_ha.fire("light.x_door", "off")  # marked again, in the second storyline's new night
    assert set(ext.lamps.left) == {"light.x_door"}
    main2, ext2 = make_engine(store, fake_ha, tmp_path), _storyline(store, fake_ha, tmp_path)  # a restart
    assert set(main2.lamps.left) == {"light.m_door"} and main2.lamps.night == "2026-09-22"
    assert set(ext2.lamps.left) == {"light.x_door"} and ext2.lamps.night == "2026-09-23"
    for eng in (engine, ext, main2, ext2):
        eng.lamps.stop_all()
        await eng.lamps.settle()


async def test_a_restart_restores_each_storyline_its_own_state(engine, store, fake_ha, tmp_path):
    ext = _storyline(store, fake_ha, tmp_path)
    await engine.tick()
    await ext.tick()
    assert ext.look_on.record["chapter_id"] == "night"
    await ext.switch.off()
    main2, ext2 = make_engine(store, fake_ha, tmp_path), _storyline(store, fake_ha, tmp_path)
    assert ext2.switch.paused is not None and ext2.switch.paused == ext.switch.paused and ext2.look_on.record == ext.look_on.record
    assert main2.switch.paused is None and main2.look_on.record == engine.look_on.record


async def test_entities_are_named_for_the_storyline(engine, store, fake_ha, tmp_path):
    ext = _storyline(store, fake_ha, tmp_path)
    await engine.tick()
    await ext.tick()
    await asyncio.sleep(0.05)  # the publishers post in the background
    posted = _posted(fake_ha)
    assert posted["sensor.cadence_exterior_status"][1]["friendly_name"] == "Cadence (Exterior)"
    assert posted["sensor.cadence_exterior_chapter"][1]["friendly_name"] == "Cadence chapter (Exterior)"
    assert posted["sensor.cadence_status"][1]["friendly_name"] == "Cadence"
    assert posted["sensor.cadence_chapter"][1]["friendly_name"] == "Cadence chapter"


async def test_a_command_goes_to_the_storyline_it_names(engine, store, fake_ha, tmp_path):
    ext = _storyline(store, fake_ha, tmp_path)
    await fake_ha.emit_event("cadence_command", {"command": "switch", "mode": "off", "storyline": "exterior"})
    await asyncio.gather(*engine._command_tasks, *ext._command_tasks)
    assert ext.switch.paused is not None and engine.switch.paused is None
    await fake_ha.emit_event("cadence_command", {"command": "switch", "mode": "off"})
    await asyncio.gather(*engine._command_tasks, *ext._command_tasks)
    assert engine.switch.paused is not None


async def test_a_command_for_an_unknown_storyline_is_answered_by_main(engine, store, fake_ha, tmp_path):
    ext = _storyline(store, fake_ha, tmp_path)
    await fake_ha.emit_event("cadence_command", {"command": "switch", "mode": "off", "storyline": "nowhere"})
    await asyncio.gather(*engine._command_tasks, *ext._command_tasks)
    assert engine.last_command["ok"] is False and "nowhere" in engine.last_command["message"]
    assert engine.switch.paused is None and ext.switch.paused is None and ext.last_command is None


async def test_a_direct_command_with_no_storyline_is_for_that_engine(engine, store, fake_ha, tmp_path):
    ext = _storyline(store, fake_ha, tmp_path)
    assert await commands.handle(ext, {"command": "switch", "mode": "off"}, {}) is True
    assert ext.switch.paused is not None and engine.switch.paused is None
    assert ext.last_command["ok"] is True
    assert await commands.handle(ext, {"command": "switch", "mode": "on", "storyline": "main"}, {}) is False
    assert ext.switch.paused is not None


async def test_the_mirror_keeps_every_storylines_lamp_scenes(engine, store, fake_ha, tmp_path):
    ext = _storyline(store, fake_ha, tmp_path)
    # main has lamp group 'm_lamps' and lamp scene 'm_glow'; ext has 'x_lamps' and 'x_glow' (saved through each engine).
    fake_ha.lamp("light.m_lamp")
    fake_ha.lamp("light.x_porch")
    _lamp_scene(engine, "m_lamps", "m_glow", "light.m_lamp")
    _lamp_scene(ext, "x_lamps", "x_glow", "light.x_porch")
    await engine.mirror.mirrored()
    await ext.mirror.mirrored()
    both = {"/config/scene/config/cadence_lamps_m_glow", "/config/scene/config/cadence_lamps_x_glow"}
    engine._on_connection(True)
    await engine.mirror.mirrored()
    assert both <= set(fake_ha.scene_configs)
    ext._on_connection(True)
    await ext.mirror.mirrored()
    assert both <= set(fake_ha.scene_configs)
    lamp_editing.save_lamp_group(ext, ext.lamp_groups()[0])  # a group save rewrites the scenes: all of them
    await ext.mirror.mirrored()
    assert both <= set(fake_ha.scene_configs)


async def test_a_lamp_cannot_be_in_two_storylines(engine, store, fake_ha, tmp_path):
    ext = _storyline(store, fake_ha, tmp_path)
    lamp_editing.save_lamp_group(engine, LampGroup(id="lounge", name="Lounge", entities=["light.a"]))
    with pytest.raises(ValueError, match=r"light\.a is already in Lounge \(Cadence\)"):
        lamp_editing.save_lamp_group(ext, LampGroup(id="porch", name="Porch", entities=["light.a"]))
    lamp_editing.save_lamp_group(ext, LampGroup(id="porch", name="Porch", entities=["light.b"]))
    with pytest.raises(ValueError, match=r"light\.b is already in Porch \(Exterior\)"):
        lamp_editing.save_lamp_group(engine, LampGroup(id="lounge", name="Lounge", entities=["light.a", "light.b"]))
    with pytest.raises(ValueError, match=r"light\.a is already in Lounge$"):  # its own storyline: no storyline named
        lamp_editing.save_lamp_group(engine, LampGroup(id="other", name="Other", entities=["light.a"]))
    lamp_editing.save_lamp_group(engine, LampGroup(id="lounge", name="Lounge", entities=["light.a", "light.c"]))  # a group may be saved again


async def test_a_keypad_light_of_another_storyline_cannot_be_a_lamp(engine, store, fake_ha, tmp_path):
    ext = _storyline(store, fake_ha, tmp_path)  # its scene 'Night' has the keypad light switch.led_x_night
    with pytest.raises(ValueError, match=r"switch\.led_x_night is the keypad light of Night: it cannot be a lamp"):
        lamp_editing.save_lamp_group(engine, LampGroup(id="g", name="G", entities=["switch.led_x_night"]))
    with pytest.raises(ValueError, match="is the keypad light of"):
        lamp_editing.save_lamp_group(ext, LampGroup(id="g", name="G", entities=["switch.led_x_late"]))


async def test_a_switch_lamp_reports_to_its_own_storyline_only(engine, store, fake_ha, tmp_path):
    ext = _storyline(store, fake_ha, tmp_path)
    fake_ha.switch("switch.s")
    lamp_editing.save_lamp_group(ext, LampGroup(id="x_lamps", name="x_lamps", entities=["switch.s"]))
    lamp_editing.save_lamp_scene(ext, LampScene(id="x_glow", name="x_glow", levels={"switch.s": LampLevel(brightness=100)}))
    assert "switch.s" in ext.lamps.watched() and "switch.s" not in engine.lamps.watched()
    ext.lamps.targets = {"switch.s": lamp_runner.LampTarget(100, None)}
    fake_ha.set("switch.s", "on")
    await fake_ha.fire("switch.s", "off")  # at its button
    assert "switch.s" in ext.lamps.by_hand and not engine.lamps.by_hand
    ext.look_watch.watch_again(())
    engine.look_watch.watch_again(())
    assert ext.hands._switches == {"switch.s"} and not engine.hands._switches  # each watch holds its own storyline's switches


async def test_a_mirrored_scene_holds_only_its_own_storylines_lamps(engine, store, fake_ha, tmp_path):
    ext = _storyline(store, fake_ha, tmp_path)
    fake_ha.lamp("light.m_lamp")
    fake_ha.lamp("light.x_porch")
    lamp_editing.save_lamp_group(ext, LampGroup(id="x_lamps", name="x_lamps", entities=["light.x_porch"]))
    lamp_editing.save_lamp_group(engine, LampGroup(id="m_lamps", name="m_lamps", entities=["light.m_lamp"]))
    # main's lamp scene names its own lamp and, directly, a lamp that is only in the second storyline's group
    levels = {"light.m_lamp": LampLevel(brightness=60), "light.x_porch": LampLevel(brightness=60)}
    lamp_editing.save_lamp_scene(engine, LampScene(id="m_glow", name="m_glow", tone=LampColour(kelvin=2700), levels=levels))
    await engine.mirror.mirrored()
    await ext.mirror.mirrored()
    path = "/config/scene/config/cadence_lamps_m_glow"
    engine.mirror.all()
    await engine.mirror.mirrored()
    by_all = fake_ha.scene_configs[path]
    assert "light.m_lamp" in by_all["entities"] and "light.x_porch" not in by_all["entities"]
    engine.mirror.one("m_glow", "m_glow")
    await engine.mirror.mirrored()
    assert fake_ha.scene_configs[path] == by_all


async def test_a_refused_lamp_scene_delete_leaves_the_other_storylines_mirror(engine, store, fake_ha, tmp_path):
    ext = _storyline(store, fake_ha, tmp_path)
    fake_ha.lamp("light.m_lamp")
    fake_ha.lamp("light.x_porch")
    _lamp_scene(engine, "m_lamps", "m_glow", "light.m_lamp")
    _lamp_scene(ext, "x_lamps", "x_glow", "light.x_porch")
    await engine.mirror.mirrored()
    await ext.mirror.mirrored()
    m_path, x_path = "/config/scene/config/cadence_lamps_m_glow", "/config/scene/config/cadence_lamps_x_glow"
    assert {m_path, x_path} <= set(fake_ha.scene_configs)
    assert lamp_editing.delete_lamp_scene(ext, "m_glow") is False  # main's: the view refuses it
    await ext.mirror.mirrored()
    assert store.get("lamp_scene", "m_glow") is not None and m_path in fake_ha.scene_configs
    assert lamp_editing.delete_lamp_scene(engine, "x_glow") is False  # and the other way round
    await engine.mirror.mirrored()
    assert store.get("lamp_scene", "x_glow") is not None and x_path in fake_ha.scene_configs


async def test_a_lamp_scene_deleted_through_its_own_storyline_loses_its_mirror(engine, store, fake_ha, tmp_path):
    ext = _storyline(store, fake_ha, tmp_path)
    fake_ha.lamp("light.x_porch")
    _lamp_scene(ext, "x_lamps", "x_glow", "light.x_porch")
    await ext.mirror.mirrored()
    path = "/config/scene/config/cadence_lamps_x_glow"
    assert path in fake_ha.scene_configs
    assert lamp_editing.delete_lamp_scene(ext, "x_glow") is True
    await ext.mirror.mirrored()
    assert store.get("lamp_scene", "x_glow") is None and path not in fake_ha.scene_configs


async def test_messages_say_which_storyline_they_are_for(engine, store, fake_ha, tmp_path):
    ext = _storyline(store, fake_ha, tmp_path)
    await engine.tick()
    await ext.tick()
    assert ext.events and all(m["storyline"] == "exterior" for m in ext.events)
    assert engine.events and all("storyline" not in m for m in engine.events)


async def test_shared_lines_are_written_once(engine, store, fake_ha, tmp_path):
    _storyline(store, fake_ha, tmp_path)
    connected = [row for row in store.recent_log(100) if row["message"].startswith("Connected to Home Assistant")]
    assert len(connected) == 1 and "storyline" not in connected[0]


async def test_a_0_13_store_runs_as_before_and_gains_nothing(store, fake_ha, tmp_path):
    """The whole point of stage 1: an upgraded site has one storyline and its stored documents are untouched."""
    load_seed(store, "starter")
    before = {kind: store.list(kind) for kind in ("settings", "scene", "template", "lamp_group", "lamp_scene")}
    eng = make_engine(store, fake_ha, tmp_path)
    await eng.tick()
    s = eng.settings()
    eng.save_settings(s)
    for tpl in eng.templates().values():
        eng.store.put("template", tpl.id, tpl.model_dump())
    after = {kind: store.list(kind) for kind in before}
    assert after == before
    assert store.list("storyline") == []
    assert eng.settings().schema_version == 3
    assert all("storyline" not in row for row in store.recent_log(200))


async def test_another_storylines_keypad_scene_is_named_too(engine, store, fake_ha, tmp_path):
    ext = _storyline(store, fake_ha, tmp_path)
    doc = engine.store.get("scene", "day_sunny")
    engine.store.put("scene", "day_sunny", {**doc, "ha_scenes": [{"entity_id": "scene.kp_day"}]})
    fake_ha.lutron_scenes["scene.kp_day"] = ["light.a", "light.z"]
    lamp_editing.save_lamp_group(ext, LampGroup(id="g", name="G", entities=["light.a"]))
    assert await lamp_editing.lamp_overlaps(ext) == {"light.a": [{"scene": doc["name"], "storyline": engine.storyline_name(), "own": False}]}
    assert await lamp_editing.lamp_overlaps(engine) == {}  # main holds no lamp group: the exterior's lamps are not its business


def _site_of_two(store, fake_ha, tmp_path):
    """A Site with `main` and `exterior`, both connected, as the add-on builds it."""
    from cadence.engine.site import Site

    load_seed(store, "starter")
    store.put("storyline", "exterior", {"id": "exterior", "name": "Exterior"})
    site = Site(fake_ha, store, Options(dry_run=False, data_dir=tmp_path), lambda e: None)  # type: ignore[arg-type]
    for eng in site.engines.values():
        eng._on_connection(True)
    return site


async def test_one_storylines_new_lamp_scene_survives_the_others_reconcile(store, fake_ha, tmp_path):
    site = _site_of_two(store, fake_ha, tmp_path)
    main, ext = site.engine("main"), site.engine("exterior")
    fake_ha.lamp("light.m_lamp")
    fake_ha.lamp("light.x_porch")
    _lamp_scene(main, "m_lamps", "m_glow", "light.m_lamp")
    for more in ("m_two", "m_three", "m_four"):  # enough lamp scenes that the reconcile is a while writing them
        lamp_editing.save_lamp_scene(main, LampScene(id=more, name=more, levels={"light.m_lamp": LampLevel(brightness=30)}))
    await main.mirror.mirrored()

    plain_rest = fake_ha.rest

    async def rest(method, path, json=None):
        """Home Assistant's way: a posted configuration becomes a scene entity (named by its id), and each call takes a moment."""
        await asyncio.sleep(0.005)
        answer = await plain_rest(method, path, json)
        if method == "POST":
            fake_ha.set("scene." + json["id"], "2026-01-01T00:00:00+00:00", id=json["id"])
        elif method == "DELETE":
            fake_ha.states.pop("scene." + path.rsplit("/", 1)[1], None)
        await asyncio.sleep(0.005)
        return answer

    fake_ha.rest = rest
    lamp_editing.save_lamp_group(ext, LampGroup(id="x_lamps", name="x_lamps", entities=["light.x_porch"]))
    await ext.mirror.mirrored()
    main.mirror.all()  # a reconcile that has read the lamp scenes as they are now...
    await asyncio.sleep(0)
    # ...and the other storyline writes a new one meanwhile
    lamp_editing.save_lamp_scene(ext, LampScene(id="x_glow", name="x_glow", levels={"light.x_porch": LampLevel(brightness=60)}))
    await asyncio.gather(main.mirror.mirrored(), ext.mirror.mirrored())
    assert {"/config/scene/config/cadence_lamps_m_glow", "/config/scene/config/cadence_lamps_x_glow"} <= set(fake_ha.scene_configs)
    assert "scene.cadence_lamps_x_glow" in fake_ha.states


async def test_scene_configuration_refused_is_said_once_for_the_site(store, fake_ha, tmp_path):
    site = _site_of_two(store, fake_ha, tmp_path)
    main, ext = site.engine("main"), site.engine("exterior")
    fake_ha.rest_refused = 401
    fake_ha.lamp("light.m_lamp")
    fake_ha.lamp("light.x_porch")
    _lamp_scene(main, "m_lamps", "m_glow", "light.m_lamp")
    await main.mirror.mirrored()
    _lamp_scene(ext, "x_lamps", "x_glow", "light.x_porch")
    await ext.mirror.mirrored()
    said = [e for e in store.recent_log(500) if "scene configuration refused Cadence" in e["message"]]
    assert len(said) == 1
    assert main.ha_scenes is ext.ha_scenes


async def test_a_lone_engine_keeps_its_own_mirror_chain(engine, store, fake_ha, tmp_path):
    ext = _storyline(store, fake_ha, tmp_path)  # built on its own, not by a Site
    assert ext.ha_scenes is not engine.ha_scenes


async def test_each_storyline_runs_its_own_default(engine, store, fake_ha, tmp_path):
    """Each storyline's template picks its own shared chapter as its default; one storyline's chapter is not another's."""
    from .test_chapter_ends import _ch, at, clock
    from .test_default_chapter import _def, _tmpl

    _configure(engine, fake_ha)
    _def(engine, "glow", "Glow", "day_cloudy")
    _tmpl(engine, _ch("day", clock("08:00"), end=clock("12:00")), default="glow")
    ext = _storyline(store, fake_ha, tmp_path)
    _def(ext, "x_glow", "Porch glow", "x_late")
    x_day = ext.store.get("template", "x_day")
    x_day["chapters"][0]["end"] = {"kind": "clock", "time": "06:00"}
    x_day["default_chapter"] = "glow"  # main's chapter: not one the exterior can read
    ext.store.put("template", "x_day", x_day)
    _freeze(ext, at(12, 5))
    fake_ha.calls.clear()
    await ext.tick()
    assert fake_ha.calls == [] and ext.last_status.beneath is None and ext.last_status.chapter is None
    x_day["default_chapter"] = "x_glow"
    ext.store.put("template", "x_day", x_day)
    for eng in (engine, ext):
        _freeze(eng, at(12, 5))
        fake_ha.calls.clear()
        await eng.tick()
        sent = [t for d, sv, t, _ in fake_ha.calls if (d, sv) == ("scene", "turn_on")]
        if eng is engine:
            assert engine.look_on.record["chapter_id"] == "default:glow" and engine.last_status.beneath["name"] == "Glow"
            assert sent == [{"entity_id": "scene.day_cloudy"}]
        else:
            assert ext.look_on.record["chapter_id"] == "default:x_glow" and ext.last_status.beneath["name"] == "Porch glow"
            assert sent == [{"entity_id": "scene.x_late"}]
    assert store.get("runtime:exterior", "state")["applied"]["chapter_id"] == "default:x_glow"
    assert (store.get("runtime", "state") or {})["applied"]["chapter_id"] == "default:glow"


async def test_an_empty_default_switches_off_only_its_own_storylines_lamps(engine, store, fake_ha, tmp_path):
    """The exterior's default is empty: when it takes over, every lamp of the exterior's groups goes off, and a lamp of
    main's groups, on, is not touched, though nothing names it."""
    from .test_chapter_ends import at

    _configure(engine, fake_ha)
    for eid in ("light.hall", "light.porch", "light.path"):
        fake_ha.lamp(eid, "on", brightness=200, **CT)
    lamp_editing.save_lamp_group(engine, LampGroup(id="hall", name="Hall", entities=["light.hall"]))
    ext = _storyline(store, fake_ha, tmp_path)
    lamp_editing.save_lamp_group(ext, LampGroup(id="porch", name="Porch", entities=["light.porch", "light.path"]))
    ext.store.put("chapter", "x_dark", {"id": "x_dark", "name": "Dark", "variants": []})
    x_day = ext.store.get("template", "x_day")
    x_day["chapters"][0]["end"] = {"kind": "clock", "time": "06:00"}
    x_day["default_chapter"] = "x_dark"
    ext.store.put("template", "x_day", x_day)
    _freeze(ext, at(12, 5))
    fake_ha.calls.clear()
    await ext.tick()
    await ext.lamps.settle()
    assert ext.look_on.record["chapter_id"] == "default:x_dark"
    assert fake_ha.state("light.porch") == "off" and fake_ha.state("light.path") == "off"
    assert fake_ha.attr("light.hall", "brightness") == 200
    assert not [c for c in fake_ha.calls if c[0] == "light" and "light.hall" in c[2]["entity_id"]]


async def test_each_storyline_keeps_its_own_night(engine, store, fake_ha, tmp_path):
    """Main's Late starts at 01:00, marked after midnight; the exterior's chapter of the same id waits for the building to be
    asleep from 00:30, marked too. Each runs in its own storyline's night, is remembered and dated there, and neither
    starts, holds or dates the other's."""
    from .test_after_midnight import LATE, _night
    from .test_chapter_ends import D, at

    _night(engine, fake_ha)
    ext = _storyline(store, fake_ha, tmp_path)
    x_day = ext.store.get("template", "x_day")
    late = {"id": "late", "name": "Porch late", "variants": [{"key": "on", "label": "On", "scene_ids": ["x_late"]}]}
    x_day["chapters"] = [
        {**x_day["chapters"][0], "id": "dusk", "start": {"kind": "clock", "time": "19:00"}},
        {**late, "start": {"kind": "asleep", "earliest": "00:30", "latest": "04:00", "after_midnight": True}},
    ]
    ext.store.put("template", "x_day", x_day)
    s = ext.settings()
    s.asleep_entity = "binary_sensor.asleep"
    ext.save_settings(s)
    fake_ha.set("binary_sensor.asleep", "off")
    x_late = ("scene", "turn_on", {"entity_id": "scene.x_late"}, None)

    async def both(when) -> list:
        n = len(fake_ha.calls)
        for eng in (engine, ext):
            _freeze(eng, when)
            await eng.tick()
        return fake_ha.calls[n:]

    await both(at(23, 35))
    sent = await both(at(1, 0, day=23))
    assert LATE in sent and x_late not in sent
    assert engine.last_status.chapter["id"] == "late" and ext.last_status.chapter["id"] == "dusk"
    fake_ha.set("binary_sensor.asleep", "on")
    sent = await both(at(2, 0, day=23))
    assert sent == [x_late]
    assert ext.remembered.triggered == {f"{D}|late": at(2, 0, day=23).isoformat()} and engine.remembered.triggered == {}
    assert ext.last_status.chapter["id"] == "late" and engine.last_status.chapter["id"] == "late"
    assert (store.get("runtime", "state")["applied"]["date"], store.get("runtime:exterior", "state")["applied"]["date"]) == (D, D)
    assert await both(at(3, 0, day=23)) == []


async def test_each_storyline_starts_by_light_on_its_own(engine, store, fake_ha, tmp_path):
    """Main's Dusk starts by light below 40 lx, the exterior's below 10 lx, on the site's one light sensor. Each engine has its
    own sky and its own record: at 30 lx from 17:00 main's Dusk starts at 17:15 (trusted after a whole smoothing time) and the
    exterior's does not; the exterior, ticking from 17:30 at 5 lx, starts its own at 17:45, by its own reading. Neither starts,
    records or says the other's. (On the fixed UTC-7 clock of the start-by-light tests: no time depends on time-zone data.)"""
    from .test_chapter_ends import D
    from .test_start_by_light import DUSK_FADE, _by_light, _dusk_day, _fixed_clock, _lux, at

    _fixed_clock(engine, fake_ha)
    _dusk_day(engine, fake_ha)
    ext = _storyline(store, fake_ha, tmp_path)
    x_day = ext.store.get("template", "x_day")
    night = x_day["chapters"][0]
    x_day["chapters"] = [
        {**night, "id": "day", "name": "Day", "start": {"kind": "clock", "time": "08:00"}},
        {
            "id": "dusk",
            "name": "Porch dusk",
            "start": {"kind": "sun", "sun_event": "dusk", "light_lux": 10},
            "variants": [{"key": "on", "label": "On", "scene_ids": ["x_late"]}],
        },
    ]
    ext.store.put("template", "x_day", x_day)
    s = ext.settings()
    s.sky.lux_entity = "sensor.lux"
    ext.save_settings(s)
    x_late = ("scene", "turn_on", {"entity_id": "scene.x_late"}, None)
    _lux(fake_ha, 30)
    for minute in range(0, 30):
        _freeze(engine, at(17, minute))
        await engine.tick()
    assert engine.remembered.triggered == {f"{D}|dusk": at(17, 15).isoformat()} and DUSK_FADE in fake_ha.calls
    _lux(fake_ha, 5)
    seen = []
    for minute in range(30, 50):
        for eng in (engine, ext):
            _freeze(eng, at(17, minute))
            await eng.tick()
        seen.append((minute, ext.last_status.chapter["id"]))
    assert [m for m, cid in seen if cid == "dusk"][0] == 45 and x_late in fake_ha.calls
    assert ext.remembered.triggered == {f"{D}|dusk": at(17, 45).isoformat()} and engine.remembered.triggered == {f"{D}|dusk": at(17, 15).isoformat()}
    assert store.get("runtime:exterior", "state")["triggered"] == ext.remembered.triggered
    assert store.get("runtime", "state")["triggered"] == engine.remembered.triggered
    assert _by_light(engine) == ["'Dusk' started by light: 30 lx (the sun time was 19:43)"]
    assert _by_light(ext) == ["'Porch dusk' started by light: 5 lx (the sun time was 19:43)"]
