"""Lamp groups and lamp scenes: models, store kinds and the routes that edit them."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cadence.api.lamps import build_lamp_router
from cadence.api.routes import build_router
from cadence.engine.engine import KIND_SCENE
from cadence.models import CadenceScene, LampColour, LampGroup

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
