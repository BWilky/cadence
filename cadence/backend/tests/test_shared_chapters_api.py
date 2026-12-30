"""The web API for shared chapters: the chapter list, template and day saves that keep chapters shared, and the
preview of a template that is not saved yet."""

from __future__ import annotations

import copy
from datetime import date, datetime, timedelta

import httpx
import pytest
from fastapi import FastAPI

from cadence.api import routes
from cadence.chapters import MISSING_NAME, PLACE_FIELDS
from cadence.models import ChapterDef, ChapterMusic, MusicAction, SensorGroup, Template, Variant

from .test_engine import TZ, _configure, _freeze
from .test_storylines_api import _site_client

DEFAULT_LOOK = {"key": "default", "label": "Default", "when": {}, "scene_ids": ["day_sunny"], "note": ""}
RELOAD = "This page is from before chapters were shared. Reload it, then change the chapter on the Chapters page."


def _def(id_: str = "c1", name: str = "Morning", **kw) -> dict:
    kw.setdefault("variants", [Variant(**DEFAULT_LOOK)])
    return ChapterDef(id=id_, name=name, **kw).model_dump()


def _place(id_: str, ref: str, time: str = "08:00") -> dict:
    return {"id": id_, "ref": ref, "enabled": True, "start": {"kind": "clock", "time": time}, "hold": None}


def _inline(id_: str, name: str, time: str = "08:00", **kw) -> dict:
    return {"id": id_, "name": name, "start": {"kind": "clock", "time": time}, "variants": [DEFAULT_LOOK], **kw}


def _template(id_: str, name: str, *chapters: dict) -> dict:
    return {"id": id_, "name": name, "chapters": list(chapters)}


def _today(site) -> date:
    return site.main.now().date()


# ----------------------------------------------------------------------------- the chapter list


def test_chapter_crud(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    body = _def()
    r = c.put("/api/chapters/c1", json=body)
    assert r.status_code == 200 and r.json() == body
    assert [d["id"] for d in c.get("/api/chapters").json()] == ["c1"]
    assert c.put("/api/chapters/c1", json={**body, "fade_minutes": 15}).status_code == 200
    assert c.get("/api/chapters").json()[0]["fade_minutes"] == 15
    assert c.delete("/api/chapters/c1").json() == {"deleted": True}
    assert c.get("/api/chapters").json() == []

    r = c.put("/api/chapters/c2", json=body)
    assert r.status_code == 400 and r.json()["detail"] == "id mismatch"
    assert c.put("/api/chapters/Has Space", json={**body, "id": "Has Space"}).status_code == 422
    assert c.get("/api/chapters").json() == []


# ----------------------------------------------------------------------------- template and day saves


def test_a_template_save_stores_only_the_place(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def(fade_minutes=20))
    logged = len(store.recent_log())
    r = c.put("/api/templates/t1", json=_template("t1", "Quiet day", _place("a", "c1")))
    assert r.status_code == 200
    assert len(store.recent_log()) == logged  # nothing promoted, nothing said
    got = r.json()["chapters"][0]
    assert (got["id"], got["ref"], got["name"], got["fade_minutes"]) == ("a", "c1", "Morning", 20)
    assert got["variants"] == _def()["variants"]
    stored = store.get("template", "t1")["chapters"][0]
    assert set(stored) == set(PLACE_FIELDS)
    assert (stored["id"], stored["ref"], stored["enabled"], stored["start"]["time"], stored["hold"]) == ("a", "c1", True, "08:00", None)


def test_unknown_chapter_is_refused(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    r = c.put("/api/templates/t1", json=_template("t1", "Quiet day", _place("a", "nope")))
    assert r.status_code == 400 and r.json()["detail"] == "unknown chapter: nope"
    assert store.get("template", "t1") is None


def test_old_page_cannot_change_a_shared_chapter_through_a_template(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def())
    c.put("/api/templates/t1", json=_template("t1", "Quiet day", _place("a", "c1")))
    page = next(t for t in c.get("/api/templates").json() if t["id"] == "t1")
    stored_chapter, stored_template = copy.deepcopy(store.get("chapter", "c1")), copy.deepcopy(store.get("template", "t1"))

    changed = copy.deepcopy(page)
    changed["chapters"][0]["variants"][0]["scene_ids"] = ["day_cloudy"]
    r = c.put("/api/templates/t1", json=changed)
    assert r.status_code == 409 and r.json()["detail"] == RELOAD
    assert store.get("chapter", "c1") == stored_chapter
    assert store.get("template", "t1") == stored_template

    r = c.put("/api/templates/t1", json=page)
    assert r.status_code == 200 and r.json() == page


def test_an_inline_chapter_becomes_a_shared_one_on_save(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    r = c.put("/api/templates/t1", json=_template("t1", "Quiet day", _inline("am", "Daytime", fade_minutes=20)))
    assert r.status_code == 200
    ref = r.json()["chapters"][0]["ref"]
    assert ref and r.json()["chapters"][0]["name"] == "Daytime"
    assert [d["id"] for d in c.get("/api/chapters").json()] == [ref]
    assert store.get("template", "t1")["chapters"][0]["ref"] == ref

    r = c.put("/api/templates/t2", json=_template("t2", "Busy day", _inline("pm", "Daytime", "13:00", fade_minutes=20)))
    assert r.status_code == 200 and r.json()["chapters"][0]["ref"] == ref
    assert len(c.get("/api/chapters").json()) == 1


def test_plan_save_follows_the_same_rules(store, fake_ha, tmp_path):
    site, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def())
    day = (_today(site) + timedelta(days=3)).isoformat()
    place = {"id": "own_1", "ref": "c1", "enabled": True, "start": {"kind": "clock", "time": "08:00"}}
    r = c.put(f"/api/plans/{day}", json={"date": day, "chapters": [place]})
    assert r.status_code == 200 and r.json()["chapters"][0]["name"] == "Morning"
    assert set(store.get("plan", day)["chapters"][0]) <= set(PLACE_FIELDS)

    r = c.put(f"/api/plans/{day}", json={"date": day, "chapters": [{**place, "ref": "nope"}]})
    assert r.status_code == 400 and r.json()["detail"] == "unknown chapter: nope"
    assert store.get("plan", day)["chapters"][0]["ref"] == "c1"

    # a different chapter with the same name as c1: shared under a name that says which day it came from
    r = c.put(f"/api/plans/{day}", json={"date": day, "chapters": [_inline("own_2", "Morning", fade_minutes=5)]})
    assert r.status_code == 200
    got = r.json()["chapters"][0]
    assert got["ref"] and got["ref"] != "c1" and got["name"] == f"Morning ({day})"
    said = f"Two different chapters were both called 'Morning': the one in {day} is now 'Morning ({day})'"
    assert said in [e["message"] for e in store.recent_log()]
    assert store.get("plan", day)["chapters"][0]["ref"] == got["ref"]


def test_a_place_can_change_its_chapter(store, fake_ha, tmp_path):
    site, c = _site_client(store, fake_ha, tmp_path)
    music = ChapterMusic(plays=[MusicAction(kind="play", entity_id="media_player.bar")])
    c.put("/api/chapters/c1", json=_def(music=music, pace={"stay_minutes": 60, "quiet_end_minutes": 10}))
    c.put("/api/chapters/c2", json=_def("c2", "Evening"))
    assert c.put("/api/templates/t1", json=_template("t1", "Quiet day", _place("a", "c1"))).status_code == 200
    r = c.put("/api/templates/t1", json=_template("t1", "Quiet day", _place("a", "c2")))
    assert r.status_code == 200 and r.json()["chapters"][0]["name"] == "Evening"
    assert store.get("template", "t1")["chapters"][0]["ref"] == "c2"

    day = (_today(site) + timedelta(days=3)).isoformat()
    assert c.put(f"/api/plans/{day}", json={"date": day, "chapters": [_place("own_1", "c1")]}).status_code == 200
    r = c.put(f"/api/plans/{day}", json={"date": day, "chapters": [_place("own_1", "c2")]})
    assert r.status_code == 200 and r.json()["chapters"][0]["name"] == "Evening"
    assert store.get("plan", day)["chapters"][0]["ref"] == "c2"


# ----------------------------------------------------------------------------- deleting a chapter


def test_delete_refused_while_used(store, fake_ha, tmp_path):
    site, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def())
    c.put("/api/templates/t1", json=_template("t1", "Quiet day", _place("a", "c1")))
    r = c.delete("/api/chapters/c1")
    assert r.status_code == 409 and r.json()["detail"] == "chapter is used by template(s): Quiet day"

    tomorrow = (_today(site) + timedelta(days=1)).isoformat()
    assert c.put(f"/api/plans/{tomorrow}", json={"date": tomorrow, "chapters": [_place("own_1", "c1")]}).status_code == 200
    r = c.delete("/api/chapters/c1")
    assert r.status_code == 409
    assert r.json()["detail"] == f"chapter is used by template(s): Quiet day; chapter is used on: {tomorrow}"

    assert c.delete("/api/templates/t1").json() == {"deleted": True}
    r = c.delete("/api/chapters/c1")
    assert r.status_code == 409 and r.json()["detail"] == f"chapter is used on: {tomorrow}"
    assert store.get("chapter", "c1") is not None


def test_delete_allowed_when_only_old_days_use_it(store, fake_ha, tmp_path):
    site, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def())
    old = (_today(site) - timedelta(days=30)).isoformat()
    assert c.put(f"/api/plans/{old}", json={"date": old, "chapters": [_place("own_1", "c1")]}).status_code == 200
    r = c.delete("/api/chapters/c1")
    assert r.status_code == 200 and r.json() == {"deleted": True}
    assert c.get(f"/api/plans/{old}").json()["chapters"][0]["name"] == MISSING_NAME


def test_an_old_day_whose_chapter_is_gone_can_still_be_saved(store, fake_ha, tmp_path):
    site, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def())
    old = (_today(site) - timedelta(days=30)).isoformat()
    assert c.put(f"/api/plans/{old}", json={"date": old, "chapters": [_place("own_1", "c1")]}).status_code == 200
    assert c.delete("/api/chapters/c1").status_code == 200

    plan = c.get(f"/api/plans/{old}").json()
    assert plan["chapters"][0]["name"] == MISSING_NAME
    r = c.put(f"/api/plans/{old}", json=plan)
    assert r.status_code == 200 and r.json() == plan
    plan["notes"] = "Closed early"
    assert c.put(f"/api/plans/{old}", json=plan).status_code == 200
    assert store.get("plan", old)["notes"] == "Closed early"
    assert store.get("plan", old)["chapters"][0]["ref"] == "c1"

    added = {**plan, "chapters": plan["chapters"] + [_place("own_2", "gone", "12:00")]}
    r = c.put(f"/api/plans/{old}", json=added)
    assert r.status_code == 400 and r.json()["detail"] == "unknown chapter: gone"
    moved = {**plan, "chapters": [{**plan["chapters"][0], "ref": "gone"}]}  # the same place, a chapter new to it
    assert c.put(f"/api/plans/{old}", json=moved).status_code == 400


# ----------------------------------------------------------------------------- storylines, scenes, light levels


def test_chapters_belong_to_a_storyline(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    ext = {"storyline": "exterior"}
    assert c.put("/api/chapters/c_ext", json=_def("c_ext", "Porch glow"), params=ext).status_code == 200
    assert [d["id"] for d in c.get("/api/chapters", params=ext).json()] == ["c_ext"]
    assert "c_ext" not in [d["id"] for d in c.get("/api/chapters").json()]

    r = c.put("/api/templates/t1", json=_template("t1", "Quiet day", _place("a", "c_ext")))
    assert r.status_code == 400 and r.json()["detail"] == "unknown chapter: c_ext"

    r = c.put("/api/chapters/c_ext", json=_def("c_ext", "Mine"))
    assert r.status_code == 409 and "Exterior" in r.json()["detail"]
    assert store.get("chapter", "c_ext")["name"] == "Porch glow"


def test_scene_delete_sees_chapters(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    assert c.put("/api/scenes/lonely", json={"id": "lonely", "name": "Lonely"}).status_code == 200
    look = {**DEFAULT_LOOK, "scene_ids": ["lonely"]}
    c.put("/api/chapters/c1", json=_def(variants=[Variant(**look)]))
    r = c.delete("/api/scenes/lonely")
    assert r.status_code == 409 and r.json()["detail"] == "scene is used by chapter(s): Morning"
    assert store.get("scene", "lonely") is not None


def test_light_level_in_use_by_a_shared_chapter_cannot_be_removed(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    s = c.get("/api/settings").json()
    before = copy.deepcopy(s)
    s["sky"]["levels"].append({"key": "bright", "name": "Bright", "low": 600, "high": 800})  # above Sunny (300 to 500)
    assert c.put("/api/settings", json=s).status_code == 200
    look = {"key": "bright", "label": "Bright", "when": {"sky": ["bright"]}, "scene_ids": []}
    c.put("/api/chapters/dusk", json=_def("dusk", "Dusk", variants=[Variant(**look)]))  # used by no template
    r = c.put("/api/settings", json=before)
    assert r.status_code == 409 and r.json()["detail"] == "light level is used by chapter(s): Dusk"
    assert "bright" in [lv["key"] for lv in c.get("/api/settings").json()["sky"]["levels"]]


# ----------------------------------------------------------------------------- the running day


def _app_client(engine) -> httpx.AsyncClient:
    """An async client on an app serving `engine`, so requests share the engine's event loop."""
    app = FastAPI()
    app.include_router(routes.build_router(engine))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


def _share_daytime(engine) -> dict:
    """The starter's Daytime chapter made the shared chapter `c1`, which the starter template uses. Returns it."""
    t = Template(**engine.store.get("template", "standard_day"))
    doc = t.model_dump()
    i = next(n for n, ch in enumerate(doc["chapters"]) if ch["id"] == "daytime_am")
    shared = ChapterDef(**{**doc["chapters"][i], "id": "c1"}).model_dump()
    engine.store.put("chapter", "c1", shared)
    doc["chapters"][i] = {**{f: doc["chapters"][i][f] for f in PLACE_FIELDS if f != "ref"}, "ref": "c1"}
    engine.store.put("template", "standard_day", doc)
    return shared


async def test_saving_a_chapter_reaches_the_running_day(engine, fake_ha):
    _configure(engine, fake_ha)
    shared = _share_daytime(engine)
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))  # Daytime (08:30), lux 500: the sunny look
    await engine.tick()
    assert engine.last_status.chapter["name"] == "Daytime" and engine.last_status.variant["key"] == "sunny"
    assert ("scene", "turn_on", {"entity_id": "scene.day_sunny"}, None) in fake_ha.calls
    n = len(fake_ha.calls)

    edited = copy.deepcopy(shared)
    next(v for v in edited["variants"] if v["key"] == "sunny")["scene_ids"] = ["evening_dark"]
    async with _app_client(engine) as c:
        assert (await c.put("/api/chapters/c1", json=edited)).status_code == 200
        _freeze(engine, datetime(2026, 9, 22, 9, 5, tzinfo=TZ))
        await engine.tick()
        # As for the same edit on a template whose chapters are written out in full: the engine sends a look again
        # only when the chapter or the look changes, so the next tick sends nothing, and the running chapter now
        # holds the new scene.
        assert not [call for call in fake_ha.calls[n:] if call[:2] == ("scene", "turn_on")]
        running = next(r for r in engine.last_status.timeline if r.chapter_id == "daytime_am")
        assert running.ref == "c1"
        assert next(v for v in running.variants if v["key"] == "sunny")["scene_ids"] == ["evening_dark"]
        # The next time the look is applied, it is the new scene that goes out.
        r = await c.post("/api/engine/apply", json={"chapter_id": "daytime_am", "variant_key": "sunny"})
        assert r.status_code == 200
    assert ("scene", "turn_on", {"entity_id": "scene.evening"}, None) in fake_ha.calls[n:]


# ----------------------------------------------------------------------------- the preview


def test_preview_resolves_a_draft_template(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    s = c.get("/api/settings").json()
    s["sensor_groups"] = [{"id": "lounge", "name": "Lounge", "entities": ["binary_sensor.a", "binary_sensor.b"]}]
    assert c.put("/api/settings", json=s).status_code == 200
    music = ChapterMusic(plays=[MusicAction(kind="play", entity_id="media_player.bar")])
    c.put("/api/chapters/c1", json=_def(music=music))
    c.put("/api/chapters/c2", json=_def("c2", "Nightlight"))
    templates = c.get("/api/templates").json()
    asleep = {"id": "b", "ref": "c2", "enabled": True, "start": {"kind": "asleep", "earliest": "21:00", "latest": "01:00"}}
    held = {**_place("a", "c1"), "hold": {"entity_id": "group:lounge", "while_state": "on", "latest": "01:30"}}
    draft = _template("draft", "Draft", asleep, held)

    r = c.post("/api/templates/preview", json={"template": draft, "day": "2026-09-22"})
    assert r.status_code == 200
    got = r.json()
    assert got["date"] == "2026-09-22"
    assert got["sunrise"] and got["sunset"]
    first, second = got["chapters"]
    assert (first["chapter_id"], first["ref"], first["name"]) == ("a", "c1", "Morning")
    assert first["start"].startswith("2026-09-22T08:00")
    assert first["music"]
    assert first["hold"]["label"] == "Lounge (group)"
    assert (second["chapter_id"], second["ref"], second["name"]) == ("b", "c2", "Nightlight")
    assert second["pending_condition"] is True and second["start"] is None
    assert second["latest"].startswith("2026-09-23T01:00")
    assert second["music"] == []

    assert c.get("/api/templates").json() == templates
    assert store.get("template", "draft") is None


def test_a_sensor_has_one_name_in_a_preview_and_on_the_day(store, fake_ha, tmp_path):
    """The sensor a chapter waits for, and the one it is held by: a group by its name, wherever a day is drawn."""
    site, c = _site_client(store, fake_ha, tmp_path)
    s = site.main.settings()
    s.sensor_groups = [SensorGroup(id="lounge", name="Lounge", entities=["binary_sensor.motion"])]
    s.default_template_id = "waits"
    site.main.save_settings(s)
    c.put("/api/chapters/c1", json=_def())
    start = {"kind": "sensor", "entity_id": "group:lounge", "to_state": "on", "earliest": "08:00"}
    template = _template("waits", "Waits", {**_place("a", "c1"), "start": start, "hold": {"entity_id": "group:lounge", "while_state": "on"}})
    assert c.put("/api/templates/waits", json=template).status_code == 200
    preview = c.post("/api/templates/preview", json={"template": template, "day": "2026-09-22"}).json()["chapters"]
    (day,) = c.get("/api/days", params={"start": "2026-09-22", "end": "2026-09-22"}).json()
    for (row,) in (preview, day["chapters"]):
        assert (row["start_entity"], row["hold"]["label"]) == ("Lounge (group)", "Lounge (group)")


def test_the_preview_carries_the_default_and_the_ends(store, fake_ha, tmp_path):
    """The default a draft names is read from the storyline's chapters as the engine reads it; one that does not exist is
    no default, with no error; the rows carry their ends; nothing is written or said."""
    _, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def())
    c.put("/api/chapters/c2", json=_def("c2", "Nightlight", color="#112233"))
    ended = {**_place("a", "c1"), "end": {"kind": "clock", "time": "12:00"}}
    door = {"kind": "sensor", "entity_id": "binary_sensor.door", "to_state": "off", "earliest": "21:00", "latest": "23:00"}
    waiting = {**_place("b", "c1", "18:00"), "end": door}
    draft = {**_template("draft", "Draft", ended, waiting, _place("c", "c1", "07:00")), "default_chapter": "c2"}
    templates = c.get("/api/templates").json()
    logged = len(store.recent_log())

    got = c.post("/api/templates/preview", json={"template": draft, "day": "2026-09-22"}).json()
    assert got["beneath"] == {"id": "c2", "name": "Nightlight", "color": "#112233"}
    rows = {r["chapter_id"]: r for r in got["chapters"]}
    assert rows["a"]["end"].startswith("2026-09-22T12:00") and (rows["a"]["end_pending"], rows["a"]["end_kind"]) == (False, "clock")
    assert (rows["b"]["end"], rows["b"]["end_pending"], rows["b"]["end_kind"]) == (None, True, "sensor")
    assert rows["b"]["end_latest"].startswith("2026-09-22T23:00")
    assert (rows["c"]["end"], rows["c"]["end_pending"]) == (None, False)

    r = c.post("/api/templates/preview", json={"template": {**draft, "default_chapter": "gone"}, "day": "2026-09-22"})
    assert r.status_code == 200 and r.json()["beneath"] is None
    assert c.post("/api/templates/preview", json={"template": _template("d", "D", ended)}).json()["beneath"] is None
    assert len(store.recent_log()) == logged  # nothing said
    assert c.get("/api/templates").json() == templates and store.get("template", "draft") is None


def test_preview_day_defaults_to_today(store, fake_ha, tmp_path):
    site, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def())
    r = c.post("/api/templates/preview", json={"template": _template("draft", "Draft", _place("a", "c1"))})
    assert r.status_code == 200 and r.json()["date"] == _today(site).isoformat()
    assert c.post("/api/templates/preview", json={"template": _template("d", "D"), "day": "soon"}).status_code == 400


# ----------------------------------------------------------------------------- seeds


def test_seed_import_shares_its_chapters(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    assert c.post("/api/seeds/import", json={"name": "starter", "replace": True}).status_code == 200
    templates = store.list("template")
    assert templates
    for t in templates:
        assert t["chapters"] and all(ch.get("ref") for ch in t["chapters"]), t["id"]
    assert c.get("/api/chapters").json()


# ----------------------------------------------------------------------------- a page left open since before the upgrade


def _coffee(doc: dict) -> dict:
    return next(ch for ch in doc["chapters"] if ch["id"] == "coffee")


def test_a_page_from_before_the_upgrade_cannot_change_a_look(store, fake_ha, tmp_path):
    site, c = _site_client(store, fake_ha, tmp_path)
    old_page = copy.deepcopy(store.get("template", "standard_day"))  # what a page loaded before the upgrade holds
    site.share_chapters()
    chapters, template = c.get("/api/chapters").json(), copy.deepcopy(store.get("template", "standard_day"))

    _coffee(old_page)["variants"][0]["scene_ids"] = ["day_sunny"]
    r = c.put("/api/templates/standard_day", json=old_page)
    assert r.status_code == 409 and r.json()["detail"] == RELOAD
    assert c.get("/api/chapters").json() == chapters
    assert store.get("template", "standard_day") == template


def test_a_page_from_before_the_upgrade_cannot_pin_a_template_to_old_content(store, fake_ha, tmp_path):
    site, c = _site_client(store, fake_ha, tmp_path)
    old_page = copy.deepcopy(store.get("template", "standard_day"))
    site.share_chapters()
    coffee = next(d for d in c.get("/api/chapters").json() if d["id"] == "coffee")
    assert c.put("/api/chapters/coffee", json={**coffee, "fade_minutes": 45}).status_code == 200  # edited on another device
    chapters = c.get("/api/chapters").json()

    old_page["description"] = "typed on the old page"
    r = c.put("/api/templates/standard_day", json=old_page)
    assert r.status_code == 409 and r.json()["detail"] == RELOAD
    assert c.get("/api/chapters").json() == chapters
    page = next(t for t in c.get("/api/templates").json() if t["id"] == "standard_day")
    assert (_coffee(page)["ref"], _coffee(page)["fade_minutes"]) == ("coffee", 45)
    assert page["description"] != "typed on the old page"


def test_a_day_page_from_before_the_upgrade_is_told_to_reload(store, fake_ha, tmp_path):
    site, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def())
    day = (_today(site) + timedelta(days=3)).isoformat()
    assert c.put(f"/api/plans/{day}", json={"date": day, "chapters": [_place("own_1", "c1")]}).status_code == 200
    stored = copy.deepcopy(store.get("plan", day))

    whole = {k: v for k, v in c.get(f"/api/plans/{day}").json()["chapters"][0].items() if k != "ref"}
    r = c.put(f"/api/plans/{day}", json={"date": day, "chapters": [whole]})
    assert r.status_code == 409 and r.json()["detail"] == RELOAD
    assert store.get("plan", day) == stored
    assert [d["id"] for d in c.get("/api/chapters").json()] == ["c1"]


def test_a_new_whole_chapter_beside_shared_ones_is_still_shared(store, fake_ha, tmp_path):
    site, c = _site_client(store, fake_ha, tmp_path)
    site.share_chapters()
    page = next(t for t in c.get("/api/templates").json() if t["id"] == "standard_day")
    page["chapters"].append(_inline("brunch", "Brunch", "10:30", fade_minutes=10))
    r = c.put("/api/templates/standard_day", json=page)
    assert r.status_code == 200
    brunch = next(ch for ch in r.json()["chapters"] if ch["id"] == "brunch")
    assert brunch["ref"] and brunch["name"] == "Brunch"
    assert brunch["ref"] in [d["id"] for d in c.get("/api/chapters").json()]
    assert next(ch for ch in store.get("template", "standard_day")["chapters"] if ch["id"] == "brunch")["ref"] == brunch["ref"]


# ----------------------------------------------------------------------------- an old day keeps its copy


def test_an_old_day_keeps_its_own_copy_when_saved(store, fake_ha, tmp_path):
    site, c = _site_client(store, fake_ha, tmp_path)
    old = (_today(site) - timedelta(days=21)).isoformat()
    own = copy.deepcopy(store.get("template", "standard_day")["chapters"][:3])
    own[1]["fade_minutes"] = 7
    store.put("plan", old, {"date": old, "chapters": own})
    site.share_chapters()
    before = c.get("/api/chapters").json()

    plan = c.get(f"/api/plans/{old}").json()
    plan["notes"] = "a note"
    r = c.put(f"/api/plans/{old}", json=plan)
    assert r.status_code == 200
    assert c.get("/api/chapters").json() == before
    stored = store.get("plan", old)
    assert stored["notes"] == "a note"
    assert not any(ch.get("ref") for ch in stored["chapters"])
    assert [ch["name"] for ch in c.get(f"/api/plans/{old}").json()["chapters"]] == [ch["name"] for ch in own]
    assert c.put(f"/api/plans/{old}", json=c.get(f"/api/plans/{old}").json()).status_code == 200


def test_a_day_inside_the_window_is_still_shared(store, fake_ha, tmp_path):
    site, c = _site_client(store, fake_ha, tmp_path)
    edge = (_today(site) - timedelta(days=2)).isoformat()
    outside = (_today(site) - timedelta(days=3)).isoformat()
    for day in (edge, outside):
        r = c.put(f"/api/plans/{day}", json={"date": day, "chapters": [_inline("own_1", "Own morning")]})
        assert r.status_code == 200
    assert store.get("plan", edge)["chapters"][0]["ref"]
    assert not store.get("plan", outside)["chapters"][0].get("ref")
    assert [d["name"] for d in c.get("/api/chapters").json()] == ["Own morning"]


# ----------------------------------------------------------------------------- a chapter needs a name


def test_a_chapter_needs_a_name(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    for name in ("", "   "):
        r = c.put("/api/chapters/c1", json=_def(name=name))
        assert r.status_code == 400 and r.json()["detail"] == "a chapter needs a name"
    assert c.get("/api/chapters").json() == []
    assert c.put("/api/chapters/c1", json=_def(name="Morning")).status_code == 200


# ----------------------------------------------------------------------------- a Chapters page from before the choice


def _from_an_old_page(body: dict) -> dict:
    """A chapter as a Chapters page loaded before chapters chose what a change by hand does sends it: neither field."""
    return {k: v for k, v in body.items() if k not in ("on_hand_change", "hold_minutes")}


def test_a_page_from_before_the_choice_keeps_it(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    back = _def("c1", "Morning", on_hand_change="put_back")
    timed = _def("c2", "Evening", on_hand_change="hold_for", hold_minutes=45)
    for body in (back, timed):
        assert c.put(f"/api/chapters/{body['id']}", json=body).status_code == 200
    r = c.put("/api/chapters/c1", json={**_from_an_old_page(back), "fade_minutes": 15})
    assert r.status_code == 200 and r.json()["on_hand_change"] == "put_back"  # the answer is what was stored
    c.put("/api/chapters/c2", json={**_from_an_old_page(timed), "fade_minutes": 15})
    stored = {d["id"]: d for d in c.get("/api/chapters").json()}
    assert stored["c1"]["fade_minutes"] == 15 and stored["c1"]["on_hand_change"] == "put_back"
    assert stored["c2"]["fade_minutes"] == 15
    assert (stored["c2"]["on_hand_change"], stored["c2"]["hold_minutes"]) == ("hold_for", 45)


def test_a_page_that_sends_the_choice_changes_it(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def("c1", "Morning", on_hand_change="put_back"))
    c.put("/api/chapters/c2", json=_def("c2", "Evening", on_hand_change="hold_for", hold_minutes=45))
    c.put("/api/chapters/c1", json=_def("c1", "Morning", on_hand_change="hold"))
    c.put("/api/chapters/c2", json=_def("c2", "Evening", on_hand_change="hold_for", hold_minutes=20))
    stored = {d["id"]: d for d in c.get("/api/chapters").json()}
    assert stored["c1"]["on_hand_change"] == "hold"
    assert (stored["c2"]["on_hand_change"], stored["c2"]["hold_minutes"]) == ("hold_for", 20)


def test_a_new_chapter_from_an_old_page_holds(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    assert c.put("/api/chapters/c1", json=_from_an_old_page(_def())).status_code == 200
    assert (c.get("/api/chapters").json()[0]["on_hand_change"], c.get("/api/chapters").json()[0]["hold_minutes"]) == ("hold", 60)


# ----------------------------------------------------------------------------- a template's default and a place's end


END = {"kind": "clock", "time": "22:00"}


def _with_end(place: dict, end: dict | None = END) -> dict:
    return {**place, "end": end}


def _stored_default(store) -> dict:
    """A template stored with a default, the lamps choice and a place that ends, as a 0.23 page saved it."""
    store.put("chapter", "night", _def("night", "Night"))
    store.put("chapter", "c1", _def("c1", "Morning"))
    store.put(
        "template", "t1", {**_template("t1", "Quiet day", _with_end(_place("p1", "c1"))), "default_chapter": "night", "unnamed_lamps": "default"}
    )


async def test_a_template_keeps_its_default_and_an_end(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def("c1", "Morning"))
    c.put("/api/chapters/night", json=_def("night", "Night"))
    body = {**_template("t1", "Quiet day", _with_end(_place("a", "c1"))), "default_chapter": "night", "unnamed_lamps": "default"}
    r = c.put("/api/templates/t1", json=body)
    assert r.status_code == 200
    got = next(t for t in c.get("/api/templates").json() if t["id"] == "t1")
    end = got["chapters"][0]["end"]
    assert (got["default_chapter"], got["unnamed_lamps"], end["kind"], end["time"]) == ("night", "default", "clock", "22:00")
    stored = store.get("template", "t1")
    assert stored["default_chapter"] == "night" and stored["chapters"][0]["end"]["time"] == "22:00"
    assert set(stored["chapters"][0]) == set(PLACE_FIELDS)  # the place only: no copy of the chapter


async def test_a_page_from_before_keeps_the_default_the_lamps_choice_and_the_ends(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    _stored_default(store)
    old = _template("t1", "Quiet day", _place("p1", "c1", "09:00"))  # no default_chapter, unnamed_lamps or end key at all
    assert c.put("/api/templates/t1", json=old).status_code == 200
    stored = store.get("template", "t1")
    assert (stored["default_chapter"], stored["unnamed_lamps"]) == ("night", "default")
    assert stored["chapters"][0]["end"]["time"] == "22:00" and stored["chapters"][0]["start"]["time"] == "09:00"
    # a whole chapter written out in full keeps its end the same way
    store.put("template", "t2", _template("t2", "Whole", {**_inline("w1", "Whole"), "end": END}))
    assert c.put("/api/templates/t2", json=_template("t2", "Whole", _inline("w1", "Whole"))).status_code == 200
    assert store.get("template", "t2")["chapters"][0]["end"]["time"] == "22:00"
    # a place new to the document has nothing to keep
    assert c.put("/api/templates/t1", json=_template("t1", "Quiet day", _place("p1", "c1"), _place("p2", "c1", "12:00"))).status_code == 200
    assert store.get("template", "t1")["chapters"][1].get("end") is None


async def test_null_removes_them(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    _stored_default(store)
    body = {**_template("t1", "Quiet day", _with_end(_place("p1", "c1"), None)), "default_chapter": None, "unnamed_lamps": "leave"}
    assert c.put("/api/templates/t1", json=body).status_code == 200
    stored = store.get("template", "t1")
    assert stored["default_chapter"] is None and stored["unnamed_lamps"] == "leave" and stored["chapters"][0].get("end") is None


async def test_an_unknown_default_is_refused(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def())
    r = c.put("/api/templates/t1", json={**_template("t1", "Quiet day", _place("a", "c1")), "default_chapter": "nope"})
    assert r.status_code == 400 and r.json()["detail"] == "unknown chapter: nope"
    assert store.get("template", "t1") is None


async def test_a_chapter_that_is_a_default_cannot_be_deleted(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    _stored_default(store)
    r = c.delete("/api/chapters/night")
    assert r.status_code == 409 and r.json()["detail"] == "chapter is the default of template(s): Quiet day"
    r = c.delete("/api/chapters/c1")  # used and not a default: the existing words
    assert r.status_code == 409 and r.json()["detail"] == "chapter is used by template(s): Quiet day"
    store.put("template", "t1", {**store.get("template", "t1"), "default_chapter": "c1"})
    r = c.delete("/api/chapters/c1")
    assert r.json()["detail"] == "chapter is used by template(s): Quiet day; chapter is the default of template(s): Quiet day"
    store.put("template", "t1", {**store.get("template", "t1"), "default_chapter": None})
    assert c.delete("/api/chapters/night").json() == {"deleted": True}


async def test_a_day_keeps_its_own_default_from_an_old_page(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    _stored_default(store)
    day = (date.today() + timedelta(days=1)).isoformat()
    own = _with_end(_place("own_1", "c1"))
    store.put("plan", day, {"date": day, "chapters": [own], "default_chapter": "night", "unnamed_lamps": "default"})
    assert c.put(f"/api/plans/{day}", json={"date": day, "chapters": [_place("own_1", "c1", "09:00")]}).status_code == 200
    stored = store.get("plan", day)
    assert (stored["default_chapter"], stored["unnamed_lamps"]) == ("night", "default")
    assert stored["chapters"][0]["end"]["time"] == "22:00"
    r = c.delete("/api/chapters/night")  # a day with its own chapters counts, like a template
    assert r.status_code == 409 and day in r.json()["detail"]
    r = c.put(f"/api/plans/{day}", json={"date": day, "chapters": [_place("own_1", "c1")], "default_chapter": None, "unnamed_lamps": None})
    stored = store.get("plan", day)
    assert stored["default_chapter"] is None and stored["unnamed_lamps"] is None
    assert c.put(f"/api/plans/{day}", json={"date": day, "default_chapter": "nope"}).status_code == 400


async def test_a_days_added_chapters_keep_their_ends_from_an_old_page(store, fake_ha, tmp_path):
    """A day that follows its template with chapters added (`extra_chapters`): a page from before the ends sends them with
    no `end` key, and each keeps the end it has; a place new to the day has nothing to keep."""
    _, c = _site_client(store, fake_ha, tmp_path)
    _stored_default(store)
    day = (date.today() + timedelta(days=1)).isoformat()
    store.put("plan", day, {"date": day, "template_id": "t1", "extra_chapters": [_with_end(_place("x1", "c1", "15:00"))]})
    old = {"date": day, "template_id": "t1", "extra_chapters": [_place("x1", "c1", "16:00"), _place("x2", "c1", "17:00")]}
    assert c.put(f"/api/plans/{day}", json=old).status_code == 200
    extra = store.get("plan", day)["extra_chapters"]
    assert extra[0]["end"]["time"] == "22:00" and extra[0]["start"]["time"] == "16:00"
    assert extra[1].get("end") is None


# ----------------------------------------------------------------------------- a start marked after midnight

MARKED = {"kind": "clock", "time": "01:00", "after_midnight": True}


def _marked_place(id_: str = "p1", ref: str = "c1", start: dict | None = None, **kw) -> dict:
    return {**_place(id_, ref), "start": start or MARKED, **kw}


def _no_key(start: dict) -> dict:
    return {k: v for k, v in start.items() if k != "after_midnight"}


def test_a_marked_start_is_stored_and_read_back(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def())
    r = c.put("/api/templates/t1", json=_template("t1", "Quiet day", _marked_place()))
    assert r.status_code == 200
    assert r.json()["chapters"][0]["start"]["after_midnight"] is True
    assert store.get("template", "t1")["chapters"][0]["start"]["after_midnight"] is True
    got = next(t for t in c.get("/api/templates").json() if t["id"] == "t1")
    assert got["chapters"][0]["start"]["after_midnight"] is True and got["chapters"][0]["start"]["time"] == "01:00"


def test_a_page_from_before_keeps_the_mark(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def())
    c.put("/api/templates/t1", json=_template("t1", "Quiet day", _marked_place()))
    old = _template("t1", "Quiet day", _marked_place(start={"kind": "clock", "time": "01:30"}))  # no after_midnight key
    assert c.put("/api/templates/t1", json=old).status_code == 200
    start = store.get("template", "t1")["chapters"][0]["start"]
    assert (start["after_midnight"], start["time"]) == (True, "01:30")
    # a whole chapter written out in full keeps it the same way
    store.put("template", "t2", _template("t2", "Whole", {**_inline("w1", "Whole", "01:00"), "start": MARKED}))
    assert c.put("/api/templates/t2", json=_template("t2", "Whole", _inline("w1", "Whole", "02:00"))).status_code == 200
    start = store.get("template", "t2")["chapters"][0]["start"]
    assert (start["after_midnight"], start["time"]) == (True, "02:00")


def test_false_clears_the_mark(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def())
    c.put("/api/templates/t1", json=_template("t1", "Quiet day", _marked_place()))
    cleared = _marked_place(start={"kind": "clock", "time": "01:00", "after_midnight": False})
    assert c.put("/api/templates/t1", json=_template("t1", "Quiet day", cleared)).status_code == 200
    assert store.get("template", "t1")["chapters"][0]["start"]["after_midnight"] is False


def test_a_new_place_keeps_nothing(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def())
    c.put("/api/templates/t1", json=_template("t1", "Quiet day", _marked_place("p1")))
    body = _template("t1", "Quiet day", _marked_place("p1"), _place("p2", "c1", "01:00"))  # p2 is new, no key sent
    assert c.put("/api/templates/t1", json=body).status_code == 200
    chapters = store.get("template", "t1")["chapters"]
    assert chapters[0]["start"]["after_midnight"] is True and chapters[1]["start"]["after_midnight"] is False


def test_a_days_own_chapters_and_an_override_keep_the_mark(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def())
    day = (date.today() + timedelta(days=1)).isoformat()
    store.put(
        "plan",
        day,
        {
            "date": day,
            "chapters": [_marked_place("own_1")],
            "extra_chapters": [_marked_place("x1")],
            "chapter_overrides": [{"chapter_id": "o1", "start": MARKED, "variant_key": "v", "enabled": False}],
        },
    )
    old = {
        "date": day,
        "chapters": [_marked_place("own_1", start={"kind": "clock", "time": "02:00"})],
        "extra_chapters": [_marked_place("x1", start={"kind": "clock", "time": "03:00"}), _place("x2", "c1", "01:00")],
        "chapter_overrides": [{"chapter_id": "o1", "start": {"kind": "clock", "time": "04:00"}}],
    }
    assert c.put(f"/api/plans/{day}", json=old).status_code == 200
    got = store.get("plan", day)
    assert [(p["start"]["time"], p["start"]["after_midnight"]) for p in got["chapters"]] == [("02:00", True)]
    assert [(p["start"]["time"], p["start"]["after_midnight"]) for p in got["extra_chapters"]] == [("03:00", True), ("01:00", False)]
    assert (got["chapter_overrides"][0]["start"]["time"], got["chapter_overrides"][0]["start"]["after_midnight"]) == ("04:00", True)


@pytest.mark.parametrize(
    "start, why",
    [
        ({"kind": "clock", "time": "13:00", "after_midnight": True}, "only a time before noon can"),
        ({"kind": "sun", "sun_event": "sunset", "after_midnight": True}, "only a sunrise, a dawn or a rising sun angle can"),
        (
            {"kind": "sun", "sun_event": "elevation", "elevation": -3, "direction": "setting", "after_midnight": True},
            "only a sunrise, a dawn or a rising sun angle can",
        ),
        ({"kind": "asleep", "earliest": "21:00", "latest": "01:00", "after_midnight": True}, "its earliest and latest must both be before noon"),
        ({"kind": "motion", "earliest": "05:00", "after_midnight": True}, "its earliest and latest must both be before noon"),
        ({"kind": "motion", "earliest": "06:00", "latest": "05:00", "after_midnight": True}, "its latest must come after its earliest"),
    ],
)
def test_a_mark_the_rules_do_not_allow_is_refused(start, why, store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def())
    day = (date.today() + timedelta(days=1)).isoformat()
    refused = f'"Morning" cannot start after midnight: {why}'
    r = c.put("/api/templates/t1", json=_template("t1", "Quiet day", _marked_place(start=start)))
    assert r.status_code == 400 and r.json()["detail"] == refused
    assert store.get("template", "t1") is None
    for body in (
        {"date": day, "chapters": [_marked_place(start=start)]},
        {"date": day, "extra_chapters": [_marked_place(start=start)]},
    ):
        r = c.put(f"/api/plans/{day}", json=body)
        assert r.status_code == 400 and r.json()["detail"] == refused
    store.put("template", "t1", _template("t1", "Quiet day", _place("p1", "c1")))
    r = c.put(f"/api/plans/{day}", json={"date": day, "template_id": "t1", "chapter_overrides": [{"chapter_id": "p1", "start": start}]})
    assert r.status_code == 400 and r.json()["detail"] == refused
    assert store.get("plan", day) is None


def test_the_allowed_marks_save(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def())
    for n, start in enumerate(
        [
            {"kind": "clock", "time": "11:59", "after_midnight": True},
            {"kind": "sun", "sun_event": "dawn", "after_midnight": True},
            {"kind": "sun", "sun_event": "elevation", "elevation": -3, "direction": "rising", "after_midnight": True},
            {"kind": "asleep", "earliest": "00:30", "latest": "02:00", "after_midnight": True},
        ]
    ):
        r = c.put(f"/api/templates/t{n}", json=_template(f"t{n}", "Quiet day", _marked_place(start=start)))
        assert r.status_code == 200, start


def test_a_stored_start_that_breaks_the_rule_still_saves_unchanged(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def())
    bad = {"kind": "clock", "time": "13:00", "after_midnight": True}
    store.put("template", "t1", _template("t1", "Quiet day", _marked_place(start=bad)))
    same = _template("t1", "Quiet day", _marked_place(start=bad), _place("p2", "c1", "09:00"))
    assert c.put("/api/templates/t1", json=same).status_code == 200
    assert store.get("template", "t1")["chapters"][0]["start"]["after_midnight"] is True
    # a page from before, which leaves the stored mark alone, is not refused for it either
    old = _template("t1", "Quiet day", _marked_place(start=_no_key(bad)), _place("p2", "c1", "09:00"))
    assert c.put("/api/templates/t1", json=old).status_code == 200
    # a change to it is refused
    moved = _template("t1", "Quiet day", _marked_place(start={**bad, "time": "14:00"}))
    assert c.put("/api/templates/t1", json=moved).status_code == 400
    # as is a stored one on a new place
    new = _template("t1", "Quiet day", _marked_place(start=bad), _marked_place("p3", start=bad))
    assert c.put("/api/templates/t1", json=new).status_code == 400


# ----------------------------------------------------------------------------- a mark the page did not send


UNSENT_CHANGES = [
    ("a sunset start", {"kind": "sun", "sun_event": "sunset"}, None),
    ("13:00", {"kind": "clock", "time": "13:00"}, None),
    ("an asleep start 21:00 to 01:00", {"kind": "asleep", "earliest": "21:00", "latest": "01:00"}, None),
    ("02:00", {"kind": "clock", "time": "02:00"}, True),
]


@pytest.mark.parametrize("what, start, marked", UNSENT_CHANGES, ids=[u[0] for u in UNSENT_CHANGES])
def test_a_changed_start_with_no_key_is_kept_marked_only_if_it_may_be(what, start, marked, store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def())
    store.put("template", "t1", _template("t1", "Quiet day", _marked_place()))
    r = c.put("/api/templates/t1", json=_template("t1", "Quiet day", _marked_place(start=start)))
    assert r.status_code == 200, r.text
    assert store.get("template", "t1")["chapters"][0]["start"]["after_midnight"] is bool(marked)


@pytest.mark.parametrize("what, start, marked", UNSENT_CHANGES, ids=[u[0] for u in UNSENT_CHANGES])
def test_a_days_own_chapters_do_the_same(what, start, marked, store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def())
    day = (date.today() + timedelta(days=1)).isoformat()
    store.put("plan", day, {"date": day, "chapters": [_marked_place("own_1")], "extra_chapters": [_marked_place("x1")]})
    body = {"date": day, "chapters": [_marked_place("own_1", start=start)], "extra_chapters": [_marked_place("x1", start=start)]}
    assert c.put(f"/api/plans/{day}", json=body).status_code == 200
    got = store.get("plan", day)
    assert [p["start"]["after_midnight"] for p in got["chapters"] + got["extra_chapters"]] == [bool(marked)] * 2


def test_a_mark_sent_true_with_13_is_still_refused(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def())
    store.put("template", "t1", _template("t1", "Quiet day", _marked_place()))
    bad = _marked_place(start={"kind": "clock", "time": "13:00", "after_midnight": True})
    assert c.put("/api/templates/t1", json=_template("t1", "Quiet day", bad)).status_code == 400


def test_a_document_with_no_mark_saves_untouched(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def())
    places = [
        _marked_place("p1", start={"kind": "clock", "time": "13:00"}),
        _marked_place("p2", start={"kind": "sun", "sun_event": "sunset"}),
        _marked_place("p3", start={"kind": "asleep", "earliest": "21:00", "latest": "01:00"}),
    ]
    assert c.put("/api/templates/t1", json=_template("t1", "Quiet day", *places)).status_code == 200
    got = store.get("template", "t1")["chapters"]
    assert [p["start"]["after_midnight"] for p in got] == [False, False, False]
    assert got[0]["start"]["time"] == "13:00" and got[2]["start"]["latest"] == "01:00"


def test_a_mark_on_an_end_neither_refuses_nor_is_kept(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def())
    end = {"kind": "clock", "time": "22:00", "after_midnight": True}  # hand-written: the pages never send it
    assert c.put("/api/templates/t1", json=_template("t1", "Quiet day", _place("p1", "c1", "08:00") | {"end": end})).status_code == 200
    assert store.get("template", "t1")["chapters"][0]["end"]["after_midnight"] is True  # stored as sent, not judged
    # an end sent with no key keeps nothing: the end is not a start
    store.put("template", "t2", _template("t2", "Quiet day", _place("p1", "c1", "08:00") | {"end": end}))
    old = _place("p1", "c1", "08:00") | {"end": {"kind": "clock", "time": "23:00"}}
    assert c.put("/api/templates/t2", json=_template("t2", "Quiet day", old)).status_code == 200
    assert store.get("template", "t2")["chapters"][0]["end"]["after_midnight"] is False


def test_the_same_place_with_another_ref_keeps_the_mark(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def())
    c.put("/api/chapters/c2", json=_def("c2", "Evening"))
    store.put("template", "t1", _template("t1", "Quiet day", _marked_place("p1", "c1")))
    body = _template("t1", "Quiet day", _marked_place("p1", "c2", start={"kind": "clock", "time": "01:30"}))
    assert c.put("/api/templates/t1", json=body).status_code == 200
    start = store.get("template", "t1")["chapters"][0]["start"]
    assert (start["after_midnight"], start["time"]) == (True, "01:30")


def test_a_new_override_for_a_chapter_not_on_the_template(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def())
    store.put("template", "t1", _template("t1", "Quiet day", _place("p1", "c1")))
    day = (date.today() + timedelta(days=1)).isoformat()
    body = {"date": day, "template_id": "t1", "chapter_overrides": [{"chapter_id": "gone", "start": {"kind": "clock", "time": "01:00"}}]}
    assert c.put(f"/api/plans/{day}", json=body).status_code == 200  # nothing sent, nothing kept
    assert store.get("plan", day)["chapter_overrides"][0]["start"]["after_midnight"] is False
    body["chapter_overrides"][0]["start"]["after_midnight"] = True
    assert c.put(f"/api/plans/{day}", json=body).status_code == 200
    body["chapter_overrides"][0]["start"] = {"kind": "clock", "time": "13:00", "after_midnight": True}
    r = c.put(f"/api/plans/{day}", json=body)
    assert r.status_code == 400 and r.json()["detail"] == '"gone" cannot start after midnight: only a time before noon can'


# ----------------------------------------------------------------------------- a start by the sun with a light level

LIT = {"kind": "sun", "sun_event": "dusk", "light_lux": 40, "light_not_before": "15:00"}


def _lit_place(id_: str = "p1", ref: str = "c1", start: dict | None = None, **kw) -> dict:
    return {**_place(id_, ref), "start": start or LIT, **kw}


def _no_light(start: dict) -> dict:
    return {k: v for k, v in start.items() if k not in ("light_lux", "light_not_before")}


def _light_of(start: dict) -> tuple:
    return (start["light_lux"], start["light_not_before"])


def test_a_light_start_is_stored_and_read_back(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def())
    r = c.put("/api/templates/t1", json=_template("t1", "Lit", _lit_place()))
    assert r.status_code == 200
    assert _light_of(r.json()["chapters"][0]["start"]) == (40, "15:00")
    assert _light_of(store.get("template", "t1")["chapters"][0]["start"]) == (40, "15:00")
    got = next(t for t in c.get("/api/templates").json() if t["id"] == "t1")
    assert _light_of(got["chapters"][0]["start"]) == (40, "15:00") and got["chapters"][0]["start"]["sun_event"] == "dusk"
    # a start with neither key reads back with both null
    c.put("/api/templates/t2", json=_template("t2", "Plain", _place("p1", "c1")))
    assert _light_of(store.get("template", "t2")["chapters"][0]["start"]) == (None, None)


def test_a_page_from_before_keeps_the_light_keys(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def())
    c.put("/api/templates/t1", json=_template("t1", "Lit", _lit_place()))
    old = _template("t1", "Lit", _lit_place(start={"kind": "sun", "sun_event": "dusk", "offset_minutes": -20}))  # neither key
    assert c.put("/api/templates/t1", json=old).status_code == 200
    start = store.get("template", "t1")["chapters"][0]["start"]
    assert _light_of(start) == (40, "15:00") and start["offset_minutes"] == -20
    # a place new to the document keeps nothing
    new = _template("t1", "Lit", _lit_place(start={"kind": "sun", "sun_event": "dusk"}), _place("p2", "c1"))
    new["chapters"][1]["start"] = {"kind": "sun", "sun_event": "dusk"}
    assert c.put("/api/templates/t1", json=new).status_code == 200
    assert _light_of(store.get("template", "t1")["chapters"][1]["start"]) == (None, None)
    # a whole chapter written out in full keeps them the same way
    whole = {**_inline("w1", "Whole"), "start": LIT}
    store.put("template", "t2", _template("t2", "Whole", whole))
    sent = {**_inline("w1", "Whole"), "start": {"kind": "sun", "sun_event": "dusk", "offset_minutes": 5}}
    assert c.put("/api/templates/t2", json=_template("t2", "Whole", sent)).status_code == 200
    assert _light_of(store.get("template", "t2")["chapters"][0]["start"]) == (40, "15:00")


def test_a_page_from_before_that_changes_the_kind_drops_them(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def())
    c.put("/api/templates/t1", json=_template("t1", "Lit", _lit_place()))
    old = _template("t1", "Lit", _lit_place(start={"kind": "clock", "time": "17:00"}))
    r = c.put("/api/templates/t1", json=old)
    assert r.status_code == 200, r.text
    start = store.get("template", "t1")["chapters"][0]["start"]
    assert (start["kind"], _light_of(start)) == ("clock", (None, None))


def test_null_clears_the_light_level(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def())
    c.put("/api/templates/t1", json=_template("t1", "Lit", _lit_place()))
    cleared = _lit_place(start={**LIT, "light_lux": None, "light_not_before": None})
    assert c.put("/api/templates/t1", json=_template("t1", "Lit", cleared)).status_code == 200
    assert _light_of(store.get("template", "t1")["chapters"][0]["start"]) == (None, None)
    # one key sent keeps nothing of the other that is not sent: both are told apart by what is sent
    c.put("/api/templates/t1", json=_template("t1", "Lit", _lit_place()))
    only_lux = _lit_place(start={"kind": "sun", "sun_event": "dusk", "light_lux": 10})
    assert c.put("/api/templates/t1", json=_template("t1", "Lit", only_lux)).status_code == 200
    assert _light_of(store.get("template", "t1")["chapters"][0]["start"]) == (10, None)


def test_a_days_own_chapters_and_an_override_keep_them(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def())
    day = (date.today() + timedelta(days=1)).isoformat()
    store.put(
        "plan",
        day,
        {
            "date": day,
            "chapters": [_lit_place("own_1")],
            "extra_chapters": [_lit_place("x1")],
            "chapter_overrides": [{"chapter_id": "o1", "start": LIT, "variant_key": "v", "enabled": False}],
        },
    )
    sun = {"kind": "sun", "sun_event": "dusk", "offset_minutes": 10}
    old = {
        "date": day,
        "chapters": [_lit_place("own_1", start=sun)],
        "extra_chapters": [_lit_place("x1", start=sun), _lit_place("x2", start=sun)],
        "chapter_overrides": [{"chapter_id": "o1", "start": sun}],
    }
    assert c.put(f"/api/plans/{day}", json=old).status_code == 200
    got = store.get("plan", day)
    assert [_light_of(p["start"]) for p in got["chapters"] + got["extra_chapters"][:1]] == [(40, "15:00")] * 2
    assert _light_of(got["extra_chapters"][1]["start"]) == (None, None)  # new to the day
    assert _light_of(got["chapter_overrides"][0]["start"]) == (40, "15:00") and got["chapter_overrides"][0]["start"]["offset_minutes"] == 10
    # and a day's override that the page changes to a clock time drops them with no error
    old["chapter_overrides"][0]["start"] = {"kind": "clock", "time": "17:00"}
    assert c.put(f"/api/plans/{day}", json=old).status_code == 200
    assert _light_of(store.get("plan", day)["chapter_overrides"][0]["start"]) == (None, None)


LIGHT_REFUSED = [
    ({"kind": "clock", "time": "17:00", "light_lux": 40}, "only a start by the sun can"),
    ({"kind": "asleep", "earliest": "21:00", "latest": "23:00", "light_lux": 40}, "only a start by the sun can"),
    ({"kind": "sun", "sun_event": "dusk", "light_lux": -1}, "the light level must be 0 or more"),
    ({"kind": "sun", "sun_event": "dusk", "light_lux": 40, "light_not_before": "3pm"}, '"not before" must be a time'),
]


@pytest.mark.parametrize("start, why", LIGHT_REFUSED)
def test_a_light_start_the_rules_do_not_allow_is_refused(start, why, store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def("c1", "Evening"))
    r = c.put("/api/templates/t1", json=_template("t1", "Lit", _lit_place(start=start)))
    assert r.status_code == 400 and r.json()["detail"] == f'"Evening" cannot start by light: {why}'
    assert store.get("template", "t1") is None
    # a day's own chapter, a day's added one and an override are judged the same
    day = (date.today() + timedelta(days=1)).isoformat()
    for body in (
        {"date": day, "chapters": [_lit_place("a", start=start)]},
        {"date": day, "extra_chapters": [_lit_place("a", start=start)]},
        {"date": day, "chapter_overrides": [{"chapter_id": "a", "start": start}]},
    ):
        r = c.put(f"/api/plans/{day}", json=body)
        assert r.status_code == 400 and r.json()["detail"].endswith(f"cannot start by light: {why}")


def test_a_light_level_that_is_not_a_finite_number_is_refused(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def("c1", "Evening"))
    for text in ("NaN", "Infinity", "-Infinity"):  # the JSON parser lets these through
        raw = '{"id":"t1","name":"Lit","chapters":[{"id":"p1","ref":"c1","start":{"kind":"sun","sun_event":"dusk","light_lux":' + text + "}}]}"
        r = c.put("/api/templates/t1", content=raw, headers={"content-type": "application/json"})
        assert r.status_code == 400 and r.json()["detail"].endswith("the light level must be 0 or more"), (text, r.status_code, r.text)
    assert store.get("template", "t1") is None


def test_zero_and_a_not_before_alone_are_stored(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def())
    places = [
        _lit_place("p1", start={"kind": "sun", "sun_event": "dusk", "light_lux": 0}),
        _lit_place("p2", start={"kind": "sun", "sun_event": "dusk", "light_not_before": "15:00"}),
        _lit_place("p3", start={"kind": "clock", "time": "17:00", "light_not_before": "15:00"}),  # means nothing: not an error
    ]
    assert c.put("/api/templates/t1", json=_template("t1", "Lit", *places)).status_code == 200
    assert [_light_of(p["start"]) for p in store.get("template", "t1")["chapters"]] == [(0, None), (None, "15:00"), (None, "15:00")]


def test_an_end_with_a_light_level_neither_refuses_nor_is_kept(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def())
    end = {"kind": "clock", "time": "22:00", "light_lux": 40, "light_not_before": "21:00"}  # hand-written: the pages send nulls
    assert c.put("/api/templates/t1", json=_template("t1", "Lit", _place("p1", "c1") | {"end": end})).status_code == 200
    assert _light_of(store.get("template", "t1")["chapters"][0]["end"]) == (40, "21:00")  # stored as sent, not judged
    # an end sent with no keys keeps nothing: the end is not a start
    store.put("template", "t2", _template("t2", "Lit", _place("p1", "c1") | {"end": {"kind": "sun", "sun_event": "dusk", **end}}))
    old = _place("p1", "c1") | {"end": {"kind": "sun", "sun_event": "dusk"}}
    assert c.put("/api/templates/t2", json=_template("t2", "Lit", old)).status_code == 200
    assert _light_of(store.get("template", "t2")["chapters"][0]["end"]) == (None, None)


def test_a_stored_light_start_that_breaks_the_rule_still_saves_unchanged(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def())
    bad = {"kind": "clock", "time": "17:00", "light_lux": 40, "light_not_before": "3pm"}
    store.put("template", "t1", _template("t1", "Lit", _lit_place(start=bad)))
    same = _template("t1", "Lit", _lit_place(start=bad), _place("p2", "c1", "09:00"))
    assert c.put("/api/templates/t1", json=same).status_code == 200
    assert _light_of(store.get("template", "t1")["chapters"][0]["start"]) == (40, "3pm")
    # a page from before, which leaves the stored values alone, is not refused for them either
    old = _template("t1", "Lit", _lit_place(start=_no_light(bad)), _place("p2", "c1", "09:00"))
    assert c.put("/api/templates/t1", json=old).status_code == 200
    assert _light_of(store.get("template", "t1")["chapters"][0]["start"]) == (40, "3pm")
    # a change to it that sends the keys is refused, as is a stored one on a new place
    moved = _template("t1", "Lit", _lit_place(start={**bad, "time": "18:00"}))
    assert c.put("/api/templates/t1", json=moved).status_code == 400
    new = _template("t1", "Lit", _lit_place(start=bad), _lit_place("p3", start=bad))
    assert c.put("/api/templates/t1", json=new).status_code == 400


def test_the_mark_and_the_light_keys_are_kept_together(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def())
    both = {"kind": "sun", "sun_event": "dawn", "after_midnight": True, "light_lux": 5000, "light_not_before": "04:00"}
    store.put("template", "t1", _template("t1", "Lit", _lit_place(start=both)))
    old = _template("t1", "Lit", _lit_place(start={"kind": "sun", "sun_event": "dawn", "offset_minutes": -10}))
    assert c.put("/api/templates/t1", json=old).status_code == 200
    start = store.get("template", "t1")["chapters"][0]["start"]
    assert (start["after_midnight"], _light_of(start)) == (True, (5000, "04:00"))
    # sent unchanged, a start keeps both however it breaks the rules
    bad = {"kind": "clock", "time": "13:00", "after_midnight": True, "light_lux": 5, "light_not_before": "04:00"}
    store.put("template", "t2", _template("t2", "Lit", _lit_place(start=bad)))
    same = _template("t2", "Lit", _lit_place(start={"kind": "clock", "time": "13:00"}))
    assert c.put("/api/templates/t2", json=same).status_code == 200
    start = store.get("template", "t2")["chapters"][0]["start"]
    assert (start["after_midnight"], _light_of(start)) == (True, (5, "04:00"))


# ----------------------------------------------------------------------------- the rows' day, tail and the earliest of a waiting end

ROW_KEYS_0_23 = set(
    "chapter_id ref name kind start nominal end end_pending end_latest end_kind pending_condition latest fade_minutes color variants forced_variant "
    "enabled note source music music_name hold held_by start_entity".split()
)
DOOR = {"kind": "sensor", "entity_id": "binary_sensor.door", "to_state": "off"}


def test_the_preview_and_the_days_carry_each_rows_day_and_its_ends_earliest(store, fake_ha, tmp_path):
    """Every row says its own `day` and whether it is a `tail`, a day's tails come after its own rows, and a waiting end that has a
    hard latest says its earliest, resolved as the latest is (a tail's from the date it starts on); a row with no waiting end
    gains no `end_earliest` key. An unmarked template gains only `day` and `tail`, and `end_earliest` where an end waits."""
    site, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def())
    a = {**_place("a", "c1", "08:00"), "end": {"kind": "clock", "time": "12:00"}}
    b = _marked_place("b", "c1", {"kind": "clock", "time": "01:00", "after_midnight": True}, end={**DOOR, "earliest": "02:00", "latest": "05:00"})
    waits = {**_place("w", "c1", "18:00"), "end": {**DOOR, "earliest": "21:00", "latest": "23:00"}}
    open_end = {**_place("o", "c1", "19:00"), "end": {**DOOR, "earliest": "20:00"}}  # no hard latest: nothing to say
    draft = _template("t1", "Marked", b, a, waits, open_end)  # (the tail first in the list: still last in the answer)

    got = c.post("/api/templates/preview", json={"template": draft, "day": "2026-09-22"}).json()["chapters"]
    assert [(r["chapter_id"], r["day"], r["tail"]) for r in got] == [
        ("a", "2026-09-22", False),
        ("w", "2026-09-22", False),
        ("o", "2026-09-22", False),
        ("b", "2026-09-22", True),
    ]
    rows = {r["chapter_id"]: r for r in got}
    assert rows["b"]["start"].startswith("2026-09-23T01:00") and rows["b"]["end_latest"].startswith("2026-09-23T05:00")
    assert rows["b"]["end_earliest"].startswith("2026-09-23T02:00")
    assert rows["w"]["end_earliest"].startswith("2026-09-22T21:00") and rows["w"]["end_latest"].startswith("2026-09-22T23:00")
    assert "end_earliest" not in rows["a"] and "end_earliest" not in rows["o"]
    assert set(rows["a"]) - ROW_KEYS_0_23 == {"day", "tail"}  # a row with no waiting end gains these two only
    assert set(rows["w"]) - ROW_KEYS_0_23 == {"day", "tail", "end_earliest"}
    assert rows["b"]["end_earliest"] < rows["b"]["end_latest"]

    # The same rows on the Planner's days (the 22nd runs the template; today's own come from the live status)
    assert c.put("/api/templates/t1", json=draft).status_code == 200
    store.put("plan", "2026-09-23", {"date": "2026-09-23", "template_id": "t1"})
    days = {d["date"]: d for d in c.get("/api/days", params={"start": "2026-09-23", "end": "2026-09-23"}).json()}
    day = days["2026-09-23"]["chapters"]
    assert [(r["chapter_id"], r["day"], r["tail"]) for r in day] == [(x, "2026-09-23", x == "b") for x in ("a", "w", "o", "b")]
    assert day[-1]["end_earliest"].startswith("2026-09-24T02:00") and "end_earliest" not in day[0]

    # an unmarked template: the rows gain `day` and `tail` (and `end_earliest` on a waiting end with a latest) and no more
    plain = _template("t2", "Plain", a, waits, open_end)
    got = c.post("/api/templates/preview", json={"template": plain, "day": "2026-09-22"}).json()["chapters"]
    assert all(r["tail"] is False and r["day"] == "2026-09-22" for r in got)
    assert [sorted(set(r) - ROW_KEYS_0_23) for r in got] == [["day", "tail"], ["day", "end_earliest", "tail"], ["day", "tail"]]


# ----------------------------------------------------------------------------- what a start by light shows

def test_the_preview_and_the_days_carry_light_from(store, fake_ha, tmp_path):
    """A start by the sun with a light level says when its window opens, in the preview and on the Planner's days: three hours
    before its sun time, or its "not before" when that is later (as the schedule works it out). Its `start` stays the sun time.
    Every other row, and a sun start with no level, has no `light_from` key, and no row has `by` (only the live status does)."""
    site, c = _site_client(store, fake_ha, tmp_path)
    c.put("/api/chapters/c1", json=_def())
    c.put("/api/chapters/c2", json=_def("c2", "Evening"))
    sun = {"kind": "sun", "sun_event": "dusk"}
    plain = _lit_place("plain", "c1", start=sun)
    lit = _lit_place("lit", "c1", start={**sun, "light_lux": 40})
    late = _lit_place("late", "c2", start={**sun, "light_lux": 40, "light_not_before": "19:00"})
    clock = _place("clock", "c1", "08:00")
    draft = _template("t1", "Lit", clock, plain, lit, late)

    def check(rows: list[dict], day: str) -> None:
        by_id = {r["chapter_id"]: r for r in rows}
        assert [i for i, r in by_id.items() if "light_from" in r] == ["lit", "late"] and not any("by" in r for r in rows)
        sun_at = datetime.fromisoformat(by_id["lit"]["start"])
        assert by_id["lit"]["nominal"] == by_id["lit"]["start"] == by_id["plain"]["start"]
        assert datetime.fromisoformat(by_id["lit"]["light_from"]) == sun_at - timedelta(hours=3)
        assert by_id["late"]["light_from"].startswith(f"{day}T19:00:00") and by_id["late"]["start"] == by_id["lit"]["start"]
        assert by_id["lit"]["light_from"] < by_id["late"]["light_from"] < by_id["late"]["start"]

    check(c.post("/api/templates/preview", json={"template": draft, "day": "2026-09-22"}).json()["chapters"], "2026-09-22")
    assert c.put("/api/templates/t1", json=draft).status_code == 200
    store.put("plan", "2026-09-23", {"date": "2026-09-23", "template_id": "t1"})
    days = {d["date"]: d for d in c.get("/api/days", params={"start": "2026-09-23", "end": "2026-09-23"}).json()}
    check(days["2026-09-23"]["chapters"], "2026-09-23")
    # a template with no light level: no new key anywhere
    got = c.post("/api/templates/preview", json={"template": _template("t2", "Plain", clock, plain), "day": "2026-09-22"}).json()["chapters"]
    assert not any(k in r for r in got for k in ("light_from", "by"))


def test_the_editor_can_read_the_light_now(store, fake_ha, tmp_path):
    """`GET /api/sky/reading`: for the storyline asked for, whether a light sensor is set, the sky's word for it, the smoothed
    reading, and whether a start by light would trust it. Before any tick it answers from the settings alone; it never ticks and
    never names the sensor. A storyline that has not read says so; an unknown one is a 404."""
    import asyncio

    site, c = _site_client(store, fake_ha, tmp_path)
    keys = ("configured", "sensor", "smoothed", "steady", "fresh")
    got = c.get("/api/sky/reading").json()
    assert tuple(got) == keys and got == {"configured": False, "sensor": "none", "smoothed": None, "steady": False, "fresh": False}
    _configure(site.main, fake_ha)  # (a light sensor is set)
    assert c.get("/api/sky/reading").json() == {"configured": True, "sensor": "unknown", "smoothed": None, "steady": False, "fresh": False}
    assert site.main.last_status is None  # (asking never ticked it)
    fake_ha.set("sensor.lux", "1240", device_class="illuminance")
    _freeze(site.main, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    asyncio.run(site.main.tick())
    got = c.get("/api/sky/reading").json()
    assert got == {"configured": True, "sensor": "live", "smoothed": 1240.0, "steady": False, "fresh": True}  # (not steady: one reading)
    for later in range(1, 17):
        _freeze(site.main, datetime(2026, 9, 22, 9, later, tzinfo=TZ))
        asyncio.run(site.main.tick())
    assert c.get("/api/sky/reading").json() == {"configured": True, "sensor": "live", "smoothed": 1240.0, "steady": True, "fresh": True}
    assert "sensor.lux" not in str(got)
    # each storyline has its own: the exterior's tracker has read nothing
    assert c.get("/api/sky/reading", params={"storyline": "exterior"}).json()["smoothed"] is None
    assert c.get("/api/sky/reading", params={"storyline": "nope"}).status_code == 404
    # a sensor that stopped reporting: its word is the sky's, and the reading is not fresh
    fake_ha.set("sensor.lux", "1240", device_class="illuminance", _age_s=3 * 3600)
    _freeze(site.main, datetime(2026, 9, 22, 9, 17, tzinfo=TZ))
    asyncio.run(site.main.tick())
    assert c.get("/api/sky/reading").json()["fresh"] is False
