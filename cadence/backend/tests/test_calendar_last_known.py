"""A day whose calendar cannot be read stays as it was last known.

What each calendar last said of each day is kept in memory (`CalendarReader.last_read`), and where a calendar was not read the rules
are judged on that, for 48 hours. A restart forgets it: nothing of a calendar's events is stored. The coming days keep their
template; a day that begins during an outage is taken at once; and one nobody could judge while it was open is judged once
"decide by" has passed, on the first tick Home Assistant is connected. A decision or prediction that rests on what was kept says
"as last known", and while the day is open the next good read judges it again. Switches in the app are never kept: they count as
they stand (`test_calendar_last_known_switches.py`, which also has two calendars, one or both out). A calendar never read for
the day, last read more than 48 hours ago or before a restart, and a storyline whose rules read no calendar are as before.

Throughout: "Group in" (any event on NORTH) above "Every day", the default Vacant, and "Youth group" on DAY and NEXT."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from cadence.engine.day.calendars import LastRead
from cadence.models import NamedCondition, TemplateRule
from cadence.seed import load_seed
from cadence.services import conditions, day_views, planner

from . import test_condition_by_hand as two
from .conftest import make_engine
from .test_engine import _freeze
from .test_first_decision import QUIET, _two_days
from .test_rejudge import (
    DAY,
    EVERY_DAY,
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
    _posts,
    _said,
    _sensor,
    _sent,
    _site,
    _stale,
    _tick,
    _weekdays,
)
from .test_template_command import _vacant_mode

NEXT = DAY + timedelta(days=1)
AFTER = DAY + timedelta(days=2)
WORDS = "as last known: the calendar could not be read"
GROUP_RULE = TemplateRule(id="group_in", name="Group in", template_id="standard_day", conditions=[_cal()], set_occupied=True)
WEDDING = TemplateRule(id="wedding", name="Wedding", template_id="standard_day", conditions=[_cal("wedding")])
CHOIR = TemplateRule(id="choir", name="Choir", template_id="standard_day", conditions=[_cal(calendars=(SOUTH,))])
IN = NamedCondition(id="group", name="Group", conditions=[_cal()])
ON_IT = GROUP_RULE.model_copy(update={"conditions": [_named("group")]})
TAKEN = ["group_in", "standard_day", True, {"occupied": True}]
TAKES = "'Group in' takes 2026-09-23: Standard day (calendar: Youth group)"


@pytest.fixture
def eng(store, fake_ha, tmp_path):
    load_seed(store, "starter")
    fake_ha.config["time_zone"] = "Etc/GMT+7"
    return make_engine(store, fake_ha, tmp_path)


async def _read(eng, day: date, hh: int, mm: int = 0) -> None:
    """A tick that reads the calendars again."""
    _stale(eng)
    await _tick(eng, day, hh, mm)


async def _evening(eng, fake_ha, *rules: TemplateRule, **site) -> None:
    """The first of the two booked days, everything read, the last time at 22:50."""
    _site(eng, *(rules or (GROUP_RULE, EVERY_DAY)), **site)
    _booking(fake_ha, DAY, "Youth group", days=2)
    await _tick(eng, DAY, 0, 5)
    await _read(eng, DAY, 22, 50)


async def _out(eng, fake_ha, hh: int = 23, mm: int = 0, day: date = DAY) -> None:
    """NORTH stops answering."""
    fake_ha.unanswered_calendars.add(NORTH)
    await _read(eng, day, hh, mm)


async def _back(eng, fake_ha, day: date, hh: int, mm: int = 0) -> None:
    fake_ha.unanswered_calendars.clear()
    await _read(eng, day, hh, mm)


def _marked(eng, day: date = NEXT) -> bool:
    return eng.plan(day).decision.last_known


def _edit(eng, **fields) -> None:
    s = eng.settings()
    for key, value in fields.items():
        setattr(s, key, value)
    eng.save_settings(s)


def _switch(eng, value: bool | None, cid: str = "group", day: date = NEXT) -> None:
    ok, message = conditions.switch_condition(eng, cid, day, value)
    assert ok, message


def _ahead(eng, day: date) -> dict:
    return eng.decision.decide(day, eng.settings(), eng.plan(day))


# ---------------------------------------------------------------------------------------------------- a day that begins during an outage


async def test_a_booked_night_that_begins_during_an_outage_stays_booked(eng, fake_ha):
    await _evening(eng, fake_ha)
    await _out(eng, fake_ha)
    n = len(fake_ha.calls)
    await _tick(eng, NEXT, 0, 0)
    assert _decision(eng, NEXT) == TAKEN and _marked(eng)
    assert eng.plan(NEXT).decision.matched == ["group_in", "every_day"]  # as on any booked day
    assert _said(eng)[1:] == [f"{TAKES}, {WORDS}"]
    assert eng.last_status.template_reason == f"Group in · calendar: Youth group · {WORDS}"
    assert eng.last_status.template_id == "standard_day" and _sent(fake_ha, n) == []
    await _back(eng, fake_ha, NEXT, 0, 45)
    assert _decision(eng, NEXT) == TAKEN and not _marked(eng)
    assert "last_known" not in eng.store.get("plan", NEXT.isoformat())["decision"]
    assert eng.last_status.template_reason == "Group in · calendar: Youth group"
    assert _sent(fake_ha, n) == [] and len(_said(eng)) == 2


async def test_a_booking_gone_when_the_calendar_answers_while_the_day_is_open_is_replaced(eng, fake_ha):
    await _evening(eng, fake_ha)
    await _out(eng, fake_ha)
    await _tick(eng, NEXT, 0, 0)
    _cancel(fake_ha, "Youth group")
    await _back(eng, fake_ha, NEXT, 0, 45)
    assert _decision(eng, NEXT) == ["every_day", "vacant", True, {}] and not _marked(eng)
    assert _said(eng)[2:] == ["2026-09-23: now 'Vacant' (Every day), was 'Standard day' (Group in): every day, at once"]


async def test_the_same_when_every_read_fails(eng, fake_ha):
    await _evening(eng, fake_ha)
    fake_ha.failing[("calendar", "get_events")] = "no answer"
    await _read(eng, DAY, 23, 0)
    assert _ahead(eng, NEXT)["rule_id"] == "group_in"
    await _tick(eng, NEXT, 0, 0)
    assert _decision(eng, NEXT) == TAKEN and _marked(eng)
    await _tick(eng, NEXT, 0, 30)
    assert _decision(eng, NEXT) == TAKEN and _marked(eng) and len(_said(eng)) == 2
    fake_ha.failing.clear()
    await _tick(eng, NEXT, 0, 45)
    assert _decision(eng, NEXT) == TAKEN and not _marked(eng) and len(_said(eng)) == 2


async def test_a_restart_during_the_outage_keeps_the_last_known_night_once_it_is_decided(eng, fake_ha, store, tmp_path):
    await _evening(eng, fake_ha)
    await _out(eng, fake_ha)
    await _tick(eng, NEXT, 0, 0)
    before = eng.plan(NEXT).model_dump()
    again = make_engine(store, fake_ha, tmp_path)  # the day keeps its decision and its mark
    await _tick(again, NEXT, 0, 30)
    assert again.plan(NEXT).model_dump() == before and _marked(again) and _said(again) == []
    assert again.last_status.template_reason == f"Group in · calendar: Youth group · {WORDS}"
    await _back(again, fake_ha, NEXT, 0, 45)
    assert _decision(again, NEXT) == TAKEN and not _marked(again) and _said(again) == []


async def test_a_restart_during_the_outage_before_the_night_is_decided_is_as_before(eng, fake_ha, store, tmp_path):
    """Nothing of a calendar is stored: after a restart it cannot be told until it answers, and the night runs the default."""
    await _evening(eng, fake_ha)
    await _out(eng, fake_ha)
    again = make_engine(store, fake_ha, tmp_path)
    await _tick(again, DAY, 23, 30)
    nxt = _ahead(again, NEXT)
    assert nxt["reason"] == "Every day · every day" and [r.rule_id for r in nxt["pending"]] == ["group_in"]
    await _tick(again, NEXT, 0, 0)
    assert _decision(again, NEXT) is None and again.last_status.template_kind == "default"
    await _back(again, fake_ha, NEXT, 0, 45)
    assert _decision(again, NEXT) == TAKEN and not _marked(again) and _said(again) == [TAKES]


async def test_a_calendar_pick_is_kept_as_an_event_is(eng, fake_ha):
    group = NamedCondition(id="group", name="Group", by_hand=True, on_words=["Occupied"])
    _site(eng, GROUP_RULE.model_copy(update={"conditions": [_named("group")]}), EVERY_DAY, named=(group,))
    _booking(fake_ha, NEXT, "Cadence: Occupied", days=2)
    await _tick(eng, DAY, 22, 50)
    await _out(eng, fake_ha)
    why = "switched on by the calendar: Cadence: Occupied"
    assert _ahead(eng, NEXT)["reason"] == f"Group in · {why} · {WORDS}"
    await _tick(eng, NEXT, 0, 0)
    assert _decision(eng, NEXT) == TAKEN and _marked(eng)
    assert _said(eng)[-1] == f"'Group in' takes 2026-09-23: Standard day ({why}), {WORDS}"
    assert _ahead(eng, AFTER)["reason"] == f"Group in · {why} · {WORDS}"


@pytest.mark.parametrize("hours", [47, 49])
async def test_what_a_calendar_said_counts_for_48_hours(eng, fake_ha, hours):
    """Three booked days; NORTH is last read on the first at 02:30, and is out from then. The day two days on begins 45 and a half
    hours later, and is judged 47 or 49 hours after that read (Home Assistant is away until then)."""
    _site(eng, GROUP_RULE, EVERY_DAY)
    _booking(fake_ha, DAY, "Youth group", days=3)
    await _tick(eng, DAY, 2, 30)
    await _out(eng, fake_ha, 2, 45)
    assert _ahead(eng, AFTER)["reason"] == f"Group in · calendar: Youth group · {WORDS}"
    fake_ha.connected.clear()
    await _read(eng, AFTER, 0, 30)
    fake_ha.connected.set()
    await _read(eng, AFTER, hours - 48 + 2, 30)
    nxt = AFTER + timedelta(days=1)
    if hours == 47:
        assert _decision(eng, AFTER) == TAKEN and _marked(eng, AFTER)
        assert _ahead(eng, nxt)["reason"] == f"Every day · every day · {WORDS}"
        return
    assert _decision(eng, AFTER) is None and eng.last_status.template_kind == "default"  # as before: "Group in" cannot be told
    assert _ahead(eng, nxt)["reason"] == "Every day · every day"
    assert all(set(read) == {SOUTH} for read in eng.calendars.last_read.values())  # let go of
    await _tick(eng, AFTER, 12, 0)
    assert _decision(eng, AFTER) is None
    await _back(eng, fake_ha, AFTER + timedelta(days=1), 0, 0)  # and read again, it counts again
    assert _said(eng)[-1] == "'Every day' takes 2026-09-25: Vacant (every day)"


async def test_the_48_hours_are_each_calendar_s_own(eng, fake_ha):
    """NORTH out from Tuesday 02:45, SOUTH from Wednesday 20:00: on Thursday at 04:00 only SOUTH's last word counts."""
    _site(eng, CHOIR, GROUP_RULE, EVERY_DAY)
    _booking(fake_ha, AFTER, "Rehearsal", SOUTH)
    _booking(fake_ha, AFTER, "Youth group")
    await _tick(eng, DAY, 2, 30)
    await _out(eng, fake_ha, 2, 45)
    await _read(eng, NEXT, 19, 45)
    fake_ha.unanswered_calendars.add(SOUTH)
    await _read(eng, NEXT, 20)
    await _read(eng, NEXT, 23, 59)
    assert [r.rule_id for r in _ahead(eng, AFTER)["conflicts"]] == ["group_in", "every_day"]
    _edit(eng, rules=[GROUP_RULE, CHOIR, EVERY_DAY])
    fake_ha.connected.clear()
    await _read(eng, AFTER, 0, 0)
    fake_ha.connected.set()
    await _read(eng, AFTER, 4)
    assert _decision(eng, AFTER) is None  # "Group in" stands above, and NORTH's word is too old
    _edit(eng, rules=[CHOIR, GROUP_RULE, EVERY_DAY])
    await _read(eng, AFTER, 4, 1)
    assert _decision(eng, AFTER)[:2] == ["choir", "standard_day"] and _marked(eng, AFTER)


@pytest.mark.parametrize("out", ["a call that fails", "no calendar answers"])
async def test_a_coming_day_of_which_nothing_is_kept_names_the_calendar(eng, fake_ha, store, tmp_path, out):
    """After a restart during the outage nothing is known of the coming days: which calendar is the reason is said, as before,
    and a rule on a calendar no longer set up still reads no event."""
    gone = TemplateRule(id="gone", name="Gone", template_id="vacant", conditions=[_cal(calendars=("calendar.old_hall",))])
    await _evening(eng, fake_ha, GROUP_RULE, gone)
    if out == "a call that fails":
        fake_ha.failing[("calendar", "get_events")] = "no answer"
    else:
        for cal in (NORTH, SOUTH):
            fake_ha.set(cal, "unknown")
    again = make_engine(store, fake_ha, tmp_path)
    await _tick(again, DAY, 23, 0)
    want = {"group_in": "calendar not loaded", "gone": "calendar not loaded"}
    if out == "no calendar answers":
        want = {"group_in": f'the calendar "{NORTH}" could not be read'}
    assert {p.rule_id: p.why for p in _ahead(again, NEXT)["pending"]} == want


async def test_what_was_read_under_a_clock_far_ahead_does_not_count_for_ever(eng, fake_ha):
    """The host's clock was five days ahead when the calendars were read; put right, NORTH is out."""
    _site(eng, GROUP_RULE, EVERY_DAY)
    later = DAY + timedelta(days=6)
    _booking(fake_ha, later, "Youth group")
    await _tick(eng, DAY + timedelta(days=5), 9, 0)
    assert _ahead(eng, later)["rule_id"] == "group_in"
    await _out(eng, fake_ha, 9)
    assert _ahead(eng, later)["reason"] == "Every day · every day"


async def test_what_was_read_later_than_the_clock_now_says_does_not_count(eng, fake_ha):
    """The clock was a few hours ahead when NORTH was last read, and is put back: how long ago that was cannot be told."""
    await _evening(eng, fake_ha)
    assert _ahead(eng, NEXT)["rule_id"] == "group_in"
    await _out(eng, fake_ha, 19)
    assert _ahead(eng, NEXT)["reason"] == "Every day · every day"


async def test_a_read_from_later_than_the_clock_now_says_is_not_fresh(eng, fake_ha):
    """The calendars were read under a clock 50 hours ahead: put back, they are read again at once, not in 50 hours."""
    await _evening(eng, fake_ha)
    for k, (t, v) in list(eng.calendars.calendar_cache.items()):
        eng.calendars.calendar_cache[k] = (t + 50 * 3600, v)
    assert eng.calendars.cached(NEXT) is None
    _cancel(fake_ha, "Youth group")
    await _tick(eng, DAY, 22, 51)
    assert _ahead(eng, NEXT)["reason"] == "Every day · every day"


async def test_a_sensor_rule_above_does_not_settle_a_last_known_day(eng, fake_ha):
    """A decision below a sensor rule is settled as soon as it is made; one made as last known is not: until "decide by" the next
    good read judges it, and the Planner says until when it may change. The same rule: from then on it is settled."""
    await _evening(eng, fake_ha, GUESTS, GROUP_RULE, EVERY_DAY)
    await _out(eng, fake_ha)
    await _tick(eng, NEXT, 0, 0)
    assert _decision(eng, NEXT) == ["group_in", "standard_day", False, {"occupied": True}] and _marked(eng)
    view = (await day_views.day_views(eng, NEXT, NEXT))[0]
    assert view.open_until == "12:00" and view.template_reason.endswith(WORDS)
    await _back(eng, fake_ha, NEXT, 0, 45)
    assert _decision(eng, NEXT)[:3] == ["group_in", "standard_day", False] and not _marked(eng)
    assert (await day_views.day_views(eng, NEXT, NEXT))[0].open_until is None
    _cancel(fake_ha, "Youth group")
    await _read(eng, NEXT, 1)
    assert _decision(eng, NEXT)[:2] == ["group_in", "standard_day"]


async def test_a_booking_gone_below_a_sensor_rule_is_replaced_at_the_good_read(eng, fake_ha):
    await _evening(eng, fake_ha, GUESTS, GROUP_RULE, EVERY_DAY)
    await _out(eng, fake_ha)
    await _tick(eng, NEXT, 0, 0)
    _cancel(fake_ha, "Youth group")
    await _back(eng, fake_ha, NEXT, 0, 45)
    assert _decision(eng, NEXT)[:2] == ["every_day", "vacant"] and not _marked(eng)


@pytest.mark.parametrize("hh", [9, 13], ids=["open", "fixed"])
async def test_a_condition_switched_on_by_hand_makes_a_last_known_day_certain(eng, fake_ha, hh):
    group = NamedCondition(id="group", name="Group", conditions=[_cal()])
    rule = GROUP_RULE.model_copy(update={"conditions": [_named("group")]})
    await _evening(eng, fake_ha, rule, EVERY_DAY, named=(group,))
    await _out(eng, fake_ha)
    await _tick(eng, NEXT, 0, 0)
    assert _decision(eng, NEXT) == TAKEN and _marked(eng)
    fake_ha.unanswered_calendars.add(SOUTH)  # no calendar answers: nothing is read that could settle it
    assert conditions.switch_condition(eng, "group", NEXT, True)[0]
    await _tick(eng, NEXT, hh, 0)
    assert _decision(eng, NEXT) == TAKEN and not _marked(eng) and len(_said(eng)) == 2


# ---------------------------------------------------------------------------------------------------- after "decide by"


@pytest.mark.parametrize("hh", [9, 13], ids=["open", "fixed"])
async def test_a_condition_switched_on_by_hand_after_a_restart_makes_a_last_known_day_certain(eng, fake_ha, store, tmp_path, hh):
    """Nothing is kept over the restart: without the switch the day could not be told at all."""
    await _evening(eng, fake_ha, ON_IT, EVERY_DAY, named=(IN,))
    await _out(eng, fake_ha)
    await _tick(eng, NEXT, 0, 0)
    again = make_engine(store, fake_ha, tmp_path)
    await _tick(again, NEXT, hh, 0)
    assert _decision(again, NEXT) == TAKEN and _marked(again)
    _switch(again, True)
    await _tick(again, NEXT, hh, 1)
    assert _decision(again, NEXT) == TAKEN and not _marked(again) and _said(again) == []


async def test_a_restart_while_no_calendar_answers_lets_no_sensor_in(eng, fake_ha, store, tmp_path):
    """"Guests" (a sensor) stands above "Group in", which has the day as last known: the day is judged again once a calendar answers."""
    await _evening(eng, fake_ha, GUESTS, GROUP_RULE, EVERY_DAY)
    await _out(eng, fake_ha)
    await _tick(eng, NEXT, 0, 0)
    fake_ha.failing[("calendar", "get_events")] = "no answer"
    fake_ha.set("input_boolean.guests", "on")
    again = make_engine(store, fake_ha, tmp_path)
    for mm in (30, 31):
        await _tick(again, NEXT, 0, mm)
        assert _decision(again, NEXT)[0] == "group_in" and _marked(again) and _said(again) == []


async def test_a_last_known_day_that_is_fixed_stays_and_says_so(eng, fake_ha):
    await _evening(eng, fake_ha, decide_by="00:30")
    await _out(eng, fake_ha)
    await _tick(eng, NEXT, 0, 0)
    _cancel(fake_ha, "Youth group")
    n = len(fake_ha.calls)
    await _back(eng, fake_ha, NEXT, 0, 45)
    assert _decision(eng, NEXT) == TAKEN and _marked(eng) and _sent(fake_ha, n) == []
    view = (await day_views.day_views(eng, NEXT, NEXT))[0]
    assert view.calendar_says == "the calendar and the rules now give 'Vacant' (Every day); today stays as decided"


@pytest.mark.parametrize("how", ["calendar down", "home assistant away", "cadence stopped"])
async def test_a_day_that_nobody_could_judge_while_it_was_open_is_what_was_last_known(eng, fake_ha, store, tmp_path, how):
    """"Decide by" 00:30; from 23:30 to 00:40 nobody can read the calendar."""
    await _evening(eng, fake_ha, decide_by="00:30")
    n = len(fake_ha.calls)
    if how == "calendar down":
        await _out(eng, fake_ha, 23, 30)
        for hh, mm in ((0, 0), (0, 31), (0, 40)):
            await _tick(eng, NEXT, hh, mm)
        fake_ha.unanswered_calendars.clear()
    elif how == "home assistant away":
        fake_ha.connected.clear()
        await _read(eng, DAY, 23, 30)
        for mm in (0, 15, 29):
            await _tick(eng, NEXT, 0, mm)
            assert _decision(eng, NEXT) is None  # open: nothing can be sent, and the first connected tick reads first
        await _tick(eng, NEXT, 0, 30)
        assert _decision(eng, NEXT) is None  # fixed only once Home Assistant is back, on what can be read then
        fake_ha.connected.set()
    else:
        eng = make_engine(store, fake_ha, tmp_path)
    await _tick(eng, NEXT, 0, 45)
    marked = how == "calendar down"  # (else the calendar is read on the tick that judges the day)
    assert _decision(eng, NEXT) == TAKEN and _marked(eng) is marked
    assert _said(eng)[-1] == TAKES + (f", {WORDS}" if marked else "")
    assert eng.last_status.template_id == "standard_day" and _sent(fake_ha, n) == []
    assert (await day_views.day_views(eng, NEXT, NEXT))[0].model_dump().get("calendar_says") is None


async def test_a_calendar_that_first_answers_as_the_day_closes_still_decides_it(eng, fake_ha):
    """NORTH was never read of the day: nobody could judge it while it was open, and the first tick after "decide by" can."""
    _site(eng, GROUP_RULE, EVERY_DAY)
    _booking(fake_ha, NEXT, "Youth group")
    await _tick(eng, DAY, 0, 5)
    eng.calendars.last_read.clear()
    await _out(eng, fake_ha)
    for hh in (0, 11):
        await _read(eng, NEXT, hh)
        assert _decision(eng, NEXT) is None
    await _back(eng, fake_ha, NEXT, 12)
    assert _decision(eng, NEXT) == TAKEN and not _marked(eng)


async def test_home_assistant_back_while_the_day_is_open_reads_the_calendar_first(eng, fake_ha):
    """Away from 23:30 to 00:20, the day open until 12:00: the first connected tick decides on what it reads."""
    await _evening(eng, fake_ha)
    fake_ha.connected.clear()
    await _read(eng, DAY, 23, 30)
    await _tick(eng, NEXT, 0, 0)
    assert _decision(eng, NEXT) is None
    fake_ha.connected.set()
    await _tick(eng, NEXT, 0, 20)
    assert _decision(eng, NEXT) == TAKEN and not _marked(eng) and _said(eng)[1:] == [TAKES]


async def test_a_booking_gone_by_the_first_tick_after_decide_by_stays_gone(eng, fake_ha, store, tmp_path):
    """Cadence is stopped over the whole open time and the booking is cancelled meanwhile. The first tick runs before Home
    Assistant answers, and decides nothing; the first after it reads the calendar and judges the day, which is then fixed. The
    booking made again later that day changes nothing."""
    await _evening(eng, fake_ha, decide_by="00:30")
    _cancel(fake_ha, "Youth group")
    fake_ha.connected.clear()
    again = make_engine(store, fake_ha, tmp_path, connect=False)
    await _tick(again, NEXT, 0, 45)
    assert _decision(again, NEXT) is None
    fake_ha.connected.set()
    again._on_connection(True)
    await _tick(again, NEXT, 0, 46)
    assert _decision(again, NEXT) == ["every_day", "vacant", True, {}] and not _marked(again)
    _booking(fake_ha, NEXT, "Youth group")
    await _read(again, NEXT, 2)
    await _out(again, fake_ha, 3, day=NEXT)
    assert _decision(again, NEXT)[0] == "every_day" and len(_said(again)) == 1


async def test_a_day_judged_while_open_is_not_judged_again_after_a_restart(eng, fake_ha, store, tmp_path):
    """No rule took the day while it was open. A booking made at 13:00 changes nothing, and neither does a restart after it."""
    _site(eng, GROUP_RULE)
    await _tick(eng, DAY, 0, 5)
    await _tick(eng, DAY, 12, 30)
    _booking(fake_ha, DAY, "Youth group")
    again = make_engine(store, fake_ha, tmp_path)
    for hh in (13, 14):
        await _read(again, DAY, hh)
        assert _decision(again, DAY) is None and _said(again) == []


@pytest.mark.parametrize("before", ["a new installation", "no rule that reads a calendar"])
async def test_a_day_that_closed_before_anything_was_kept_is_as_before(eng, fake_ha, store, before):
    """At 14:00 the storyline gets its first rule on a calendar, or has it back after days without: today's time had passed already."""
    _booking(fake_ha, NEXT, "Youth group")
    _site(eng, GROUP_RULE)
    if before != "a new installation":
        await _tick(eng, DAY, 9, 0)
        _edit(eng, rules=[GROUP_RULE.model_copy(update={"enabled": False})])
        await _tick(eng, DAY, 9, 10)
        assert "judged_on" not in store.get("runtime", "state")
        await _tick(eng, NEXT, 9, 0)
        _edit(eng, rules=[GROUP_RULE])
    for hh in (14, 15):
        await _tick(eng, NEXT, hh, 0)
        assert _decision(eng, NEXT) is None and _said(eng) == []


async def test_a_clock_that_was_ahead_makes_no_day_a_missed_one(eng, fake_ha):
    """The host's clock was two days ahead in the morning; put right at 14:00, today's time to decide has passed."""
    _site(eng, GROUP_RULE)
    await _tick(eng, AFTER, 9, 0)
    _booking(fake_ha, DAY, "Youth group")
    await _read(eng, DAY, 14)
    assert _decision(eng, DAY) is None and _said(eng) == []


@pytest.mark.parametrize("out", [False, True], ids=["read", "not read"])
async def test_a_sensor_takes_no_day_that_nobody_could_judge(eng, fake_ha, out):
    """Home Assistant is away until after "decide by"; the guests' sensor is on by then. "Guests" can no longer take the day."""
    await _evening(eng, fake_ha, GUESTS, GROUP_RULE, EVERY_DAY)
    fake_ha.connected.clear()
    await _read(eng, NEXT, 0, 0)
    fake_ha.set("input_boolean.guests", "on")
    if out:
        fake_ha.unanswered_calendars.add(NORTH)
    fake_ha.connected.set()
    await _tick(eng, NEXT, 13, 0)
    assert _decision(eng, NEXT)[:2] == ["group_in", "standard_day"] and _marked(eng) is out


@pytest.mark.parametrize("kept", ["yesterday", 5, None, "20260922"])
def test_a_date_that_does_not_read_is_none(eng, store, fake_ha, tmp_path, kept):
    store.put("runtime", "state", {**(store.get("runtime", "state") or {}), "judged_on": kept})
    assert make_engine(store, fake_ha, tmp_path).rules_today.judged_on is None


async def test_a_day_a_rule_had_and_that_was_emptied_after_decide_by_stays_empty(eng, fake_ha):
    """Taken as last known at 00:00; at 13:00 the day's plan is deleted."""
    await _evening(eng, fake_ha)
    await _out(eng, fake_ha)
    await _tick(eng, NEXT, 0, 0)
    await _tick(eng, NEXT, 13, 0)
    assert _client(eng).delete(f"/api/plans/{NEXT.isoformat()}").status_code == 200
    await _tick(eng, NEXT, 13, 1)
    assert _decision(eng, NEXT) is None


async def test_rules_that_read_no_calendar_any_more_are_as_before(eng, fake_ha, store, tmp_path):
    """The rule is given Wednesdays in place of its calendar, and Cadence is stopped until after "decide by": no rule takes a day
    then, as before."""
    await _evening(eng, fake_ha, GROUP_RULE)
    assert store.get("runtime", "state")["judged_on"] == DAY.isoformat()
    _edit(eng, rules=[GROUP_RULE.model_copy(update={"conditions": [_weekdays(2)]})])
    again = make_engine(store, fake_ha, tmp_path)
    for day, hh in ((NEXT, 13), (NEXT, 14), (AFTER, 9)):
        await _tick(again, day, hh, 0)
        assert _decision(again, day) is None and again.last_status.template_kind == "default"
    assert _said(again) == [] and "judged_on" not in store.get("runtime", "state")


async def test_a_day_planned_by_hand_only_after_it_closed_is_what_was_last_known_once_put_back(eng, fake_ha):
    """Home Assistant is away over the whole open time. After "decide by" a template is chosen in the app, and taken back: the day
    is still one nobody could judge while it was open. (One found planned by hand while it was open is not, below.)"""
    await _evening(eng, fake_ha)
    fake_ha.connected.clear()
    for hh in (0, 12):
        await _read(eng, NEXT, hh)
    for tid in ("vacant", "default"):
        await eng.template_change.ask({"template_id": tid}, source="the app")
        assert _decision(eng, NEXT) is None
    fake_ha.unanswered_calendars.add(NORTH)
    fake_ha.connected.set()
    await _tick(eng, NEXT, 13, 0)
    assert _decision(eng, NEXT) == TAKEN and _marked(eng)


async def test_a_storyline_that_leaves_no_time_to_decide_takes_no_day(eng, fake_ha):
    """"Rules may take today until" at 00:00: no rule ever takes a day, as before."""
    await _evening(eng, fake_ha, decide_by="00:00")
    assert _decision(eng, DAY) is None
    await _tick(eng, NEXT, 0, 0)
    await _out(eng, fake_ha, 1, day=NEXT)
    assert _decision(eng, NEXT) is None and _said(eng) == []


@pytest.mark.parametrize("cancelled", [False, True], ids=["never booked", "cancelled overnight"])
async def test_a_day_judged_while_open_and_taken_by_none_stays_on_the_default(eng, fake_ha, cancelled):
    _site(eng, GROUP_RULE)
    if cancelled:
        _booking(fake_ha, NEXT, "Youth group")
    await _tick(eng, DAY, 22, 50)
    assert _ahead(eng, NEXT)["kind"] == ("rule" if cancelled else "default")
    _cancel(fake_ha, "Youth group")
    await _read(eng, NEXT, 0, 5)
    await _out(eng, fake_ha, 11, day=NEXT)
    for hh in (11, 12, 13):
        await _tick(eng, NEXT, hh, 30)
        assert _decision(eng, NEXT) is None and eng.last_status.template_kind == "default"
    assert _said(eng) == []


# ---------------------------------------------------------------------------------------------------- the coming days


def _templates(fake_ha) -> list[tuple]:
    return [(d["date"], d["template"], d["kind"]) for d in _posts(fake_ha, "sensor.cadence_days")[-1]["days"]]


async def test_the_coming_days_keep_what_was_known(eng, fake_ha):
    await _evening(eng, fake_ha)
    before = _templates(fake_ha)
    assert before[:2] == [("2026-09-23", "Standard day", "rule"), ("2026-09-24", "Vacant", "rule")]
    assert _ahead(eng, NEXT)["reason"] == "Group in · calendar: Youth group"
    await _out(eng, fake_ha)
    await _tick(eng, DAY, 23, 30)
    nxt, after = _ahead(eng, NEXT), _ahead(eng, AFTER)
    assert (nxt["rule_id"], nxt["reason"]) == ("group_in", f"Group in · calendar: Youth group · {WORDS}")
    assert [r.rule_id for r in nxt["conflicts"]] == ["every_day"] and nxt["pending"] == [] and nxt["predicted"]
    assert (after["rule_id"], after["reason"]) == ("every_day", f"Every day · every day · {WORDS}")
    assert after["pending"] == [] and after["conflicts"] == []  # judged as on a read: nothing is left to be told
    assert _templates(fake_ha) == before
    assert eng.last_status.tomorrow["template"] == "Standard day"
    view = _client(eng).get("/api/days", params={"start": NEXT.isoformat(), "end": NEXT.isoformat()}).json()[0]
    assert view["template_id"] == "standard_day" and view["template_reason"].endswith(WORDS) and view["occupied"]


async def test_the_planner_s_word_on_a_condition_goes_by_what_was_kept_too(eng, fake_ha):
    """A night is not taken by a condition the Planner says cannot be told; after 48 hours it cannot be."""
    await _evening(eng, fake_ha, ON_IT, EVERY_DAY, named=(IN,))
    await _out(eng, fake_ha)
    await _tick(eng, NEXT, 0, 0)
    assert _decision(eng, NEXT) == TAKEN and _marked(eng)
    row = (await day_views.day_views(eng, NEXT, NEXT))[0].conditions[0]
    assert (row.answer, row.why) == ("holds", "calendar: Youth group")
    for day, hh in ((NEXT, 12), (AFTER, 0), (AFTER, 23)):
        await _read(eng, day, hh)
    row = (await day_views.day_views(eng, AFTER, AFTER))[0].conditions[0]
    assert (row.answer, row.why) == ("cannot tell", f'the calendar "{NORTH}" could not be read')


async def test_a_coming_day_no_rule_takes_says_it_too(eng, fake_ha):
    _site(eng, GROUP_RULE)
    await _tick(eng, DAY, 22, 50)
    assert _ahead(eng, NEXT)["reason"] == "default"
    await _out(eng, fake_ha)
    nxt = _ahead(eng, NEXT)
    assert (nxt["kind"], nxt["template_id"], nxt["reason"], nxt["pending"]) == ("default", "vacant", f"default · {WORDS}", [])


async def test_today_on_the_default_says_it_too(eng, fake_ha):
    """While the day is open, and only while its default rests on what the calendar last said."""
    _site(eng, GROUP_RULE)
    await _tick(eng, DAY, 22, 50)
    await _out(eng, fake_ha)
    await _tick(eng, NEXT, 0, 0)
    st = eng.last_status
    assert (_decision(eng, NEXT), st.template_kind, st.template_reason) == (None, "default", f"default · {WORDS}")
    view = (await day_views.day_views(eng, NEXT, NEXT))[0]
    assert view.template_reason == f"default · {WORDS}" and [r.rule_id for r in view.pending_rules] == ["group_in"]
    await _back(eng, fake_ha, NEXT, 0, 45)
    assert eng.last_status.template_reason == "default"


async def test_today_on_the_default_with_nothing_kept_does_not_say_so(eng, fake_ha):
    """NORTH has never answered: the day waits, and what it runs meanwhile is known from nothing."""
    _site(eng, GROUP_RULE)
    fake_ha.unanswered_calendars.add(NORTH)
    await _tick(eng, DAY, 0, 5)
    assert eng.last_status.template_reason == "default" and _decision(eng) is None


async def test_today_is_judged_once_more_for_its_words_only_where_a_rule_waits_on_a_calendar(eng, fake_ha, monkeypatch):
    """A rule that waits on its sensor costs a storyline nothing for them, nor does a calendar that is read."""
    _site(eng, GUESTS, GROUP_RULE)
    del fake_ha.states["input_boolean.guests"]
    await _tick(eng, DAY, 0, 5)
    judged: list = []
    judge = eng.decision.judge_day
    monkeypatch.setattr(eng.decision, "judge_day", lambda *a, **kw: (judged.append(a[0]), judge(*a, **kw))[1])
    today = eng.decision.decide(DAY, eng.settings(), None)
    assert [p.rule_id for p in today["pending"]] == ["guests"] and today["reason"] == "default" and judged == []
    await _out(eng, fake_ha, 1)
    judged.clear()
    assert eng.decision.decide(DAY, eng.settings(), None)["reason"] == f"default · {WORDS}" and judged == [DAY]


async def test_a_coming_day_goes_with_a_booking_read_on_the_calendar_that_answers(eng, fake_ha):
    """"Choir" (SOUTH, which answers) is booked during the outage, below "Wedding" on NORTH, which is told by what NORTH last said."""
    await _evening(eng, fake_ha, WEDDING, CHOIR, GROUP_RULE, EVERY_DAY)
    await _out(eng, fake_ha)
    _booking(fake_ha, NEXT, "Rehearsal", SOUTH)
    await _read(eng, DAY, 23, 20)
    nxt = _ahead(eng, NEXT)
    assert (nxt["rule_id"], nxt["reason"]) == ("choir", f"Choir · calendar: Rehearsal · {WORDS}")
    assert nxt["pending"] == [] and [r.rule_id for r in nxt["conflicts"]] == ["group_in", "every_day"]


async def test_a_coming_day_with_one_calendar_never_read_leans_on_what_the_other_last_said(eng, fake_ha):
    """NORTH has never answered, so "Group in" is still to be told; SOUTH goes out too, and its booking still counts."""
    _site(eng, GROUP_RULE, CHOIR, EVERY_DAY)
    _booking(fake_ha, NEXT, "Rehearsal", SOUTH)
    fake_ha.unanswered_calendars.add(NORTH)
    await _tick(eng, DAY, 22, 50)
    fake_ha.unanswered_calendars.add(SOUTH)
    await _read(eng, DAY, 23, 0)
    nxt = _ahead(eng, NEXT)
    assert (nxt["rule_id"], nxt["reason"]) == ("choir", f"Choir · calendar: Rehearsal · {WORDS}")
    assert [r.rule_id for r in nxt["pending"]] == ["group_in"]
    await _tick(eng, NEXT, 0, 0)
    assert _decision(eng, NEXT) is None  # a rule above cannot be told: the day waits, as before


async def test_a_coming_day_that_does_not_rest_on_what_was_kept_does_not_say_so(eng, fake_ha):
    """NORTH has never answered, and SOUTH, which only the rule below "Every day" reads, goes out: what it last said decides nothing."""
    _site(eng, GROUP_RULE, EVERY_DAY, CHOIR)
    _booking(fake_ha, NEXT, "Rehearsal", SOUTH)
    fake_ha.unanswered_calendars.add(NORTH)
    await _tick(eng, DAY, 22, 50)
    fake_ha.unanswered_calendars.add(SOUTH)
    await _read(eng, DAY, 23, 0)
    nxt = _ahead(eng, NEXT)
    assert nxt["reason"] == "Every day · every day" and [r.rule_id for r in nxt["pending"]] == ["group_in"]


@pytest.mark.parametrize("own", [False, True], ids=["a template chosen", "its own chapters"])
@pytest.mark.parametrize("cancelled", [False, True], ids=["still booked", "cancelled meanwhile"])
async def test_a_coming_day_planned_by_hand_and_given_back_goes_by_what_the_calendars_last_said(eng, fake_ha, own, cancelled):
    """What is read while the day is planned by hand counts: a booking cancelled then does not come back."""
    await _evening(eng, fake_ha)
    if own:
        planner.detach_day(eng, NEXT)
    else:
        await eng.template_change.ask({"template_id": "standard_day", "date": NEXT.isoformat()}, source="the app")
    await _tick(eng, DAY, 22, 51)
    if cancelled:
        _cancel(fake_ha, "Youth group")
    await _read(eng, DAY, 22, 55)
    await _out(eng, fake_ha)
    await eng.template_change.ask({"template_id": "default", "date": NEXT.isoformat(), "replace_own": True}, source="the app")
    await _tick(eng, DAY, 23, 10)
    assert _ahead(eng, NEXT)["rule_id"] == ("every_day" if cancelled else "group_in")
    await _tick(eng, NEXT, 0, 0)
    assert _decision(eng, NEXT)[0] == ("every_day" if cancelled else "group_in") and _marked(eng)


async def test_a_reset_of_a_coming_day_keeps_what_was_known(eng, fake_ha):
    await _evening(eng, fake_ha)
    await _out(eng, fake_ha)
    planner.reset_day(eng, NEXT)
    assert _ahead(eng, NEXT)["reason"].endswith(WORDS)


# ---------------------------------------------------------------------------------------------------- when nothing is known


async def test_a_day_never_read_is_as_before(eng, fake_ha):
    _site(eng, GROUP_RULE, EVERY_DAY)
    _booking(fake_ha, DAY, "Youth group", days=2)
    fake_ha.unanswered_calendars.add(NORTH)
    await _tick(eng, DAY, 22, 50)
    assert _ahead(eng, NEXT)["reason"] == "Every day · every day"
    for hh in (0, 11, 12):
        await _tick(eng, NEXT, hh, 0)
        assert eng.plan(NEXT) is None and eng.last_status.template_kind == "default"
    assert _said(eng) == []
    assert all(set(read) == {SOUTH} for read in eng.calendars.last_read.values())  # never "no events" for NORTH


@pytest.mark.parametrize("edit", ["paused", "removed", "over"])
async def test_a_rule_paused_during_the_outage_is_not_brought_back(eng, fake_ha, edit):
    """Nor one removed, nor one that no longer covers the date: the rules are judged as they now stand."""
    await _evening(eng, fake_ha, WEDDING, GROUP_RULE, EVERY_DAY)
    await _out(eng, fake_ha)
    assert _ahead(eng, NEXT)["rule_id"] == "group_in"
    over = GROUP_RULE.model_copy(update={"valid_until": DAY.isoformat()} if edit == "over" else {"enabled": False})
    _edit(eng, rules=[WEDDING, *([] if edit == "removed" else [over]), EVERY_DAY])
    await _tick(eng, DAY, 23, 30)
    assert _ahead(eng, NEXT)["reason"] == f"Every day · every day · {WORDS}"
    await _tick(eng, NEXT, 0, 0)
    assert _decision(eng, NEXT) == ["every_day", "vacant", True, {}] and _marked(eng)


async def test_a_rule_that_fails_on_what_is_read_now_is_not_brought_back(eng, fake_ha):
    """The rule is given a sensor during the outage: off, it does not hold whatever the calendar says; on, it may."""
    await _evening(eng, fake_ha, WEDDING, GROUP_RULE)
    await _out(eng, fake_ha)
    _edit(eng, rules=[WEDDING, GROUP_RULE.model_copy(update={"conditions": [_cal(), _sensor()]})])
    await _tick(eng, NEXT, 0, 0)
    assert _decision(eng, NEXT) is None
    fake_ha.set("input_boolean.guests", "on")
    await _tick(eng, NEXT, 0, 10)
    assert _decision(eng, NEXT)[:3] == ["group_in", "standard_day", False] and _marked(eng)


async def test_a_rule_edited_during_the_outage_counts_as_it_now_stands(eng, fake_ha):
    await _evening(eng, fake_ha)
    await _out(eng, fake_ha)
    _edit(eng, rules=[GROUP_RULE.model_copy(update={"name": "Group staying", "template_id": None, "note": "Group"}), EVERY_DAY])
    await _tick(eng, NEXT, 0, 0)
    assert _decision(eng, NEXT) == ["group_in", None, True, {"occupied": True, "note": "Group"}]
    assert _said(eng)[1:] == [f"'Group staying' takes 2026-09-23: nothing (calendar: Youth group), {WORDS}"]


async def test_a_booking_seen_on_another_calendar_still_counts(eng, fake_ha):
    """SOUTH answers, and shows a booking for "Choir" while NORTH is out. "Choir" takes the day, and says that "Wedding" above it was
    told by what NORTH last said. With nothing above it to be told, it is certain."""
    await _evening(eng, fake_ha, WEDDING, CHOIR, GROUP_RULE, EVERY_DAY)
    await _out(eng, fake_ha)
    _booking(fake_ha, NEXT, "Rehearsal", SOUTH)
    await _read(eng, NEXT, 0, 0)
    assert _decision(eng, NEXT)[:2] == ["choir", "standard_day"] and _marked(eng)
    assert _said(eng)[1:] == [f"'Choir' takes 2026-09-23: Standard day (calendar: Rehearsal), {WORDS}"]


async def test_a_booking_seen_on_another_calendar_with_nothing_above_it_is_certain(eng, fake_ha):
    await _evening(eng, fake_ha, CHOIR, GROUP_RULE, EVERY_DAY)
    await _out(eng, fake_ha)
    await _tick(eng, NEXT, 0, 0)
    assert _decision(eng, NEXT) == TAKEN and _marked(eng)
    _booking(fake_ha, NEXT, "Rehearsal", SOUTH)
    await _read(eng, NEXT, 0, 20)  # NORTH still out: "Choir" does not wait for it, and replaces the last known answer
    assert _decision(eng, NEXT)[:2] == ["choir", "standard_day"] and not _marked(eng)


async def test_a_day_that_is_certain_names_no_rule_by_what_was_kept(eng, fake_ha):
    """"Choir" is read, and has the day. "Group in" below it could only match by what NORTH last said: it is not listed as matching."""
    await _evening(eng, fake_ha, CHOIR, GROUP_RULE, EVERY_DAY)
    _booking(fake_ha, NEXT, "Rehearsal", SOUTH)
    await _out(eng, fake_ha)
    await _tick(eng, NEXT, 0, 0)
    assert eng.plan(NEXT).decision.matched == ["choir", "every_day"] and not _marked(eng)


async def test_a_booking_seen_on_a_day_no_rule_had_takes_it(eng, fake_ha):
    _site(eng, WEDDING, CHOIR)
    await _tick(eng, DAY, 22, 50)
    await _out(eng, fake_ha)
    _booking(fake_ha, NEXT, "Rehearsal", SOUTH)
    await _read(eng, NEXT, 0, 0)
    assert _decision(eng, NEXT)[:2] == ["choir", "standard_day"] and _marked(eng)


async def test_a_reset_during_the_outage_leaves_the_day_as_last_known(eng, fake_ha):
    """The Planner's Reset drops the decision; the open day is then judged as any is, on what the calendars last said."""
    await _evening(eng, fake_ha)
    await _out(eng, fake_ha)
    await _tick(eng, NEXT, 0, 0)
    planner.reset_day(eng, NEXT)
    for mm in (10, 20):
        await _tick(eng, NEXT, 8, mm)
        assert _decision(eng, NEXT) == TAKEN and _marked(eng) and _said(eng)[2:] == [f"{TAKES}, {WORDS}"]
    await _back(eng, fake_ha, NEXT, 9)
    assert _decision(eng, NEXT) == TAKEN and not _marked(eng) and len(_said(eng)) == 3


async def test_what_is_read_after_a_reset_counts_again(eng, fake_ha):
    await _evening(eng, fake_ha, WEDDING, CHOIR)
    await _tick(eng, NEXT, 0, 0)
    planner.reset_day(eng, NEXT)
    await _read(eng, NEXT, 8)
    _booking(fake_ha, NEXT, "Rehearsal", SOUTH)
    await _out(eng, fake_ha, 9, day=NEXT)  # "Wedding" is told by what NORTH said at 08:00
    assert _decision(eng, NEXT)[:2] == ["choir", "standard_day"] and _marked(eng)


async def test_a_reset_before_the_day_is_taken_leaves_what_was_known(eng, fake_ha):
    """While Home Assistant is away the open day waits, with nothing stored for it: there is nothing for a Reset to drop."""
    await _evening(eng, fake_ha)
    fake_ha.connected.clear()
    await _read(eng, NEXT, 0, 0)
    assert eng.plan(NEXT) is None and planner.reset_day(eng, NEXT) is None
    fake_ha.connected.set()
    fake_ha.unanswered_calendars.add(NORTH)
    await _tick(eng, NEXT, 0, 20)
    assert _decision(eng, NEXT) == TAKEN and _marked(eng)


@pytest.mark.parametrize("back_at", [8, 13])
async def test_a_day_planned_by_hand_and_put_back_during_the_outage(eng, fake_ha, back_at):
    """The evening before, a template is chosen for the next day; the day begins with it. Put back to automatic while the day is
    open it is judged as any open day is, on what the calendars last said; after "decide by" it is the default, as before."""
    await _evening(eng, fake_ha)
    await _out(eng, fake_ha)
    await eng.template_change.ask({"template_id": "standard_day", "date": NEXT.isoformat()}, source="the app")
    await _tick(eng, NEXT, 0, 0)
    assert eng.last_status.template_kind == "custom"
    _freeze(eng, _at(NEXT, back_at, 0))
    await eng.template_change.ask({"template_id": "default"}, source="the app")
    for mm in (0, 10):
        await _tick(eng, NEXT, back_at, mm)
        if back_at == 8:
            assert _decision(eng, NEXT) == TAKEN and _marked(eng) and _said(eng)[1:] == [f"{TAKES}, {WORDS}"]
        else:
            assert _decision(eng, NEXT) is None and len(_said(eng)) == 1 and eng.last_status.template_id == "vacant"


async def test_a_named_condition_whose_sensor_does_not_answer_still_holds_the_day(eng, fake_ha):
    """"Hosted" (a sensor, through a named condition) above cannot be told: the day waits for it as before, whether the calendar
    beneath can be read or not. Judged on a calendar that was read, it is on the default once "decide by" has passed."""
    hosted = NamedCondition(id="hosted", name="Hosted", conditions=[_sensor("input_boolean.hosted")])
    rule = TemplateRule(id="hosted", name="Hosted", template_id="vacant", conditions=[_named("hosted")])
    await _evening(eng, fake_ha, rule, GROUP_RULE, EVERY_DAY, named=(hosted,))
    assert _ahead(eng, NEXT)["rule_id"] == "group_in" and _decision(eng) is None
    await _read(eng, NEXT, 0, 0)
    assert _decision(eng, NEXT) is None
    await _out(eng, fake_ha, 9, day=NEXT)
    assert _decision(eng, NEXT) is None
    _freeze(eng, _at(AFTER, 0, 0))
    assert _ahead(eng, NEXT)["reason"] == "default"  # seen from the day after: no rule took it
    await _tick(eng, NEXT, 12, 0)
    assert _decision(eng, NEXT) is None and _said(eng) == []


async def test_such_a_sensor_that_answers_leaves_the_day_to_what_was_known(eng, fake_ha):
    hosted = NamedCondition(id="hosted", name="Hosted", conditions=[_sensor("input_boolean.hosted")])
    rule = TemplateRule(id="hosted", name="Hosted", template_id="vacant", conditions=[_named("hosted")])
    await _evening(eng, fake_ha, rule, GROUP_RULE, EVERY_DAY, named=(hosted,))
    await _read(eng, NEXT, 0, 0)
    await _out(eng, fake_ha, 9, day=NEXT)
    fake_ha.set("input_boolean.hosted", "off")
    await _tick(eng, NEXT, 9, 10)
    assert _decision(eng, NEXT)[:2] == ["group_in", "standard_day"] and _marked(eng)


async def test_a_day_held_by_both_is_what_was_last_known_once_decide_by_has_passed(eng, fake_ha):
    """The sensor does not answer and the calendar is out, both from before midnight until after "decide by": the day waits while
    it is open; then no sensor can take it any more, and nobody could judge it on a calendar."""
    hosted = NamedCondition(id="hosted", name="Hosted", conditions=[_sensor("input_boolean.hosted")])
    rule = TemplateRule(id="hosted", name="Hosted", template_id="vacant", conditions=[_named("hosted")])
    await _evening(eng, fake_ha, rule, GROUP_RULE, EVERY_DAY, named=(hosted,))
    await _out(eng, fake_ha)
    for hh in (0, 11):
        await _tick(eng, NEXT, hh, 0)
        assert _decision(eng, NEXT) is None
    await _tick(eng, NEXT, 12, 0)
    assert _decision(eng, NEXT)[:2] == ["group_in", "standard_day"] and _marked(eng)


# ---------------------------------------------------------------------------------------------------- how it comes in


@pytest.mark.parametrize("back_at", [8, 13])
async def test_a_last_known_day_taken_part_way_through_lights_an_emptied_building(eng, fake_ha, back_at):
    """Home Assistant away from 23:30, and the calendar still out when it is back, at 08:00 with the day open or at 13:00 after
    "decide by": the day is taken then. The default ran meanwhile, only when occupied, with the same chapter ids as the rule's
    template: Coffee, only noted in the empty building, is sent, once."""
    _two_days(eng, GROUP_RULE.model_copy(update={"template_id": "group"}))
    _vacant_mode(eng, fake_ha)
    _booking(fake_ha, NEXT, "Youth group")
    await _tick(eng, DAY, 23, 0)
    fake_ha.connected.clear()
    for day, hh, mm in ((DAY, 23, 30), (NEXT, 0, 0), (NEXT, 6, 30)):
        await _read(eng, day, hh, mm)
    assert eng.applied["noted"] and eng.applied["chapter_id"] == "coffee" and eng.applied["date"] == NEXT.isoformat()
    n = len(fake_ha.calls)
    if back_at == 13:
        await _tick(eng, NEXT, 12, 0)
        assert _decision(eng, NEXT) is None and _sent(fake_ha, n) == []
    fake_ha.unanswered_calendars.add(NORTH)
    fake_ha.connected.set()
    await _tick(eng, NEXT, back_at, 0)
    assert _decision(eng, NEXT)[:2] == ["group_in", "group"] and _marked(eng)
    assert _sent(fake_ha, n) == [QUIET] and not eng.applied.get("noted")
    await _back(eng, fake_ha, NEXT, back_at, 15)
    assert _marked(eng) is (back_at == 13) and _sent(fake_ha, n) == [QUIET]


# ---------------------------------------------------------------------------------------------------- what is kept


async def test_nothing_is_stored_for_rules_that_read_no_calendar(eng, fake_ha, store, monkeypatch):
    """Dates, and a condition by hand with no words, on a site whose calendars are read and then are not; a Reset, and a template
    chosen for today."""
    states: list[dict] = []
    put = store.put
    monkeypatch.setattr(store, "put", lambda kind, key, body: (key == "state" and states.append(body), put(kind, key, body))[1])
    hand = NamedCondition(id="hand", name="Group in", by_hand=True)
    group = TemplateRule(id="group", name="Group", template_id="standard_day", conditions=[_named("hand")])
    _site(eng, group, WEEKDAYS, named=(hand,))
    await _read(eng, DAY, 0)
    _switch(eng, True, "hand", DAY)  # a day of several chapters: the record is written as each comes on
    for hh in range(3, 24, 3):
        await _read(eng, DAY, hh)
    fake_ha.unanswered_calendars.add(NORTH)
    for hh in (0, 12, 15):
        await _read(eng, NEXT, hh)
    assert _decision(eng, NEXT)[:2] == ["weekdays", "vacant"] and not _marked(eng)
    planner.reset_day(eng, NEXT)
    eng._persist_runtime()  # (as a change by hand writes it, between two ticks)
    await _read(eng, NEXT, 16)
    await eng.template_change.ask({"template_id": "standard_day"}, source="the app")
    await _read(eng, date(2026, 9, 26), 9)  # a Saturday: no rule takes it
    assert len(states) > 5 and not any("judged_on" in body for body in states)


async def test_no_booking_is_ever_stored(eng, fake_ha, store, tmp_path, monkeypatch):
    """A day of ticks with bookings, a pick, a look at the Planner, an outage and a restart. Nothing written, to a document or to
    Activity, holds a word of an event but one: the title that took a day, in that day's reason, as in 0.28.0."""
    written: list[tuple] = []
    put, log = store.put, store.log
    monkeypatch.setattr(store, "put", lambda kind, key, body: (written.append((kind, key, str(body))), put(kind, key, body))[1])
    monkeypatch.setattr(store, "log", lambda *a, **k: (written.append(("log", "", str((a, k)))), log(*a, **k))[1])
    group = NamedCondition(id="group", name="Group", conditions=[_cal()], on_words=["Occupied"])
    _site(eng, ON_IT, EVERY_DAY, named=(group,))
    _booking(fake_ha, DAY, "Youth group", days=2)
    _booking(fake_ha, DAY + timedelta(days=5), "Hillside retreat")
    _booking(fake_ha, DAY + timedelta(days=6), "Cadence: Occupied", SOUTH)
    fake_ha.calendar_events[1].update(location="Upper meadow", description="Forty chairs")
    for hh in (0, 6, 12, 18):
        await _read(eng, DAY, hh, 5)
        await day_views.day_views(eng, DAY, DAY + timedelta(days=20))
    await _out(eng, fake_ha)
    await _tick(eng, NEXT, 0, 0)
    assert _ahead(eng, DAY + timedelta(days=5))["reason"] == f"Group in · calendar: Hillside retreat · {WORDS}"  # known all the same
    assert eng.calendars.last_read
    again = make_engine(store, fake_ha, tmp_path)
    await _tick(again, NEXT, 0, 30)
    await _back(again, fake_ha, NEXT, 0, 45)
    texts = ("Hillside", "Cadence: Occupied", "Upper meadow", "Forty chairs")
    assert [w for w in written if any(x in w[2] for x in texts)] == []
    assert {w[:2] for w in written if "Youth group" in w[2]} == {
        ("plan", DAY.isoformat()),
        ("plan", NEXT.isoformat()),
        ("runtime", "template_runs"),
        ("log", ""),
    }
    assert {e["kind"] for e in store.recent_log(1000) if "Youth group" in str(e)} == {"rule"}


async def test_the_date_judged_is_written_once_a_day_and_each_storyline_has_its_own(store, fake_ha, tmp_path, monkeypatch):
    """The one thing that is stored, in the record of what the storyline runs."""
    site = two._two(store, fake_ha, tmp_path)
    main, ext = site.main, site.engine("exterior")
    dates: list = []
    put = store.put

    def spy(kind, key, body):
        if key == "state" and (not dates or dates[-1] != (kind, body.get("judged_on"))):
            dates.append((kind, body.get("judged_on")))
        return put(kind, key, body)

    await _tick(main, DAY, 0, 5)
    await _tick(ext, DAY, 0, 5)
    monkeypatch.setattr(store, "put", spy)
    for e, kind in ((main, "runtime"), (ext, "runtime:exterior")):
        assert store.get(kind, "state")["judged_on"] == DAY.isoformat()
        for hh in (6, 11, 13):
            await _read(e, DAY, hh)
        await _tick(e, NEXT, 0, 5)
        await _tick(e, NEXT, 0, 6)
        monkeypatch.setattr(e, "_persist_runtime", lambda: pytest.fail("written with nothing new"))
        await _tick(e, NEXT, 0, 7)
        assert store.get(kind, "state")["judged_on"] == NEXT.isoformat()
        assert [d for k, d in dates if k == kind and d != DAY.isoformat()] == [NEXT.isoformat()]


async def test_what_is_kept_is_of_yesterday_and_the_days_after(eng, fake_ha):
    """Yesterday's too: its last chapter may still be running, and is judged for its own day."""
    await _evening(eng, fake_ha)
    await day_views.day_views(eng, DAY - timedelta(days=30), DAY + timedelta(days=60))  # two months in the Planner
    assert (DAY - timedelta(days=30)).isoformat() in eng.calendars.last_read
    await _tick(eng, DAY, 23, 0)
    assert min(eng.calendars.last_read) == (DAY - timedelta(days=1)).isoformat()
    await _read(eng, NEXT, 0, 0)
    assert min(eng.calendars.last_read) == DAY.isoformat()


async def test_a_calendar_no_longer_set_up_counts_no_more(eng, fake_ha):
    """A condition on it reads no event, as before."""
    await _evening(eng, fake_ha, CHOIR, GROUP_RULE, EVERY_DAY)
    _edit(eng, calendars=[SOUTH])
    fake_ha.unanswered_calendars.add(SOUTH)
    await _read(eng, DAY, 22, 55)
    assert _ahead(eng, NEXT)["reason"] == f"Every day · every day · {WORDS}"


async def test_nothing_is_kept_or_dropped_before_the_building_is_placed(store, fake_ha, tmp_path):
    load_seed(store, "starter")
    fake_ha.config["time_zone"] = "Etc/GMT+7"
    eng = make_engine(store, fake_ha, tmp_path, connect=False)
    _site(eng, GROUP_RULE, EVERY_DAY)
    await _tick(eng, DAY, 0, 5)
    assert eng.calendars.last_read == {} and eng.rules_today.judged_on is None
    eng.calendars.last_read = {DAY.isoformat(): {NORTH: LastRead(_at(DAY, 0), [])}}  # (the date may not be the building's yet)
    await _tick(eng, NEXT, 1, 0)
    assert DAY.isoformat() in eng.calendars.last_read and _decision(eng, NEXT) is None


async def test_a_page_from_before_this_release_keeps_the_mark(eng, fake_ha):
    """It sends the day back without the key: the decision is the server's."""
    await _evening(eng, fake_ha)
    await _out(eng, fake_ha)
    await _tick(eng, NEXT, 0, 0)
    c = _client(eng)
    page = c.get(f"/api/plans/{NEXT.isoformat()}").json()
    assert page["decision"].pop("last_known") is True
    assert c.put(f"/api/plans/{NEXT.isoformat()}", json={**page, "notes": "Bring the keys"}).status_code == 200
    assert _marked(eng) and eng.plan(NEXT).notes == "Bring the keys"


def test_the_mark_is_a_key_only_when_it_is_there():
    from cadence.models import DayPlan, TemplateDecision

    made = {"template_id": "vacant", "rule_id": "r", "rule_name": "R", "at": _at(DAY, 0).isoformat()}
    assert "last_known" not in TemplateDecision(**made).model_dump()
    assert DayPlan(date=DAY.isoformat(), decision=TemplateDecision(**made, last_known=True)).model_dump()["decision"]["last_known"] is True
