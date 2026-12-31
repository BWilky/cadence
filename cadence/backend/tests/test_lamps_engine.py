"""Lamps follow the look: the engine's bursts, lamps changed by hand, and a lamp that comes back."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime

import pytest

from cadence.config import Options
from cadence.engine.engine import KIND_LAMP_GROUP, KIND_SCENE, KIND_TEMPLATE, Engine
from cadence.engine.sending import lamp_runner
from cadence.engine.sending.lamps import LampTarget
from cadence.models import CadenceScene, LampColour, LampGroup, LampLevel, LampScene
from cadence.services import lamp_editing
from cadence.store import KIND_RUNTIME

from .conftest import quick_lamp_checks
from .test_engine import TZ, _configure, _freeze
from .test_presence import _setup as presence_setup

NINE = datetime(2026, 9, 22, 9, 0, tzinfo=TZ)  # Daytime (08:30) with lux 500 -> sunny
CT = {"color_mode": "color_temp", "color_temp_kelvin": 2700}  # a tunable white lamp's colour attributes


@pytest.fixture(autouse=True)
def _quick_checks(monkeypatch):
    quick_lamp_checks(monkeypatch)


def _lamps(engine, fake_ha, fade: float = 0):
    """Lamps light.a and light.b in one group; day_sunny's look takes light.a to 40% at 2700 K and light.b off.
    Every chapter fades over `fade` minutes (none by default: the look arrives as a burst)."""
    _configure(engine, fake_ha)
    for eid in ("light.a", "light.b"):
        fake_ha.lamp(eid)
    lamp_editing.save_lamp_group(engine, LampGroup(id="lounge", name="Lounge", entities=["light.a", "light.b"], min_percent=10))
    lamp_editing.save_lamp_scene(engine,
        LampScene(
            id="evening",
            name="Evening lamps",
            tone=LampColour(kelvin=2700),
            levels={"light.a": LampLevel(brightness=40), "light.b": LampLevel(brightness=0)},
        )
    )
    _give(engine, "day_sunny", "evening")
    for doc in engine.store.list(KIND_TEMPLATE):
        for ch in doc["chapters"]:
            ch["fade_minutes"] = fade
        engine.store.put(KIND_TEMPLATE, doc["id"], doc)


def _give(engine, scene_id: str, *lamp_scene_ids: str) -> None:
    sc = CadenceScene(**engine.store.get(KIND_SCENE, scene_id))
    sc.lamp_scene_ids = list(lamp_scene_ids)
    engine.store.put(KIND_SCENE, scene_id, sc.model_dump())


def _sent_to(fake_ha, *ids: str) -> list[tuple]:
    """The light calls that named exactly these lamps."""
    return [c for c in fake_ha.calls if c[0] == "light" and sorted(c[2]["entity_id"]) == sorted(ids)]


async def _by_hand(engine, fake_ha):
    """The look lands, then someone sets light.a to 200 of 255 at its own switch."""
    _lamps(engine, fake_ha)
    _freeze(engine, NINE)
    await engine.tick()
    await engine.lamps.settle()
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=200, **CT)
    assert engine.lamps.by_hand == {"light.a"}


async def test_the_look_takes_its_lamps(engine, fake_ha):
    _lamps(engine, fake_ha)
    _freeze(engine, NINE)
    await engine.tick()
    await engine.lamps.settle()
    assert fake_ha.attr("light.a", "brightness") == 102 and fake_ha.state("light.b") == "off"
    assert engine.lamps.targets["light.a"] == LampTarget(40, LampColour(kelvin=2700))
    assert engine.lamps.targets["light.b"] == LampTarget(0, LampColour(kelvin=2700))
    assert not engine.lamps.by_hand  # the burst's own changes arrived during the check
    assert engine.lamps.running


async def test_a_look_without_lamps_takes_none(engine, fake_ha):
    _lamps(engine, fake_ha)
    _give(engine, "day_sunny")
    _freeze(engine, NINE)
    await engine.tick()
    await engine.lamps.settle()
    assert engine.lamps.targets == {} and not [c for c in fake_ha.calls if c[0] == "light"]


async def test_a_lamp_that_cannot_be_read_says_nothing(engine, fake_ha):
    _lamps(engine, fake_ha)
    _freeze(engine, NINE)
    await engine.tick()
    await engine.lamps.settle()
    assert engine.lamps.on_state("light.a", None, None) is None
    assert engine.lamps.on_state("light.a", {"state": "on"}, {"state": "unavailable"}) is None
    assert not engine.lamps.by_hand


async def test_a_look_without_lamps_after_one_with_them_lets_them_go(engine, fake_ha):
    s = engine.settings()
    s.sky.smooth_minutes = 0
    s.sky.min_stay_minutes = 0
    engine.save_settings(s)
    await _by_hand(engine, fake_ha)
    fake_ha.set("sensor.lux", "100")  # day_cloudy has no lamp scenes
    _freeze(engine, datetime(2026, 9, 22, 9, 20, tzinfo=TZ))
    await engine.tick()
    await engine.lamps.settle()
    assert engine.last_status.variant["key"] == "cloudy"
    assert engine.lamps.targets == {} and engine.lamps.by_hand == set()
    assert engine.store.get(KIND_RUNTIME, "state")["lamps"] == {"targets": {}, "by_hand": [], "fade": None}


async def test_lamps_are_not_run_while_cadence_is_off(engine, fake_ha):
    _lamps(engine, fake_ha)
    _freeze(engine, NINE)
    await engine.tick()
    await engine.lamps.settle()
    assert engine.lamps.running
    await engine.switch.off()
    await engine.tick()
    assert not engine.lamps.running
    await fake_ha.fire("light.a", "unavailable")
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=255, **CT)
    await engine.lamps.settle()
    assert fake_ha.attr("light.a", "brightness") == 255


async def test_lamps_are_not_run_in_an_empty_building(engine, fake_ha):
    _lamps(engine, fake_ha)
    presence_setup(engine, fake_ha)  # run only when occupied; the off scene lit and the sensor quiet: nobody is there
    await engine.tick()
    await engine.lamps.settle()
    assert engine.only_occupied.record is not None and engine.only_occupied.record.state != "in_use"
    assert not engine.lamps.running


async def test_a_change_during_the_check_is_the_checks_business(engine, fake_ha, slow_checks):
    _lamps(engine, fake_ha)
    _freeze(engine, NINE)
    await engine.tick()
    await asyncio.sleep(0.05)  # the burst has landed; the first check is still to come
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=200, **CT)
    await engine.lamps.settle()
    assert not engine.lamps.by_hand
    assert fake_ha.attr("light.a", "brightness") == 102  # the check sent it back
    assert len(_sent_to(fake_ha, "light.a")) == 2  # the burst, and the check's re-send


async def test_lamp_changed_after_landing_is_left_alone(engine, fake_ha):
    await _by_hand(engine, fake_ha)
    assert engine.store.get(KIND_RUNTIME, "state")["lamps"]["by_hand"] == ["light.a"]
    n = len(fake_ha.calls)
    await engine.tick()
    await engine.lamps.settle()
    assert len(fake_ha.calls) == n  # not pulled back
    assert fake_ha.attr("light.a", "brightness") == 200


async def test_a_lamp_changed_by_hand_is_said_in_the_activity_log(engine, fake_ha):
    await _by_hand(engine, fake_ha)
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=150, **CT)  # someone's already: not said again
    said = [(e["level"], e["message"]) for e in engine.store.recent_log() if "changed by hand" in e["message"]]
    assert said == [("info", "light.a was changed by hand (Cadence sent 40% at 2700 K, it reports 78% at 2700 K): left as it is until the next look")]


async def test_a_lamp_reporting_its_own_level_again_is_not_by_hand(engine, fake_ha):
    _lamps(engine, fake_ha)
    _freeze(engine, NINE)
    await engine.tick()
    await engine.lamps.settle()
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=103, **CT)  # within 2 points: still there
    assert not engine.lamps.by_hand


async def test_next_look_takes_every_lamp_again(engine, fake_ha):
    s = engine.settings()
    s.sky.smooth_minutes = 0
    s.sky.min_stay_minutes = 0
    engine.save_settings(s)
    await _by_hand(engine, fake_ha)
    _give(engine, "day_cloudy", "evening")
    fake_ha.set("sensor.lux", "100")
    _freeze(engine, datetime(2026, 9, 22, 9, 20, tzinfo=TZ))
    await engine.tick()
    assert engine.last_status.variant["key"] == "cloudy"
    await engine.lamps.settle()
    assert engine.lamps.by_hand == set() and fake_ha.attr("light.a", "brightness") == 102
    assert engine.store.get(KIND_RUNTIME, "state")["lamps"]["by_hand"] == []


async def test_lamp_that_comes_back_gets_its_level(engine, fake_ha):
    _lamps(engine, fake_ha)
    _freeze(engine, NINE)
    await engine.tick()
    await engine.lamps.settle()
    await fake_ha.fire("light.a", "unavailable")
    await engine.tick()
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=255, **CT)
    await engine.lamps.settle()
    assert fake_ha.attr("light.a", "brightness") == 102
    assert len(_sent_to(fake_ha, "light.a")) == 2  # the look's burst, then a burst of one
    assert not engine.lamps.by_hand


async def test_lamp_unreachable_at_the_burst_gets_its_level_when_it_comes_back(engine, fake_ha):
    _lamps(engine, fake_ha)
    fake_ha.set("light.a", "unavailable")
    _freeze(engine, NINE)
    await engine.tick()
    await engine.lamps.settle()
    assert engine.lamps.owed == {"light.a"}
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=255, **CT)
    await engine.lamps.settle()
    assert fake_ha.attr("light.a", "brightness") == 102 and not engine.lamps.owed


async def test_lamp_that_comes_back_on_against_an_off_target_stays_on(engine, fake_ha, monkeypatch):
    monkeypatch.setattr(lamp_runner, "RESUME_GRACE_S", 0.0)  # long after start-up (just after, see test_lamps_fade)
    _lamps(engine, fake_ha)
    _freeze(engine, NINE)
    await engine.tick()
    await engine.lamps.settle()
    await fake_ha.fire("light.b", "unavailable")
    n = len(fake_ha.calls)
    await fake_ha.fire("light.b", "on", **fake_ha.lamps["light.b"], brightness=255, **CT)
    await engine.lamps.settle()
    assert fake_ha.state("light.b") == "on" and "light.b" in engine.lamps.by_hand
    assert len(fake_ha.calls) == n


async def test_nothing_is_sent_to_a_returning_lamp_during_a_hold(engine, fake_ha):
    _lamps(engine, fake_ha)
    _freeze(engine, NINE)
    await engine.tick()
    await engine.lamps.settle()
    engine.hold.begin("test")
    await engine.tick()
    assert not engine.lamps.running
    await fake_ha.fire("light.a", "unavailable")
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=255, **CT)
    await engine.lamps.settle()
    assert fake_ha.attr("light.a", "brightness") == 255


async def test_a_hold_stops_the_check(engine, fake_ha, slow_checks):
    _lamps(engine, fake_ha)
    fake_ha.deaf = {"light.a"}
    _freeze(engine, NINE)
    await engine.tick()
    await asyncio.sleep(0.05)  # the burst has gone out; the first check is still to come
    engine.hold.begin("test")
    await engine.lamps.settle()
    assert len(_sent_to(fake_ha, "light.a")) == 1  # the burst, and no re-send
    assert not [e for e in engine.store.recent_log() if "did not reach" in e["message"]]


async def test_a_lamp_changed_by_hand_is_never_sent_to_when_it_comes_back(engine, fake_ha):
    await _by_hand(engine, fake_ha)
    await fake_ha.fire("light.a", "unavailable")
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=255, **CT)
    await engine.lamps.settle()
    assert fake_ha.attr("light.a", "brightness") == 255 and len(_sent_to(fake_ha, "light.a")) == 1  # the look's burst only


async def test_the_check_leaves_a_lamp_changed_by_hand_alone(engine, fake_ha):
    _lamps(engine, fake_ha)
    fake_ha.deaf = {"light.a"}  # never gets there: without the rule it would be re-sent three times and named
    _freeze(engine, NINE)
    await engine.tick()
    engine.lamps.by_hand.add("light.a")
    await engine.lamps.settle()
    assert len(_sent_to(fake_ha, "light.a")) == 1  # the burst, and no re-send
    assert not engine.lamps.owed
    assert not [e for e in engine.store.recent_log() if "did not reach" in e["message"]]


async def test_a_returning_lamp_leaves_the_looks_check_running(engine, fake_ha, slow_checks):
    _lamps(engine, fake_ha)
    fake_ha.lamp("light.c")
    lamp_editing.save_lamp_group(engine, LampGroup(id="lounge", name="Lounge", entities=["light.a", "light.b", "light.c"], min_percent=10))
    scene = engine.lamp_scenes()["evening"]
    scene.levels["light.c"] = LampLevel(brightness=40)
    lamp_editing.save_lamp_scene(engine, scene)
    fake_ha.set("light.c", "unavailable")
    fake_ha.deaf = {"light.a"}  # keeps the look's check busy to the end
    _freeze(engine, NINE)
    await engine.tick()
    await asyncio.sleep(0.3)  # past the first check, before the second
    await fake_ha.fire("light.c", "on", **fake_ha.lamps["light.c"], brightness=255, **CT)
    await engine.lamps.settle()
    assert fake_ha.attr("light.c", "brightness") == 102
    assert len(_sent_to(fake_ha, "light.a")) == 4  # the burst and three re-sends: the look's check, neither cancelled nor started again
    warn = [e for e in engine.store.recent_log() if "did not reach" in e["message"]]
    assert len(warn) == 1 and warn[0]["message"] == "1 lamp did not reach its level: light.a"


async def test_by_hand_survives_a_restart(engine, fake_ha, store, tmp_path):
    await _by_hand(engine, fake_ha)
    second = Engine(fake_ha, store, Options(dry_run=False, data_dir=tmp_path), lambda e: None)  # type: ignore[arg-type]
    second.on_connection(True)
    assert second.lamps.by_hand == {"light.a"}
    assert second.lamps.targets == engine.lamps.targets


async def test_a_bad_stored_lamp_record_starts_empty(engine, fake_ha, store, tmp_path):
    rt = store.get(KIND_RUNTIME, "state") or {}
    store.put(KIND_RUNTIME, "state", {**rt, "lamps": {"targets": {"light.a": {"brightness": "x"}}, "by_hand": 3}})
    second = Engine(fake_ha, store, Options(dry_run=False, data_dir=tmp_path), lambda e: None)  # type: ignore[arg-type]
    assert second.lamps.targets == {} and second.lamps.by_hand == set()


async def test_scene_test_button_sends_lamps_and_marks_them(engine, fake_ha):
    _lamps(engine, fake_ha)
    await engine.by_request.try_scene(CadenceScene(**engine.store.get(KIND_SCENE, "day_sunny")))
    await engine.lamps.settle()
    assert fake_ha.attr("light.a", "brightness") == 102 and "light.a" in engine.lamps.by_hand
    assert engine.lamps.targets == {}  # the look's targets are not the test's


async def test_scene_test_sends_again_to_a_lamp_that_missed(engine, fake_ha, slow_checks):
    _lamps(engine, fake_ha)
    fake_ha.deaf = {"light.a"}
    await engine.by_request.try_scene(CadenceScene(**engine.store.get(KIND_SCENE, "day_sunny")))
    await asyncio.sleep(0.05)
    fake_ha.deaf = set()
    await engine.lamps.settle()
    assert fake_ha.attr("light.a", "brightness") == 102  # the test's own check re-sent, by hand or not
    assert len(_sent_to(fake_ha, "light.a")) == 2  # the burst, and the test's re-send


async def test_scene_test_leaves_the_looks_targets_and_the_look_leaves_it(engine, fake_ha):
    _lamps(engine, fake_ha)
    lamp_editing.save_lamp_scene(engine, LampScene(id="bright", name="Bright lamps", levels={"light.a": LampLevel(brightness=80)}))
    _give(engine, "day_cloudy", "bright")
    _freeze(engine, NINE)
    await engine.tick()
    await engine.lamps.settle()
    before = dict(engine.lamps.targets)
    await engine.by_request.try_scene(CadenceScene(**engine.store.get(KIND_SCENE, "day_cloudy")))
    await engine.lamps.settle()
    assert engine.lamps.targets == before and engine.lamps.by_hand == {"light.a"}
    assert fake_ha.attr("light.a", "brightness") == 204
    assert engine.store.get(KIND_RUNTIME, "state")["lamps"]["by_hand"] == ["light.a"]
    n = len(fake_ha.calls)
    await engine.tick()
    await engine.lamps.settle()
    assert len(fake_ha.calls) == n and fake_ha.attr("light.a", "brightness") == 204


async def test_dry_run_sends_no_lamp_and_says_so(engine, fake_ha):
    _lamps(engine, fake_ha)
    s = engine.settings()
    s.dry_run = True
    engine.save_settings(s)
    _freeze(engine, NINE)
    await engine.tick()
    await engine.lamps.settle()
    assert not [c for c in fake_ha.calls if c[0] == "light"]
    assert any(e["message"] == "DRY RUN — would send 2 lamps their levels" for e in engine.store.recent_log())


async def test_a_hold_leaves_a_tests_check_running(engine, fake_ha):
    _lamps(engine, fake_ha)
    lamp_editing.save_lamp_scene(engine, LampScene(id="bright", name="Bright lamps", levels={"light.a": LampLevel(brightness=80)}))
    _give(engine, "day_cloudy", "bright")
    _freeze(engine, NINE)
    await engine.tick()
    await engine.lamps.settle()
    await fake_ha.fire("switch.led_day_sunny", "on")  # the look landed: its LED is ours
    assert "switch.led_day_sunny" in engine.look_watch.active_leds
    fake_ha.deaf = {"light.a"}
    await engine.by_request.try_scene(CadenceScene(**engine.store.get(KIND_SCENE, "day_cloudy")))
    await fake_ha.fire("switch.led_day_sunny", "off")  # the Test's keypad scene takes the look's LED off
    assert engine.hold.active
    await engine.lamps.settle()
    assert len([c for c in _sent_to(fake_ha, "light.a") if c[3] == {"brightness_pct": 80}]) == 4  # the Test's burst and three re-sends
    warn = [e for e in engine.store.recent_log() if "did not reach" in e["message"]]
    assert len(warn) == 1 and warn[0]["message"] == "1 lamp did not reach its level: light.a"


async def test_a_new_look_stops_a_tests_check(engine, fake_ha, slow_checks):
    _lamps(engine, fake_ha)
    lamp_editing.save_lamp_scene(engine, LampScene(id="bright", name="Bright lamps", levels={"light.a": LampLevel(brightness=80)}))
    _give(engine, "day_cloudy", "bright")
    fake_ha.deaf = {"light.a"}
    await engine.by_request.try_scene(CadenceScene(**engine.store.get(KIND_SCENE, "day_cloudy")))
    await asyncio.sleep(0.05)  # the Test's burst has gone out; its first check is still to come
    _freeze(engine, NINE)
    await engine.tick()  # the look takes light.a back from the Test
    await engine.lamps.settle()
    assert len([c for c in _sent_to(fake_ha, "light.a") if c[3] == {"brightness_pct": 80}]) == 1  # the Test's burst, no re-send
    assert engine.lamps.by_hand == set()


async def test_a_lamp_back_after_the_last_resend_gets_its_level(engine, fake_ha, slow_checks):
    _lamps(engine, fake_ha)
    fake_ha.deaf = {"light.a"}
    _freeze(engine, NINE)
    await engine.tick()
    async with asyncio.timeout(20):
        while not any(check.last_look for check in engine.lamps._checks.values()):  # past the third re-send, before the last look
            await asyncio.sleep(0.005)
    await asyncio.sleep(0.05)  # (that re-send answered)
    fake_ha.deaf = set()
    await fake_ha.fire("light.a", "unavailable")
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=255, **CT)
    await engine.lamps.settle()
    assert fake_ha.attr("light.a", "brightness") == 102
    assert not engine.lamps.by_hand
    assert not [e for e in engine.store.recent_log() if "did not reach" in e["message"]]
    assert len(_sent_to(fake_ha, "light.a")) == 5  # the burst, three re-sends, and its own burst of one on coming back


async def test_a_lamp_error_never_stops_the_keypad_scene(engine, fake_ha, monkeypatch):
    from cadence.engine.sending import look_lamps

    def broken(*_args, **_kwargs):
        raise RuntimeError("lamp maths broke")

    monkeypatch.setattr(look_lamps, "resolve", broken)
    _lamps(engine, fake_ha)
    _freeze(engine, NINE)
    await engine.tick()
    assert ("scene", "turn_on", {"entity_id": "scene.day_sunny"}, None) in fake_ha.calls
    assert engine.look_on.record["chapter_id"] == "daytime_am"
    await engine.by_request.try_scene(CadenceScene(**engine.store.get(KIND_SCENE, "day_cloudy")))
    assert ("scene", "turn_on", {"entity_id": "scene.day_cloudy"}, None) in fake_ha.calls
    failed = [e for e in engine.store.recent_log() if e["message"].startswith("Lamps not sent their levels")]
    assert len(failed) == 2 and failed[0]["level"] == "warning"
    assert failed[0]["message"] == "Lamps not sent their levels: RuntimeError: lamp maths broke"
    await engine.lamps.settle()


async def test_a_dry_run_test_marks_nothing(engine, fake_ha):
    _lamps(engine, fake_ha)
    s = engine.settings()
    s.dry_run = True
    engine.save_settings(s)
    changes: list[int] = []
    engine.lamps.on_change = lambda: changes.append(1)
    await engine.by_request.try_scene(CadenceScene(**engine.store.get(KIND_SCENE, "day_sunny")))
    await engine.lamps.settle()
    assert not engine.lamps.by_hand and not changes
    assert not [c for c in fake_ha.calls if c[0] == "light"]
    assert any(e["message"] == "DRY RUN — would send 2 lamps their levels" for e in engine.store.recent_log())


async def test_a_test_without_lamps_changes_nothing(engine, fake_ha):
    _lamps(engine, fake_ha)
    changes: list[int] = []
    engine.lamps.on_change = lambda: changes.append(1)
    await engine.by_request.try_scene(CadenceScene(**engine.store.get(KIND_SCENE, "day_cloudy")))
    await engine.lamps.settle()
    assert not changes and not engine.lamps.by_hand
    assert not [c for c in fake_ha.calls if c[0] == "light"]


# ------------------------------------------------------------------ what 0.22.0 left: a quiet log
async def test_an_unreadable_lamp_group_is_logged_once_not_per_change(engine, fake_ha, caplog):
    _lamps(engine, fake_ha)
    fake_ha.switch("switch.s")
    bad = {"id": "bad", "name": "Bad", "entities": ["sensor.not_a_lamp"]}
    engine.store.put(KIND_LAMP_GROUP, "bad", bad)

    async def changes() -> None:
        for i in range(10):
            await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=100 + i)
            await fake_ha.fire("switch.s", "on" if i % 2 else "off")

    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="cadence"):
        await changes()  # 20 light and switch changes
    assert len([r for r in caplog.records if r.levelno >= logging.WARNING]) == 1
    engine.store.delete(KIND_LAMP_GROUP, "bad")  # read again: the next failure is said again
    await fake_ha.fire("light.a", "off")
    engine.store.put(KIND_LAMP_GROUP, "bad", bad)
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="cadence"):
        await changes()
    assert len([r for r in caplog.records if r.levelno >= logging.WARNING]) == 1
