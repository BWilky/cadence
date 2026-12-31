"""Run only when occupied with lamps: they fade off with the building, come back with it, and count towards dark."""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest

from cadence.engine.engine import KIND_PLAN, KIND_TEMPLATE, Engine
from cadence.models import LampColour, LampGroup, LampLevel, LampScene
from cadence.services import lamp_editing, planner

from .conftest import quick_lamp_checks
from .test_engine import _freeze
from .test_lamps_engine import CT, _give
from .test_presence import NINE, OFF, OFF_LED, SENSOR
from .test_presence import _setup as presence_setup

START = 1000.0  # the lamp runner's clock when a test begins
FADE_S = 600  # "fade off over" 10 minutes


@pytest.fixture(autouse=True)
def _quick_checks(monkeypatch):
    quick_lamp_checks(monkeypatch)


@pytest.fixture
def now() -> list[float]:
    return [START]


@pytest.fixture(autouse=True)
async def _no_task_left(engine):
    """Whatever a test leaves under way (a lamp fade, a check) is stopped and finished before the loop closes."""
    yield
    engine.lamps.stop_all()
    await engine.lamps.settle()


def _setup(engine, fake_ha, now: list[float], **kw) -> None:
    """test_presence's building (the off scene `all_off`, its LED, the motion sensor) with lamps light.a and light.b in
    one group: `all_off` owns both at 0, and the day's look (day_sunny) takes light.a to 40% at 2700 K. Chapters change
    without a fade, so the look's lamps arrive as a burst. The lamp runner reads the clock the test moves."""
    presence_setup(engine, fake_ha, **kw)
    for eid in ("light.a", "light.b"):
        fake_ha.lamp(eid)
    lamp_editing.save_lamp_group(engine, LampGroup(id="lounge", name="Lounge", entities=["light.a", "light.b"], min_percent=10))
    lamp_editing.save_lamp_scene(
        engine, LampScene(id="up", name="Lamps up", tone=LampColour(kelvin=2700), levels={"light.a": LampLevel(brightness=40)})
    )
    lamp_editing.save_lamp_scene(
        engine, LampScene(id="down", name="Lamps down", levels={"light.a": LampLevel(brightness=0), "light.b": LampLevel(brightness=0)})
    )
    _give(engine, "day_sunny", "up")
    _give(engine, "all_off", "down")
    for doc in engine.store.list(KIND_TEMPLATE):
        for ch in doc["chapters"]:
            ch["fade_minutes"] = 0
        engine.store.put(KIND_TEMPLATE, doc["id"], doc)
    engine.lamps.clock = lambda: now[0]


async def _in_use(engine, fake_ha, now, **kw) -> None:
    """Someone was there at nine: the look is up, light.a at 40%. The sensor has just gone quiet."""
    _setup(engine, fake_ha, now, led="off", sensor="on", **kw)
    await engine.tick()
    await engine.lamps.settle()
    assert fake_ha.attr("light.a", "brightness") == 102
    await fake_ha.fire(SENSOR, "off")
    fake_ha.calls.clear()


async def _fading(engine, fake_ha, now, **kw) -> None:
    """Quiet past the hour's timeout: the building is fading off, light.a with it."""
    await _in_use(engine, fake_ha, now, **kw)
    _freeze(engine, NINE + timedelta(minutes=61))
    await engine.tick()
    assert engine.only_occupied.record.state == "fading_off"


async def _step(engine, now, t: float) -> None:
    """Move the lamp runner's clock to `t`, take one pass of the fade there, and let its sends land."""
    now[0] = t
    await engine.lamps.step(t)
    await engine.lamps.settle()


async def _empty_by_hand_light(engine, fake_ha, now) -> int:
    """An empty building, dark and seen so; then light.b is switched on at its own switch. Returns where the calls
    stood before."""
    _setup(engine, fake_ha, now)
    await engine.tick()
    assert engine.only_occupied.record.state == "empty" and engine.only_occupied.record.led_confirmed
    n = len(fake_ha.calls)
    await fake_ha.fire("light.b", "on", **fake_ha.lamps["light.b"], brightness=255, **CT)
    await engine.tick()
    return n


def _lights_on(engine) -> int:
    return [e["type"] for e in engine.day_journal.record.events].count("lights_on")


# ----------------------------------------------------------------------------- fade-off and coming back
async def test_fade_off_takes_the_lamps_down_too(engine, fake_ha, now):
    await _fading(engine, fake_ha, now)
    assert engine.only_occupied.record.state == "fading_off" and engine.lamps.fading
    assert engine.only_occupied.record.lamp_snapshot["light.a"]["brightness"] == 40
    assert engine.only_occupied.record.lamp_snapshot["light.a"]["colour"]["kelvin"] == 2700  # with its tone
    assert engine.only_occupied.record.lamp_snapshot["light.b"]["brightness"] == 0
    await _step(engine, now, START + FADE_S / 2)
    assert fake_ha.attr("light.a", "brightness") == 51  # half way down the line, at 20%


async def test_lamps_alone_are_enough_to_fade_off(engine, fake_ha, now):
    await _in_use(engine, fake_ha, now)
    fake_ha.lutron_scenes = {}  # no Lutron fade can start
    _freeze(engine, NINE + timedelta(minutes=61))
    await engine.tick()
    assert engine.only_occupied.record.state == "fading_off" and engine.lamps.fading
    assert OFF in fake_ha.calls  # the keypad scene is pressed directly, as for any scene that cannot fade
    await _step(engine, now, START + FADE_S + 1)  # the lamp fade lands
    _freeze(engine, NINE + timedelta(minutes=72))  # past the fade-off's end
    await engine.tick()
    await engine.lamps.settle()
    assert engine.only_occupied.record.state == "empty" and fake_ha.state("light.a") == "off"


async def test_neither_fading_fires_the_off_scene_and_bursts_the_lamps(engine, fake_ha, now):
    await _in_use(engine, fake_ha, now, fade_off_minutes=0.5)  # under a minute: nothing fades
    _freeze(engine, NINE + timedelta(minutes=61))
    await engine.tick()
    await engine.lamps.settle()
    assert engine.only_occupied.record.state == "empty" and not engine.lamps.fading
    assert OFF in fake_ha.calls and fake_ha.state("light.a") == "off"


async def test_arrival_during_fade_off_brings_lamps_back(engine, fake_ha, now):
    await _fading(engine, fake_ha, now)
    await _step(engine, now, START + 120)
    await _step(engine, now, START + 240)
    assert fake_ha.attr("light.a", "brightness") < 102
    _freeze(engine, NINE + timedelta(minutes=65))
    await fake_ha.fire(SENSOR, "on")
    await engine.tick()
    await engine.lamps.settle()
    assert engine.only_occupied.record.state == "in_use"
    assert not engine.lamps.fading and fake_ha.attr("light.a", "brightness") == 102


async def test_motion_during_fade_restores_lamps_set_by_hand(engine, fake_ha, now):
    await _in_use(engine, fake_ha, now)
    engine.hold.begin("dimmer moved")
    _freeze(engine, NINE + timedelta(minutes=61))
    await engine.tick()
    assert engine.only_occupied.record.state == "fading_off" and engine.only_occupied.record.by_hand and engine.lamps.fading
    await _step(engine, now, START + 300)
    assert fake_ha.attr("light.a", "brightness") == 51
    await fake_ha.fire(SENSOR, "on")
    await engine.tick()
    await engine.lamps.settle()
    assert engine.only_occupied.record.state == "in_use" and engine.hold.active
    assert not engine.lamps.fading
    assert fake_ha.attr("light.a", "brightness") == 102 and fake_ha.attr("light.a", "color_temp_kelvin") == 2700
    assert fake_ha.state("light.b") == "off"


async def test_lamp_touched_during_fade_off_stops_it(engine, fake_ha, now):
    await _fading(engine, fake_ha, now)
    await _step(engine, now, START + 300)
    t = NINE + timedelta(minutes=66)
    _freeze(engine, t)
    await fake_ha.fire("light.b", "on", **fake_ha.lamps["light.b"], brightness=255, **CT)
    assert engine.only_occupied.record.touched == ["light.b"]
    await engine.tick()
    assert engine.only_occupied.record.state == "fading_off"  # still collecting what was changed
    _freeze(engine, t + timedelta(seconds=3))
    await engine.tick()
    await engine.lamps.settle()
    assert engine.only_occupied.record.state == "in_use" and engine.hold.active
    assert fake_ha.attr("light.b", "brightness") == 255 and fake_ha.attr("light.a", "brightness") == 102
    assert not engine.lamps.fading


async def test_a_fading_lamp_touched_stops_the_fade_off_and_stays(engine, fake_ha, now):
    await _fading(engine, fake_ha, now)
    await _step(engine, now, START + 300)  # light.a has been sent a step of the fade
    t = NINE + timedelta(minutes=66)
    _freeze(engine, t)
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=200, **CT)
    assert engine.only_occupied.record.touched == ["light.a"] and "light.a" in engine.lamps.by_hand
    _freeze(engine, t + timedelta(seconds=3))
    await engine.tick()
    await engine.lamps.settle()
    assert engine.only_occupied.record.state == "in_use" and engine.hold.active
    assert fake_ha.attr("light.a", "brightness") == 200


async def _activate(fake_ha, scene_id: str) -> None:
    """Something other than Cadence activates the Home Assistant scene mirroring this lamp scene."""
    entity, config = f"scene.lamps_{scene_id}", {"id": f"cadence_lamps_{scene_id}"}
    fake_ha.set(entity, "2026-12-15T20:00:00+00:00", **config)
    await fake_ha.fire(entity, "2026-12-16T12:00:00+00:00", **config)


async def test_an_activated_scene_bringing_a_lamp_up_stops_the_fade_off(engine, fake_ha, now):
    await _fading(engine, fake_ha, now)
    lamp_editing.save_lamp_scene(engine, LampScene(id="reading", name="Reading", levels={"light.b": LampLevel(brightness=100)}))
    await _step(engine, now, START + 300)
    t = NINE + timedelta(minutes=66)
    _freeze(engine, t)
    await _activate(fake_ha, "reading")
    await fake_ha.fire("light.b", "on", **fake_ha.lamps["light.b"], brightness=255, **CT)  # then Home Assistant sends it
    assert engine.only_occupied.record.touched == ["light.b"]
    _freeze(engine, t + timedelta(seconds=3))
    await engine.tick()
    await engine.lamps.settle()
    assert engine.only_occupied.record.state == "in_use" and engine.hold.active
    assert fake_ha.attr("light.b", "brightness") == 255 and fake_ha.attr("light.a", "brightness") == 102  # the rest go back


async def test_an_activated_all_off_scene_lets_the_fade_off_finish(engine, fake_ha, now):
    await _in_use(engine, fake_ha, now)
    fake_ha.lutron_scenes = {}  # the lamps alone fade
    _freeze(engine, NINE + timedelta(minutes=61))
    await engine.tick()
    assert engine.only_occupied.record.state == "fading_off" and engine.lamps.fading
    await _step(engine, now, START + 300)
    _freeze(engine, NINE + timedelta(minutes=66))
    await _activate(fake_ha, "down")  # an off button's script
    await fake_ha.fire("light.a", "off", **fake_ha.lamps["light.a"])
    await engine.lamps.settle()
    assert engine.only_occupied.record.touched == [] and {"light.a", "light.b"} <= engine.lamps.by_hand
    await engine.tick()
    assert engine.only_occupied.record.state == "fading_off"
    await _step(engine, now, START + FADE_S + 1)
    _freeze(engine, NINE + timedelta(minutes=72))  # past the fade-off's end
    await engine.tick()
    await engine.lamps.settle()
    assert engine.only_occupied.record.state == "empty" and fake_ha.state("light.a") == "off" and not engine.hold.active


async def test_a_lamp_changed_by_hand_in_use_is_no_fade_off_touch(engine, fake_ha, now):
    await _in_use(engine, fake_ha, now)
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=200, **CT)
    assert "light.a" in engine.lamps.by_hand  # changed by hand, as any time
    assert engine.only_occupied.record.touched == [] and engine.only_occupied.record.touched_at is None  # but there is no fade-off to stop


async def test_a_lost_lamp_fade_is_backed_up_at_the_end(engine, fake_ha, now):
    await _fading(engine, fake_ha, now)
    await _step(engine, now, START + 300)
    engine.lamps.stop()  # the fade is lost part-way (as a broken step ends it)
    assert fake_ha.attr("light.a", "brightness") == 51
    _freeze(engine, NINE + timedelta(minutes=72))
    await engine.tick()
    await engine.lamps.settle()
    assert engine.only_occupied.record.state == "empty" and fake_ha.state("light.a") == "off"


async def test_the_backup_leaves_a_landing_fade_alone(engine, fake_ha, now, monkeypatch):
    await _fading(engine, fake_ha, now)
    quick_lamp_checks(monkeypatch, (0.5, 1.0, 1.5))  # the landing's check is still to come at the tick
    now[0] = START + FADE_S + 1
    await engine.lamps.step(now[0])  # lands: the off burst goes out, and its check waits
    await asyncio.sleep(0.01)
    assert fake_ha.state("light.a") == "off"
    _freeze(engine, NINE + timedelta(minutes=72))
    await engine.tick()
    await engine.lamps.settle()
    assert engine.only_occupied.record.state == "empty" and fake_ha.state("light.a") == "off"
    offs = [c for c in fake_ha.calls if c[:2] == ("light", "turn_off") and "light.a" in c[2]["entity_id"]]
    assert len(offs) == 1  # the landing only: not sent again, its check not cut short


async def test_lamps_go_back_when_a_template_change_waits_for_the_next_chapter(engine, fake_ha, now):
    await _fading(engine, fake_ha, now)
    await _step(engine, now, START + 300)
    assert fake_ha.attr("light.a", "brightness") == 51
    plan = planner.detach_day(engine, NINE.date())
    plan.presence.enabled = False  # the day stops running only when occupied ...
    engine.store.put(KIND_PLAN, plan.date, plan.model_dump())
    engine.template_change.waiting = {"when": "next_chapter", "music": "auto", "changed": True, "fade_seconds": 0}  # ... from the next chapter
    await engine.tick()
    await engine.lamps.settle()
    assert engine.only_occupied.record is None and engine.only_occupied.off_lamps == set()
    assert fake_ha.attr("light.a", "brightness") == 102 and fake_ha.attr("light.a", "color_temp_kelvin") == 2700
    assert engine.lamps.targets["light.a"].brightness == 40  # not the off scene's 0
    assert ("light", "turn_on", {"entity_id": ["light.bar"]}, {"brightness": 128, "transition": 2}) in fake_ha.calls


async def test_lamps_alone_go_back_when_a_template_change_waits(engine, fake_ha, now):
    await _in_use(engine, fake_ha, now)
    fake_ha.lutron_scenes = {}  # the off scene fades lamps only: its Lutron snapshot is empty
    _freeze(engine, NINE + timedelta(minutes=61))
    await engine.tick()
    assert engine.only_occupied.record.state == "fading_off" and engine.only_occupied.record.snapshot == {}
    await _step(engine, now, START + 300)
    plan = planner.detach_day(engine, NINE.date())
    plan.presence.enabled = False
    engine.store.put(KIND_PLAN, plan.date, plan.model_dump())
    engine.template_change.waiting = {"when": "next_chapter", "music": "auto", "changed": True, "fade_seconds": 0}
    await engine.tick()
    await engine.lamps.settle()
    assert fake_ha.attr("light.a", "brightness") == 102


async def test_the_lamp_snapshot_survives_a_restart(engine, fake_ha, store, now):
    await _in_use(engine, fake_ha, now)
    engine.hold.begin("dimmer moved")
    _freeze(engine, NINE + timedelta(minutes=61))
    await engine.tick()
    assert engine.only_occupied.record.state == "fading_off" and engine.only_occupied.record.by_hand
    await _step(engine, now, START + 300)
    await engine.stop()  # the add-on restarts mid fade-off
    await engine.lamps.settle()
    again = Engine(fake_ha, store, engine.opts, lambda e: None)  # type: ignore[arg-type]
    again.lamps.clock = lambda: now[0]
    again.on_connection(True)
    _freeze(again, NINE + timedelta(minutes=65))
    try:
        assert again.only_occupied.record.lamp_snapshot["light.a"]["brightness"] == 40 and again.lamps.fading
        await fake_ha.fire(SENSOR, "on")  # someone turns up; the lights were set by hand
        await again.tick()
        await again.lamps.settle()
        assert again.only_occupied.record.state == "in_use" and again.hold.active
        assert fake_ha.attr("light.a", "brightness") == 102
    finally:
        again.lamps.stop_all()
        await again.lamps.settle()


# ----------------------------------------------------------------------------- when the building counts as dark
async def test_a_lamp_coming_on_wakes_an_empty_building_by_hand(engine, fake_ha, now):
    n = await _empty_by_hand_light(engine, fake_ha, now)
    assert engine.only_occupied.record.state == "in_use" and engine.hold.active
    assert not [c for c in fake_ha.calls[n:] if c[:2] == ("scene", "turn_on")]  # the building was not lit
    assert _lights_on(engine) == 1
    _freeze(engine, NINE + timedelta(minutes=61))  # quiet past the timeout
    await engine.tick()
    assert engine.only_occupied.record.state == "fading_off" and engine.lamps.fading
    await _step(engine, now, START + FADE_S + 1)  # the lamp fade lands
    _freeze(engine, NINE + timedelta(minutes=72))
    await engine.tick()
    assert fake_ha.state("light.b") == "off" and engine.only_occupied.record.state == "empty"
    await engine.tick()
    assert engine.only_occupied.record.led_confirmed and not engine.hold.active


async def test_lamp_switched_off_again_returns_to_empty(engine, fake_ha, now):
    await _empty_by_hand_light(engine, fake_ha, now)
    assert engine.only_occupied.record.state == "in_use"
    await fake_ha.fire("light.b", "off", **fake_ha.lamps["light.b"])
    await engine.tick()
    assert engine.only_occupied.record.state == "empty" and not engine.hold.active


async def test_a_lamp_gone_unavailable_was_not_switched_off_by_hand(engine, fake_ha, now):
    await _empty_by_hand_light(engine, fake_ha, now)
    assert engine.only_occupied.record.state == "in_use"
    await fake_ha.fire("light.b", "unavailable")
    await engine.tick()
    assert engine.only_occupied.record.state == "in_use"  # it fades off with the timeout, as usual


async def test_lamps_dropping_off_together_do_not_empty_the_building(engine, fake_ha, now):
    await _in_use(engine, fake_ha, now)
    await engine.tick()
    await fake_ha.fire(OFF_LED, "on")  # the Lutron lights are off: only light.a is lit
    await engine.tick()
    assert engine.only_occupied.record.state == "in_use"
    before, hold = _lights_on(engine), engine.hold.reason  # (the keypad's off button pressed by hand holds the look)
    last = dict(fake_ha.states["light.a"]["attributes"])
    for eid in ("light.a", "light.b"):  # the network drops: every lamp is unavailable for a while
        await fake_ha.fire(eid, "unavailable")
    _freeze(engine, NINE + timedelta(minutes=5))
    await engine.tick()
    assert engine.only_occupied.record.state == "in_use"
    await fake_ha.fire("light.a", "on", **last)  # and back as they were
    await fake_ha.fire("light.b", "off", **fake_ha.lamps["light.b"])
    await engine.tick()
    await engine.lamps.settle()
    assert engine.only_occupied.record.state == "in_use" and engine.hold.reason == hold
    assert _lights_on(engine) == before  # nobody switched a light on: no new hold


async def test_after_the_fade_off_an_unavailable_lamp_still_counts_as_off(engine, fake_ha, now):
    await _fading(engine, fake_ha, now)
    await fake_ha.fire("light.a", "unavailable")
    await _step(engine, now, START + FADE_S + 1)  # the lamp fade lands; light.a is owed its level
    _freeze(engine, NINE + timedelta(minutes=72))
    await engine.tick()
    assert engine.only_occupied.record.state == "empty"
    await fake_ha.fire(OFF_LED, "on")  # the Lutron side has gone dark
    await engine.tick()
    assert engine.only_occupied.is_dark(OFF_LED) is True and engine.only_occupied.record.led_confirmed


async def test_lutron_off_by_hand_with_lamps_on_is_not_empty(engine, fake_ha, now):
    await _in_use(engine, fake_ha, now)
    await engine.tick()
    await fake_ha.fire(OFF_LED, "on")  # every Lutron light switched off at the wall; light.a is still on
    await engine.tick()
    assert engine.only_occupied.record.state == "in_use"
    _freeze(engine, NINE + timedelta(minutes=61))  # the usual timeout takes the lamps off
    await engine.tick()
    assert engine.only_occupied.record.state == "fading_off" and engine.lamps.fading


async def test_a_lamp_stuck_on_cannot_loop_the_building(engine, fake_ha, now):
    await _in_use(engine, fake_ha, now)
    fake_ha.deaf = {"light.a"}  # misses every command from here on
    before = _lights_on(engine)
    _freeze(engine, NINE + timedelta(minutes=61))
    await engine.tick()
    assert engine.only_occupied.record.state == "fading_off"
    await _step(engine, now, START + FADE_S + 1)  # lands, re-sends three times, gives up
    assert fake_ha.state("light.a") == "on"
    _freeze(engine, NINE + timedelta(minutes=72))
    await engine.tick()
    assert engine.only_occupied.record.state == "empty"
    await fake_ha.fire(OFF_LED, "on")  # the Lutron side has gone dark
    for minutes in (73, 74, 90, 150):
        _freeze(engine, NINE + timedelta(minutes=minutes))
        await engine.tick()
    assert engine.only_occupied.record.state == "empty" and not engine.only_occupied.record.led_confirmed and not engine.hold.active
    assert _lights_on(engine) == before


async def test_a_lamp_outside_the_off_scene_does_not_hold_the_building(engine, fake_ha, now):
    _setup(engine, fake_ha, now)
    fake_ha.lamp("light.c", "on", brightness=255)
    lamp_editing.save_lamp_group(engine, LampGroup(id="lounge", name="Lounge", entities=["light.a", "light.b", "light.c"], min_percent=10))
    await engine.tick()
    assert engine.only_occupied.record.state == "empty" and engine.only_occupied.record.led_confirmed
    engine._wake.clear()
    await fake_ha.fire("light.c", "off", **fake_ha.lamps["light.c"])
    await fake_ha.fire("light.c", "on", **fake_ha.lamps["light.c"], brightness=255)
    assert not engine._wake.is_set()  # not one of the off scene's: nothing to look at
    await engine.tick()
    await engine.tick()
    assert engine.only_occupied.record.state == "empty" and not engine.hold.active


async def test_an_off_scene_lamp_going_on_or_off_wakes_the_engine(engine, fake_ha, now):
    _setup(engine, fake_ha, now)
    await engine.tick()
    assert engine.only_occupied.off_lamps == {"light.a", "light.b"}
    engine._wake.clear()
    await fake_ha.fire("light.b", "on", **fake_ha.lamps["light.b"], brightness=255)
    assert engine._wake.is_set()
    engine._wake.clear()
    await fake_ha.fire("light.b", "on", **fake_ha.lamps["light.b"], brightness=100)  # brighter or dimmer: no news
    assert not engine._wake.is_set()
    await fake_ha.fire("light.b", "off", **fake_ha.lamps["light.b"])
    assert engine._wake.is_set()


# ----------------------------------------------------------------------------- a lamp error never stops the building
async def test_a_lamp_error_never_stops_the_fade_off_or_the_return(engine, fake_ha, now, monkeypatch):
    await _in_use(engine, fake_ha, now)
    engine.hold.begin("dimmer moved")

    def broken(*_args, **_kwargs):
        raise RuntimeError("lamps broke")

    for name in ("apply", "stop", "restore"):
        monkeypatch.setattr(engine.lamps, name, broken)
    _freeze(engine, NINE + timedelta(minutes=61))
    await engine.tick()
    assert engine.only_occupied.record.state == "fading_off"  # the Lutron fade started
    assert ("lutron_scene_fade", "fade_to_scene", None, {"scene": "scene.all_off", "duration": 600}) in fake_ha.calls
    await fake_ha.fire(SENSOR, "on")
    await engine.tick()
    assert engine.only_occupied.record.state == "in_use" and engine.hold.active
    assert ("light", "turn_on", {"entity_id": ["light.bar"]}, {"brightness": 128, "transition": 2}) in fake_ha.calls
    failed = [e for e in engine.store.recent_log() if e["message"].startswith("Lamps not sent their levels")]
    assert len(failed) == 2  # the fade-off and the restore
    stopped = [e for e in engine.store.recent_log() if e["message"].startswith("The lamp fade could not be stopped")]
    assert len(stopped) == 1 and stopped[0]["level"] == "warning"


async def test_a_lamp_the_off_scene_leaves_on_does_not_hold_the_building(engine, fake_ha, now):
    await _in_use(engine, fake_ha, now)
    night = LampScene(id="down", name="Lamps down", levels={"light.a": LampLevel(brightness=0), "light.b": LampLevel(brightness=10)})
    lamp_editing.save_lamp_scene(engine, night)  # the off scene keeps light.b on as a night light
    _freeze(engine, NINE + timedelta(minutes=61))
    await engine.tick()
    assert engine.only_occupied.record.state == "fading_off" and engine.only_occupied.off_lamps == {"light.a"}
    await _step(engine, now, START + FADE_S + 1)  # lands: light.a off, light.b at 10%
    assert fake_ha.state("light.a") == "off" and fake_ha.attr("light.b", "brightness") == 26
    _freeze(engine, NINE + timedelta(minutes=72))
    await engine.tick()
    assert engine.only_occupied.record.state == "empty"
    await fake_ha.fire(OFF_LED, "on")  # the Lutron side has gone dark
    for minutes in (73, 74, 90):
        _freeze(engine, NINE + timedelta(minutes=minutes))
        await engine.tick()
    assert engine.only_occupied.is_dark(OFF_LED) is True and engine.only_occupied.record.led_confirmed
    assert engine.only_occupied.record.state == "empty" and not engine.hold.active and fake_ha.state("light.b") == "on"
