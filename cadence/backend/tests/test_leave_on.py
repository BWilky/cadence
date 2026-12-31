"""A light somebody switches on can stay on: on a chapter that puts its lights back with `leave_on`, a lamp the look has off
that is switched on at its own switch is left on until the next look, as on a chapter that carries on. Everything else such
a chapter puts back is put back as before, and without the switch nothing is different."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import timedelta

import pytest

from cadence.chapters import PLACE_FIELDS, SHARED_FIELDS
from cadence.engine import hands
from cadence.engine.by_hand import put_back
from cadence.engine.engine import KIND_TEMPLATE
from cadence.models import Chapter, ChapterDef, LampColour, LampGroup, LampLevel, LampScene, Variant, leaves_on
from cadence.services import lamp_editing
from cadence.store import KIND_RUNTIME

from .conftest import make_engine, quick_lamp_checks
from .test_chapter_ends import _ch, clock
from .test_default_chapter import _def, _tmpl
from .test_engine import _freeze
from .test_hand_changes import HALL, NAMES, NINE, _look_up, _said, _settle, _until
from .test_hands import _hear, call, ctx
from .test_lamps_engine import _give
from .test_put_back import _restores, _wall
from .test_shared_chapters_api import _site_client

DESK, CHANDELIER = "light.desk_lamp", "light.chandelier"
LAMP_NAMES = {DESK: "Desk Lamp", CHANDELIER: "Chandelier"}
CT = {"color_mode": "color_temp", "color_temp_kelvin": 2700}
AT_40 = {"brightness_pct": 40, "color_temp_kelvin": 2700}  # the look's level for the desk lamp
ON, DESK_BACK = "Chandelier switched on by hand", "Desk Lamp switched off by hand: put back"
LEFT_ON = f"{ON}: left on"


@pytest.fixture(autouse=True)
def _quick(monkeypatch):
    """Judged, and put back, in hundredths of a second. Every wait below is for what happens, not for a time."""
    monkeypatch.setattr(hands, "SETTLE_S", 0.03)
    monkeypatch.setattr(hands, "BLIND_S", 0)
    monkeypatch.setattr(put_back, "STILL_S", 0.1)
    quick_lamp_checks(monkeypatch)


@pytest.fixture(autouse=True)
async def _nothing_left(engine):
    yield
    tasks = [t for t in (*engine.put_back.tasks, *engine.lamp_changes.judging) if not t.done()]
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    engine.lamps.stop_all()
    await engine.lamps.settle()


async def _wait_for(there: Callable[[], object], what: str) -> None:
    async with asyncio.timeout(20):
        while not there():
            await asyncio.sleep(0.005)
    await _settle()
    assert there(), what


def _group(engine, fake_ha, *, fade: float = 0, levels: dict[str, int] | None = None, start: dict[str, int] | None = None) -> None:
    """The desk lamp and the chandelier in a group; Daytime's Sunny look has them at `levels` (the desk lamp at 40%, the
    chandelier off), over `fade` minutes. Each is at `start` now (else already where the look has it)."""
    levels = {DESK: 40, CHANDELIER: 0} if levels is None else levels
    for eid, name in LAMP_NAMES.items():
        percent = (start or {}).get(eid, levels.get(eid, 0))
        fake_ha.lamp(eid, "on" if percent else "off", friendly_name=name, **({"brightness": round(percent * 2.55), **CT} if percent else {}))
        fake_ha.lamps[eid]["friendly_name"] = name  # (kept through every command the lamp obeys)
    lamp_editing.save_lamp_group(engine, LampGroup(id="hall", name="Hall", entities=[DESK, CHANDELIER], min_percent=10))
    named = {eid: LampLevel(brightness=percent) for eid, percent in levels.items()}
    lamp_editing.save_lamp_scene(engine, LampScene(id="reading", name="Reading", tone=LampColour(kelvin=2700), levels=named))
    _give(engine, "day_sunny", "reading")
    t = engine.store.get(KIND_TEMPLATE, "standard_day")
    for ch in t["chapters"]:
        ch["fade_minutes"] = fade
    engine.store.put(KIND_TEMPLATE, "standard_day", t)


async def _up(engine, fake_ha, mode: str = "put_back", *, leave_on: bool = True, **group) -> None:
    """Daytime's Sunny look up and landed (or its slow fade begun), on a chapter with the switch `leave_on`."""
    _group(engine, fake_ha, **group)
    await _look_up(engine, fake_ha, mode, leave_on=leave_on)
    await engine.lamps.settle()
    await _settle()
    assert not engine.lamps.by_hand
    fake_ha.calls.clear()


async def _set(fake_ha, eid: str, percent: int, context: dict | None = None) -> None:
    """The lamp is set at its own switch: a change with no Home Assistant call behind it (or with `context`'s)."""
    if percent:
        await fake_ha.fire(eid, "on", context=context, **fake_ha.lamps[eid], **CT, brightness=round(percent * 2.55))
    else:
        await fake_ha.fire(eid, "off", context=context, **fake_ha.lamps[eid])


async def _judged(engine) -> None:
    await _wait_for(lambda: not engine.lamp_changes.judging, "the change judged")


async def _over(engine) -> None:
    """Every change judged, and the wait to put lights back over, with what it sent."""
    await _judged(engine)
    await _wait_for(lambda: engine.put_back.wait is None and engine.put_back.wait_task is None, "the wait over")
    await engine.lamps.settle()


def _percent(fake_ha, eid: str) -> int:
    return round((fake_ha.attr(eid, "brightness") or 0) / 2.55) if fake_ha.state(eid) == "on" else 0


def _sent(fake_ha, eid: str) -> list[tuple]:
    return [(c[1], c[3]) for c in fake_ha.calls if c[0] == "light" and eid in c[2]["entity_id"]]


# ----------------------------------------------------------------------------- switched on by hand: left on
async def test_a_light_the_look_has_off_is_left_on(engine, fake_ha):
    await _up(engine, fake_ha)
    await _set(fake_ha, CHANDELIER, 100)
    await _over(engine)
    assert _said(engine) == [LEFT_ON] and fake_ha.calls == [] and _percent(fake_ha, CHANDELIER) == 100
    assert engine.lamps.by_hand == {CHANDELIER} and engine.lamps.left == {}
    assert not engine.hold.active and engine.telling.hand_change is None
    assert not engine.put_back.restores and engine.put_back.chapter_restores == 0  # toward neither limit
    assert not [e for e in engine.store.recent_log() if "until the next look" in e["message"]]  # said once
    line = next(e for e in engine.store.recent_log() if e["kind"] == "override")
    assert (line["level"], line["detail"]["source"], line["detail"]["outcome"]) == ("info", "wall", None)
    assert line["detail"]["lights"] == [{"entity_id": CHANDELIER, "name": "Chandelier", "change": "on"}]


async def test_the_next_look_takes_it(engine, fake_ha):
    """Left as it is until the next look, as on a chapter that carries on: the chapter's own ticks leave it, the next chapter
    does not."""
    await _up(engine, fake_ha)
    await _set(fake_ha, CHANDELIER, 100)
    await _over(engine)
    for hours in (1, 2):
        _freeze(engine, NINE + timedelta(hours=hours))
        await engine.tick()
        await engine.lamps.settle()
    assert fake_ha.calls == [] and engine.lamps.by_hand == {CHANDELIER}
    raw = engine.store.get("scene", "meal_sunny")
    engine.store.put("scene", "meal_sunny", {**raw, "lamp_scene_ids": ["reading"]})
    _freeze(engine, NINE.replace(hour=12))  # Daytime Meal
    await engine.tick()
    await engine.lamps.settle()
    assert _sent(fake_ha, CHANDELIER) == [("turn_off", None)] and _percent(fake_ha, CHANDELIER) == 0
    assert not engine.lamps.by_hand and not engine.lamps.left_on


async def test_a_look_that_has_it_on_takes_it_whole(engine, fake_ha):
    """Left on, and then the chapter's other look has it on: from there it is a lamp of the look, put back when it is switched
    off."""
    await _up(engine, fake_ha)
    await _set(fake_ha, CHANDELIER, 100)
    await _over(engine)
    lamp_editing.save_lamp_scene(
        engine, LampScene(id="grey", name="Grey", tone=LampColour(kelvin=2700), levels={CHANDELIER: LampLevel(brightness=40)})
    )
    engine.store.put("scene", "day_cloudy", {**engine.store.get("scene", "day_cloudy"), "lamp_scene_ids": ["grey"]})
    assert await engine.by_request.look("daytime_am", "cloudy")
    await engine.lamps.settle()
    assert _percent(fake_ha, CHANDELIER) == 40 and not engine.lamps.by_hand
    fake_ha.calls.clear()
    await _set(fake_ha, CHANDELIER, 0)
    await _over(engine)
    assert len(_said(engine)) == 2 and _said(engine)[1].endswith("by hand: put back") and _percent(fake_ha, CHANDELIER) == 40


async def test_switched_on_as_often_as_people_like(engine, fake_ha):
    """Twice, and more often than Cadence would put anything back. Switched off it is where the look has it, and no longer
    anyone's; each time on is said."""
    await _up(engine, fake_ha)
    for n in range(1, 6):
        await _set(fake_ha, CHANDELIER, 100)
        await _over(engine)
        assert engine.lamps.by_hand == engine.lamps.left_on == {CHANDELIER} and _said(engine) == [LEFT_ON] * n
        await _set(fake_ha, CHANDELIER, 60)  # dimmed: still theirs
        await _over(engine)
        assert engine.lamps.by_hand == {CHANDELIER}
        await _set(fake_ha, CHANDELIER, 0)
        await _over(engine)
        assert engine.lamps.by_hand == engine.lamps.left_on == set()
    assert fake_ha.calls == [] and _said(engine) == [LEFT_ON] * 5 and not engine.put_back.restores


async def test_on_and_off_again_at_once_is_nothing(engine, fake_ha):
    """Switched off before the change was judged: it is where the look has it."""
    await _up(engine, fake_ha)
    await _set(fake_ha, CHANDELIER, 100)
    await _set(fake_ha, CHANDELIER, 0)
    await _over(engine)
    assert fake_ha.calls == [] and _said(engine) == [] and engine.lamps.by_hand == set()


async def test_switched_on_just_after_cadence_put_it_out(engine, fake_ha):
    """Cadence's own send a moment before is in the same few seconds: the light was still switched on."""
    await _up(engine, fake_ha, levels={DESK: 40, CHANDELIER: 30})
    raw = engine.store.get("scene", "day_cloudy")
    lamp_editing.save_lamp_scene(engine, LampScene(id="grey", name="Grey", levels={CHANDELIER: LampLevel(brightness=0)}))
    engine.store.put("scene", "day_cloudy", {**raw, "lamp_scene_ids": ["grey"]})
    assert await engine.by_request.look("daytime_am", "cloudy")
    await engine.lamps.settle()
    assert _percent(fake_ha, CHANDELIER) == 0
    fake_ha.calls.clear()
    await _set(fake_ha, CHANDELIER, 100)
    await _over(engine)
    assert _said(engine) == [LEFT_ON] and fake_ha.calls == [] and _percent(fake_ha, CHANDELIER) == 100


@pytest.mark.parametrize("named", ["nowhere", "by the default"])
async def test_a_light_only_the_default_beneath_has_off(engine, fake_ha, named):
    """The look does not name the chandelier and its template's lamps go by the default, which has it off: as named at 0."""
    _group(engine, fake_ha, levels={DESK: 40})
    lamp_editing.save_lamp_scene(engine, LampScene(id="beneath", name="Beneath", levels={CHANDELIER: LampLevel(brightness=0)}))
    _give(engine, "day_cloudy", *(["beneath"] if named == "by the default" else []))
    _def(engine)  # Night: scene day_cloudy
    look = [Variant(key="sunny", label="Sunny", scene_ids=["day_sunny"])]
    morning = _ch("daytime_am", clock("08:30"), variants=look, on_hand_change="put_back", leave_on=True)
    _tmpl(engine, morning, unnamed_lamps="default")
    _freeze(engine, NINE)
    await engine.tick()
    await engine.lamps.settle()
    assert engine.lamps.targets[CHANDELIER].brightness == 0
    fake_ha.calls.clear()
    await _set(fake_ha, CHANDELIER, 100)
    await _over(engine)
    assert _said(engine) == [LEFT_ON] and fake_ha.calls == [] and _percent(fake_ha, CHANDELIER) == 100


async def test_under_the_default_itself(engine, fake_ha):
    """The default puts its lights back and leaves on what somebody switches on: every lamp it does not name is off."""
    _group(engine, fake_ha)
    _def(engine, on_hand_change="put_back", leave_on=True, variants=[Variant(key="on", label="On", scene_ids=[])])
    _tmpl(engine, _ch("morning", clock("06:00"), end=clock("08:00")))
    _freeze(engine, NINE)
    await engine.tick()
    await engine.lamps.settle()
    assert engine.last_status.chapter["id"] == "default:night" and _percent(fake_ha, DESK) == 0
    fake_ha.calls.clear()
    await _set(fake_ha, CHANDELIER, 100)
    await _over(engine)
    assert _said(engine) == [LEFT_ON] and fake_ha.calls == [] and _percent(fake_ha, CHANDELIER) == 100


# ----------------------------------------------------------------------------- beside a put-back of something else
@pytest.mark.parametrize("when", ["before", "at once", "during the wait", "after"])
async def test_another_lamps_put_back_does_not_touch_it(engine, fake_ha, when):
    await _up(engine, fake_ha)
    if when == "before":
        await _set(fake_ha, CHANDELIER, 100)
        await _over(engine)
    await _set(fake_ha, DESK, 0)
    if when != "at once":
        await _judged(engine)
    if when == "after":
        await _over(engine)
    if when != "before":
        await _set(fake_ha, CHANDELIER, 100)
    await _over(engine)
    assert _sent(fake_ha, DESK) == [("turn_on", AT_40)] and _sent(fake_ha, CHANDELIER) == []
    assert (_percent(fake_ha, DESK), _percent(fake_ha, CHANDELIER)) == (40, 100)
    assert sorted(_said(engine)) == sorted([LEFT_ON, DESK_BACK])
    assert engine.lamps.by_hand == {CHANDELIER} and len(engine.put_back.restores) == 1


async def test_it_is_left_on_past_the_limits_too(engine, fake_ha):
    await _up(engine, fake_ha)
    engine.put_back.restores.extend([engine.hands.clock()] * 3)
    engine.put_back.chapter_restores = 10
    await _set(fake_ha, CHANDELIER, 100)
    await _over(engine)
    assert _said(engine) == [LEFT_ON] and len(engine.put_back.restores) == 3 and engine.put_back.chapter_restores == 10


async def test_a_keypad_scene_is_put_back_as_before(engine, fake_ha):
    await _up(engine, fake_ha)
    engine.exec.forget_lutron_fades()
    await _set(fake_ha, CHANDELIER, 100)
    await _over(engine)
    await _wall(fake_ha)  # Hall Pots switched off at a wall control
    await _wait_for(lambda: _restores(fake_ha), "the look's scene pressed again")
    await _over(engine)
    assert _said(engine) == [LEFT_ON, "Hall Pots switched off at a wall control: put back"]
    assert _sent(fake_ha, CHANDELIER) == [] and engine.lamps.by_hand == {CHANDELIER}


async def test_a_keypad_light_switched_on_is_no_lamp(engine, fake_ha):
    """A light of the look's keypad scene, in no lamp group: a change of it is put back, on or off."""
    await _up(engine, fake_ha)
    engine.exec.forget_lutron_fades()
    fake_ha.set(HALL, "off", friendly_name=NAMES[HALL])
    await fake_ha.fire(HALL, "on", friendly_name=NAMES[HALL], brightness=200)
    await fake_ha.fire("switch.led_day_sunny", "off")
    await _wait_for(lambda: _restores(fake_ha), "the look's scene pressed again")
    await _over(engine)
    assert _said(engine) == ["Hall Pots switched on at a wall control: put back"]


# ----------------------------------------------------------------------------- what is put back as before
@pytest.mark.parametrize(("percent", "said"), [(0, "switched off"), (80, "changed"), (5, "changed")])
async def test_a_lamp_the_look_has_on_is_put_back(engine, fake_ha, percent, said):
    await _up(engine, fake_ha)
    await _set(fake_ha, DESK, percent)
    await _over(engine)
    assert _said(engine) == [f"Desk Lamp {said} by hand: put back"] and _sent(fake_ha, DESK) == [("turn_on", AT_40)]
    assert not engine.lamps.by_hand and len(engine.put_back.restores) == 1 and engine.telling.hand_change["outcome"] == "put_back"


async def test_a_lamp_the_look_has_on_that_stayed_off_is_put_back(engine, fake_ha):
    """The desk lamp did not hear the look and is off; somebody switches it on, full. The look has it at 40%: put back to that."""
    _group(engine, fake_ha, start={DESK: 0})
    fake_ha.deaf.add(DESK)
    await _look_up(engine, fake_ha, "put_back", leave_on=True)
    await engine.lamps.settle()
    fake_ha.deaf.clear()
    fake_ha.calls.clear()
    await _set(fake_ha, DESK, 100)
    await _over(engine)
    assert _said(engine) == ["Desk Lamp switched on by hand: put back"] and _sent(fake_ha, DESK) == [("turn_on", AT_40)]


async def test_without_the_switch_it_is_put_back_and_counted(engine, fake_ha):
    await _up(engine, fake_ha, leave_on=False)
    for n in range(1, 4):
        await _set(fake_ha, CHANDELIER, 100)
        await _over(engine)
        assert _said(engine) == [f"{ON}: put back"] * n and _percent(fake_ha, CHANDELIER) == 0
    await _set(fake_ha, CHANDELIER, 100)
    await _over(engine)
    assert _said(engine)[-1] == f"{ON}: keeps being changed, so Cadence has stopped putting it back"
    await _set(fake_ha, CHANDELIER, 0)  # and it stays marked, as before
    assert engine.lamps.by_hand == {CHANDELIER} and engine.lamps.left_on == set()


@pytest.mark.parametrize("mode", ["hold", "hold_for", "carry_on"])
async def test_the_switch_means_nothing_on_another_choice(engine, fake_ha, mode):
    await _up(engine, fake_ha, mode)
    await _set(fake_ha, CHANDELIER, 100)
    await _over(engine)
    await _set(fake_ha, CHANDELIER, 0)
    assert _said(engine) == [] and fake_ha.calls == [] and engine.lamps.by_hand == {CHANDELIER}  # (as before: until the next look)


async def test_a_change_from_a_dashboard_is_as_before(engine, fake_ha):
    await _up(engine, fake_ha)
    fake_ha.set("person.sam", "home", user_id="u-sam", friendly_name="Sam")
    await _hear(fake_ha, call("light", "turn_on", "dash1", user="u-sam", entity_id=CHANDELIER))
    await _set(fake_ha, CHANDELIER, 100, ctx("dash1", user="u-sam"))
    await _over(engine)
    assert _said(engine) == ["Chandelier switched on by Sam from Home Assistant: left as set"]
    await _set(fake_ha, CHANDELIER, 0)
    assert engine.lamps.by_hand == {CHANDELIER} and engine.lamps.left_on == set() and fake_ha.calls == []


async def test_a_group_that_is_left_alone_is_as_before(engine, fake_ha):
    _group(engine, fake_ha)
    lamp_editing.save_lamp_group(engine, LampGroup(id="hall", name="Hall", entities=[DESK, CHANDELIER], leave_alone=True))
    await _look_up(engine, fake_ha, "put_back", leave_on=True)
    await engine.lamps.settle()
    fake_ha.calls.clear()
    await _set(fake_ha, CHANDELIER, 100)
    await _over(engine)
    said = [e["message"] for e in engine.store.recent_log() if "light.chandelier" in e["message"]]
    assert said == ["light.chandelier was changed by hand (Cadence sent off, it reports 100% at 2700 K): left alone until the night ends"]
    assert _said(engine) == [] and set(engine.lamps.left) == {CHANDELIER} and fake_ha.calls == []


async def test_a_lamp_back_from_unreachable_is_as_before(engine, fake_ha):
    await _up(engine, fake_ha)
    engine.lamps._resumed_at = None  # long after the start
    await fake_ha.fire(CHANDELIER, "unavailable")
    await _set(fake_ha, CHANDELIER, 100)
    await _over(engine)
    said = [e["message"] for e in engine.store.recent_log() if e["message"].endswith("left as it is until the next look")]
    assert len(said) == 1 and _said(engine) == [] and fake_ha.calls == []


async def test_during_a_hold_it_is_as_before(engine, fake_ha):
    await _up(engine, fake_ha)
    engine.hold.begin("Held from the app")
    await _set(fake_ha, CHANDELIER, 100)
    await _over(engine)
    assert _said(engine) == [f"Held from the app: holding until {_until(engine)}"] and engine.lamps.left_on == set()


async def test_a_hold_begun_before_it_is_judged(engine, fake_ha):
    await _up(engine, fake_ha)
    await _set(fake_ha, CHANDELIER, 100)
    engine.hold.begin("Held from the app")
    await _over(engine)
    assert _said(engine)[-1] == f"{ON}: not put back, a hold began" and fake_ha.calls == []
    assert engine.lamps.by_hand == {CHANDELIER} and engine.lamps.left_on == set()


async def test_a_late_report_of_cadences_own_is_nobodys(engine, fake_ha):
    await _up(engine, fake_ha)
    own = fake_ha.context()
    hands._note_own(own["id"], engine.hands.clock(), False)
    await _set(fake_ha, CHANDELIER, 100, own)
    await _over(engine)
    assert _said(engine) == [] and engine.lamps.left_on == set()


async def test_dimmed_while_it_was_to_be_off_is_not_switched_on(engine, fake_ha):
    """The chandelier never went off (it did not hear Cadence): somebody dims it. It is put back, to off."""
    _group(engine, fake_ha, start={CHANDELIER: 100})
    fake_ha.deaf.add(CHANDELIER)
    await _look_up(engine, fake_ha, "put_back", leave_on=True)
    await engine.lamps.settle()
    fake_ha.deaf.clear()
    fake_ha.calls.clear()
    await _set(fake_ha, CHANDELIER, 50)
    await _over(engine)
    assert _said(engine) == ["Chandelier changed by hand: put back"] and _percent(fake_ha, CHANDELIER) == 0


# ----------------------------------------------------------------------------- the look's slow fade
async def test_a_lamp_on_its_way_to_off_is_put_back_on_its_way(engine, fake_ha):
    """Twenty minutes from 60% to off: until the fade ends the look has the chandelier on."""
    await _up(engine, fake_ha, fade=20, start={CHANDELIER: 60})
    assert CHANDELIER in engine.lamps.fade.starts
    engine.lamps.fade.started -= 600  # half-way
    await engine.lamps.step(engine.lamps.clock())
    await engine.lamps.settle()
    assert _percent(fake_ha, CHANDELIER) == 30
    fake_ha.calls.clear()
    await _set(fake_ha, CHANDELIER, 0)
    await _over(engine)
    assert _said(engine) == ["Chandelier switched off by hand: put back"] and _percent(fake_ha, CHANDELIER) == 30
    await _set(fake_ha, CHANDELIER, 100)
    await _over(engine)
    assert _said(engine)[-1] == "Chandelier changed by hand: put back" and _percent(fake_ha, CHANDELIER) == 30
    fake_ha.deaf.add(CHANDELIER)  # it does not hear the next put-back, stays off, and is switched on from there
    await _set(fake_ha, CHANDELIER, 0)
    await _over(engine)
    fake_ha.deaf.clear()
    engine.put_back.restores.clear()
    await _set(fake_ha, CHANDELIER, 100)
    await _over(engine)
    assert not [m for m in _said(engine) if "left on" in m] and _percent(fake_ha, CHANDELIER) == 30


async def test_a_lamp_that_is_off_all_along_is_left_on_during_the_fade(engine, fake_ha):
    await _up(engine, fake_ha, fade=20, start={DESK: 0})
    assert set(engine.lamps.fade.starts) == {DESK}
    await _set(fake_ha, CHANDELIER, 100)
    await _over(engine)
    assert _said(engine) == [LEFT_ON] and _sent(fake_ha, CHANDELIER) == [] and engine.lamps.fading


# ----------------------------------------------------------------------------- a restart, a dry run, a press
async def test_across_a_restart(engine, fake_ha, store, tmp_path):
    await _up(engine, fake_ha)
    assert "left_on" not in store.get(KIND_RUNTIME, "state")["lamps"]  # nothing of it is stored while nothing is left on
    await _set(fake_ha, CHANDELIER, 100)
    await _over(engine)
    assert store.get(KIND_RUNTIME, "state")["lamps"]["left_on"] == [CHANDELIER]
    await engine.stop()
    fake_ha._listeners.clear()
    again = make_engine(store, fake_ha, tmp_path)
    _freeze(again, NINE + timedelta(minutes=5))
    await again.tick()
    await again.lamps.settle()
    assert again.lamps.by_hand == {CHANDELIER} and fake_ha.calls == []
    await _set(fake_ha, CHANDELIER, 0)
    assert again.lamps.by_hand == again.lamps.left_on == set()
    assert "left_on" not in store.get(KIND_RUNTIME, "state")["lamps"]
    await _set(fake_ha, CHANDELIER, 100)
    await _over(again)
    assert _said(again) == [LEFT_ON] * 2 and fake_ha.calls == []


async def test_switched_off_again_while_cadence_could_not_hear(engine, fake_ha):
    await _up(engine, fake_ha)
    await _set(fake_ha, CHANDELIER, 100)
    await _over(engine)
    fake_ha.connected.clear()
    engine.on_connection(False)
    fake_ha.set(CHANDELIER, "off", **fake_ha.lamps[CHANDELIER])
    fake_ha.connected.set()
    engine.on_connection(True)
    assert engine.lamps.by_hand == engine.lamps.left_on == set() and fake_ha.calls == []


def test_a_damaged_record_of_it_costs_nothing_else(engine):
    good = {"targets": {CHANDELIER: {"brightness": 0, "colour": None}}, "by_hand": [CHANDELIER], "fade": None}
    for bad in (7, "light.x", {"a": 1}, [None, DESK]):
        engine.lamps.load({**good, "left_on": bad})
        assert engine.lamps.by_hand == {CHANDELIER} and engine.lamps.left_on == set(), bad
    engine.lamps.load({**good, "left_on": [CHANDELIER, DESK]})
    assert engine.lamps.left_on == {CHANDELIER}  # only one that is changed by hand can have been left on


async def test_in_a_dry_run_it_is_said_the_same(engine, fake_ha):
    """Nothing would be sent for real either: there is no "would"."""
    await _up(engine, fake_ha)
    s = engine.settings()
    s.dry_run = True
    engine.save_settings(s)
    await _set(fake_ha, CHANDELIER, 100)
    await _over(engine)
    assert _said(engine) == [LEFT_ON] and fake_ha.calls == []


@pytest.mark.parametrize("press", ["a Try", "a preview"])
async def test_a_press_in_the_app_makes_it_the_presss_own(engine, fake_ha, press):
    """Left on, and then set from the Lamps page: from then on it is as any lamp a press set, until the next look."""
    await _up(engine, fake_ha)
    await _set(fake_ha, CHANDELIER, 100)
    await _over(engine)
    if press == "a Try":
        lamp_editing.lamp_try(engine, LampScene(id="t", name="T", tone=LampColour(kelvin=2700), levels={CHANDELIER: LampLevel(brightness=20)}))
    else:
        lamp_editing.lamp_preview(engine, {CHANDELIER: LampLevel(brightness=20)})
    await engine.lamps.settle()
    assert engine.lamps.left_on == set() and engine.lamps.by_hand == {CHANDELIER}
    await _set(fake_ha, CHANDELIER, 0)
    assert engine.lamps.by_hand == {CHANDELIER}


# ----------------------------------------------------------------------------- the key
def test_the_key_is_the_chapters_and_off():
    assert "leave_on" in SHARED_FIELDS and "leave_on" not in PLACE_FIELDS
    assert ChapterDef(id="a", name="A").leave_on is False and Chapter(id="a").leave_on is False
    assert not leaves_on(None) and not leaves_on(Chapter(id="a", on_hand_change="put_back"))
    assert leaves_on(Chapter(id="a", on_hand_change="put_back", leave_on=True))
    assert not any(leaves_on(Chapter(id="a", on_hand_change=mode, leave_on=True)) for mode in ("hold", "hold_for", "carry_on"))


def test_a_page_from_before_the_switch_keeps_it(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    body = ChapterDef(id="c1", name="Night", on_hand_change="put_back", leave_on=True).model_dump(mode="json")

    def stored() -> dict:
        return c.get("/api/chapters").json()[0]

    assert c.put("/api/chapters/c1", json=body).status_code == 200 and stored()["leave_on"] is True
    old = {k: v for k, v in body.items() if k != "leave_on"}
    r = c.put("/api/chapters/c1", json={**old, "fade_minutes": 15})
    assert r.status_code == 200 and r.json()["leave_on"] is True and stored()["leave_on"] is True and stored()["fade_minutes"] == 15
    assert c.put("/api/chapters/c1", json={**body, "leave_on": False}).json()["leave_on"] is False and stored()["leave_on"] is False
    fresh = {**old, "id": "c2"}
    assert c.put("/api/chapters/c2", json=fresh).json()["leave_on"] is False
