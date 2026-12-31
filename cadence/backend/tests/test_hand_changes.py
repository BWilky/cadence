"""A change by hand: the hold begins at once as before, then, two seconds later, Cadence says which lights were changed
and by whom or what, and holds or carries on as the chapter says."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from cadence.engine.by_hand import hands
from cadence.engine.by_hand.hands import HandChange
from cadence.models import PresenceRuntime
from cadence.store import KIND_RUNTIME

from .conftest import make_engine
from .test_chapter_ends import _ch, _template, _tick, at, clock
from .test_engine import TZ, _configure, _freeze
from .test_hands import _hear, call, ctx, started
from .test_hold_for import _chapter

NINE = datetime(2026, 9, 22, 9, 0, tzinfo=TZ)  # Daytime (08:30), lux 500: its Sunny look
HALL, PORCH, FAN = "light.hall_pots", "light.porch_pendant", "switch.hall_fan"
NAMES = {HALL: "Hall Pots", PORCH: "Porch Pendant", FAN: "Hall Fan"}
SUNNY, SUNNY_LED, EVENING_LED = "scene.day_sunny", "switch.led_day_sunny", "switch.led_evening"
LOOK = "The lights of Daytime — Sunny were changed by hand"  # the provisional reason, and the words when nothing is known


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    """Judge after a twentieth of a second, and see from the moment the engine connected."""
    monkeypatch.setattr(hands, "SETTLE_S", 0.05)
    monkeypatch.setattr(hands, "BLIND_S", 0)


async def _settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


async def _judged() -> None:
    """Long enough for the judging task to have waited and acted."""
    await asyncio.sleep(0.15)
    await _settle()


async def _switch(fake_ha, eid: str, state: str, context: dict | None = None) -> None:
    attrs = {"brightness": 200} if state == "on" and eid.startswith("light.") else {}
    await fake_ha.fire(eid, state, context=context, friendly_name=NAMES[eid], **attrs)


async def _look_up(engine, fake_ha, mode: str = "hold", *, lights=(HALL, PORCH), **chapter) -> None:
    """Daytime's Sunny look up at nine and landed, on a chapter whose choice is `mode`; the look's keypad scene sets
    `lights` (none: the Lutron Scene Fade integration is not installed)."""
    _configure(engine, fake_ha)
    fake_ha.lutron_scenes = {SUNNY: list(lights)} if lights else {}
    for eid in lights or (HALL, PORCH):
        fake_ha.set(eid, "on", brightness=200, friendly_name=NAMES[eid])
    _chapter(engine, on_hand_change=mode, **chapter)
    _freeze(engine, NINE)
    await engine.tick()
    await _settle()
    await fake_ha.fire(SUNNY_LED, "on")  # the look's own LED lights as expected
    for k in list(engine.look_watch.expected_leds):
        engine.look_watch.expected_leds[k] = (engine.look_watch.expected_leds[k][0], time.time() - 1)


def _said(engine) -> list[str]:
    """The Activity lines about changes by hand, oldest first."""
    return [e["message"] for e in reversed(engine.store.recent_log()) if e["kind"] == "override"]


def _until(engine) -> str:
    return datetime.fromisoformat(engine.hold.until).strftime("%H:%M")


# ----------------------------------------------------------------------------- Hold, as before
async def test_hold_begins_at_once_as_before(engine, fake_ha):
    await _look_up(engine, fake_ha)
    assert engine.look_on.transition is not None and engine.exec.lutron_fades  # the look's 20-minute fade is under way
    done: list[str] = []
    for name, owner in (("cancel_all_fades", engine.exec), ("stop_lutron_fades_soon", engine.exec), ("stop", engine.lamps)):
        real = getattr(owner, name)
        setattr(owner, name, lambda real=real, name=name: (done.append(name), real())[1])
    await _switch(fake_ha, HALL, "off")
    await fake_ha.fire(SUNNY_LED, "off")
    # In the same call as the LED change, before any sleep: the hold, and everything it stops.
    assert engine.hold.active and engine.hold.reason == LOOK
    assert done == ["cancel_all_fades", "stop_lutron_fades_soon", "stop"]
    assert engine.lamps.running is False and engine.look_on.transition is None
    assert engine.store.get(KIND_RUNTIME, "state")["hold"]["active"] is True
    assert [e["type"] for e in engine.day_journal.record.events if e["type"] == "hold"] == ["hold"]  # the journal's at once, too
    assert _said(engine) == []  # the Activity line waits for the judging
    await _judged()
    assert engine.hold.reason == "Hall Pots switched off at a wall control"


async def test_the_reason_names_the_lights_and_a_wall_control(engine, fake_ha):
    await _look_up(engine, fake_ha)
    await _switch(fake_ha, HALL, "off")
    await _switch(fake_ha, PORCH, "off")
    await fake_ha.fire(SUNNY_LED, "off")
    await _judged()
    text = "Hall Pots and Porch Pendant switched off at a wall control"
    assert engine.hold.active and engine.hold.reason == text
    assert _said(engine) == [f"{text}: holding until {_until(engine)}"]
    line = next(e for e in engine.store.recent_log() if e["kind"] == "override")
    assert line["level"] == "warning"
    assert [(d["entity_id"], d["name"], d["change"]) for d in line["detail"]["lights"]] == [
        (HALL, "Hall Pots", "off"),
        (PORCH, "Porch Pendant", "off"),
    ]
    hold = [e for e in engine.day_journal.record.events if e["type"] == "hold"]
    assert [e["reason"] for e in hold] == [text]  # the day journal carries the final reason
    assert engine.store.get(KIND_RUNTIME, "state")["hold"]["reason"] == text
    await engine.tick()
    assert engine.last_status.hold.reason == text
    assert engine.last_status.hand_change["outcome"] == "hold" and engine.last_status.hand_change["text"] == text


async def test_the_reason_names_the_person(engine, fake_ha):
    await _look_up(engine, fake_ha)
    fake_ha.set("person.sam", "home", user_id="u-sam", friendly_name="Sam")
    await _hear(fake_ha, call("light", "turn_off", "dash1", user="u-sam", entity_id=HALL))
    await _switch(fake_ha, HALL, "off", ctx("dash1", user="u-sam"))
    await fake_ha.fire(SUNNY_LED, "off")
    await _judged()
    assert engine.hold.reason == "Hall Pots switched off by Sam from Home Assistant"
    assert _said(engine) == [f"Hall Pots switched off by Sam from Home Assistant: holding until {_until(engine)}"]


async def test_the_reason_names_the_automation(engine, fake_ha):
    await _look_up(engine, fake_ha)
    await _hear(fake_ha, started("automation", "Evening Routine", "auto1"))
    await _hear(fake_ha, call("light", "turn_off", "auto1", entity_id=PORCH))
    await _switch(fake_ha, PORCH, "off", ctx("auto1"))
    await fake_ha.fire(SUNNY_LED, "off")
    await _judged()
    assert engine.hold.reason == "Porch Pendant switched off by the automation Evening Routine"


async def test_another_scene_pressed(engine, fake_ha):
    await _look_up(engine, fake_ha)
    await fake_ha.fire(EVENING_LED, "on")  # Evening pressed at a keypad: its LED comes on, the look's goes off
    await fake_ha.fire(SUNNY_LED, "off")
    await _judged()
    text = "The scene Evening — Dark was pressed at a wall keypad"
    assert engine.hold.reason == text
    assert _said(engine) == [f"{text}: holding until {_until(engine)}"]


async def test_lights_not_known_falls_back_to_the_look(engine, fake_ha):
    await _look_up(engine, fake_ha, lights=())  # Lutron Scene Fade is not installed: the look's lights cannot be asked for
    assert engine.look_watch.lights is None
    await _switch(fake_ha, HALL, "off")
    await fake_ha.fire(SUNNY_LED, "off")
    await _judged()
    assert engine.hold.reason == LOOK
    assert _said(engine) == [f"{LOOK}: holding until {_until(engine)}"]


@pytest.mark.parametrize("mode", ["hold", "carry_on"])
async def test_one_press_one_message(engine, fake_ha, mode):
    await _look_up(engine, fake_ha, mode)
    await fake_ha.fire(SUNNY_LED, "off")  # one press of Evening: two LED changes, and the lights move
    await _switch(fake_ha, HALL, "off")
    await fake_ha.fire(EVENING_LED, "on")
    await _judged()
    assert len(_said(engine)) == 1
    assert _said(engine)[0].startswith("Hall Pots switched off at a wall control: ")
    await engine.tick()
    assert len(_said(engine)) == 1


# ----------------------------------------------------------------------------- Carry on
async def test_carry_on_starts_no_hold(engine, fake_ha):
    await _look_up(engine, fake_ha, "carry_on")
    await _switch(fake_ha, HALL, "off")
    await fake_ha.fire(SUNNY_LED, "off")
    assert not engine.hold.active  # nothing stops: no hold, now or after the judging
    await _judged()
    assert not engine.hold.active
    assert _said(engine) == ["Hall Pots switched off at a wall control: carrying on"]
    await engine.tick()
    assert not engine.hold.active
    assert engine.last_status.hand_change == {
        "at": NINE.isoformat(timespec="seconds"),
        "text": "Hall Pots switched off at a wall control",
        "outcome": "carry_on",
    }


@pytest.mark.parametrize("reevaluate", [True, False])
async def test_carry_on_lets_the_next_look_through(engine, fake_ha, reevaluate):
    await _look_up(engine, fake_ha, "carry_on", reevaluate=reevaluate)
    s = engine.settings()
    s.sky.smooth_minutes = 0
    s.sky.min_stay_minutes = 0
    engine.save_settings(s)
    await _switch(fake_ha, HALL, "off")
    await fake_ha.fire(SUNNY_LED, "off")
    await _judged()
    fake_ha.calls.clear()
    fake_ha.set("sensor.lux", "100")  # the sky clouds over
    _freeze(engine, NINE + timedelta(minutes=20))
    await engine.tick()
    sent = [c for c in fake_ha.calls if "scene.day_cloudy" in str(c)]
    assert bool(sent) is reevaluate  # the cloudy look replaces the change only on a chapter that changes look while it runs


# ----------------------------------------------------------------------------- when nothing is judged
async def test_nothing_is_judged_in_an_empty_building(engine, fake_ha):
    await _look_up(engine, fake_ha)
    now = NINE.isoformat()
    engine.only_occupied.record = PresenceRuntime(state="empty", since=now, last_activity=now)
    await fake_ha.fire(SUNNY_LED, "off")  # the LED follows the lights going off: nobody pressed anything
    await _judged()
    assert not engine.hold.active and engine.keypad_changes.task is None
    assert _said(engine) == [] and engine.telling.hand_change is None


async def test_a_change_during_a_hold_is_not_judged(engine, fake_ha):
    await _look_up(engine, fake_ha)
    engine.hold.begin("Someone was here")
    before = _said(engine)
    await _switch(fake_ha, HALL, "off")
    await fake_ha.fire(SUNNY_LED, "off")
    assert engine.keypad_changes.task is None
    await _judged()
    assert engine.hold.reason == "Someone was here" and _said(engine) == before and engine.telling.hand_change is None


async def test_the_reason_has_no_holding_tail(engine, fake_ha):
    await _look_up(engine, fake_ha)
    await _switch(fake_ha, HALL, "off")
    await fake_ha.fire(SUNNY_LED, "off")
    assert ": holding" not in engine.hold.reason
    await _judged()
    await engine.tick()
    for reason in (engine.hold.reason, engine.last_status.hold.reason, engine.store.get(KIND_RUNTIME, "state")["hold"]["reason"]):
        assert ": holding" not in reason and reason == "Hall Pots switched off at a wall control"
    assert _said(engine)[0].endswith(f": holding until {_until(engine)}")


async def test_hand_change_survives_a_restart(engine, fake_ha, store, tmp_path):
    await _look_up(engine, fake_ha, "carry_on")
    await _switch(fake_ha, HALL, "off")
    await fake_ha.fire(SUNNY_LED, "off")
    await _judged()
    assert store.get(KIND_RUNTIME, "state")["hand"] == engine.telling.hand_change
    again = make_engine(store, fake_ha, tmp_path)
    _freeze(again, NINE + timedelta(minutes=1))
    await again.tick()
    assert again.last_status.hand_change == {
        "at": NINE.isoformat(timespec="seconds"),
        "text": "Hall Pots switched off at a wall control",
        "outcome": "carry_on",
    }


async def test_a_restart_inside_the_wait_keeps_the_provisional_hold(engine, fake_ha, store, tmp_path):
    await _look_up(engine, fake_ha)
    await _switch(fake_ha, HALL, "off")
    await fake_ha.fire(SUNNY_LED, "off")
    await engine.stop()  # before the judging: the add-on stops
    again = make_engine(store, fake_ha, tmp_path)
    _freeze(again, NINE + timedelta(minutes=1))
    await again.tick()
    assert again.hold.active and again.hold.reason == LOOK and again.last_status.hold.reason == LOOK


# ----------------------------------------------------------------------------- what could read as a wall control
async def test_a_judging_that_fails_leans_through_home_assistant(engine, fake_ha, caplog):
    await _look_up(engine, fake_ha)

    def broken(*args, **kwargs) -> HandChange:
        raise RuntimeError("broken")

    engine.hands.judge = broken  # type: ignore[method-assign]
    await _switch(fake_ha, HALL, "off")
    await fake_ha.fire(SUNNY_LED, "off")
    with caplog.at_level(logging.WARNING):
        await _judged()
    assert engine.hold.active and engine.hold.reason == LOOK  # the provisional reason stands
    assert _said(engine) == [f"{LOOK}: holding until {_until(engine)}"]
    detail = next(e for e in engine.store.recent_log() if e["kind"] == "override")["detail"]
    assert detail["source"] == "home_assistant" and detail["known"] is False
    assert any("broken" in r.getMessage() or (r.exc_info and "broken" in str(r.exc_info[1])) for r in caplog.records)


async def test_the_looks_switched_loads_are_watched(engine, fake_ha):
    await _look_up(engine, fake_ha, lights=(HALL, FAN))
    assert engine.look_watch.lights == {HALL, FAN}
    fake_ha.set("switch.other", "on")
    await fake_ha.fire("switch.other", "off")  # a switch not in the look: not noted
    await _switch(fake_ha, FAN, "off")
    assert engine.hands.last_change([FAN]) is not None and engine.hands.last_change(["switch.other"]) is None
    await fake_ha.fire(SUNNY_LED, "off")
    await _judged()
    assert engine.hold.reason == "Hall Fan switched off at a wall control"


async def test_a_registry_answer_that_is_not_a_list_is_a_failed_read(engine, fake_ha):
    async def odd(msg_type, **kwargs):
        return {"error": "not a list"}

    fake_ha.command = odd
    engine.on_connection(True)
    await _settle()
    assert engine.registries._entities is None
    assert engine.registries.lutron("scene.reading_nook")  # leans towards "through Home Assistant"
    said = [e["message"] for e in engine.store.recent_log() if "device lists" in e["message"]]
    assert len(said) == 1


async def test_odd_target_values_are_ignored(engine, fake_ha):
    fake_ha.registry_entities = [
        {"entity_id": HALL, "platform": "lutron", "area_id": "hall", "device_id": "dev", "labels": 5},
        {"entity_id": PORCH, "platform": "lutron", "area_id": ["odd"], "device_id": {"x": 1}, "labels": ["outside"]},
    ]
    fake_ha.registry_devices = [{"id": "dev", "area_id": "hall"}]
    engine.on_connection(True)
    await _settle()
    assert engine.registries._entities is not None
    for target in (
        {"entity_id": 5},
        {"entity_id": None},
        {"entity_id": [[HALL]], "area_id": 3.5},
        {"area_id": {"hall": 1}, "device_id": [None, 7], "label_id": [["outside"]]},
        {"entity_id": [HALL, 5, None]},
    ):
        got = engine.registries.expand(target)
        assert got <= {HALL}
    assert engine.registries.expand({"area_id": "hall"}) == {HALL}
    assert engine.registries.expand({"label_id": "outside"}) == {PORCH}


# ----------------------------------------------------------------------------- a second change while the judging waits
async def test_a_second_change_after_the_hold_ended_holds_again(engine, fake_ha):
    await _look_up(engine, fake_ha)
    await fake_ha.fire(SUNNY_LED, "off")  # the hold begins
    engine.hold.release("resumed", why="resume")  # Resume, inside the two seconds
    await fake_ha.fire(EVENING_LED, "on")  # and Evening pressed, still inside them
    assert engine.hold.active and engine.hold.reason == LOOK  # a hold again, at once, as before
    await _judged()
    text = "The scene Evening — Dark was pressed at a wall keypad"
    assert engine.hold.active and engine.hold.reason == text
    held = [m for m in _said(engine) if ": holding until" in m]
    assert held == [f"{text}: holding until {_until(engine)}"]
    assert engine.telling.hand_change["outcome"] == "hold" and engine.telling.hand_change["text"] == text


async def test_carried_on_then_a_holding_chapter_then_a_second_change(engine, fake_ha):
    await _look_up(engine, fake_ha, "carry_on")
    await fake_ha.fire(SUNNY_LED, "off")  # carried on: no hold
    assert not engine.hold.active
    engine.timetable.running = replace(
        engine.timetable.running, chapter=engine.timetable.chapter.model_copy(update={"on_hand_change": "hold"})
    )  # the tick moved on
    await fake_ha.fire(EVENING_LED, "on")
    assert engine.hold.active and engine.hold.reason == LOOK
    await _judged()
    text = "The scene Evening — Dark was pressed at a wall keypad"
    assert engine.hold.reason == text
    assert _said(engine) == [f"{text}: holding until {_until(engine)}"]
    assert engine.telling.hand_change["outcome"] == "hold"


async def test_a_hold_that_ended_inside_the_wait_is_said_so(engine, fake_ha):
    await _look_up(engine, fake_ha)
    before = {"at": "2026-09-22T08:40:00-07:00", "text": "Porch Pendant switched on at a wall control", "outcome": "carry_on"}
    engine.telling.hand_change = dict(before)
    await _switch(fake_ha, HALL, "off")
    await fake_ha.fire(SUNNY_LED, "off")
    engine.hold.release("resumed", why="resume")
    await _judged()
    assert not engine.hold.active
    assert _said(engine)[-1] == "Hall Pots switched off at a wall control: the hold had already ended"
    assert engine.telling.hand_change == before  # nothing holds: the latest change kept for the Now page stays as it was


async def test_a_stop_inside_the_wait_still_says_the_hold(engine, fake_ha):
    await _look_up(engine, fake_ha)
    await _switch(fake_ha, HALL, "off")
    await fake_ha.fire(SUNNY_LED, "off")
    until = _until(engine)
    await engine.stop()
    assert _said(engine) == [f"{LOOK}: holding until {until}"]


async def test_a_failure_while_acting_still_says_the_hold(engine, fake_ha):
    await _look_up(engine, fake_ha)

    def broken(*args, **kwargs) -> None:
        raise RuntimeError("broken")

    engine.keypad_changes._act_on_hand_change = broken  # type: ignore[method-assign]
    await _switch(fake_ha, HALL, "off")
    await fake_ha.fire(SUNNY_LED, "off")
    await _judged()
    assert engine.hold.active and engine.hold.reason == LOOK
    assert _said(engine) == [f"{LOOK}: holding until {_until(engine)}"]


@pytest.mark.parametrize(
    "led, state, held",
    [(SUNNY_LED, "off", False), ("switch.led_day_cloudy", "on", False), (EVENING_LED, "on", True)],
    ids=["the look left goes off", "the look sent comes on", "another scene is pressed"],
)
async def test_the_keypads_answering_while_the_next_look_is_sent_begin_no_hold(engine, fake_ha, led, state, held):
    """At a chapter change the keypad lights may move before Home Assistant has answered the calls. What the look does to them is
    expected by then; a real press of another scene in that moment is still someone's."""
    _configure(engine, fake_ha)
    _template(engine, _ch("a", clock("08:00"), "day_sunny"), _ch("b", clock("12:00"), "day_cloudy"))
    await _tick(engine, at(8))
    await fake_ha.fire(SUNNY_LED, "on")
    await _tick(engine, at(11))

    async def moves(target, data) -> None:
        await fake_ha.fire(led, state)

    fake_ha.failing[("scene", "turn_on")] = moves
    calls = await _tick(engine, at(12))
    fake_ha.failing.clear()
    assert [c[2]["entity_id"] for c in calls if c[:2] == ("scene", "turn_on")] == ["scene.day_cloudy"]
    assert engine.hold.active is held and (engine.keypad_changes.pending is not None) is held
    await _judged()
    assert await _tick(engine, at(12, 1)) == [] and engine.hold.active is held
