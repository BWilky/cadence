"""Calendar picks in the engine: an event titled `Cadence: <word>` switches a named condition for the dates it covers.

A pick is read with the calendars and merged with the app's switches in one place (`DayConditions.switches`), which every judging
call takes: the rules, their preview, a look's conditions, a music choice's, and what the Planner reports. The app's switch
wins over a pick; of two picks "on" wins. A pick reaches today as any other event does: while the day is open, never after
"decide by", and never as a person's switch does. While a calendar cannot be read, what it last said counts for picks as it does
for events, for 48 hours, and a day that rests on it says "as last known" (`test_calendar_last_known.py`); one never read, or not
for longer, leaves the condition untold, never "no pick". Words on no condition: nothing changes. What a title says as a pick,
and which of two wins, is in `test_rules_named.py`."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from cadence.engine.day.calendars import LAST_KNOWN
from cadence.engine.day.conditions import ON_THE_DAY
from cadence.engine.day.rules import Switch, event_days, picked, with_named
from cadence.models import DayPlan, NamedCondition, RuleCondition, TemplateRule
from cadence.seed import load_seed
from cadence.services import conditions, planner, rule_checks

from . import test_condition_by_hand as two
from . import test_named_looks as nl
from .conftest import make_engine
from .test_chapter_music import _group_music, _started
from .test_engine import _freeze
from .test_rejudge import (
    DAY,
    EVERY_DAY,
    GUESTS,
    NORTH,
    SOUTH,
    TZ,
    WEEKDAYS,
    _at,
    _booking,
    _cal,
    _cancel,
    _client,
    _decision,
    _named,
    _posts,
    _said,
    _sensor,
    _sent,
    _site,
    _stale,
    _tick,
    _weekdays,
)

ISO = DAY.isoformat()
GROUP_IN = NamedCondition(id="group_in", name="Group in", by_hand=True, on_words=["Occupied"], off_words=["Vacant"])
BOOKED_IN = GROUP_IN.model_copy(update={"by_hand": False, "conditions": [_cal()]})  # the same words, and any event on NORTH
QUIET_WEEK = NamedCondition(id="quiet_week", name="Quiet week", by_hand=True)
GROUP = TemplateRule(id="group", name="Group", template_id="standard_day", conditions=[_named("group_in")])
SCHOOL_DAY = NamedCondition(id="school_day", name="School day", conditions=[_weekdays()], on_words=["School"], off_words=["No school"])
QUIET = TemplateRule(id="quiet", name="Quiet", template_id="vacant", conditions=[_named("quiet_week")])
SOUTH_UNREAD = f'the calendar "{SOUTH}" could not be read'
TAKEN = "'Group' takes 2026-09-22: Standard day (switched on by the calendar: Cadence: Occupied)"


@pytest.fixture
def eng(store, fake_ha, tmp_path):
    load_seed(store, "starter")
    fake_ha.config["time_zone"] = "Etc/GMT+7"
    return make_engine(store, fake_ha, tmp_path)


def _pick(fake_ha, day: date, word: str, calendar: str = SOUTH, days: int = 1) -> None:
    _booking(fake_ha, day, f"Cadence: {word}", calendar, days)


def _conditions(eng, day: date = DAY) -> list[dict]:
    """The Planner's word on each named condition for the day (`GET /api/days`)."""
    r = _client(eng).get("/api/days", params={"start": day.isoformat(), "end": day.isoformat()})
    assert r.status_code == 200
    return r.json()[0]["conditions"]


def _reads(fake_ha) -> int:
    return sum(1 for c in fake_ha.calls if c[:2] == ("calendar", "get_events"))


def _calendar_lines(eng) -> list[str]:
    return [e["entry"]["message"] for e in eng.events if e.get("type") == "log" and e["entry"]["kind"] == "calendar"]


# ---------------------------------------------------------------------------------------------------- the dates of a pick


async def test_a_pick_counts_on_every_date_of_its_event(eng, fake_ha):
    _site(eng, GROUP, named=(GROUP_IN,))
    _pick(fake_ha, DAY + timedelta(days=1), "Occupied", days=3)
    await _tick(eng, DAY, 9, 0)
    s = eng.settings()
    assert [eng.decision.decide(DAY + timedelta(days=n), s, None).kind for n in (1, 2, 3, 4)] == ["rule", "rule", "rule", "default"]
    assert eng.decision.decide(DAY + timedelta(days=1), s, None).reason == "Group · switched on by the calendar: Cadence: Occupied"
    days = _posts(fake_ha, "sensor.cadence_days")[-1]["days"]
    assert [d.get("holds") for d in days[:4]] == [["Group in"], ["Group in"], ["Group in"], None]


async def test_a_pick_taken_off_the_calendar_a_week_ahead_leaves_nothing(eng, fake_ha, store):
    _site(eng, GROUP, named=(GROUP_IN,))
    ahead = DAY + timedelta(days=7)
    _pick(fake_ha, ahead, "Occupied")
    await _tick(eng, DAY, 9, 0)
    assert eng.decision.decide(ahead, eng.settings(), None).kind == "rule"
    _cancel(fake_ha, "Cadence: Occupied")
    _stale(eng)
    await _tick(eng, DAY, 9, 20)
    after = eng.decision.decide(ahead, eng.settings(), None)
    assert (after.kind, after.template_id, after.pending) == ("default", "vacant", [])
    assert eng.plan(ahead) is None and store.get("by_hand", "main") is None and _said(eng) == []


# ---------------------------------------------------------------------------------------------------- today, while it is open and after


async def test_a_pick_read_while_the_day_is_open_takes_it_as_an_event_does(eng, fake_ha):
    _site(eng, GROUP, named=(GROUP_IN,))
    await _tick(eng, DAY, 0, 5)
    assert _decision(eng) is None
    _pick(fake_ha, DAY, "Occupied")
    _stale(eng)
    await _tick(eng, DAY, 9, 0)
    assert _decision(eng) == ["group", "standard_day", True, {}]
    assert _said(eng) == [TAKEN]


async def test_a_pick_read_while_the_day_is_open_puts_a_booked_day_on_vacant(eng, fake_ha):
    _site(eng, GROUP, named=(BOOKED_IN,))
    _booking(fake_ha, DAY, "Group visit")
    await _tick(eng, DAY, 0, 5)
    assert _decision(eng) == ["group", "standard_day", True, {}]
    _pick(fake_ha, DAY, "Vacant")
    _stale(eng)
    await _tick(eng, DAY, 9, 0)
    assert eng.plan(DAY) is None
    assert _said(eng)[1:] == [
        "2026-09-22: now 'Vacant' (the default), was 'Standard day' (Group): switched off by the calendar: Cadence: Vacant, at once"
    ]


async def _vacant_after_decide_by(eng, fake_ha) -> int:
    """A booked day "Group" took at 00:05; the pick "Vacant" read at 13:00, after "decide by" (12:00). Returns the number of
    calls made before it was read."""
    _booking(fake_ha, DAY, "Group visit")
    await _tick(eng, DAY, 0, 5)
    await _tick(eng, DAY, 12, 59)
    _pick(fake_ha, DAY, "Vacant")
    _stale(eng)
    n = len(fake_ha.calls)
    await _tick(eng, DAY, 13, 0)
    assert len(fake_ha.calls) > n  # the calendars were read
    return n


async def test_a_pick_read_after_decide_by_is_not_taken_for_a_switch(eng, fake_ha, store, tmp_path):
    """The pick is in the judging (the condition is reported off) but starts none: only a switch in the app does that after
    "decide by". What is kept as the switches seen holds no pick, over a restart too."""
    _site(eng, GROUP, named=(BOOKED_IN,))
    n = await _vacant_after_decide_by(eng, fake_ha)
    await _tick(eng, DAY, 13, 1)
    assert _decision(eng)[:2] == ["group", "standard_day"] and len(_said(eng)) == 1 and _sent(fake_ha, n) == []
    assert eng.rules_today.hand_seen == (ISO, {}) and "hand_seen" not in store.get("runtime", "state")
    again = make_engine(store, fake_ha, tmp_path)
    await _tick(again, DAY, 13, 20)
    assert _decision(again)[:2] == ["group", "standard_day"] and _said(again) == []
    assert again.last_status.template_id == "standard_day"  # (its next chapter, begun meanwhile, comes on as on any day)
    assert again.rules_today.hand_seen == (ISO, {}) and "hand_seen" not in store.get("runtime", "state")
    assert _conditions(again)[0]["why"] == "switched off by the calendar: Cadence: Vacant"


async def test_an_app_switch_with_no_effect_lets_no_pick_in_after_decide_by(eng, fake_ha):
    """At 13:05 "Quiet week", used by a rule below "Group" and not on, is switched off in the app: the day is judged by that
    switch's own effect, with the same picks both times. No winner changes, so the pick stays out."""
    _site(eng, GROUP, QUIET, named=(BOOKED_IN, QUIET_WEEK))
    n = await _vacant_after_decide_by(eng, fake_ha)
    assert conditions.switch_condition(eng, "quiet_week", DAY, False)[0]
    for mm in (5, 6):
        await _tick(eng, DAY, 13, mm)
    assert _decision(eng)[:2] == ["group", "standard_day"] and len(_said(eng)) == 1 and _sent(fake_ha, n) == []
    assert eng.rules_today.hand_seen == (ISO, {"quiet_week": False})  # judged with it: the switch alone is kept as seen


async def test_an_app_switch_to_what_a_late_pick_already_says_changes_nothing(eng, fake_ha):
    """The same day at 13:05, "Group in" itself switched off in the app: the pick says off already, so the switch changes no
    winner and the day stays (as after a booking cancelled too late); switched on, it gives the day what it has."""
    _site(eng, GROUP, named=(BOOKED_IN,))
    await _vacant_after_decide_by(eng, fake_ha)
    for mm, value in ((5, False), (6, True)):
        assert conditions.switch_condition(eng, "group_in", DAY, value)[0]
        await _tick(eng, DAY, 13, mm)
        assert _decision(eng)[:2] == ["group", "standard_day"] and len(_said(eng)) == 1
        assert eng.rules_today.hand_seen == (ISO, {"group_in": value})


async def test_a_pick_is_judged_once_over_a_restart(eng, fake_ha, store, tmp_path):
    _site(eng, GROUP, named=(GROUP_IN,))
    _pick(fake_ha, DAY, "Occupied")
    await _tick(eng, DAY, 0, 5)
    assert _said(eng) == [TAKEN]
    before = eng.plan(DAY).model_dump()
    again = make_engine(store, fake_ha, tmp_path)
    for mm in (10, 11):
        await _tick(again, DAY, 9, mm)
    assert _said(again) == [] and again.plan(DAY).model_dump() == before


async def test_a_day_planned_by_hand_is_not_touched_by_a_pick(eng, fake_ha):
    _site(eng, GROUP, WEEKDAYS, named=(GROUP_IN,))
    await _tick(eng, DAY, 0, 5)
    ok, _ = await eng.template_change.ask({"template_id": "vacant", "when": "next_chapter"}, source="the app")
    assert ok
    before = eng.plan(DAY).model_dump()
    _pick(fake_ha, DAY, "Occupied")
    _stale(eng)
    await _tick(eng, DAY, 9, 0)
    assert eng.plan(DAY).model_dump() == before and len(_said(eng)) == 1 and eng.last_status.template_kind == "custom"


async def test_one_pick_reaches_every_storyline_each_by_its_own_rules(store, fake_ha, tmp_path):
    """Main decides by 10:00, the exterior by 12:00. A pick for the day read at 11:00 changes only the exterior's; one that
    was there for the next day gives both their own rule's template."""
    site = two._two(store, fake_ha, tmp_path)
    main, ext = site.main, site.engine("exterior")
    s = main.settings()
    s.named_conditions = [GROUP_IN]
    main.save_settings(s)
    for e in (main, ext):
        await _tick(e, DAY, 0, 5)
    assert _decision(main)[:2] == ["weekdays", "vacant"] and _decision(ext)[:2] == ["x_every", "x_day"]
    _pick(fake_ha, DAY, "Occupied", days=2)
    for e in (main, ext):
        _stale(e)
        await _tick(e, DAY, 11, 0)
    assert _decision(main)[:2] == ["weekdays", "vacant"] and len(two._rule_lines(store)) == 1
    assert _decision(ext) == ["x_group", "x_group", True, {}]
    assert two._rule_lines(store, "exterior")[1:] == [
        "2026-09-22: now 'Exterior group' (Outside group), was 'Exterior day' (Every day outside): "
        "switched on by the calendar: Cadence: Occupied, at once"
    ]
    nxt = DAY + timedelta(days=1)
    for e in (main, ext):
        await _tick(e, nxt, 0, 5)
    assert _decision(main, nxt)[:2] == ["group", "standard_day"] and _decision(ext, nxt)[:2] == ["x_group", "x_group"]


# ---------------------------------------------------------------------------------------------------- the app, and two picks


async def test_the_app_s_switch_wins_and_both_are_shown(eng, fake_ha):
    _site(eng, GROUP, named=(GROUP_IN,))
    _pick(fake_ha, DAY, "Vacant")
    await _tick(eng, DAY, 9, 0)
    assert _conditions(eng)[0]["picks"] == [{"on": False, "title": "Cadence: Vacant", "calendar": SOUTH, "used": True}]
    assert conditions.switch_condition(eng, "group_in", DAY, True)[0]
    c = _conditions(eng)[0]
    assert (c["answer"], c["why"], c["by_hand"]) == ("holds", "switched on by hand", True)
    assert c["picks"] == [{"on": False, "title": "Cadence: Vacant", "calendar": SOUTH, "used": False}]
    await _tick(eng, DAY, 9, 1)
    assert _decision(eng)[:2] == ["group", "standard_day"]


async def test_two_picks_that_disagree_on_wins_and_both_are_shown(eng, fake_ha):
    _site(eng, GROUP, named=(GROUP_IN,))
    _pick(fake_ha, DAY, "Vacant", SOUTH)
    _pick(fake_ha, DAY, "Occupied", NORTH)
    await _tick(eng, DAY, 9, 0)
    assert _decision(eng)[:2] == ["group", "standard_day"]
    c = _conditions(eng)[0]
    assert c["why"] == "switched on by the calendar: Cadence: Occupied" and c["by_hand"] is None
    assert [(p["title"], p["used"]) for p in c["picks"]] == [("Cadence: Occupied", True), ("Cadence: Vacant", False)]


async def test_of_the_same_pick_twice_one_is_used(eng, fake_ha):
    _site(eng, GROUP, named=(GROUP_IN,))
    for _ in range(2):
        _pick(fake_ha, DAY, "Occupied")
    await _tick(eng, DAY, 9, 0)
    assert [p["used"] for p in _conditions(eng)[0]["picks"]] == [True, False]


# ---------------------------------------------------------------------------------------------------- a calendar that cannot be read


async def test_a_pick_stays_while_its_calendar_cannot_be_read(eng, fake_ha):
    """The day it took keeps its decision, as made; the next one, which rests on what the calendar last said, says so."""
    _site(eng, GROUP, named=(GROUP_IN,))
    _pick(fake_ha, DAY, "Occupied", days=2)
    await _tick(eng, DAY, 0, 5)
    assert _decision(eng)[:2] == ["group", "standard_day"]
    fake_ha.unanswered_calendars.add(SOUTH)
    _stale(eng)
    await _tick(eng, DAY, 9, 0)
    assert eng.calendars.calendar_cache[ISO][1][SOUTH] is None  # read, without the south calendar
    assert _decision(eng)[:2] == ["group", "standard_day"] and len(_said(eng)) == 1
    assert _conditions(eng)[0]["why"] == "switched on by the calendar: Cadence: Occupied"
    nxt = eng.decision.decide(DAY + timedelta(days=1), eng.settings(), None)
    assert nxt.reason == f"Group · switched on by the calendar: Cadence: Occupied · {LAST_KNOWN}"
    assert not eng.plan(DAY).decision.last_known
    fake_ha.failing[("calendar", "get_events")] = "no answer"
    _stale(eng)
    await _tick(eng, DAY, 9, 20)
    assert _decision(eng)[:2] == ["group", "standard_day"] and len(_said(eng)) == 1
    # It answers again, with the pick gone: that is a read like any other.
    fake_ha.failing.clear()
    fake_ha.unanswered_calendars.clear()
    _cancel(fake_ha, "Cadence: Occupied")
    await _tick(eng, DAY, 9, 40)
    assert eng.plan(DAY) is None
    assert _said(eng)[1:] == ["2026-09-22: now 'Vacant' (the default), was 'Standard day' (Group): not switched on, at once"]


async def _hours_later(eng, fake_ha, hours: int, *, day: date = DAY + timedelta(days=2)) -> None:
    """Home Assistant away over the nights since the read at 02:30 on DAY, and back `hours` after it, on the day two days on."""
    fake_ha.connected.clear()
    _stale(eng)
    await _tick(eng, day, 0, 0)
    fake_ha.connected.set()
    await _tick(eng, day, hours - 48 + 2, 30)


@pytest.mark.parametrize("hours", [47, 49])
async def test_a_pick_counts_for_48_hours_while_its_calendar_cannot_be_read(eng, fake_ha, hours):
    _site(eng, GROUP, named=(GROUP_IN,))
    _pick(fake_ha, DAY, "Occupied", days=3)
    await _tick(eng, DAY, 2, 30)
    fake_ha.unanswered_calendars.add(SOUTH)
    after = DAY + timedelta(days=2)
    await _hours_later(eng, fake_ha, hours)
    c = _conditions(eng, after)[0]
    if hours == 47:
        assert _decision(eng, after)[:2] == ["group", "standard_day"] and eng.plan(after).decision.last_known
        assert _said(eng)[1:] == [f"'Group' takes 2026-09-24: Standard day (switched on by the calendar: Cadence: Occupied), {LAST_KNOWN}"]
        assert c["answer"] == "holds" and [p["used"] for p in c["picks"]] == [True]
    else:
        assert _decision(eng, after) is None and len(_said(eng)) == 1
        assert (c["answer"], c["why"]) == ("cannot tell", SOUTH_UNREAD) and "picks" not in c


async def test_on_still_wins_while_its_calendar_cannot_be_read(eng, fake_ha):
    """"Vacant" on NORTH, "Occupied" on SOUTH, which goes out: "off" is then all that is read, and the day must not turn vacant."""
    _site(eng, GROUP, WEEKDAYS, named=(GROUP_IN,))
    _pick(fake_ha, DAY, "Vacant", NORTH, days=3)
    _pick(fake_ha, DAY, "Occupied", SOUTH, days=3)
    await _tick(eng, DAY, 2, 30)
    fake_ha.unanswered_calendars.add(SOUTH)
    _stale(eng)
    await _tick(eng, DAY, 9, 0)
    assert _decision(eng)[:2] == ["group", "standard_day"] and _conditions(eng)[0]["answer"] == "holds"
    nxt = DAY + timedelta(days=1)
    await _tick(eng, nxt, 0, 0)
    assert _decision(eng, nxt)[:2] == ["group", "standard_day"] and eng.plan(nxt).decision.last_known
    await _hours_later(eng, fake_ha, 49)  # SOUTH's word no longer counts: "off" is what is left
    after = DAY + timedelta(days=2)
    assert _decision(eng, after)[:2] == ["weekdays", "vacant"] and not eng.plan(after).decision.last_known
    assert _conditions(eng, after)[0]["why"] == "switched off by the calendar: Cadence: Vacant"


async def _no_school(eng, fake_ha, negate: bool) -> list:
    """A school day, Monday to Friday, that "No school" on SOUTH switches off for DAY and the day after. "School" runs on one, or
    with `negate` on a day that is none, above "Every day". Read at 00:05; the decision made."""
    rule = TemplateRule(id="school", name="School", template_id="standard_day", conditions=[_named("school_day", negate)])
    _site(eng, rule, EVERY_DAY, named=(SCHOOL_DAY,))
    _pick(fake_ha, DAY, "No school", days=2)
    await _tick(eng, DAY, 0, 5)
    decided = _decision(eng)
    assert decided[:2] == (["school", "standard_day"] if negate else ["every_day", "vacant"])
    return decided


def _south_out(eng, fake_ha) -> None:
    fake_ha.unanswered_calendars.add(SOUTH)
    _stale(eng)


@pytest.mark.parametrize("negate", [False, True])
async def test_a_condition_switched_off_stays_off_while_its_calendar_cannot_be_read(eng, fake_ha, negate):
    """Its own conditions hold all the while: they do not come back in because the pick cannot be read."""
    decided = await _no_school(eng, fake_ha, negate)
    await _tick(eng, DAY, 8, 45)
    n, said = len(fake_ha.calls), _said(eng)
    _south_out(eng, fake_ha)
    await _tick(eng, DAY, 9, 0)
    assert eng.calendars.calendar_cache[ISO][1][SOUTH] is None  # read, without the south calendar
    assert _decision(eng) == decided and _said(eng) == said and _sent(fake_ha, n) == []
    c = _conditions(eng)[0]
    assert (c["answer"], c["why"]) == ("does not hold", "switched off by the calendar: Cadence: No school")
    nxt = DAY + timedelta(days=1)
    assert eng.decision.decide(nxt, eng.settings(), None).reason.endswith(LAST_KNOWN)
    fake_ha.unanswered_calendars.clear()  # it answers again, the pick still there
    _stale(eng)
    await _tick(eng, DAY, 9, 20)
    assert _decision(eng) == decided and _said(eng) == said and _sent(fake_ha, n) == []
    _south_out(eng, fake_ha)
    await _tick(eng, nxt, 0, 0)  # and a day that begins while it is out
    assert _decision(eng, nxt) == decided and eng.plan(nxt).decision.last_known


@pytest.mark.parametrize("negate", [False, True])
async def test_a_fixed_day_says_nothing_of_a_pick_whose_calendar_cannot_be_read(eng, fake_ha, negate):
    decided = await _no_school(eng, fake_ha, negate)
    said = _said(eng)
    _south_out(eng, fake_ha)
    await _tick(eng, DAY, 12, 30)
    day = _client(eng).get("/api/days", params={"start": ISO, "end": ISO}).json()[0]
    assert "calendar_says" not in day and _decision(eng) == decided and _said(eng) == said


@pytest.mark.parametrize("back_at", [(0, 10), (13, 0)])
@pytest.mark.parametrize("negate", [False, True])
async def test_a_condition_switched_off_waits_for_home_assistant(eng, fake_ha, negate, back_at):
    """Home Assistant away as the day begins: a pick last read leaves its condition untold, as an event does, and the day waits;
    also to after "decide by", when a day taken on the condition's own conditions would have stayed."""
    decided = await _no_school(eng, fake_ha, negate)
    nxt = DAY + timedelta(days=1)
    fake_ha.connected.clear()
    await _tick(eng, nxt, 0, 0)
    assert _decision(eng, nxt) is None
    fake_ha.connected.set()
    _stale(eng)
    await _tick(eng, nxt, *back_at)
    assert _decision(eng, nxt) == decided and not eng.plan(nxt).decision.last_known


async def test_while_home_assistant_is_away_a_pick_s_row_says_what_an_event_s_does(eng, fake_ha):
    """Today's rows go by the read the tick judges with: neither calendar can tell, and the day waits."""
    booked = NamedCondition(id="booked", name="Booked", conditions=[_cal()])
    _site(eng, GROUP, named=(GROUP_IN, SCHOOL_DAY, booked))
    nxt = DAY + timedelta(days=1)
    for word in ("Occupied", "No school"):
        _pick(fake_ha, nxt, word, NORTH)
    await _tick(eng, DAY, 22, 50)
    assert [c["answer"] for c in _conditions(eng, nxt)] == ["holds", "does not hold", "holds"]
    fake_ha.connected.clear()
    await _tick(eng, nxt, 0, 0)
    assert _decision(eng, nxt) is None
    rows = _conditions(eng, nxt)
    assert [c["answer"] for c in rows] == ["cannot tell"] * 3 and not any("picks" in c for c in rows)
    fake_ha.connected.set()
    await _tick(eng, nxt, 0, 10)
    assert [c["answer"] for c in _conditions(eng, nxt)] == ["holds", "does not hold", "holds"]


def test_a_pick_is_untold_while_a_calendar_not_read_last_said_otherwise():
    named = {"group_in": GROUP_IN}
    off, on = ["Cadence: Vacant"], ["Cadence: Occupied"]
    untold = {"group_in": Switch(None, 'the calendar "b" could not be read', was_picked=True)}
    assert picked(named, {"a": off, "b": None}, {"a": off, "b": on}) == untold
    assert picked(named, {"a": off, "b": None}, {"a": off, "b": off}) == {"group_in": Switch(False, off[0])}
    assert picked(named, {"a": off, "b": None}, {"a": off, "b": None}) == {"group_in": Switch(False, off[0])}
    assert picked(named, {"a": on, "b": None}, {"a": on, "b": off}) == {"group_in": Switch(True, on[0])}
    assert picked(named, {"a": [], "b": None}, {"a": [], "b": off}) == untold
    assert picked(named, {"a": [], "b": None}, {"a": [], "b": on}) == untold
    assert picked(named, {"a": [], "b": None}, {"a": [], "b": []}) == {"group_in": Switch(None, 'the calendar "b" could not be read')}
    assert picked(named, {"a": off}, {"a": on}) == {"group_in": Switch(False, off[0])}  # read, and no longer on


async def test_a_pick_waits_for_home_assistant_as_an_event_does(eng, fake_ha):
    """Home Assistant away from before midnight: the day waits, and the first connected tick takes it on what it reads."""
    _site(eng, GROUP, named=(GROUP_IN,))
    nxt = DAY + timedelta(days=1)
    _pick(fake_ha, nxt, "Occupied")
    await _tick(eng, DAY, 22, 50)
    fake_ha.connected.clear()
    await _tick(eng, nxt, 0, 0)
    assert _decision(eng, nxt) is None
    fake_ha.connected.set()
    await _tick(eng, nxt, 0, 10)
    assert _decision(eng, nxt)[:2] == ["group", "standard_day"] and not eng.plan(nxt).decision.last_known


async def test_the_app_s_switch_taken_back_leaves_the_pick_last_read(eng, fake_ha):
    _site(eng, GROUP, named=(GROUP_IN,))
    nxt = DAY + timedelta(days=1)
    _pick(fake_ha, nxt, "Occupied")
    await _tick(eng, DAY, 9, 0)
    fake_ha.unanswered_calendars.add(SOUTH)
    _stale(eng)
    for value, kind in ((False, "default"), (None, "rule")):
        assert conditions.switch_condition(eng, "group_in", nxt, value)[0]
        await _tick(eng, DAY, 9, 20)
        assert eng.decision.decide(nxt, eng.settings(), None).kind == kind


@pytest.mark.parametrize(("word", "rule"), [("Occupied", "group"), ("Vacant", "weekdays"), (None, "weekdays")])
async def test_a_rule_that_reads_the_calendar_only_through_picks_goes_by_the_last_read_and_does_not_wait(eng, fake_ha, word, rule):
    """SOUTH is out from before midnight. What it last said of the day, a pick or none, tells "Group in", and the day is taken as
    it begins, as last known."""
    _site(eng, GROUP, WEEKDAYS, named=(GROUP_IN,))
    nxt = DAY + timedelta(days=1)
    if word:
        _pick(fake_ha, nxt, word)
    await _tick(eng, DAY, 22, 50)
    fake_ha.unanswered_calendars.add(SOUTH)
    _stale(eng)
    await _tick(eng, nxt, 0, 0)
    assert not eng.rules_today.take(nxt, eng.settings()).held
    assert _decision(eng, nxt)[0] == rule and eng.plan(nxt).decision.last_known


@pytest.mark.parametrize("below", ["a sensor", "a weekday"])
async def test_a_day_decided_on_no_pick_is_judged_again_when_the_calendar_answers(eng, fake_ha, below):
    """SOUTH last held no pick for the day, and is out as it begins: the rule beneath takes it, as last known. The first good read
    judges it again, also where that rule reads a sensor. Borne out, a decision by a sensor is then settled; one made from
    dates and calendars goes on following the calendar while the day is open."""
    rule = GUESTS.model_copy(update={"template_id": "vacant"}) if below == "a sensor" else WEEKDAYS
    _site(eng, GROUP, rule, named=(GROUP_IN,), default="standard_day")
    fake_ha.set("input_boolean.guests", "on")
    nxt = DAY + timedelta(days=1)
    days = (nxt, nxt + timedelta(days=1))
    for day, made_during_the_outage in zip(days, (True, False), strict=True):
        await _tick(eng, day - timedelta(days=1), 22, 50)
        fake_ha.unanswered_calendars.add(SOUTH)
        _stale(eng)
        await _tick(eng, day, 0, 0)
        assert _decision(eng, day)[0] == rule.id and eng.plan(day).decision.last_known
        if made_during_the_outage:
            _pick(fake_ha, day, "Occupied")
        fake_ha.unanswered_calendars.clear()
        _stale(eng)
        await _tick(eng, day, 9, 0)
        assert _decision(eng, day)[0] == ("group" if made_during_the_outage else rule.id)
        assert not eng.plan(day).decision.last_known
    _pick(fake_ha, days[1], "Occupied")
    _stale(eng)
    await _tick(eng, days[1], 10, 0)
    assert _decision(eng, days[1])[0] == ("guests" if below == "a sensor" else "group")


async def test_a_calendar_never_read_leaves_the_condition_untold(eng, fake_ha):
    _site(eng, GROUP, named=(GROUP_IN,))
    fake_ha.unanswered_calendars.add(SOUTH)
    await _tick(eng, DAY, 0, 5)
    judged = eng.rules_today.take(DAY, eng.settings())
    assert judged.held and judged.whys["group"] == SOUTH_UNREAD
    assert _decision(eng) is None
    c = _conditions(eng)[0]
    assert (c["answer"], c["why"]) == ("cannot tell", SOUTH_UNREAD) and "picks" not in c
    assert conditions.switch_condition(eng, "group_in", DAY, True)[0]  # the app's switch answers all the same
    await _tick(eng, DAY, 0, 6)
    assert _decision(eng)[:2] == ["group", "standard_day"]


async def test_a_calendar_never_read_does_not_hide_a_booking_on_another(eng, fake_ha):
    _site(eng, GROUP, named=(BOOKED_IN,))
    fake_ha.unanswered_calendars.add(SOUTH)
    _booking(fake_ha, DAY, "Group visit")
    await _tick(eng, DAY, 0, 5)
    assert _decision(eng)[:2] == ["group", "standard_day"]
    assert _said(eng) == ["'Group' takes 2026-09-22: Standard day (calendar: Group visit)"]


async def test_a_day_ahead_names_the_calendar_a_pick_could_be_on(eng, fake_ha):
    """A condition of a sensor and words, on a day ahead: the calendar not read is what can be put right, so it is what the
    Planner names; read, with no pick, the condition is told on the day."""
    hosted = GROUP_IN.model_copy(update={"by_hand": False, "conditions": [_sensor()]})
    _site(eng, GROUP, named=(hosted,))
    fake_ha.unanswered_calendars.add(SOUTH)
    await _tick(eng, DAY, 9, 0)
    nxt = DAY + timedelta(days=1)
    c = _conditions(eng, nxt)[0]
    assert (c["answer"], c["why"]) == ("cannot tell", SOUTH_UNREAD)
    fake_ha.unanswered_calendars.clear()
    c = _conditions(eng, nxt)[0]
    assert (c["answer"], c["why"]) == ("cannot tell", ON_THE_DAY)


async def test_an_unread_calendar_is_asked_for_once_a_minute_and_an_outage_said_once(eng, fake_ha):
    """A condition by hand only that has words reads every calendar: that alone is a reason to ask again, and to say an
    outage once."""
    _site(eng, GROUP, named=(GROUP_IN,))
    fake_ha.unanswered_calendars.add(SOUTH)
    for ss, reads in ((0, 1), (30, 1), (60, 2), (90, 2), (120, 3)):
        _freeze(eng, _at(DAY, 9, 0) + timedelta(seconds=ss))
        await eng.tick()
        assert _reads(fake_ha) == reads, ss
    fake_ha.unanswered_calendars.clear()
    fake_ha.failing[("calendar", "get_events")] = "no answer"
    _stale(eng)
    for mm in (10, 11, 12):
        await _tick(eng, DAY, 9, mm)
    assert _calendar_lines(eng) == [f'The calendar "{SOUTH}" could not be read', "The calendars could not be read: no answer"]
    fake_ha.failing.clear()
    await _tick(eng, DAY, 9, 13)
    assert _calendar_lines(eng)[2:] == ["The calendars are being read again"]


# ---------------------------------------------------------------------------------------------------- the other judgings


async def test_a_look_and_a_music_choice_follow_a_pick(eng, fake_ha):
    """Hall from 00:00 and Noon from 12:00, each with the look "Group" and the music "Group music" by "Group in". The pick
    read at 09:20 changes Hall's look on that tick, as a booking does; music is judged at a chapter's start."""
    chapters = [
        nl._chapter(cid, name, start, nl._look(nl._named("group_in")), music=_group_music())
        for cid, name, start in (("hall", "Hall", "00:00"), ("noon", "Noon", "12:00"))
    ]
    nl._site(eng, *chapters, named=(GROUP_IN,))
    await nl._tick(eng, DAY, 9)
    assert nl._on(eng, fake_ha) == ("plain", "plain", "plain") and _started(fake_ha) == ["coffee"]
    _pick(fake_ha, DAY, "Occupied")
    _stale(eng)
    await nl._tick(eng, DAY, 9, 20)
    assert nl._on(eng, fake_ha) == ("group", "group", "group") and _started(fake_ha) == ["coffee"]
    await nl._tick(eng, DAY, 12)
    assert nl._on(eng, fake_ha) == ("group", "group", "group") and _started(fake_ha) == ["coffee", "xmas"]
    eng.exec.cancel_all_fades()


BY = {"a pick": GROUP_IN, "an event": GROUP_IN.model_copy(update={"by_hand": False, "conditions": [_cal(calendars=(SOUTH,))]})}


def _say_in(fake_ha, by: str, days: int = 1) -> None:
    """"Group in" on SOUTH from DAY on, by a pick or by any event there."""
    _booking(fake_ha, DAY, "Cadence: Occupied" if by == "a pick" else "Youth group", SOUTH, days)


async def _look_by(eng, fake_ha, by: str = "a pick") -> None:
    """One chapter all day with the look "Group" by "Group in", which holds on three days, and SOUTH out after the read at 02:30."""
    nl._site(eng, nl._chapter("hall", "Hall", "00:00", nl._look(nl._named("group_in"))), named=(BY[by],))
    _say_in(fake_ha, by, days=3)
    await nl._tick(eng, DAY, 2, 30)
    assert eng.look_on.record["variant_key"] == "group"
    fake_ha.unanswered_calendars.add(SOUTH)


@pytest.mark.parametrize("by", BY)
async def test_a_look_follows_the_calendar_for_48_hours_while_it_cannot_be_read(eng, fake_ha, by):
    await _look_by(eng, fake_ha, by)
    after = DAY + timedelta(days=2)
    for hh, look in ((1, "group"), (3, "plain")):
        _stale(eng)
        await nl._tick(eng, after, hh, 30)
        assert eng.look_on.record["variant_key"] == look, hh


@pytest.mark.parametrize("by", BY)
async def test_music_follows_the_calendar_while_it_cannot_be_read(eng, fake_ha, by):
    nl._site(eng, nl._chapter("noon", "Noon", "12:00", music=_group_music()), named=(BY[by],))
    _say_in(fake_ha, by)
    await nl._tick(eng, DAY, 11)
    fake_ha.unanswered_calendars.add(SOUTH)
    _stale(eng)
    await nl._tick(eng, DAY, 12)
    assert _started(fake_ha) == ["coffee", "xmas"]  # (yesterday's Noon at 11:00, with no pick)
    eng.exec.cancel_all_fades()


@pytest.mark.parametrize("how", ["a pick", "a pick, its calendar out since", "no pick, and a look for that"])
async def test_a_look_by_a_pick_runs_on_past_midnight(eng, fake_ha, how):
    """Late runs from 20:00 until past midnight, with a look by "Group in" on its own day (the last: by "not Group in"). It is
    judged for that day on every tick, the ones between two reads of the calendars too: the look stays, and nothing is sent."""
    picked_on = how != "no pick, and a look for that"
    nl._site(eng, nl._chapter("late", "Late", "20:00", nl._look(nl._named("group_in", negate=not picked_on))), named=(GROUP_IN,))
    if picked_on:
        _pick(fake_ha, DAY, "Occupied")
    await nl._tick(eng, DAY, 20)
    assert eng.look_on.record["variant_key"] == "group"
    if how == "a pick, its calendar out since":
        fake_ha.unanswered_calendars.add(SOUTH)
        _stale(eng)
    n = len(fake_ha.calls)
    nxt = DAY + timedelta(days=1)
    looks = []
    for day, hh, mm in ((DAY, 23, 58), (nxt, 0, 0), (nxt, 0, 1), (nxt, 0, 2), (nxt, 0, 15), (nxt, 0, 16), (nxt, 6, 0)):
        if mm == 15:
            _stale(eng)
        await nl._tick(eng, day, hh, mm)
        looks.append(eng.look_on.record["variant_key"])
    assert looks == ["group"] * 7 and _sent(fake_ha, n) == []


async def test_music_that_starts_after_midnight_follows_a_pick_on_its_own_day(eng, fake_ha):
    """The calendars are read at 00:00, for the new date; the chapter marked after midnight starts at 00:30, between two reads."""
    late = nl._chapter("late", "Late", "00:30", after_midnight=True, music=_group_music())
    nl._site(eng, nl._chapter("evening", "Evening", "18:00"), late, named=(GROUP_IN,))
    _pick(fake_ha, DAY, "Occupied")
    nxt = DAY + timedelta(days=1)
    for day, hh, mm in ((DAY, 23, 0), (nxt, 0, 0), (nxt, 0, 20), (nxt, 0, 30)):
        await nl._tick(eng, day, hh, mm)
    assert eng.look_on.record["chapter_id"] == "late" and _started(fake_ha) == ["xmas"]
    eng.exec.cancel_all_fades()


async def test_a_look_by_a_calendar_that_cannot_be_read_goes_on_asking_for_it(eng, fake_ha):
    """What it last said counts, and the calendar is asked for again once a minute all the same."""
    await _look_by(eng, fake_ha, "an event")
    _stale(eng)
    n = _reads(fake_ha)
    for mm in (0, 1, 2):
        await nl._tick(eng, DAY, 9, mm)
        assert eng.look_on.record["variant_key"] == "group"
    assert _reads(fake_ha) == n + 3


async def test_a_day_a_person_has_in_hand_keeps_its_looks_during_an_outage(eng, fake_ha):
    """A Reset, or a template chosen for today, drops nothing of what the calendars last said of today. A look goes on by it:
    nothing is sent, and no light changes."""
    await _look_by(eng, fake_ha)
    _stale(eng)
    await nl._tick(eng, DAY, 9, 0)
    n = len(fake_ha.calls)
    planner.reset_day(eng, DAY)
    _stale(eng)
    await nl._tick(eng, DAY, 9, 20)
    plan = DayPlan(date=ISO, template_id="hall_day")
    eng.store.put("plan", ISO, plan.model_dump())
    for mm in (40, 59):
        _stale(eng)
        await nl._tick(eng, DAY, 9, mm)
        assert eng.look_on.record["variant_key"] == "group" and _sent(fake_ha, n) == []


async def test_the_preview_of_a_rule_follows_a_pick(eng, fake_ha):
    _site(eng, named=(GROUP_IN,))
    _pick(fake_ha, DAY + timedelta(days=1), "Occupied", days=2)
    await _tick(eng, DAY, 9, 0)
    why = "switched on by the calendar: Cadence: Occupied"
    got = await rule_checks.preview_rule(eng, GROUP, DAY, DAY + timedelta(days=4))
    assert got == [{"date": (DAY + timedelta(days=n)).isoformat(), "why": why, "day_of": False} for n in (1, 2)]
    fake_ha.unanswered_calendars.add(SOUTH)  # read again, without it: the picks it last said, and on the other days one cannot be ruled out
    got = await rule_checks.preview_rule(eng, GROUP, DAY, DAY + timedelta(days=4))
    assert [g["date"] for g in got if g["why"] == why and not g["day_of"]] == [(DAY + timedelta(days=n)).isoformat() for n in (1, 2)]


# ---------------------------------------------------------------------------------------------------- the dates an event covers


@pytest.mark.parametrize(
    "start, end, dates",
    [
        ("2026-09-22T18:00-07:00", "2026-09-23T00:00-07:00", [22]),
        ("2026-09-23T02:00+00:00", "2026-09-23T04:00+00:00", [22]),  # 19:00 to 21:00 local
        ("2026-09-22T22:00-07:00", "2026-09-23T01:00-07:00", [22, 23]),
        ("2026-09-22T00:00-07:00", "2026-09-22T00:00-07:00", [22]),
    ],
)
async def test_the_local_dates_an_event_covers(eng, fake_ha, start, end, dates):
    _site(eng)
    fake_ha.calendar_events.append({"calendar": NORTH, "summary": "Choir", "start": start, "end": end})
    _freeze(eng, _at(DAY, 9, 0))
    per_day = await eng.calendars.fetch(DAY - timedelta(days=1), DAY + timedelta(days=1))
    assert [k for k, per in per_day.items() if per[NORTH]] == [f"2026-09-{n}" for n in dates]


@pytest.mark.parametrize(
    "start, end, first, last",
    [
        ("2026-09-22", "2026-09-23", 22, 22),  # all day: the end is exclusive
        ("2026-09-22", "2026-09-25", 22, 24),
        ("2026-09-22", "2026-09-22", 22, 22),
        ("2026-09-22", "", 22, 22),
        ("2026-09-22T18:00:00", "2026-09-23T00:00:00", 22, 22),  # no offset: local
        ("2026-09-22T18:00:00", "2026-09-23T08:00:00", 22, 23),
        ("2026-09-23T06:59:00Z", "2026-09-23T07:00:00Z", 22, 22),
        ("2026-09-22T18:00:00-07:00", "", 22, 22),
    ],
)
def test_the_first_and_last_date_of_an_event(start, end, first, last):
    assert event_days(start, end, TZ) == (date(2026, 9, first), date(2026, 9, last))


@pytest.mark.parametrize(
    "start, end",
    [("", ""), ("soon", "2026-09-23"), ("2026-09-22", "2026-99-99"), ("2026-09-22T18:00", "late"), ("0001-01-01T00:00+00:00", "")],
)
def test_an_event_whose_dates_do_not_read_covers_none(start, end):
    assert event_days(start, end, TZ) is None


def test_a_date_past_the_calendar_s_end_does_not_read():
    west = datetime(9999, 12, 31, 23, 0, tzinfo=TZ).isoformat()
    assert event_days("2026-09-22T18:00-07:00", west, UTC) is None


# ---------------------------------------------------------------------------------------------------- no words


async def test_with_no_words_nothing_new_is_read_kept_or_said(eng, fake_ha, store):
    """A condition by hand only with no words, `Cadence: Occupied` on the calendar, and the south calendar not answered: a
    day like any of 0.28.0's."""
    _site(eng, GROUP, named=(GROUP_IN.model_copy(update={"on_words": [], "off_words": []}),))
    _pick(fake_ha, DAY, "Occupied", NORTH)
    fake_ha.unanswered_calendars.add(SOUTH)
    for mm in range(10):
        await _tick(eng, DAY, 9, mm)
    assert _reads(fake_ha) == 1  # no reason to ask again
    assert _decision(eng) is None and _said(eng) == [] and _calendar_lines(eng) == []
    assert "Occupied" not in str(store.get("runtime", "state"))
    c = _conditions(eng)[0]
    assert "picks" not in c
    assert (c["answer"], c["why"], c["by_hand"]) == ("does not hold", "not switched on", None)


async def test_a_plain_event_is_no_pick(eng, fake_ha):
    """Only the whole title counts: words elsewhere in an event, and a word no condition has, switch nothing."""
    _site(eng, GROUP, named=(GROUP_IN,))
    for title in ("Occupied", "Re: Cadence: Occupied", "Cadence: Ocupied"):
        _booking(fake_ha, DAY, title, SOUTH)
    fake_ha.calendar_events[0]["description"] = "Cadence: Occupied"
    await _tick(eng, DAY, 9, 0)
    c = _conditions(eng)[0]
    assert _decision(eng) is None and c["why"] == "not switched on" and "picks" not in c


def test_a_condition_with_words_reads_every_calendar(eng):
    """What asks for an unread calendar and says an outage once (`with_named`): a plain calendar condition after it."""
    named = {"group_in": GROUP_IN, "quiet_week": QUIET_WEEK}
    ref, other = _named("group_in"), _named("quiet_week")
    assert with_named([ref, other], named) == [ref, RuleCondition(kind="calendar"), other]
