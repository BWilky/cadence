"""What a day that is fixed says of the calendar.

Once "decide by" has passed (12:00 here) nothing on the calendar changes today. When the calendar and the rules would now
give it another template, the Planner's today says so (`DayView.calendar_says`) and Activity says it once, as a warning. The
note decides, changes and sends nothing. It is judged again only when something is new, stays as it is while a calendar it
needs cannot be read, survives a restart, and goes with the date. A day planned by hand, a decision that read a sensor, and
a storyline whose rules read no calendar say nothing."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from cadence.engine.day.decision import Decision
from cadence.engine.rules import DayFacts, Switch, waits_on_calendar
from cadence.models import Chapter, ChapterStart, NamedCondition, TemplateRule
from cadence.seed import load_seed
from cadence.services import conditions, day_views, planner

from . import test_condition_by_hand as two
from .conftest import make_engine
from .test_calendar_picks import BOOKED_IN, GROUP, GROUP_IN, _pick, _vacant_after_decide_by
from .test_default_chapter import _def, _tmpl
from .test_engine import _freeze
from .test_rejudge import (
    BOOKED,
    DAY,
    GUESTS,
    NORTH,
    SOUTH,
    WEEKDAYS,
    _at,
    _booking,
    _cal,
    _cancel,
    _client,
    _decision,
    _named,
    _said,
    _sensor,
    _sent,
    _site,
    _stale,
    _tick,
    _weekdays,
)

ISO = DAY.isoformat()
NEXT = DAY + timedelta(days=1)
TEXT = "the calendar and the rules now give {}; today stays as decided"
STANDARD = TEXT.format("'Standard day' (Booked)")
VACANT = TEXT.format("'Vacant' (Weekdays)")


@pytest.fixture
def eng(store, fake_ha, tmp_path):
    load_seed(store, "starter")
    fake_ha.config["time_zone"] = "Etc/GMT+7"
    return make_engine(store, fake_ha, tmp_path)


def _says(eng, day: date = DAY) -> str | None:
    """What the Planner is told of the day (`GET /api/days`); None when the key is not there. The page's own read of the
    calendars is put back: it is not what makes the next tick compare."""
    read = dict(eng.calendars.calendar_cache)
    r = _client(eng).get("/api/days", params={"start": day.isoformat(), "end": day.isoformat()})
    eng.calendars.calendar_cache = read
    assert r.status_code == 200
    return r.json()[0].get("calendar_says")


def _warned(eng) -> list[str]:
    """Activity's rule warnings (not the one that several rules matched, said beside a decision as before)."""
    logged = [e["entry"] for e in eng.events if e.get("type") == "log"]
    return [e["message"] for e in logged if e["kind"] == "rule" and e["level"] == "warning" and " rules matched; " not in e["message"]]


async def _read(eng, hh: int, mm: int = 0, day: date = DAY) -> None:
    """A tick that reads the calendars again."""
    _stale(eng)
    await _tick(eng, day, hh, mm)


async def _fixed(eng, *rules: TemplateRule, named: tuple = (), **site) -> None:
    """A day judged at 00:05 and fixed at 12:00, with a tick just before 13:00."""
    _site(eng, *rules, named=named, **site)
    await _tick(eng, DAY, 0, 5)
    await _tick(eng, DAY, 12, 59)


def _edit(eng, **fields) -> None:
    s = eng.settings()
    for key, value in fields.items():
        setattr(s, key, value)
    eng.save_settings(s)


# ---------------------------------------------------------------------------------------------------- what is said


async def test_a_booking_made_after_the_day_is_fixed_is_said_and_changes_nothing(eng, fake_ha):
    await _fixed(eng, BOOKED, WEEKDAYS)
    before = eng.plan(DAY).model_dump()
    _booking(fake_ha, DAY, "Group visit")
    n = len(fake_ha.calls)
    await _read(eng, 13)
    assert _says(eng) == STANDARD
    assert _decision(eng)[:2] == ["weekdays", "vacant"] and _sent(fake_ha, n) == [] and len(_said(eng)) == 1
    assert _warned(eng) == ["2026-09-22: " + STANDARD]
    assert eng.plan(DAY).model_dump() == before and eng.last_status.template_id == "vacant"
    assert _says(eng, NEXT) is None and _says(eng, DAY - timedelta(days=1)) is None  # today's alone


async def test_a_booking_cancelled_after_the_day_is_fixed_is_said_and_changes_nothing(eng, fake_ha):
    _booking(fake_ha, DAY, "Group visit")
    await _fixed(eng, BOOKED, WEEKDAYS)
    _cancel(fake_ha, "Group visit")
    n = len(fake_ha.calls)
    await _read(eng, 13)
    assert _says(eng) == VACANT and _decision(eng)[:2] == ["booked", "standard_day"]
    assert _sent(fake_ha, n) == [] and len(_said(eng)) == 1 and _warned(eng) == ["2026-09-22: " + VACANT]


@pytest.mark.parametrize("hh", [13, 9])
async def test_a_vacant_pick_at_13_00_changes_nothing_and_at_09_00_changes_the_day(eng, fake_ha, hh):
    """A day "Group" took through its booking; "Cadence: Vacant" is then put on the calendar."""
    _site(eng, GROUP, named=(BOOKED_IN,))
    if hh == 13:
        n = await _vacant_after_decide_by(eng, fake_ha)
        assert _decision(eng)[:2] == ["group", "standard_day"] and _sent(fake_ha, n) == [] and len(_said(eng)) == 1
        assert _says(eng) == TEXT.format("'Vacant' (the default)")
        return
    _booking(fake_ha, DAY, "Group visit")
    await _tick(eng, DAY, 0, 5)
    _pick(fake_ha, DAY, "Vacant")
    await _read(eng, 9)
    assert eng.plan(DAY) is None and eng.last_status.template_id == "vacant"
    await _read(eng, 13)
    assert _says(eng) is None and _warned(eng) == []


async def test_a_day_on_the_default_says_it_too(eng, fake_ha):
    await _fixed(eng, BOOKED)
    _booking(fake_ha, DAY, "Group visit")
    n = len(fake_ha.calls)
    await _read(eng, 14)
    assert _says(eng) == STANDARD and _warned(eng) == ["2026-09-22: " + STANDARD]
    assert eng.plan(DAY) is None and _said(eng) == [] and eng.last_status.template_kind == "default"
    assert _sent(fake_ha, n) == []


async def test_the_night_of_a_day_that_stays_as_decided_runs_on_as_it_was(eng, fake_ha):
    """No rule took the day, and a booking is read at 14:00: "today stays as decided". The default's Late, on from 22:00,
    runs on past midnight: at 01:00 the day, now yesterday, is still the default's, and the rule's template sends nothing."""
    for cid, scene in (("late", "evening_dark"), ("late_group", "day_sunny")):
        _def(eng, cid, cid, scene)
    _site(eng, BOOKED)
    for tid, cid in (("vacant", "late"), ("standard_day", "late_group")):
        starts = (("morning", "07:00"), (cid, "22:00"))
        _tmpl(eng, *(Chapter(id=ref, ref=cid, start=ChapterStart(time=at)) for ref, at in starts), default=None, tid=tid, name=tid)
    await _tick(eng, DAY, 0, 5)
    await _tick(eng, DAY, 12, 59)
    _booking(fake_ha, DAY, "Group visit")
    await _read(eng, 14)
    assert _says(eng) == TEXT.format("'standard_day' (Booked)")
    await _tick(eng, DAY, 22)
    assert eng.look_on.record["chapter_id"] == "late"
    n = len(fake_ha.calls)
    await _tick(eng, NEXT, 1)
    assert eng.last_status.chapter["id"] == "late" and eng.look_on.record["chapter_id"] == "late" and _sent(fake_ha, n) == []
    view = _client(eng).get("/api/days", params={"start": ISO, "end": ISO}).json()[0]
    assert (view["template_kind"], view["template_id"], view["template_reason"], view["pending_rules"]) == ("default", "vacant", "default", [])


@pytest.mark.parametrize("default", ["vacant", None])
async def test_a_past_day_no_rule_took_is_judged_by_nothing(eng, fake_ha, monkeypatch, default):
    """It ran on the default, or on nothing. One that a rule took, or a person planned, is what it was."""
    _booking(fake_ha, DAY, "Group visit")
    await _fixed(eng, BOOKED, default=default)
    await _tick(eng, NEXT, 9)
    s, untaken = eng.settings(), Decision("default" if default else "none", default, "default")
    judged: list = []
    monkeypatch.setattr(eng.decision, "judge_rules", lambda *a, **kw: judged.append(a))
    assert eng.decision.decide(DAY, s, None) == untaken and eng.decision.decide(DAY - timedelta(days=40), s, None) == untaken
    plan = eng.plan(DAY)
    assert (eng.decision.decide(DAY, s, plan).kind, eng.decision.decide(DAY, s, plan).template_id) == ("rule", "standard_day")
    plan.template_id = "vacant"
    assert eng.decision.decide(DAY, s, plan).kind == "custom" and judged == []


async def test_with_no_default_it_is_nothing(eng, fake_ha):
    _booking(fake_ha, DAY, "Group visit")
    await _fixed(eng, BOOKED, default=None)
    _cancel(fake_ha, "Group visit")
    await _read(eng, 13)
    assert _says(eng) == TEXT.format("'nothing' (the default)")


async def test_the_same_template_by_another_rule_says_nothing(eng, fake_ha):
    """The booking is for "Hall let", which gives the day the template it has: no light would change."""
    let = TemplateRule(id="let", name="Hall let", template_id="vacant", conditions=[_cal()])
    await _fixed(eng, let, WEEKDAYS)
    _booking(fake_ha, DAY, "Hall let to a choir")
    await _read(eng, 13)
    assert _decision(eng)[:2] == ["weekdays", "vacant"] and _says(eng) is None and _warned(eng) == []


async def test_a_rule_edited_after_the_day_is_fixed_shows_too(eng, fake_ha):
    """On a storyline whose rules read a calendar, on the next tick: no read is waited for."""
    await _fixed(eng, BOOKED, WEEKDAYS)
    _edit(eng, rules=[BOOKED, WEEKDAYS.model_copy(update={"template_id": "standard_day"})])
    await _tick(eng, DAY, 13)
    assert _says(eng) == TEXT.format("'Standard day' (Weekdays)") and _decision(eng)[:2] == ["weekdays", "vacant"]


# ---------------------------------------------------------------------------------------------------- when it is said, and kept


async def test_one_line_for_each_change_of_what_it_would_give(eng, fake_ha, store, tmp_path):
    _booking(fake_ha, DAY, "Group visit")
    await _fixed(eng, BOOKED, WEEKDAYS)
    _cancel(fake_ha, "Group visit")
    line = "2026-09-22: " + VACANT
    for mm in (0, 16, 32):
        await _read(eng, 13, mm)
        assert _says(eng) == VACANT and _warned(eng) == [line]
    _booking(fake_ha, DAY, "Group visit")
    await _read(eng, 13, 48)
    assert _says(eng) is None and _warned(eng) == [line]
    _cancel(fake_ha, "Group visit")
    await _read(eng, 14, 4)
    assert _says(eng) == VACANT and _warned(eng) == [line, line]
    assert store.get("runtime", "state")["calendar_says"] == [ISO, VACANT]
    again = make_engine(store, fake_ha, tmp_path)
    _freeze(again, _at(DAY, 14, 19))
    assert _says(again) == VACANT  # kept: there before its first tick
    await _tick(again, DAY, 14, 20)
    assert _says(again) == VACANT and _warned(again) == []
    _edit(again, rules=[BOOKED])
    await _tick(again, DAY, 14, 21)  # another text: a line of its own ("Vacant" is what the default gives too)
    assert _says(again) == TEXT.format("'Vacant' (the default)") and len(_warned(again)) == 1


async def test_it_is_judged_once_for_each_read(eng, fake_ha, monkeypatch):
    await _fixed(eng, BOOKED, WEEKDAYS)
    judged: list = []
    judge = eng.decision.judge_rules
    monkeypatch.setattr(eng.decision, "judge_rules", lambda d, s, *, live, **kw: (judged.append((d, live)), judge(d, s, live=live, **kw))[1])
    _booking(fake_ha, DAY, "Group visit")
    _stale(eng)
    for mm in range(10):
        await _tick(eng, DAY, 13, mm)
    assert judged.count((DAY, False)) == 1 and (DAY, True) not in judged
    await _read(eng, 13, 20)
    assert judged.count((DAY, False)) == 2 and len(_warned(eng)) == 1


async def test_while_the_calendar_cannot_be_read_the_text_stays_as_it_was(eng, fake_ha):
    _booking(fake_ha, DAY, "Group visit")
    await _fixed(eng, BOOKED, WEEKDAYS)
    _cancel(fake_ha, "Group visit")
    fake_ha.unanswered_calendars.add(NORTH)
    await _read(eng, 13)
    assert _says(eng) is None and _warned(eng) == []  # not read is never "no booking"
    fake_ha.unanswered_calendars.clear()
    await _read(eng, 13, 10)
    assert _says(eng) == VACANT
    # The booking is back, and nothing can say so: left out of the answer, a failing call, Home Assistant away.
    _booking(fake_ha, DAY, "Group visit")
    fake_ha.unanswered_calendars.add(NORTH)
    await _read(eng, 13, 20)
    assert _says(eng) == VACANT
    fake_ha.failing[("calendar", "get_events")] = "no answer"
    await _read(eng, 13, 40)
    assert _says(eng) == VACANT
    fake_ha.failing.clear()
    fake_ha.unanswered_calendars.clear()
    await eng.calendars.fetch(DAY, DAY)  # read by the Planner just before Home Assistant goes away
    fake_ha.connected.clear()
    await _tick(eng, DAY, 14)
    assert _says(eng) == VACANT and len(_warned(eng)) == 1
    fake_ha.connected.set()
    await _tick(eng, DAY, 14, 1)
    assert _says(eng) is None and len(_warned(eng)) == 1


async def test_nothing_is_compared_before_the_building_is_placed(eng, fake_ha):
    await _fixed(eng, BOOKED, WEEKDAYS)
    eng.place.where = None  # (as before Home Assistant has said where the building is)
    _booking(fake_ha, DAY, "Group visit")
    await _read(eng, 13)
    assert _says(eng) is None and _warned(eng) == []
    eng.on_connection(True)
    await _tick(eng, DAY, 13, 1)
    assert _says(eng) == STANDARD


async def test_a_rule_below_that_waits_on_a_calendar_keeps_nothing_back(eng, fake_ha):
    choir = TemplateRule(id="choir", name="Choir", template_id="standard_day", conditions=[_cal(calendars=(SOUTH,))])
    await _fixed(eng, BOOKED, choir, WEEKDAYS)
    fake_ha.unanswered_calendars.add(SOUTH)
    _booking(fake_ha, DAY, "Group visit")
    await _read(eng, 13)
    assert _says(eng) == STANDARD


async def test_a_sensor_rule_above_keeps_nothing_back(eng, fake_ha):
    """On a day no rule took: a sensor rule can no longer take today, whatever its sensor says."""
    await _fixed(eng, GUESTS, BOOKED)
    fake_ha.set("input_boolean.guests", "on")
    _booking(fake_ha, DAY, "Group visit")
    await _read(eng, 13)
    assert eng.plan(DAY) is None and _says(eng) == STANDARD


# ---------------------------------------------------------------------------------------------------- when nothing is said


async def test_nothing_is_said_while_the_day_is_open(eng, fake_ha):
    _site(eng, BOOKED, WEEKDAYS)
    await _tick(eng, DAY, 0, 5)
    _booking(fake_ha, DAY, "Group visit")
    await _read(eng, 10)
    assert _decision(eng)[:2] == ["booked", "standard_day"] and len(_said(eng)) == 2
    for hh in (10, 13):  # replaced as before, and so nothing to say once it is fixed
        await _read(eng, hh, 20)
        assert _says(eng) is None and _warned(eng) == []


async def test_a_day_opened_again_or_rules_that_read_no_calendar_end_it(eng, fake_ha, store):
    """At 14:00 "Rules may take today until" is moved to 18:00: the day follows the calendar again, and does not "stay as
    decided" even while the calendar cannot be read: it goes by what that last said. Fixed anew, the last rule that reads a
    calendar is paused: there is nothing left to compare."""
    await _fixed(eng, BOOKED, WEEKDAYS)
    _booking(fake_ha, DAY, "Group visit")
    await _read(eng, 13)
    assert _says(eng) == STANDARD
    _edit(eng, rule_scan_until="18:00")
    fake_ha.unanswered_calendars.add(NORTH)
    await _read(eng, 14)
    assert _decision(eng)[:2] == ["booked", "standard_day"] and eng.plan(DAY).decision.last_known and _says(eng) is None
    fake_ha.unanswered_calendars.clear()
    await _read(eng, 14, 1)
    assert _decision(eng)[:2] == ["booked", "standard_day"] and not eng.plan(DAY).decision.last_known and _says(eng) is None
    _cancel(fake_ha, "Group visit")
    await _read(eng, 18)
    assert _says(eng) == VACANT
    _edit(eng, rules=[BOOKED.model_copy(update={"enabled": False}), WEEKDAYS])
    await _tick(eng, DAY, 18, 1)
    assert _says(eng) is None and "calendar_says" not in store.get("runtime", "state") and len(_warned(eng)) == 2


async def test_nothing_is_said_of_a_day_planned_by_hand_or_decided_by_a_sensor(eng, fake_ha):
    await _fixed(eng, BOOKED, WEEKDAYS)
    _booking(fake_ha, DAY, "Group visit")
    await _read(eng, 13)
    assert _says(eng) == STANDARD
    c = _client(eng)
    page = c.get(f"/api/plans/{ISO}").json()
    assert c.put(f"/api/plans/{ISO}", json={**page, "template_id": "vacant"}).status_code == 200
    assert _says(eng) is None  # at once, before the next tick
    await _tick(eng, DAY, 13, 5)
    assert _says(eng) is None and len(_warned(eng)) == 1
    assert c.put(f"/api/plans/{ISO}", json={**page, "template_id": None}).status_code == 200
    await _tick(eng, DAY, 13, 6)  # back on its decision, which the calendar is held against again
    assert _says(eng) == STANDARD and len(_warned(eng)) == 2
    planner.detach_day(eng, DAY)
    await _tick(eng, DAY, 13, 7)
    assert _says(eng) is None and len(_warned(eng)) == 2


async def test_nothing_is_said_of_a_decision_that_read_a_sensor(eng, fake_ha):
    _booking(fake_ha, DAY, "Group visit")
    await _fixed(eng, GUESTS, BOOKED, WEEKDAYS)
    assert _decision(eng)[:3] == ["booked", "standard_day", False]
    _cancel(fake_ha, "Group visit")
    await _read(eng, 13)
    assert _says(eng) is None and _warned(eng) == []


async def test_a_day_put_back_on_the_default_is_compared_with_the_default(eng, fake_ha):
    """The Planner's Reset drops the decision after "decide by": the day runs the default, which is what the calendar gives.
    The default is then made another template."""
    _booking(fake_ha, DAY, "Group visit")
    await _fixed(eng, BOOKED, WEEKDAYS)
    _cancel(fake_ha, "Group visit")
    await _read(eng, 13)
    assert _says(eng) == VACANT
    planner.reset_day(eng, DAY)
    await _tick(eng, DAY, 13, 5)
    assert _decision(eng) is None and _says(eng) is None and len(_warned(eng)) == 1
    _edit(eng, default_template_id="standard_day")
    await _tick(eng, DAY, 13, 6)
    assert _decision(eng) is None and _says(eng) == VACANT and len(_warned(eng)) == 2


async def test_a_switch_in_the_app_that_brings_the_day_up_to_date_ends_it(eng, fake_ha):
    """ "Group", above "Booked", by a condition switched in the app. Switched on it takes the day; switched off again the day
    is brought up to date with the late booking. Neither leaves anything to say."""
    hand = GROUP_IN.model_copy(update={"on_words": [], "off_words": []})
    await _fixed(eng, GROUP, BOOKED, WEEKDAYS, named=(hand,))
    _booking(fake_ha, DAY, "Group visit")
    await _read(eng, 13)
    assert _says(eng) == STANDARD
    for mm, value, rule in ((5, True, "group"), (6, False, "booked")):
        assert conditions.switch_condition(eng, "group_in", DAY, value)[0]
        await _tick(eng, DAY, 13, mm)
        assert _decision(eng)[:2] == [rule, "standard_day"] and _says(eng) is None
    assert len(_warned(eng)) == 1


async def test_a_switch_that_takes_the_day_while_the_calendars_cannot_be_read_ends_it(eng, fake_ha):
    """The last read has run out, and "Group", above every rule that reads a calendar, is switched on: whatever the
    calendars hold, it is what the day now has."""
    hand = GROUP_IN.model_copy(update={"on_words": [], "off_words": []})
    await _fixed(eng, GROUP, BOOKED, WEEKDAYS, named=(hand,))
    _booking(fake_ha, DAY, "Group visit")
    await _read(eng, 13)
    fake_ha.failing[("calendar", "get_events")] = "no answer"
    await _read(eng, 13, 20)
    assert _says(eng) == STANDARD
    assert conditions.switch_condition(eng, "group_in", DAY, True)[0]
    await _tick(eng, DAY, 13, 21)
    assert _decision(eng)[:2] == ["group", "standard_day"] and _says(eng) is None and len(_warned(eng)) == 1


async def test_a_switch_in_the_app_is_compared_on_its_own_tick(eng, fake_ha):
    """After a late "Cadence: Vacant" the condition is switched off in the app, which changes no winner (the day stays), then
    on: what the calendar and the rules give is then what the day has."""
    _site(eng, GROUP, named=(BOOKED_IN,))
    await _vacant_after_decide_by(eng, fake_ha)
    for mm, value, says in ((5, False, TEXT.format("'Vacant' (the default)")), (6, True, None)):
        assert conditions.switch_condition(eng, "group_in", DAY, value)[0]
        await _tick(eng, DAY, 13, mm)
        assert _says(eng) == says and _decision(eng)[:2] == ["group", "standard_day"]


async def test_it_goes_with_the_day(eng, fake_ha, store, tmp_path):
    await _fixed(eng, BOOKED, WEEKDAYS)
    _booking(fake_ha, DAY, "Group visit")
    await _read(eng, 13)
    assert store.get("runtime", "state")["calendar_says"] == [ISO, STANDARD]
    for e in (make_engine(store, fake_ha, tmp_path), eng):  # after a restart during the night too
        e._persist_runtime()  # (what each engine holds of it is in the record again)
        assert "calendar_says" in store.get("runtime", "state")
        await _tick(e, NEXT, 0, 5)
        assert _says(e, NEXT) is None and _says(e, DAY) is None
        assert "calendar_says" not in store.get("runtime", "state")


@pytest.mark.parametrize("kept", ["text", [ISO], [ISO, 5], {"date": ISO}, [None, "text"]])
def test_a_record_that_does_not_read_is_no_text(eng, store, fake_ha, tmp_path, kept):
    store.put("runtime", "state", {**(store.get("runtime", "state") or {}), "calendar_says": kept})
    assert make_engine(store, fake_ha, tmp_path).fixed_day.says is None


# ---------------------------------------------------------------------------------------------------- who is compared


async def test_a_storyline_whose_rules_read_no_calendar_is_never_compared(eng, fake_ha, monkeypatch, store):
    """Dates and a condition by hand with no words; a rule that reads a calendar is paused. A booking, `Cadence: Occupied`
    and a rule edited at 13:00 say nothing, judge nothing and leave nothing in the record, as in 0.28.0."""
    hand = GROUP_IN.model_copy(update={"on_words": [], "off_words": []})
    await _fixed(eng, GROUP, BOOKED.model_copy(update={"enabled": False}), WEEKDAYS, named=(hand,))
    judged: list = []
    judge = eng.decision.judge_rules
    monkeypatch.setattr(eng.decision, "judge_rules", lambda d, s, *, live, **kw: (judged.append((d, live)), judge(d, s, live=live, **kw))[1])
    _booking(fake_ha, DAY, "Group visit")
    _pick(fake_ha, DAY, "Occupied")
    _edit(eng, rules=[GROUP, WEEKDAYS.model_copy(update={"template_id": "standard_day"})])
    for mm in range(3):
        await _read(eng, 13, mm)
    assert [d for d, _ in judged if d == DAY] == []
    assert _says(eng) is None and _warned(eng) == [] and "calendar_says" not in store.get("runtime", "state")


async def test_each_storyline_says_its_own(store, fake_ha, tmp_path):
    """Main decides by 10:00, the exterior by 12:00: a pick read at 11:00 is said on main's day and changes the exterior's."""
    site = two._two(store, fake_ha, tmp_path)
    main, ext = site.main, site.engine("exterior")
    _edit(main, named_conditions=[GROUP_IN])
    for e in (main, ext):
        await _tick(e, DAY, 0, 5)
    _pick(fake_ha, DAY, "Occupied")
    for e in (main, ext):
        await _read(e, 11)
    text = TEXT.format("'Standard day' (Group)")
    assert [(await day_views.day_views(e, DAY, DAY))[0].model_dump().get("calendar_says") for e in (main, ext)] == [text, None]
    assert _decision(main)[:2] == ["weekdays", "vacant"] and _decision(ext)[:2] == ["x_group", "x_group"]
    said = [(e.get("storyline"), e["message"]) for e in store.recent_log(1000) if e["kind"] == "rule" and e["level"] == "warning"]
    assert said == [(None, "2026-09-22: " + text)]


# ---------------------------------------------------------------------------------------------------- what waits on a calendar


def _rule(*conditions) -> TemplateRule:
    return TemplateRule(id="r", name="r", template_id="vacant", conditions=list(conditions))


def test_what_waits_on_a_calendar():
    booked = NamedCondition(id="booked", name="Booked in", conditions=[_cal()])
    guests = NamedCondition(id="guests", name="Guests in", conditions=[_sensor()])
    both = NamedCondition(id="both", name="Guests on a booked day", conditions=[_sensor(), _cal()])
    named = {n.id: n for n in (booked, guests, both, GROUP_IN)}
    unread = {NORTH: None, SOUTH: []}
    visit = {NORTH: [{"calendar": NORTH, "summary": "Group visit"}], SOUTH: []}
    unsure = {"group_in": Switch(None, "could not be read")}

    def waits(*conditions, events=unread, by_hand=None) -> bool:
        return waits_on_calendar(_rule(*conditions), DayFacts(DAY, events, named=named, switches=by_hand or {}))

    # A calendar condition of its own, whatever else waits; the day not read at all
    assert waits(_cal()) and waits(_cal(negate=True)) and waits(_cal(), _sensor()) and waits(_cal(), events=None)
    # One of a named condition, and a pick that cannot be ruled out
    assert waits(_named("booked")) and waits(_named("booked", negate=True)) and waits(_named("both"))
    assert waits(_named("group_in"), events=[], by_hand=unsure)
    # A sensor alone, its own or a named one's, though the calendars it stands beside were read
    assert not waits(_sensor()) and not waits(_named("guests")) and not waits(_named("both"), events=visit)
    assert not waits(_cal(), _sensor(), events=visit) and not waits(_named("nowhere"))
    # A rule that already fails, one that holds, and one that is switched
    assert not waits(_cal(), _weekdays(6)) and not waits(_named("both"), events=[]) and not waits(_cal(calendars=(SOUTH,)))
    assert not waits(_cal(), events=visit) and not waits(_weekdays())
    assert not waits(_named("booked"), by_hand={"booked": True}) and not waits(_named("booked"), by_hand={"booked": Switch(False, "Cadence: Vacant")})
    assert not waits_on_calendar(_rule(_cal()).model_copy(update={"enabled": False}), DayFacts(DAY, unread))
