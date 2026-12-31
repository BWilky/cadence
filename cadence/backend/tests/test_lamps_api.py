"""Lamp groups and lamp scenes: models, store kinds and the routes that edit them."""

from __future__ import annotations

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cadence.api.lamps import build_lamp_router
from cadence.api.routes import build_router
from cadence.engine.engine import KIND_SCENE
from cadence.models import CadenceScene, LampColour, LampGroup
from cadence.services import lamp_editing

GROUP = {"id": "lounge", "name": "Lounge lamps", "entities": ["light.bookshelf", "light.floor"], "min_percent": 10}
SCENE = {
    "id": "evening",
    "name": "Evening lamps",
    "tone": {"kelvin": 2700},
    "levels": {"light.bookshelf": {"brightness": 40}, "light.floor": {"brightness": 0}},
}


def _client(engine) -> TestClient:
    app = FastAPI()
    app.include_router(build_router(engine))
    app.include_router(build_lamp_router(engine))
    return TestClient(app)


def test_colour_is_one_or_the_other():
    LampColour(kelvin=2700)
    LampColour(hs=(30, 80))
    for bad in ({}, {"kelvin": 2700, "hs": (30, 80)}, {"hs": (400, 50)}, {"kelvin": 200}):
        with pytest.raises(ValueError):
            LampColour(**bad)


def test_group_takes_only_lights_and_switches_once():
    for bad in (["fan.x"], ["light.a", "light.a"]):
        with pytest.raises(ValueError):
            LampGroup(id="g", name="G", entities=bad)


def test_old_scene_loads_without_lamps(engine):
    assert CadenceScene(**engine.store.get(KIND_SCENE, "day_sunny")).lamp_scene_ids == []


def test_group_and_scene_round_trip(engine):
    c = _client(engine)
    assert c.put("/api/lamp-groups/lounge", json=GROUP).status_code == 200
    assert c.put("/api/lamp-scenes/evening", json=SCENE).status_code == 200
    assert c.get("/api/lamp-groups").json()[0]["min_percent"] == 10
    assert c.get("/api/lamp-scenes").json()[0]["levels"]["light.bookshelf"]["brightness"] == 40


def test_a_lamp_belongs_to_one_group(engine):
    c = _client(engine)
    c.put("/api/lamp-groups/lounge", json=GROUP)
    r = c.put("/api/lamp-groups/hall", json={"id": "hall", "name": "Hall", "entities": ["light.floor"]})
    assert r.status_code == 400 and "Lounge lamps" in r.json()["detail"]


def test_used_lamp_scene_cannot_be_deleted(engine):
    c = _client(engine)
    c.put("/api/lamp-scenes/evening", json=SCENE)
    sc = engine.store.get(KIND_SCENE, "day_sunny")
    sc["lamp_scene_ids"] = ["evening"]
    assert c.put("/api/scenes/day_sunny", json=sc).status_code == 200
    r = c.delete("/api/lamp-scenes/evening")
    assert r.status_code == 409 and sc["name"] in r.json()["detail"]


def test_scene_refuses_an_unknown_lamp_scene(engine):
    sc = engine.store.get(KIND_SCENE, "day_sunny")
    sc["lamp_scene_ids"] = ["nope"]
    assert _client(engine).put("/api/scenes/day_sunny", json=sc).status_code == 400


def test_id_mismatch_and_deletes(engine):
    c = _client(engine)
    assert c.put("/api/lamp-groups/other", json=GROUP).status_code == 400
    assert c.put("/api/lamp-scenes/other", json=SCENE).status_code == 400
    c.put("/api/lamp-groups/lounge", json=GROUP)
    c.put("/api/lamp-scenes/evening", json=SCENE)
    assert c.delete("/api/lamp-groups/lounge").json() == {"deleted": True}
    assert c.delete("/api/lamp-scenes/evening").json() == {"deleted": True}
    assert c.get("/api/lamp-groups").json() == [] and c.get("/api/lamp-scenes").json() == []


def test_lamp_scene_and_group_ids_are_slugs(engine):
    c = _client(engine)
    for bad in ("Evening", "evening-lamps", "", "x" * 65, "évening"):
        assert c.put(f"/api/lamp-scenes/{bad or '_'}", json={**SCENE, "id": bad}).status_code == 422
        assert c.put(f"/api/lamp-groups/{bad or '_'}", json={**GROUP, "id": bad}).status_code == 422
    assert c.put("/api/lamp-scenes/evening_2", json={**SCENE, "id": "evening_2"}).status_code == 200
    assert c.put(f"/api/lamp-groups/{'g' * 64}", json={**GROUP, "id": "g" * 64}).status_code == 200


def test_a_save_from_an_old_page_keeps_left_alone(engine):
    c = _client(engine)
    assert c.put("/api/lamp-groups/lounge", json={**GROUP, "leave_alone": True}).status_code == 200
    assert c.put("/api/lamp-groups/lounge", json=GROUP).status_code == 200  # no leave_alone key at all
    assert engine.store.get("lamp_group", "lounge")["leave_alone"] is True
    assert c.get("/api/lamp-groups").json()[0]["leave_alone"] is True


def test_a_save_can_switch_left_alone_off(engine):
    c = _client(engine)
    assert c.put("/api/lamp-groups/lounge", json={**GROUP, "leave_alone": True}).status_code == 200
    assert c.put("/api/lamp-groups/lounge", json={**GROUP, "leave_alone": False}).status_code == 200
    assert engine.store.get("lamp_group", "lounge")["leave_alone"] is False


def test_a_new_group_from_an_old_page_is_not_left_alone(engine):
    c = _client(engine)
    assert c.put("/api/lamp-groups/lounge", json=GROUP).status_code == 200
    assert engine.store.get("lamp_group", "lounge")["leave_alone"] is False


# ---------------------------------------------------------------- a lamp a keypad scene also sets
def _aclient(engine) -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(build_router(engine))
    app.include_router(build_lamp_router(engine))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://cadence")


def _link_day_sunny(engine) -> str:
    """Gives the Cadence Scene day_sunny a keypad scene to press; answers the scene's name."""
    doc = engine.store.get(KIND_SCENE, "day_sunny")
    engine.store.put(KIND_SCENE, "day_sunny", {**doc, "ha_scenes": [{"entity_id": "scene.kp_day"}]})
    return doc["name"]


async def test_a_lamp_a_keypad_scene_sets_is_named(engine, fake_ha):
    name = _link_day_sunny(engine)
    fake_ha.lutron_scenes["scene.kp_day"] = ["light.a", "light.z"]
    lamp_editing.save_lamp_group(engine, LampGroup(id="g", name="G", entities=["light.a", "light.b"]))
    async with _aclient(engine) as c:
        got = (await c.get("/api/lamp-groups/overlaps")).json()
    assert got == {"light.a": [{"scene": name, "storyline": engine.storyline_name(), "own": True}]}


async def test_no_integration_no_warning(engine, fake_ha):
    _link_day_sunny(engine)
    lamp_editing.save_lamp_group(engine, LampGroup(id="g", name="G", entities=["light.a"]))
    async with _aclient(engine) as c:
        assert (await c.get("/api/lamp-groups/overlaps")).json() == {}


async def test_one_question_per_keypad_scene_and_none_without_lamps(engine, fake_ha):
    name = _link_day_sunny(engine)
    other = engine.store.get(KIND_SCENE, "day_cloudy")
    engine.store.put(KIND_SCENE, "day_cloudy", {**other, "ha_scenes": [{"entity_id": "scene.kp_day"}]})  # the same keypad scene twice
    fake_ha.lutron_scenes["scene.kp_day"] = ["light.a"]
    asked = lambda: [c for c, _ in fake_ha.call_contexts if c[1] == "get_scene"]  # noqa: E731
    assert await lamp_editing.lamp_overlaps(engine) == {} and asked() == []  # no lamp group: no call at all
    lamp_editing.save_lamp_group(engine, LampGroup(id="g", name="G", entities=["light.a"]))
    got = await lamp_editing.lamp_overlaps(engine)
    assert len(asked()) == 1
    assert {w["scene"] for w in got["light.a"]} == {name, other["name"]}


async def test_a_failing_question_names_nothing_and_raises_nothing(engine, fake_ha):
    _link_day_sunny(engine)
    lamp_editing.save_lamp_group(engine, LampGroup(id="g", name="G", entities=["light.a"]))

    async def boom(_entity_id):
        raise RuntimeError("down")

    engine.exec.lutron_scene_lights = boom  # type: ignore[method-assign]
    assert await lamp_editing.lamp_overlaps(engine) == {}


async def test_a_stored_link_that_cannot_be_read_is_skipped_not_an_error(engine, fake_ha):
    name = _link_day_sunny(engine)
    fake_ha.lutron_scenes["scene.kp_day"] = ["light.a"]
    lamp_editing.save_lamp_group(engine, LampGroup(id="g", name="G", entities=["light.a"]))
    doc = engine.store.get(KIND_SCENE, "day_sunny")  # then the stored link goes bad, as a hand edit or an old version could leave it
    engine.store.put(KIND_SCENE, "day_sunny", {**doc, "ha_scenes": [{"led_entity": "switch.no_scene_here"}, *doc["ha_scenes"]]})  # no entity_id
    async with _aclient(engine) as c:
        reply = await c.get("/api/lamp-groups/overlaps")
    assert reply.status_code == 200
    assert reply.json() == {"light.a": [{"scene": name, "storyline": engine.storyline_name(), "own": True}]}
