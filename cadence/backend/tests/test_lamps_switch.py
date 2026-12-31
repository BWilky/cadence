"""A switch in a lamp group: on or off, switched with its own service, through the burst, the check and a fade."""

import asyncio
from dataclasses import asdict

import pytest

from cadence.engine.engine import KIND_TEMPLATE
from cadence.engine.sending.lamp_runner import LampRunner
from cadence.engine.sending.lamps import SWITCH_CAPS, LampTarget, caps_for, command
from cadence.models import LampColour, LampGroup, LampLevel, LampScene
from cadence.services import lamp_editing

from .conftest import quick_lamp_checks
from .test_engine import _configure, _freeze
from .test_lamps_engine import NINE, _give


@pytest.fixture(autouse=True)
def _quick_checks(monkeypatch):
    quick_lamp_checks(monkeypatch)


def _runner(fake_ha, dry: bool = False) -> LampRunner:
    if "light.a" not in fake_ha.lamps:
        fake_ha.lamp("light.a")
    if "switch.s" not in fake_ha.switches:
        fake_ha.switch("switch.s")
    groups = [LampGroup(id="g", name="G", entities=["light.a", "switch.s"], min_percent=10)]
    logged: list[dict] = []
    r = LampRunner(
        fake_ha,
        lambda level, message, detail=None: logged.append({"level": level, "message": message, "detail": detail}),
        lambda: dry,
        lambda: groups,
        lambda: None,
    )
    r.logged = logged  # type: ignore[attr-defined]
    fake_ha.on_state(r.on_state)
    return r


def _switch_calls(fake_ha, service: str | None = None) -> list[tuple]:
    return [c for c in fake_ha.calls if c[0] == "switch" and (service is None or c[1] == service)]


def test_a_group_takes_switches_and_refuses_other_things():
    LampGroup(id="g", name="G", entities=["light.a", "switch.s"])
    with pytest.raises(ValueError, match="lights and switches only"):
        LampGroup(id="g", name="G", entities=["fan.f"])


def test_a_switch_can_only_be_on_or_off():
    assert caps_for("switch.s", {}) == SWITCH_CAPS
    assert command(LampTarget(40, LampColour(kelvin=2700)), SWITCH_CAPS) == ("turn_on", {})
    assert command(LampTarget(0, None), SWITCH_CAPS) == ("turn_off", {})
    assert caps_for("light.a", {"supported_color_modes": ["brightness"]}).dim


async def test_a_burst_switches_a_switch_with_its_own_service(fake_ha):
    r = _runner(fake_ha)
    r.apply({"light.a": LampTarget(40, None), "switch.s": LampTarget(100, None)})
    await r.settle()
    assert ("switch", "turn_on", {"entity_id": ["switch.s"]}, None) in fake_ha.calls
    assert not [c for c in fake_ha.calls if c[0] == "light" and "switch.s" in c[2]["entity_id"]]
    assert fake_ha.state("switch.s") == "on"


async def test_a_light_and_a_switch_asked_the_same_do_not_share_a_call(fake_ha):
    # light.onoff has supported_color_modes ["onoff"]: its command is ("turn_on", {}) too
    fake_ha.lamp("light.onoff", modes=("onoff",))
    r = _runner(fake_ha)
    r.apply({"light.onoff": LampTarget(100, None), "switch.s": LampTarget(100, None)})
    await r.settle()
    assert ("light", "turn_on", {"entity_id": ["light.onoff"]}, None) in fake_ha.calls
    assert ("switch", "turn_on", {"entity_id": ["switch.s"]}, None) in fake_ha.calls
    assert len([c for c in fake_ha.calls if c[1] == "turn_on"]) == 2


async def test_a_switch_that_missed_is_switched_again(fake_ha, slow_checks):
    r = _runner(fake_ha)
    fake_ha.deaf = {"switch.s"}
    r.apply({"switch.s": LampTarget(100, None)})
    await asyncio.sleep(0.1)
    fake_ha.deaf = set()  # deaf for the burst, hearing by the first check
    await r.settle()
    assert len(_switch_calls(fake_ha, "turn_on")) == 2  # the burst, and exactly one re-send
    assert fake_ha.state("switch.s") == "on"
    assert any("1 lamp needed a second send" in e["message"] for e in r.logged)


async def test_a_switch_out_of_reach_is_owed_and_switched_when_it_is_back(fake_ha):
    r = _runner(fake_ha)
    fake_ha.set("switch.s", "unavailable")
    r.running = True
    r.apply({"switch.s": LampTarget(100, None)})
    await r.settle()
    assert "switch.s" in r.owed and not _switch_calls(fake_ha)
    old, new = fake_ha.set("switch.s", "off")
    assert r.on_state("switch.s", old, new) is None
    await r.settle()
    assert len(_switch_calls(fake_ha, "turn_on")) == 1
    assert fake_ha.state("switch.s") == "on" and "switch.s" not in r.owed


async def test_a_switch_going_on_switches_at_the_fades_first_step(fake_ha):
    now = [1000.0]
    r = _runner(fake_ha)
    r.clock = lambda: now[0]
    assert r.apply({"switch.s": LampTarget(100, None)}, 120) is True
    assert not _switch_calls(fake_ha)
    now[0] = 1001.0
    await r.step(now[0])
    await r.settle()
    assert len(_switch_calls(fake_ha, "turn_on")) == 1 and fake_ha.state("switch.s") == "on"
    r.stop_all()
    await r.settle()


async def test_a_switch_going_off_switches_when_the_fade_lands(fake_ha):
    fake_ha.switch("switch.s", "on")
    now = [1000.0]
    r = _runner(fake_ha)
    r.clock = lambda: now[0]
    assert r.apply({"switch.s": LampTarget(0, None)}, 120) is True
    ends = r.fade.ends
    now[0] = 1060.0
    await r.step(now[0])
    await r.settle()
    assert not _switch_calls(fake_ha) and fake_ha.state("switch.s") == "on"  # no call before the end
    now[0] = ends
    await r.step(now[0])
    await r.settle()
    assert len(_switch_calls(fake_ha, "turn_off")) == 1 and fake_ha.state("switch.s") == "off"
    assert r.fade is None


async def test_a_switch_changed_at_its_own_button_is_by_hand(fake_ha):
    r = _runner(fake_ha)
    r.apply({"switch.s": LampTarget(100, None)})
    await r.settle()
    assert fake_ha.state("switch.s") == "on"
    old, new = fake_ha.set("switch.s", "off")  # no call of Cadence's behind it
    assert r.on_state("switch.s", old, new) == "by_hand"
    assert "switch.s" in r.by_hand
    line = [e for e in r.logged if "changed by hand" in e["message"]]
    assert len(line) == 1 and "Cadence sent on, it reports off" in line[0]["message"]
    assert line[0]["detail"]["sent"] == {"service": "switch.turn_on", "data": {}}


async def test_a_dry_run_says_the_switch_service(fake_ha):
    r = _runner(fake_ha, dry=True)
    r.apply({"light.a": LampTarget(40, None), "switch.s": LampTarget(100, None)})
    await r.settle()
    assert not fake_ha.calls
    dry = [e for e in r.logged if e["message"].startswith("DRY RUN")]
    assert len(dry) == 1
    assert {"service": "switch.turn_on", "entity_id": ["switch.s"], "data": {}} in dry[0]["detail"]["commands"]


# ----------------------------------------------------------------------------- the engine
def _switch_look(engine, fake_ha, state: str = "off"):
    """Lamps light.a and switch.s in one group; day_sunny's lamp scene takes light.a to 40% and switch.s to 100%."""
    _configure(engine, fake_ha)
    fake_ha.lamp("light.a")
    fake_ha.switch("switch.s", state)
    lamp_editing.save_lamp_group(engine, LampGroup(id="g", name="G", entities=["light.a", "switch.s"], min_percent=10))
    levels = {"light.a": LampLevel(brightness=40), "switch.s": LampLevel(brightness=100)}
    lamp_editing.save_lamp_scene(engine, LampScene(id="evening", name="Evening lamps", tone=LampColour(kelvin=2700), levels=levels))
    _give(engine, "day_sunny", "evening")
    for doc in engine.store.list(KIND_TEMPLATE):  # the look arrives as a burst
        for ch in doc["chapters"]:
            ch["fade_minutes"] = 0
        engine.store.put(KIND_TEMPLATE, doc["id"], doc)


async def test_the_look_switches_its_switch(engine, fake_ha):
    _switch_look(engine, fake_ha)
    _freeze(engine, NINE)
    await engine.tick()
    await engine.lamps.settle()
    assert _switch_calls(fake_ha, "turn_on") == [("switch", "turn_on", {"entity_id": ["switch.s"]}, None)]
    assert fake_ha.state("switch.s") == "on"
    assert not engine.lamps.by_hand


async def test_a_switch_changed_at_its_button_is_left_until_the_next_look(engine, fake_ha):
    _switch_look(engine, fake_ha)
    _freeze(engine, NINE)
    await engine.tick()
    await engine.lamps.settle()
    await fake_ha.fire("switch.s", "off")
    assert "switch.s" in engine.lamps.by_hand
    said = [e["message"] for e in engine.store.recent_log() if "changed by hand" in e["message"]]
    assert len(said) == 1 and said[0].startswith("switch.s was changed by hand") and said[0].endswith("left as it is until the next look")


async def test_the_live_rows_say_a_switch_cannot_dim(engine, fake_ha):
    _switch_look(engine, fake_ha, "on")
    row = next(r for r in lamp_editing.lamps_live(engine) if r["entity_id"] == "switch.s")
    assert row["can"] == asdict(SWITCH_CAPS) and row["can"]["dim"] is False
    assert row["reachable"] is True and row["level"].brightness == 100
    fake_ha.set("switch.s", "unavailable")
    row = next(r for r in lamp_editing.lamps_live(engine) if r["entity_id"] == "switch.s")
    assert row["can"] == asdict(SWITCH_CAPS) and row["reachable"] is False
    del fake_ha.states["switch.s"]
    row = next(r for r in lamp_editing.lamps_live(engine) if r["entity_id"] == "switch.s")
    assert row["can"] == asdict(SWITCH_CAPS) and row["reachable"] is False


async def test_a_switch_is_always_in_the_hand_watch(engine, fake_ha):
    _switch_look(engine, fake_ha)
    engine.look_watch.watch_again(())
    assert engine.hands._switches == {"switch.s"}
    engine.look_watch.watch_again({"switch.kp_other", "light.a"})
    assert engine.hands._switches == {"switch.s", "switch.kp_other"}


async def test_the_editor_diff_judges_a_switch_as_one_that_cannot_tone(engine, fake_ha):
    _switch_look(engine, fake_ha, "on")
    cooler = LampScene(
        id="evening",
        name="Evening lamps",
        tone=LampColour(kelvin=4000),
        levels={"light.a": LampLevel(brightness=40), "switch.s": LampLevel(brightness=100)},
    )
    by_lamp = {c["entity_id"]: c for c in lamp_editing.lamp_diff(engine, cooler)["changes"]}
    assert by_lamp["light.a"]["summary"] == "cooler 1300 K"
    assert by_lamp["switch.s"]["kind"] == "same" and by_lamp["switch.s"]["summary"] == ""  # a switch has no tone to change


async def test_a_keypad_light_cannot_be_a_lamp(engine, fake_ha):
    engine.store.put("scene", "kp", {"id": "kp", "name": "Day", "ha_scenes": [{"entity_id": "scene.kp_day", "led_entity": "switch.kp_day"}]})
    with pytest.raises(ValueError, match="is the keypad light of Day"):
        lamp_editing.save_lamp_group(engine, LampGroup(id="g", name="G", entities=["switch.kp_day"]))


async def test_a_stored_link_that_cannot_be_read_does_not_stop_a_group_being_saved(engine, fake_ha):
    engine.store.put(
        "scene",
        "kp",
        {"id": "kp", "name": "Day", "ha_scenes": [{"led_entity": "switch.no_scene"}, {"entity_id": "scene.kp_day", "led_entity": "switch.kp_day"}]},
    )
    lamp_editing.save_lamp_group(engine, LampGroup(id="g", name="G", entities=["light.a"]))  # ordinary lamps: saved
    assert engine.store.get("lamp_group", "g") is not None
    with pytest.raises(ValueError, match="is the keypad light of Day"):  # the readable link still guards its switch
        lamp_editing.save_lamp_group(engine, LampGroup(id="h", name="H", entities=["switch.kp_day"]))


# ------------------------------------------------------------------ what 0.22.0 left: a stored group with no name and no id
async def test_a_nameless_stored_group_is_named_by_its_key_and_can_be_saved_again(engine, store, fake_ha, tmp_path):
    store.put("storyline", "exterior", {"id": "exterior", "name": "Exterior"})
    store.put("lamp_group", "porch", {"entities": ["light.x"], "storyline_id": "exterior"})  # another storyline's: no name, no id
    store.put("lamp_group", "hall", {"entities": ["light.h"]})  # this storyline's: no name, no id
    with pytest.raises(ValueError, match=r"^light\.x is already in porch \(Exterior\)$"):
        lamp_editing.save_lamp_group(engine, LampGroup(id="new", name="New", entities=["light.x"]))
    with pytest.raises(ValueError, match=r"^light\.h is already in hall$"):
        lamp_editing.save_lamp_group(engine, LampGroup(id="new", name="New", entities=["light.h"]))
    lamp_editing.save_lamp_group(engine, LampGroup(id="hall", name="Hall", entities=["light.h"]))  # itself, by the key it is stored under
    assert store.get("lamp_group", "hall") == LampGroup(id="hall", name="Hall", entities=["light.h"]).model_dump()
