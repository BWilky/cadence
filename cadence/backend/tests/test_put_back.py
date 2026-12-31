"""Put them back: on a chapter whose choice is "put_back", a change made at a wall control is undone once the look's
lights have been still for a while; a change made through Home Assistant holds; the template's own off scene, on a day
that runs only when occupied, stands."""

from __future__ import annotations

import asyncio
import time
from datetime import timedelta

import pytest

from cadence.engine import hands
from cadence.engine.by_hand import put_back
from cadence.engine.engine import KIND_SCENE, KIND_TEMPLATE
from cadence.engine.hands import HandChange
from cadence.models import AwayRuntime, CadenceScene, HAAction, PresenceRuntime, SceneLink

from .conftest import make_engine
from .test_engine import _freeze
from .test_hand_changes import EVENING_LED, HALL, NAMES, NINE, PORCH, SUNNY, SUNNY_LED, _look_up, _said, _settle, _switch, _until
from .test_hands import _context_of, _hear, call, ctx
from .test_hold_for import _chapter
from .test_presence import _block
from .test_storylines import _storyline

SETTLE = 0.03  # the judging's wait, in these tests
STILL = 0.25  # the still time, in these tests
TEXT = "Hall Pots switched off at a wall control"
OFF_LED, HALL_OFF_LED = "switch.led_all_off", "switch.led_hall_off"
CLOUDY, CLOUDY_LED = "scene.day_cloudy", "switch.led_day_cloudy"
SENSOR = "binary_sensor.motion"
LAMP = "light.desk_lamp"


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    """Judge after three hundredths of a second, see from the moment the engine connected, and wait a short still time."""
    monkeypatch.setattr(hands, "SETTLE_S", SETTLE)
    monkeypatch.setattr(hands, "BLIND_S", 0)
    monkeypatch.setattr(put_back, "STILL_S", STILL)
    monkeypatch.setattr(put_back, "STILL_MAX_S", 3.0)


@pytest.fixture(autouse=True)
async def _no_wait_left(engine):
    """A wait or a landing check still pending when a test ends is cancelled, as the engine's stop does."""
    yield
    tasks = [t for t in engine.put_back.tasks if not t.done()]
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


def _grace(engine, seconds: float) -> None:
    """A restore's LEDs get a short grace time, so whether it landed is known soon."""
    engine.put_back._restore_grace = lambda: seconds  # type: ignore[method-assign]


def _no_slow_fades(engine) -> None:
    """Looks go out at once (no Lutron slow fade): a restore then presses the scene."""
    s = engine.settings()
    s.lutron_fade = False
    engine.save_settings(s)


def _off_scenes(engine, fake_ha) -> None:
    """Two off buttons on the keypads: All Off (every light) and Hall Off."""
    for sid, name, scene, led in (("all_off", "All Off", "scene.all_off", OFF_LED), ("hall_off", "Hall Off", "scene.hall_off", HALL_OFF_LED)):
        sc = CadenceScene(id=sid, name=name, ha_scenes=[SceneLink(entity_id=scene, led_entity=led)])
        engine.store.put(KIND_SCENE, sid, sc.model_dump())
        fake_ha.set(led, "off")


def _occupied_only(engine, fake_ha, *, seen: bool = True) -> None:
    """The day runs only when occupied, with All Off as its off scene; someone is on the sensor, or nobody."""
    t = engine.store.get(KIND_TEMPLATE, "standard_day")
    t["presence"] = _block(sensor=SENSOR)
    engine.store.put(KIND_TEMPLATE, "standard_day", t)
    fake_ha.set(SENSOR, "on" if seen else "off", _age_s=60)


async def _ready(engine, fake_ha, **chapter) -> None:
    """Daytime's Sunny look up and landed, its own slow fade long over, on a chapter that puts its lights back."""
    await _look_up(engine, fake_ha, "put_back", **chapter)
    engine.exec.forget_lutron_fades()
    engine.look_on.transition = None
    await _settle()
    fake_ha.calls.clear()


async def _mid_fade(engine, fake_ha, into: timedelta, mode: str = "put_back") -> None:
    """Daytime's 20-minute entry fade under way, `into` it: the look's LED has not lit yet."""
    await _look_up(engine, fake_ha, mode)
    assert engine.exec.lutron_fades and engine.look_on.transition is not None
    fake_ha.set(SUNNY_LED, "off")  # (as it is until the fade lands)
    engine.look_watch.active_leds.discard(SUNNY_LED)
    engine.look_watch.expected_leds[SUNNY_LED] = ("on", time.time() + 20 * 60 + 60)
    _freeze(engine, NINE + into)
    await _settle()
    fake_ha.calls.clear()


def _job(engine) -> int:
    """The Lutron Scene Fade job of the look's fade (the one Cadence tracks)."""
    return int(next(iter(engine.exec.lutron_fades)))


async def _step(engine, fake_ha, eid: str = PORCH, brightness: int = 150) -> None:
    """A step of the look's own fade on one light."""
    await fake_ha.fade_step(_job(engine), eid, "on", brightness=brightness, friendly_name=NAMES[eid])


async def _released(engine, fake_ha, eid: str = HALL) -> None:
    """The Lutron Scene Fade integration lets go of a light someone changed during its fade."""
    data = {"job_id": _job(engine), "entity_id": eid, "reason": "override", "scene": SUNNY}
    await fake_ha.emit_event("lutron_scene_fade_released", data)


def _faded(fake_ha) -> list[dict]:
    return [c[3] for c in fake_ha.calls if c[:2] == ("lutron_scene_fade", "fade_to_scene")]


def _restores(fake_ha, scene: str = SUNNY) -> list[tuple]:
    return [c for c in fake_ha.calls if c[:3] == ("scene", "turn_on", {"entity_id": scene})]


async def _wall(fake_ha, *lights: str, pressed: str | None = None, led: str = SUNNY_LED) -> None:
    """Lights switched off at a wall control (or another scene pressed there): the look's LED goes off."""
    for eid in lights or (HALL,):
        await _switch(fake_ha, eid, "off")
    if pressed:
        await fake_ha.fire(pressed, "on")
    await fake_ha.fire(led, "off")


async def _judged() -> None:
    """Long enough for a judging to have waited and acted."""
    await asyncio.sleep(SETTLE + 0.07)
    await _settle()


async def _still() -> None:
    """Longer than the still time."""
    await asyncio.sleep(STILL + 0.12)
    await _settle()


LONG_STILL = 0.6  # the still time of the tests that check, mid-wait, that nothing was sent yet


async def _long_still() -> None:
    """Longer than LONG_STILL."""
    await asyncio.sleep(LONG_STILL + 0.12)
    await _settle()


async def _until_restored(fake_ha, n: int, scene: str = SUNNY) -> None:
    """Until the `n`th restore has been sent (at most two seconds)."""
    for _ in range(100):
        if len(_restores(fake_ha, scene)) >= n:
            return
        await asyncio.sleep(0.02)


async def _landed(fake_ha, *lights: str, led: str = SUNNY_LED) -> None:
    """The restore lands: its lights come back, and so does the look's LED."""
    for eid in lights or (HALL,):
        await _switch(fake_ha, eid, "on")
    await fake_ha.fire(led, "on")


GAVE_UP = f"{TEXT}: keeps being changed, so Cadence has stopped putting it back"


# ----------------------------------------------------------------------------- a wall control: put back
async def test_a_wall_change_is_put_back(engine, fake_ha, monkeypatch):
    monkeypatch.setattr(put_back, "STILL_S", LONG_STILL)  # "still waiting" below holds with half a second to spare
    sc = CadenceScene(**engine.store.get(KIND_SCENE, "day_sunny"))
    sc.extra_actions = [HAAction(domain="input_boolean", service="turn_on", target={"entity_id": "input_boolean.sign"})]
    engine.store.put(KIND_SCENE, "day_sunny", sc.model_dump())
    await _ready(engine, fake_ha, music={"plays": [{"kind": "play", "entity_id": "media_player.hall"}]})
    journal = [dict(e) for e in engine.day_journal.record.events]
    await _wall(fake_ha)
    assert not engine.hold.active  # nothing holds at once on a chapter that puts its lights back
    await _judged()
    assert not engine.hold.active and fake_ha.calls == [] and _said(engine) == []  # waiting for the lights to be still
    await _long_still()
    # The look's keypad scene, the quick way, and nothing else: no extra actions, no music.
    assert fake_ha.calls == [("scene", "turn_on", {"entity_id": SUNNY}, None)]
    assert not engine.hold.active
    assert _said(engine) == [f"{TEXT}: put back"]
    assert engine.telling.hand_change == {"at": NINE.isoformat(timespec="seconds"), "text": TEXT, "outcome": "put_back"}
    assert engine.day_journal.record.events == journal  # no entry in the day journal
    assert engine.look_on.record["scenes"] == ["day_sunny"] and engine.look_watch.expected_leds[SUNNY_LED][0] == "on"
    await engine.tick()
    assert engine.last_status.hand_change["outcome"] == "put_back" and engine.last_status.hold.active is False


async def test_a_links_own_transition_is_sent(engine, fake_ha):
    await _ready(engine, fake_ha)
    sc = CadenceScene(**engine.store.get(KIND_SCENE, "day_sunny"))
    sc.ha_scenes = [SceneLink(entity_id=SUNNY, led_entity=SUNNY_LED, transition=3)]
    engine.store.put(KIND_SCENE, "day_sunny", sc.model_dump())
    await _wall(fake_ha)
    await _judged()
    await _still()
    assert fake_ha.calls == [("scene", "turn_on", {"entity_id": SUNNY}, {"transition": 3})]


async def test_a_restore_leaves_every_lamps_by_hand_mark(engine, fake_ha):
    await _ready(engine, fake_ha)
    engine.lamps.by_hand.add(LAMP)  # someone set a lamp by hand earlier
    await _wall(fake_ha)
    await _judged()
    await _still()
    assert len(_restores(fake_ha)) == 1
    assert LAMP in engine.lamps.by_hand


# ----------------------------------------------------------------------------- during the chapter's own slow fade
async def test_a_restore_during_the_entry_fade_fades_on(engine, fake_ha):
    await _mid_fade(engine, fake_ha, timedelta(minutes=5))
    transition = dict(engine.look_on.transition)
    await _step(engine, fake_ha, PORCH, 140)  # the fade steps the look's lights, before the change and during the wait
    await _wall(fake_ha, pressed=EVENING_LED, led=OFF_LED)  # Evening pressed at a wall keypad, five minutes in
    await _step(engine, fake_ha, PORCH, 145)
    await _judged()
    assert not engine.hold.active  # its steps are Cadence's own: the change was made at a wall control
    for level in (150, 155, 160):
        await asyncio.sleep(STILL / 3)
        await _step(engine, fake_ha, PORCH, level)  # and they do not keep the wait from ending
    await _still()
    # The look's fade again, from where the lights are, over the 15 minutes it had left; no press that would jump it.
    assert [c[:2] for c in fake_ha.calls] == [("lutron_scene_fade", "stop"), ("lutron_scene_fade", "fade_to_scene")]
    assert fake_ha.calls[-1][3] == {"scene": SUNNY, "duration": 900}
    assert _restores(fake_ha) == []
    assert engine.look_on.transition == transition  # the chapter still arrives when it would have
    assert engine.look_watch.expected_leds[SUNNY_LED][0] == "on" and engine.look_watch.expected_leds[SUNNY_LED][1] > time.time() + 900
    assert _said(engine) == [f"{TEXT}: put back"]
    await fake_ha.fire(EVENING_LED, "off")  # the fade's end: the scene is pressed, its LED lights
    await fake_ha.fire(SUNNY_LED, "on")
    assert SUNNY_LED in engine.look_watch.active_leds and SUNNY_LED not in engine.look_watch.expected_leds  # the look landed
    assert engine.keypad_changes.task is None
    await _judged()
    assert not engine.hold.active and len(_said(engine)) == 1


async def test_a_restore_that_fades_on_is_not_checked_for_landing(engine, fake_ha):
    await _mid_fade(engine, fake_ha, timedelta(minutes=5))
    await _wall(fake_ha, pressed=EVENING_LED, led=OFF_LED)
    await _judged()
    await _still()
    assert len(_faded(fake_ha)) == 1
    # During the fade the look's LED is off, so a later change (here from a dashboard) makes no keypad change; the
    # integration lets go of that light and the fade does not press the scene at its end. Nothing waits to undo that.
    assert engine.put_back.wait is None and engine.put_back.wait_task is None
    fake_ha.calls.clear()
    engine.look_watch.expected_leds[SUNNY_LED] = ("on", time.time() - 1)  # the fade's end, plus its minute, has come
    await asyncio.sleep(STILL)
    await _settle()
    assert fake_ha.calls == [] and _said(engine) == [f"{TEXT}: put back"]


async def test_a_look_fading_only_its_lamps_presses_its_scenes(engine, fake_ha):
    await _mid_fade(engine, fake_ha, timedelta(minutes=5))
    engine.exec.forget_lutron_fades()  # no Lutron fade job runs for the keypad scene; the transition is the lamps'
    assert engine.look_on.transition is not None
    await _wall(fake_ha, pressed=EVENING_LED, led=OFF_LED)
    await _judged()
    await _still()
    assert _faded(fake_ha) == [] and len(_restores(fake_ha)) == 1


# ----------------------------------------------------------------------------- a light let go of during the fade
async def test_a_light_changed_at_the_wall_during_the_fade_is_put_back(engine, fake_ha):
    await _mid_fade(engine, fake_ha, timedelta(minutes=5))
    await _step(engine, fake_ha, PORCH, 140)
    await _switch(fake_ha, HALL, "off")  # dimmed at the wall: no LED changes (the look's is not lit yet)
    await _released(engine, fake_ha, HALL)
    await _step(engine, fake_ha, PORCH, 145)
    await _judged()
    assert not engine.hold.active and engine.put_back.wait is not None
    await _still()
    assert _faded(fake_ha) == [{"scene": SUNNY, "duration": 900}] and _restores(fake_ha) == []
    assert _said(engine) == [f"{TEXT}: put back"]
    assert len(engine.put_back.restores) == 1 and engine.put_back.chapter_restores == 1  # counted in the limits


async def test_a_light_changed_from_home_assistant_during_the_fade_holds(engine, fake_ha):
    await _mid_fade(engine, fake_ha, timedelta(minutes=5))
    fake_ha.set("person.sam", "home", user_id="u-sam", friendly_name="Sam")
    await _hear(fake_ha, call("light", "turn_off", "dash1", user="u-sam", entity_id=HALL))
    await _switch(fake_ha, HALL, "off", ctx("dash1", user="u-sam"))
    await _released(engine, fake_ha, HALL)
    await _judged()
    text = "Hall Pots switched off by Sam from Home Assistant"
    assert engine.hold.active and engine.hold.reason == text
    assert _said(engine) == [f"{text}: left as set, holding until 11:45"]
    await _still()
    assert _faded(fake_ha) == [] and _restores(fake_ha) == []


async def test_a_light_let_go_of_on_a_chapter_that_holds_changes_nothing(engine, fake_ha):
    await _mid_fade(engine, fake_ha, timedelta(minutes=5), mode="hold")
    await _switch(fake_ha, HALL, "off")
    await _released(engine, fake_ha, HALL)
    await _judged()
    await _still()
    # As before: the integration leaves that light alone, and the fade goes on; nothing is judged, held or sent.
    assert not engine.hold.active and engine.keypad_changes.pending is None and _said(engine) == []
    assert fake_ha.calls == [] and engine.exec.lutron_fades
    assert HALL in next(iter(engine.exec.lutron_fades.values())).overridden


@pytest.mark.parametrize("reason", ["override", "stopped"])
async def test_a_light_let_go_of_is_no_longer_under_the_fade(engine, fake_ha, reason):
    await _mid_fade(engine, fake_ha, timedelta(minutes=5), mode="hold")
    data = {"job_id": _job(engine), "entity_id": PORCH, "reason": reason, "scene": SUNNY}
    await fake_ha.emit_event("lutron_scene_fade_released", data)
    await asyncio.sleep(0.01)
    t0 = engine.hands.clock()
    # A call with no user and no parent on it (an automation on a timer, say) is through Home Assistant again...
    await _hear(fake_ha, call("light", "turn_on", "auto9", entity_id=PORCH))
    await fake_ha.fire(PORCH, "on", context=ctx("auto9"), friendly_name=NAMES[PORCH], brightness=90)
    # ...while one on a light the fade still steps is the fade's.
    await _step(engine, fake_ha, HALL, 120)

    def since(lights):
        return engine.hands.through_ha_since(
            lights, t0, lutron=engine.registries.lutron, expand=engine.registries.expand, user_name=engine.registries.user_name
        )

    assert since([PORCH]) is not None and since([HALL]) is None


async def test_a_change_found_before_the_lock_is_not_lost_under_it(engine, fake_ha):
    await _ready(engine, fake_ha)
    await _wall(fake_ha)
    await _judged()
    seen = HandChange(lights=[(PORCH, "off")], scene=None, source="user", by="Sam", known=True)
    found = [seen]  # found once, outside the lock; gone (aged out) by the time the lock is held

    def once(*_a, **_k):
        return found.pop() if found else None

    engine.hands.through_ha_since = once  # type: ignore[method-assign]
    await _still()
    await _settle()
    text = "Porch Pendant switched off by Sam from Home Assistant"
    assert engine.hold.active and engine.hold.reason == text and _restores(fake_ha) == []


async def test_the_chapter_count_starts_again_whenever_the_chapter_changes(engine, fake_ha):
    await _ready(engine, fake_ha)
    await engine.tick()
    engine.put_back.chapter_restores = 7
    await engine.tick()
    assert engine.put_back.chapter_restores == 7  # the same chapter runs on
    _freeze(engine, NINE.replace(hour=11, minute=50))  # Daytime Meal
    await engine.tick()
    assert engine.put_back.chapter_restores == 0
    engine.put_back.chapter_restores = 4
    _freeze(engine, NINE)  # and Daytime again, the same day
    await engine.tick()
    assert engine.put_back.chapter_restores == 0


async def test_a_restore_near_the_fades_end_presses_the_scene(engine, fake_ha):
    await _mid_fade(engine, fake_ha, timedelta(minutes=19, seconds=30))  # thirty seconds left
    await _wall(fake_ha, pressed=EVENING_LED, led=OFF_LED)
    await _judged()
    await _still()
    assert [c[:2] for c in fake_ha.calls] == [("lutron_scene_fade", "stop"), ("scene", "turn_on")]
    assert len(_restores(fake_ha)) == 1
    assert engine.look_on.transition is None


# ----------------------------------------------------------------------------- the wait
async def test_the_wait_restarts_while_lights_keep_changing(engine, fake_ha):
    await _ready(engine, fake_ha)
    await _wall(fake_ha)
    await _judged()
    for state in ("on", "off") * 5:  # a hand still on the dimmer, for twice the still time
        await asyncio.sleep(0.06)
        await _switch(fake_ha, HALL, state)
        assert _restores(fake_ha) == []
    await asyncio.sleep(0.06)
    assert _restores(fake_ha) == []
    await _still()
    assert len(_restores(fake_ha)) == 1
    assert _said(engine) == [f"{TEXT}: put back"]


async def test_further_wall_changes_fold_into_the_wait(engine, fake_ha, monkeypatch):
    monkeypatch.setattr(put_back, "STILL_S", LONG_STILL)  # "nothing yet" below holds with half a second to spare
    await _ready(engine, fake_ha)
    await _wall(fake_ha)
    await _judged()
    await _switch(fake_ha, PORCH, "off")  # and Evening pressed at a keypad, during the wait
    await fake_ha.fire(EVENING_LED, "on")
    await _judged()
    assert _restores(fake_ha) == []
    await _long_still()
    assert len(_restores(fake_ha)) == 1
    text = "Hall Pots and Porch Pendant switched off at a wall control"
    assert _said(engine) == [f"{text}: put back"]  # one wait, one message
    assert engine.telling.hand_change["text"] == text
    # The scene pressed during the wait is the fold's alone (naming the look's lights changed meanwhile cannot add it).
    line = next(e for e in engine.store.recent_log() if e["kind"] == "override")
    assert line["detail"]["scene"] == "scene.evening"


async def test_a_look_light_changed_alone_during_the_wait_is_named(engine, fake_ha):
    """A second look light switched off at a wall control during the wait makes no keypad change (the look's scene
    button is already dark), so nothing judges it; the restore puts it back with the rest, and the line names it."""
    await _ready(engine, fake_ha)
    await _wall(fake_ha)
    await _judged()
    await _switch(fake_ha, PORCH, "off")  # no keypad change
    await _still()
    await _until_restored(fake_ha, 1)
    assert len(_restores(fake_ha)) == 1
    text = "Hall Pots and Porch Pendant switched off at a wall control"
    assert _said(engine) == [f"{text}: put back"]
    assert engine.telling.hand_change["text"] == text


async def test_a_change_to_another_look_is_not_folded(engine, fake_ha):
    _no_slow_fades(engine)
    await _ready(engine, fake_ha, reevaluate=True)
    s = engine.settings()
    s.sky.smooth_minutes = 0
    s.sky.min_stay_minutes = 0
    engine.save_settings(s)
    fake_ha.lutron_scenes[CLOUDY] = [HALL, PORCH]
    await _wall(fake_ha)
    await _judged()
    fake_ha.set("sensor.lux", "100")  # the sky clouds over during the wait: Daytime's Cloudy look goes out
    _freeze(engine, NINE + timedelta(seconds=5))
    await engine.tick()
    await _settle()
    await fake_ha.fire(CLOUDY_LED, "on")
    for k in list(engine.look_watch.expected_leds):
        engine.look_watch.expected_leds[k] = (engine.look_watch.expected_leds[k][0], time.time() - 1)
    await _wall(fake_ha, PORCH, led=CLOUDY_LED)  # and Porch Pendant is switched off on the new look
    await _judged()
    assert _said(engine) == [f"{TEXT}: not put back, the look changed"]
    await _still()
    assert _restores(fake_ha) == [] and len(_restores(fake_ha, CLOUDY)) == 2  # the tick's look, then the restore
    # (The judging names Hall Pots too: its change was seconds ago. In these tests the seconds are short.)
    said = _said(engine)
    assert len(said) == 2 and "Porch Pendant" in said[1] and said[1].endswith("at a wall control: put back")


async def test_the_wait_has_a_limit(engine, fake_ha, monkeypatch):
    monkeypatch.setattr(put_back, "STILL_MAX_S", 0.4)
    await _ready(engine, fake_ha)
    started = time.monotonic()
    await _wall(fake_ha)
    sent_at = None
    state = "on"
    while time.monotonic() - started < 1.0:  # the dimmer never stops moving
        await asyncio.sleep(0.04)
        await _switch(fake_ha, HALL, state)
        state = "off" if state == "on" else "on"
        if sent_at is None and _restores(fake_ha):
            sent_at = time.monotonic() - started
    assert sent_at is not None and 0.35 <= sent_at < 0.8
    assert len(_restores(fake_ha)) == 1


async def test_the_wait_lets_a_newer_change_be_judged_first(engine, fake_ha, monkeypatch):
    await _ready(engine, fake_ha)
    await _wall(fake_ha)
    await _judged()
    monkeypatch.setattr(hands, "SETTLE_S", STILL * 2)  # the next change is still being judged when the wait is over
    await _hear(fake_ha, call("scene", "turn_on", "tab1", entity_id="scene.evening"))  # a wall tablet
    await fake_ha.fire(EVENING_LED, "on")
    await _still()
    assert _restores(fake_ha) == []  # it waits for that judging
    await asyncio.sleep(STILL)
    await _settle()
    assert _restores(fake_ha) == [] and engine.hold.active
    assert _said(engine)[-1] == f"{TEXT}: not put back, a hold began"


# ----------------------------------------------------------------------------- through Home Assistant: held
async def test_a_change_through_home_assistant_holds(engine, fake_ha):
    await _ready(engine, fake_ha)
    fake_ha.set("person.sam", "home", user_id="u-sam", friendly_name="Sam")
    await _hear(fake_ha, call("light", "turn_off", "dash1", user="u-sam", entity_id=HALL))
    await _switch(fake_ha, HALL, "off", ctx("dash1", user="u-sam"))
    await fake_ha.fire(SUNNY_LED, "off")
    assert not engine.hold.active  # decided once judged
    await _judged()
    text = "Hall Pots switched off by Sam from Home Assistant"
    assert engine.hold.active and engine.hold.reason == text and not engine.hold.timed
    assert _until(engine) == "11:45"  # until the next chapter
    assert _said(engine) == [f"{text}: left as set, holding until 11:45"]
    assert engine.telling.hand_change["outcome"] == "hold"
    assert [e["reason"] for e in engine.day_journal.record.events if e["type"] == "hold"] == [text]
    await _still()
    assert _restores(fake_ha) == []


async def test_tablet_scene_press_is_not_put_back(engine, fake_ha):
    await _ready(engine, fake_ha)
    await _hear(fake_ha, call("scene", "turn_on", "tab1", entity_id="scene.evening"))  # a wall tablet's card
    await _switch(fake_ha, HALL, "off")  # the lights change on the Lutron side, with no call's context on them
    await fake_ha.fire(EVENING_LED, "on")
    await fake_ha.fire(SUNNY_LED, "off")
    await _judged()
    text = "Hall Pots switched off from Home Assistant"
    assert engine.hold.active and engine.hold.reason == text
    assert _said(engine) == [f"{text}: left as set, holding until {_until(engine)}"]
    await _still()
    assert _restores(fake_ha) == []


@pytest.mark.parametrize("why", ["lights not known", "just connected"])
async def test_no_restore_when_cadence_cannot_tell(engine, fake_ha, monkeypatch, why):
    await _ready(engine, fake_ha, lights=() if why == "lights not known" else (HALL, PORCH))
    if why == "just connected":
        monkeypatch.setattr(hands, "BLIND_S", 10)
        engine.hands.connected()
    await _wall(fake_ha)
    await _judged()
    look = "The lights of Daytime — Sunny were changed by hand"
    assert engine.hold.active and engine.hold.reason == look
    assert _said(engine) == [f"{look}: left as set, holding until {_until(engine)}"]
    await _still()
    assert _restores(fake_ha) == []


@pytest.mark.parametrize("how", ["dashboard", "tablet"])
async def test_a_change_through_home_assistant_during_the_wait_holds(engine, fake_ha, how):
    await _ready(engine, fake_ha)
    await _wall(fake_ha)  # the look's LED goes off: what comes next makes no keypad change, and is never judged
    await _judged()
    if how == "dashboard":
        fake_ha.set("person.sam", "home", user_id="u-sam", friendly_name="Sam")
        await _hear(fake_ha, call("light", "turn_off", "dash1", user="u-sam", entity_id=PORCH))
        await _switch(fake_ha, PORCH, "off", ctx("dash1", user="u-sam"))
        text = "Porch Pendant switched off by Sam from Home Assistant"
    else:  # a tablet's card presses a keypad scene Cadence has no LED for: only the lights change
        await _hear(fake_ha, call("scene", "turn_on", "tab1", entity_id="scene.porch_dim"))
        await _switch(fake_ha, PORCH, "off")
        text = "Porch Pendant switched off from Home Assistant"
    await _still()
    assert _restores(fake_ha) == []
    assert engine.hold.active and engine.hold.reason == text
    assert _said(engine) == [f"{text}: left as set, holding until {_until(engine)}", f"{TEXT}: not put back, a hold began"]
    assert engine.telling.hand_change["text"] == text and engine.telling.hand_change["outcome"] == "hold"


async def test_a_hold_for_a_change_during_the_wait_waits_for_the_lock(engine, fake_ha):
    await _ready(engine, fake_ha)
    await _wall(fake_ha)
    await _judged()
    fake_ha.set("person.sam", "home", user_id="u-sam", friendly_name="Sam")
    async with engine._lock:  # a tick part-way through applying a look
        await _hear(fake_ha, call("light", "turn_off", "dash1", user="u-sam", entity_id=PORCH))
        await _switch(fake_ha, PORCH, "off", ctx("dash1", user="u-sam"))
        await _still()
        assert not engine.hold.active and _said(engine) == []
    await _settle()
    assert engine.hold.active and engine.hold.reason == "Porch Pendant switched off by Sam from Home Assistant"
    assert _restores(fake_ha) == []


# ----------------------------------------------------------------------------- off buttons
@pytest.mark.parametrize("seen", [True, False])
async def test_the_templates_off_scene_stands(engine, fake_ha, seen):
    _off_scenes(engine, fake_ha)
    _occupied_only(engine, fake_ha)
    await _ready(engine, fake_ha)
    await engine.tick()  # the building is lit
    assert engine.only_occupied.record.state == "in_use" and engine.only_occupied.record.lit
    if not seen:
        await fake_ha.fire(SENSOR, "off")  # nobody on the sensors any more
    await _wall(fake_ha, HALL, PORCH, pressed=OFF_LED)  # All Off pressed at a keypad: how people leave
    await engine.tick()  # as the LED change wakes it
    await _judged()
    text = "Hall Pots and Porch Pendant switched off at a wall control"
    if seen:
        # As on a chapter that holds: someone is there, and the lights stay as they set them.
        assert engine.only_occupied.record.state == "in_use"
        assert engine.hold.active and engine.hold.reason == text
        assert _said(engine) == [f"{text}: holding until {_until(engine)}"]
    else:
        # As today: everything was switched off by hand with nobody seen, so the building is empty and nothing holds.
        assert engine.only_occupied.record.state == "empty" and not engine.hold.active
        assert _said(engine) == [f"{text}: left as set"]
    await _still()
    await engine.tick()
    assert _restores(fake_ha) == []
    if not seen:
        await fake_ha.fire(SENSOR, "on")  # the next person through the door gets the look, as today
        await engine.tick()
        assert len(_restores(fake_ha)) == 1


@pytest.mark.parametrize("occupied_only", [True, False])
async def test_another_off_button_is_put_back(engine, fake_ha, occupied_only):
    _off_scenes(engine, fake_ha)
    if occupied_only:
        _occupied_only(engine, fake_ha)  # its off scene is All Off: Hall Off is another off button
    await _ready(engine, fake_ha)
    if occupied_only:
        await _wall(fake_ha, HALL, pressed=HALL_OFF_LED)
    else:
        await _wall(fake_ha, HALL, PORCH, pressed=OFF_LED)  # a day that does not run only when occupied has no off scene
    await engine.tick()
    await _judged()
    assert not engine.hold.active
    await _still()
    assert len(_restores(fake_ha)) == 1
    assert _said(engine)[-1].endswith("at a wall control: put back")


# ----------------------------------------------------------------------------- the restore itself
async def test_restore_is_not_a_hand_change(engine, fake_ha):
    await _ready(engine, fake_ha)
    engine.look_watch.active_leds.clear()  # as after a restart: the active LEDs are rebuilt at the next apply
    await _wall(fake_ha, pressed=EVENING_LED)
    await _until_restored(fake_ha, 1)
    assert len(_restores(fake_ha)) == 1
    await fake_ha.fire(EVENING_LED, "off")  # the restore's press: the other scene's LED goes out, the look's lights
    await _landed(fake_ha)
    assert engine.keypad_changes.task is None  # the look's LED coming on was expected: not another scene pressed
    assert SUNNY_LED in engine.look_watch.active_leds
    await _judged()
    await _still()
    assert not engine.hold.active and len(_restores(fake_ha)) == 1
    assert _said(engine) == [f"{TEXT}: put back"]


async def test_nothing_new_is_sent_while_the_change_is_judged(engine, fake_ha):
    await _ready(engine, fake_ha, reevaluate=True)
    s = engine.settings()
    s.sky.smooth_minutes = 0
    s.sky.min_stay_minutes = 0
    engine.save_settings(s)
    await _wall(fake_ha)
    fake_ha.set("sensor.lux", "100")  # the sky clouds over inside the two seconds
    _freeze(engine, NINE + timedelta(seconds=1))
    await engine.tick()
    assert not [c for c in fake_ha.calls if CLOUDY in str(c)]  # as on a chapter that holds
    assert engine.lamps.running is False


async def test_a_restore_waits_for_a_look_being_applied(engine, fake_ha):
    await _ready(engine, fake_ha)
    await _wall(fake_ha)
    await _judged()
    real = engine.exec.apply_scene

    async def slow(sc, **kw):
        await asyncio.sleep(STILL * 2)  # a slow Home Assistant while the next chapter's look goes out
        return await real(sc, **kw)

    engine.exec.apply_scene = slow  # type: ignore[method-assign]
    _freeze(engine, NINE.replace(hour=11, minute=50))  # Daytime Meal

    async def locked_tick() -> None:
        async with engine._lock:  # as the engine's loop runs it
            await engine.tick()

    await locked_tick()  # the wait comes due while the new chapter's look is being applied
    await _settle()
    await asyncio.sleep(0.05)
    assert _restores(fake_ha) == []
    assert engine.look_on.record["chapter_id"] == "meal_lunch"
    assert _said(engine) == [f"{TEXT}: not put back, the chapter changed"]


async def test_a_restore_that_home_assistant_refuses_is_not_counted(engine, fake_ha):
    await _ready(engine, fake_ha)
    fake_ha.failing[("scene", "turn_on")] = "refused"
    await _wall(fake_ha)
    await _judged()
    await _still()
    assert _said(engine) == [f"{TEXT}: could not be put back"]
    assert len(engine.put_back.restores) == 0 and engine.put_back.chapter_restores == 0 and not engine.hold.active
    assert engine.telling.hand_change is None
    del fake_ha.failing[("scene", "turn_on")]
    await _wall(fake_ha, PORCH, pressed=EVENING_LED)  # the next change is judged as usual
    await _judged()
    await _still()
    assert len(_restores(fake_ha)) == 1


# ----------------------------------------------------------------------------- the limits
async def test_gives_up_after_three(engine, fake_ha):
    _grace(engine, 0.15)
    await _ready(engine, fake_ha)
    for n in range(1, 4):
        await _wall(fake_ha)
        await _until_restored(fake_ha, n)
        assert len(_restores(fake_ha)) == n
        await _landed(fake_ha)
        await asyncio.sleep(0.2)  # past the restore's grace: it landed
        assert len(_restores(fake_ha)) == n
    await _wall(fake_ha)  # a fourth time, within ten minutes
    await _judged()
    assert engine.hold.active and engine.hold.reason == GAVE_UP
    assert _said(engine) == [f"{TEXT}: put back"] * 3 + [f"{GAVE_UP}: holding until {_until(engine)}"]
    assert engine.telling.hand_change["outcome"] == "gave_up"
    await _still()
    assert len(_restores(fake_ha)) == 3


async def test_the_limit_counts_ten_minutes(engine, fake_ha):
    await _ready(engine, fake_ha)
    engine.put_back.restores.extend([engine.hands.clock() - 700] * 3)  # three restores, longer than ten minutes ago
    await _wall(fake_ha)
    await _judged()
    await _still()
    assert not engine.hold.active and len(_restores(fake_ha)) == 1


async def test_gives_up_after_ten_in_a_chapter(engine, fake_ha, monkeypatch):
    # Ten minutes stand for 0.3 s here, and the restores come about 0.25 s apart: never three within "ten minutes",
    # as when someone dims a light again every five minutes.
    monkeypatch.setattr(put_back, "STILL_S", 0.1)
    monkeypatch.setattr(put_back, "RESTORES_WITHIN_S", 0.3)
    _no_slow_fades(engine)
    _chapter(engine, "daytime_pm", on_hand_change="put_back")
    await _ready(engine, fake_ha)
    for n in range(1, 11):
        await _wall(fake_ha)
        await _until_restored(fake_ha, n)
        assert len(_restores(fake_ha)) == n and not engine.hold.active
        await asyncio.sleep(0.1)
        await _landed(fake_ha)
    await _wall(fake_ha)  # the eleventh
    await _judged()
    assert engine.hold.active and engine.hold.reason == GAVE_UP
    assert _said(engine)[-1] == f"{GAVE_UP}: holding until {_until(engine)}"
    await asyncio.sleep(0.2)
    assert len(_restores(fake_ha)) == 10
    # The next chapter starts the count again (and ends the hold).
    _freeze(engine, NINE.replace(hour=13, minute=20))  # Daytime again, its afternoon chapter
    await engine.tick()
    await _settle()
    assert not engine.hold.active and engine.look_on.record["chapter_id"] == "daytime_pm"
    await _landed(fake_ha)
    for k in list(engine.look_watch.expected_leds):
        engine.look_watch.expected_leds[k] = (engine.look_watch.expected_leds[k][0], time.time() - 1)
    await _wall(fake_ha)
    await _until_restored(fake_ha, 12)  # the afternoon chapter's own look, then its restore
    assert len(_restores(fake_ha)) == 12 and not engine.hold.active
    assert _said(engine)[-1] == f"{TEXT}: put back"


async def test_a_look_that_will_not_land_gives_up(engine, fake_ha):
    _grace(engine, 0.1)
    await _ready(engine, fake_ha)
    await _wall(fake_ha)  # and the keypad never lights the look's LED again
    for _ in range(30):
        await asyncio.sleep(0.1)
        if engine.hold.active:
            break
    assert len(_restores(fake_ha)) == 3
    assert engine.hold.active and engine.hold.reason == GAVE_UP
    assert _said(engine) == [f"{TEXT}: put back"] * 3 + [f"{GAVE_UP}: holding until {_until(engine)}"]


# ----------------------------------------------------------------------------- when no restore is sent
@pytest.mark.parametrize("what", ["chapter", "look"])
async def test_no_restore_once_the_chapter_has_changed(engine, fake_ha, what):
    await _ready(engine, fake_ha, reevaluate=True)
    s = engine.settings()
    s.sky.smooth_minutes = 0
    s.sky.min_stay_minutes = 0
    engine.save_settings(s)
    await _wall(fake_ha)
    await _judged()
    if what == "chapter":
        _freeze(engine, NINE.replace(hour=11, minute=50))  # Daytime Meal
    else:
        fake_ha.set("sensor.lux", "100")  # Daytime's Cloudy look
        _freeze(engine, NINE + timedelta(seconds=5))
    await engine.tick()
    assert engine.look_on.record["chapter_id" if what == "chapter" else "variant_key"] == ("meal_lunch" if what == "chapter" else "cloudy")
    await _still()
    assert _restores(fake_ha) == []
    assert _said(engine) == [f"{TEXT}: not put back, the {what} changed"]


@pytest.mark.parametrize(("state", "words"), [("empty", "the building is empty"), ("fading_off", "the lights are fading off")])
async def test_no_restore_in_an_empty_building(engine, fake_ha, state, words):
    _off_scenes(engine, fake_ha)
    _occupied_only(engine, fake_ha)
    await _ready(engine, fake_ha)
    await _wall(fake_ha)
    await _judged()
    engine.only_occupied.record = PresenceRuntime(state=state, since=NINE.isoformat(), last_activity=NINE.isoformat())
    await _still()
    assert _restores(fake_ha) == []
    assert _said(engine) == [f"{TEXT}: not put back, {words}"]


@pytest.mark.parametrize("what", ["off", "away"])
async def test_no_restore_when_cadence_no_longer_runs_the_look(engine, fake_ha, what):
    await _ready(engine, fake_ha)
    await _wall(fake_ha)
    await _judged()
    if what == "off":
        await engine.switch.off()
        await engine.tick()
    else:
        engine.away_mode.record = AwayRuntime(state="returning", since=NINE.isoformat(), last_activity=NINE.isoformat())
    fake_ha.calls.clear()
    await _still()
    assert _restores(fake_ha) == []
    words = "Cadence is off" if what == "off" else "the away lights are coming back"
    assert _said(engine) == [f"{TEXT}: not put back, {words}"]


@pytest.mark.parametrize("back", [False, True])
async def test_no_restore_when_home_assistant_disconnects(engine, fake_ha, back):
    await _ready(engine, fake_ha)
    await _wall(fake_ha)
    await _judged()
    fake_ha.connected.clear()  # Home Assistant goes away during the wait
    engine._on_connection(False)
    if back:  # and comes back before the wait is over: what it did meanwhile is not known
        fake_ha.connected.set()
        engine._on_connection(True)
    await _still()
    assert _restores(fake_ha) == []
    words = "Home Assistant reconnected" if back else "Home Assistant is not connected"
    assert _said(engine) == [f"{TEXT}: not put back, {words}"]


@pytest.mark.parametrize("how", ["tablet", "begun and ended"])
async def test_no_restore_when_a_hold_began_meanwhile(engine, fake_ha, how):
    await _ready(engine, fake_ha)
    await _wall(fake_ha)
    await _judged()
    if how == "tablet":  # someone sets the room from a wall tablet during the wait: that holds
        await _hear(fake_ha, call("scene", "turn_on", "tab1", entity_id="scene.evening"))
        await fake_ha.fire(EVENING_LED, "on")
        await _judged()
        assert engine.hold.active
    else:  # a hold that began and was ended again (Resume) during the wait
        engine.hold.begin("Someone was here")
        engine.hold.release("released from Home Assistant", "resume")
    await _still()
    assert _restores(fake_ha) == []
    assert _said(engine)[-1] == f"{TEXT}: not put back, a hold began"


async def test_dry_run_logs_the_restore(engine, fake_ha):
    _grace(engine, 0.1)
    await _ready(engine, fake_ha)
    s = engine.settings()
    s.dry_run = True
    engine.save_settings(s)
    await _wall(fake_ha)
    await _judged()
    await _still()
    assert fake_ha.calls == []

    def would() -> list[str]:
        lines = [e["message"] for e in engine.store.recent_log()]
        return [m for m in lines if m.startswith("DRY RUN — would call scene.turn_on") and SUNNY in m]

    assert len(would()) == 1
    assert _said(engine) == [f"{TEXT}: would be put back (dry run)"]
    await _still()  # past the grace: a dry run lights no LED, and that is not a restore that did not land
    assert len(would()) == 1 and not engine.hold.active


async def test_a_dry_run_counts_no_restore(engine, fake_ha):
    """Nothing was put back, so nothing counts toward either limit: a fourth change within ten minutes is still one
    that would be put back, not one that holds the building."""
    _grace(engine, 0.1)
    await _ready(engine, fake_ha)
    s = engine.settings()
    s.dry_run = True
    engine.save_settings(s)
    for _ in range(4):
        await _wall(fake_ha)
        await _judged()
        await _still()
        await _landed(fake_ha)  # (pressed again at the keypad: a dry run relights nothing)
        await asyncio.sleep(0.15)  # past the grace
    assert _said(engine) == [f"{TEXT}: would be put back (dry run)"] * 4
    assert not engine.hold.active and not engine.put_back.restores and engine.put_back.chapter_restores == 0
    assert engine.telling.hand_change is None  # nothing was done: the Now page has nothing new to say


async def test_restart_drops_a_pending_restore(engine, fake_ha, store, tmp_path):
    await _ready(engine, fake_ha)
    await _wall(fake_ha)
    await _judged()
    await engine.stop()  # inside the wait: the add-on stops
    assert _said(engine) == [f"{TEXT}: not put back, Cadence stopped"]
    again = make_engine(store, fake_ha, tmp_path)
    _freeze(again, NINE + timedelta(seconds=5))
    await again.tick()
    await _still()
    await asyncio.sleep(STILL)
    assert _restores(fake_ha) == []
    assert again.put_back.wait_task is None and again.put_back.wait is None
    assert "put_back" not in str(store.get("runtime", "state").get("hand"))


async def test_two_storylines_do_not_share_a_wait(engine, store, fake_ha, tmp_path):
    ext = _storyline(store, fake_ha, tmp_path)
    t = ext.store.get(KIND_TEMPLATE, "x_day")
    t["chapters"][0]["on_hand_change"] = "put_back"
    ext.store.put(KIND_TEMPLATE, "x_day", t)
    yard, yard_led = "light.yard", "switch.led_x_night"
    fake_ha.set(yard, "on", brightness=200, friendly_name="Yard")
    await _ready(engine, fake_ha)
    fake_ha.lutron_scenes["scene.x_night"] = [yard]  # (`_look_up` set the building's scenes afresh)
    _freeze(ext, NINE)
    await ext.tick()
    await _settle()
    await fake_ha.fire(yard_led, "on")
    for k in list(ext.look_watch.expected_leds):
        ext.look_watch.expected_leds[k] = (ext.look_watch.expected_leds[k][0], time.time() - 1)
    fake_ha.calls.clear()
    await _wall(fake_ha)  # the building's lights at a wall
    await asyncio.sleep(0.05)
    await fake_ha.fire(yard, "off", friendly_name="Yard")  # and, a moment later, the yard's
    await fake_ha.fire(yard_led, "off")
    await _judged()
    assert engine.put_back.wait_task is not None and ext.put_back.wait_task is not None
    assert engine.put_back.wait_task is not ext.put_back.wait_task
    await _still()
    await asyncio.sleep(0.1)
    turned = [c[2]["entity_id"] for c in fake_ha.calls if c[:2] == ("scene", "turn_on")]
    assert sorted(turned) == ["scene.day_sunny", "scene.x_night"]  # each storyline put back its own look, once
    assert engine.telling.hand_change["outcome"] == "put_back" and engine.telling.hand_change["text"] == TEXT
    assert ext.telling.hand_change["outcome"] == "put_back" and ext.telling.hand_change["text"] == "Yard switched off at a wall control"
    for task in list(ext.put_back.tasks):
        task.cancel()


async def test_another_storylines_sends_and_fade_steps_are_not_a_cause(engine, store, fake_ha, tmp_path):
    ext = _storyline(store, fake_ha, tmp_path)
    await _ready(engine, fake_ha)
    # The other storyline's keypad scene sets the building's lights too, and it fades to it.
    fake_ha.lutron_scenes["scene.x_night"] = [HALL, PORCH]
    assert await ext.exec.fade_lutron_scene("scene.x_night", 600)
    job = int(next(iter(ext.exec.lutron_fades)))
    await fake_ha.fade_step(job, PORCH, "on", brightness=120, friendly_name=NAMES[PORCH])
    sent = ("scene", "turn_on", {"entity_id": "scene.x_night"}, None)
    await ext.exec.call(*sent[:3])  # and it sends that scene
    cid = _context_of(fake_ha, sent)
    await _hear(fake_ha, call("scene", "turn_on", cid, entity_id="scene.x_night"))
    await _switch(fake_ha, HALL, "off")  # Hall Pots switched off at a wall control, a moment later
    await fake_ha.fire(SUNNY_LED, "off")
    await _judged()
    assert not engine.hold.active and engine.put_back.wait is not None  # a wall control's change: it waits to be put back
    assert engine.put_back.wait["change"].lights == [(HALL, "off")]
    await _still()
    assert len(_restores(fake_ha)) == 1


def test_the_constants():
    assert (put_back.RESTORES, put_back.RESTORES_WITHIN_S, put_back.RESTORES_PER_CHAPTER) == (3, 600, 10)
