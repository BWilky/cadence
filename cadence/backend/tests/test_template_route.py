"""POST /api/plans/{day}/template: the `template` command for the app, on the same code as the phone card."""

from __future__ import annotations

import httpx
import pytest

from .test_storylines_api import _site_client
from .test_template_command import NINE, _running

COMING = "2026-10-05"
TODAY = NINE.date().isoformat()


@pytest.fixture
async def route(store, fake_ha, tmp_path):
    """The site, an async client on its app, and the id of the second template. The main engine is
    mid-chapter at NINE with two templates; the client is async so it shares the engine's event loop."""
    site, tc = _site_client(store, fake_ha, tmp_path)
    await _running(site.main, fake_ha)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=tc.app), base_url="http://t") as c:
        yield site, c, "occupied"


async def test_a_coming_day_is_only_stored(route, fake_ha):
    _, c, other_id = route
    r = await c.post(f"/api/plans/{COMING}/template", json={"template_id": other_id})
    assert r.status_code == 200 and r.json()["plan"]["template_id"] == other_id and fake_ha.calls == []


async def test_null_hands_the_day_back(route):
    _, c, other_id = route
    for cleared in (None, "", "default"):
        await c.post(f"/api/plans/{COMING}/template", json={"template_id": other_id})
        r = await c.post(f"/api/plans/{COMING}/template", json={"template_id": cleared})
        assert r.status_code == 200 and r.json()["plan"] is None, cleared


async def test_a_body_without_template_id_is_refused(route):
    site, c, other_id = route
    await c.post(f"/api/plans/{COMING}/template", json={"template_id": other_id})
    for body in ({}, {"when": "now", "fade_minutes": 0}):
        assert (await c.post(f"/api/plans/{COMING}/template", json=body)).status_code == 422
    assert site.main.plan(NINE.date().replace(month=10, day=5)).template_id == other_id  # the day keeps its choice


async def test_today_applies_and_answers(route, fake_ha):
    _, c, other_id = route
    r = await c.post(f"/api/plans/{TODAY}/template", json={"template_id": other_id, "fade_minutes": 0})
    assert r.json()["ok"] is True and fake_ha.calls != []


async def test_today_from_the_next_chapter_sends_nothing(route, fake_ha):
    _, c, other_id = route
    r = await c.post(f"/api/plans/{TODAY}/template", json={"template_id": other_id, "when": "next_chapter"})
    assert r.status_code == 200 and fake_ha.calls == []


async def test_unknown_template_is_refused(route):
    site, c, _ = route
    r = await c.post(f"/api/plans/{COMING}/template", json={"template_id": "gone"})
    assert r.status_code == 400 and "gone" in r.json()["detail"]
    assert site.main.plan(NINE.date().replace(month=10, day=5)) is None


async def test_own_chapters_need_replace_own(route):
    _, c, other_id = route
    await c.post(f"/api/plans/{COMING}/detach")
    assert (await c.post(f"/api/plans/{COMING}/template", json={"template_id": other_id})).status_code == 400
    r = await c.post(f"/api/plans/{COMING}/template", json={"template_id": other_id, "replace_own": True})
    assert r.status_code == 200


async def test_bad_date_and_bad_when(route):
    _, c, other_id = route
    assert (await c.post("/api/plans/soon/template", json={"template_id": other_id})).status_code == 400
    r = await c.post(f"/api/plans/{TODAY}/template", json={"template_id": other_id, "when": "later"})
    assert r.status_code == 400


async def test_the_cards_last_command_is_left_alone(route):
    site, c, other_id = route
    before = site.main.last_command
    await c.post(f"/api/plans/{COMING}/template", json={"template_id": other_id})
    assert site.main.last_command == before


async def test_another_storyline(route):
    _, c, _ = route
    r = await c.post(f"/api/plans/{COMING}/template", params={"storyline": "nope"}, json={})
    assert r.status_code == 404


async def test_a_pick_for_another_storyline_writes_its_plan(route):
    site, c, _ = route
    ext = site.engines["exterior"]
    night = {"id": "night", "name": "Night", "start": {"kind": "clock", "time": "00:00"}, "variants": [{"key": "on", "label": "On"}]}
    ext.store.put("template", "x_day", {"id": "x_day", "name": "Exterior day", "chapters": [night]})
    r = await c.post(f"/api/plans/{COMING}/template", params={"storyline": "exterior"}, json={"template_id": "x_day"})
    assert r.status_code == 200 and r.json()["plan"]["template_id"] == "x_day"
    day = NINE.date().replace(month=10, day=5)
    assert ext.plan(day).template_id == "x_day"
    assert site.main.plan(day) is None
