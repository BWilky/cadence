"""Lamp scenes mirrored as Home Assistant scenes: what each holds, keeping them in step, and noticing when something
other than Cadence activates one."""

from __future__ import annotations

import asyncio
import warnings

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cadence.api.lamps import build_lamp_router
from cadence.engine.sending import mirror as mirror_module
from cadence.engine.sending.ha_scenes import CONFIG_PREFIX, HASceneSync, scene_config
from cadence.models import LampColour, LampGroup, LampLevel, LampScene
from cadence.services import lamp_editing

from .conftest import quick_lamp_checks

CT = {"color_mode": "color_temp", "color_temp_kelvin": 2700}  # a tunable white lamp's colour attributes
PATH = "/config/scene/config/cadence_lamps_evening"
EVENING = LampScene(
    id="evening",
    name="Evening lamps",
    tone=LampColour(kelvin=2700),
    levels={"light.a": LampLevel(brightness=40), "light.b": LampLevel(brightness=0)},
)


@pytest.fixture(autouse=True)
def _quick_checks(monkeypatch):
    quick_lamp_checks(monkeypatch)


def _evening(engine, fake_ha) -> None:
    """Lamps light.a and light.b in one group; the lamp scene "evening" takes light.a to 40% at 2700 K and light.b off."""
    for eid in ("light.a", "light.b"):
        fake_ha.lamp(eid)
    lamp_editing.save_lamp_group(engine, LampGroup(id="lounge", name="Lounge", entities=["light.a", "light.b"], min_percent=10))
    lamp_editing.save_lamp_scene(engine, EVENING)


def _client(engine) -> TestClient:
    app = FastAPI()
    app.include_router(build_lamp_router(engine))
    return TestClient(app)


def _paths(fake_ha) -> list[tuple[str, str]]:
    return [c[:2] for c in fake_ha.rest_calls]


def _errors(engine) -> list[dict]:
    return [e for e in engine.store.recent_log() if e["level"] == "error"]


# ---------------------------------------------------------------------- what a mirrored scene holds
def test_scene_config_resolves_tone_floor_and_capabilities(fake_ha):
    fake_ha.lamp("light.a")
    fake_ha.lamp("light.plain", modes=("onoff",))
    g = [LampGroup(id="g", name="G", entities=["light.a", "light.b", "light.plain"], min_percent=10)]
    s = LampScene(
        id="evening",
        name="Evening lamps",
        tone=LampColour(kelvin=2700),
        levels={"light.a": LampLevel(brightness=3), "light.b": LampLevel(brightness=0), "light.plain": LampLevel(brightness=50)},
    )
    cfg = scene_config(s, g, fake_ha.states)
    assert cfg["id"] == "cadence_lamps_evening" and cfg["name"] == "Lamps: Evening lamps"
    assert cfg["entities"]["light.a"] == {"state": "on", "brightness": 26, "color_mode": "color_temp", "color_temp_kelvin": 2700}
    assert cfg["entities"]["light.b"] == {"state": "off"} and cfg["entities"]["light.plain"] == {"state": "on"}


def test_a_mirrored_scene_holds_a_switch_as_on_or_off(fake_ha):
    fake_ha.lamp("light.a")
    fake_ha.switch("switch.s", "on")
    fake_ha.switch("switch.t")
    g = [LampGroup(id="g", name="G", entities=["light.a", "switch.s", "switch.t", "switch.gone"], min_percent=10)]
    s = LampScene(
        id="evening",
        name="Evening lamps",
        tone=LampColour(kelvin=2700),
        levels={
            "light.a": LampLevel(brightness=40),
            "switch.s": LampLevel(brightness=30),
            "switch.t": LampLevel(brightness=0),
            "switch.gone": LampLevel(brightness=100),  # no state: still a switch
        },
    )
    entities = scene_config(s, g, fake_ha.states)["entities"]
    assert entities["switch.s"] == {"state": "on"} and entities["switch.t"] == {"state": "off"}
    assert entities["switch.gone"] == {"state": "on"}
    assert entities["light.a"]["brightness"] == 102


def test_scene_config_colour_range_ungrouped_and_unknown_lamps(fake_ha):
    fake_ha.lamp("light.colour", modes=("color_temp", "hs"))
    fake_ha.lamp("light.warm")  # 2700 to 5000 K
    g = [LampGroup(id="g", name="G", entities=["light.colour", "light.warm", "light.gone", "light.away"])]
    s = LampScene(
        id="party",
        name="Party",
        tone=LampColour(kelvin=2200),
        levels={
            "light.colour": LampLevel(brightness=100, colour=LampColour(hs=(30, 80))),
            "light.warm": LampLevel(brightness=50),
            "light.gone": LampLevel(brightness=20, colour=LampColour(hs=(200, 50))),  # no state: as stored
            "light.away": LampLevel(brightness=20),  # no state: brightness and tone as stored
            "light.loose": LampLevel(brightness=60),  # in no group: not the scene's
        },
    )
    ents = scene_config(s, g, fake_ha.states)["entities"]
    assert ents["light.colour"] == {"state": "on", "brightness": 255, "color_mode": "hs", "hs_color": [30, 80]}
    assert ents["light.warm"] == {"state": "on", "brightness": 128, "color_mode": "color_temp", "color_temp_kelvin": 2700}
    assert ents["light.gone"] == {"state": "on", "brightness": 51, "color_mode": "hs", "hs_color": [200, 50]}
    assert ents["light.away"] == {"state": "on", "brightness": 51, "color_mode": "color_temp", "color_temp_kelvin": 2200}
    assert set(ents) == {"light.colour", "light.warm", "light.gone", "light.away"}


def test_which_lamp_scene_an_entity_mirrors(fake_ha):
    sync = HASceneSync(fake_ha, lambda *a: None)
    assert sync.lamp_scene_id("scene.lounge", {"attributes": {"id": "cadence_lamps_evening"}}) == "evening"
    assert sync.lamp_scene_id("scene.cadence_lamps_party", {"attributes": {}}) == "party"  # made by scene.create: no id
    assert sync.lamp_scene_id("scene.cadence_lamps_party", None) == "party"
    assert sync.lamp_scene_id("scene.cadence_lamps_x", {"attributes": {"id": "1700000000"}}) is None  # someone else's
    assert sync.lamp_scene_id("scene.lounge", {"attributes": {"id": "1700000000"}}) is None
    assert sync.lamp_scene_id("light.cadence_lamps_x", {"attributes": {"id": "cadence_lamps_x"}}) is None
    assert CONFIG_PREFIX == "cadence_lamps_"


# ---------------------------------------------------------------------- keeping them in step
async def test_saving_a_lamp_scene_writes_the_ha_scene(engine, fake_ha):
    _evening(engine, fake_ha)
    await engine.mirror.mirrored()
    posts = [c for c in fake_ha.rest_calls if c[:2] == ("POST", PATH)]
    assert len(posts) == 1  # written once: the save after it found it already there
    body = posts[0][2]
    assert body["id"] == "cadence_lamps_evening" and body["name"] == "Lamps: Evening lamps"
    assert body["entities"] == {
        "light.a": {"state": "on", "brightness": 102, "color_mode": "color_temp", "color_temp_kelvin": 2700},
        "light.b": {"state": "off"},
    }


async def test_deleting_removes_it(engine, fake_ha):
    _evening(engine, fake_ha)
    await engine.mirror.mirrored()
    assert lamp_editing.delete_lamp_scene(engine, "evening")
    await engine.mirror.mirrored()
    assert fake_ha.rest_calls[-1] == ("DELETE", PATH, None)


async def test_changing_a_group_rewrites_the_scenes(engine, fake_ha):
    _evening(engine, fake_ha)
    await engine.mirror.mirrored()
    lamp_editing.save_lamp_group(engine, LampGroup(id="lounge", name="Lounge", entities=["light.a", "light.b"], min_percent=50))
    await engine.mirror.mirrored()
    assert fake_ha.rest_calls[-1][:2] == ("POST", PATH)
    assert fake_ha.rest_calls[-1][2]["entities"]["light.a"]["brightness"] == 128  # raised to the new floor
    lamp_editing.delete_lamp_group(engine, "lounge")
    await engine.mirror.mirrored()
    assert fake_ha.rest_calls[-1][:2] == ("POST", PATH) and fake_ha.rest_calls[-1][2]["entities"] == {}


async def test_a_scene_home_assistant_already_holds_is_not_written_again(engine, fake_ha):
    _evening(engine, fake_ha)
    await engine.mirror.mirrored()
    fake_ha.rest_calls.clear()
    engine.on_connection(True)  # a reconnect with nothing changed
    await engine.mirror.mirrored()
    assert _paths(fake_ha) == [("GET", PATH)]  # read, and found as it would be written: no rewrite, no reload
    lamp_editing.save_lamp_scene(engine, EVENING.model_copy(update={"levels": {**EVENING.levels, "light.a": LampLevel(brightness=60)}}))
    await engine.mirror.mirrored()
    assert _paths(fake_ha) == [("GET", PATH), ("GET", PATH), ("POST", PATH)]  # a changed level: written once
    assert fake_ha.rest_calls[-1][2]["entities"]["light.a"]["brightness"] == 153
    fake_ha.scene_configs[PATH]["entities"]["light.a"]["brightness"] = 26  # changed in Home Assistant's scene editor
    fake_ha.rest_calls.clear()
    engine.on_connection(True)
    await engine.mirror.mirrored()
    assert _paths(fake_ha) == [("GET", PATH), ("POST", PATH)]  # Cadence owns it: written back
    assert fake_ha.scene_configs[PATH]["entities"]["light.a"]["brightness"] == 153


async def test_changes_reach_home_assistant_one_at_a_time_in_order(engine, fake_ha):
    answered: list[str] = []

    async def slow_post(method, path, json=None):
        if method == "GET":
            return None  # a read (none held yet): nothing to keep in order
        if method == "POST":
            await asyncio.sleep(0.05)  # the write is slow; the delete after it must still land after it
        answered.append(method)

    fake_ha.rest = slow_post
    lamp_editing.save_lamp_scene(engine, EVENING)
    await asyncio.sleep(0.01)  # the write is under way
    lamp_editing.delete_lamp_scene(engine, "evening")
    await engine.mirror.mirrored()
    assert answered == ["POST", "DELETE"]


async def test_refused_config_api_falls_back_to_scene_create(engine, fake_ha):
    fake_ha.rest_refused = 401
    _evening(engine, fake_ha)
    lamp_editing.save_lamp_scene(engine, EVENING.model_copy(update={"name": "Evening"}))
    await engine.mirror.mirrored()
    creates = [c for c in fake_ha.calls if c[:2] == ("scene", "create")]
    assert ("scene", "create") in [c[:2] for c in fake_ha.calls]
    assert creates[-1][3]["scene_id"] == "cadence_lamps_evening" and creates[-1][3]["entities"]["light.b"] == {"state": "off"}
    n = len(fake_ha.rest_calls)
    lamp_editing.save_lamp_scene(engine, EVENING)
    await engine.mirror.mirrored()
    assert len(fake_ha.rest_calls) == n  # remembered: the configuration API is not asked again this session
    assert len([e for e in engine.store.recent_log() if "scene.create" in e["message"]]) == 1
    assert not [e for e in engine.store.recent_log() if e["level"] == "error"]


async def test_reconnect_reconciles_and_drops_orphans(engine, fake_ha):
    _evening(engine, fake_ha)
    await engine.mirror.mirrored()
    fake_ha.rest_calls.clear()
    fake_ha.set("scene.lamps_old", "2026-01-01T00:00:00+00:00", id="cadence_lamps_gone")
    fake_ha.set("scene.cadence_lamps_made", "2026-01-01T00:00:00+00:00")  # made by scene.create, lamp scene gone
    fake_ha.set("scene.lamps_evening", "2026-01-01T00:00:00+00:00", id="cadence_lamps_evening")
    fake_ha.set("scene.welcome", "2026-01-01T00:00:00+00:00", id="1700000000")  # someone else's
    engine.on_connection(True)
    await engine.mirror.mirrored()
    calls = _paths(fake_ha)
    assert ("GET", PATH) in calls and ("POST", PATH) not in calls  # read, and found unchanged: not written again
    assert ("DELETE", "/config/scene/config/cadence_lamps_gone") in calls  # never written by this Home Assistant: 400
    assert ("DELETE", "/config/scene/config/cadence_lamps_made") in calls
    assert len(calls) == 3
    deletes = [c for c in fake_ha.calls if c[:2] == ("scene", "delete")]
    assert deletes == [("scene", "delete", {"entity_id": "scene.cadence_lamps_made"}, None)]  # the one scene.create made
    assert not _errors(engine)  # a configuration Home Assistant does not have is gone already


async def test_deleting_a_scene_never_written_is_quiet(engine, fake_ha):
    _evening(engine, fake_ha)
    await engine.mirror.mirrored()
    fake_ha.scene_configs.clear()  # Home Assistant lost it (or it was never written)
    lamp_editing.delete_lamp_scene(engine, "evening")
    await engine.mirror.mirrored()
    assert fake_ha.rest_calls[-1][:2] == ("DELETE", PATH) and not _errors(engine)


async def test_a_refused_delete_switches_to_scene_delete(engine, fake_ha):
    _evening(engine, fake_ha)
    await engine.mirror.mirrored()
    fake_ha.rest_refused = 403
    fake_ha.set("scene.cadence_lamps_evening", "2026-01-01T00:00:00+00:00")  # made by scene.create
    lamp_editing.delete_lamp_scene(engine, "evening")
    await engine.mirror.mirrored()
    assert fake_ha.rest_calls[-1][:2] == ("DELETE", PATH)
    assert ("scene", "delete", {"entity_id": "scene.cadence_lamps_evening"}, None) in fake_ha.calls
    assert len([e for e in engine.store.recent_log() if "scene.create" in e["message"]]) == 1 and not _errors(engine)
    n = len(fake_ha.rest_calls)
    lamp_editing.save_lamp_scene(engine, EVENING)
    await engine.mirror.mirrored()
    assert len(fake_ha.rest_calls) == n and ("scene", "create") in [c[:2] for c in fake_ha.calls]  # the fallback holds


async def test_in_the_fallback_every_mirroring_entity_is_removed_with_scene_delete(engine, fake_ha):
    fake_ha.rest_refused = 401
    _evening(engine, fake_ha)
    await engine.mirror.mirrored()
    fake_ha.set("scene.evening_lamps", "2026-01-01T00:00:00+00:00")  # renamed, made by scene.create: not found by name
    fake_ha.set("scene.cadence_lamps_evening", "2026-01-01T00:00:00+00:00")
    fake_ha.set("scene.lamps_evening", "2026-01-01T00:00:00+00:00", id="cadence_lamps_evening")
    n = len(fake_ha.rest_calls)
    lamp_editing.delete_lamp_scene(engine, "evening")
    await engine.mirror.mirrored()
    assert len(fake_ha.rest_calls) == n  # the configuration API is not asked again this session
    deleted = sorted(c[2]["entity_id"] for c in fake_ha.calls if c[:2] == ("scene", "delete"))
    assert deleted == ["scene.cadence_lamps_evening", "scene.lamps_evening"]


async def test_a_dry_run_still_writes_the_scenes(engine, fake_ha):
    s = engine.settings()
    s.dry_run = True
    engine.save_settings(s)
    _evening(engine, fake_ha)
    await engine.mirror.mirrored()
    assert ("POST", PATH) in _paths(fake_ha)


def test_a_failed_sync_does_not_fail_the_save(engine, fake_ha):
    fake_ha.rest_refused = 500
    c = _client(engine)
    assert c.put("/api/lamp-groups/lounge", json={"id": "lounge", "name": "Lounge", "entities": ["light.a"]}).status_code == 200
    before = [e for e in engine.store.recent_log() if e["level"] == "error"]
    r = c.put("/api/lamp-scenes/evening", json=EVENING.model_dump())
    assert r.status_code == 200 and r.json()["name"] == "Evening lamps"
    errors = [e for e in engine.store.recent_log() if e["level"] == "error"]
    assert len(errors) == len(before) + 1 and "Evening lamps" in errors[0]["message"] and "500" in errors[0]["message"]
    assert not [c for c in fake_ha.calls if c[:2] == ("scene", "create")]  # a 500 is no refusal: no fallback


def test_routes_write_the_scene_before_answering(engine, fake_ha):
    c = _client(engine)
    c.put("/api/lamp-groups/lounge", json={"id": "lounge", "name": "Lounge", "entities": ["light.a"]})
    c.put("/api/lamp-scenes/evening", json=EVENING.model_dump())
    assert fake_ha.rest_calls[-1][:2] == ("POST", PATH)
    c.put("/api/lamp-groups/lounge", json={"id": "lounge", "name": "Lounge", "entities": ["light.a"], "min_percent": 50})
    assert fake_ha.rest_calls[-1][2]["entities"]["light.a"]["brightness"] == 128
    c.delete("/api/lamp-scenes/evening")
    assert fake_ha.rest_calls[-1][:2] == ("DELETE", PATH)
    n = len(fake_ha.rest_calls)
    c.delete("/api/lamp-groups/lounge")
    assert len(fake_ha.rest_calls) == n  # no lamp scene left to write


def test_with_no_event_loop_the_next_connect_catches_up(engine, fake_ha):
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # no coroutine left un-awaited
        _evening(engine, fake_ha)
        lamp_editing.save_lamp_scene(engine, LampScene(id="gone", name="Gone"))
        lamp_editing.delete_lamp_scene(engine, "gone")
    assert fake_ha.rest_calls == []

    async def connect() -> None:
        engine.on_connection(True)
        await engine.mirror.mirrored()

    asyncio.run(connect())
    assert _paths(fake_ha) == [("GET", PATH), ("POST", PATH)]


async def test_a_slow_home_assistant_holds_the_route_only_so_long(engine, fake_ha, monkeypatch):
    monkeypatch.setattr(mirror_module, "MIRROR_WAIT_S", 0.05)
    answered = asyncio.Event()

    async def slow(method, path, json=None):
        await answered.wait()

    fake_ha.rest = slow
    lamp_editing.save_lamp_scene(engine, EVENING)
    await asyncio.wait_for(engine.mirror.mirrored(), 1)  # gives up waiting, raises nothing
    said = [e for e in engine.store.recent_log() if "still being written" in e["message"]]
    assert len(said) == 1 and said[0]["level"] == "warning"  # in Cadence's log, not only Python's
    answered.set()
    await engine.mirror.mirrored()


async def test_stopping_cancels_the_mirroring(engine, fake_ha):
    started = asyncio.Event()

    async def hang(method, path, json=None):
        started.set()
        await asyncio.sleep(3600)

    fake_ha.rest = hang
    lamp_editing.save_lamp_scene(engine, EVENING)
    await asyncio.wait_for(started.wait(), 1)
    await asyncio.wait_for(engine.stop(), 1)
    assert not engine.mirror.tasks


# ---------------------------------------------------------------------- something else activates one
async def test_outside_activation_is_checked_and_left_alone(engine, fake_ha):
    _evening(engine, fake_ha)
    fake_ha.lamp("light.a", "on", brightness=255, **CT)  # light.a missed what Home Assistant sent it
    fake_ha.lamp("light.b", "off")  # light.b got there
    fake_ha.set("scene.lamps_evening", "2026-12-15T20:00:00+00:00", id="cadence_lamps_evening")
    await fake_ha.fire("scene.lamps_evening", "2026-12-16T12:00:00+00:00", id="cadence_lamps_evening")
    assert not [c for c in fake_ha.calls if c[0] == "light"]  # no first send: Home Assistant sent the scene
    await engine.lamps.settle()
    assert fake_ha.attr("light.a", "brightness") == 102  # the re-send got it there
    assert [c[2]["entity_id"] for c in fake_ha.calls if c[0] == "light"] == [["light.a"]]
    assert {"light.a", "light.b"} <= engine.lamps.by_hand
    assert engine.lamps.targets == {}  # the look's targets are not the scene's


async def test_renamed_entity_is_still_recognised(engine, fake_ha):
    _evening(engine, fake_ha)
    fake_ha.lamp("light.a", "on", brightness=255, **CT)
    fake_ha.set("scene.hall_lamps_off", "unknown", id="cadence_lamps_evening")  # never activated yet
    await fake_ha.fire("scene.hall_lamps_off", "2026-12-16T12:00:00+00:00", id="cadence_lamps_evening")
    await engine.lamps.settle()
    assert fake_ha.attr("light.a", "brightness") == 102 and {"light.a", "light.b"} <= engine.lamps.by_hand
    await engine.mirror.mirrored()
    fake_ha.rest_calls.clear()
    engine.on_connection(True)
    await engine.mirror.mirrored()
    assert _paths(fake_ha) == [("GET", PATH)]  # still the lamp scene's: not taken for an orphan (and unchanged)


@pytest.mark.parametrize(
    "old,new",
    [
        (None, "2026-12-16T12:00:00+00:00"),  # first sight
        ("unavailable", "2026-12-16T12:00:00+00:00"),  # back from unavailable
        ("2026-12-16T12:00:00+00:00", "unavailable"),
        ("2026-12-16T12:00:00+00:00", "2026-12-16T12:00:00+00:00"),  # re-created with its old time after a rewrite
        ("2026-12-16T12:00:00+00:00", "2026-12-15T12:00:00+00:00"),  # older
        ("2026-12-16T12:00:00+00:00", "unknown"),
        ("2026-12-16T12:00:00+00:00", "not a time"),
    ],
)
async def test_what_is_not_an_activation(engine, fake_ha, old, new):
    _evening(engine, fake_ha)
    fake_ha.lamp("light.a", "on", brightness=255, **CT)
    if old is not None:
        fake_ha.set("scene.lamps_evening", old, id="cadence_lamps_evening")
    await fake_ha.fire("scene.lamps_evening", new, id="cadence_lamps_evening")
    await engine.lamps.settle()
    assert not engine.lamps.by_hand and not [c for c in fake_ha.calls if c[0] == "light"]


async def test_an_activation_in_a_dry_run_does_nothing(engine, fake_ha):
    s = engine.settings()
    s.dry_run = True
    engine.save_settings(s)
    _evening(engine, fake_ha)
    fake_ha.lamp("light.a", "on", brightness=255, **CT)
    fake_ha.set("scene.lamps_evening", "2026-12-15T20:00:00+00:00", id="cadence_lamps_evening")
    await fake_ha.fire("scene.lamps_evening", "2026-12-16T12:00:00+00:00", id="cadence_lamps_evening")
    await engine.lamps.settle()
    assert not engine.lamps.by_hand and not [c for c in fake_ha.calls if c[0] == "light"]


async def test_a_hold_leaves_an_activations_check_running(engine, fake_ha):
    _evening(engine, fake_ha)
    fake_ha.lamp("light.a", "on", brightness=255, **CT)
    fake_ha.set("scene.lamps_evening", "2026-12-15T20:00:00+00:00", id="cadence_lamps_evening")
    await fake_ha.fire("scene.lamps_evening", "2026-12-16T12:00:00+00:00", id="cadence_lamps_evening")
    engine.lamps.stop()  # a manual hold
    await engine.lamps.settle()
    assert fake_ha.attr("light.a", "brightness") == 102


async def test_a_broken_activation_hand_over_leaves_the_rest_of_the_state_change(engine, fake_ha, monkeypatch):
    _evening(engine, fake_ha)

    tried: list[bool] = []

    def broken(targets):
        tried.append(True)
        raise RuntimeError("boom")

    monkeypatch.setattr(engine.lamps, "activated", broken)
    woken: list[bool] = []
    monkeypatch.setattr(engine, "wake", lambda: woken.append(True))
    s = engine.settings()
    s.motion_entity = "scene.lamps_evening"  # watched as well: the rest of the state change must still run
    engine.save_settings(s)
    woken.clear()
    fake_ha.set("scene.lamps_evening", "2026-12-15T20:00:00+00:00", id="cadence_lamps_evening")
    await fake_ha.fire("scene.lamps_evening", "2026-12-16T12:00:00+00:00", id="cadence_lamps_evening")
    assert tried and woken
