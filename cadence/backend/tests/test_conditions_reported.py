"""What is reported of named conditions (rules 7, 11, 16 and 17 of 0.26.0).

The Planner's days (`GET /api/days`) say, for each of the site's named conditions in the site's order, whether it holds,
does not hold or cannot be told on that day, why, and whether it is switched by hand for that date. It is judged with
what is known now: the calendars as the storyline last read them for that day (no call is added), the switches for the
date, and the sensors only for today; judged ahead, a condition that reads a sensor cannot be told. A day whose decision
was made from calendars and dates alone, and may still change, says until when (`open_until`, the storyline's "decide
by"). The rule preview marks a rule that reads a sensor through a named condition as one with a sensor of its own is.
The days entity names, per day, the conditions that hold, only when there are any. A site with no named condition posts
exactly what it posted before."""

from __future__ import annotations

from datetime import timedelta

import pytest

from cadence.engine.day.conditions import ON_THE_DAY
from cadence.engine.engine import KIND_PLAN
from cadence.models import DayPlan, NamedCondition, TemplateDecision, TemplateRule
from cadence.seed import load_seed

from .conftest import make_engine
from .test_condition_by_hand import _site_client, _two
from .test_rejudge import (
    DAY,
    GUESTS,
    NORTH,
    SOUTH,
    WEEKDAYS,
    _booking,
    _cal,
    _client,
    _named,
    _posts,
    _sensor,
    _site,
    _tick,
)

GROUP_IN = NamedCondition(id="group_in", name="Group in", conditions=[_cal("group")])
SOUTH_LET = NamedCondition(id="south_let", name="South let", conditions=[_cal(calendars=(SOUTH,))])
GUESTS_IN = NamedCondition(id="guests_in", name="Guests in", conditions=[_sensor()])
QUIET_WEEK = NamedCondition(id="quiet_week", name="Quiet week", by_hand=True)
WEDDING = NamedCondition(id="wedding", name="Wedding", conditions=[_cal("wedding")])
FIVE = (GROUP_IN, SOUTH_LET, GUESTS_IN, QUIET_WEEK, WEDDING)
# A rule still naming a condition that is no longer in the list (saved past the guard): nothing is said of it on a day.
OLD = TemplateRule(id="old", name="Old", template_id="standard_day", enabled=False, conditions=[_named("gone")])

ISO = DAY.isoformat()
TOMORROW = DAY + timedelta(days=1)
WEEK = DAY + timedelta(days=7)


@pytest.fixture
def eng(store, fake_ha, tmp_path):
    load_seed(store, "starter")
    fake_ha.config["time_zone"] = "Etc/GMT+7"
    return make_engine(store, fake_ha, tmp_path)


def _entry(cid: str, name: str, answer: str, why: str, by_hand: bool | None = None) -> dict:
    return {"id": cid, "name": name, "answer": answer, "why": why, "by_hand": by_hand}


def _days(c, first, last, **params) -> dict[str, dict]:
    r = c.get("/api/days", params={"start": first.isoformat(), "end": last.isoformat(), **params})
    assert r.status_code == 200, r.text
    return {d["date"]: d for d in r.json()}


def _switch(c, cid: str, day, value, **params) -> None:
    r = c.put(f"/api/conditions/{cid}/by-hand", params=params, json={"date": day.isoformat(), "value": value})
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------------------------------------------- conditions on a day


async def test_each_day_says_which_conditions_hold_which_do_not_and_which_cannot_be_told(eng, fake_ha):
    """Today, tomorrow and a day a week ahead: a calendar read, a calendar not read, a sensor (told today, not ahead), a
    condition only switched by hand (switched on), one switched off over a calendar that holds; a condition a rule still
    names but the list no longer has is not reported."""
    _site(eng, OLD, named=FIVE)
    eng.ha.set("input_boolean.guests", "on", 600)
    fake_ha.unanswered_calendars.add(SOUTH)
    _booking(fake_ha, DAY, "Group visit")
    _booking(fake_ha, DAY, "Wedding party")
    _booking(fake_ha, WEEK, "Group camp")
    await _tick(eng, DAY, 9, 0)
    c = _client(eng)
    _switch(c, "quiet_week", DAY, True)
    _switch(c, "wedding", DAY, False)
    _switch(c, "quiet_week", WEEK, True)
    _switch(c, "guests_in", WEEK, True)
    days = _days(c, DAY, WEEK)
    unread = 'the calendar "calendar.south_rooms" could not be read'
    assert days[ISO]["conditions"] == [
        _entry("group_in", "Group in", "holds", "calendar: Group visit"),
        _entry("south_let", "South let", "cannot tell", unread),
        _entry("guests_in", "Guests in", "holds", "input_boolean.guests is on"),
        _entry("quiet_week", "Quiet week", "holds", "switched on by hand", True),
        _entry("wedding", "Wedding", "does not hold", "switched off by hand", False),
    ]
    assert days[TOMORROW.isoformat()]["conditions"] == [
        _entry("group_in", "Group in", "does not hold", "no matching event"),
        _entry("south_let", "South let", "cannot tell", unread),
        _entry("guests_in", "Guests in", "cannot tell", ON_THE_DAY),
        _entry("quiet_week", "Quiet week", "does not hold", "not switched on"),
        _entry("wedding", "Wedding", "does not hold", "no matching event"),
    ]
    assert days[WEEK.isoformat()]["conditions"] == [
        _entry("group_in", "Group in", "holds", "calendar: Group camp"),
        _entry("south_let", "South let", "cannot tell", unread),
        _entry("guests_in", "Guests in", "holds", "switched on by hand", True),
        _entry("quiet_week", "Quiet week", "holds", "switched on by hand", True),
        _entry("wedding", "Wedding", "does not hold", "no matching event"),
    ]
    assert ON_THE_DAY == "it reads a sensor, so it can only be told on the day"
    # Today's sensor is read as it is now; the calendar that answers again is read on the next call.
    eng.ha.set("input_boolean.guests", "off", 0)
    fake_ha.unanswered_calendars.discard(SOUTH)
    eng.calendars.calendar_cache.clear()
    today = _days(c, DAY, DAY)[ISO]["conditions"]
    assert today[1] == _entry("south_let", "South let", "does not hold", "no matching event")
    assert today[2] == _entry("guests_in", "Guests in", "does not hold", "input_boolean.guests is off")


async def test_a_condition_with_a_calendar_not_read_and_a_sensor_says_the_calendar_ahead(eng, fake_ha):
    """Judged ahead, a condition that reads a sensor cannot be told; when a calendar it reads could not be read either, the
    calendar is named, since that is what can be put right. Once read with no match it does not hold (a calendar or date
    that fails wins over a sensor not read); with a match it cannot be told until the day."""
    both = NamedCondition(id="both", name="Booked and guests", conditions=[_sensor(), _cal(calendars=(SOUTH,))])
    _site(eng, named=(both,))
    fake_ha.unanswered_calendars.add(SOUTH)
    await _tick(eng, DAY, 9, 0)
    c = _client(eng)
    got = _days(c, TOMORROW, TOMORROW)[TOMORROW.isoformat()]["conditions"]
    assert got == [_entry("both", "Booked and guests", "cannot tell", 'the calendar "calendar.south_rooms" could not be read')]
    fake_ha.unanswered_calendars.discard(SOUTH)
    got = _days(c, TOMORROW, TOMORROW)[TOMORROW.isoformat()]["conditions"]
    assert got == [_entry("both", "Booked and guests", "does not hold", "no matching event")]
    _booking(fake_ha, TOMORROW, "Let", calendar=SOUTH)
    eng.calendars.calendar_cache.clear()
    got = _days(c, TOMORROW, TOMORROW)[TOMORROW.isoformat()]["conditions"]
    assert got == [_entry("both", "Booked and guests", "cannot tell", ON_THE_DAY)]


async def test_conditions_are_judged_from_the_calendars_as_read_with_no_call_added(eng, fake_ha):
    """The Planner's own read is the only call: judging the conditions adds none, now or on the ticks after (no wish to
    ask again is left behind), however many conditions read a calendar that was not read."""
    _site(eng, named=FIVE)
    fake_ha.unanswered_calendars.add(SOUTH)
    await _tick(eng, DAY, 9, 0)
    c = _client(eng)
    reads = lambda: sum(1 for x in fake_ha.calls if x[:2] == ("calendar", "get_events"))  # noqa: E731
    n = reads()
    _days(c, DAY, WEEK)
    assert reads() == n + 1
    assert eng.calendars.asked is False
    eng.calendars.calendar_cache.clear()
    await _tick(eng, DAY, 9, 0)  # the stale stretch is read again as before (it was cleared): one call
    m = reads()
    for mm in (2, 4, 6):
        await _tick(eng, DAY, 9, mm)
    assert reads() == m  # nothing judged by the ticks reads the south calendar: never asked for again early


async def test_a_site_with_no_named_condition_reports_none_and_reads_as_before(eng, fake_ha):
    _site(eng, WEEKDAYS)
    await _tick(eng, DAY, 9, 0)
    c = _client(eng)
    reads = lambda: sum(1 for x in fake_ha.calls if x[:2] == ("calendar", "get_events"))  # noqa: E731
    n = reads()
    days = _days(c, DAY - timedelta(days=1), WEEK)
    assert reads() == n + 1
    assert all(d["conditions"] == [] for d in days.values()) and len(days) == 9


async def test_each_storyline_judges_with_its_own_read_and_the_site_s_switches(store, fake_ha, tmp_path):
    """Two storylines: each one's days judge the site's conditions with what that storyline read; a switch made through
    either is the site's and is in both."""
    site = _two(store, fake_ha, tmp_path)
    main, ext = site.main, site.engine("exterior")
    for e in (main, ext):
        s = e.settings()
        s.named_conditions = [GROUP_IN, SOUTH_LET, QUIET_WEEK]
        e.save_settings(s)
    _booking(fake_ha, DAY, "Hall let", calendar=SOUTH)
    c = _site_client(site)
    fake_ha.unanswered_calendars.add(SOUTH)  # main has never read it: nothing is kept of what it said
    await _tick(main, DAY, 9, 0)
    on_main = _days(c, DAY, DAY)[ISO]["conditions"]
    fake_ha.unanswered_calendars.discard(SOUTH)
    await _tick(ext, DAY, 9, 0)
    on_ext = _days(c, DAY, DAY, storyline="exterior")[ISO]["conditions"]
    assert on_main[1] == _entry("south_let", "South let", "cannot tell", 'the calendar "calendar.south_rooms" could not be read')
    assert on_ext[1] == _entry("south_let", "South let", "holds", "calendar: Hall let")
    assert main.calendars.calendar_cache[ISO][1][SOUTH] is None and ext.calendars.calendar_cache[ISO][1][SOUTH] is not None
    _switch(c, "quiet_week", DAY, True, storyline="exterior")
    for sl in ({}, {"storyline": "exterior"}):
        assert _days(c, DAY, DAY, **sl)[ISO]["conditions"][2] == _entry("quiet_week", "Quiet week", "holds", "switched on by hand", True)


# ---------------------------------------------------------------------------------------------------- open until


async def test_open_until_while_a_decision_on_calendars_and_dates_may_still_change(eng, fake_ha):
    """Decided "Weekdays" at 00:05 (dates alone): today is open until 12:00, and so are the coming weekdays the Planner
    predicts; a Saturday no rule takes, and yesterday, are not. After 12:00 today is settled."""
    booked = TemplateRule(id="booked", name="Booked", template_id="standard_day", conditions=[_named("group_in")])
    _site(eng, booked, WEEKDAYS, named=(GROUP_IN,), decide_by="12:00")
    await _tick(eng, DAY, 0, 5)
    assert eng.plan(DAY).decision.ahead
    c = _client(eng)
    await _tick(eng, DAY, 9, 0)
    days = _days(c, DAY - timedelta(days=1), DAY + timedelta(days=4))
    assert {d: v["open_until"] for d, v in days.items()} == {
        "2026-09-21": None,  # yesterday
        "2026-09-22": "12:00",
        "2026-09-23": "12:00",
        "2026-09-24": "12:00",
        "2026-09-25": "12:00",
        "2026-09-26": None,  # a Saturday: no rule takes it
    }
    await _tick(eng, DAY, 12, 0)
    days = _days(c, DAY, TOMORROW)
    assert days[ISO]["open_until"] is None and days[TOMORROW.isoformat()]["open_until"] == "12:00"


async def test_no_open_until_for_a_decision_that_read_a_sensor(eng, fake_ha):
    """A sensor rule above the winner: today's decision is settled, and so would the coming days' be."""
    _site(eng, GUESTS, WEEKDAYS, decide_by="18:00")
    await _tick(eng, DAY, 0, 5)
    assert eng.plan(DAY).decision.rule_id == "weekdays" and not eng.plan(DAY).decision.ahead
    days = _days(_client(eng), DAY, TOMORROW)
    assert days[ISO]["open_until"] is None
    assert days[TOMORROW.isoformat()]["template_kind"] == "rule" and days[TOMORROW.isoformat()]["open_until"] is None


async def test_no_open_until_for_a_decision_stored_before_this_release(eng, fake_ha):
    """Today's open time is read from the decision as stored: one stored by 0.25.0 (no `ahead`) is settled, though the
    rule that made it reads dates alone and the coming days it would take are open."""
    _site(eng, WEEKDAYS)
    at = f"{ISO}T00:05:00-07:00"
    old = {"template_id": "vacant", "rule_id": "weekdays", "rule_name": "Weekdays", "why": "Tuesday", "at": at, "matched": ["weekdays"]}
    eng.store.put(KIND_PLAN, ISO, {"date": ISO, "decision": old})
    await _tick(eng, DAY, 9, 0)
    assert eng.plan(DAY).decision.ahead is False
    days = _days(_client(eng), DAY, TOMORROW)
    assert days[ISO]["template_kind"] == "rule" and days[ISO]["open_until"] is None
    assert days[TOMORROW.isoformat()]["open_until"] == "12:00"


async def test_no_open_until_for_a_day_planned_by_hand(eng, fake_ha):
    _site(eng, WEEKDAYS)
    await _tick(eng, DAY, 0, 5)
    for d in (DAY, TOMORROW):
        p = eng.plan(d) or DayPlan(date=d.isoformat())
        p.template_id = "standard_day"
        eng.store.put(KIND_PLAN, d.isoformat(), p.model_dump())
    await _tick(eng, DAY, 9, 0)
    days = _days(_client(eng), DAY, DAY + timedelta(days=2))
    assert [(v["template_kind"], v["open_until"]) for v in days.values()] == [("custom", None), ("custom", None), ("rule", "12:00")]


async def test_no_open_until_and_no_conditions_on_a_site_with_no_rule(eng, fake_ha):
    _site(eng)
    await _tick(eng, DAY, 9, 0)
    days = _days(_client(eng), DAY - timedelta(days=2), WEEK)
    assert all(v["open_until"] is None and v["conditions"] == [] for v in days.values())
    # A decision on calendars and dates stored before its rule was removed (the next tick takes it away): not open either.
    plan = DayPlan(date=ISO, decision=TemplateDecision(template_id="vacant", rule_id="gone", rule_name="Gone", at=ISO, ahead=True))
    eng.store.put(KIND_PLAN, ISO, plan.model_dump())
    today = _days(_client(eng), DAY, DAY)[ISO]
    assert today["template_kind"] == "rule" and today["open_until"] is None


# ---------------------------------------------------------------------------------------------------- the rule preview


async def test_the_preview_marks_a_sensor_read_through_a_named_condition_as_day_of(eng, fake_ha):
    """A rule whose only sensor is inside a named condition is previewed as a sensor rule is: `live`, and each day
    `day_of`; a date the condition is switched on for is judged. A named condition of calendars and dates is not live."""
    _site(eng, named=(GUESTS_IN, GROUP_IN))
    await _tick(eng, DAY, 9, 0)
    c = _client(eng)
    _switch(c, "guests_in", TOMORROW, True)
    end = (DAY + timedelta(days=2)).isoformat()

    def preview(*conditions) -> dict:
        rule = TemplateRule(id="r", name="R", template_id="vacant", conditions=list(conditions))
        r = c.post("/api/rules/preview", json={"rule": rule.model_dump(), "start": ISO, "end": end})
        assert r.status_code == 200, r.text
        return r.json()

    plain = preview(_sensor())
    assert plain == {
        "live": True,
        "matches": [{"date": d, "why": "input_boolean.guests is on", "day_of": True} for d in (ISO, TOMORROW.isoformat(), end)],
    }
    assert preview(_named("guests_in")) == {
        "live": True,
        "matches": [
            {"date": ISO, "why": "input_boolean.guests is on", "day_of": True},
            {"date": TOMORROW.isoformat(), "why": "switched on by hand", "day_of": False},
            {"date": end, "why": "input_boolean.guests is on", "day_of": True},
        ],
    }
    _booking(fake_ha, TOMORROW, "Group visit")
    assert preview(_named("group_in")) == {
        "live": False,
        "matches": [{"date": TOMORROW.isoformat(), "why": "calendar: Group visit", "day_of": False}],
    }


# ---------------------------------------------------------------------------------------------------- the days entity


async def test_the_days_entity_names_the_conditions_that_hold_only_when_there_are_any(eng, fake_ha):
    """Tomorrow onwards: a day where conditions hold carries their names in the site's order; switched on counts, a
    sensor ahead (cannot tell) does not; a day where none holds carries no `holds` key."""
    _site(eng, named=FIVE)
    _booking(fake_ha, TOMORROW, "Group visit", calendar=NORTH)
    _booking(fake_ha, DAY + timedelta(days=3), "Wedding party")
    _booking(fake_ha, DAY + timedelta(days=3), "Group visit")
    _booking(fake_ha, DAY + timedelta(days=4), "Group visit")
    fake_ha.unanswered_calendars.add(SOUTH)
    await _tick(eng, DAY, 9, 0)
    c = _client(eng)
    _switch(c, "quiet_week", DAY + timedelta(days=3), True)
    _switch(c, "guests_in", DAY + timedelta(days=2), True)
    _switch(c, "group_in", DAY + timedelta(days=4), False)
    await _tick(eng, DAY, 9, 1)  # a switch works the coming days out again on the next tick
    posted = _posts(fake_ha, "sensor.cadence_days")[-1]["days"]
    base = {"template": "Vacant", "template_id": "vacant", "kind": "default", "pending": False, "away": False}
    assert posted[:5] == [
        {"date": "2026-09-23", **base, "holds": ["Group in"]},
        {"date": "2026-09-24", **base, "holds": ["Guests in"]},
        {"date": "2026-09-25", **base, "holds": ["Group in", "Quiet week", "Wedding"]},
        {"date": "2026-09-26", **base},  # Group in switched off; nothing else holds
        {"date": "2026-09-27", **base},
    ]
    assert len(posted) == 28 and sum("holds" in d for d in posted) == 3
    eng.place.where = None  # before Home Assistant has said where the building is, nothing is judged
    assert not any("holds" in d for d in eng.days_ahead.coming(DAY, eng.settings()))


async def test_the_days_entity_of_a_site_with_no_named_condition_has_no_holds(eng, fake_ha):
    _site(eng, WEEKDAYS)
    _booking(fake_ha, TOMORROW, "Group visit")
    await _tick(eng, DAY, 9, 0)
    posted = _posts(fake_ha, "sensor.cadence_days")[-1]["days"]
    assert len(posted) == 28 and all(list(d) == ["date", "template", "template_id", "kind", "pending", "away"] for d in posted)
