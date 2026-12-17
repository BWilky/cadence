"""The API takes the engine from an optional `storyline` query parameter: none means main."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from cadence.api import lamps, routes
from cadence.config import Options
from cadence.engine.site import Site
from cadence.seed import load_seed


def _site_client(store, fake_ha, tmp_path) -> tuple[Site, TestClient]:
    load_seed(store, "starter")
    store.put("storyline", "exterior", {"id": "exterior", "name": "Exterior"})
    site = Site(fake_ha, store, Options(dry_run=False, data_dir=tmp_path), lambda e: None)  # type: ignore[arg-type]
    for eng in site.engines.values():
        eng._on_connection(True)
    app = FastAPI()
    app.include_router(routes.build_router(site))
    app.include_router(lamps.build_lamp_router(site))
    return site, TestClient(app)


def test_every_route_takes_a_storyline(store, fake_ha, tmp_path):
    site, _ = _site_client(store, fake_ha, tmp_path)
    for router in (routes.build_router(site), lamps.build_lamp_router(site)):
        for route in router.routes:
            if isinstance(route, APIRoute):
                names = {p.name for p in route.dependant.query_params}
                names |= {p.name for d in route.dependant.dependencies for p in d.query_params}
                assert "storyline" in names, route.path


def test_no_storyline_means_main(store, fake_ha, tmp_path):
    site, c = _site_client(store, fake_ha, tmp_path)
    assert c.get("/api/templates").json() == c.get("/api/templates", params={"storyline": "main"}).json()
    assert len(c.get("/api/templates").json()) == len(site.main.templates()) > 0
    assert c.get("/api/templates", params={"storyline": "exterior"}).json() == []
    assert [s["id"] for s in c.get("/api/storylines").json()] == ["main", "exterior"]


def test_an_unknown_storyline_is_404(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    r = c.get("/api/templates", params={"storyline": "nowhere"})
    assert r.status_code == 404 and "nowhere" in r.json()["detail"]
    assert c.get("/api/lamp-groups", params={"storyline": "nowhere"}).status_code == 404


def test_a_bare_engine_still_serves_main(engine):
    app = FastAPI()
    app.include_router(routes.build_router(engine))
    c = TestClient(app)
    assert c.get("/api/settings").status_code == 200
    assert c.get("/api/settings", params={"storyline": "exterior"}).status_code == 404
    assert [s["id"] for s in c.get("/api/storylines").json()] == ["main"]


def test_a_save_goes_to_the_storyline_named(store, fake_ha, tmp_path):
    site, c = _site_client(store, fake_ha, tmp_path)
    scene = {"id": "x_night", "name": "Night"}
    assert c.put("/api/scenes/x_night", json=scene, params={"storyline": "exterior"}).status_code == 200
    assert [s["id"] for s in c.get("/api/scenes", params={"storyline": "exterior"}).json()] == ["x_night"]
    assert "x_night" not in [s["id"] for s in c.get("/api/scenes").json()]
    assert store.get("scene", "x_night")["storyline_id"] == "exterior"


def test_an_id_from_another_storyline_is_409(store, fake_ha, tmp_path):
    site, c = _site_client(store, fake_ha, tmp_path)
    taken = c.get("/api/scenes").json()[0]
    body = {"id": taken["id"], "name": "Mine"}
    r = c.put(f"/api/scenes/{taken['id']}", json=body, params={"storyline": "exterior"})
    assert r.status_code == 409 and "main" in r.json()["detail"]
    assert store.get("scene", taken["id"])["name"] == taken["name"]


def test_every_tagged_kind_answers_409_for_an_id_main_holds(store, fake_ha, tmp_path):
    site, c = _site_client(store, fake_ha, tmp_path)
    group = {"id": "m_lounge", "name": "Lounge lamps", "entities": ["light.bookshelf"], "min_percent": 10}
    glow = {"id": "m_glow", "name": "Glow", "tone": {"kelvin": 2700}, "levels": {"light.bookshelf": {"brightness": 40}}}
    assert c.put("/api/lamp-groups/m_lounge", json=group).status_code == 200
    assert c.put("/api/lamp-scenes/m_glow", json=glow).status_code == 200
    tpl = c.get("/api/templates").json()[0]
    cases = [
        ("template", "templates", {"id": tpl["id"], "name": "Mine", "chapters": []}),
        ("lamp_group", "lamp-groups", {**group, "name": "Mine", "entities": ["light.porch"]}),
        ("lamp_scene", "lamp-scenes", {**glow, "name": "Mine", "levels": {}}),
    ]
    for kind, path, body in cases:
        before = store.get(kind, body["id"])
        r = c.put(f"/api/{path}/{body['id']}", json=body, params={"storyline": "exterior"})
        assert r.status_code == 409 and "main" in r.json()["detail"], (kind, r.status_code, r.json())
        assert store.get(kind, body["id"]) == before, kind


def test_settings_are_each_storylines_own_flat_view(store, fake_ha, tmp_path):
    site, c = _site_client(store, fake_ha, tmp_path)
    mine = c.get("/api/settings", params={"storyline": "exterior"}).json()
    assert mine["default_template_id"] is None
    assert mine["sky"] == c.get("/api/settings").json()["sky"]
    mine["hold_timeout_minutes"] = 15
    assert c.put("/api/settings", json=mine, params={"storyline": "exterior"}).status_code == 200
    assert c.get("/api/settings").json()["hold_timeout_minutes"] == 60
    assert c.get("/api/settings").json()["default_template_id"] == site.main.settings().default_template_id


def test_a_light_level_another_storyline_uses_cannot_be_dropped(store, fake_ha, tmp_path):
    site, c = _site_client(store, fake_ha, tmp_path)
    s = c.get("/api/settings").json()
    s["sky"]["levels"].append({"key": "bright", "name": "Bright", "low": 600, "high": 800})  # above Sunny (300 to 500)
    assert c.put("/api/settings", json=s).status_code == 200
    chapter = {
        "id": "dusk",
        "name": "Dusk",
        "start": {"kind": "clock", "time": "17:00"},
        "variants": [{"key": "bright", "label": "Bright", "when": {"sky": ["bright"]}, "scene_ids": []}],
    }
    site.engine("exterior").store.put("template", "x_day", {"id": "x_day", "name": "Exterior day", "chapters": [chapter]})
    s["sky"]["levels"] = [lv for lv in s["sky"]["levels"] if lv["key"] != "bright"]
    r = c.put("/api/settings", json=s)  # sent as main, which has no chapter on that level
    assert r.status_code == 409 and "Dusk" in r.json()["detail"]
    assert "bright" in [lv["key"] for lv in c.get("/api/settings").json()["sky"]["levels"]]


def test_a_scene_cannot_name_another_storylines_lamp_scene(store, fake_ha, tmp_path):
    site, c = _site_client(store, fake_ha, tmp_path)
    group = {"id": "m_lounge", "name": "Lounge lamps", "entities": ["light.bookshelf"], "min_percent": 10}
    glow = {"id": "m_glow", "name": "Glow", "tone": {"kelvin": 2700}, "levels": {"light.bookshelf": {"brightness": 40}}}
    assert c.put("/api/lamp-groups/m_lounge", json=group).status_code == 200
    assert c.put("/api/lamp-scenes/m_glow", json=glow).status_code == 200
    body = {"id": "x_night", "name": "Night", "lamp_scene_ids": ["m_glow"]}
    r = c.put("/api/scenes/x_night", json=body, params={"storyline": "exterior"})
    assert r.status_code == 400 and "m_glow" in r.json()["detail"]
    assert store.get("scene", "x_night") is None


def test_days_and_plans_are_per_storyline(store, fake_ha, tmp_path):
    site, c = _site_client(store, fake_ha, tmp_path)
    plan = {"date": "2026-12-20", "notes": "ext"}
    assert c.put("/api/plans/2026-12-20", json=plan, params={"storyline": "exterior"}).status_code == 200
    assert c.get("/api/plans/2026-12-20", params={"storyline": "exterior"}).json()["notes"] == "ext"
    assert c.get("/api/plans/2026-12-20").json() is None
    assert store.get("plan", "2026-12-20") is None and store.get("plan:exterior", "2026-12-20")["notes"] == "ext"
