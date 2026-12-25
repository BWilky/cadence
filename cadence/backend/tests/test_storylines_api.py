"""The API takes the engine from an optional `storyline` query parameter: none means main. And it manages the storylines
themselves: the list, adding, changing and removing one."""

from __future__ import annotations

import asyncio
import json

import pytest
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


def test_home_assistants_entities_are_answered_in_any_storyline(store, fake_ha, tmp_path):
    """The list the pickers offer: Home Assistant's, so the same whichever storyline asks."""
    site, c = _site_client(store, fake_ha, tmp_path)
    motion = {"entity_id": "binary_sensor.motion", "name": "binary_sensor.motion", "state": "off"}
    for params in ({}, EXTERIOR):
        answer = c.get("/api/ha/entities", params=params)
        assert answer.status_code == 200 and {e["entity_id"] for e in answer.json()} == set(fake_ha.states)
        (one,) = c.get("/api/ha/entities", params={"domain": "binary_sensor", **params}).json()
        assert {key: one[key] for key in motion} == motion
        assert [e["entity_id"] for e in c.get("/api/ha/entities", params={"search": "LUX", **params}).json()] == ["sensor.lux"]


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
    assert r.status_code == 409 and "'Cadence'" in r.json()["detail"]
    assert store.get("scene", taken["id"])["name"] == taken["name"]


def test_an_id_that_is_taken_names_its_storyline_as_people_do(store, fake_ha, tmp_path):
    site, c = _site_client(store, fake_ha, tmp_path)
    store.put("storyline", "exterior", {"id": "exterior", "name": "Outside"})
    s = site.main.settings()
    s.site_name = "Example Hall"
    site.main.save_settings(s)
    assert c.put("/api/scenes/x_night", json={"id": "x_night", "name": "Night"}, params=EXTERIOR).status_code == 200
    r = c.put("/api/scenes/x_night", json={"id": "x_night", "name": "Mine"})
    assert (r.status_code, r.json()["detail"]) == (409, "'x_night' already exists in storyline 'Outside'")
    r = c.put("/api/scenes/all_off", json={"id": "all_off", "name": "Mine"}, params=EXTERIOR)
    assert (r.status_code, r.json()["detail"]) == (409, "'all_off' already exists in storyline 'Example Hall'")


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
        assert r.status_code == 409 and "'Cadence'" in r.json()["detail"], (kind, r.status_code, r.json())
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


# ----------------------------------------------------------------------------- the list, and adding, changing and removing one

EXTERIOR = {"storyline": "exterior"}
FIRST = {"id": "main", "name": "Cadence", "color": None, "order": 0, "dry_run": False}


def test_the_list_says_each_storylines_own_dry_run(store, fake_ha, tmp_path):
    site, c = _site_client(store, fake_ha, tmp_path)
    second = {"id": "exterior", "name": "Exterior", "color": None, "order": 0, "dry_run": False}
    first = {**FIRST, "name": site.main.settings().site_name}
    assert c.get("/api/storylines").json() == [first, second]
    store.put("storyline", "exterior", {**store.get("storyline", "exterior"), "color": "#336699", "order": 3, "dry_run": True})
    assert c.get("/api/storylines").json() == [first, {**second, "color": "#336699", "order": 3, "dry_run": True}]
    # The first's is the site's setting, and only its: another's own stays as it is, and the add-on's option is not shown.
    store.put("storyline", "exterior", {**store.get("storyline", "exterior"), "dry_run": False})
    site.opts.dry_run = True
    assert [s["dry_run"] for s in c.get("/api/storylines").json()] == [False, False]
    assert c.put("/api/settings", json={**c.get("/api/settings").json(), "dry_run": True}).status_code == 200
    assert [s["dry_run"] for s in c.get("/api/storylines").json()] == [True, False]


def test_a_storyline_is_added_and_starts_in_dry_run(store, fake_ha, tmp_path):
    site, c = _site_client(store, fake_ha, tmp_path)
    with c:
        r = c.post("/api/storylines", json={"name": " Car park ", "color": "#336699", "dry_run": False})
        assert r.status_code == 200
        assert r.json() == {"id": "car_park", "name": "Car park", "color": "#336699", "order": 1, "dry_run": True}
        assert c.get("/api/storylines").json()[-1] == r.json()
        assert c.post("/api/storylines", json={"name": "Chapel"}).json()["color"] is None
        assert list(site.engines) == ["main", "exterior", "car_park", "chapel"]


def test_a_storyline_that_cannot_be_added_is_refused_in_words(store, fake_ha, tmp_path):
    site, c = _site_client(store, fake_ha, tmp_path)
    with c:
        for name, said in (("  ", "A storyline needs a name"), ("exterior", 'There is already a storyline called "Exterior"')):
            r = c.post("/api/storylines", json={"name": name})
            assert (r.status_code, r.json()["detail"]) == (400, said)
        assert c.post("/api/storylines", json={}).status_code == 422
    assert list(site.engines) == ["main", "exterior"] and [d["id"] for d in store.list("storyline")] == ["exterior"]


def test_a_storyline_added_takes_a_template_and_lays_out_its_days(store, fake_ha, tmp_path):
    site, c = _site_client(store, fake_ha, tmp_path)
    with c:
        sid = c.post("/api/storylines", json={"name": "Car park"}).json()["id"]
        mine = {"storyline": sid}
        night = {"id": "night", "name": "Night", "start": {"kind": "clock", "time": "19:30"}, "variants": [{"key": "on", "label": "On"}]}
        template = {"id": "car_park_day", "name": "Car park day", "chapters": [night]}
        assert c.put("/api/templates/car_park_day", json=template, params=mine).status_code == 200
        settings = c.get("/api/settings", params=mine).json()
        assert settings["auto_source"] == "always" and settings["resend_after_minutes"] == 10
        assert c.put("/api/settings", json={**settings, "default_template_id": "car_park_day"}, params=mine).status_code == 200
        span = {"start": "2027-01-04", "end": "2027-01-05"}
        days = c.get("/api/days", params={**span, **mine}).json()
        assert [[ch["name"] for ch in d["chapters"]] for d in days] == [["Night"], ["Night"]]
        assert "Night" not in [ch["name"] for d in c.get("/api/days", params=span).json() for ch in d["chapters"]]
        assert "car_park_day" not in [t["id"] for t in c.get("/api/templates").json()]


def test_a_storyline_is_changed_by_what_is_sent(store, fake_ha, tmp_path):
    site, c = _site_client(store, fake_ha, tmp_path)
    row = c.get("/api/storylines").json()[1]
    with c:
        for sent in ({"name": "Outside"}, {"color": "#336699"}, {"dry_run": True}, {"dry_run": False}, {}, {"name": None, "color": None}):
            r = c.put("/api/storylines/exterior", json=sent)
            row = {**row, **{k: v for k, v in sent.items() if v is not None}}
            assert (r.status_code, r.json()) == (200, row), sent
            assert c.get("/api/storylines").json()[1] == row, sent
        # The first storyline's name is the site's; it has no colour and no dry run of its own.
        r = c.put("/api/storylines/main", json={"name": "Example Hall"})
        assert (r.status_code, r.json()) == (200, {**FIRST, "name": "Example Hall"})
        assert c.get("/api/settings").json()["site_name"] == "Example Hall"
        assert c.put("/api/storylines/main", json={"color": "#336699"}).status_code == 400
        assert c.put("/api/settings", json={**c.get("/api/settings").json(), "dry_run": True}).status_code == 200
        r = c.put("/api/storylines/main", json={"dry_run": False})
        assert r.status_code == 400 and "the whole site's" in r.json()["detail"]
        assert c.put("/api/storylines/main", json={"name": "Hall"}).json() == {**FIRST, "name": "Hall", "dry_run": True}
        r = c.put("/api/storylines/exterior", json={"name": "hall"})
        assert (r.status_code, r.json()["detail"]) == (400, 'There is already a storyline called "Hall"')


def test_what_a_storyline_holds_is_counted(store, fake_ha, tmp_path):
    site, c = _site_client(store, fake_ha, tmp_path)
    assert c.put("/api/scenes/x_night", json={"id": "x_night", "name": "Night"}, params=EXTERIOR).status_code == 200
    assert c.put("/api/plans/2026-12-20", json={"date": "2026-12-20"}, params=EXTERIOR).status_code == 200
    r = c.get("/api/storylines/exterior/contents")
    assert (r.status_code, r.json()) == (200, {"templates": 0, "chapters": 0, "scenes": 1, "lamp_groups": 0, "lamp_scenes": 0, "days": 1})
    r = c.get("/api/storylines/main/contents")
    assert (r.status_code, r.json()["detail"]) == (400, "The first storyline cannot be removed")


def test_a_storyline_that_could_not_be_started_is_listed_with_why_and_can_be_removed(store, fake_ha, tmp_path):
    store.put("storyline", "chapel", {"id": "chapel", "name": "Chapel", "color": "#336699", "order": 2, "settings": {"rules": 5}})
    store.put("storyline", "foo", {"id": "bar", "name": "Bar"})  # not a storyline: not listed
    site, c = _site_client(store, fake_ha, tmp_path)
    row = {"id": "chapel", "name": "Chapel", "color": "#336699", "order": 2, "dry_run": False}
    with c:
        listed = c.get("/api/storylines").json()
        assert [s["id"] for s in listed] == ["main", "exterior", "chapel"] and not any("problem" in s for s in listed[:2])
        assert listed[2] == {**row, "problem": site.skipped["chapel"]} and "rules" in listed[2]["problem"]
        assert c.get("/api/storylines/chapel/contents").json()["templates"] == 0
        assert c.get("/api/templates", params={"storyline": "chapel"}).status_code == 404  # it does not run
        assert c.delete("/api/storylines/chapel").json() == {"deleted": True}
        assert [s["id"] for s in c.get("/api/storylines").json()] == ["main", "exterior"]
        assert c.delete("/api/storylines/foo").status_code == 404


def test_a_colour_and_a_name_are_checked_in_words(store, fake_ha, tmp_path):
    site, c = _site_client(store, fake_ha, tmp_path)
    colour, name = (400, "A colour looks like #7fb1d6"), (400, "A name can be at most 60 characters")

    def answer(r) -> tuple:
        return r.status_code, r.json()["detail"]

    with c:
        assert answer(c.post("/api/storylines", json={"name": "Chapel", "color": "teal"})) == colour
        assert answer(c.post("/api/storylines", json={"name": "x" * 61})) == name
        assert answer(c.put("/api/storylines/exterior", json={"color": "#369"})) == colour
        assert answer(c.put("/api/storylines/exterior", json={"name": "x" * 61})) == name
        assert c.post("/api/storylines", json={"name": "Chapel", "color": ""}).json()["color"] is None
        assert c.put("/api/storylines/exterior", json={"color": "#336699"}).json()["color"] == "#336699"
        assert c.put("/api/storylines/exterior", json={"color": None}).json()["color"] == "#336699"  # left as it is
        assert c.put("/api/storylines/exterior", json={"color": ""}).json()["color"] is None  # taken away
        assert [s["color"] for s in c.get("/api/storylines").json()] == [None, None, None]


def test_a_stored_storyline_that_does_not_read_is_no_refusal(store, fake_ha, tmp_path):
    """Its document was broken while Cadence ran: a fault, not something the person asked wrongly."""
    site, _ = _site_client(store, fake_ha, tmp_path)
    app = FastAPI()
    app.include_router(routes.build_router(site))
    store.put("storyline", "exterior", {"id": "exterior", "name": "Exterior", "order": "soon"})
    r = TestClient(app, raise_server_exceptions=False).put("/api/storylines/exterior", json={"color": "#336699"})
    assert r.status_code == 500 and "validation" not in r.text


def test_a_removed_storyline_is_unknown_to_every_route(store, fake_ha, tmp_path):
    site, c = _site_client(store, fake_ha, tmp_path)
    with c:
        assert c.put("/api/scenes/x_night", json={"id": "x_night", "name": "Night"}, params=EXTERIOR).status_code == 200
        r = c.delete("/api/storylines/exterior")
        assert (r.status_code, r.json()) == (200, {"deleted": True})
        assert [s["id"] for s in c.get("/api/storylines").json()] == ["main"]
        assert store.get("scene", "x_night") is None
        unknown = (404, {"detail": "unknown storyline 'exterior'"})
        asked = 0
        for router in (routes.build_router(site), lamps.build_lamp_router(site)):
            for route in router.routes:
                for method in route.methods:
                    r = c.request(method, route.path, params=EXTERIOR)
                    assert (r.status_code, r.json()) == unknown, (method, route.path)
                    asked += 1
        assert asked > 50
        for method, path in (("PUT", ""), ("DELETE", ""), ("GET", "/contents")):  # and by its place in the address
            r = c.request(method, f"/api/storylines/exterior{path}", json={} if method == "PUT" else None)
            assert (r.status_code, r.json()) == unknown, method


def test_the_first_storyline_cannot_be_removed(store, fake_ha, tmp_path):
    site, c = _site_client(store, fake_ha, tmp_path)
    r = c.delete("/api/storylines/main")
    assert (r.status_code, r.json()["detail"]) == (400, "The first storyline cannot be removed")
    assert list(site.engines) == ["main", "exterior"] and c.get("/api/templates").json()


def test_a_server_of_one_engine_does_not_manage_storylines(engine):
    app = FastAPI()
    app.include_router(routes.build_router(engine))
    c = TestClient(app)
    engine.store.put("settings", "main", {**engine.settings().model_dump(), "dry_run": True})
    assert c.get("/api/storylines").json() == [{**FIRST, "name": engine.settings().site_name, "dry_run": True}]
    for method, path, body in (
        ("POST", "", {"name": "Exterior"}),
        ("PUT", "/main", {"name": "Example Hall"}),
        ("GET", "/main/contents", None),
        ("DELETE", "/main", None),
    ):
        r = c.request(method, f"/api/storylines{path}", json=body)
        assert (r.status_code, r.json()["detail"]) == (400, "This server runs one storyline"), method
    assert engine.store.base.list("storyline") == []


# ----------------------------------------------------------------------------- the log, the seeds and the outage setting


def test_the_log_can_be_one_storylines(store, fake_ha, tmp_path):
    site, c = _site_client(store, fake_ha, tmp_path)
    for n in range(4):  # taken in turns, so that a page of either's must pass over the other's
        site.main._log("info", "system", f"first {n}")
        site.engine("exterior")._log("info", "system", f"exterior {n}")

    def said(**params) -> list[str]:
        r = c.get("/api/log", params=params)
        assert r.status_code == 200
        return [row["message"] for row in r.json()]

    mine = c.get("/api/log", params={"only": True, **EXTERIOR}).json()
    assert [row["message"] for row in mine] == ["exterior 3", "exterior 2", "exterior 1", "exterior 0"]
    assert {row["storyline"] for row in mine} == {"exterior"}
    # `limit` and `before` count that storyline's lines.
    assert said(only=True, limit=2, **EXTERIOR) == ["exterior 3", "exterior 2"]
    assert said(only=True, limit=2, before=mine[1]["seq"], **EXTERIOR) == ["exterior 1", "exterior 0"]
    first = c.get("/api/log", params={"only": True, "limit": 3}).json()
    assert [row["message"] for row in first] == ["first 3", "first 2", "first 1"]
    assert not any("storyline" in row for row in first)
    assert said(only=True, limit=1, before=first[-1]["seq"], storyline="main") == ["first 0"]
    # Without `only` it is the whole site's, whichever storyline is named.
    whole = ["exterior 3", "first 3", "exterior 2", "first 2"]
    assert said(limit=4) == said(limit=4, **EXTERIOR) == said(limit=4, only=False, **EXTERIOR) == whole
    # The first's lines include the site's own; what a removed storyline wrote is only in the whole site's.
    with c:
        assert c.delete("/api/storylines/exterior").status_code == 200
    assert said(only=True, limit=2) == ['Storyline "Exterior" removed', "first 3"]
    assert said(limit=3) == ['Storyline "Exterior" removed', "exterior 3", "first 3"]


def test_the_starter_set_up_is_for_the_first_storyline(store, fake_ha, tmp_path):
    site, c = _site_client(store, fake_ha, tmp_path)
    before = store._conn.execute("SELECT kind, id, body FROM docs ORDER BY kind, id").fetchall()
    r = c.post("/api/seeds/import", json={"name": "starter", "replace": True}, params=EXTERIOR)
    assert (r.status_code, r.json()["detail"]) == (400, "The starter set-up is for the first storyline")
    assert [tuple(d) for d in store._conn.execute("SELECT kind, id, body FROM docs ORDER BY kind, id")] == [tuple(d) for d in before]
    assert c.post("/api/seeds/import", json={"name": "starter", "replace": True}).status_code == 200


@pytest.mark.parametrize("params", [{}, EXTERIOR])
def test_an_old_page_keeps_when_the_look_is_sent_again(store, fake_ha, tmp_path, params):
    site, c = _site_client(store, fake_ha, tmp_path)
    other = EXTERIOR if not params else {}

    def stored(who=params):
        return c.get("/api/settings", params=who).json()["resend_after_minutes"]

    body = c.get("/api/settings", params=params).json()
    assert body["resend_after_minutes"] is None
    r = c.put("/api/settings", json={**body, "resend_after_minutes": 12.5}, params=params)
    assert r.status_code == 200 and r.json()["resend_after_minutes"] == stored() == 12.5
    assert stored(other) is None  # each storyline's own
    old = {k: v for k, v in body.items() if k != "resend_after_minutes"}
    r = c.put("/api/settings", json={**old, "hold_timeout_minutes": 15}, params=params)
    assert r.status_code == 200 and r.json()["resend_after_minutes"] == stored() == 12.5
    assert c.get("/api/settings", params=params).json()["hold_timeout_minutes"] == 15
    r = c.put("/api/settings", json={**body, "resend_after_minutes": None}, params=params)
    assert r.status_code == 200 and stored() is None


@pytest.mark.parametrize("params", [{}, EXTERIOR])
def test_an_old_page_keeps_whether_the_lights_left_alone_are_set_right(store, fake_ha, tmp_path, params):
    site, c = _site_client(store, fake_ha, tmp_path)
    other = EXTERIOR if not params else {}

    def stored(who=params):
        return c.get("/api/settings", params=who).json()["resend_left_alone"]

    body = c.get("/api/settings", params=params).json()
    assert body["resend_left_alone"] is False and stored(other) is False
    r = c.put("/api/settings", json={**body, "resend_left_alone": True}, params=params)
    assert r.status_code == 200 and r.json()["resend_left_alone"] is stored() is True
    assert stored(other) is False  # each storyline's own
    old = {k: v for k, v in body.items() if k != "resend_left_alone"}  # a page of 0.27.0 sends the minutes and not this
    r = c.put("/api/settings", json={**old, "resend_after_minutes": 20}, params=params)
    assert r.status_code == 200 and r.json()["resend_left_alone"] is stored() is True
    assert c.get("/api/settings", params=params).json()["resend_after_minutes"] == 20
    r = c.put("/api/settings", json=body, params=params)
    assert r.status_code == 200 and stored() is False


@pytest.mark.parametrize("sent", ["0.99", "0", "-5", "NaN", "Infinity", "-Infinity", "1e999"])
def test_an_outage_shorter_than_a_minute_is_refused(store, fake_ha, tmp_path, sent):
    site, c = _site_client(store, fake_ha, tmp_path)
    body = {**c.get("/api/settings").json(), "resend_after_minutes": 1}
    assert c.put("/api/settings", json=body).status_code == 200  # a minute is the least
    text = json.dumps({**body, "site_name": "Example Hall", "resend_after_minutes": "@"}).replace('"@"', sent)
    r = c.put("/api/settings", content=text, headers={"content-type": "application/json"})
    assert (r.status_code, r.json()["detail"]) == (422, "Send the look again after an outage: 1 minute or more, or empty for never")
    assert c.get("/api/settings").json() == body  # nothing of the save was kept


# ----------------------------------------------------------------------------- the first status of a storyline
def _status_route(served):
    return next(r.endpoint for r in routes.build_router(served).routes if isinstance(r, APIRoute) and r.path == "/api/status")


@pytest.mark.parametrize("looked", [False, True])
async def test_the_first_status_waits_for_the_pass_under_way(store, fake_ha, tmp_path, looked):
    """A page opened on a storyline just added asks for its status before anything has looked at it: it is worked out under
    the site's lock, never beside a pass, and not a second time when that pass has just done it (`looked`)."""
    site, _ = _site_client(store, fake_ha, tmp_path)
    ext, ticks = site.engine("exterior"), []
    tick = ext.tick

    async def counted() -> None:
        ticks.append(site._lock.locked())
        await tick()

    ext.tick = counted  # type: ignore[method-assign]
    async with site._lock:  # a pass is under way
        asked = asyncio.create_task(_status_route(site)(engine=ext))
        await asyncio.sleep(0.01)
        assert ticks == [] and not asked.done()
        if looked:
            await ext.tick()
    assert (await asked) == ext.last_status.model_dump() and ticks == [True]
    assert not site._lock.locked()


def test_a_bare_engine_answers_its_first_status(engine):
    app = FastAPI()
    app.include_router(routes.build_router(engine))
    assert engine.last_status is None
    assert TestClient(app).get("/api/status").json()["now"] == engine.last_status.now
