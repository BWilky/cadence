"""A named condition switched on or off by hand for a date, for the whole site (rules 14 and 15 of 0.26.0).

What is switched is one document in the site's own store (`{date: {condition id: true | false}}`), read once and kept in
memory, shared by every storyline's engine. A switch answers for its condition on that date in every judging call. For
today it judges the day again in every storyline whose rules use it, on its next tick: also after "decide by", also a
decision that read a sensor, and also a day no rule took; the new template comes in as a replaced decision's does. A day
planned by hand is never touched. A date ahead changes nothing stored: it is there when that day is judged. Dates more
than a week back are refused and dropped; a condition that no longer exists is ignored and dropped. A site with no named
condition reads and writes nothing more."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cadence.api import routes
from cadence.config import Options
from cadence.engine import engine as engine_module
from cadence.engine.engine import KIND_TEMPLATE
from cadence.engine.site import Site
from cadence.models import Chapter, ChapterStart, NamedCondition, Template, TemplateRule, Variant
from cadence.seed import load_seed

from .conftest import make_engine
from .test_engine import _freeze
from .test_rejudge import (
    DAY,
    EVERY_DAY,
    GUESTS,
    SOUTH,
    WEEKDAYS,
    _at,
    _cal,
    _client,
    _decision,
    _extras,
    _named,
    _posts,
    _said,
    _sent,
    _site,
    _stale,
    _tick,
    _weekdays,
)

GROUP_IN = NamedCondition(id="group_in", name="Group in", conditions=[_cal()])
QUIET_WEEK = NamedCondition(id="quiet_week", name="Quiet week", by_hand=True)
GROUP = TemplateRule(id="group", name="Group", template_id="standard_day", conditions=[_named("group_in")], set_occupied=True, note="Group in")
QUIET = TemplateRule(id="quiet", name="Quiet", template_id="vacant", conditions=[_named("quiet_week")])
STANDARD = TemplateRule(id="standard", name="Standard", template_id="standard_day", conditions=[_weekdays()])
ISO = DAY.isoformat()


@pytest.fixture
def eng(store, fake_ha, tmp_path):
    load_seed(store, "starter")
    fake_ha.config["time_zone"] = "Etc/GMT+7"
    return make_engine(store, fake_ha, tmp_path)


def _doc(store) -> dict | None:
    return store.get("by_hand", "main")


def _switch_lines(store) -> list[str]:
    """Activity's lines for switches, oldest first, with the storyline they were said in (None: main)."""
    return [e["message"] for e in reversed(store.recent_log(1000)) if e["kind"] == "condition"]


def _rule_lines(store, storyline: str | None = None) -> list[str]:
    log = reversed(store.recent_log(1000))
    return [e["message"] for e in log if e["kind"] == "rule" and e["level"] == "info" and e.get("storyline") == storyline]


def _by_hand(eng, d: date = DAY) -> dict[str, bool]:
    """The answers the judging takes for `d`."""
    return eng._switched_by_hand(d, eng._named_conditions(eng.settings()))


def _put(c, cid: str, day: str, value) -> object:
    return c.put(f"/api/conditions/{cid}/by-hand", json={"date": day, "value": value})


# ---------------------------------------------------------------------------------------------------- on, off and back


async def test_switched_on_off_and_back_for_today_through_the_route(eng, fake_ha, store):
    """Before "decide by": on replaces "Weekdays" with "Group" from the next chapter; off puts "Weekdays" back at once
    (Vacant has nothing left to start); back to its own rules changes nothing more (no booking: "Group in" does not hold)."""
    _site(eng, GROUP, WEEKDAYS, named=(GROUP_IN,))
    await _tick(eng, DAY, 0, 5)
    assert _decision(eng) == ["weekdays", "vacant", True, {"occupied": False, "note": "Quiet day"}]
    await _tick(eng, DAY, 9, 30)
    c = _client(eng)
    n = len(fake_ha.calls)
    r = _put(c, "group_in", ISO, True)
    assert r.status_code == 200 and r.json() == {"date": ISO, "by_hand": {"group_in": True}}
    assert _doc(store) == {ISO: {"group_in": True}}
    assert _switch_lines(store) == ["Group in: switched on by hand for Sep 22"]
    assert _by_hand(eng) == {"group_in": True}
    assert _sent(fake_ha, n) == []  # the switch sends nothing: the tick judges
    await _tick(eng, DAY, 10, 0)
    assert _decision(eng) == ["group", "standard_day", True, {"occupied": True, "note": "Group in"}]
    assert _extras(eng) == [True, "default", "Group in"]
    assert _said(eng)[1:] == ["2026-09-22: now 'Standard day' (Group), was 'Vacant' (Weekdays): switched on by hand, from the next chapter"]
    assert _sent(fake_ha, n) == [] and eng.applied["deferred"] and eng.last_status.template_id == "standard_day"

    r = _put(c, "group_in", ISO, False)
    assert r.json() == {"date": ISO, "by_hand": {"group_in": False}} and _doc(store) == {ISO: {"group_in": False}}
    await _tick(eng, DAY, 10, 30)
    assert _decision(eng) == ["weekdays", "vacant", True, {"occupied": False, "note": "Quiet day"}]
    assert _said(eng)[2:] == ["2026-09-22: now 'Vacant' (Weekdays), was 'Standard day' (Group): Tuesday, at once"]
    assert eng.applied["chapter_id"] == "security" and not eng.applied.get("deferred")

    r = _put(c, "group_in", ISO, None)
    assert r.json() == {"date": ISO, "by_hand": {}} and _doc(store) == {}
    n = len(fake_ha.calls)
    await _tick(eng, DAY, 11, 0)
    assert _decision(eng)[:2] == ["weekdays", "vacant"] and len(_said(eng)) == 3 and _sent(fake_ha, n) == []
    assert _switch_lines(store) == [
        "Group in: switched on by hand for Sep 22",
        "Group in: switched off by hand for Sep 22",
        "Group in: back to its own rules for Sep 22",
    ]


async def test_a_switch_after_decide_by_judges_the_day_again(eng, fake_ha, store):
    """A person did it: after "decide by" (12:00) the day is judged again too, and the new template comes in as a replaced
    decision's does. A calendar booking at the same time would change nothing (Task 4)."""
    _site(eng, GROUP, WEEKDAYS, named=(GROUP_IN,))
    await _tick(eng, DAY, 0, 5)
    await _tick(eng, DAY, 12, 59)
    assert _put(_client(eng), "group_in", ISO, True).status_code == 200
    n = len(fake_ha.calls)
    await _tick(eng, DAY, 13, 0)
    assert _decision(eng) == ["group", "standard_day", True, {"occupied": True, "note": "Group in"}]
    assert _said(eng)[1:] == ["2026-09-22: now 'Standard day' (Group), was 'Vacant' (Weekdays): switched on by hand, from the next chapter"]
    assert _sent(fake_ha, n) == [] and eng.applied["deferred"]
    await _tick(eng, DAY, 13, 1)
    assert len(_said(eng)) == 2  # judged once for one switch


async def test_a_settled_decision_is_judged_again_by_a_switch(eng, fake_ha):
    """A sensor rule above settles the decision (`ahead` False): a calendar never judges it again, a switch does, once."""
    _site(eng, GUESTS, GROUP, WEEKDAYS, named=(GROUP_IN,))
    await _tick(eng, DAY, 0, 5)
    assert _decision(eng) == ["weekdays", "vacant", False, {"occupied": False, "note": "Quiet day"}]
    assert await eng.handle_command({"command": "condition", "id": "group_in", "value": "on"})
    assert eng.last_command["message"] == "Group in: switched on by hand for Sep 22"
    await _tick(eng, DAY, 9, 0)
    assert _decision(eng) == ["group", "standard_day", False, {"occupied": True, "note": "Group in"}]
    assert len(_said(eng)) == 2


async def test_a_switch_takes_a_day_no_rule_had_taken(eng, fake_ha):
    """After "decide by", on the default with no decision: switched on, "Group" takes the day, as a replacement would come
    in; switched off again, the day goes back to the default. A person can always undo their switch."""
    _site(eng, GROUP, default="vacant", named=(GROUP_IN,))
    await _tick(eng, DAY, 0, 5)
    assert eng.plan(DAY) is None
    await _tick(eng, DAY, 14, 0)
    c = _client(eng)
    _put(c, "group_in", ISO, True)
    await _tick(eng, DAY, 14, 1)
    assert _decision(eng) == ["group", "standard_day", True, {"occupied": True, "note": "Group in"}]
    assert _said(eng) == ["2026-09-22: now 'Standard day' (Group), was 'Vacant' (the default): switched on by hand, from the next chapter"]
    _put(c, "group_in", ISO, False)
    await _tick(eng, DAY, 14, 2)
    assert eng.plan(DAY) is None
    assert _said(eng)[1:] == ["2026-09-22: now 'Vacant' (the default), was 'Standard day' (Group): switched off by hand, at once"]


async def test_a_switch_waits_while_a_rule_above_cannot_tell(eng, fake_ha):
    """Rule 8 still holds: while a rule above the one that would win cannot tell (the south calendar unread), the decision
    stays; the switch is judged on each tick until it can, then once."""
    south = TemplateRule(id="south", name="South booked", template_id="standard_day", conditions=[_cal(calendars=(SOUTH,))])
    _site(eng, south, GROUP, WEEKDAYS, named=(GROUP_IN,))
    await _tick(eng, DAY, 0, 5)
    fake_ha.unanswered_calendars.add(SOUTH)
    _stale(eng)
    await _tick(eng, DAY, 13, 0)
    _put(_client(eng), "group_in", ISO, True)
    for mm in (1, 2):
        await _tick(eng, DAY, 13, mm)
        assert _decision(eng)[:2] == ["weekdays", "vacant"] and len(_said(eng)) == 1
    fake_ha.unanswered_calendars.discard(SOUTH)
    _stale(eng)
    await _tick(eng, DAY, 13, 20)
    assert _decision(eng)[:2] == ["group", "standard_day"]
    assert _said(eng)[1:] == ["2026-09-22: now 'Standard day' (Group), was 'Vacant' (Weekdays): switched on by hand, from the next chapter"]
    await _tick(eng, DAY, 13, 21)
    assert len(_said(eng)) == 2


# ---------------------------------------------------------------------------------------------------- a date ahead


async def test_a_switch_for_a_date_ahead_changes_nothing_stored_until_that_day(eng, fake_ha, store):
    _site(eng, GROUP, WEEKDAYS, named=(GROUP_IN,))
    await _tick(eng, DAY, 0, 5)
    nxt = DAY + timedelta(days=1)
    before = eng.plan(DAY).model_dump()
    assert await eng.handle_command({"command": "condition", "id": "group_in", "date": nxt.isoformat(), "value": "on"})
    assert eng.last_command["message"] == "Group in: switched on by hand for Sep 23"
    assert _doc(store) == {nxt.isoformat(): {"group_in": True}}
    await _tick(eng, DAY, 0, 5)  # the same minute: the coming days are worked out again at once, not a minute later
    day = next(d for d in _posts(fake_ha, "sensor.cadence_days")[-1]["days"] if d["date"] == nxt.isoformat())
    assert day["template_id"] == "standard_day"
    await _tick(eng, DAY, 10, 0)
    assert eng.plan(nxt) is None and eng.plan(DAY).model_dump() == before and len(_said(eng)) == 1
    assert _by_hand(eng, nxt) == {"group_in": True} and _by_hand(eng) == {}
    ahead = eng._decide(nxt, eng.settings(), None)
    assert [ahead["rule_id"], ahead["template_id"], ahead["predicted"]] == ["group", "standard_day", True]
    await _tick(eng, nxt, 0, 5)
    assert _decision(eng, nxt) == ["group", "standard_day", True, {"occupied": True, "note": "Group in"}]
    assert eng.plan(nxt).decision.why == "switched on by hand"


# ---------------------------------------------------------------------------------------------------- left alone


async def test_a_day_planned_by_hand_is_never_touched(eng, fake_ha):
    _site(eng, GROUP, WEEKDAYS, named=(GROUP_IN,))
    await _tick(eng, DAY, 0, 5)
    ok, _ = await eng.swap_template({"template_id": "vacant", "when": "next_chapter"}, source="the app")
    assert ok
    before = eng.plan(DAY).model_dump()
    _put(_client(eng), "group_in", ISO, True)
    await _tick(eng, DAY, 10, 0)
    assert eng.plan(DAY).model_dump() == before and len(_said(eng)) == 1 and eng.last_status.template_kind == "custom"
    eng.detach_day(DAY)
    before = eng.plan(DAY).model_dump()
    _put(_client(eng), "group_in", ISO, False)
    await _tick(eng, DAY, 10, 1)
    assert eng.plan(DAY).model_dump() == before and len(_said(eng)) == 1


async def test_a_switch_that_changes_nothing_says_only_its_own_line(eng, fake_ha, store, monkeypatch):
    """Off when it does not hold anyway: stored and said, nothing judged differently, saved, sent or said by the rules. The
    same value again: nothing at all. A condition no rule of the storyline uses: the day is not judged."""
    _site(eng, GROUP, WEEKDAYS, named=(GROUP_IN, QUIET_WEEK))
    await _tick(eng, DAY, 0, 5)
    before = eng.plan(DAY).model_dump()
    c = _client(eng)
    _put(c, "group_in", ISO, False)
    n = len(fake_ha.calls)
    await _tick(eng, DAY, 10, 0)
    assert eng.plan(DAY).model_dump() == before and len(_said(eng)) == 1 and _sent(fake_ha, n) == []
    puts: list = []
    real_put = store.put
    monkeypatch.setattr(store, "put", lambda kind, id_, body: (puts.append(kind), real_put(kind, id_, body)))
    assert _put(c, "group_in", ISO, False).status_code == 200
    assert "by_hand" not in puts and _switch_lines(store) == ["Group in: switched off by hand for Sep 22"]
    taken: list = []
    real_take = eng._take
    monkeypatch.setattr(eng, "_take", lambda *a, **k: (taken.append(a), real_take(*a, **k))[1])
    _put(c, "quiet_week", ISO, True)
    await _tick(eng, DAY, 10, 1)
    assert taken == [] and len(_said(eng)) == 1


# ---------------------------------------------------------------------------------------------------- by hand only


async def test_a_by_hand_only_condition_holds_only_when_switched_on(eng, fake_ha):
    _site(eng, QUIET, STANDARD, named=(QUIET_WEEK,))
    await _tick(eng, DAY, 0, 5)
    assert _decision(eng) == ["standard", "standard_day", True, {}]
    assert eng._take(DAY, eng.settings())[2]["quiet"] == "not switched on"
    assert await eng.handle_command({"command": "condition", "name": "Quiet week", "value": True})  # a script's `on`
    assert _by_hand(eng) == {"quiet_week": True}
    await _tick(eng, DAY, 10, 0)
    assert _decision(eng) == ["quiet", "vacant", True, {}]
    assert _said(eng)[1:] == ["2026-09-22: now 'Vacant' (Quiet), was 'Standard day' (Standard): switched on by hand, at once"]
    nxt = eng._decide(DAY + timedelta(days=1), eng.settings(), None)
    assert nxt["rule_id"] == "standard"  # only the date it is switched on for


# ---------------------------------------------------------------------------------------------------- two storylines


def _exterior(ext, fake_ha) -> None:
    """The exterior's own scenes and templates: "Exterior day" and "Exterior group", one chapter at 00:00 each."""
    for sid, name in (("x_night", "Night"), ("x_late", "Late")):
        ext.store.put("scene", sid, {"id": sid, "name": name, "ha_scenes": [{"entity_id": f"scene.{sid}", "led_entity": f"switch.led_{sid}"}]})
        fake_ha.set(f"switch.led_{sid}", "off")
    for tid, name, scene in (("x_day", "Exterior day", "x_night"), ("x_group", "Exterior group", "x_late")):
        ch = Chapter(id="c", name=name, start=ChapterStart(kind="clock", time="00:00"), variants=[Variant(key="on", label="On", scene_ids=[scene])])
        ext.store.put(KIND_TEMPLATE, tid, Template(id=tid, name=name, chapters=[ch]).model_dump())
    s = ext.settings()
    s.default_template_id = "x_day"
    s.auto_source = "always"
    s.rules = [
        TemplateRule(id="x_group", name="Outside group", template_id="x_group", conditions=[_named("group_in")]),
        TemplateRule(id="x_every", name="Every day outside", template_id="x_day"),
    ]
    s.rule_scan_until = "12:00"
    ext.save_settings(s)


def _two(store, fake_ha, tmp_path) -> Site:
    load_seed(store, "starter")
    fake_ha.config["time_zone"] = "Etc/GMT+7"
    store.put("storyline", "exterior", {"id": "exterior", "name": "Exterior"})
    site = Site(fake_ha, store, Options(dry_run=False, data_dir=tmp_path), lambda e: None)  # type: ignore[arg-type]
    for e in site.engines.values():
        e._on_connection(True)
    _site(site.main, GROUP, WEEKDAYS, decide_by="10:00", named=(GROUP_IN,))
    _exterior(site.engine("exterior"), fake_ha)
    for e in site.engines.values():
        _freeze(e, _at(DAY, 0, 0))
    return site


def _site_client(site: Site) -> TestClient:
    app = FastAPI()
    app.include_router(routes.build_router(site))
    return TestClient(app)


async def test_one_switch_reaches_every_storyline_each_by_its_own_rules(store, fake_ha, tmp_path):
    site = _two(store, fake_ha, tmp_path)
    main, ext = site.main, site.engine("exterior")
    assert main.switches is ext.switches is site.switches
    for e in (main, ext):
        await _tick(e, DAY, 0, 5)
    assert _decision(main)[:2] == ["weekdays", "vacant"] and _decision(ext)[:2] == ["x_every", "x_day"]
    r = _put(_site_client(site), "group_in", ISO, True)  # no storyline named: the site's
    assert r.status_code == 200 and r.json()["by_hand"] == {"group_in": True}
    assert _switch_lines(store) == ["Group in: switched on by hand for Sep 22"]
    assert [e.get("storyline") for e in store.recent_log(1000) if e["kind"] == "condition"] == [None]  # main's log
    for e in (main, ext):
        await _tick(e, DAY, 13, 0)  # after both "decide by" times
    assert _decision(main) == ["group", "standard_day", True, {"occupied": True, "note": "Group in"}]
    assert _decision(ext) == ["x_group", "x_group", True, {}]
    assert _rule_lines(store)[1:] == ["2026-09-22: now 'Standard day' (Group), was 'Vacant' (Weekdays): switched on by hand, from the next chapter"]
    assert _rule_lines(store, "exterior")[1:] == [
        "2026-09-22: now 'Exterior group' (Outside group), was 'Exterior day' (Every day outside): switched on by hand, at once"
    ]
    assert ext.applied["chapter_id"] == "c" and ext.last_status.template_id == "x_group"
    r = _site_client(site).put("/api/conditions/group_in/by-hand", params={"storyline": "exterior"}, json={"date": ISO, "value": None})
    assert r.status_code == 200  # through the exterior's engine: the same, for both
    for e in (main, ext):
        await _tick(e, DAY, 13, 5)
    assert _decision(main)[:2] == ["weekdays", "vacant"] and _decision(ext)[:2] == ["x_every", "x_day"]


async def test_a_switch_through_another_storyline_is_the_site_s(store, fake_ha, tmp_path):
    site = _two(store, fake_ha, tmp_path)
    for e in site.engines.values():
        await _tick(e, DAY, 9, 0)
    assert site.main._days_made is not None
    c = _site_client(site)
    r = c.put("/api/conditions/group_in/by-hand", params={"storyline": "exterior"}, json={"date": ISO, "value": True})
    assert r.status_code == 200
    assert c.get("/api/conditions/by-hand", params={"from": ISO}).json() == {ISO: {"group_in": True}}
    assert _switch_lines(store) == ["Group in: switched on by hand for Sep 22"]
    assert [e.get("storyline") for e in store.recent_log(1000) if e["kind"] == "condition"] == [None]
    assert _by_hand(site.main) == _by_hand(site.engine("exterior")) == {"group_in": True}
    assert site.main._days_made is None  # every storyline works out its coming days again on its next tick


# ---------------------------------------------------------------------------------------------------- the route


async def test_the_route_s_answers_errors_and_pruning(eng, fake_ha, store):
    _site(eng, GROUP, WEEKDAYS, named=(GROUP_IN,))
    stored = {"2026-09-14": {"group_in": True}, "2026-09-15": {"group_in": False}, "2026-09-24": {"gone": True, "group_in": True}}
    store.put("by_hand", "main", stored)
    await _tick(eng, DAY, 9, 0)
    c = _client(eng)
    assert _put(c, "group_in", "2026-09-14", True).status_code == 400  # eight days back
    r = _put(c, "nope", ISO, True)
    assert r.status_code == 404 and r.json()["detail"] == "unknown condition: nope"
    for bad in ("22/09/2026", "2026-02-30", ""):
        assert _put(c, "group_in", bad, True).status_code == 400, bad
    assert c.put("/api/conditions/group_in/by-hand", json={"date": ISO}).status_code == 422  # value must be sent
    assert _doc(store)["2026-09-14"] == {"group_in": True}  # nothing refused was written
    r = _put(c, "group_in", "2026-09-15", True)  # seven days back: allowed
    assert r.status_code == 200 and r.json() == {"date": "2026-09-15", "by_hand": {"group_in": True}}
    assert _doc(store) == {"2026-09-15": {"group_in": True}, "2026-09-24": {"group_in": True}}  # old date and "gone" dropped
    assert _put(c, "group_in", "2027-09-22", False).status_code == 200  # no limit ahead
    late = DAY + timedelta(days=61)
    for d in (late, late + timedelta(days=1)):
        _put(c, "group_in", d.isoformat(), True)
    assert c.get("/api/conditions/by-hand", params={"from": "2026-09-15", "days": 10}).json() == {
        "2026-09-15": {"group_in": True},
        "2026-09-24": {"group_in": True},
    }
    assert c.get("/api/conditions/by-hand").json() == {}  # today alone
    far = c.get("/api/conditions/by-hand", params={"from": ISO, "days": 1000}).json()
    assert list(far) == ["2026-09-24", late.isoformat()]  # 62 days at the most
    assert c.get("/api/conditions/by-hand", params={"days": 0}).status_code == 400
    assert c.get("/api/conditions/by-hand", params={"from": "soon"}).status_code == 400


async def test_a_switch_for_a_condition_that_was_removed_is_ignored_and_dropped(eng, fake_ha, store, monkeypatch):
    _site(eng, GROUP, WEEKDAYS, named=(GROUP_IN,))
    store.put("by_hand", "main", {ISO: {"gone": True, "group_in": False}})
    seen: list = []
    real = engine_module.match_rule

    def spy(*a, **k):
        seen.append((a[1], k.get("by_hand")))
        return real(*a, **k)

    monkeypatch.setattr(engine_module, "match_rule", spy)
    await _tick(eng, DAY, 0, 5)
    today = [h for d, h in seen if d == DAY]
    assert today and all(h == {"group_in": False} for h in today)
    assert all(h == {} for d, h in seen if d != DAY)
    assert _decision(eng)[:2] == ["weekdays", "vacant"]
    c = _client(eng)
    assert c.get("/api/conditions/by-hand", params={"from": ISO}).json() == {ISO: {"group_in": False}}
    assert _put(c, "gone", ISO, None).status_code == 404
    assert not await eng.handle_command({"command": "condition", "id": "gone", "value": "off"})
    assert eng.last_command["message"] == "Unknown condition 'gone'"
    _put(c, "group_in", ISO, None)
    assert _doc(store) == {}


# ---------------------------------------------------------------------------------------------------- the command


async def test_the_condition_command(eng, fake_ha, store):
    _site(eng, GROUP, WEEKDAYS, named=(GROUP_IN,))
    await _tick(eng, DAY, 9, 0)

    async def run(**data) -> tuple[bool, str]:
        ok = await eng.handle_command({"command": "condition", **data})
        return ok, eng.last_command["message"]

    assert await run(name="Group in", value="on") == (True, "Group in: switched on by hand for Sep 22")  # today by default
    assert await run(id="group_in", date="2026-09-25", value="OFF") == (True, "Group in: switched off by hand for Sep 25")
    assert await run(id="group_in", value=True) == (True, "Group in: switched on by hand for Sep 22")  # as it was: nothing
    assert _doc(store) == {ISO: {"group_in": True}, "2026-09-25": {"group_in": False}}
    assert await run(id="group_in", value="auto", date="") == (True, "Group in: back to its own rules for Sep 22")
    assert _doc(store) == {"2026-09-25": {"group_in": False}}
    assert _switch_lines(store) == [
        "Group in: switched on by hand for Sep 22",
        "Group in: switched off by hand for Sep 25",
        "Group in: back to its own rules for Sep 22",
    ]
    refused = [
        ({"name": "group in", "value": "on"}, "Unknown condition 'group in'"),  # a name is matched exactly
        ({"value": "on"}, "Send the condition's id or name"),
        ({"id": "group_in", "value": "maybe"}, "value must be on, off or auto, not 'maybe'"),
        ({"id": "group_in"}, "value must be on, off or auto, not None"),
        ({"id": "group_in", "value": "on", "date": "tomorrow"}, "date must be YYYY-MM-DD, not 'tomorrow'"),
        ({"id": "group_in", "value": "on", "date": "2026-09-01"}, "2026-09-01 is more than 7 days ago"),
    ]
    for data, message in refused:
        assert await run(**data) == (False, message)
    warned = [e["message"] for e in reversed(store.recent_log(1000)) if e["kind"] == "command" and e["level"] == "warning"]
    assert warned == [f"Condition command refused: {m}" for _, m in refused]
    assert _doc(store) == {"2026-09-25": {"group_in": False}}


# ---------------------------------------------------------------------------------------------------- a restart


async def test_a_restart_keeps_the_switches_and_judges_nothing_twice(eng, fake_ha, store, tmp_path, monkeypatch):
    _site(eng, GROUP, WEEKDAYS, named=(GROUP_IN,))
    await _tick(eng, DAY, 0, 5)
    c = _client(eng)
    nxt = (DAY + timedelta(days=1)).isoformat()
    _put(c, "group_in", ISO, True)
    _put(c, "group_in", nxt, True)
    await _tick(eng, DAY, 13, 0)
    assert _decision(eng)[:2] == ["group", "standard_day"] and len(_said(eng)) == 2
    again = make_engine(store, fake_ha, tmp_path)
    assert _by_hand(again) == {"group_in": True}
    taken: list = []
    real_take = again._take
    monkeypatch.setattr(again, "_take", lambda *a, **k: (taken.append(a), real_take(*a, **k))[1])
    await _tick(again, DAY, 13, 10)
    assert taken == []  # the switches as stored are taken as judged: the day is not judged again for them
    assert _said(again) == [] and _decision(again) == ["group", "standard_day", True, {"occupied": True, "note": "Group in"}]
    await _tick(again, DAY + timedelta(days=1), 0, 5)
    assert _decision(again, DAY + timedelta(days=1))[:2] == ["group", "standard_day"]


# ---------------------------------------------------------------------------------------------------- nothing switched

# Store reads over a hundred ticks for a site with no named condition, recorded at f5069ed (the commit before this task)
# with this test's own counting; the same at this task's commit.
READS_AS_BEFORE: dict[str, dict[str, int]] = {
    "starter": {"away": 200, "lamp_group": 6, "lamp_scene": 2, "plan": 5504, "scene": 104, "settings": 1606, "template": 5002},
    "rules": {"away": 200, "lamp_group": 3, "lamp_scene": 1, "plan": 5601, "scene": 102, "settings": 1705, "template": 5002},
}


@pytest.mark.parametrize("case", ["starter", "rules"])
async def test_a_site_with_no_named_condition_reads_and_writes_nothing_more(eng, fake_ha, store, monkeypatch, case):
    if case == "rules":
        _site(eng, EVERY_DAY, WEEKDAYS)
    reads: dict[str, int] = {}
    puts: list[str] = []
    for name in ("get", "list", "list_range", "keyed"):
        real = getattr(store, name)

        def counted(kind, *a, _real=real, **k):
            reads[kind] = reads.get(kind, 0) + 1
            return _real(kind, *a, **k)

        monkeypatch.setattr(store, name, counted)
    real_put = store.put
    monkeypatch.setattr(store, "put", lambda kind, id_, body: (puts.append(kind), real_put(kind, id_, body)))
    start = datetime(DAY.year, DAY.month, DAY.day, 8, 0)
    for i in range(100):
        t = start + timedelta(minutes=i)
        await _tick(eng, t.date(), t.hour, t.minute)
    assert reads == READS_AS_BEFORE[case], sorted(reads.items())  # the switches never read: no "by_hand"
    assert "by_hand" not in puts
    monkeypatch.undo()
    assert store.get("by_hand", "main") is None


async def test_a_site_with_no_named_condition_starts_with_no_new_document(store, fake_ha, tmp_path):
    load_seed(store, "starter")
    puts: list[str] = []
    real_put = store.put
    store.put = lambda kind, id_, body: (puts.append(kind), real_put(kind, id_, body))  # type: ignore[method-assign]
    site = Site(fake_ha, store, Options(dry_run=False, data_dir=tmp_path), lambda e: None)  # type: ignore[arg-type]
    site.main._on_connection(True)
    await _tick(site.main, DAY, 8, 0)
    assert "by_hand" not in puts and store.get("by_hand", "main") is None
