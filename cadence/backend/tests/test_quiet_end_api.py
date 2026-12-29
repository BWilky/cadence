"""What a save checks of an end "when the building is quiet": what it needs, that no start is of that kind, and that a
template (or a day with chapters of its own) which runs only when occupied has none. As for the other checks, only what is
new or changed is refused: a stored end that breaks a rule still saves unchanged."""

from __future__ import annotations

import json
from datetime import date, timedelta

import pytest

from cadence.models import CadenceScene, ChapterDef

from .test_presence import _block
from .test_storylines_api import _site_client

DAY = (date.today() + timedelta(days=1)).isoformat()
QUIET = {"kind": "quiet", "entity_id": "group:in_use", "quiet_minutes": 15, "earliest": "21:00", "latest": "04:00"}
AT_TEN = {"kind": "clock", "time": "22:00"}
NO_SENSOR = '"Evening" ends when the building is quiet: it needs a sensor'
NO_MINUTES = '"Evening" ends when the building is quiet: it needs a number of quiet minutes'
TOO_LONG = '"Evening" ends when the building is quiet: at most 1440 quiet minutes'
NO_LATEST = '"Evening" ends when the building is quiet: it needs a latest time'
NOT_A_START = '"Evening" cannot start when the building is quiet: only an end can'
OCCUPIED_ONLY = '"Evening" cannot end when the building is quiet while the template runs only when occupied'
DAY_OCCUPIED_ONLY = '"Evening" cannot end when the building is quiet while the day runs only when occupied'


@pytest.fixture
def client(store, fake_ha, tmp_path):
    """The web API of a site with one shared chapter, Evening, and an off scene."""
    _, c = _site_client(store, fake_ha, tmp_path)
    assert c.put("/api/chapters/evening", json=ChapterDef(id="evening", name="Evening").model_dump()).status_code == 200
    store.put("scene", "all_off", CadenceScene(id="all_off", name="All Off").model_dump())
    return c


def _place(id_: str = "p1", **kw) -> dict:
    return {"id": id_, "ref": "evening", "enabled": True, "start": {"kind": "clock", "time": "18:30"}, "hold": None, "end": QUIET, **kw}


def _template(*places: dict, **kw) -> dict:
    return {"id": "t1", "name": "Quiet day", "chapters": list(places), **kw}


def _day(*places: dict, **kw) -> dict:
    return {"date": DAY, "chapters": list(places), **kw}


def _put(c, doc: dict):
    """Save a template or a day. (Written out here, as the client's own `json=` refuses a number that is not finite.)"""
    path = f"/api/plans/{DAY}" if "date" in doc else "/api/templates/t1"
    return c.put(path, content=json.dumps(doc), headers={"content-type": "application/json"})


def _refused(c, doc: dict) -> str:
    r = _put(c, doc)
    assert r.status_code == 400, r.text
    return r.json()["detail"]


def _refused_everywhere(c, store, place: dict, detail: str) -> None:
    """On a template, among a day's own chapters and among its added ones; and nothing is stored."""
    for doc in (_template(place), _day(place), {"date": DAY, "extra_chapters": [place]}):
        assert _refused(c, doc) == detail
    assert store.get("template", "t1") is None and store.get("plan", DAY) is None


def _without(end: dict, key: str) -> dict:
    return {k: v for k, v in end.items() if k != key}


# ------------------------------------------------------------------------------------------------------ what is refused


def test_a_start_when_the_building_is_quiet_is_refused(client, store):
    _refused_everywhere(client, store, _place(start=QUIET, end=None), NOT_A_START)
    assert _put(client, _template(_place())).status_code == 200
    moved = {"date": DAY, "template_id": "t1", "chapter_overrides": [{"chapter_id": "p1", "start": QUIET}]}
    assert _refused(client, moved) == NOT_A_START  # nor can a day move a start to it


@pytest.mark.parametrize("end", [_without(QUIET, "entity_id"), {**QUIET, "entity_id": None}, {**QUIET, "entity_id": ""}])
def test_a_quiet_end_with_no_sensor_is_refused(client, store, end):
    _refused_everywhere(client, store, _place(end=end), NO_SENSOR)


@pytest.mark.parametrize("minutes", ["not sent", None, 0, -5, float("nan"), float("inf")])
def test_a_quiet_end_with_no_number_of_quiet_minutes_is_refused(client, store, minutes):
    end = _without(QUIET, "quiet_minutes") if minutes == "not sent" else {**QUIET, "quiet_minutes": minutes}
    _refused_everywhere(client, store, _place(end=end), NO_MINUTES)


@pytest.mark.parametrize("minutes", [1440.5, 1e300])
def test_a_quiet_end_with_more_than_a_day_of_quiet_minutes_is_refused(client, store, minutes):
    _refused_everywhere(client, store, _place(end={**QUIET, "quiet_minutes": minutes}), TOO_LONG)
    assert _put(client, _template(_place(end={**QUIET, "quiet_minutes": 1440}))).status_code == 200


@pytest.mark.parametrize("end", [_without(QUIET, "latest"), {**QUIET, "latest": None}])
def test_a_quiet_end_with_no_latest_time_is_refused(client, store, end):
    _refused_everywhere(client, store, _place(end=end), NO_LATEST)


def test_a_quiet_end_where_it_runs_only_when_occupied_is_refused(client, store):
    assert _refused(client, _template(_place(), presence=_block())) == OCCUPIED_ONLY
    assert _refused(client, _day(_place(), presence=_block())) == DAY_OCCUPIED_ONLY
    assert store.get("template", "t1") is None and store.get("plan", DAY) is None
    # stored with it switched on: an end changed to this kind is refused too
    for doc in (_template, _day):
        assert _put(client, doc(_place(end=AT_TEN), presence=_block())).status_code == 200
    assert _refused(client, _template(_place(), presence=_block())) == OCCUPIED_ONLY
    assert _refused(client, _day(_place(), presence=_block())) == DAY_OCCUPIED_ONLY
    # settings that are there but switched off refuse nothing
    for doc in (_template, _day):
        assert _put(client, doc(_place(), presence=_block(enabled=False))).status_code == 200


def test_switching_run_only_when_occupied_on_over_a_stored_quiet_end_is_refused(client, store):
    for doc, detail in ((_template, OCCUPIED_ONLY), (_day, DAY_OCCUPIED_ONLY)):
        assert _put(client, doc(_place())).status_code == 200
        assert _refused(client, doc(_place(), presence=_block())) == detail
        no_end = _without(_place(), "end")  # a page from before ends: the stored end is kept, and it is the same save
        assert _refused(client, doc(no_end, presence=_block())) == detail
    assert store.get("template", "t1")["presence"] is None and store.get("plan", DAY)["presence"] is None


def test_giving_a_day_its_own_chapters_switches_its_run_only_when_occupied_on(client, store):
    """A day's own setting means nothing while the day follows a template: stored on such a day it was not on, so a save that
    gives the day chapters of its own switches it on over the stored quiet end."""
    store.put("plan", DAY, {"date": DAY, "extra_chapters": [_place()], "presence": _block()})
    assert _put(client, {"date": DAY, "extra_chapters": [_place()], "presence": _block()}).status_code == 200
    assert _refused(client, _day(_place(), presence=_block())) == DAY_OCCUPIED_ONLY


# -------------------------------------------------------------------------------------------------------- what is saved


def test_a_quiet_end_saves_and_reads_back_with_its_minutes(client, store):
    r = _put(client, _template(_place(), _place("p2", end=AT_TEN)))
    assert r.status_code == 200
    got = next(t for t in client.get("/api/templates").json() if t["id"] == "t1")
    for doc in (r.json(), got, store.get("template", "t1")):
        assert {k: doc["chapters"][0]["end"][k] for k in QUIET} == QUIET
        assert "quiet_minutes" not in doc["chapters"][1]["end"] and "quiet_minutes" not in doc["chapters"][0]["start"]
    assert _put(client, _day(_place())).status_code == 200
    end = client.get(f"/api/plans/{DAY}").json()["chapters"][0]["end"]
    assert {k: end[k] for k in QUIET} == QUIET
    # "no sooner than" may be left out
    assert _put(client, _template(_place(end={**QUIET, "earliest": None}))).status_code == 200


def test_a_stored_quiet_end_with_no_latest_still_saves_unchanged(client, store):
    open_ended = _without(QUIET, "latest")
    for kind, id_, doc in (("template", "t1", _template), ("plan", DAY, _day)):
        store.put(kind, id_, doc(_place(end=open_ended)))
        assert _put(client, doc(_place(end=open_ended), _place("p2", end=AT_TEN))).status_code == 200
        assert store.get(kind, id_)["chapters"][0]["end"]["latest"] is None
        assert _refused(client, doc(_place(end={**open_ended, "quiet_minutes": 20}))) == NO_LATEST  # changed
        assert _refused(client, doc(_place(end=open_ended), _place("p2", end=open_ended))) == NO_LATEST  # on a new place


def test_a_stored_quiet_end_with_more_than_a_day_of_quiet_minutes_still_saves_unchanged(client, store):
    long = {**QUIET, "quiet_minutes": 5000}
    store.put("template", "t1", _template(_place(end=long)))
    assert _put(client, _template(_place(end=long), _place("p2", end=AT_TEN))).status_code == 200
    assert _refused(client, _template(_place(end={**long, "latest": "03:00"}))) == TOO_LONG  # changed


def test_a_stored_start_when_the_building_is_quiet_still_saves_unchanged(client, store):
    store.put("template", "t1", _template(_place(start=QUIET, end=None)))
    assert _put(client, _template(_place(start=QUIET, end=AT_TEN))).status_code == 200
    assert _refused(client, _template(_place(start={**QUIET, "quiet_minutes": 20}, end=AT_TEN))) == NOT_A_START


def test_a_quiet_end_stored_with_run_only_when_occupied_still_saves_unchanged(client, store):
    for kind, id_, doc, detail in (("template", "t1", _template, OCCUPIED_ONLY), ("plan", DAY, _day, DAY_OCCUPIED_ONLY)):
        store.put(kind, id_, doc(_place(), presence=_block()))
        assert _put(client, doc(_place(), _place("p2", end=AT_TEN), presence=_block(fade_off_minutes=5))).status_code == 200
        assert _refused(client, doc(_place(end={**QUIET, "quiet_minutes": 20}), presence=_block())) == detail


def test_a_page_that_sends_no_end_keeps_the_stored_quiet_end(client, store):
    for kind, id_, doc in (("template", "t1", _template), ("plan", DAY, _day)):
        assert _put(client, doc(_place())).status_code == 200
        assert _put(client, doc(_without(_place(), "end"))).status_code == 200
        end = store.get(kind, id_)["chapters"][0]["end"]
        assert {k: end[k] for k in QUIET} == QUIET
        assert _put(client, doc(_place(end=None))).status_code == 200  # null sent takes it away
        assert store.get(kind, id_)["chapters"][0]["end"] is None
