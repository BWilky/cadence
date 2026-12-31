"""Lamps on a chapter that puts its lights back: a lamp changed at its own switch is re-sent its target once the lights
have been still, in the wait the keypad looks use and counted in their limits; a lamp changed through Home Assistant is
left as set, with no hold. On every other chapter lamps do what they always did. Cadence's own lamp sends are its own,
and the Lamps page's are someone's press."""

from __future__ import annotations

import asyncio
import time
from datetime import timedelta

import pytest

from cadence.engine import hands
from cadence.engine.by_hand import put_back
from cadence.engine.engine import KIND_SCENE, KIND_TEMPLATE
from cadence.engine.lamps import LampTarget
from cadence.models import CadenceScene, LampColour, LampGroup, LampLevel, LampScene
from cadence.services import lamp_editing

from .conftest import quick_lamp_checks
from .test_engine import _freeze
from .test_hand_changes import EVENING_LED, HALL, NAMES, NINE, PORCH, SUNNY_LED, _look_up, _said, _settle, _switch, _until
from .test_hands import Clock, _hear, call, ctx
from .test_lamps_engine import _give
from .test_put_back import GAVE_UP, TEXT, _grace, _landed, _restores, _until_restored, _wall

REAL_STILL_MAX_S = put_back.STILL_MAX_S  # (as the engine has it, before the fixtures shorten it)

SETTLE = 0.03  # the judging's wait, in these tests
STILL = 0.25  # the still time, in these tests
LAMP, FLOOR = "light.desk_lamp", "light.floor_lamp"
LAMP_NAMES = {LAMP: "Desk Lamp", FLOOR: "Floor Lamp"}
CT = {"color_mode": "color_temp", "color_temp_kelvin": 2700}
AT_40 = {"brightness_pct": 40, "color_temp_kelvin": 2700}  # the look's level for the desk lamp
SWITCHED = "Desk Lamp switched off by hand"  # a lamp has its own switch, remote or app: not "at a wall control"


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    """Judge after three hundredths of a second, see from the moment the engine connected, wait a short still time, and
    check a lamp burst quickly."""
    monkeypatch.setattr(hands, "SETTLE_S", SETTLE)
    monkeypatch.setattr(hands, "BLIND_S", 0)
    monkeypatch.setattr(put_back, "STILL_S", STILL)
    monkeypatch.setattr(put_back, "STILL_MAX_S", 3.0)
    quick_lamp_checks(monkeypatch)


@pytest.fixture(autouse=True)
async def _nothing_left(engine):
    """A wait, a judging or a lamp check still pending when a test ends is cancelled, as the engine's stop does."""
    yield
    tasks = [t for t in (*engine.put_back.tasks, *engine.lamp_changes.judging) if not t.done()]
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    engine.lamps.stop_all()
    await engine.lamps.settle()


async def _lamps_up(engine, fake_ha, mode: str = "put_back", *, fade: float = 0, switch: str | None = None, **chapter) -> None:
    """Daytime's Sunny look up and landed on a chapter whose choice is `mode`: its keypad scene, and its lamp scene,
    which takes the desk lamp to 40% and the floor lamp to 60%, both at 2700 K. Every chapter fades over `fade` minutes
    (none by default: the lamps arrive as a burst). `switch`: a switch in the group too, which the look takes to on."""
    if switch:
        fake_ha.switch(switch, "on")
    for eid, name in LAMP_NAMES.items():
        if fade:
            fake_ha.lamp(eid, friendly_name=name)  # off: the look fades them in
        else:  # already where the look takes them, as long after it came: its burst changes nothing
            fake_ha.lamp(eid, "on", friendly_name=name, brightness=102 if eid == LAMP else 153, **CT)
        fake_ha.lamps[eid]["friendly_name"] = name  # (kept through every command the lamp obeys)
    lamp_editing.save_lamp_group(engine, LampGroup(id="desk", name="Desk", entities=[LAMP, FLOOR, *([switch] if switch else [])], min_percent=10))
    levels = {LAMP: LampLevel(brightness=40), FLOOR: LampLevel(brightness=60), **({switch: LampLevel(brightness=100)} if switch else {})}
    lamp_editing.save_lamp_scene(engine, LampScene(id="reading", name="Reading", tone=LampColour(kelvin=2700), levels=levels))
    _give(engine, "day_sunny", "reading")
    t = engine.store.get(KIND_TEMPLATE, "standard_day")
    for ch in t["chapters"]:
        ch["fade_minutes"] = fade
    engine.store.put(KIND_TEMPLATE, "standard_day", t)
    await _look_up(engine, fake_ha, mode, **chapter)
    await engine.lamps.settle()
    await _settle()
    if not fade:
        assert not engine.lamps.by_hand and fake_ha.attr(LAMP, "brightness") == 102
    fake_ha.calls.clear()


async def _at_its_switch(fake_ha, eid: str = LAMP, state: str = "off", brightness: int = 255) -> None:
    """A lamp switched at its own switch (a remote, a smart switch): its change carries a context no call made."""
    if state == "off":
        await fake_ha.fire(eid, "off", **fake_ha.lamps[eid])
    else:
        await fake_ha.fire(eid, "on", **fake_ha.lamps[eid], **CT, brightness=brightness)


async def _from_dashboard(fake_ha, eid: str = LAMP, cid: str = "dash1", brightness: int = 255) -> None:
    """Sam sets a lamp from a dashboard: the call is heard on the bus, and the lamp's change carries its context."""
    fake_ha.set("person.sam", "home", user_id="u-sam", friendly_name="Sam")
    await _hear(fake_ha, call("light", "turn_on", cid, user="u-sam", entity_id=eid))
    await fake_ha.fire(eid, "on", context=ctx(cid, user="u-sam"), **fake_ha.lamps[eid], **CT, brightness=brightness)


def _sent_to(fake_ha, *ids: str) -> list[dict | None]:
    """The data of the light calls that named exactly these lamps."""
    return [c[3] for c in fake_ha.calls if c[0] == "light" and sorted(c[2]["entity_id"]) == sorted(ids)]


def _by_hand_lines(engine) -> list[str]:
    """The lamp runner's own lines about a lamp changed by hand."""
    return [e["message"] for e in reversed(engine.store.recent_log()) if e["kind"] == "action" and "changed by hand" in e["message"]]


LONG_STILL = 0.6  # the still time of the tests that check, mid-wait, that nothing was sent yet


async def _long_still() -> None:
    """Longer than LONG_STILL."""
    await asyncio.sleep(LONG_STILL + 0.12)
    await _settle()


async def _judged() -> None:
    """Long enough for a judging to have waited and acted."""
    await asyncio.sleep(SETTLE + 0.07)
    await _settle()


async def _still() -> None:
    """Longer than the still time."""
    await asyncio.sleep(STILL + 0.12)
    await _settle()


# ----------------------------------------------------------------------------- a lamp at its own switch: put back
async def test_a_lamp_switched_at_its_own_switch_is_re_sent(engine, fake_ha, monkeypatch):
    monkeypatch.setattr(put_back, "STILL_S", LONG_STILL)  # "still waiting" below holds with half a second to spare
    await _lamps_up(engine, fake_ha)
    await _at_its_switch(fake_ha)
    assert engine.lamps.by_hand == {LAMP}  # marked while it waits, so nothing else sends to it
    await _judged()
    assert fake_ha.calls == [] and _said(engine) == [] and not engine.hold.active  # waiting for the lights to be still
    await _long_still()
    assert _sent_to(fake_ha, LAMP) == [AT_40]  # one send, as a burst
    assert _restores(fake_ha) == []  # no keypad change was part of it: no keypad scene pressed
    assert LAMP not in engine.lamps.by_hand and fake_ha.attr(LAMP, "brightness") == 102
    assert _said(engine) == [f"{SWITCHED}: put back"]
    assert _by_hand_lines(engine) == []  # never said as "left as it is until the next look"
    assert not engine.hold.active and engine.telling.hand_change["outcome"] == "put_back"
    assert len(engine.put_back.restores) == 1 and engine.put_back.chapter_restores == 1
    await engine.lamps.settle()
    assert not engine.lamps.by_hand  # the burst's check took its own change


async def test_a_switch_lamp_switched_at_its_button_is_put_back(engine, fake_ha, monkeypatch):
    monkeypatch.setattr(put_back, "STILL_S", LONG_STILL)
    await _lamps_up(engine, fake_ha, switch="switch.desk_plug")
    await fake_ha.fire("switch.desk_plug", "off")  # at its own button: no call behind it
    assert "switch.desk_plug" in engine.lamps.by_hand
    await _judged()
    assert fake_ha.calls == [] and not engine.hold.active
    await _long_still()
    assert [c for c in fake_ha.calls if c[0] == "switch"] == [("switch", "turn_on", {"entity_id": ["switch.desk_plug"]}, None)]
    assert fake_ha.state("switch.desk_plug") == "on" and "switch.desk_plug" not in engine.lamps.by_hand
    assert _said(engine) == ["switch.desk_plug switched off by hand: put back"]


async def test_a_lamp_changed_again_at_its_switch_keeps_the_wait_going(engine, fake_ha, monkeypatch):
    # A long still time (0.8 s): the second change comes about 0.55 s before the first change's still time is up, and
    # the check that nothing was sent comes just past it, about 0.2 s before the second change's.
    monkeypatch.setattr(put_back, "STILL_S", 0.8)
    await _lamps_up(engine, fake_ha)
    await _at_its_switch(fake_ha)
    await _judged()
    await asyncio.sleep(0.15)
    await _at_its_switch(fake_ha, state="on", brightness=30)  # fiddled with again, before the still time is up
    await asyncio.sleep(0.6)
    await _settle()
    assert _sent_to(fake_ha, LAMP) == []  # past the first change's still time: the second keeps it waiting
    await asyncio.sleep(0.8 + 0.12)
    await _settle()
    assert _sent_to(fake_ha, LAMP) == [AT_40]
    assert _said(engine) == [f"{SWITCHED}: put back"]


async def test_cadence_own_lamp_sends_are_its_own(engine, fake_ha):
    await _lamps_up(engine, fake_ha)
    look = ("light", "turn_on", {"entity_id": [LAMP]}, AT_40)
    cid = [c for done, c in fake_ha.call_contexts if done == look][-1]
    assert hands._OWN[cid][1:] == (False, False)  # a look's send: Cadence's own, and nobody's press
    # Heard on the bus just before someone switches the lamp at its switch: not the change's cause.
    await _hear(fake_ha, call("light", "turn_on", cid, entity_id=[LAMP]))
    await _at_its_switch(fake_ha)
    await _judged()
    await _still()
    assert _sent_to(fake_ha, LAMP) == [AT_40]
    assert _said(engine) == [f"{SWITCHED}: put back"]


async def test_the_lamps_pages_sends_are_someones_press(engine, fake_ha):
    await _lamps_up(engine, fake_ha)
    scene = engine.lamp_scenes()["reading"]

    def noted(percent: int) -> tuple[bool, bool]:
        """(deliberate, a fade's step) of the latest lamp call that asked for `percent`."""
        sent = [c for done, c in fake_ha.call_contexts if done[:2] == ("light", "turn_on") and done[3].get("brightness_pct") == percent]
        return hands._OWN[sent[-1]][1:]

    lamp_editing.lamp_try(engine, scene.model_copy(update={"levels": {LAMP: LampLevel(brightness=20)}}))
    await engine.lamps.settle()
    assert noted(20) == (True, False)
    lamp_editing.lamp_preview(engine, {LAMP: LampLevel(brightness=25)})
    await engine.lamps.settle()
    assert noted(25) == (True, False)
    sc = CadenceScene(**engine.store.get(KIND_SCENE, "day_sunny"))
    engine.lamps.by_hand.clear()
    await engine.by_request.try_scene(sc)  # the Scenes page's Test sends the scene's lamps too
    await engine.lamps.settle()
    assert noted(40) == (True, False)
    # A lamp scene's Home Assistant scene activated by something else: the check's re-send finishes someone's doing.
    fake_ha.set(FLOOR, "on", **fake_ha.lamps[FLOOR], **CT, brightness=25)  # (it never gets there)
    fake_ha.deaf.add(FLOOR)
    engine.lamp_changes._lamp_scene_activated("scene.cadence_lamps_reading", None)
    await engine.lamps.settle()
    assert noted(60) == (True, False)


# ----------------------------------------------------------------------------- through Home Assistant: left as set
async def test_a_lamp_changed_from_a_dashboard_is_left_by_hand(engine, fake_ha):
    await _lamps_up(engine, fake_ha)
    await _from_dashboard(fake_ha)
    await _judged()
    text = "Desk Lamp changed by Sam from Home Assistant"
    assert _said(engine) == [f"{text}: left as set"]
    assert not engine.hold.active  # lamps never begin a hold
    assert engine.lamps.by_hand == {LAMP} and _by_hand_lines(engine) == []
    await _still()
    assert fake_ha.calls == [] and engine.lamps.by_hand == {LAMP} and engine.put_back.wait is None
    assert len(engine.put_back.restores) == 0 and engine.telling.hand_change is None


async def test_a_lamp_changed_from_a_dashboard_during_the_wait_is_left_as_set(engine, fake_ha):
    await _lamps_up(engine, fake_ha)
    await _at_its_switch(fake_ha)
    await _judged()
    await _from_dashboard(fake_ha)  # Sam turns it back on from a dashboard while Cadence waits
    await _still()
    assert _sent_to(fake_ha, LAMP) == [] and engine.lamps.by_hand == {LAMP}
    assert _said(engine) == ["Desk Lamp switched on by Sam from Home Assistant: left as set"]
    assert not engine.hold.active and len(engine.put_back.restores) == 0


async def test_a_lamp_coming_back_is_not_a_change_to_put_back(engine, fake_ha):
    await _lamps_up(engine, fake_ha)
    engine.lamps.targets[FLOOR] = LampTarget(0, LampColour(kelvin=2700))  # the look has it off
    engine.lamps._resumed_at = None  # long after the start-up
    await fake_ha.fire(FLOOR, "unavailable")
    await fake_ha.fire(FLOOR, "on", **fake_ha.lamps[FLOOR], **CT, brightness=200)  # back on, against an off target
    await _judged()
    await _still()
    # As today: someone asked for that light, so it is left on, and said as before; nothing is judged or sent.
    assert engine.lamps.by_hand == {FLOOR} and fake_ha.calls == [] and _said(engine) == []
    assert len(_by_hand_lines(engine)) == 1


# ----------------------------------------------------------------------------- one wait, with the keypad looks
async def test_a_lamp_changed_during_a_keypad_wait_is_put_back_with_it(engine, fake_ha):
    await _lamps_up(engine, fake_ha)
    await _wall(fake_ha)  # Hall Pots switched off at a wall control
    await _judged()
    await _at_its_switch(fake_ha)
    await _judged()
    await _still()
    assert len(_restores(fake_ha)) == 1 and _sent_to(fake_ha, LAMP) == [AT_40]
    assert _said(engine) == ["Hall Pots switched off at a wall control and Desk Lamp switched off by hand: put back"]
    assert len(engine.put_back.restores) == 1 and LAMP not in engine.lamps.by_hand


async def test_a_keypad_change_during_a_lamp_wait_presses_the_scenes(engine, fake_ha):
    await _lamps_up(engine, fake_ha)
    await _at_its_switch(fake_ha)
    await _judged()
    await _wall(fake_ha)
    await _judged()
    await _still()
    assert len(_restores(fake_ha)) == 1 and _sent_to(fake_ha, LAMP) == [AT_40]
    assert _said(engine) == ["Desk Lamp switched off by hand and Hall Pots switched off at a wall control: put back"]


async def test_a_wait_about_to_end_waits_for_a_lamp_being_judged(engine, fake_ha, monkeypatch):
    monkeypatch.setattr(hands, "SETTLE_S", 0.15)
    await _lamps_up(engine, fake_ha)
    await _wall(fake_ha)  # judged at 0.15 s; its wait would end at 0.25 s
    await asyncio.sleep(0.2)
    await _at_its_switch(fake_ha)  # judged at 0.35 s
    await asyncio.sleep(0.15 + STILL + 0.15)
    await _settle()
    assert len(_restores(fake_ha)) == 1 and _sent_to(fake_ha, LAMP) == [AT_40]
    assert _said(engine) == ["Hall Pots switched off at a wall control and Desk Lamp switched off by hand: put back"]


async def test_a_look_light_changed_from_home_assistant_during_a_lamp_wait_is_judged_as_any_other(engine, fake_ha, monkeypatch):
    monkeypatch.setattr(hands, "SETTLE_S", 0.15)
    await _lamps_up(engine, fake_ha)
    await _at_its_switch(fake_ha)  # judged at 0.15 s; the lamp's wait would end at 0.25 s
    await asyncio.sleep(0.2)
    fake_ha.set("person.sam", "home", user_id="u-sam", friendly_name="Sam")
    await _hear(fake_ha, call("light", "turn_off", "dash2", user="u-sam", entity_id=HALL))
    await _switch(fake_ha, HALL, "off", ctx("dash2", user="u-sam"))
    await fake_ha.fire(SUNNY_LED, "off")  # the look's LED goes out: the change is judged, at 0.35 s
    await asyncio.sleep(0.15 + STILL + 0.15)
    await _settle()
    text = "Hall Pots switched off by Sam from Home Assistant"
    assert engine.hold.active and engine.hold.reason == text
    assert _said(engine) == [f"{text}: left as set, holding until {_until(engine)}", f"{SWITCHED}: not put back, a hold began"]
    assert not [c for c in fake_ha.calls if c[0] in ("light", "scene")] and engine.lamps.by_hand == {LAMP}


async def test_a_keypad_restore_leaves_by_hand_lamps_alone(engine, fake_ha):
    await _lamps_up(engine, fake_ha)
    await _from_dashboard(fake_ha)  # left as set
    engine.lamps.by_hand.add(FLOOR)  # and one a Try set earlier
    await _judged()
    await _wall(fake_ha)
    await _judged()
    await _still()
    assert len(_restores(fake_ha)) == 1
    assert [c for c in fake_ha.calls if c[0] == "light"] == []  # no lamp re-sent
    assert engine.lamps.by_hand == {LAMP, FLOOR}


async def test_a_wait_that_ends_without_a_restore_leaves_the_lamp_by_hand(engine, fake_ha):
    await _lamps_up(engine, fake_ha)
    await _at_its_switch(fake_ha)
    await _judged()
    await engine.switch.off()
    await engine.tick()
    await _still()
    assert not [c for c in fake_ha.calls if c[0] == "light"]
    assert engine.lamps.by_hand == {LAMP}
    assert _said(engine) == [f"{SWITCHED}: not put back, Cadence is off"]


# ----------------------------------------------------------------------------- the limits
async def test_lamps_share_the_limit(engine, fake_ha):
    await _lamps_up(engine, fake_ha)
    await _at_its_switch(fake_ha)
    await _judged()
    await _still()
    assert len(engine.put_back.restores) == 1  # a lamp put back counts
    await engine.lamps.settle()
    engine.put_back.restores.extend([engine.hands.clock()] * 2)  # and two keypad restores in the last minutes
    fake_ha.calls.clear()
    await _at_its_switch(fake_ha)  # the third in ten minutes is past the limit
    await _judged()
    await _still()
    gave_up = f"{SWITCHED}: keeps being changed, so Cadence has stopped putting it back"
    assert _said(engine)[-1] == gave_up  # no hold: a lamp never begins one
    assert not engine.hold.active and engine.lamps.by_hand == {LAMP} and fake_ha.calls == []
    assert engine.telling.hand_change["outcome"] == "gave_up"
    # The keypad looks share it: their next change gives up too, and holds, as always.
    await _wall(fake_ha)
    await _judged()
    assert engine.hold.active and engine.hold.reason == GAVE_UP
    assert _said(engine)[-1] == f"{GAVE_UP}: holding until {_until(engine)}"


async def test_lamp_restores_count_towards_the_keypads_limit(engine, fake_ha):
    await _lamps_up(engine, fake_ha)
    for n in range(1, 4):
        await _at_its_switch(fake_ha)
        await _judged()
        await _still()
        await engine.lamps.settle()
        assert len(_sent_to(fake_ha, LAMP)) == n
    await _wall(fake_ha)  # three restores of the lamp: a keypad change now gives up
    await _judged()
    assert engine.hold.active and engine.hold.reason == GAVE_UP
    await _still()
    assert _restores(fake_ha) == []


# ----------------------------------------------------------------------------- other chapters: as before
@pytest.mark.parametrize("mode", ["hold", "hold_for", "carry_on"])
async def test_lamps_on_a_hold_chapter_are_as_before(engine, fake_ha, mode):
    await _lamps_up(engine, fake_ha, mode)
    await _at_its_switch(fake_ha)
    await _from_dashboard(fake_ha, FLOOR, brightness=40)
    await _judged()
    await _still()
    assert engine.lamps.by_hand == {LAMP, FLOOR}
    assert fake_ha.calls == [] and _said(engine) == [] and not engine.hold.active
    assert _by_hand_lines(engine) == [
        "light.desk_lamp was changed by hand (Cadence sent 40% at 2700 K, it reports off): left as it is until the next look",
        "light.floor_lamp was changed by hand (Cadence sent 60% at 2700 K, it reports 16% at 2700 K): left as it is until the next look",
    ]


async def test_lamps_during_a_hold_are_as_before(engine, fake_ha):
    await _lamps_up(engine, fake_ha)
    engine.hold.begin("Held from the app")
    await _at_its_switch(fake_ha)
    await _judged()
    await _still()
    assert engine.lamps.by_hand == {LAMP} and fake_ha.calls == []
    assert len(_by_hand_lines(engine)) == 1 and _said(engine) == [f"Held from the app: holding until {_until(engine)}"]


# ----------------------------------------------------------------------------- a lamp in the look's slow fade
async def test_a_lamp_put_back_during_the_lamps_fade_rejoins_it(engine, fake_ha):
    await _lamps_up(engine, fake_ha, fade=20)
    fade = engine.lamps.fade
    assert fade is not None and LAMP in engine.lamps._sent  # the fade has sent it its first step
    point = engine.lamps._sent[LAMP].command
    await _at_its_switch(fake_ha, state="on", brightness=255)
    assert LAMP in fade.dropped and LAMP in engine.lamps.by_hand
    await _judged()
    await _still()
    assert engine.lamps.fade is fade and LAMP not in fade.dropped and LAMP not in engine.lamps.by_hand
    sent = _sent_to(fake_ha, LAMP)
    assert sent and sent[-1] == point[1] and sent[-1] != AT_40  # its point on the line, not the look's end
    assert _said(engine) == ["Desk Lamp switched on by hand: put back"]  # (it was off before the fade)


def _dry_run(engine) -> None:
    s = engine.settings()
    s.dry_run = True
    engine.save_settings(s)


async def test_a_dry_run_leaves_the_lamp_as_set(engine, fake_ha):
    """In a dry run nothing is sent, so the lamp stays marked by hand (nothing sends to it until the next look) and
    nothing counts toward the limits."""
    await _lamps_up(engine, fake_ha)
    _dry_run(engine)
    await _at_its_switch(fake_ha)
    await _judged()
    await _still()
    assert _sent_to(fake_ha, LAMP) == []
    assert _said(engine) == [f"{SWITCHED}: would be put back (dry run)"]
    assert engine.lamps.by_hand == {LAMP}
    assert not engine.put_back.restores and engine.put_back.chapter_restores == 0
    assert any(e["message"].startswith("DRY RUN — would send") for e in engine.store.recent_log())


async def test_a_dry_run_leaves_a_lamp_out_of_the_lamps_fade(engine, fake_ha):
    await _lamps_up(engine, fake_ha, fade=20)
    fade = engine.lamps.fade
    _dry_run(engine)
    await _at_its_switch(fake_ha, state="on", brightness=255)
    await _judged()
    await _still()
    assert engine.lamps.fade is fade and LAMP in fade.dropped and LAMP in engine.lamps.by_hand
    assert _said(engine) == ["Desk Lamp switched on by hand: would be put back (dry run)"]


# ----------------------------------------------------------------------------- stopping
async def test_a_lamp_being_judged_when_cadence_stops_is_dropped(engine, fake_ha):
    await _lamps_up(engine, fake_ha)
    await _at_its_switch(fake_ha)
    await engine.stop()
    await asyncio.sleep(SETTLE + STILL + 0.1)
    assert engine.put_back.wait is None and not _sent_to(fake_ha, LAMP)
    assert _said(engine) == ["Desk Lamp was changed by hand: not put back, Cadence stopped"]  # said once, and nothing more
    assert engine.lamps.by_hand == {LAMP}


# ----------------------------------------------------------------------------- a keypad restore still being checked
async def test_a_lamp_change_keeps_a_keypad_restores_landing_check(engine, fake_ha):
    _grace(engine, 0.6)
    await _lamps_up(engine, fake_ha)
    await _wall(fake_ha)
    await _until_restored(fake_ha, 1)  # pressed; its LED never lights again (a lost press, a dimmer held)
    await asyncio.sleep(0.05)
    await _at_its_switch(fake_ha)  # inside the restore's grace: a wait of the lamp alone
    await _until_restored(fake_ha, 2)
    assert len(_restores(fake_ha)) == 2  # the keypad look is still tried again
    await _still()
    await engine.lamps.settle()
    assert _sent_to(fake_ha, LAMP) == [AT_40]  # and the lamp put back, once
    assert _said(engine) == [f"{TEXT}: put back", f"{SWITCHED}: put back", f"{TEXT}: put back"]


async def test_the_retry_after_a_mixed_restore_names_only_the_keypad_lights(engine, fake_ha):
    _grace(engine, 0.4)
    await _lamps_up(engine, fake_ha)
    await _wall(fake_ha)
    await _judged()
    await _at_its_switch(fake_ha)  # folded in: one restore of both
    await _until_restored(fake_ha, 2)  # its LED never lights: tried again
    await _settle()
    mixed = "Hall Pots switched off at a wall control and Desk Lamp switched off by hand"
    assert _said(engine) == [f"{mixed}: put back", f"{TEXT}: put back"]
    assert _sent_to(fake_ha, LAMP) == [AT_40]  # the lamp's burst checked it: not sent again


# ----------------------------------------------------------------------------- what could not be put back
async def test_a_refused_keypad_part_is_said_apart_from_the_lamps(engine, fake_ha):
    await _lamps_up(engine, fake_ha)
    fake_ha.failing[("scene", "turn_on")] = "refused"
    await _wall(fake_ha)
    await _judged()
    await _at_its_switch(fake_ha)
    await _judged()
    await _still()
    assert _sent_to(fake_ha, LAMP) == [AT_40]
    assert _said(engine) == [f"{SWITCHED}: put back; {TEXT}: could not be put back"]
    assert len(engine.put_back.restores) == 1 and engine.telling.hand_change["text"] == SWITCHED


async def test_a_lamp_that_cannot_be_reached_is_owed_not_put_back(engine, fake_ha):
    await _lamps_up(engine, fake_ha)
    await _at_its_switch(fake_ha)
    await _judged()
    await fake_ha.fire(LAMP, "unavailable", friendly_name="Desk Lamp")  # its wall switch cut its power while Cadence waited
    await _still()
    assert _sent_to(fake_ha, LAMP) == [] and len(engine.put_back.restores) == 0
    assert _said(engine) == [f"{SWITCHED}: could not be put back"]
    assert LAMP in engine.lamps.owed and LAMP not in engine.lamps.by_hand  # as a lamp unreachable when a look is sent
    await fake_ha.fire(LAMP, "on", **fake_ha.lamps[LAMP], **CT, brightness=255)  # back: sent its level, as owed lamps are
    await engine.lamps.settle()
    assert _sent_to(fake_ha, LAMP) == [AT_40] and fake_ha.attr(LAMP, "brightness") == 102


async def test_a_lamp_whose_send_is_refused_is_not_put_back(engine, fake_ha):
    await _lamps_up(engine, fake_ha)
    fake_ha.failing[("light", "turn_on")] = "refused"
    await _at_its_switch(fake_ha)
    await _judged()
    await _still()
    assert _said(engine) == [f"{SWITCHED}: could not be put back"] and len(engine.put_back.restores) == 0


# ----------------------------------------------------------------------------- Cadence's own late report
async def test_a_late_report_of_cadences_own_send_is_not_put_back(engine, fake_ha):
    await _lamps_up(engine, fake_ha)
    look = ("light", "turn_on", {"entity_id": [LAMP]}, AT_40)
    cid = [c for done, c in fake_ha.call_contexts if done == look][-1]
    # Long after its check, the lamp reports a level of the look's own send that it passed through on the way.
    await fake_ha.fire(LAMP, "on", context=ctx(cid), **fake_ha.lamps[LAMP], **CT, brightness=30)
    assert engine.lamps.by_hand == {LAMP}  # as the runner leaves it on any chapter
    await _judged()
    await _still()
    assert fake_ha.calls == [] and len(engine.put_back.restores) == 0 and engine.put_back.wait is None
    assert _said(engine) == [] and len(_by_hand_lines(engine)) == 1


# ----------------------------------------------------------------------------- the watch keeps the longest wait
def test_the_watch_keeps_the_longest_wait():
    assert hands.KEEP_S >= REAL_STILL_MAX_S + hands.SETTLE_S + hands.BEFORE_S


async def _forty_seconds_on(engine, fake_ha, clock) -> None:
    """The watch's clock moves forty seconds on, and something else is noted, so it drops what it no longer keeps."""
    clock.t += 40
    await fake_ha.fire("light.elsewhere", "on")


async def test_a_dashboard_change_to_a_waiting_lamp_long_before_the_restore_is_seen(engine, fake_ha, monkeypatch):
    monkeypatch.setattr(put_back, "STILL_MAX_S", REAL_STILL_MAX_S)
    await _lamps_up(engine, fake_ha)
    clock = Clock(time.time())
    engine.hands.clock = clock
    await _at_its_switch(fake_ha)
    await _judged()
    clock.t += 0.1
    await _from_dashboard(fake_ha)
    await _forty_seconds_on(engine, fake_ha, clock)
    await _still()
    assert _sent_to(fake_ha, LAMP) == [] and engine.lamps.by_hand == {LAMP}
    assert _said(engine) == ["Desk Lamp switched on by Sam from Home Assistant: left as set"]


async def test_a_dashboard_change_to_a_look_light_long_before_the_restore_is_seen(engine, fake_ha, monkeypatch):
    monkeypatch.setattr(put_back, "STILL_MAX_S", REAL_STILL_MAX_S)
    await _lamps_up(engine, fake_ha)
    clock = Clock(time.time())
    engine.hands.clock = clock
    await _wall(fake_ha)
    await _judged()
    clock.t += 0.1
    fake_ha.set("person.sam", "home", user_id="u-sam", friendly_name="Sam")
    await _hear(fake_ha, call("light", "turn_on", "dash3", user="u-sam", entity_id=PORCH))
    await fake_ha.fire(PORCH, "on", context=ctx("dash3", user="u-sam"), friendly_name=NAMES[PORCH], brightness=90)
    await _forty_seconds_on(engine, fake_ha, clock)
    await _still()
    text = "Porch Pendant changed by Sam from Home Assistant"
    assert engine.hold.active and engine.hold.reason == text and _restores(fake_ha) == []
    assert _said(engine) == [f"{text}: left as set, {_until_hold(engine)}", f"{TEXT}: not put back, a hold began"]


def _until_hold(engine) -> str:
    return f"holding until {_until(engine)}"


# ----------------------------------------------------------------------------- the landing check is the keypad's alone
async def _pressed_and_never_lit(engine, fake_ha, grace: float, **chapter) -> asyncio.Task:
    """A keypad change put back: the look's scene pressed, and its LED never lights again (a lost press, a dimmer held).
    Returns the restore's landing check."""
    _grace(engine, grace)
    await _lamps_up(engine, fake_ha, **chapter)
    await _wall(fake_ha)
    await _until_restored(fake_ha, 1)
    await _settle()
    assert engine.put_back.landing is not None and not engine.put_back.landing.done()
    return engine.put_back.landing


async def test_a_restore_that_landed_is_not_tried_again(engine, fake_ha):
    _grace(engine, 0.6)
    await _lamps_up(engine, fake_ha)
    await _wall(fake_ha)
    await _until_restored(fake_ha, 1)
    await _settle()
    await _landed(fake_ha)
    await _at_its_switch(fake_ha)  # a lamp's wait beside the check
    await asyncio.sleep(0.7)
    await _still()
    assert len(_restores(fake_ha)) == 1 and engine.put_back.landing is None
    assert _said(engine) == [f"{TEXT}: put back", f"{SWITCHED}: put back"]


async def test_a_second_lamp_change_after_the_lamp_wait_keeps_the_landing_check(engine, fake_ha, monkeypatch):
    # Room under the limits: with RESTORES at 3, the retry would be the fourth put-back in ten minutes and hold instead
    # (`test_a_lamp_change_past_the_limits_keeps_the_landing_check`).
    monkeypatch.setattr(put_back, "RESTORES", 5)
    await _pressed_and_never_lit(engine, fake_ha, 1.5)
    await asyncio.sleep(0.05)
    await _at_its_switch(fake_ha)  # a lamp's own wait, which puts it back
    await _judged()
    await _still()
    await engine.lamps.settle()
    assert _sent_to(fake_ha, LAMP) == [AT_40]
    await _at_its_switch(fake_ha)  # and again, still inside the keypad restore's grace
    await _judged()
    await _until_restored(fake_ha, 2)
    assert len(_restores(fake_ha)) == 2  # the keypad look is still tried again
    assert _said(engine) == [f"{TEXT}: put back", f"{SWITCHED}: put back", f"{SWITCHED}: put back", f"{TEXT}: put back"]
    await _still()
    await engine.lamps.settle()
    assert _sent_to(fake_ha, LAMP) == [AT_40, AT_40]


async def test_a_lamp_change_while_the_keypad_restore_is_sent_keeps_its_landing_check(engine, fake_ha):
    _grace(engine, 0.8)
    await _lamps_up(engine, fake_ha)

    async def slow(target, data):
        await asyncio.sleep(0.2)  # a slow Home Assistant: the restore is being sent for a while

    fake_ha.failing[("scene", "turn_on")] = slow
    await _wall(fake_ha)
    await _judged()
    await asyncio.sleep(STILL)  # the restore is under way
    assert engine.put_back.wait is not None and engine.put_back.wait["phase"] == "sending"
    await _at_its_switch(fake_ha)
    await _until_restored(fake_ha, 2)
    assert len(_restores(fake_ha)) == 2
    await _still()
    await engine.lamps.settle()
    assert _sent_to(fake_ha, LAMP) == [AT_40]


async def test_a_lamp_change_past_the_limits_keeps_the_landing_check(engine, fake_ha):
    await _pressed_and_never_lit(engine, fake_ha, 0.8)
    engine.put_back.restores.extend([engine.hands.clock()] * 2)  # with the one just sent: the limit is reached
    await _at_its_switch(fake_ha)
    await _judged()
    gave_up = f"{SWITCHED}: keeps being changed, so Cadence has stopped putting it back"
    assert _said(engine)[-1] == gave_up and not engine.hold.active
    await asyncio.sleep(0.8)
    await _settle()
    # The check ran on: the keypad look that did not land is handed back, past the limits too, and that holds.
    assert engine.hold.active and engine.hold.reason == GAVE_UP
    assert _said(engine)[-2:] == [gave_up, f"{GAVE_UP}: holding until {_until(engine)}"]


async def test_a_keypad_change_ends_the_landing_check(engine, fake_ha):
    check = await _pressed_and_never_lit(engine, fake_ha, 0.8)
    await _wall(fake_ha, pressed=EVENING_LED)  # another scene pressed by hand: its own wait presses the look again
    await _judged()
    await _settle()
    assert check.cancelled()
    await _until_restored(fake_ha, 2)
    assert engine.put_back.landing is not check  # the newer restore checks its own


async def test_a_new_look_ends_the_landing_check(engine, fake_ha):
    s = engine.settings()
    s.sky.smooth_minutes = 0
    s.sky.min_stay_minutes = 0
    engine.save_settings(s)
    await _pressed_and_never_lit(engine, fake_ha, 0.6, reevaluate=True)
    fake_ha.set("sensor.lux", "100")  # Daytime's Cloudy look
    _freeze(engine, NINE + timedelta(seconds=5))
    await engine.tick()
    await asyncio.sleep(0.7)
    await _settle()
    assert len(_restores(fake_ha)) == 1 and _said(engine) == [f"{TEXT}: put back"]


async def test_a_hold_ends_the_landing_check(engine, fake_ha):
    await _pressed_and_never_lit(engine, fake_ha, 0.6)
    engine.hold.begin("Held from the app")
    await asyncio.sleep(0.7)
    await _settle()
    assert len(_restores(fake_ha)) == 1
    assert _said(engine) == [f"{TEXT}: put back", f"Held from the app: holding until {_until(engine)}"]


async def test_stopping_ends_the_landing_check(engine, fake_ha):
    check = await _pressed_and_never_lit(engine, fake_ha, 0.6)
    await engine.stop()
    assert check.cancelled()
    await asyncio.sleep(0.7)
    assert len(_restores(fake_ha)) == 1 and _said(engine) == [f"{TEXT}: put back"]


# ----------------------------------------------------------------------------- a lamp Home Assistant refused
async def test_a_refused_lamp_stays_by_hand_and_is_not_sent_again(engine, fake_ha, monkeypatch):
    # The burst's check first looks half a second after the send (three seconds in the add-on), long after the refusal
    # is answered: with the fixture's 50 ms a slow machine let the check look first, and re-send.
    quick_lamp_checks(monkeypatch, (0.5, 0.6, 0.7))
    await _lamps_up(engine, fake_ha)
    tried: list = []
    fake_ha.failing[("light", "turn_on")] = lambda target, data: tried.append(target) or "refused"
    await _at_its_switch(fake_ha)
    await _judged()
    await _still()
    await engine.lamps.settle()  # the burst's check has looked, and looked again
    assert _said(engine) == [f"{SWITCHED}: could not be put back"]
    assert tried == [{"entity_id": [LAMP]}]  # the put-back's one send, and no re-send after it
    assert engine.lamps.by_hand == {LAMP}  # left as set until the next look
