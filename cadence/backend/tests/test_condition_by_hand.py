"""A named condition switched on or off by hand for a date, for the whole site (rules 14 and 15 of 0.26.0).

What is switched is one document in the site's own store (`{date: {condition id: true | false}}`), read once and kept in
memory, shared by every storyline's engine. A switch answers for its condition on that date in every judging call. For
today it judges the day again in every storyline whose rules use it, on its next tick: also after "decide by", also a
decision that read a sensor, and also a day no rule took; the new template comes in as a replaced decision's does. A day
planned by hand is never touched. A date ahead changes nothing stored: it is there when that day is judged. Dates more
than a week back are refused and dropped; a condition that no longer exists is ignored and dropped. A site with no named
condition reads and writes nothing more.

A switch is judged by its own effect: the day judged with the switches as the storyline last saw them and with the new
ones, everything else as it is now; only when the winners differ does the new one come in. Before "decide by" a day no
rule took is left to the ordinary scan. What each storyline has seen of today's switches survives a restart."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cadence.api import routes
from cadence.config import Options
from cadence.engine.day import decision
from cadence.engine.day.rules import named_conditions
from cadence.engine.engine import KIND_TEMPLATE
from cadence.engine.site import Site
from cadence.models import Chapter, ChapterStart, NamedCondition, Template, TemplateRule, Variant
from cadence.seed import load_seed
from cadence.services import commands, planner, rule_checks

from .conftest import FakeHA, make_engine
from .test_engine import _freeze, _security_template
from .test_rejudge import (
    DAY,
    EVERY_DAY,
    GUESTS,
    SOUTH,
    WEEKDAYS,
    _at,
    _booking,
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
    return eng.conditions.by_hand(d, named_conditions(eng.settings()))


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
    assert _extras(eng) == [True, "Group in"]
    assert _said(eng)[1:] == ["2026-09-22: now 'Standard day' (Group), was 'Vacant' (Weekdays): switched on by hand, from the next chapter"]
    assert _sent(fake_ha, n) == [] and eng.look_on.record["deferred"] and eng.last_status.template_id == "standard_day"

    r = _put(c, "group_in", ISO, False)
    assert r.json() == {"date": ISO, "by_hand": {"group_in": False}} and _doc(store) == {ISO: {"group_in": False}}
    await _tick(eng, DAY, 10, 30)
    assert _decision(eng) == ["weekdays", "vacant", True, {"occupied": False, "note": "Quiet day"}]
    assert _said(eng)[2:] == ["2026-09-22: now 'Vacant' (Weekdays), was 'Standard day' (Group): Tuesday, at once"]
    assert eng.look_on.record["chapter_id"] == "security" and not eng.look_on.record.get("deferred")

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
    assert _sent(fake_ha, n) == [] and eng.look_on.record["deferred"]
    await _tick(eng, DAY, 13, 1)
    assert len(_said(eng)) == 2  # judged once for one switch


async def test_a_settled_decision_is_judged_again_by_a_switch(eng, fake_ha):
    """A sensor rule above settles the decision (`ahead` False): a calendar never judges it again, a switch does, once."""
    _site(eng, GUESTS, GROUP, WEEKDAYS, named=(GROUP_IN,))
    await _tick(eng, DAY, 0, 5)
    assert _decision(eng) == ["weekdays", "vacant", False, {"occupied": False, "note": "Quiet day"}]
    assert await commands.handle(eng, {"command": "condition", "id": "group_in", "value": "on"})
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
    assert await commands.handle(eng, {"command": "condition", "id": "group_in", "date": nxt.isoformat(), "value": "on"})
    assert eng.last_command["message"] == "Group in: switched on by hand for Sep 23"
    assert _doc(store) == {nxt.isoformat(): {"group_in": True}}
    await _tick(eng, DAY, 0, 5)  # the same minute: the coming days are worked out again at once, not a minute later
    day = next(d for d in _posts(fake_ha, "sensor.cadence_days")[-1]["days"] if d["date"] == nxt.isoformat())
    assert day["template_id"] == "standard_day"
    await _tick(eng, DAY, 10, 0)
    assert eng.plan(nxt) is None and eng.plan(DAY).model_dump() == before and len(_said(eng)) == 1
    assert _by_hand(eng, nxt) == {"group_in": True} and _by_hand(eng) == {}
    ahead = eng.decision.decide(nxt, eng.settings(), None)
    assert [ahead.rule_id, ahead.template_id, ahead.predicted] == ["group", "standard_day", True]
    await _tick(eng, nxt, 0, 5)
    assert _decision(eng, nxt) == ["group", "standard_day", True, {"occupied": True, "note": "Group in"}]
    assert eng.plan(nxt).decision.why == "switched on by hand"


# ---------------------------------------------------------------------------------------------------- left alone


async def test_a_day_planned_by_hand_is_never_touched(eng, fake_ha):
    _site(eng, GROUP, WEEKDAYS, named=(GROUP_IN,))
    await _tick(eng, DAY, 0, 5)
    ok, _ = await eng.template_change.ask({"template_id": "vacant", "when": "next_chapter"}, source="the app")
    assert ok
    before = eng.plan(DAY).model_dump()
    _put(_client(eng), "group_in", ISO, True)
    await _tick(eng, DAY, 10, 0)
    assert eng.plan(DAY).model_dump() == before and len(_said(eng)) == 1 and eng.last_status.template_kind == "custom"
    planner.detach_day(eng, DAY)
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
    real_take = eng.rules_today.take
    monkeypatch.setattr(eng.rules_today, "take", lambda *a, **k: (taken.append(a), real_take(*a, **k))[1])
    _put(c, "quiet_week", ISO, True)
    await _tick(eng, DAY, 10, 1)
    assert taken == [] and len(_said(eng)) == 1


# ---------------------------------------------------------------------------------------------------- by hand only


async def test_a_by_hand_only_condition_holds_only_when_switched_on(eng, fake_ha):
    _site(eng, QUIET, STANDARD, named=(QUIET_WEEK,))
    await _tick(eng, DAY, 0, 5)
    assert _decision(eng) == ["standard", "standard_day", True, {}]
    assert eng.rules_today.take(DAY, eng.settings())[2]["quiet"] == "not switched on"
    assert await commands.handle(eng, {"command": "condition", "name": "Quiet week", "value": True})  # a script's `on`
    assert _by_hand(eng) == {"quiet_week": True}
    await _tick(eng, DAY, 10, 0)
    assert _decision(eng) == ["quiet", "vacant", True, {}]
    assert _said(eng)[1:] == ["2026-09-22: now 'Vacant' (Quiet), was 'Standard day' (Standard): switched on by hand, at once"]
    nxt = eng.decision.decide(DAY + timedelta(days=1), eng.settings(), None)
    assert nxt.rule_id == "standard"  # only the date it is switched on for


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
        e.on_connection(True)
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
    assert ext.look_on.record["chapter_id"] == "c" and ext.last_status.template_id == "x_group"
    r = _site_client(site).put("/api/conditions/group_in/by-hand", params={"storyline": "exterior"}, json={"date": ISO, "value": None})
    assert r.status_code == 200  # through the exterior's engine: the same, for both
    for e in (main, ext):
        await _tick(e, DAY, 13, 5)
    assert _decision(main)[:2] == ["weekdays", "vacant"] and _decision(ext)[:2] == ["x_every", "x_day"]


async def test_a_switch_through_another_storyline_is_the_site_s(store, fake_ha, tmp_path):
    site = _two(store, fake_ha, tmp_path)
    for e in site.engines.values():
        await _tick(e, DAY, 9, 0)
    assert site.main.days_ahead.made is not None
    c = _site_client(site)
    r = c.put("/api/conditions/group_in/by-hand", params={"storyline": "exterior"}, json={"date": ISO, "value": True})
    assert r.status_code == 200
    assert c.get("/api/conditions/by-hand", params={"from": ISO}).json() == {ISO: {"group_in": True}}
    assert _switch_lines(store) == ["Group in: switched on by hand for Sep 22"]
    assert [e.get("storyline") for e in store.recent_log(1000) if e["kind"] == "condition"] == [None]
    assert _by_hand(site.main) == _by_hand(site.engine("exterior")) == {"group_in": True}
    assert site.main.days_ahead.made is None  # every storyline works out its coming days again on its next tick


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
    real = decision.match_rule

    def spy(rule, facts):
        seen.append((facts.day, facts.switches))
        return real(rule, facts)

    for module in (decision, rule_checks):  # (the day's judging, and the rule preview's)
        monkeypatch.setattr(module, "match_rule", spy)
    await _tick(eng, DAY, 0, 5)
    today = [h for d, h in seen if d == DAY]
    assert today and all(h == {"group_in": False} for h in today)
    assert all(h == {} for d, h in seen if d != DAY)
    assert _decision(eng)[:2] == ["weekdays", "vacant"]
    c = _client(eng)
    assert c.get("/api/conditions/by-hand", params={"from": ISO}).json() == {ISO: {"group_in": False}}
    assert _put(c, "gone", ISO, None).status_code == 404
    assert not await commands.handle(eng, {"command": "condition", "id": "gone", "value": "off"})
    assert eng.last_command["message"] == "Unknown condition 'gone'"
    _put(c, "group_in", ISO, None)
    assert _doc(store) == {}


# ---------------------------------------------------------------------------------------------------- the command


async def test_the_condition_command(eng, fake_ha, store):
    _site(eng, GROUP, WEEKDAYS, named=(GROUP_IN,))
    await _tick(eng, DAY, 9, 0)

    async def run(**data) -> tuple[bool, str]:
        ok = await commands.handle(eng, {"command": "condition", **data})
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
        ({"id": "group_in"}, "value is missing: send on, off or auto"),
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
    real_take = again.rules_today.take
    monkeypatch.setattr(again.rules_today, "take", lambda *a, **k: (taken.append(a), real_take(*a, **k))[1])
    await _tick(again, DAY, 13, 10)
    assert taken == []  # the switches as stored are taken as judged: the day is not judged again for them
    assert _said(again) == [] and _decision(again) == ["group", "standard_day", True, {"occupied": True, "note": "Group in"}]
    await _tick(again, DAY + timedelta(days=1), 0, 5)
    assert _decision(again, DAY + timedelta(days=1))[:2] == ["group", "standard_day"]


# ---------------------------------------------------------------------------------------------------- nothing switched

# Store reads over a hundred ticks for a site with no named condition, recorded at f5069ed (the commit before this task)
# with this test's own counting; the same at this task's commit. Since 0.29.0 the templates are read four times fewer on a
# tick (400 here): yesterday, which no rule took, is no longer judged again for its template. Since 0.30.0 the plans are read
# twice fewer on a tick, the templates and the settings once: which default today has is worked out from those already read.
# Since 0.31.0 the same holds of yesterday's (the plans twice fewer, the templates once), the steps of a
# tick go by the settings it began with (eleven or twelve times fewer), and what is posted of each template no longer asks for
# the day's own hours (the plans once fewer).
# To record them again (only for a change that is meant to read differently, and said in its report): export the commit
# before the change with `git archive <commit> cadence/backend | tar -x -C <scratch dir>` (an export, not a worktree), copy
# this file into its `tests/`, print `sorted(reads.items())` in the test below, and run it there with `PYTHONPATH` set to
# that export's `cadence/backend` (check that `cadence.__file__` is the export's); paste the counts here and run the test in
# both trees.
# 0.35.0: one more read of the templates a tick, for sensor.cadence_playlists.
READS_AS_BEFORE: dict[str, dict[str, int]] = {
    "starter": {"away": 200, "lamp_group": 6, "lamp_scene": 2, "plan": 5000, "scene": 104, "settings": 402, "template": 4500},
    "rules": {"away": 200, "lamp_group": 3, "lamp_scene": 1, "plan": 5099, "scene": 102, "settings": 403, "template": 4501},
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
    site.main.on_connection(True)
    await _tick(site.main, DAY, 8, 0)
    assert "by_hand" not in puts and store.get("by_hand", "main") is None


# ---------------------------------------------------------------------------------------------------- fix round 1: a switch judged by its own effect

WEDDING_DAY = "wedding_day"
BOOKED_SOUTH = TemplateRule(id="booked", name="Booked", template_id=WEDDING_DAY, conditions=[_cal("wedding", calendars=(SOUTH,))])


def _wedding_site(eng, *rules: TemplateRule) -> None:
    """`_site` with a third template, "Wedding day" (one chapter from 00:00), for the booking on the south calendar."""
    _site(eng, *rules, named=(GROUP_IN,))
    _security_template(eng, WEDDING_DAY, "Wedding day")


async def _booked_after_decide_by(eng, fake_ha) -> None:
    """Decided "Weekdays" at 00:05; a wedding booked on the south calendar and read at 13:00, after "decide by" (12:00): the
    booking is kept out of the day (Task 4)."""
    await _tick(eng, DAY, 0, 5)
    await _tick(eng, DAY, 12, 30)
    _booking(fake_ha, DAY, "wedding", calendar=SOUTH)
    _stale(eng)
    await _tick(eng, DAY, 13, 0)
    assert _decision(eng)[:2] == ["weekdays", "vacant"] and len(_said(eng)) == 1


async def test_a_switch_that_changes_no_winner_lets_in_no_booking_after_decide_by(eng, fake_ha):
    """Important 1, first case: "Group in" switched off on a day it does not hold anyway. Judged with the switches as this
    storyline last saw them and with the new ones, everything else as it is now, the day goes to "Booked" both times: the
    switch changes nothing, so the booking made after "decide by" stays out. Nothing is saved, sent or said by the rules."""
    _wedding_site(eng, BOOKED_SOUTH, GROUP, WEEKDAYS)
    await _booked_after_decide_by(eng, fake_ha)
    before = eng.plan(DAY).model_dump()
    _put(_client(eng), "group_in", ISO, False)
    n = len(fake_ha.calls)
    for mm in (1, 2):
        await _tick(eng, DAY, 13, mm)
    assert eng.plan(DAY).model_dump() == before and len(_said(eng)) == 1 and _sent(fake_ha, n) == []
    assert eng.last_status.template_id == "vacant"


async def test_a_switch_that_changes_no_winner_makes_no_first_decision_after_decide_by(eng, fake_ha):
    """Important 1, second case: the day put back on its template after "decide by" (no decision: on purpose). "Group in"
    switched off, which no winner depends on: no decision is made and nothing is said by the rules."""
    _site(eng, GROUP, WEEKDAYS, named=(GROUP_IN,))
    await _tick(eng, DAY, 0, 5)
    await _tick(eng, DAY, 13, 0)
    planner.reset_day(eng, DAY)
    await _tick(eng, DAY, 13, 1)
    assert _decision(eng) is None
    _put(_client(eng), "group_in", ISO, False)
    await _tick(eng, DAY, 13, 2)
    await _tick(eng, DAY, 13, 3)
    assert _decision(eng) is None and len(_said(eng)) == 1


async def test_a_switch_on_whose_rule_sits_below_a_booking_after_decide_by_changes_nothing(eng, fake_ha):
    """Switched on after "decide by", "Group in" makes "Group" win over "Weekdays". But a booking read at 13:00 makes
    "Booked", a rule ABOVE "Group", hold: judged with everything as it is now, the day goes to "Booked" with the old switches
    and with the new ones alike. The switch changes no winner, so the day stays as decided, and the booking, made after
    "decide by", does not get in through the switch."""
    _wedding_site(eng, BOOKED_SOUTH, GROUP, WEEKDAYS)
    await _booked_after_decide_by(eng, fake_ha)
    _put(_client(eng), "group_in", ISO, True)
    await _tick(eng, DAY, 13, 1)
    await _tick(eng, DAY, 13, 2)
    assert _decision(eng)[:2] == ["weekdays", "vacant"] and len(_said(eng)) == 1


async def test_a_switch_on_whose_rule_sits_above_a_booking_after_decide_by_brings_the_day_up_to_date(eng, fake_ha):
    """The same, with the booking's rule BELOW "Group": with the old switches "Booked" would win, with the new ones "Group".
    The winners differ, so the new one comes in as a replacement does. Switched off again, the winners differ again and the
    day is what it would be now, everything counted: "Booked" (the booking included), not "Weekdays" as decided at 00:05."""
    _wedding_site(eng, GROUP, BOOKED_SOUTH, WEEKDAYS)
    await _booked_after_decide_by(eng, fake_ha)
    c = _client(eng)
    _put(c, "group_in", ISO, True)
    await _tick(eng, DAY, 13, 1)
    assert _decision(eng)[:2] == ["group", "standard_day"]
    assert _said(eng)[1:] == ["2026-09-22: now 'Standard day' (Group), was 'Vacant' (Weekdays): switched on by hand, from the next chapter"]
    _put(c, "group_in", ISO, False)
    await _tick(eng, DAY, 13, 10)
    assert _decision(eng)[:2] == ["booked", WEDDING_DAY]
    assert _said(eng)[2:] == ["2026-09-22: now 'Wedding day' (Booked), was 'Standard day' (Group): calendar: wedding, at once"]
    await _tick(eng, DAY, 13, 11)
    assert len(_said(eng)) == 3


async def test_a_settled_decision_is_left_by_a_switch_that_changes_no_winner(eng, fake_ha):
    """A decision that read a sensor ("Guests", settled): the sensor goes off at 13:00. "Group in" switched off changes no
    winner ("Weekdays" with the old switches and the new), so the settled decision stays: the sensor's change does not get
    in through the switch. Switched on, "Group" wins where "Weekdays" did: the day is brought up to date, "Group"."""
    _site(eng, GUESTS, GROUP, WEEKDAYS, named=(GROUP_IN,))
    fake_ha.set("input_boolean.guests", "on", 3600)
    await _tick(eng, DAY, 0, 5)
    assert _decision(eng)[:3] == ["guests", "standard_day", False]
    fake_ha.set("input_boolean.guests", "off", 3600)
    await _tick(eng, DAY, 13, 0)
    c = _client(eng)
    _put(c, "group_in", ISO, False)
    await _tick(eng, DAY, 13, 1)
    assert _decision(eng)[:2] == ["guests", "standard_day"] and len(_said(eng)) == 1
    _put(c, "group_in", ISO, True)
    await _tick(eng, DAY, 13, 2)
    assert _decision(eng)[:2] == ["group", "standard_day"]
    assert _said(eng)[1:] == ["2026-09-22: now 'Standard day' (Group), was 'Standard day' (Guests): switched on by hand"]


async def test_a_switch_that_tells_a_condition_that_could_not_be_told_lets_the_day_be_decided(eng, fake_ha):
    """The condition "Wedding" reads the south calendar, which does not answer all day: the rule above "Weekdays" cannot tell, so the day
    stays undecided (rule 8). After "decide by" "Wedding" is switched off: with the old switches the day could not be
    decided, with the new ones "Weekdays" wins. That differs, so "Weekdays" takes the day."""
    wedding = NamedCondition(id="wedding", name="Wedding", conditions=[_cal("wedding", calendars=(SOUTH,))])
    wed = TemplateRule(id="wed", name="Wedding", template_id=WEDDING_DAY, conditions=[_named("wedding")])
    _site(eng, wed, WEEKDAYS, named=(wedding,))
    _security_template(eng, WEDDING_DAY, "Wedding day")
    fake_ha.unanswered_calendars.add(SOUTH)
    await _tick(eng, DAY, 0, 5)
    await _tick(eng, DAY, 13, 0)
    assert _decision(eng) is None
    _put(_client(eng), "wedding", ISO, False)
    await _tick(eng, DAY, 13, 1)
    assert _decision(eng) == ["weekdays", "vacant", True, {"occupied": False, "note": "Quiet day"}]
    assert _said(eng) == ["2026-09-22: now 'Vacant' (Weekdays), was 'Vacant' (the default): Tuesday"]


@pytest.mark.parametrize("how", ["switch", "booking"])
async def test_a_switch_on_an_undecided_day_before_decide_by_is_a_first_decision_at_once(eng, fake_ha, how):
    """Ruling 2: before "decide by", a day no rule has taken. A switch that makes "Group" hold is a first decision, made at
    once by the ordinary scan, exactly as a booking making "Group in" hold is: the same decision, the same line, the new
    template's chapter applied at once (not deferred to its next chapter)."""
    _site(eng, GROUP, default="vacant", named=(GROUP_IN,))
    await _tick(eng, DAY, 0, 5)
    await _tick(eng, DAY, 9, 0)
    assert eng.plan(DAY) is None
    if how == "switch":
        _put(_client(eng), "group_in", ISO, True)
        why = "switched on by hand"
    else:
        _booking(fake_ha, DAY, "anything")
        _stale(eng)
        why = "calendar: anything"
    await _tick(eng, DAY, 9, 30)
    assert _decision(eng) == ["group", "standard_day", True, {"occupied": True, "note": "Group in"}]
    assert _said(eng) == [f"'Group' takes 2026-09-22: Standard day ({why})"]
    assert eng.look_on.record["chapter_id"] == "daytime_am" and not eng.look_on.record.get("deferred")
    await _tick(eng, DAY, 9, 31)
    assert len(_said(eng)) == 1


@pytest.mark.parametrize("back_at", [10, 15])
async def test_back_to_automatic_after_a_switch_made_while_the_day_was_planned_by_hand(eng, fake_ha, back_at):
    """Ruling 4 (the reviewer's probe): "Group in" switched on while the day runs a template chosen by hand: the day is not
    touched. Put back to automatic before "decide by" (10:00) or after it (15:00), the day is judged then with the switches
    as they are: the answer and the lines name "Standard day" (Group), and the tick after changes nothing (no late
    replacement "at once", nothing sent, no second line)."""
    _site(eng, GROUP, WEEKDAYS, named=(GROUP_IN,))
    await _tick(eng, DAY, 0, 5)
    _freeze(eng, _at(DAY, 9, 0))
    await eng.template_change.ask({"template_id": "vacant", "when": "now"}, source="the app")
    _put(_client(eng), "group_in", ISO, True)
    await _tick(eng, DAY, 9, 1)
    assert eng.plan(DAY).template_id == "vacant" and _decision(eng)[:2] == ["weekdays", "vacant"] and len(_said(eng)) == 1
    await _tick(eng, DAY, 9, 30)
    assert eng.plan(DAY).template_id == "vacant" and len(_said(eng)) == 1  # nothing tried on later ticks
    _freeze(eng, _at(DAY, back_at, 0))
    ok, answer = await eng.template_change.ask({"template_id": "default", "when": "now"}, source="the app")
    assert ok and answer.startswith("Today switched to Standard day"), answer
    assert _decision(eng)[:2] == ["group", "standard_day"]
    assert _said(eng)[1:] == ["2026-09-22: now 'Standard day' (Group), was 'Vacant' (Weekdays): switched on by hand, at once"]
    plan_lines = [e["entry"]["message"] for e in eng.events if e.get("type") == "log" and e["entry"]["kind"] == "plan"]
    assert plan_lines[-1] == "2026-09-22 switched to 'Standard day' from the app"
    applied, n, lines = dict(eng.look_on.record), len(fake_ha.calls), len(eng.events)
    await _tick(eng, DAY, back_at, 1)
    assert len(_said(eng)) == 2 and eng.look_on.record == applied and _decision(eng)[:2] == ["group", "standard_day"]
    assert _sent(fake_ha, n) == []
    assert [e for e in eng.events[lines:] if e.get("type") == "log" and e["entry"]["kind"] in ("rule", "plan")] == []


async def test_a_condition_used_only_by_a_disabled_rule_judges_nothing(eng, fake_ha, monkeypatch):
    """Ruling 8: a disabled rule does not count as using a condition."""
    _site(eng, GROUP.model_copy(update={"enabled": False}), WEEKDAYS, named=(GROUP_IN,))
    await _tick(eng, DAY, 0, 5)
    taken: list = []
    real_take = eng.rules_today.take
    monkeypatch.setattr(eng.rules_today, "take", lambda *a, **k: (taken.append(a), real_take(*a, **k))[1])
    _put(_client(eng), "group_in", ISO, True)
    await _tick(eng, DAY, 13, 0)
    assert taken == [] and _decision(eng)[:2] == ["weekdays", "vacant"] and len(_said(eng)) == 1


# ---------------------------------------------------------------------------------------------------- fix round 1: a pending switch and a restart


async def test_a_switch_pending_while_a_rule_above_cannot_tell_survives_a_restart(eng, fake_ha, store, tmp_path):
    """Ruling 3: switched while the south calendar cannot tell (a rule above waits on it); Cadence restarts; once the
    calendar answers, the switch is judged, once."""
    south = TemplateRule(id="south", name="South booked", template_id="standard_day", conditions=[_cal(calendars=(SOUTH,))])
    _site(eng, south, GROUP, WEEKDAYS, named=(GROUP_IN,))
    await _tick(eng, DAY, 0, 5)
    fake_ha.unanswered_calendars.add(SOUTH)
    _stale(eng)
    await _tick(eng, DAY, 13, 0)
    _put(_client(eng), "group_in", ISO, True)
    await _tick(eng, DAY, 13, 1)
    assert _decision(eng)[:2] == ["weekdays", "vacant"]
    again = make_engine(store, fake_ha, tmp_path)
    await _tick(again, DAY, 13, 10)
    assert _decision(again)[:2] == ["weekdays", "vacant"] and _said(again) == []
    fake_ha.unanswered_calendars.discard(SOUTH)
    _stale(again)
    await _tick(again, DAY, 13, 30)
    assert _decision(again)[:2] == ["group", "standard_day"]
    assert _said(again) == ["2026-09-22: now 'Standard day' (Group), was 'Vacant' (Weekdays): switched on by hand, from the next chapter"]
    await _tick(again, DAY, 13, 31)
    third = make_engine(store, fake_ha, tmp_path)
    await _tick(third, DAY, 13, 40)
    assert len(_said(again)) == 1 and _said(third) == []


async def test_a_switch_pending_while_home_assistant_is_away_survives_a_restart(eng, fake_ha, store, tmp_path):
    """Ruling 3: switched while Home Assistant is not connected (the switch waits); Cadence restarts; connected, the switch
    is judged."""
    _site(eng, GROUP, WEEKDAYS, named=(GROUP_IN,))
    await _tick(eng, DAY, 0, 5)
    fake_ha.connected.clear()
    _put(_client(eng), "group_in", ISO, True)
    await _tick(eng, DAY, 13, 0)
    assert _decision(eng)[:2] == ["weekdays", "vacant"]
    fake_ha.connected.set()
    again = make_engine(store, fake_ha, tmp_path)
    await _tick(again, DAY, 13, 5)
    assert _decision(again)[:2] == ["group", "standard_day"]
    assert _said(again) == ["2026-09-22: now 'Standard day' (Group), was 'Vacant' (Weekdays): switched on by hand, from the next chapter"]


async def test_a_switch_of_a_settled_day_before_decide_by_survives_a_restart_before_the_next_tick(eng, fake_ha, store, tmp_path):
    """Ruling 3: a settled decision (a sensor rule above), before "decide by": a switch, then a restart before any tick judged
    it. The restarted engine judges it (the calendars would never judge a settled decision)."""
    _site(eng, GUESTS, GROUP, WEEKDAYS, named=(GROUP_IN,))
    await _tick(eng, DAY, 0, 5)
    assert _decision(eng)[:3] == ["weekdays", "vacant", False]
    assert await commands.handle(eng, {"command": "condition", "id": "group_in", "value": "on"})
    again = make_engine(store, fake_ha, tmp_path)
    await _tick(again, DAY, 9, 0)
    assert _decision(again)[:2] == ["group", "standard_day"]
    assert _said(again) == ["2026-09-22: now 'Standard day' (Group), was 'Vacant' (Weekdays): switched on by hand, from the next chapter"]


@pytest.mark.parametrize("case", ["no_named", "named_unused", "named_in_rules"])
async def test_a_site_that_switched_nothing_writes_no_more_runtime(store, tmp_path, monkeypatch, case):
    """Ruling 3's runtime record is written only on a site that has switched something. Over ticks across a day, two
    restarts and the next midnight, the runtime documents written are the same with named conditions as without, and none
    carries what was seen of the switches."""

    runs: list[str] = []

    async def run(named: tuple, rules: tuple) -> list[dict]:
        runs.append(case)
        st = type(store)(tmp_path / f"run{len(runs)}.sqlite")
        ha = FakeHA()  # each run its own Home Assistant and store
        ha.config["time_zone"] = "Etc/GMT+7"
        load_seed(st, "starter")
        written: list[dict] = []
        real_put = st.put
        monkeypatch.setattr(
            st, "put", lambda kind, id_, body: (written.append(body) if kind == "runtime" and id_ == "state" else None, real_put(kind, id_, body))
        )
        e = make_engine(st, ha, tmp_path)
        _site(e, *rules, named=named)
        for hh, mm in ((0, 5), (9, 0), (13, 0)):
            await _tick(e, DAY, hh, mm)
        for when in ((13, 30), (14, 0)):
            e = make_engine(st, ha, tmp_path)
            await _tick(e, DAY, *when)
        await _tick(e, DAY + timedelta(days=1), 0, 5)
        st.close()
        return written

    plain = await run((), (WEEKDAYS,))
    named = await run(() if case == "no_named" else (GROUP_IN,), (GROUP, WEEKDAYS) if case == "named_in_rules" else (WEEKDAYS,))
    assert all("hand_seen" not in body for body in plain + named)
    assert len(named) == len(plain)


async def test_what_was_seen_of_the_switches_is_written_only_when_it_changes(eng, fake_ha, store, monkeypatch):
    """Ruling 3: once something is switched, the runtime record holds what this storyline has seen of today's switches; it
    is written for that only when that changes (a tick that changes nothing writes nothing), and dropped when nothing is
    switched any more."""
    _site(eng, GROUP, WEEKDAYS, named=(GROUP_IN,))
    await _tick(eng, DAY, 0, 5)
    await _tick(eng, DAY, 12, 0)
    assert "hand_seen" not in store.get("runtime", "state")
    written: list = []
    real_put = store.put

    def put(kind, id_, body):
        if kind == "runtime" and id_ == "state":
            written.append(body.get("hand_seen"))
        real_put(kind, id_, body)

    monkeypatch.setattr(store, "put", put)
    _put(_client(eng), "group_in", ISO, True)
    await _tick(eng, DAY, 13, 0)
    assert written and written[0] == [ISO, {"group_in": True}] and set(map(str, written)) == {str([ISO, {"group_in": True}])}
    written.clear()
    for mm in (1, 2, 3):
        await _tick(eng, DAY, 13, mm)
    assert written == []
    _put(_client(eng), "group_in", ISO, None)
    await _tick(eng, DAY, 13, 4)
    assert written and written[0] is None and "hand_seen" not in store.get("runtime", "state")


# ---------------------------------------------------------------------------------------------------- fix round 1: the route and the command


async def test_the_route_takes_true_false_or_null_only(eng, fake_ha, store):
    """Rulings 5 and 9: the value is true, false or null, strictly; a missing one says so; a wrong one names what was sent."""
    _site(eng, GROUP, WEEKDAYS, named=(GROUP_IN,))
    await _tick(eng, DAY, 9, 0)
    c = _client(eng)
    for wrong in ("true", "on", "off", "null", 1, 0, [], {}):
        r = _put(c, "group_in", ISO, wrong)
        assert r.status_code == 422 and r.json()["detail"] == f"value must be true, false or null, not {wrong!r}", (wrong, r.json())
    r = c.put("/api/conditions/group_in/by-hand", json={"date": ISO})
    assert r.status_code == 422 and r.json()["detail"] == "value is missing"
    assert _doc(store) is None and _switch_lines(store) == []
    assert [_put(c, "group_in", ISO, v).status_code for v in (True, False, None)] == [200, 200, 200]
    assert _switch_lines(store) == [
        "Group in: switched on by hand for Sep 22",
        "Group in: switched off by hand for Sep 22",
        "Group in: back to its own rules for Sep 22",
    ]


async def test_the_command_refuses_a_name_two_conditions_share(eng, fake_ha, store):
    """Ruling 6."""
    twin = NamedCondition(id="group_in_2", name="Group in", conditions=[_cal("twin")])
    _site(eng, GROUP, WEEKDAYS, named=(GROUP_IN, twin))
    await _tick(eng, DAY, 9, 0)
    assert not await commands.handle(eng, {"command": "condition", "name": "Group in", "value": "on"})
    assert eng.last_command["message"] == "Two conditions are called 'Group in': send the id of the one you mean"
    assert _doc(store) is None
    assert await commands.handle(eng, {"command": "condition", "id": "group_in_2", "value": "on"})


async def test_the_command_with_no_date_waits_for_the_building_s_place(store, fake_ha, tmp_path):
    """Ruling 7: before Home Assistant has said where the building is, today cannot be told: a command with no date is
    refused, saying so; one with a date is taken."""
    load_seed(store, "starter")
    fake_ha.config["time_zone"] = "Etc/GMT+7"
    eng = make_engine(store, fake_ha, tmp_path, connect=False)
    _site(eng, GROUP, WEEKDAYS, named=(GROUP_IN,))
    _freeze(eng, _at(DAY, 9, 0))
    assert eng.place.where is None
    assert not await commands.handle(eng, {"command": "condition", "id": "group_in", "value": "on"})
    assert eng.last_command["message"] == "The building's place is not known yet, so today cannot be told: send a date"
    assert _doc(store) is None
    assert await commands.handle(eng, {"command": "condition", "id": "group_in", "value": "on", "date": ISO})
    assert _doc(store) == {ISO: {"group_in": True}}


def test_the_switches_are_the_site_s_one_document_in_every_storyline_s_view(store, fake_ha, tmp_path):
    """Ruling 11, in `tests/test_storyline_store.py`'s spirit: the kind is neither kept per storyline nor tagged with one, so
    every storyline's view reads and writes the same, unprefixed, document, and the site's engines share one set."""
    from cadence import storylines

    assert storylines.KIND_BY_HAND == "by_hand"
    assert storylines.KIND_BY_HAND not in storylines._KEYED | storylines._TAGGED
    store.put("storyline", "exterior", {"id": "exterior", "name": "Exterior"})
    main, ext = storylines.scoped(store), storylines.scoped(store, "exterior")
    ext.put("by_hand", "main", {ISO: {"group_in": True}})
    assert store.get("by_hand", "main") == main.get("by_hand", "main") == ext.get("by_hand", "main") == {ISO: {"group_in": True}}
    assert store.keyed("by_hand") == [("main", {ISO: {"group_in": True}})] and store.keyed("by_hand:exterior") == []
    load_seed(store, "starter")
    site = Site(fake_ha, store, Options(dry_run=False, data_dir=tmp_path), lambda e: None)  # type: ignore[arg-type]
    engines = list(site.engines.values())
    assert len(engines) == 2 and all(e.switches is site.switches for e in engines)
    assert all(e.switches._store is store for e in engines)  # the plain store: outside every storyline's view


# ---------------------------------------------------------------------------------------------------- final review: a switch on a held day

SOUTH_BOOKED = TemplateRule(id="south", name="South booked", template_id="standard_day", conditions=[_cal(calendars=(SOUTH,))])
GROUP_LINE = "2026-09-22: now 'Standard day' (Group), was 'Vacant' (the default): switched on by hand, from the next chapter"


@pytest.mark.parametrize("switch_at", [9, 13])
async def test_a_switch_on_an_undecided_day_held_past_decide_by_is_judged_once_the_rule_above_can_tell(eng, fake_ha, switch_at):
    """Final review, Important 1: "South booked" (its calendar unread all morning) above "Group"; decide by 12:00. "Group in"
    switched on at 09:00, while the day is held: the switch is not taken as seen. The calendar answers at 13:40 with no
    booking: the switch is judged then by its own effect, with its Activity line. The control: the same switch at 13:00."""
    _site(eng, SOUTH_BOOKED, GROUP, default="vacant", named=(GROUP_IN,))
    fake_ha.unanswered_calendars.add(SOUTH)
    await _tick(eng, DAY, 0, 5)
    await _tick(eng, DAY, switch_at, 0)
    assert _decision(eng) is None
    _put(_client(eng), "group_in", ISO, True)
    for mm in (1, 2):
        await _tick(eng, DAY, switch_at, mm)
        assert _decision(eng) is None and _said(eng) == []  # held: the rule above cannot tell
    await _tick(eng, DAY, 13, 30)  # after "decide by", still unread
    assert _decision(eng) is None and _said(eng) == []
    fake_ha.unanswered_calendars.discard(SOUTH)
    _stale(eng)
    await _tick(eng, DAY, 13, 40)
    assert _decision(eng) == ["group", "standard_day", True, {"occupied": True, "note": "Group in"}]
    assert _said(eng) == [GROUP_LINE]
    await _tick(eng, DAY, 13, 41)
    assert len(_said(eng)) == 1


async def test_a_switch_held_before_decide_by_is_a_first_decision_once_the_rule_above_can_tell(eng, fake_ha):
    """Important 1, the calendar answering before "decide by" (10:00, no booking): an ordinary first decision, made at once."""
    _site(eng, SOUTH_BOOKED, GROUP, default="vacant", named=(GROUP_IN,))
    fake_ha.unanswered_calendars.add(SOUTH)
    await _tick(eng, DAY, 0, 5)
    await _tick(eng, DAY, 9, 0)
    _put(_client(eng), "group_in", ISO, True)
    await _tick(eng, DAY, 9, 1)
    assert _decision(eng) is None and _said(eng) == []
    fake_ha.unanswered_calendars.discard(SOUTH)
    _stale(eng)
    await _tick(eng, DAY, 10, 0)
    assert _decision(eng) == ["group", "standard_day", True, {"occupied": True, "note": "Group in"}]
    assert _said(eng) == ["'Group' takes 2026-09-22: Standard day (switched on by hand)"]
    assert eng.look_on.record["chapter_id"] == "daytime_am" and not eng.look_on.record.get("deferred")
    await _tick(eng, DAY, 10, 1)
    assert len(_said(eng)) == 1


@pytest.mark.parametrize("answer_at", [10, 13])
async def test_a_switch_held_by_a_rule_above_that_then_holds_changes_nothing_and_is_seen(eng, fake_ha, answer_at):
    """Important 1, the calendar answering with a booking: the rule above wins (before "decide by" it takes the day; after,
    the day stays undecided, as for any booking read then); the switch changes nothing, and is then taken as seen."""
    _site(eng, SOUTH_BOOKED, GROUP, default="vacant", named=(GROUP_IN,))
    fake_ha.unanswered_calendars.add(SOUTH)
    await _tick(eng, DAY, 0, 5)
    await _tick(eng, DAY, 9, 0)
    _put(_client(eng), "group_in", ISO, True)
    await _tick(eng, DAY, 9, 1)
    assert _decision(eng) is None and eng.rules_today.hand_seen != (ISO, {"group_in": True})
    _booking(fake_ha, DAY, "Choir", calendar=SOUTH)
    fake_ha.unanswered_calendars.discard(SOUTH)
    _stale(eng)
    await _tick(eng, DAY, answer_at, 40)
    if answer_at == 10:
        assert _decision(eng) == ["south", "standard_day", True, {}]
        assert _said(eng) == ["'South booked' takes 2026-09-22: Standard day (calendar: Choir)"]
    else:
        assert _decision(eng) is None and _said(eng) == []
    assert eng.rules_today.hand_seen == (ISO, {"group_in": True})
    await _tick(eng, DAY, answer_at, 41)
    assert len(_said(eng)) == (1 if answer_at == 10 else 0)


async def test_a_switch_set_days_ahead_waits_out_a_day_held_past_decide_by(eng, fake_ha):
    """Important 1, related: "Group in" switched on two days ahead. That day is held past "decide by" (the south calendar
    unread all along, so nothing is known of the day): the switch is not taken as found on the day's first tick; once the
    calendar answers, it is judged."""
    _site(eng, SOUTH_BOOKED, GROUP, default="vacant", named=(GROUP_IN,))
    fake_ha.unanswered_calendars.add(SOUTH)
    before = DAY - timedelta(days=2)
    await _tick(eng, before, 9, 0)
    _put(_client(eng), "group_in", ISO, True)
    await _tick(eng, before, 9, 1)
    await _tick(eng, DAY, 0, 5)
    await _tick(eng, DAY, 13, 30)
    assert _decision(eng) is None and _said(eng) == []
    fake_ha.unanswered_calendars.discard(SOUTH)
    _stale(eng)
    await _tick(eng, DAY, 13, 40)
    assert _decision(eng) == ["group", "standard_day", True, {"occupied": True, "note": "Group in"}]
    assert _said(eng) == [GROUP_LINE]


async def test_a_first_tick_after_decide_by_judges_today_s_switch_with_yesterday_s_kept(eng, fake_ha, store, tmp_path):
    """Important 1, related: switches for yesterday and today; yesterday's were judged and kept. Cadence is off overnight
    and first ticks today at 14:00, after "decide by": today's switch was never judged with the day, so it is judged then."""
    _site(eng, GROUP, default="vacant", named=(GROUP_IN,))
    yday = DAY - timedelta(days=1)
    await _tick(eng, yday, 9, 0)
    c = _client(eng)
    _put(c, "group_in", yday.isoformat(), True)
    _put(c, "group_in", ISO, True)
    await _tick(eng, yday, 9, 1)
    assert _decision(eng, yday)[:2] == ["group", "standard_day"]
    assert store.get("runtime", "state")["hand_seen"] == [yday.isoformat(), {"group_in": True}]
    again = make_engine(store, fake_ha, tmp_path)
    await _tick(again, DAY, 14, 0)
    assert _decision(again) == ["group", "standard_day", True, {"occupied": True, "note": "Group in"}]
    assert _said(again) == [GROUP_LINE]
    await _tick(again, DAY, 14, 1)
    assert len(_said(again)) == 1
