"""Put them back: on a chapter whose choice is "put_back", a change made at a wall control is undone once the look's
lights have been still for a while; a change made through Home Assistant holds; the template's own off scene, on a day
that runs only when occupied, stands."""

from __future__ import annotations

import asyncio
import time
from datetime import timedelta

import pytest

from cadence.engine import engine as engine_module
from cadence.engine import hands
from cadence.engine.engine import KIND_SCENE, KIND_TEMPLATE
from cadence.models import AwayRuntime, CadenceScene, HAAction, PresenceRuntime, SceneLink

from .conftest import make_engine
from .test_engine import _freeze
from .test_hand_changes import EVENING_LED, HALL, NINE, PORCH, SUNNY, SUNNY_LED, _judged, _look_up, _said, _settle, _switch, _until
from .test_hands import _hear, call, ctx
from .test_presence import _block
from .test_storylines import _storyline

STILL = 0.4  # the still time, in these tests
TEXT = "Hall Pots switched off at a wall control"
OFF_LED, HALL_OFF_LED = "switch.led_all_off", "switch.led_hall_off"
SENSOR = "binary_sensor.motion"


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    """Judge after a twentieth of a second, see from the moment the engine connected, and wait a short still time."""
    monkeypatch.setattr(hands, "SETTLE_S", 0.05)
    monkeypatch.setattr(hands, "BLIND_S", 0)
    monkeypatch.setattr(engine_module, "STILL_S", STILL)
    monkeypatch.setattr(engine_module, "STILL_MAX_S", 3.0)


@pytest.fixture(autouse=True)
async def _no_wait_left(engine):
    """A wait or a landing check still pending when a test ends is cancelled, as the engine's stop does."""
    yield
    tasks = [t for t in engine._put_back_tasks if not t.done()]
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


def _grace(engine, seconds: float = 0.2) -> None:
    """A restore's LEDs get a short grace time, so whether it landed is known soon."""
    engine._restore_grace = lambda: seconds  # type: ignore[method-assign]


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
    engine.transition = None
    await _settle()
    fake_ha.calls.clear()


def _restores(fake_ha) -> list[tuple]:
    return [c for c in fake_ha.calls if c[:3] == ("scene", "turn_on", {"entity_id": SUNNY})]


async def _wall(fake_ha, *lights: str, pressed: str | None = None) -> None:
    """Lights switched off at a wall control (or another scene pressed there): the look's LED goes off."""
    for eid in lights or (HALL,):
        await _switch(fake_ha, eid, "off")
    if pressed:
        await fake_ha.fire(pressed, "on")
    await fake_ha.fire(SUNNY_LED, "off")


async def _still() -> None:
    """Longer than the still time."""
    await asyncio.sleep(STILL + 0.15)
    await _settle()


async def _until_restored(fake_ha, n: int) -> None:
    """Until the `n`th restore has been sent (at most two seconds)."""
    for _ in range(100):
        if len(_restores(fake_ha)) >= n:
            return
        await asyncio.sleep(0.02)


async def _landed(fake_ha, *lights: str) -> None:
    """The restore lands: its lights come back, and so does the look's LED."""
    for eid in lights or (HALL,):
        await _switch(fake_ha, eid, "on")
    await fake_ha.fire(SUNNY_LED, "on")


# ----------------------------------------------------------------------------- a wall control: put back
async def test_a_wall_change_is_put_back(engine, fake_ha):
    sc = CadenceScene(**engine.store.get(KIND_SCENE, "day_sunny"))
    sc.extra_actions = [HAAction(domain="input_boolean", service="turn_on", target={"entity_id": "input_boolean.sign"})]
    engine.store.put(KIND_SCENE, "day_sunny", sc.model_dump())
    await _ready(engine, fake_ha, music={"plays": [{"kind": "play", "entity_id": "media_player.hall"}]})
    journal = [dict(e) for e in engine.journal.events]
    await _wall(fake_ha)
    assert not engine.hold.active  # nothing holds at once on a chapter that puts its lights back
    await _judged()
    assert not engine.hold.active and fake_ha.calls == [] and _said(engine) == []  # waiting for the lights to be still
    await _still()
    # The look's keypad scene, the quick way, and nothing else: no extra actions, no music.
    assert fake_ha.calls == [("scene", "turn_on", {"entity_id": SUNNY}, None)]
    assert not engine.hold.active
    assert _said(engine) == [f"{TEXT}: put back"]
    assert engine.hand_change == {"at": NINE.isoformat(timespec="seconds"), "text": TEXT, "outcome": "put_back"}
    assert engine.journal.events == journal  # no entry in the day journal
    assert engine.applied["scenes"] == ["day_sunny"] and engine.expected_leds[SUNNY_LED][0] == "on"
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


async def test_a_restore_stops_the_looks_own_slow_fade_first(engine, fake_ha):
    await _look_up(engine, fake_ha, "put_back")
    assert engine.exec.lutron_fades and engine.transition is not None  # the look's 20-minute fade is under way
    fake_ha.calls.clear()
    await _wall(fake_ha)
    await _judged()
    await _still()
    assert [c[:2] for c in fake_ha.calls] == [("lutron_scene_fade", "stop"), ("scene", "turn_on")]
    assert not engine.exec.lutron_fades and engine.transition is None


async def test_the_wait_restarts_while_lights_keep_changing(engine, fake_ha):
    await _ready(engine, fake_ha)
    await _wall(fake_ha)
    await _judged()
    for state in ("on", "off", "on", "off", "on", "off"):  # a hand still on the dimmer, for twice the still time
        await asyncio.sleep(0.1)
        await _switch(fake_ha, HALL, state)
        assert _restores(fake_ha) == []
    await asyncio.sleep(0.1)
    assert _restores(fake_ha) == []
    await _still()
    assert len(_restores(fake_ha)) == 1
    assert _said(engine) == [f"{TEXT}: put back"]


async def test_further_wall_changes_fold_into_the_wait(engine, fake_ha):
    await _ready(engine, fake_ha)
    await _wall(fake_ha)
    await _judged()
    await _switch(fake_ha, PORCH, "off")  # and Evening pressed at a keypad, during the wait
    await fake_ha.fire(EVENING_LED, "on")
    await _judged()
    assert _restores(fake_ha) == []
    await _still()
    assert len(_restores(fake_ha)) == 1
    text = "Hall Pots and Porch Pendant switched off at a wall control"
    assert _said(engine) == [f"{text}: put back"]  # one wait, one message
    assert engine.hand_change["text"] == text


async def test_the_wait_has_a_limit(engine, fake_ha, monkeypatch):
    monkeypatch.setattr(engine_module, "STILL_MAX_S", 0.6)
    await _ready(engine, fake_ha)
    started = time.monotonic()
    await _wall(fake_ha)
    sent_at = None
    state = "on"
    while time.monotonic() - started < 1.5:  # the dimmer never stops moving
        await asyncio.sleep(0.05)
        await _switch(fake_ha, HALL, state)
        state = "off" if state == "on" else "on"
        if sent_at is None and _restores(fake_ha):
            sent_at = time.monotonic() - started
    assert sent_at is not None and 0.55 <= sent_at < 1.2
    assert len(_restores(fake_ha)) == 1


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
    assert engine.hand_change["outcome"] == "hold"
    assert [e["reason"] for e in engine.journal.events if e["type"] == "hold"] == [text]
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


# ----------------------------------------------------------------------------- off buttons
@pytest.mark.parametrize("seen", [True, False])
async def test_the_templates_off_scene_stands(engine, fake_ha, seen):
    _off_scenes(engine, fake_ha)
    _occupied_only(engine, fake_ha)
    await _ready(engine, fake_ha)
    await engine.tick()  # the building is lit
    assert engine.presence.state == "in_use" and engine.presence.lit
    if not seen:
        await fake_ha.fire(SENSOR, "off")  # nobody on the sensors any more
    await _wall(fake_ha, HALL, PORCH, pressed=OFF_LED)  # All Off pressed at a keypad: how people leave
    await engine.tick()  # as the LED change wakes it
    await _judged()
    text = "Hall Pots and Porch Pendant switched off at a wall control"
    if seen:
        # As on a chapter that holds: someone is there, and the lights stay as they set them.
        assert engine.presence.state == "in_use"
        assert engine.hold.active and engine.hold.reason == text
        assert _said(engine) == [f"{text}: holding until {_until(engine)}"]
    else:
        # As today: everything was switched off by hand with nobody seen, so the building is empty and nothing holds.
        assert engine.presence.state == "empty" and not engine.hold.active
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
    _grace(engine)
    await _ready(engine, fake_ha)
    await _wall(fake_ha, pressed=EVENING_LED)
    await _until_restored(fake_ha, 1)
    assert len(_restores(fake_ha)) == 1
    await fake_ha.fire(EVENING_LED, "off")  # the restore: the other scene's LED goes out, the look's comes back
    await _landed(fake_ha)
    assert engine._hand_task is None and SUNNY_LED in engine.active_leds
    await _judged()
    await asyncio.sleep(0.25)  # past the restore's grace: it landed
    await _settle()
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
    assert not [c for c in fake_ha.calls if "scene.day_cloudy" in str(c)]  # as on a chapter that holds
    assert engine.lamps.running is False


# ----------------------------------------------------------------------------- the limit
async def test_gives_up_after_three(engine, fake_ha):
    _grace(engine)
    await _ready(engine, fake_ha)
    for n in range(1, 4):
        await _wall(fake_ha)
        await _until_restored(fake_ha, n)
        assert len(_restores(fake_ha)) == n
        await _landed(fake_ha)
        await asyncio.sleep(0.25)  # past the restore's grace: it landed
        assert len(_restores(fake_ha)) == n
    await _wall(fake_ha)  # a fourth time, within ten minutes
    await _judged()
    reason = f"{TEXT}: keeps being changed, so Cadence has stopped putting it back"
    assert engine.hold.active and engine.hold.reason == reason
    assert _said(engine) == [f"{TEXT}: put back"] * 3 + [f"{reason}: holding until {_until(engine)}"]
    assert engine.hand_change["outcome"] == "gave_up"
    await _still()
    assert len(_restores(fake_ha)) == 3


async def test_the_limit_counts_ten_minutes(engine, fake_ha):
    _grace(engine)
    await _ready(engine, fake_ha)
    engine._restores.extend([engine.hands.clock() - 700] * 3)  # three restores, longer than ten minutes ago
    await _wall(fake_ha)
    await _judged()
    await _still()
    assert not engine.hold.active and len(_restores(fake_ha)) == 1


async def test_a_look_that_will_not_land_gives_up(engine, fake_ha):
    _grace(engine)
    await _ready(engine, fake_ha)
    await _wall(fake_ha)  # and the keypad never lights the look's LED again
    for _ in range(40):
        await asyncio.sleep(0.1)
        if engine.hold.active:
            break
    reason = f"{TEXT}: keeps being changed, so Cadence has stopped putting it back"
    assert len(_restores(fake_ha)) == 3
    assert engine.hold.active and engine.hold.reason == reason
    assert _said(engine) == [f"{TEXT}: put back"] * 3 + [f"{reason}: holding until {_until(engine)}"]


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
    assert engine.applied["chapter_id" if what == "chapter" else "variant_key"] == ("meal_lunch" if what == "chapter" else "cloudy")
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
    engine.presence = PresenceRuntime(state=state, since=NINE.isoformat(), last_activity=NINE.isoformat())
    await _still()
    assert _restores(fake_ha) == []
    assert _said(engine) == [f"{TEXT}: not put back, {words}"]


@pytest.mark.parametrize("what", ["auto off", "away"])
async def test_no_restore_when_cadence_no_longer_runs_the_look(engine, fake_ha, what):
    await _ready(engine, fake_ha)
    await _wall(fake_ha)
    await _judged()
    if what == "auto off":
        engine.set_auto_override("off")
        await engine.tick()
    else:
        engine.away = AwayRuntime(state="returning", since=NINE.isoformat(), last_activity=NINE.isoformat())
    fake_ha.calls.clear()
    await _still()
    assert _restores(fake_ha) == []
    words = "auto mode is off" if what == "auto off" else "the away lights are coming back"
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
        engine._begin_hold("Someone was here")
        engine.release_hold("released from Home Assistant", "resume")
    await _still()
    assert _restores(fake_ha) == []
    assert _said(engine)[-1] == f"{TEXT}: not put back, a hold began"


async def test_dry_run_logs_the_restore(engine, fake_ha):
    await _ready(engine, fake_ha)
    s = engine.settings()
    s.dry_run = True
    engine.save_settings(s)
    await _wall(fake_ha)
    await _judged()
    await _still()
    assert fake_ha.calls == []
    logged = [e["message"] for e in engine.store.recent_log()]
    assert any(m.startswith("DRY RUN — would call scene.turn_on") and SUNNY in m for m in logged)
    assert _said(engine) == [f"{TEXT}: put back"]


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
    assert again._put_back_task is None and again._put_back is None
    assert "put_back" not in str(store.get("runtime", "state").get("hand"))


async def test_two_storylines_do_not_share_a_wait(engine, store, fake_ha, tmp_path):
    ext = _storyline(store, fake_ha, tmp_path)
    t = ext.store.get(KIND_TEMPLATE, "x_day")
    t["chapters"][0]["on_hand_change"] = "put_back"
    ext.store.put(KIND_TEMPLATE, "x_day", t)
    yard, yard_led = "light.yard", "switch.led_x_night"
    fake_ha.set(yard, "on", brightness=200, friendly_name="Yard")
    fake_ha.lutron_scenes = {SUNNY: [HALL, PORCH], "scene.x_night": [yard]}
    await _ready(engine, fake_ha)
    fake_ha.lutron_scenes["scene.x_night"] = [yard]  # (`_look_up` set the building's scenes afresh)
    _freeze(ext, NINE)
    await ext.tick()
    await _settle()
    await fake_ha.fire(yard_led, "on")
    for k in list(ext.expected_leds):
        ext.expected_leds[k] = (ext.expected_leds[k][0], time.time() - 1)
    fake_ha.calls.clear()
    await _wall(fake_ha)  # the building's lights at a wall
    await asyncio.sleep(0.1)
    await fake_ha.fire(yard, "off", friendly_name="Yard")  # and, a moment later, the yard's
    await fake_ha.fire(yard_led, "off")
    await _judged()
    assert engine._put_back_task is not None and ext._put_back_task is not None
    assert engine._put_back_task is not ext._put_back_task
    await _still()
    await asyncio.sleep(0.15)
    turned = [c[2]["entity_id"] for c in fake_ha.calls if c[:2] == ("scene", "turn_on")]
    assert sorted(turned) == ["scene.day_sunny", "scene.x_night"]  # each storyline put back its own look, once
    assert engine.hand_change["outcome"] == "put_back" and engine.hand_change["text"] == TEXT
    assert ext.hand_change["outcome"] == "put_back" and ext.hand_change["text"] == "Yard switched off at a wall control"
