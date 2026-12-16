"""Lamps follow the look: the engine's bursts, lamps changed by hand, and a lamp that comes back."""

from __future__ import annotations

import asyncio
from datetime import datetime

import pytest

from cadence.config import Options
from cadence.engine import lamp_runner
from cadence.engine.engine import KIND_RUNTIME, KIND_SCENE, KIND_TEMPLATE, Engine
from cadence.engine.lamps import LampTarget
from cadence.models import CadenceScene, LampColour, LampGroup, LampLevel, LampScene

from .test_engine import TZ, _configure, _freeze

NINE = datetime(2026, 9, 22, 9, 0, tzinfo=TZ)  # Daytime (08:30) with lux 500 -> sunny
CT = {"color_mode": "color_temp", "color_temp_kelvin": 2700}  # a tunable white lamp's colour attributes


@pytest.fixture(autouse=True)
def _quick_checks(monkeypatch):
    monkeypatch.setattr(lamp_runner, "CHECK_AT", (0.05, 0.10, 0.15))
    monkeypatch.setattr(lamp_runner, "FINAL_LOOK_S", 0.05)


def _lamps(engine, fake_ha):
    """Lamps light.a and light.b in one group; day_sunny's look takes light.a to 40% at 2700 K and light.b off."""
    _configure(engine, fake_ha)
    for eid in ("light.a", "light.b"):
        fake_ha.lamp(eid)
    engine.save_lamp_group(LampGroup(id="lounge", name="Lounge", entities=["light.a", "light.b"], min_percent=10))
    engine.save_lamp_scene(
        LampScene(
            id="evening",
            name="Evening lamps",
            tone=LampColour(kelvin=2700),
            levels={"light.a": LampLevel(brightness=40), "light.b": LampLevel(brightness=0)},
        )
    )
    _give(engine, "day_sunny", "evening")
    for doc in engine.store.list(KIND_TEMPLATE):  # no chapter fade: the look arrives as a burst
        for ch in doc["chapters"]:
            ch["fade_minutes"] = 0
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
    assert engine.lamps.on_state("light.a", None, None) is None  # nothing to say about a lamp that cannot be read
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


async def test_a_change_during_the_check_is_the_checks_business(engine, fake_ha):
    _lamps(engine, fake_ha)
    _freeze(engine, NINE)
    await engine.tick()
    await asyncio.sleep(0.01)  # the burst has landed; the first check is still to come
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


async def test_a_lamp_reporting_its_own_level_again_is_not_by_hand(engine, fake_ha):
    _lamps(engine, fake_ha)
    _freeze(engine, NINE)
    await engine.tick()
    await engine.lamps.settle()
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=103, **CT)  # within 2 points: still there
    assert not engine.lamps.by_hand


async def test_next_look_takes_every_lamp_again(engine, fake_ha):
    s = engine.settings()
    s.sky.min_dwell_minutes = 0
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


async def test_lamp_that_comes_back_on_against_an_off_target_stays_on(engine, fake_ha):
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
    engine._begin_hold("test")
    await engine.tick()
    assert not engine.lamps.running
    await fake_ha.fire("light.a", "unavailable")
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=255, **CT)
    await engine.lamps.settle()
    assert fake_ha.attr("light.a", "brightness") == 255


async def test_a_hold_stops_the_check(engine, fake_ha):
    _lamps(engine, fake_ha)
    fake_ha.deaf = {"light.a"}
    _freeze(engine, NINE)
    await engine.tick()
    await asyncio.sleep(0.01)  # the burst has gone out; the first check is still to come
    engine._begin_hold("test")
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


async def test_a_returning_lamp_leaves_the_looks_check_running(engine, fake_ha):
    _lamps(engine, fake_ha)
    fake_ha.lamp("light.c")
    engine.save_lamp_group(LampGroup(id="lounge", name="Lounge", entities=["light.a", "light.b", "light.c"], min_percent=10))
    scene = engine.lamp_scenes()["evening"]
    scene.levels["light.c"] = LampLevel(brightness=40)
    engine.save_lamp_scene(scene)
    fake_ha.set("light.c", "unavailable")
    fake_ha.deaf = {"light.a"}  # keeps the look's check busy to the end
    _freeze(engine, NINE)
    await engine.tick()
    await asyncio.sleep(0.07)  # past the first check
    await fake_ha.fire("light.c", "on", **fake_ha.lamps["light.c"], brightness=255, **CT)
    await engine.lamps.settle()
    assert fake_ha.attr("light.c", "brightness") == 102
    assert len(_sent_to(fake_ha, "light.a")) == 4  # the burst and three re-sends: the look's check, neither cancelled nor started again
    warn = [e for e in engine.store.recent_log() if "did not reach" in e["message"]]
    assert len(warn) == 1 and warn[0]["message"] == "1 lamp did not reach their level: light.a"


async def test_by_hand_survives_a_restart(engine, fake_ha, store, tmp_path):
    await _by_hand(engine, fake_ha)
    second = Engine(fake_ha, store, Options(dry_run=False, data_dir=tmp_path), lambda e: None)  # type: ignore[arg-type]
    second._on_connection(True)
    assert second.lamps.by_hand == {"light.a"}
    assert second.lamps.targets == engine.lamps.targets


async def test_a_bad_stored_lamp_record_starts_empty(engine, fake_ha, store, tmp_path):
    rt = store.get(KIND_RUNTIME, "state") or {}
    store.put(KIND_RUNTIME, "state", {**rt, "lamps": {"targets": {"light.a": {"brightness": "x"}}, "by_hand": 3}})
    second = Engine(fake_ha, store, Options(dry_run=False, data_dir=tmp_path), lambda e: None)  # type: ignore[arg-type]
    assert second.lamps.targets == {} and second.lamps.by_hand == set()


async def test_scene_test_button_sends_lamps_and_marks_them(engine, fake_ha):
    _lamps(engine, fake_ha)
    await engine.test_scene(CadenceScene(**engine.store.get(KIND_SCENE, "day_sunny")))
    await engine.lamps.settle()
    assert fake_ha.attr("light.a", "brightness") == 102 and "light.a" in engine.lamps.by_hand
    assert engine.lamps.targets == {}  # the look's targets are not the test's


async def test_scene_test_sends_again_to_a_lamp_that_missed(engine, fake_ha):
    _lamps(engine, fake_ha)
    fake_ha.deaf = {"light.a"}
    await engine.test_scene(CadenceScene(**engine.store.get(KIND_SCENE, "day_sunny")))
    await asyncio.sleep(0.02)
    fake_ha.deaf = set()
    await engine.lamps.settle()
    assert fake_ha.attr("light.a", "brightness") == 102  # the test's own check re-sent, by hand or not
    assert len(_sent_to(fake_ha, "light.a")) == 2  # the burst, and the test's re-send


async def test_scene_test_leaves_the_looks_targets_and_the_look_leaves_it(engine, fake_ha):
    _lamps(engine, fake_ha)
    engine.save_lamp_scene(LampScene(id="bright", name="Bright lamps", levels={"light.a": LampLevel(brightness=80)}))
    _give(engine, "day_cloudy", "bright")
    _freeze(engine, NINE)
    await engine.tick()
    await engine.lamps.settle()
    before = dict(engine.lamps.targets)
    await engine.test_scene(CadenceScene(**engine.store.get(KIND_SCENE, "day_cloudy")))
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
