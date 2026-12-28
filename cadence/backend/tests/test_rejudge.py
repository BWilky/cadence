"""A day's decision, held, judged again, replaced (rules 8, 11, 12 and 13 of 0.26.0).

A decision made from calendars and dates alone (`TemplateDecision.ahead`) is judged again each time the calendars are read,
until the storyline's "decide by" time that day; when another rule wins, or none, it is replaced: what the old rule set
beside the template is taken back, the new rule's is applied, Activity says so in one line, and on the day itself the
template changes the way a template changed by hand does: from the new template's next chapter today, or at once when it
has none still to start today. While a rule above the one that would win
cannot tell, no decision is made and one already made stays. A decision that read a sensor, a day planned by hand, and
anything after "decide by" are left as they are. Rules, named conditions or calendars saved changed before "decide by"
judge the day again too, on any site. A site with rules on dates and sensors only decides exactly as before. A day's
decision is the server's: a Planner page saving the day keeps it."""

from __future__ import annotations

import asyncio
import json
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from cadence.engine.engine import KIND_PLAN, KIND_TEMPLATE
from cadence.models import Chapter, ChapterStart, NamedCondition, RuleCondition, Template, TemplateRule, Variant
from cadence.seed import load_seed

from .conftest import make_engine
from .test_engine import _configure, _freeze, _security_template

TZ = ZoneInfo("Etc/GMT+7")
NORTH = "calendar.north_hall"
SOUTH = "calendar.south_rooms"
DAY = date(2026, 9, 22)  # a Tuesday


@pytest.fixture
def eng(store, fake_ha, tmp_path):
    load_seed(store, "starter")
    fake_ha.config["time_zone"] = "Etc/GMT+7"
    return make_engine(store, fake_ha, tmp_path)


def _at(d: date, hh: int, mm: int = 0) -> datetime:
    return datetime(d.year, d.month, d.day, hh, mm, tzinfo=TZ)


def _cal(*terms: str, calendars: tuple[str, ...] = (NORTH,), negate: bool = False) -> RuleCondition:
    return RuleCondition(kind="calendar", terms=list(terms), calendars=list(calendars), negate=negate)


def _weekdays(*days: int) -> RuleCondition:
    return RuleCondition(kind="weekday", weekdays=list(days or range(5)))


def _sensor(entity: str = "input_boolean.guests") -> RuleCondition:
    return RuleCondition(kind="entity", entity_id=entity, state="on")


def _named(cid: str, negate: bool = False) -> RuleCondition:
    return RuleCondition(kind="named", condition_id=cid, negate=negate)


BOOKED = TemplateRule(id="booked", name="Booked", template_id="standard_day", conditions=[_cal()], set_occupied=True, note="Group in")
WEEKDAYS = TemplateRule(id="weekdays", name="Weekdays", template_id="vacant", conditions=[_weekdays()], set_occupied=False, note="Quiet day")
GUESTS = TemplateRule(id="guests", name="Guests", template_id="standard_day", conditions=[_sensor()])
EVERY_DAY = TemplateRule(id="every_day", name="Every day", template_id="vacant")


def _site(eng, *rules: TemplateRule, default: str | None = "vacant", decide_by: str = "12:00", named: tuple = ()) -> None:
    _configure(eng, eng.ha)
    _security_template(eng)
    s = eng.settings()
    s.calendars = [NORTH, SOUTH]
    s.rules = list(rules)
    s.default_template_id = default
    s.rule_scan_until = decide_by
    s.named_conditions = list(named)
    eng.save_settings(s)
    eng.ha.set("input_boolean.guests", "off", 3600)


def _booking(fake_ha, day: date, summary: str, calendar: str = NORTH, days: int = 1) -> None:
    end = (day + timedelta(days=days)).isoformat()
    fake_ha.calendar_events.append({"calendar": calendar, "summary": summary, "start": day.isoformat(), "end": end})


def _cancel(fake_ha, summary: str) -> None:
    fake_ha.calendar_events[:] = [e for e in fake_ha.calendar_events if e["summary"] != summary]


def _stale(eng) -> None:
    """Every cached day past its 15 minutes: the next tick reads the calendars again."""
    for k, (t, v) in list(eng.calendar_cache.items()):
        eng.calendar_cache[k] = (t - 901, v)


async def _tick(eng, d: date, hh: int, mm: int = 0) -> None:
    _freeze(eng, _at(d, hh, mm))
    await eng.tick()
    for _ in range(5):  # the publisher posts from a background task
        await asyncio.sleep(0)


def _said(eng) -> list[str]:
    """Activity's rule lines (not the warning that several rules matched, said beside a decision as before)."""
    return [e["entry"]["message"] for e in eng.events if e.get("type") == "log" and e["entry"]["kind"] == "rule" and e["entry"]["level"] == "info"]


def _decision(eng, d: date = DAY) -> list | None:
    p = eng.plan(d)
    dec = p.decision if p else None
    return [dec.rule_id, dec.template_id, dec.ahead, dec.set] if dec else None


def _extras(eng, d: date = DAY) -> list | None:
    p = eng.plan(d)
    return [p.occupied, p.auto, p.notes] if p else None


def _sent(fake_ha, since: int) -> list[tuple]:
    """What was sent since call number `since`, the calendar reads left out."""
    return [c for c in fake_ha.calls[since:] if c[:2] != ("calendar", "get_events")]


def _posts(fake_ha, entity: str) -> list[dict]:
    return [p[2] for p in getattr(fake_ha, "posted", []) if p[0] == entity]


def _template_posted(fake_ha) -> list:
    """The template as the status entity last posted it (the days entity starts tomorrow: a decision is only ever today's)."""
    st = _posts(fake_ha, "sensor.cadence_status")[-1]
    return [st["template"], st["template_kind"], st["template_reason"]]


# ---------------------------------------------------------------------------------------------------- a booking added


async def test_a_booking_added_before_decide_by_replaces_the_decision_from_the_next_chapter(eng, fake_ha):
    """Review focus 2: decided "Weekdays" at 00:05; a booking added at 10:00, "decide by" 12:00. The decision becomes
    "Booked"; what Weekdays set is taken back and Booked's applied; one Activity line; nothing is sent at 10:00, a manual
    hold stays; the new template takes over at its next chapter (11:45), which also ends the hold."""
    _site(eng, BOOKED, WEEKDAYS)
    await _tick(eng, DAY, 0, 5)
    assert _decision(eng) == ["weekdays", "vacant", True, {"occupied": False, "note": "Quiet day"}]
    assert _extras(eng) == [False, "default", "Quiet day"]
    assert _said(eng) == ["'Weekdays' takes 2026-09-22: Vacant (Tuesday)"]
    await _tick(eng, DAY, 9, 30)
    eng._begin_hold("The lights were changed by hand")
    assert _template_posted(fake_ha) == ["Vacant", "rule", "Weekdays · Tuesday"]
    days = _posts(fake_ha, "sensor.cadence_days")[-1]
    _booking(fake_ha, DAY, "Group visit")
    _stale(eng)
    n = len(fake_ha.calls)
    await _tick(eng, DAY, 10, 0)
    assert _decision(eng) == ["booked", "standard_day", True, {"occupied": True, "note": "Group in"}]
    assert _extras(eng) == [True, "default", "Group in"]
    assert _said(eng)[1:] == ["2026-09-22: now 'Standard day' (Booked), was 'Vacant' (Weekdays): calendar: Group visit, from the next chapter"]
    assert eng.plan(DAY).decision.at == _at(DAY, 10, 0).isoformat()  # a replacement is a decision of its own
    assert _sent(fake_ha, n) == []  # from the next chapter: nothing now
    assert eng.hold.active
    st = eng.last_status
    assert st.template_id == "standard_day" and st.template_kind == "rule"
    assert eng.applied["deferred"] and eng.applied["chapter_id"] == "daytime_am"
    assert eng.journal.marks["template"] == "standard_day"
    assert [e for e in eng.journal.events if e["type"] == "template"][-1]["when"] == "next_chapter"
    assert _template_posted(fake_ha) == ["Standard day", "rule", "Booked · calendar: Group visit"]
    assert _posts(fake_ha, "sensor.cadence_days")[-1] == days  # tomorrow onwards: unchanged
    await _tick(eng, DAY, 10, 1)
    assert eng.applied["deferred"] and eng.hold.active and _said(eng)[2:] == []
    await _tick(eng, DAY, 11, 45)
    assert eng.applied["chapter_id"] == "meal_lunch" and not eng.applied.get("deferred")
    assert not eng.hold.active


async def test_a_booking_added_after_decide_by_changes_nothing(eng, fake_ha):
    """Review focus 2, later: the same booking added at 13:00, after "decide by" (12:00): the day stays as decided."""
    _site(eng, BOOKED, WEEKDAYS)
    await _tick(eng, DAY, 0, 5)
    await _tick(eng, DAY, 12, 59)
    _booking(fake_ha, DAY, "Group visit")
    _stale(eng)
    n = len(fake_ha.calls)
    await _tick(eng, DAY, 13, 0)
    assert len(fake_ha.calls) > n  # the calendars were read
    assert _decision(eng) == ["weekdays", "vacant", True, {"occupied": False, "note": "Quiet day"}]
    assert _extras(eng) == [False, "default", "Quiet day"]
    assert _said(eng) == ["'Weekdays' takes 2026-09-22: Vacant (Tuesday)"]
    assert _sent(fake_ha, n) == [] and eng.last_status.template_id == "vacant"


# ---------------------------------------------------------------------------------------------------- an event removed


async def test_an_event_removed_before_decide_by_puts_the_day_back_on_the_default(eng, fake_ha):
    """The booking that took the day is cancelled at 09:00: no rule holds now, so the decision goes, with what it set, and
    the default takes over from its next chapter."""
    let_out = TemplateRule(id="let", name="Let out", template_id="vacant", conditions=[_cal("let")], set_occupied=False, note="Let out")
    _site(eng, let_out, default="standard_day")
    _booking(fake_ha, DAY, "Hall let to a choir")
    await _tick(eng, DAY, 0, 5)
    assert _decision(eng) == ["let", "vacant", True, {"occupied": False, "note": "Let out"}]
    _cancel(fake_ha, "Hall let to a choir")
    _stale(eng)
    n = len(fake_ha.calls)
    await _tick(eng, DAY, 9, 0)
    assert eng.plan(DAY) is None  # nothing left on the day: the plan goes
    assert _said(eng)[1:] == ["2026-09-22: now 'Standard day' (the default), was 'Vacant' (Let out): no matching event, from the next chapter"]
    assert _sent(fake_ha, n) == []
    assert eng.last_status.template_kind == "default" and eng.applied["deferred"]
    assert _template_posted(fake_ha) == ["Standard day", "default", "default"]
    await _tick(eng, DAY, 11, 45)
    assert eng.applied["chapter_id"] == "meal_lunch" and not eng.applied.get("deferred")


async def test_an_event_removed_after_decide_by_leaves_the_decision(eng, fake_ha):
    let_out = TemplateRule(id="let", name="Let out", template_id="vacant", conditions=[_cal("let")], set_occupied=False, note="Let out")
    _site(eng, let_out, default="standard_day")
    _booking(fake_ha, DAY, "Hall let to a choir")
    await _tick(eng, DAY, 0, 5)
    _cancel(fake_ha, "Hall let to a choir")
    _stale(eng)
    await _tick(eng, DAY, 12, 0)  # "decide by" is 12:00: from then on the day is settled
    assert _decision(eng) == ["let", "vacant", True, {"occupied": False, "note": "Let out"}]
    assert len(_said(eng)) == 1 and eng.last_status.template_id == "vacant"


# ---------------------------------------------------------------------------------------------------- cannot tell


async def test_a_calendar_that_cannot_be_read_holds_an_occupied_night(eng, fake_ha):
    """Review focus 1: "Group in" (the north calendar) above "Every day" (vacant), "decide by" 21:00, the default the
    brighter day. In the evening the north calendar stops answering: the decision stays, nothing is sent or said. The next
    night, still unread at 00:05, is what it was last known to be: "Group in" takes it, "Every day" does not. Once the
    calendar answers, that is an ordinary decision."""
    group_in = TemplateRule(id="group_in", name="Group in", template_id="standard_day", conditions=[_cal()], set_occupied=True)
    _site(eng, group_in, EVERY_DAY, default="standard_day", decide_by="21:00")
    _booking(fake_ha, DAY, "Youth group", days=2)
    await _tick(eng, DAY, 0, 5)
    assert _decision(eng) == ["group_in", "standard_day", True, {"occupied": True}]
    await _tick(eng, DAY, 18, 30)
    fake_ha.unanswered_calendars.add(NORTH)
    _stale(eng)
    n = len(fake_ha.calls)
    await _tick(eng, DAY, 19, 0)
    assert len(fake_ha.calls) > n  # read, without the north calendar
    assert eng.calendar_cache[DAY.isoformat()][1][NORTH] is None
    assert _decision(eng) == ["group_in", "standard_day", True, {"occupied": True}]
    assert _sent(fake_ha, n) == [] and _said(eng) == ["'Group in' takes 2026-09-22: Standard day (calendar: Youth group)"]
    nxt = DAY + timedelta(days=1)
    await _tick(eng, nxt, 0, 5)
    assert _decision(eng, nxt) == ["group_in", "standard_day", True, {"occupied": True}] and eng.plan(nxt).decision.last_known
    fake_ha.unanswered_calendars.discard(NORTH)
    await _tick(eng, nxt, 0, 6)  # asked again within the minute
    assert _decision(eng, nxt) == ["group_in", "standard_day", True, {"occupied": True}] and not eng.plan(nxt).decision.last_known


async def test_a_named_condition_that_cannot_be_told_holds_the_day(eng, fake_ha):
    """The same through a named condition: "Group in" is a condition on the north calendar, used by a rule. While it
    cannot be told, the rule beneath does not take the day; when it holds, its rule does."""
    group = NamedCondition(id="group_in", name="Group in", conditions=[_cal()])
    rule = TemplateRule(id="group", name="Group", template_id="standard_day", conditions=[_named("group_in")])
    _site(eng, rule, EVERY_DAY, default="standard_day", named=(group,))
    fake_ha.unanswered_calendars.add(NORTH)
    _booking(fake_ha, DAY, "Youth group")
    await _tick(eng, DAY, 0, 5)
    assert eng.plan(DAY) is None and _said(eng) == []
    fake_ha.unanswered_calendars.discard(NORTH)
    await _tick(eng, DAY, 0, 6)
    assert _decision(eng) == ["group", "standard_day", True, {}]
    # The calendar stops answering again before "decide by": the decision stays.
    fake_ha.unanswered_calendars.add(NORTH)
    _cancel(fake_ha, "Youth group")
    _stale(eng)
    await _tick(eng, DAY, 9, 0)
    assert _decision(eng) == ["group", "standard_day", True, {}] and len(_said(eng)) == 1
    # It answers, with the booking gone: "Every day" now takes the day.
    fake_ha.unanswered_calendars.discard(NORTH)
    await _tick(eng, DAY, 9, 1)
    assert _decision(eng) == ["every_day", "vacant", True, {}]
    assert _said(eng)[1:] == ["2026-09-22: now 'Vacant' (Every day), was 'Standard day' (Group): every day, at once"]


async def test_a_sensor_waiting_above_does_not_hold_the_day(eng, fake_ha):
    """A rule above that waits only on a plain sensor with no answer is today's "pending": the rule beneath takes the day,
    as before."""
    _site(eng, GUESTS, BOOKED)
    del fake_ha.states["input_boolean.guests"]
    _booking(fake_ha, DAY, "Group visit")
    await _tick(eng, DAY, 0, 5)
    assert _decision(eng)[:3] == ["booked", "standard_day", False]


# ---------------------------------------------------------------------------------------------------- what is not judged again


async def test_a_decision_that_read_a_sensor_is_never_judged_again(eng, fake_ha):
    """A sensor in the rule that won, in a rule above it, or in a named condition of either: the decision is settled."""
    _site(eng, GUESTS, BOOKED, WEEKDAYS)
    _booking(fake_ha, DAY, "Group visit")
    await _tick(eng, DAY, 0, 5)
    assert _decision(eng) == ["booked", "standard_day", False, {"occupied": True, "note": "Group in"}]
    _cancel(fake_ha, "Group visit")
    _stale(eng)
    await _tick(eng, DAY, 9, 0)
    assert _decision(eng)[:2] == ["booked", "standard_day"] and len(_said(eng)) == 1


async def test_a_sensor_rule_that_won_is_settled(eng, fake_ha):
    _site(eng, GUESTS, WEEKDAYS)
    fake_ha.set("input_boolean.guests", "on")
    await _tick(eng, DAY, 0, 5)
    assert _decision(eng) == ["guests", "standard_day", False, {}]
    fake_ha.set("input_boolean.guests", "off")
    _stale(eng)
    await _tick(eng, DAY, 9, 0)
    assert _decision(eng)[:3] == ["guests", "standard_day", False] and len(_said(eng)) == 1


async def test_a_named_condition_with_a_sensor_settles_the_decision(eng, fake_ha):
    hosted = NamedCondition(id="hosted", name="Hosted", conditions=[_cal(), _sensor()])
    above = TemplateRule(id="hosted", name="Hosted", template_id="standard_day", conditions=[_named("hosted")])
    _site(eng, above, BOOKED, named=(hosted,))
    _booking(fake_ha, DAY, "Group visit")
    await _tick(eng, DAY, 0, 5)
    assert _decision(eng)[:3] == ["booked", "standard_day", False]


async def test_a_named_condition_of_calendars_and_dates_is_judged_again(eng, fake_ha):
    group = NamedCondition(id="group_in", name="Group in", conditions=[_cal(), _weekdays()])
    rule = TemplateRule(id="group", name="Group", template_id="standard_day", conditions=[_named("group_in")])
    _site(eng, rule, WEEKDAYS, named=(group,))
    await _tick(eng, DAY, 0, 5)
    assert _decision(eng)[:3] == ["weekdays", "vacant", True]
    _booking(fake_ha, DAY, "Youth group")
    _stale(eng)
    await _tick(eng, DAY, 10, 0)
    assert _decision(eng)[:3] == ["group", "standard_day", True]
    assert _said(eng)[1:] == [
        "2026-09-22: now 'Standard day' (Group), was 'Vacant' (Weekdays): calendar: Youth group; Tuesday, from the next chapter"
    ]


# ---------------------------------------------------------------------------------------------------- what the rule set


async def test_what_the_rule_set_is_taken_back_and_the_new_rule_s_applied(eng, fake_ha):
    quiet = TemplateRule(id="quiet", name="Quiet", template_id="vacant", conditions=[_weekdays()], set_occupied=True, auto="on", note="Quiet day")
    booked = TemplateRule(id="booked", name="Booked", template_id="standard_day", conditions=[_cal()], set_occupied=False, note="Group in")
    _site(eng, booked, quiet)
    eng.store.put(KIND_PLAN, DAY.isoformat(), {"date": DAY.isoformat(), "notes": "Bring the keys"})
    await _tick(eng, DAY, 0, 5)
    assert _decision(eng) == ["quiet", "vacant", True, {"occupied": True, "auto": "on", "note": "Quiet day"}]
    assert _extras(eng) == [True, "on", "Bring the keys\nQuiet day"]
    _booking(fake_ha, DAY, "Group visit")
    _stale(eng)
    await _tick(eng, DAY, 10, 0)
    assert _decision(eng) == ["booked", "standard_day", True, {"occupied": False, "note": "Group in"}]
    assert _extras(eng) == [False, "default", "Bring the keys\nGroup in"]


async def test_a_field_a_person_changed_since_is_not_taken_back(eng, fake_ha):
    quiet = TemplateRule(id="quiet", name="Quiet", template_id="vacant", conditions=[_weekdays()], set_occupied=True, auto="on", note="Quiet day")
    booked = TemplateRule(id="booked", name="Booked", template_id="standard_day", conditions=[_cal()], set_occupied=True, auto="off", note="Group in")
    _site(eng, booked, quiet)
    await _tick(eng, DAY, 0, 5)
    assert _extras(eng) == [True, "on", "Quiet day"]
    # A person, after the decision: the day set vacant, auto mode off, the note reworded.
    eng.set_occupied(DAY, False)
    plan = eng.plan(DAY)
    plan.auto = "off"
    plan.notes = "Quiet day, side door open"
    eng.store.put(KIND_PLAN, DAY.isoformat(), plan.model_dump())
    _booking(fake_ha, DAY, "Group visit")
    _stale(eng)
    await _tick(eng, DAY, 10, 0)
    # Nothing of theirs is undone, and Booked sets only what is still free: its note.
    assert _extras(eng) == [False, "off", "Quiet day, side door open\nGroup in"]
    assert _decision(eng) == ["booked", "standard_day", True, {"note": "Group in"}]


# ---------------------------------------------------------------------------------------------------- planned by hand


async def test_a_day_planned_by_hand_is_never_touched(eng, fake_ha):
    _site(eng, BOOKED, WEEKDAYS)
    await _tick(eng, DAY, 0, 5)
    ok, _ = await eng.swap_template({"template_id": "vacant", "when": "next_chapter"}, source="the app")
    assert ok
    before = eng.plan(DAY).model_dump()
    _booking(fake_ha, DAY, "Group visit")
    _stale(eng)
    await _tick(eng, DAY, 10, 0)
    assert eng.plan(DAY).model_dump() == before
    assert len(_said(eng)) == 1 and eng.last_status.template_kind == "custom"


async def test_a_day_with_its_own_chapters_is_never_touched(eng, fake_ha):
    _site(eng, BOOKED, WEEKDAYS)
    await _tick(eng, DAY, 0, 5)
    eng.detach_day(DAY)
    before = eng.plan(DAY).model_dump()
    _booking(fake_ha, DAY, "Group visit")
    _stale(eng)
    await _tick(eng, DAY, 10, 0)
    assert eng.plan(DAY).model_dump() == before and len(_said(eng)) == 1


# ---------------------------------------------------------------------------------------------------- two storylines


async def test_two_storylines_on_one_calendar_each_keep_their_own_decide_by(eng, fake_ha, store, tmp_path):
    """Main decides by 10:00, the exterior by 12:00; one booking added at 11:00 on the calendar both read: only the
    exterior's decision changes, and only it says so."""
    from .test_storylines import _storyline

    _site(eng, BOOKED, WEEKDAYS, decide_by="10:00")
    ext = _storyline(store, fake_ha, tmp_path)
    ext.store.put(KIND_TEMPLATE, "x_group", Template(id="x_group", name="Exterior group", chapters=[_x_chapter()]).model_dump())
    s = ext.settings()
    s.rules = [
        TemplateRule(id="x_booked", name="Booked outside", template_id="x_group", conditions=[_cal()]),
        TemplateRule(id="x_every", name="Every day outside", template_id="x_day"),
    ]
    s.rule_scan_until = "12:00"
    ext.save_settings(s)
    for e in (eng, ext):
        await _tick(e, DAY, 0, 5)
    assert _decision(eng)[:3] == ["weekdays", "vacant", True] and _decision(ext)[:3] == ["x_every", "x_day", True]
    _booking(fake_ha, DAY, "Group visit")
    for e in (eng, ext):
        _stale(e)
        await _tick(e, DAY, 11, 0)
    assert _decision(eng)[:2] == ["weekdays", "vacant"] and len(_said(eng)) == 1
    assert _decision(ext)[:3] == ["x_booked", "x_group", True]
    assert _said(ext)[1:] == [
        "2026-09-22: now 'Exterior group' (Booked outside), was 'Exterior day' (Every day outside): calendar: Group visit, at once"
    ]


def _x_chapter() -> Chapter:
    return Chapter(
        id="group", name="Group", start=ChapterStart(kind="clock", time="00:00"), variants=[Variant(key="on", label="On", scene_ids=["x_late"])]
    )


# ---------------------------------------------------------------------------------------------------- restarts and reads


async def test_a_restart_between_the_decision_and_the_change(eng, fake_ha, store, tmp_path):
    """The record survives a restart; the change is made once, on the first read after it, and never again."""
    _site(eng, BOOKED, WEEKDAYS)
    await _tick(eng, DAY, 0, 5)
    _booking(fake_ha, DAY, "Group visit")
    again = make_engine(store, fake_ha, tmp_path)
    assert _decision(again) == ["weekdays", "vacant", True, {"occupied": False, "note": "Quiet day"}]
    await _tick(again, DAY, 10, 0)
    assert _decision(again)[:2] == ["booked", "standard_day"] and len(_said(again)) == 1
    third = make_engine(store, fake_ha, tmp_path)
    await _tick(third, DAY, 10, 20)
    assert _decision(third)[:2] == ["booked", "standard_day"] and _said(third) == []
    assert _extras(third) == [True, "default", "Group in"]


async def test_the_same_answers_read_again_change_nothing(eng, fake_ha, monkeypatch):
    """A read that answers as before: nothing saved, said or sent. A tick that reads nothing does not judge at all."""
    _site(eng, BOOKED, WEEKDAYS)
    await _tick(eng, DAY, 0, 5)
    await _tick(eng, DAY, 0, 6)
    puts: list = []
    put = eng.store.put
    monkeypatch.setattr(eng.store, "put", lambda kind, key, body: (puts.append(kind), put(kind, key, body))[1])
    judged: list = []
    judge = eng._judge_rules
    monkeypatch.setattr(eng, "_judge_rules", lambda d, s, *, live, **kw: (judged.append((d, live)), judge(d, s, live=live, **kw))[1])
    n = len(fake_ha.calls)
    await _tick(eng, DAY, 0, 7)  # the cache is fresh: nothing read, nothing judged again
    assert (DAY, True) not in judged
    _stale(eng)
    await _tick(eng, DAY, 0, 21)  # read again, the same answers
    assert (DAY, True) in judged
    assert KIND_PLAN not in puts and len(_said(eng)) == 1 and _sent(fake_ha, n) == []


async def test_nothing_is_decided_or_judged_again_before_the_building_is_placed(store, fake_ha, tmp_path):
    load_seed(store, "starter")
    fake_ha.config["time_zone"] = "Etc/GMT+7"
    eng = make_engine(store, fake_ha, tmp_path, connect=False)
    _site(eng, BOOKED, WEEKDAYS)
    await _tick(eng, DAY, 0, 5)
    assert eng._place is None and eng.plan(DAY) is None and _said(eng) == []
    eng._on_connection(True)
    await _tick(eng, DAY, 0, 6)
    assert _decision(eng)[:2] == ["weekdays", "vacant"]
    eng._place = None  # (as before the building was placed)
    _booking(fake_ha, DAY, "Group visit")
    _stale(eng)
    await _tick(eng, DAY, 10, 0)  # the calendars are read, but nothing is judged
    assert _decision(eng)[:2] == ["weekdays", "vacant"] and len(_said(eng)) == 1
    eng._on_connection(True)
    await _tick(eng, DAY, 10, 1)  # placed: the answers read at 10:00 are judged now
    assert _decision(eng)[:2] == ["booked", "standard_day"]


async def test_while_home_assistant_is_away_a_decision_stays(eng, fake_ha):
    _site(eng, BOOKED, WEEKDAYS)
    await _tick(eng, DAY, 0, 5)
    _booking(fake_ha, DAY, "Group visit")
    await eng.fetch_events(DAY, DAY)  # the Planner reads the day just before Home Assistant goes away
    fake_ha.connected.clear()
    await _tick(eng, DAY, 10, 0)
    assert _decision(eng)[:2] == ["weekdays", "vacant"] and len(_said(eng)) == 1
    fake_ha.connected.set()
    await _tick(eng, DAY, 10, 1)
    assert _decision(eng)[:2] == ["booked", "standard_day"]


async def test_a_day_decided_before_this_release_is_settled(eng, fake_ha):
    """A decision stored by 0.25.0 has no `ahead`: it loads as settled and is never judged again."""
    _site(eng, BOOKED, WEEKDAYS)
    old = {
        "template_id": "vacant",
        "rule_id": "weekdays",
        "rule_name": "Weekdays",
        "why": "Tuesday",
        "at": _at(DAY, 0, 5).isoformat(),
        "matched": ["weekdays"],
    }
    eng.store.put(KIND_PLAN, DAY.isoformat(), {"date": DAY.isoformat(), "decision": old})
    assert _decision(eng) == ["weekdays", "vacant", False, {}]
    _booking(fake_ha, DAY, "Group visit")
    await _tick(eng, DAY, 10, 0)
    assert _decision(eng)[:3] == ["weekdays", "vacant", False] and _said(eng) == []


# ---------------------------------------------------------------------------------------------------- as before


# Recorded at 193e378, the commit before this change, by running this scenario there (JSON form: tuples read as lists).
AS_BEFORE = {
    "trace": [
        [
            "2026-09-22",
            "00:05",
            ["summer", "standard_day", "in 06-01 – 09-24; Tuesday", "2026-09-22T00:05:00-07:00", ["summer"]],
            [None, "on", "Summer"],
            "standard_day",
            "rule",
        ],
        [
            "2026-09-22",
            "00:21",
            ["summer", "standard_day", "in 06-01 – 09-24; Tuesday", "2026-09-22T00:05:00-07:00", ["summer"]],
            [None, "on", "Summer"],
            "standard_day",
            "rule",
        ],
        [
            "2026-09-22",
            "09:00",
            ["summer", "standard_day", "in 06-01 – 09-24; Tuesday", "2026-09-22T00:05:00-07:00", ["summer"]],
            [None, "on", "Summer"],
            "standard_day",
            "rule",
        ],
        [
            "2026-09-22",
            "09:16",
            ["summer", "standard_day", "in 06-01 – 09-24; Tuesday", "2026-09-22T00:05:00-07:00", ["summer"]],
            [None, "on", "Summer"],
            "standard_day",
            "rule",
        ],
        [
            "2026-09-22",
            "10:00",
            ["summer", "standard_day", "in 06-01 – 09-24; Tuesday", "2026-09-22T00:05:00-07:00", ["summer"]],
            [None, "on", "Summer"],
            "standard_day",
            "rule",
        ],
        [
            "2026-09-22",
            "13:00",
            ["summer", "standard_day", "in 06-01 – 09-24; Tuesday", "2026-09-22T00:05:00-07:00", ["summer"]],
            [None, "on", "Summer"],
            "standard_day",
            "rule",
        ],
        ["2026-09-25", "00:05", None, None, "vacant", "default"],
        ["2026-09-25", "00:21", None, None, "vacant", "default"],
        [
            "2026-09-25",
            "09:00",
            ["guests", "standard_day", "input_boolean.guests is on", "2026-09-25T09:00:00-07:00", ["guests"]],
            [None, "default", ""],
            "standard_day",
            "rule",
        ],
        [
            "2026-09-25",
            "09:16",
            ["guests", "standard_day", "input_boolean.guests is on", "2026-09-25T09:00:00-07:00", ["guests"]],
            [None, "default", ""],
            "standard_day",
            "rule",
        ],
        [
            "2026-09-25",
            "10:00",
            ["guests", "standard_day", "input_boolean.guests is on", "2026-09-25T09:00:00-07:00", ["guests"]],
            [None, "default", ""],
            "standard_day",
            "rule",
        ],
        [
            "2026-09-25",
            "13:00",
            ["guests", "standard_day", "input_boolean.guests is on", "2026-09-25T09:00:00-07:00", ["guests"]],
            [None, "default", ""],
            "standard_day",
            "rule",
        ],
        ["2026-09-26", "00:05", ["rest", "vacant", "Saturday", "2026-09-26T00:05:00-07:00", ["rest"]], [None, "default", ""], "vacant", "rule"],
        ["2026-09-26", "00:21", ["rest", "vacant", "Saturday", "2026-09-26T00:05:00-07:00", ["rest"]], [None, "default", ""], "vacant", "rule"],
        ["2026-09-26", "09:00", ["rest", "vacant", "Saturday", "2026-09-26T00:05:00-07:00", ["rest"]], [None, "default", ""], "vacant", "rule"],
        ["2026-09-26", "09:16", ["rest", "vacant", "Saturday", "2026-09-26T00:05:00-07:00", ["rest"]], [None, "default", ""], "vacant", "rule"],
        ["2026-09-26", "10:00", ["rest", "vacant", "Saturday", "2026-09-26T00:05:00-07:00", ["rest"]], [None, "default", ""], "vacant", "rule"],
        ["2026-09-26", "13:00", ["rest", "vacant", "Saturday", "2026-09-26T00:05:00-07:00", ["rest"]], [None, "default", ""], "vacant", "rule"],
        [
            "2026-09-27",
            "00:05",
            ["sundays", "vacant", "Sunday", "2026-09-27T00:05:00-07:00", ["sundays"]],
            [False, "default", "Sunday"],
            "vacant",
            "rule",
        ],
        [
            "2026-09-27",
            "00:21",
            ["sundays", "vacant", "Sunday", "2026-09-27T00:05:00-07:00", ["sundays"]],
            [False, "default", "Sunday"],
            "vacant",
            "rule",
        ],
        [
            "2026-09-27",
            "09:00",
            ["sundays", "vacant", "Sunday", "2026-09-27T00:05:00-07:00", ["sundays"]],
            [False, "default", "Sunday"],
            "vacant",
            "rule",
        ],
        [
            "2026-09-27",
            "09:16",
            ["sundays", "vacant", "Sunday", "2026-09-27T00:05:00-07:00", ["sundays"]],
            [False, "default", "Sunday"],
            "vacant",
            "rule",
        ],
        [
            "2026-09-27",
            "10:00",
            ["sundays", "vacant", "Sunday", "2026-09-27T00:05:00-07:00", ["sundays"]],
            [False, "default", "Sunday"],
            "vacant",
            "rule",
        ],
        [
            "2026-09-27",
            "13:00",
            ["sundays", "vacant", "Sunday", "2026-09-27T00:05:00-07:00", ["sundays"]],
            [False, "default", "Sunday"],
            "vacant",
            "rule",
        ],
    ],
    "said": [
        ["info", "'Summer weekdays' takes 2026-09-22: Standard day (in 06-01 – 09-24; Tuesday)"],
        ["info", "'Guests' takes 2026-09-25: Standard day (input_boolean.guests is on)"],
        ["info", "'Saturdays' takes 2026-09-26: Vacant (Saturday)"],
        ["info", "'Sundays' takes 2026-09-27: Vacant (Sunday)"],
    ],
    "posted": [
        [
            "0",
            [
                {"date": "2026-09-23", "template": "Standard day", "template_id": "standard_day", "kind": "rule", "pending": False, "away": False},
                {"date": "2026-09-24", "template": "Standard day", "template_id": "standard_day", "kind": "rule", "pending": False, "away": False},
                {"date": "2026-09-25", "template": "Vacant", "template_id": "vacant", "kind": "default", "pending": True, "away": False},
                {"date": "2026-09-26", "template": "Vacant", "template_id": "vacant", "kind": "rule", "pending": True, "away": False},
                {"date": "2026-09-27", "template": "Vacant", "template_id": "vacant", "kind": "rule", "pending": False, "away": False},
                {"date": "2026-09-28", "template": "Vacant", "template_id": "vacant", "kind": "default", "pending": True, "away": False},
            ],
        ],
        [
            "0",
            [
                {"date": "2026-09-26", "template": "Vacant", "template_id": "vacant", "kind": "rule", "pending": True, "away": False},
                {"date": "2026-09-27", "template": "Vacant", "template_id": "vacant", "kind": "rule", "pending": False, "away": False},
                {"date": "2026-09-28", "template": "Vacant", "template_id": "vacant", "kind": "default", "pending": True, "away": False},
                {"date": "2026-09-29", "template": "Vacant", "template_id": "vacant", "kind": "default", "pending": True, "away": False},
                {"date": "2026-09-30", "template": "Vacant", "template_id": "vacant", "kind": "default", "pending": True, "away": False},
                {"date": "2026-10-01", "template": "Vacant", "template_id": "vacant", "kind": "default", "pending": True, "away": False},
            ],
        ],
        [
            "0",
            [
                {"date": "2026-09-27", "template": "Vacant", "template_id": "vacant", "kind": "rule", "pending": False, "away": False},
                {"date": "2026-09-28", "template": "Vacant", "template_id": "vacant", "kind": "default", "pending": True, "away": False},
                {"date": "2026-09-29", "template": "Vacant", "template_id": "vacant", "kind": "default", "pending": True, "away": False},
                {"date": "2026-09-30", "template": "Vacant", "template_id": "vacant", "kind": "default", "pending": True, "away": False},
                {"date": "2026-10-01", "template": "Vacant", "template_id": "vacant", "kind": "default", "pending": True, "away": False},
                {"date": "2026-10-02", "template": "Vacant", "template_id": "vacant", "kind": "default", "pending": True, "away": False},
            ],
        ],
        [
            "0",
            [
                {"date": "2026-09-28", "template": "Vacant", "template_id": "vacant", "kind": "default", "pending": True, "away": False},
                {"date": "2026-09-29", "template": "Vacant", "template_id": "vacant", "kind": "default", "pending": True, "away": False},
                {"date": "2026-09-30", "template": "Vacant", "template_id": "vacant", "kind": "default", "pending": True, "away": False},
                {"date": "2026-10-01", "template": "Vacant", "template_id": "vacant", "kind": "default", "pending": True, "away": False},
                {"date": "2026-10-02", "template": "Vacant", "template_id": "vacant", "kind": "default", "pending": True, "away": False},
                {"date": "2026-10-03", "template": "Vacant", "template_id": "vacant", "kind": "rule", "pending": True, "away": False},
            ],
        ],
        ["Standard day", "rule", "Summer weekdays · in 06-01 – 09-24; Tuesday"],
        ["Standard day", "rule", "Summer weekdays · in 06-01 – 09-24; Tuesday"],
        ["Standard day", "rule", "Summer weekdays · in 06-01 – 09-24; Tuesday"],
        ["Vacant", "default", "default"],
        ["Standard day", "rule", "Guests · input_boolean.guests is on"],
        ["Standard day", "rule", "Guests · input_boolean.guests is on"],
        ["Vacant", "rule", "Saturdays · Saturday"],
        ["Vacant", "rule", "Sundays · Sunday"],
    ],
    "reads": 24,
}


async def test_a_site_with_rules_on_dates_and_sensors_decides_as_before(eng, fake_ha):
    """Cross-check, written to run at the commit before this change too: rules on weekdays, a date range and sensors (none
    on a calendar), with calendars set up and read every 15 minutes: the same decisions (rule, template, reason, time,
    conflicts), extras, Activity and posted days as before, over four days."""
    sundays = TemplateRule(id="sundays", name="Sundays", template_id="vacant", conditions=[_weekdays(6)], set_occupied=False, note="Sunday")
    summer = TemplateRule(
        id="summer",
        name="Summer weekdays",
        template_id="standard_day",
        conditions=[RuleCondition(kind="date_range", start="06-01", end="09-24"), _weekdays()],
        auto="on",
        note="Summer",
    )
    windy = TemplateRule(
        id="windy", name="Windy", template_id=None, conditions=[RuleCondition(kind="numeric", entity_id="sensor.wind", above=80)], auto="off"
    )
    rest = TemplateRule(id="rest", name="Saturdays", template_id="vacant", conditions=[_weekdays(5)])
    _site(eng, sundays, summer, GUESTS, windy, rest)
    _booking(fake_ha, DAY, "Something on the calendar")
    trace: list = []
    for d in (DAY, DAY + timedelta(days=3), DAY + timedelta(days=4), DAY + timedelta(days=5)):
        fake_ha.set("input_boolean.guests", "off", 3600)
        fake_ha.set("sensor.wind", "20")
        for hh, mm, change in ((0, 5, None), (0, 21, None), (9, 0, "guests"), (9, 16, None), (10, 0, "wind"), (13, 0, None)):
            if change == "guests":
                fake_ha.set("input_boolean.guests", "on")
            elif change == "wind":
                fake_ha.set("sensor.wind", "90")
            _stale(eng)
            await _tick(eng, d, hh, mm)
            p = eng.plan(d)
            dec = p.decision if p else None
            trace.append(
                [
                    d.isoformat(),
                    f"{hh:02d}:{mm:02d}",
                    [dec.rule_id, dec.template_id, dec.why, dec.at, dec.matched] if dec else None,
                    [p.occupied, p.auto, p.notes] if p else None,
                    eng.last_status.template_id,
                    eng.last_status.template_kind,
                ]
            )
    said = [(e["entry"]["level"], e["entry"]["message"]) for e in eng.events if e.get("type") == "log" and e["entry"]["kind"] in ("rule", "plan")]
    posted = [[p[1], p[2]["days"][:6]] for p in getattr(fake_ha, "posted", []) if p[0] == "sensor.cadence_days"]
    posted += [[a["template"], a["template_kind"], a["template_reason"]] for a in _posts(fake_ha, "sensor.cadence_status")]
    got = {"trace": trace, "said": said, "posted": posted, "reads": len([c for c in fake_ha.calls if c[:2] == ("calendar", "get_events")])}
    assert json.loads(json.dumps(got)) == AS_BEFORE


def _no_calendar(eng, *rules: TemplateRule, decide_by: str = "12:00") -> None:
    _site(eng, *rules, decide_by=decide_by)
    s = eng.settings()
    s.calendars = []
    eng.save_settings(s)


TUESDAYS = TemplateRule(id="tuesdays", name="Tuesdays open", template_id="standard_day", conditions=[_weekdays(1)], note="Open")


async def test_on_a_site_with_no_calendar_a_rule_edited_before_decide_by_is_judged_again(eng, fake_ha):
    """Rules on dates only, no calendar: decided "Weekdays" at 00:05; at 10:30 a rule is added above it. The next tick
    judges the day again and replaces the decision through the same path, from the next chapter, with one Activity line."""
    _no_calendar(eng, WEEKDAYS)
    await _tick(eng, DAY, 0, 5)
    await _tick(eng, DAY, 10, 29)
    s = eng.settings()
    s.rules = [TUESDAYS, WEEKDAYS]
    _freeze(eng, _at(DAY, 10, 30))
    eng.save_settings(s)
    n = len(fake_ha.calls)
    await _tick(eng, DAY, 10, 30)
    assert _decision(eng) == ["tuesdays", "standard_day", True, {"note": "Open"}]
    assert _extras(eng) == [None, "default", "Open"]
    assert _said(eng)[1:] == ["2026-09-22: now 'Standard day' (Tuesdays open), was 'Vacant' (Weekdays): Tuesday, from the next chapter"]
    assert _sent(fake_ha, n) == [] and eng.applied["deferred"]
    await _tick(eng, DAY, 10, 31)
    await _tick(eng, DAY, 11, 0)
    assert len(_said(eng)) == 2  # judged once for the save, not on every tick


async def test_on_a_site_with_no_calendar_a_rule_edited_after_decide_by_changes_nothing(eng, fake_ha):
    _no_calendar(eng, WEEKDAYS)
    await _tick(eng, DAY, 0, 5)
    s = eng.settings()
    s.rules = [TUESDAYS, WEEKDAYS]
    eng.save_settings(s)
    await _tick(eng, DAY, 13, 0)
    assert _decision(eng)[:2] == ["weekdays", "vacant"] and len(_said(eng)) == 1


async def test_an_edit_that_leaves_the_same_rule_winning_saves_and_says_nothing(eng, fake_ha, monkeypatch):
    _no_calendar(eng, WEEKDAYS, EVERY_DAY)
    await _tick(eng, DAY, 0, 5)
    s = eng.settings()
    s.rules = [WEEKDAYS, EVERY_DAY.model_copy(update={"note": "Every day"}), TUESDAYS]
    eng.save_settings(s)
    puts: list = []
    put = eng.store.put
    monkeypatch.setattr(eng.store, "put", lambda kind, key, body: (puts.append(kind), put(kind, key, body))[1])
    took: list = []
    take = eng._take
    monkeypatch.setattr(eng, "_take", lambda d, s: (took.append(d), take(d, s))[1])
    await _tick(eng, DAY, 10, 0)
    assert took == [DAY]  # judged again
    assert KIND_PLAN not in puts and len(_said(eng)) == 1 and _decision(eng)[:2] == ["weekdays", "vacant"]


async def test_a_storyline_s_rules_saved_judge_only_that_storyline_again(eng, fake_ha, store, tmp_path, monkeypatch):
    from .test_storylines import _storyline

    _no_calendar(eng, WEEKDAYS)
    ext = _storyline(store, fake_ha, tmp_path)
    ext.store.put(KIND_TEMPLATE, "x_group", Template(id="x_group", name="Exterior group", chapters=[_x_chapter()]).model_dump())
    s = ext.settings()
    s.rules = [TemplateRule(id="x_every", name="Every day outside", template_id="x_day")]
    ext.save_settings(s)
    for e in (eng, ext):
        await _tick(e, DAY, 0, 5)
    assert _decision(eng)[:2] == ["weekdays", "vacant"] and _decision(ext)[:2] == ["x_every", "x_day"]
    s = ext.settings()
    s.rules = [TemplateRule(id="x_tue", name="Tuesdays outside", template_id="x_group", conditions=[_weekdays(1)]), *s.rules]
    ext.save_settings(s)
    took: list = []
    take = eng._take
    monkeypatch.setattr(eng, "_take", lambda d, s: (took.append(d), take(d, s))[1])
    for e in (eng, ext):
        await _tick(e, DAY, 10, 0)
    assert took == [] and len(_said(eng)) == 1
    assert _decision(ext)[:2] == ["x_tue", "x_group"]
    assert _said(ext)[1:] == ["2026-09-22: now 'Exterior group' (Tuesdays outside), was 'Exterior day' (Every day outside): Tuesday, at once"]


async def test_a_rule_changed_before_decide_by_counts_at_the_next_read(eng, fake_ha):
    """A decision made from calendars and dates alone is judged with the rules as they are when the calendars are next read:
    a rule paused (or changed, or another added above) before "decide by" can replace it."""
    _site(eng, BOOKED, WEEKDAYS, EVERY_DAY)
    await _tick(eng, DAY, 0, 5)
    s = eng.settings()
    s.rules = [BOOKED, WEEKDAYS.model_copy(update={"enabled": False}), EVERY_DAY]
    eng.save_settings(s)
    _stale(eng)
    await _tick(eng, DAY, 9, 0)
    assert _decision(eng) == ["every_day", "vacant", True, {}]
    assert _extras(eng) == [None, "default", ""]  # Weekdays' occupancy and note taken back
    assert not eng.applied.get("deferred")  # the same template: nothing waits for the next chapter
    assert _said(eng)[1:] == ["2026-09-22: now 'Vacant' (Every day), was 'Vacant' (Weekdays): every day"]


def test_cannot_tell_is_a_calendar_not_read_or_a_named_condition_not_told_never_a_plain_sensor():
    from cadence.engine.rules import cannot_tell, match_rule

    group = NamedCondition(id="group_in", name="Group in", conditions=[_cal()])
    named = {"group_in": group}
    unread = {NORTH: None, SOUTH: []}
    off: dict = {}

    def sensor(ref):
        return off.get(ref)

    def numeric(ref):
        return None

    cases = [
        (TemplateRule(id="a", name="a", conditions=[_cal()]), unread, True),
        (TemplateRule(id="b", name="b", conditions=[_cal(negate=True)]), unread, True),
        (TemplateRule(id="c", name="c", conditions=[_cal()]), None, True),  # the day not read at all
        (TemplateRule(id="d", name="d", conditions=[_named("group_in")]), unread, True),
        (TemplateRule(id="e", name="e", conditions=[_named("gone")]), [], True),  # a condition that was removed
        (TemplateRule(id="f", name="f", conditions=[_sensor()]), [], False),  # a plain sensor with no answer: pending, as before
        (TemplateRule(id="g", name="g", conditions=[_sensor(), _cal()]), [{"calendar": NORTH, "summary": "x"}], False),
        (TemplateRule(id="h", name="h", conditions=[_weekdays(6), _cal()]), unread, False),  # does not hold: a Tuesday
        (TemplateRule(id="i", name="i", conditions=[_cal()]), {NORTH: [{"summary": "x"}], SOUTH: None}, False),  # holds
    ]
    for rule, events, want in cases:
        assert cannot_tell(rule, DAY, events, sensor, numeric, named, {}) is want, rule.id
        if want:
            assert match_rule(rule, DAY, events, sensor, numeric, named, {})[0] is None


async def test_a_day_put_back_on_the_default_is_taken_again_as_a_first_decision(eng, fake_ha):
    """A booking cancelled at 09:00 and made again at 10:00: the second decision is a first one, made as before, and comes
    in at once (as a rule taking an undecided day always has); only a replaced or removed decision waits for the next chapter."""
    let_out = TemplateRule(id="let", name="Let out", template_id="vacant", conditions=[_cal("let")])
    _site(eng, let_out, default="standard_day")
    _booking(fake_ha, DAY, "Hall let to a choir")
    await _tick(eng, DAY, 0, 5)
    _cancel(fake_ha, "Hall let to a choir")
    _stale(eng)
    await _tick(eng, DAY, 9, 0)
    assert eng.plan(DAY) is None and eng.applied["deferred"]
    _booking(fake_ha, DAY, "Hall let to a choir")
    _stale(eng)
    await _tick(eng, DAY, 10, 0)
    assert _decision(eng) == ["let", "vacant", True, {}]
    assert _said(eng)[2:] == ["'Let out' takes 2026-09-22: Vacant (calendar: Hall let to a choir)"]
    assert eng.applied["chapter_id"] == "security" and not eng.applied.get("deferred")


async def test_a_day_put_back_to_automatic_is_judged_on_what_was_read_meanwhile(eng, fake_ha):
    """A day chosen by hand is not judged; put back to automatic ("now"), the read made meanwhile is judged at once, and the
    change, its answer and its Activity line are about the template the day now runs; it comes in as the person asked."""
    _site(eng, BOOKED, WEEKDAYS)
    await _tick(eng, DAY, 0, 5)
    _freeze(eng, _at(DAY, 9, 0))
    await eng.swap_template({"template_id": "vacant", "when": "now"}, source="the app")
    _booking(fake_ha, DAY, "Group visit")
    _stale(eng)
    await _tick(eng, DAY, 9, 30)  # read while chosen by hand: not judged
    assert _decision(eng)[:2] == ["weekdays", "vacant"] and len(_said(eng)) == 1
    _freeze(eng, _at(DAY, 10, 0))
    ok, answer = await eng.swap_template({"template_id": "default", "when": "now"}, source="the app")
    assert ok and answer == "Today switched to Standard day"
    assert _decision(eng)[:2] == ["booked", "standard_day"]
    assert eng.applied["chapter_id"] == "daytime_am" and not eng.applied.get("deferred")
    plan_lines = [e["entry"]["message"] for e in eng.events if e.get("type") == "log" and e["entry"]["kind"] == "plan"]
    assert _said(eng)[1:] == ["2026-09-22: now 'Standard day' (Booked), was 'Vacant' (Weekdays): calendar: Group visit, at once"]
    assert plan_lines[-1] == "2026-09-22 switched to 'Standard day' from the app"


async def test_a_person_s_change_on_the_tick_that_replaces_keeps_what_they_asked_for(eng, fake_ha):
    """Put back to automatic just as the calendars are due to be read again: the read and the judging happen on the
    person's own tick, and their change comes in as they asked (now), not from the next chapter."""
    _site(eng, BOOKED, WEEKDAYS)
    await _tick(eng, DAY, 0, 5)
    _freeze(eng, _at(DAY, 9, 0))
    await eng.swap_template({"template_id": "vacant", "when": "now"}, source="the app")
    _booking(fake_ha, DAY, "Group visit")
    _stale(eng)
    _freeze(eng, _at(DAY, 10, 0))
    ok, _ = await eng.swap_template({"template_id": "default", "when": "now"}, source="the app")
    assert ok and _decision(eng)[:2] == ["booked", "standard_day"]
    assert eng.applied["chapter_id"] == "daytime_am" and not eng.applied.get("deferred")


# ---------------------------------------------------------------------------------------------------- a page opened earlier


def _client(eng):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from cadence.api import routes

    app = FastAPI()
    app.include_router(routes.build_router(eng))
    return TestClient(app)


async def test_a_planner_page_opened_before_a_replacement_cannot_put_the_old_decision_back(eng, fake_ha):
    """The page holds the day as decided at 00:05 ("Weekdays"); at 10:00 a booking replaces it ("Booked"); at 10:05 the
    page saves a note. The replacement stays, with what it set; nothing is sent at 10:05; the next read says nothing."""
    _site(eng, BOOKED, WEEKDAYS)
    await _tick(eng, DAY, 0, 5)
    c = _client(eng)
    page = c.get(f"/api/plans/{DAY.isoformat()}").json()
    _booking(fake_ha, DAY, "Group visit")
    _stale(eng)
    await _tick(eng, DAY, 10, 0)
    assert _decision(eng)[:2] == ["booked", "standard_day"]
    n = len(fake_ha.calls)
    page["notes"] = page["notes"] + "\nBring the keys"
    assert c.put(f"/api/plans/{DAY.isoformat()}", json=page).status_code == 200
    await _tick(eng, DAY, 10, 5)
    assert _decision(eng) == ["booked", "standard_day", True, {"occupied": True, "note": "Group in"}]
    assert _extras(eng) == [True, "default", "Bring the keys\nGroup in"]  # Weekdays' line (taken back) is not put back
    assert _sent(fake_ha, n) == [] and eng.applied["deferred"]
    _stale(eng)
    await _tick(eng, DAY, 10, 16)
    assert len(_said(eng)) == 2 and _decision(eng)[:2] == ["booked", "standard_day"]


async def test_on_a_page_opened_earlier_a_person_s_own_change_wins(eng, fake_ha):
    _site(eng, BOOKED, WEEKDAYS)
    await _tick(eng, DAY, 0, 5)
    c = _client(eng)
    page = c.get(f"/api/plans/{DAY.isoformat()}").json()
    _booking(fake_ha, DAY, "Group visit")
    _stale(eng)
    await _tick(eng, DAY, 10, 0)
    page["occupied"] = None  # the person set occupancy back to automatic (Weekdays had set it vacant)
    page["auto"] = "off"
    assert c.put(f"/api/plans/{DAY.isoformat()}", json=page).status_code == 200
    assert _decision(eng)[:2] == ["booked", "standard_day"]
    assert _extras(eng) == [None, "off", "Group in"]


async def test_a_page_that_is_not_stale_saves_as_before(eng, fake_ha):
    _site(eng, BOOKED, WEEKDAYS)
    await _tick(eng, DAY, 0, 5)
    c = _client(eng)
    page = c.get(f"/api/plans/{DAY.isoformat()}").json()
    assert c.put(f"/api/plans/{DAY.isoformat()}", json={**page, "decision": None}).status_code == 200
    assert _decision(eng) == ["weekdays", "vacant", True, {"occupied": False, "note": "Quiet day"}]  # never removed by a page
    assert _extras(eng) == [False, "default", "Quiet day"]
    page.update(occupied=True, auto="on", notes="Changed")
    assert c.put(f"/api/plans/{DAY.isoformat()}", json=page).status_code == 200
    assert _extras(eng) == [True, "on", "Changed"]  # the same decision: everything as sent
    assert _decision(eng)[:2] == ["weekdays", "vacant"]


async def test_a_day_planned_by_hand_or_with_no_decision_saves_as_before(eng, fake_ha):
    _site(eng, BOOKED, WEEKDAYS)
    c = _client(eng)
    later = (DAY + timedelta(days=2)).isoformat()
    body = {"date": later, "template_id": "standard_day", "occupied": True, "notes": "x", "auto": "off"}
    assert c.put(f"/api/plans/{later}", json=body).status_code == 200
    got = c.get(f"/api/plans/{later}").json()
    assert [got["template_id"], got["occupied"], got["notes"], got["auto"], got["decision"]] == ["standard_day", True, "x", "off", None]


async def test_a_page_from_before_this_release_saves_as_before(eng, fake_ha):
    """A page loaded before the update sends the decision without `ahead` and `set`: the same decision, so not stale."""
    _site(eng, BOOKED, WEEKDAYS)
    await _tick(eng, DAY, 0, 5)
    c = _client(eng)
    page = c.get(f"/api/plans/{DAY.isoformat()}").json()
    for key in ("ahead", "set"):
        del page["decision"][key]
    page.update(occupied=None, notes="Quiet day\nBring the keys")
    assert c.put(f"/api/plans/{DAY.isoformat()}", json=page).status_code == 200
    assert _decision(eng) == ["weekdays", "vacant", True, {"occupied": False, "note": "Quiet day"}]
    assert _extras(eng) == [None, "default", "Quiet day\nBring the keys"]


# ---------------------------------------------------------------------------------------------------- nothing left to start today


async def test_a_replacement_with_nothing_left_to_start_today_comes_in_at_once(eng, fake_ha):
    """The reviewer's probe: "Booked" (Standard day) took the day; the booking is cancelled at 10:00 and "Weekdays" now
    wins: Vacant, whose one chapter began at 00:00. Nothing of it is still to start today, so it comes in at once, as a
    template changed by hand "now" does (a hold is released), not at 00:05 the next day."""
    _site(eng, BOOKED, WEEKDAYS)
    _booking(fake_ha, DAY, "Group visit")
    await _tick(eng, DAY, 0, 5)
    await _tick(eng, DAY, 9, 0)
    assert eng.applied["chapter_id"] == "daytime_am"
    eng._begin_hold("The lights were changed by hand")
    _cancel(fake_ha, "Group visit")
    _stale(eng)
    n = len(fake_ha.calls)
    await _tick(eng, DAY, 10, 0)
    assert _decision(eng) == ["weekdays", "vacant", True, {"occupied": False, "note": "Quiet day"}]
    assert _said(eng)[1:] == ["2026-09-22: now 'Vacant' (Weekdays), was 'Standard day' (Booked): Tuesday, at once"]
    assert eng.applied["chapter_id"] == "security" and not eng.applied.get("deferred")
    assert _sent(fake_ha, n) != []  # Vacant's look, sent now
    assert not eng.hold.active  # released by the template change, as "now" always does
    assert [e for e in eng.journal.events if e["type"] == "template"][-1]["when"] == "now"
    assert eng.last_status.template_id == "vacant"


async def test_a_removal_to_a_default_with_nothing_left_to_start_today_comes_in_at_once(eng, fake_ha):
    let_out = TemplateRule(id="let", name="Let out", template_id="standard_day", conditions=[_cal("let")])
    _site(eng, let_out, default="vacant")
    _booking(fake_ha, DAY, "Hall let to a choir")
    await _tick(eng, DAY, 0, 5)
    await _tick(eng, DAY, 9, 0)
    _cancel(fake_ha, "Hall let to a choir")
    _stale(eng)
    await _tick(eng, DAY, 10, 0)
    assert eng.plan(DAY) is None
    assert _said(eng)[1:] == ["2026-09-22: now 'Vacant' (the default), was 'Standard day' (Let out): no matching event, at once"]
    assert eng.applied["chapter_id"] == "security" and not eng.applied.get("deferred")


async def test_a_chapter_waiting_for_its_condition_is_still_to_start(eng, fake_ha):
    """At 22:00 Standard day's last chapter (on the building's sleep, from 21:00) has not started: it is still to come, so
    a replacement by Standard day comes in from it, not at once."""
    _site(eng, BOOKED, WEEKDAYS, decide_by="23:00")
    eng.ha.set("input_boolean.asleep", "off", 3600)
    s = eng.settings()
    s.asleep_entity = "input_boolean.asleep"
    eng.save_settings(s)
    await _tick(eng, DAY, 0, 5)
    await _tick(eng, DAY, 21, 50)
    _booking(fake_ha, DAY, "Late group")
    _stale(eng)
    await _tick(eng, DAY, 22, 0)
    assert _decision(eng)[:2] == ["booked", "standard_day"]
    assert _said(eng)[1:] == ["2026-09-22: now 'Standard day' (Booked), was 'Vacant' (Weekdays): calendar: Late group, from the next chapter"]
    assert eng.applied["deferred"]


# ---------------------------------------------------------------------------------------------------- a first decision during an outage


async def test_a_date_rule_takes_the_day_while_home_assistant_is_away(eng, fake_ha):
    """The reviewer's probe: the building is placed, Home Assistant goes away before midnight; a rule on dates alone takes
    the day at 00:00, as before."""
    _no_calendar(eng, WEEKDAYS)
    await _tick(eng, DAY - timedelta(days=1), 22, 0)
    fake_ha.connected.clear()
    eng._on_connection(False)
    await _tick(eng, DAY, 0, 0)
    assert _decision(eng) == ["weekdays", "vacant", True, {"occupied": False, "note": "Quiet day"}]


async def test_a_calendar_rule_above_holds_the_day_while_home_assistant_is_away(eng, fake_ha):
    """The same with a calendar rule above it: the calendars cannot tell while Home Assistant is away (what was read before
    may no longer be so), so the day waits; once connected, the calendars are read and the day decided."""
    _site(eng, BOOKED, WEEKDAYS)
    await _tick(eng, DAY - timedelta(days=1), 23, 55)  # today read, no booking
    assert eng._cached_events(DAY) is not None
    fake_ha.connected.clear()
    eng._on_connection(False)
    await _tick(eng, DAY, 0, 0)
    assert eng.plan(DAY) is None and _said(eng) == []
    fake_ha.connected.set()
    eng._on_connection(True)
    await _tick(eng, DAY, 0, 1)
    assert _decision(eng)[:2] == ["weekdays", "vacant"]


async def test_after_a_restart_the_day_is_decided_once_the_place_is_known(store, fake_ha, tmp_path):
    """A first start with nothing saved: no place, nothing decided until Home Assistant first answers. A restart with the
    place saved: decided at once, before Home Assistant answers."""
    load_seed(store, "starter")
    fake_ha.config["time_zone"] = "Etc/GMT+7"
    fake_ha.connected.clear()
    first = make_engine(store, fake_ha, tmp_path, connect=False)
    _no_calendar(first, WEEKDAYS)
    await _tick(first, DAY, 0, 0)
    assert first._place is None and first.plan(DAY) is None
    fake_ha.connected.set()
    first._on_connection(True)  # the place is known and saved
    store.delete(KIND_PLAN, DAY.isoformat())
    fake_ha.connected.clear()
    again = make_engine(store, fake_ha, tmp_path, connect=False)
    assert again._place is not None
    await _tick(again, DAY, 0, 1)
    assert _decision(again)[:2] == ["weekdays", "vacant"]


# ---------------------------------------------------------------------------------------------------- boundaries


async def test_a_rule_below_the_winner_that_cannot_tell_does_not_hold_the_day(eng, fake_ha):
    _site(eng, WEEKDAYS, BOOKED)
    fake_ha.unanswered_calendars.add(NORTH)
    await _tick(eng, DAY, 0, 5)
    assert _decision(eng)[:3] == ["weekdays", "vacant", True]


async def test_a_disabled_sensor_rule_above_does_not_settle_the_decision(eng, fake_ha):
    _site(eng, GUESTS.model_copy(update={"enabled": False}), BOOKED, WEEKDAYS)
    _booking(fake_ha, DAY, "Group visit")
    await _tick(eng, DAY, 0, 5)
    assert _decision(eng)[:3] == ["booked", "standard_day", True]


# ---------------------------------------------------------------------------------------------------- final review: the Planner's Reset


async def test_a_reset_before_decide_by_takes_back_what_the_rule_set_so_a_cancelled_booking_leaves_nothing(eng, fake_ha):
    """Final review, Important 2: "Booked" (occupied, the note "Group in") took the day at 00:05; the Planner's Reset at
    09:00; the booking cancelled at 09:30. The day becomes "Every day" (Vacant) with occupancy automatic and the note gone, as
    without the Reset: the Reset takes back what the rule set, and the scan, taking the day again, sets it again."""
    _site(eng, BOOKED, EVERY_DAY)
    _booking(fake_ha, DAY, "Camp")
    await _tick(eng, DAY, 0, 5)
    assert _decision(eng) == ["booked", "standard_day", True, {"occupied": True, "note": "Group in"}]
    _freeze(eng, _at(DAY, 9, 0))
    eng.reset_day(DAY)
    await _tick(eng, DAY, 9, 0)
    assert _decision(eng) == ["booked", "standard_day", True, {"occupied": True, "note": "Group in"}]
    assert _extras(eng) == [True, "default", "Group in"]
    _cancel(fake_ha, "Camp")
    _stale(eng)
    await _tick(eng, DAY, 9, 30)
    assert _decision(eng) == ["every_day", "vacant", True, {}]
    assert _extras(eng) == [None, "default", ""]


async def test_a_reset_after_decide_by_keeps_what_the_rule_set(eng, fake_ha):
    """Important 2's bound: after "decide by" no rule takes the day again, so a Reset keeps occupancy and the note, as
    before; a booking cancelled later changes nothing; and the next day's decision takes back nothing of it."""
    _site(eng, BOOKED, EVERY_DAY)
    _booking(fake_ha, DAY, "Camp")
    await _tick(eng, DAY, 0, 5)
    await _tick(eng, DAY, 13, 0)
    plan = eng.reset_day(DAY)
    assert plan is not None and plan.decision is None and [plan.occupied, plan.auto, plan.notes] == [True, "default", "Group in"]
    await _tick(eng, DAY, 13, 1)
    _cancel(fake_ha, "Camp")
    _stale(eng)
    await _tick(eng, DAY, 13, 30)
    assert _decision(eng) is None and _extras(eng) == [True, "default", "Group in"]
    assert _said(eng) == ["'Booked' takes 2026-09-22: Standard day (calendar: Camp)"]
    nxt = DAY + timedelta(days=1)
    eng.store.put(KIND_PLAN, nxt.isoformat(), {"date": nxt.isoformat(), "occupied": True, "notes": "Group in"})
    await _tick(eng, nxt, 0, 5)
    assert _decision(eng, nxt) == ["every_day", "vacant", True, {}] and _extras(eng, nxt) == [True, "default", "Group in"]


async def test_a_reset_keeps_a_field_a_person_changed_since_the_decision(eng, fake_ha):
    """Important 2: the day set vacant by a person after "Booked" took it; a Reset before "decide by" takes back only what
    the day still holds of the rule (the note); their occupancy stays through the new decision and the cancellation."""
    _site(eng, BOOKED, EVERY_DAY)
    _booking(fake_ha, DAY, "Camp")
    await _tick(eng, DAY, 0, 5)
    eng.set_occupied(DAY, False)
    _freeze(eng, _at(DAY, 9, 0))
    plan = eng.reset_day(DAY)
    assert plan is not None and [plan.occupied, plan.notes] == [False, "Group in"]  # as before, until the scan takes the day
    await _tick(eng, DAY, 9, 0)
    assert _decision(eng) == ["booked", "standard_day", True, {"note": "Group in"}]
    assert _extras(eng) == [False, "default", "Group in"]
    _cancel(fake_ha, "Camp")
    _stale(eng)
    await _tick(eng, DAY, 9, 30)
    assert _decision(eng) == ["every_day", "vacant", True, {}]
    assert _extras(eng) == [False, "default", ""]


async def test_a_reset_on_a_day_with_no_decision_keeps_occupancy_and_notes(eng, fake_ha):
    """Important 2's bound: no decision, nothing a rule set: a person's occupancy and a note that reads like a rule's stay."""
    _site(eng, BOOKED)
    eng.store.put(KIND_PLAN, DAY.isoformat(), {"date": DAY.isoformat(), "occupied": True, "notes": "Group in"})
    await _tick(eng, DAY, 0, 5)
    assert _decision(eng) is None
    _freeze(eng, _at(DAY, 9, 0))
    plan = eng.reset_day(DAY)
    assert plan is not None and [plan.occupied, plan.auto, plan.notes] == [True, "default", "Group in"]
    await _tick(eng, DAY, 9, 1)
    assert _decision(eng) is None and _extras(eng) == [True, "default", "Group in"]



async def test_a_reset_of_a_day_with_a_template_chosen_is_taken_back_when_a_rule_takes_the_day_again(eng, fake_ha):
    """Important 2: a template chosen by hand on a day "Booked" took; a Reset keeps the choice, so no rule takes the day and
    occupancy and the note stay; back to automatic, "Booked" takes the day again and records what it sets, so a cancelled
    booking leaves nothing of it."""
    _site(eng, BOOKED, EVERY_DAY)
    _booking(fake_ha, DAY, "Camp")
    await _tick(eng, DAY, 0, 5)
    _freeze(eng, _at(DAY, 9, 0))
    ok, _ = await eng.swap_template({"template_id": "vacant", "when": "next_chapter"}, source="the app")
    assert ok and eng.plan(DAY).decision is not None
    plan = eng.reset_day(DAY)
    assert plan is not None and plan.decision is None and [plan.occupied, plan.auto, plan.notes] == [True, "default", "Group in"]
    await _tick(eng, DAY, 9, 1)
    assert _decision(eng) is None and _extras(eng) == [True, "default", "Group in"]
    _freeze(eng, _at(DAY, 9, 30))
    ok, _ = await eng.swap_template({"template_id": "default", "when": "now"}, source="the app")
    assert ok and _decision(eng) == ["booked", "standard_day", True, {"occupied": True, "note": "Group in"}]
    _cancel(fake_ha, "Camp")
    _stale(eng)
    await _tick(eng, DAY, 10, 0)
    assert _decision(eng) == ["every_day", "vacant", True, {}] and _extras(eng) == [None, "default", ""]


async def test_a_reset_of_a_past_day_leaves_today_s_reset_to_be_taken_back(eng, fake_ha):
    """Important 2: today Reset, then yesterday Reset too before the next tick: only today's dropped decision is taken back
    when the scan takes today again, so a cancelled booking still leaves nothing of it."""
    _site(eng, BOOKED, EVERY_DAY)
    yday = DAY - timedelta(days=1)
    _booking(fake_ha, yday, "Camp", days=2)
    await _tick(eng, yday, 0, 5)
    await _tick(eng, DAY, 0, 5)
    assert _decision(eng, yday)[:2] == _decision(eng)[:2] == ["booked", "standard_day"]
    _freeze(eng, _at(DAY, 9, 0))
    eng.reset_day(DAY)
    eng.reset_day(yday)
    await _tick(eng, DAY, 9, 0)
    assert _decision(eng) == ["booked", "standard_day", True, {"occupied": True, "note": "Group in"}]
    _cancel(fake_ha, "Camp")
    _stale(eng)
    await _tick(eng, DAY, 9, 30)
    assert _decision(eng) == ["every_day", "vacant", True, {}] and _extras(eng) == [None, "default", ""]
