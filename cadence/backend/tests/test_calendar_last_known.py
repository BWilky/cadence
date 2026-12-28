"""A day whose calendar cannot be read stays as it was last known.

What each coming day was last judged to be, with no rule above the winner waiting on a calendar, is kept (`Engine._known`,
the document `runtime` / `last_known`). Where a rule cannot be told because a calendar was not read, that record answers: the
coming days keep their template, a day that begins during an outage is taken at once by the rule it was known for, and one
nobody could judge while it was open is taken once "decide by" has passed. The decision carries a mark and its reason says
"as last known"; while the day is open the next good read judges it again. A day never read, a rule paused or failing since,
a switch in the app the answer rested on and that is taken back, a day planned by hand, and a storyline whose rules read no
calendar are as before.

Throughout: "Group in" (any event on NORTH) above "Every day", the default Vacant, and "Youth group" on DAY and NEXT."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from cadence.models import NamedCondition, TemplateRule
from cadence.seed import load_seed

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


def _ahead(eng, day: date) -> dict:
    return eng._decide(day, eng.settings(), eng.plan(day))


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


async def test_a_restart_during_the_outage_keeps_the_last_known_night(eng, fake_ha, store, tmp_path):
    await _evening(eng, fake_ha)
    await _out(eng, fake_ha)
    again = make_engine(store, fake_ha, tmp_path)
    await _tick(again, DAY, 23, 30)
    assert _ahead(again, NEXT)["reason"] == f"Group in · calendar: Youth group · {WORDS}"
    await _tick(again, NEXT, 0, 0)
    assert _decision(again, NEXT) == TAKEN and _marked(again)
    third = make_engine(store, fake_ha, tmp_path)  # and once more: the day keeps its decision and its mark
    await _tick(third, NEXT, 0, 30)
    assert _decision(third, NEXT) == TAKEN and _marked(third) and _said(third) == []


async def test_a_calendar_pick_stands_through_an_outage_and_a_restart(eng, fake_ha, store, tmp_path):
    """While Cadence runs, a pick stands as it was last read, and the day is certain. A restart forgets it, and any calendar could
    then hold one: the day is what it was last known to be."""
    group = NamedCondition(id="group", name="Group", by_hand=True, on_words=["Occupied"])
    _site(eng, GROUP_RULE.model_copy(update={"conditions": [_named("group")]}), EVERY_DAY, named=(group,))
    _booking(fake_ha, NEXT, "Cadence: Occupied", days=2)
    await _tick(eng, DAY, 22, 50)
    await _out(eng, fake_ha)
    why = "switched on by the calendar: Cadence: Occupied"
    assert _ahead(eng, NEXT)["reason"] == f"Group in · {why}"
    again = make_engine(store, fake_ha, tmp_path)
    await _tick(again, DAY, 23, 30)
    await _tick(again, NEXT, 0, 0)
    assert _decision(again, NEXT) == TAKEN and _marked(again)
    assert _said(again) == [f"'Group in' takes 2026-09-23: Standard day ({why}), {WORDS}"]
    assert _ahead(again, AFTER)["reason"] == f"Group in · {why} · {WORDS}"


async def test_a_sensor_rule_above_does_not_settle_a_last_known_day(eng, fake_ha):
    """A decision below a sensor rule is settled as soon as it is made; one made as last known is not: until "decide by" the next
    good read judges it, and the Planner says until when it may change. The same rule: from then on it is settled."""
    await _evening(eng, fake_ha, GUESTS, GROUP_RULE, EVERY_DAY)
    await _out(eng, fake_ha)
    await _tick(eng, NEXT, 0, 0)
    assert _decision(eng, NEXT) == ["group_in", "standard_day", False, {"occupied": True}] and _marked(eng)
    view = (await eng.day_views(NEXT, NEXT))[0]
    assert view.open_until == "12:00" and view.template_reason.endswith(WORDS)
    await _back(eng, fake_ha, NEXT, 0, 45)
    assert _decision(eng, NEXT)[:3] == ["group_in", "standard_day", False] and not _marked(eng)
    assert (await eng.day_views(NEXT, NEXT))[0].open_until is None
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


async def test_a_condition_switched_on_by_hand_makes_a_last_known_day_certain(eng, fake_ha):
    group = NamedCondition(id="group", name="Group", conditions=[_cal()])
    rule = GROUP_RULE.model_copy(update={"conditions": [_named("group")]})
    await _evening(eng, fake_ha, rule, EVERY_DAY, named=(group,))
    await _out(eng, fake_ha)
    await _tick(eng, NEXT, 0, 0)
    assert _decision(eng, NEXT) == TAKEN and _marked(eng)
    assert eng.switch_condition("group", NEXT, True)[0]
    await _tick(eng, NEXT, 13, 0)
    assert _decision(eng, NEXT) == TAKEN and not _marked(eng) and len(_said(eng)) == 2


# ---------------------------------------------------------------------------------------------------- after "decide by"


async def test_a_last_known_day_that_is_fixed_stays_and_says_so(eng, fake_ha):
    await _evening(eng, fake_ha, decide_by="00:30")
    await _out(eng, fake_ha)
    await _tick(eng, NEXT, 0, 0)
    _cancel(fake_ha, "Youth group")
    n = len(fake_ha.calls)
    await _back(eng, fake_ha, NEXT, 0, 45)
    assert _decision(eng, NEXT) == TAKEN and _marked(eng) and _sent(fake_ha, n) == []
    view = (await eng.day_views(NEXT, NEXT))[0]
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
    assert _decision(eng, NEXT) == TAKEN and _marked(eng)
    assert _said(eng)[-1] == f"{TAKES}, {WORDS}"
    assert eng.last_status.template_id == "standard_day" and _sent(fake_ha, n) == []
    assert (await eng.day_views(NEXT, NEXT))[0].model_dump().get("calendar_says") is None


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
    Assistant answers, and decides nothing; the first after it reads the calendar: the day is on the default, and is fixed
    there. The booking made again later that day changes nothing."""
    await _evening(eng, fake_ha, decide_by="00:30")
    _cancel(fake_ha, "Youth group")
    fake_ha.connected.clear()
    again = make_engine(store, fake_ha, tmp_path, connect=False)
    await _tick(again, NEXT, 0, 45)
    assert _decision(again, NEXT) is None and NEXT.isoformat() in again._known
    fake_ha.connected.set()
    again._on_connection(True)
    await _tick(again, NEXT, 0, 46)
    assert _decision(again, NEXT) is None and _said(again) == [] and again.last_status.template_kind == "default"
    _booking(fake_ha, NEXT, "Youth group")
    await _read(again, NEXT, 2)
    await _out(again, fake_ha, 3, day=NEXT)
    assert _decision(again, NEXT) is None and _said(again) == []


async def test_rules_that_read_no_calendar_any_more_are_as_before(eng, fake_ha, store, tmp_path):
    """The rule is given Wednesdays in place of its calendar, and Cadence is stopped until after "decide by": no rule takes a day
    then, as before, and what was kept is left alone."""
    await _evening(eng, fake_ha, GROUP_RULE)
    kept = store.get("runtime", "last_known")
    _edit(eng, rules=[GROUP_RULE.model_copy(update={"conditions": [_weekdays(2)]})])
    again = make_engine(store, fake_ha, tmp_path)
    for day, hh in ((NEXT, 13), (NEXT, 14), (AFTER, 9)):
        await _tick(again, day, hh, 0)
        assert _decision(again, day) is None and again.last_status.template_kind == "default"
    assert _said(again) == [] and store.get("runtime", "last_known") == kept


async def test_a_day_planned_by_hand_only_after_it_closed_is_what_was_last_known_once_put_back(eng, fake_ha):
    """Home Assistant is away over the whole open time. After "decide by" a template is chosen in the app, and taken back: the day
    is still one nobody could judge while it was open. (One found planned by hand while it was open runs the default, below.)"""
    await _evening(eng, fake_ha)
    fake_ha.connected.clear()
    for hh in (0, 12):
        await _read(eng, NEXT, hh)
    for tid in ("vacant", "default"):
        await eng.swap_template({"template_id": tid}, source="the app")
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
    assert [r.rule_id for r in after["pending"]] == ["group_in"] and after["conflicts"] == []
    assert _templates(fake_ha) == before
    assert eng.last_status.tomorrow["template"] == "Standard day"
    view = _client(eng).get("/api/days", params={"start": NEXT.isoformat(), "end": NEXT.isoformat()}).json()[0]
    assert view["template_id"] == "standard_day" and view["template_reason"].endswith(WORDS) and view["occupied"]


async def test_a_coming_day_goes_with_a_rule_that_holds_now_above_the_known_one(eng, fake_ha):
    """"Choir" (SOUTH, which answers) is booked during the outage, below a rule on NORTH that cannot be told: as before."""
    await _evening(eng, fake_ha, WEDDING, CHOIR, GROUP_RULE, EVERY_DAY)
    await _out(eng, fake_ha)
    _booking(fake_ha, NEXT, "Rehearsal", SOUTH)
    await _read(eng, DAY, 23, 20)
    nxt = _ahead(eng, NEXT)
    assert (nxt["rule_id"], nxt["reason"]) == ("choir", "Choir · calendar: Rehearsal")
    assert [r.rule_id for r in nxt["pending"]] == ["wedding"] and [r.rule_id for r in nxt["conflicts"]] == ["every_day"]


@pytest.mark.parametrize("own", [False, True], ids=["a template chosen", "its own chapters"])
async def test_a_coming_day_planned_by_hand_is_known_for_nothing(eng, fake_ha, store, own):
    """What it was known for before goes stale unseen: here its booking is cancelled while it is planned by hand. Put back to
    automatic during an outage, it is as a day never read."""
    await _evening(eng, fake_ha)
    if own:
        eng.detach_day(NEXT)
    else:
        await eng.swap_template({"template_id": "standard_day", "date": NEXT.isoformat()}, source="the app")
    await _tick(eng, DAY, 22, 51)
    assert NEXT.isoformat() not in store.get("runtime", "last_known")
    _cancel(fake_ha, "Youth group")
    await _read(eng, DAY, 22, 55)
    await _out(eng, fake_ha)
    await eng.swap_template({"template_id": "default", "date": NEXT.isoformat(), "replace_own": True}, source="the app")
    await _tick(eng, DAY, 23, 10)
    assert _ahead(eng, NEXT)["reason"] == "Every day · every day"
    await _tick(eng, NEXT, 0, 0)
    assert _decision(eng, NEXT) is None and eng.last_status.template_kind == "default"


async def test_a_reset_of_a_coming_day_keeps_what_was_known(eng, fake_ha):
    await _evening(eng, fake_ha)
    await _out(eng, fake_ha)
    eng.reset_day(NEXT)
    assert _ahead(eng, NEXT)["reason"].endswith(WORDS)


# ---------------------------------------------------------------------------------------------------- switched in the app

IN = NamedCondition(id="group", name="Group", conditions=[_cal()])
ON_IT = GROUP_RULE.model_copy(update={"conditions": [_named("group")]})


def _switch(eng, value: bool | None, cid: str = "group", day: date = NEXT) -> None:
    ok, message = eng.switch_condition(cid, day, value)
    assert ok, message


@pytest.mark.parametrize("value", [True, False], ids=["on", "off"])
@pytest.mark.parametrize("restart", [False, True], ids=["running", "restarted"])
async def test_a_switch_taken_back_during_the_outage_no_longer_decides_the_day(eng, fake_ha, store, tmp_path, value, restart):
    """"Group" switched on for a day with no booking, or off for a booked one, while the calendar is read; the calendar goes out and
    the switch is taken back. What was known rested on the switch: nothing is known, and the day waits on the default."""
    _site(eng, ON_IT, EVERY_DAY, named=(IN,))
    if not value:
        _booking(fake_ha, NEXT, "Youth group")
    await _tick(eng, DAY, 22, 40)
    _switch(eng, value)
    await _read(eng, DAY, 22, 50)
    assert _ahead(eng, NEXT)["rule_id"] == ("group_in" if value else "every_day")
    assert store.get("runtime", "last_known")[NEXT.isoformat()]["hand"] == {"group": value}
    await _out(eng, fake_ha)
    if restart:
        eng = make_engine(store, fake_ha, tmp_path)
        await _tick(eng, DAY, 23, 5)
    _switch(eng, None)
    await _tick(eng, DAY, 23, 10)
    assert _ahead(eng, NEXT)["reason"] == "Every day · every day"  # as before: predicted, with "Group in" still to be told
    await _tick(eng, NEXT, 0, 0)
    assert _decision(eng, NEXT) is None and _said(eng) == [] and eng.last_status.template_kind == "default"
    await _back(eng, fake_ha, NEXT, 0, 45)
    assert _decision(eng, NEXT)[0] == ("every_day" if value else "group_in") and not _marked(eng)


async def test_a_switch_taken_back_before_the_first_tick_back_does_not_decide_a_day_nobody_could_judge(eng, fake_ha):
    _site(eng, ON_IT, named=(IN,), decide_by="00:30")
    await _tick(eng, DAY, 22, 40)
    _switch(eng, True)
    await _tick(eng, DAY, 22, 50)
    fake_ha.connected.clear()
    await _read(eng, DAY, 23, 30)
    _switch(eng, None)
    await _tick(eng, NEXT, 0, 40)
    fake_ha.unanswered_calendars.add(NORTH)
    fake_ha.connected.set()
    await _tick(eng, NEXT, 0, 45)
    assert _decision(eng, NEXT) is None and _said(eng) == []


async def test_a_switch_that_still_stands_is_part_of_what_was_known(eng, fake_ha):
    """"Choir" (SOUTH) stands above and cannot be told; "Group" is still switched on for the day. Another switch is made during the
    outage: what was known does not rest on it."""
    quiet = NamedCondition(id="quiet", name="Quiet", by_hand=True)
    _site(eng, CHOIR, ON_IT, EVERY_DAY, named=(IN, quiet))
    await _tick(eng, DAY, 22, 40)
    _switch(eng, True)
    await _tick(eng, DAY, 22, 50)
    fake_ha.unanswered_calendars.add(SOUTH)
    _switch(eng, True, "quiet")
    await _read(eng, DAY, 23, 0)
    assert _ahead(eng, NEXT)["reason"] == f"Group in · switched on by hand · {WORDS}"
    await _tick(eng, NEXT, 0, 0)
    assert _decision(eng, NEXT) == TAKEN and _marked(eng)


@pytest.mark.parametrize("value", [None, True], ids=["taken back", "changed"])
async def test_a_day_known_through_a_switch_that_is_another_now_waits(eng, fake_ha, value):
    """"Group" was switched off for the day, which was known for "Every day". Taken back, or switched on, during the outage: a rule
    that holds now is not held against what was known then either, and the day waits for the calendar above it."""
    rules = (ON_IT, CHOIR, EVERY_DAY) if value is None else (WEDDING, ON_IT, EVERY_DAY)
    _site(eng, *rules, named=(IN,))
    await _tick(eng, DAY, 22, 40)
    _switch(eng, False)
    await _tick(eng, DAY, 22, 50)
    await _out(eng, fake_ha)
    _switch(eng, value)
    _booking(fake_ha, NEXT, "Rehearsal", SOUTH)
    await _read(eng, NEXT, 0, 0)
    assert _decision(eng, NEXT) is None and _said(eng) == []


@pytest.mark.parametrize("away", [False, True], ids=["the calendar out", "home assistant away"])
async def test_a_switch_made_and_taken_back_on_the_day_leaves_a_booked_day(eng, fake_ha, away):
    """Home Assistant is away over midnight, so the day is open and undecided. "Group" is switched off for it, and the switch taken
    back, before Home Assistant is back or after, the calendar still out: the booked day is what it was known to be."""
    await _evening(eng, fake_ha, ON_IT, named=(IN,))
    fake_ha.connected.clear()
    await _tick(eng, NEXT, 0, 0)
    fake_ha.unanswered_calendars.add(NORTH)
    _switch(eng, False)
    if not away:
        fake_ha.connected.set()
        _stale(eng)
    await _tick(eng, NEXT, 8, 0)
    assert _decision(eng, NEXT) is None
    fake_ha.connected.set()
    _switch(eng, None)
    await _read(eng, NEXT, 8, 30)
    assert _decision(eng, NEXT) == TAKEN and _marked(eng)


async def test_a_switch_made_and_taken_back_while_home_assistant_was_away_all_morning(eng, fake_ha):
    """Judged with the switch while the day was open, but the switch is gone: nobody could judge the day as it now is."""
    await _evening(eng, fake_ha, ON_IT, named=(IN,))
    fake_ha.connected.clear()
    for value, hh in ((False, 8), (None, 11)):
        _freeze(eng, _at(NEXT, hh, 0))
        _switch(eng, value)
        await _tick(eng, NEXT, hh, 0)
    await _tick(eng, NEXT, 12, 0)
    fake_ha.unanswered_calendars.add(NORTH)
    fake_ha.connected.set()
    await _read(eng, NEXT, 13)
    assert _decision(eng, NEXT) == TAKEN and _marked(eng)


# ---------------------------------------------------------------------------------------------------- a switch, and two calendars


async def _north_out(eng, fake_ha, *rules: TemplateRule, value: bool, **site) -> None:
    """The evening's first good read at 20:00; NORTH is out from 20:30, and "Group", which reads it, is then switched on or off."""
    _site(eng, *rules, named=(IN,), **site)
    await _tick(eng, DAY, 20, 0)
    await _out(eng, fake_ha, 20, 30)
    _switch(eng, value)


async def _south_out(eng, fake_ha) -> None:
    fake_ha.unanswered_calendars.add(SOUTH)
    await _read(eng, DAY, 23, 0)
    await _tick(eng, NEXT, 0, 0)


async def test_a_booking_read_on_one_calendar_while_a_switch_stands_for_the_other_is_kept(eng, fake_ha):
    await _north_out(eng, fake_ha, ON_IT, CHOIR, EVERY_DAY, value=False, decide_by="00:30")
    _booking(fake_ha, NEXT, "Rehearsal", SOUTH)
    await _read(eng, DAY, 21, 0)
    await _south_out(eng, fake_ha)
    assert _decision(eng, NEXT)[:2] == ["choir", "standard_day"] and _marked(eng)
    await _back(eng, fake_ha, NEXT, 0, 45)  # fixed, and right
    assert _decision(eng, NEXT)[:2] == ["choir", "standard_day"]
    assert (await eng.day_views(NEXT, NEXT))[0].calendar_says == ""


@pytest.mark.parametrize("value", [True, False], ids=["on", "off"])
async def test_a_booking_cancelled_on_one_calendar_while_a_switch_stands_for_the_other_stays_gone(eng, fake_ha, value):
    _booking(fake_ha, NEXT, "Rehearsal", SOUTH)
    await _north_out(eng, fake_ha, CHOIR, ON_IT, EVERY_DAY, value=value)
    assert _ahead(eng, NEXT)["rule_id"] == "choir"
    _cancel(fake_ha, "Rehearsal")
    await _read(eng, DAY, 21, 0)
    await _south_out(eng, fake_ha)
    assert _decision(eng, NEXT)[0] == ("group_in" if value else "every_day") and _marked(eng)


async def test_nor_does_it_come_back_when_the_switch_is_taken_back(eng, fake_ha):
    _booking(fake_ha, NEXT, "Rehearsal", SOUTH)
    await _north_out(eng, fake_ha, CHOIR, ON_IT, EVERY_DAY, value=False)
    _cancel(fake_ha, "Rehearsal")
    await _read(eng, DAY, 21, 0)
    fake_ha.unanswered_calendars.add(SOUTH)
    _switch(eng, None)
    await _south_out(eng, fake_ha)
    assert _decision(eng, NEXT) is None and _said(eng) == []


async def test_a_day_known_for_no_rule_is_not_once_a_booking_was_read(eng, fake_ha):
    """Known for no rule; with "Group" switched off, SOUTH shows a booking for "Choir". Then SOUTH is out too and the switch is
    taken back: "Guests", below, does not take the day as if "Choir" were known to have none."""
    await _north_out(eng, fake_ha, ON_IT, CHOIR, GUESTS, value=False)
    _booking(fake_ha, NEXT, "Rehearsal", SOUTH)
    await _read(eng, DAY, 21, 0)
    fake_ha.unanswered_calendars.add(SOUTH)
    _switch(eng, None)
    fake_ha.set("input_boolean.guests", "on")
    await _south_out(eng, fake_ha)
    assert _decision(eng, NEXT) is None


async def test_a_night_switched_on_with_its_calendar_never_read_stays_on(eng, fake_ha):
    fake_ha.unanswered_calendars.add(NORTH)
    await _north_out(eng, fake_ha, CHOIR, ON_IT, value=True)
    await _read(eng, DAY, 21, 0)
    await _south_out(eng, fake_ha)
    assert _decision(eng, NEXT) == TAKEN and _marked(eng)


async def test_a_booked_night_switched_off_stays_off_and_is_booked_again_once_taken_back(eng, fake_ha, store, tmp_path):
    """Both are known: the night with the switch, for while it stands, and the night before it, for when it goes. Across a restart."""
    _booking(fake_ha, NEXT, "Youth group")
    await _north_out(eng, fake_ha, CHOIR, ON_IT, EVERY_DAY, value=False)
    await _read(eng, DAY, 21, 0)
    fake_ha.unanswered_calendars.add(SOUTH)
    await _read(eng, DAY, 23, 0)
    assert _ahead(eng, NEXT)["reason"] == f"Every day · every day · {WORDS}"
    again = make_engine(store, fake_ha, tmp_path)
    await _tick(again, DAY, 23, 5)
    _switch(again, None)
    await _tick(again, DAY, 23, 10)
    assert _ahead(again, NEXT)["reason"] == f"Group in · calendar: Youth group · {WORDS}"
    await _tick(again, NEXT, 0, 0)
    assert _decision(again, NEXT) == TAKEN and _marked(again)


async def test_a_night_switched_on_that_nobody_could_judge_stays_on(eng, fake_ha, store, tmp_path):
    """Known for "Every day" before NORTH went out; "Group" switched on since. Cadence is stopped through the whole open time, and
    neither calendar answers when it is back."""
    await _north_out(eng, fake_ha, CHOIR, ON_IT, EVERY_DAY, value=True, decide_by="00:30")
    await _read(eng, DAY, 21, 0)
    fake_ha.unanswered_calendars.add(SOUTH)
    again = make_engine(store, fake_ha, tmp_path)
    await _tick(again, NEXT, 0, 45)
    assert _decision(again, NEXT) == TAKEN and _marked(again)


async def test_what_was_known_before_a_switch_goes_when_a_read_disproves_it(eng, fake_ha):
    """Known for "Every day"; "Group" is switched on, and SOUTH then shows a booking for "Choir" beneath it. With the switch taken
    back, the day is known for neither."""
    await _north_out(eng, fake_ha, ON_IT, CHOIR, EVERY_DAY, value=True)
    await _tick(eng, DAY, 20, 40)
    assert eng._known[NEXT.isoformat()]["before"] == {"rule": "every_day", "why": "every day", "on": DAY.isoformat()}
    _booking(fake_ha, NEXT, "Rehearsal", SOUTH)
    await _read(eng, DAY, 21, 0)
    assert "before" not in eng._known[NEXT.isoformat()]
    _switch(eng, None)
    await _south_out(eng, fake_ha)
    assert _decision(eng, NEXT) is None


async def test_what_was_known_before_one_switch_may_rest_on_another(eng, fake_ha):
    """"Quiet" is switched off for the night throughout, above the booked "Group in"; "Group" is switched off and back during the
    outage. The night is still what it was known to be with "Quiet" off."""
    quiet = NamedCondition(id="quiet", name="Quiet", conditions=[_weekdays(2)])
    rule = TemplateRule(id="quiet", name="Quiet", template_id="vacant", conditions=[_named("quiet")])
    _site(eng, rule, ON_IT, EVERY_DAY, named=(IN, quiet))
    _booking(fake_ha, NEXT, "Youth group")
    await _tick(eng, DAY, 20, 0)
    _switch(eng, False, "quiet")
    await _read(eng, DAY, 20, 10)
    await _out(eng, fake_ha, 20, 30)
    for value, hh in ((False, 21), (None, 22)):
        _switch(eng, value)
        await _tick(eng, DAY, hh, 0)
    assert _ahead(eng, NEXT)["reason"] == f"Group in · calendar: Youth group · {WORDS}"


async def test_what_rested_on_a_switch_taken_back_as_well_is_not_known(eng, fake_ha):
    """"Quiet" switched off while everything is read, "Group" during the outage; both are taken back. The night was known with "Quiet"
    off, not without."""
    quiet = NamedCondition(id="quiet", name="Quiet", by_hand=True)
    rule = TemplateRule(id="quiet", name="Quiet", template_id="vacant", conditions=[_named("quiet")])
    _booking(fake_ha, NEXT, "Youth group")
    _site(eng, rule, ON_IT, EVERY_DAY, named=(IN, quiet))
    await _tick(eng, DAY, 20, 0)
    _switch(eng, False, "quiet")
    await _read(eng, DAY, 20, 10)
    await _out(eng, fake_ha, 20, 30)
    for value, hh in ((False, 21), (None, 22)):
        _switch(eng, value)
        await _tick(eng, DAY, hh, 0)
    assert _ahead(eng, NEXT)["reason"].endswith(WORDS)
    _switch(eng, None, "quiet")
    await _tick(eng, DAY, 23, 0)
    assert _ahead(eng, NEXT)["reason"] == "Every day · every day"


@pytest.mark.parametrize("cancelled", [False, True], ids=["still booked", "cancelled meanwhile"])
async def test_two_switches_for_two_calendars_taken_back_one_after_the_other(eng, fake_ha, cancelled):
    """"Wedding" (a condition on SOUTH) stands above "Group in" (NORTH). NORTH goes out and "Group" is switched off, SOUTH goes out and
    "Wedding" is switched off; then both are taken back. NORTH answers for a moment in between. Each step finds what was known before
    it, unless that read has disproved it."""
    wed = NamedCondition(id="wed", name="Wedding", conditions=[_cal(calendars=(SOUTH,))])
    _booking(fake_ha, NEXT, "Youth group")
    await _north_out(eng, fake_ha, WEDDING.model_copy(update={"conditions": [_named("wed")]}), ON_IT, EVERY_DAY, value=False)
    _edit(eng, named_conditions=[IN, wed])
    await _read(eng, DAY, 21, 0)
    fake_ha.unanswered_calendars.add(SOUTH)
    await _read(eng, DAY, 21, 10)
    _switch(eng, False, "wed")
    await _tick(eng, DAY, 21, 20)
    if cancelled:
        _cancel(fake_ha, "Youth group")
    fake_ha.unanswered_calendars.discard(NORTH)
    await _read(eng, DAY, 21, 30)
    fake_ha.unanswered_calendars.add(NORTH)
    await _read(eng, DAY, 21, 40)
    _switch(eng, None, "wed")
    await _tick(eng, DAY, 21, 50)
    assert _ahead(eng, NEXT)["reason"] == f"Every day · every day · {WORDS}"
    _switch(eng, None)
    await _tick(eng, DAY, 22, 0)
    assert _ahead(eng, NEXT)["reason"] == ("Every day · every day" if cancelled else f"Group in · calendar: Youth group · {WORDS}")


async def test_two_switches_made_and_taken_back_during_the_outage_leave_a_booked_night(eng, fake_ha):
    """"Quiet" stands above and is read well: switching it changes nothing by itself, and loses nothing either."""
    quiet = NamedCondition(id="quiet", name="Quiet", by_hand=True)
    rule = TemplateRule(id="quiet", name="Quiet", template_id="vacant", conditions=[_named("quiet")])
    await _evening(eng, fake_ha, rule, ON_IT, EVERY_DAY, named=(IN, quiet))
    await _out(eng, fake_ha)
    for mm, value, cid in ((5, False, "group"), (10, False, "quiet"), (15, None, "quiet"), (20, None, "group")):
        _switch(eng, value, cid)
        await _tick(eng, DAY, 23, mm)
    assert _ahead(eng, NEXT)["reason"] == f"Group in · calendar: Youth group · {WORDS}"


@pytest.mark.parametrize("back_at", [11, 13])
async def test_a_switch_taken_back_after_decide_by_brings_no_old_answer_back(eng, fake_ha, back_at):
    """Home Assistant away over midnight, "Group" switched off for the booked day, NORTH still out when it is back at 08:00: judged
    with the switch while it was open, no rule takes the day. Taken back at 11:00 it is booked again; at 13:00 it is fixed."""
    await _evening(eng, fake_ha, ON_IT, named=(IN,))
    fake_ha.connected.clear()
    await _tick(eng, NEXT, 0, 0)
    _switch(eng, False)
    fake_ha.unanswered_calendars.add(NORTH)
    fake_ha.connected.set()
    for hh in (8, 10, 12)[: 2 if back_at == 11 else 3]:
        await _read(eng, NEXT, hh)
        assert _decision(eng, NEXT) is None
    _switch(eng, None)
    await _read(eng, NEXT, back_at)
    assert _decision(eng, NEXT) == (TAKEN if back_at == 11 else None)


@pytest.mark.parametrize("where", ["in a rule below", "in no rule", "in a paused rule"])
async def test_another_switch_taken_back_leaves_a_booked_night(eng, fake_ha, where):
    quiet = NamedCondition(id="quiet", name="Quiet", by_hand=True)
    rule = TemplateRule(id="quiet", name="Quiet", template_id="vacant", conditions=[_named("quiet")], enabled=where == "in a rule below")
    rules = {"in a rule below": (ON_IT, rule, EVERY_DAY), "in no rule": (ON_IT, EVERY_DAY), "in a paused rule": (rule, ON_IT, EVERY_DAY)}
    _site(eng, *rules[where], named=(IN, quiet))
    _booking(fake_ha, NEXT, "Youth group")
    await _tick(eng, DAY, 22, 40)
    _switch(eng, True, "quiet")
    await _tick(eng, DAY, 22, 50)
    await _out(eng, fake_ha)
    _switch(eng, None, "quiet")
    await _tick(eng, DAY, 23, 10)
    await _tick(eng, NEXT, 0, 0)
    assert _decision(eng, NEXT) == TAKEN and _marked(eng)


@pytest.mark.parametrize("value", [True, False], ids=["on", "off"])
async def test_a_switch_made_and_taken_back_during_the_outage_leaves_a_booked_night(eng, fake_ha, value):
    """While the switch stands the day is certain, but it says nothing new of the calendar: what was known before it is kept."""
    await _evening(eng, fake_ha, ON_IT, EVERY_DAY, named=(IN,))
    await _out(eng, fake_ha)
    _switch(eng, value)
    await _tick(eng, DAY, 23, 10)
    assert _ahead(eng, NEXT)["reason"] == ("Group in · switched on by hand" if value else "Every day · every day")
    _switch(eng, None)
    await _tick(eng, DAY, 23, 20)
    assert _ahead(eng, NEXT)["reason"] == f"Group in · calendar: Youth group · {WORDS}"
    await _tick(eng, NEXT, 0, 0)
    assert _decision(eng, NEXT) == TAKEN and _marked(eng)


@pytest.mark.parametrize("above", ["a sensor that does not answer", "a sensor that is off, and a calendar"])
async def test_a_day_judged_with_a_switch_while_it_was_open_is_known_as_judged(eng, fake_ha, above):
    """The evening before, "Choir" (SOUTH) had a booking; it is cancelled overnight, and read so with the day open. Above it stands
    a rule the calendar alone does not hold back: a condition whose sensor does not answer, switched off for the day; or one that
    fails on its own sensor while NORTH is out, beside another switch. SOUTH goes out at 11:00: no old booking comes back."""
    hosted = NamedCondition(id="hosted", name="Hosted", conditions=[_sensor("input_boolean.hosted")])
    conditions = [_named("hosted")] if above == "a sensor that does not answer" else [_sensor(), _cal()]
    first = TemplateRule(id="first", name="First", template_id="vacant", conditions=conditions)
    last = TemplateRule(id="last", name="Last", template_id="vacant", conditions=[_named("hosted")])
    _site(eng, first, CHOIR, last, named=(hosted,))
    _booking(fake_ha, NEXT, "Rehearsal", SOUTH)
    await _tick(eng, DAY, 22, 50)
    assert eng._known[NEXT.isoformat()]["rule"] == "choir"
    _switch(eng, False, "hosted")
    _cancel(fake_ha, "Rehearsal")
    if above != "a sensor that does not answer":
        fake_ha.unanswered_calendars.add(NORTH)
    await _read(eng, NEXT, 0, 5)
    assert eng._known[NEXT.isoformat()] == {"rule": None, "why": "", "on": NEXT.isoformat(), "hand": {"hosted": False}}
    fake_ha.unanswered_calendars.add(SOUTH)
    for hh in (11, 12):
        await _read(eng, NEXT, hh)
        assert _decision(eng, NEXT) is None


# ---------------------------------------------------------------------------------------------------- when nothing is known


async def test_a_day_never_read_is_as_before(eng, fake_ha, store):
    _site(eng, GROUP_RULE, EVERY_DAY)
    _booking(fake_ha, DAY, "Youth group", days=2)
    fake_ha.unanswered_calendars.add(NORTH)
    await _tick(eng, DAY, 22, 50)
    assert _ahead(eng, NEXT)["reason"] == "Every day · every day"
    for hh in (0, 11, 12):
        await _tick(eng, NEXT, hh, 0)
        assert eng.plan(NEXT) is None and eng.last_status.template_kind == "default"
    assert _said(eng) == [] and store.get("runtime", "last_known") is None


@pytest.mark.parametrize("edit", ["paused", "removed", "over"])
async def test_a_rule_paused_during_the_outage_is_not_brought_back(eng, fake_ha, edit):
    """Nor one removed, nor one that no longer covers the date. "Wedding" above it cannot be told, so the day waits, as before."""
    await _evening(eng, fake_ha, WEDDING, GROUP_RULE, EVERY_DAY)
    await _out(eng, fake_ha)
    assert _ahead(eng, NEXT)["rule_id"] == "group_in"
    over = GROUP_RULE.model_copy(update={"valid_until": DAY.isoformat()} if edit == "over" else {"enabled": False})
    _edit(eng, rules=[WEDDING, *([] if edit == "removed" else [over]), EVERY_DAY])
    await _tick(eng, DAY, 23, 30)
    assert _ahead(eng, NEXT)["reason"] == "Every day · every day"
    await _tick(eng, NEXT, 0, 0)
    assert eng.plan(NEXT) is None and eng.last_status.template_kind == "default"
    await _tick(eng, NEXT, 12, 0)
    assert eng.plan(NEXT) is None and len(_said(eng)) == 1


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
    """SOUTH answers, and shows a booking for "Choir" while NORTH is out. "Choir" stands above the rule the day was known for: it
    takes the day, though "Wedding" above it cannot be told, and says so. With nothing above it to be told, it is certain."""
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


async def test_a_booking_seen_on_a_day_known_for_no_rule_takes_it(eng, fake_ha):
    """Known: no rule takes the day, so none above "Choir" did either."""
    _site(eng, WEDDING, CHOIR)
    await _tick(eng, DAY, 22, 50)
    await _out(eng, fake_ha)
    _booking(fake_ha, NEXT, "Rehearsal", SOUTH)
    await _read(eng, NEXT, 0, 0)
    assert _decision(eng, NEXT)[:2] == ["choir", "standard_day"] and _marked(eng)


async def test_a_reset_during_the_outage_is_as_before(eng, fake_ha):
    """The Planner's Reset drops the decision and what was known of today: the default until the calendar answers."""
    await _evening(eng, fake_ha)
    await _out(eng, fake_ha)
    await _tick(eng, NEXT, 0, 0)
    eng.reset_day(NEXT)
    for mm in (10, 20):
        await _tick(eng, NEXT, 8, mm)
        assert _decision(eng, NEXT) is None and eng.last_status.template_kind == "default"
    await _back(eng, fake_ha, NEXT, 9)
    assert _decision(eng, NEXT)[:2] == ["group_in", "standard_day"] and not _marked(eng) and _said(eng)[2:] == [TAKES]


async def test_a_reset_before_the_day_is_taken_drops_what_was_known_too(eng, fake_ha):
    """While Home Assistant is away the open day waits, with nothing stored for it: a Reset still means what it says."""
    await _evening(eng, fake_ha)
    fake_ha.connected.clear()
    await _read(eng, NEXT, 0, 0)
    assert eng.plan(NEXT) is None and eng.reset_day(NEXT) is None
    fake_ha.connected.set()
    fake_ha.unanswered_calendars.add(NORTH)
    await _tick(eng, NEXT, 0, 20)
    assert _decision(eng, NEXT) is None
    await _tick(eng, NEXT, 12, 0)
    assert _decision(eng, NEXT) is None and len(_said(eng)) == 1


@pytest.mark.parametrize("back_at", [8, 13])
async def test_a_day_planned_by_hand_and_put_back_during_the_outage_is_as_before(eng, fake_ha, back_at):
    """The evening before, a template is chosen for the next day; the day begins with it. Put back to automatic while the day is
    open, or after "decide by": the default, as before."""
    await _evening(eng, fake_ha)
    await _out(eng, fake_ha)
    await eng.swap_template({"template_id": "standard_day", "date": NEXT.isoformat()}, source="the app")
    await _tick(eng, NEXT, 0, 0)
    assert eng.last_status.template_kind == "custom"
    _freeze(eng, _at(NEXT, back_at, 0))
    await eng.swap_template({"template_id": "default"}, source="the app")
    assert _decision(eng, NEXT) is None and eng.last_status.template_id == "vacant"
    await _tick(eng, NEXT, back_at, 10)
    assert _decision(eng, NEXT) is None and len(_said(eng)) == 1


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
    assert _ahead(eng, NEXT)["reason"] == "Every day · every day"  # seen from the day after, a day gone by: as before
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


async def test_nothing_is_kept_for_rules_that_read_no_calendar(eng, fake_ha, store):
    """Dates, and a condition by hand with no words, on a site whose calendars are read and then are not."""
    hand = NamedCondition(id="hand", name="Group in", by_hand=True)
    group = TemplateRule(id="group", name="Group", template_id="standard_day", conditions=[_named("hand")])
    _site(eng, group, WEEKDAYS, named=(hand,))
    for hh in range(0, 24, 3):
        await _read(eng, DAY, hh)
    fake_ha.unanswered_calendars.add(NORTH)
    for hh in (0, 12, 15):
        await _read(eng, NEXT, hh)
    assert _decision(eng, NEXT)[:2] == ["weekdays", "vacant"] and not _marked(eng)
    await _read(eng, date(2026, 9, 26), 9)  # a Saturday: no rule takes it
    assert store.get("runtime", "last_known") is None and eng._known == {}


async def test_the_record_is_written_only_when_it_changes_and_each_storyline_has_its_own(store, fake_ha, tmp_path, monkeypatch):
    site = two._two(store, fake_ha, tmp_path)
    main, ext = site.main, site.engine("exterior")
    _booking(fake_ha, NEXT, "Youth group")
    puts: list = []
    put = store.put
    monkeypatch.setattr(store, "put", lambda kind, key, body: (puts.append((kind, key)), put(kind, key, body))[1])

    def written() -> list:
        out = [kind for kind, key in puts if key == "last_known"]
        puts.clear()
        return out

    for e in (main, ext):
        await _tick(e, DAY, 0, 5)
    assert written() == ["runtime", "runtime:exterior"]
    kept = store.get("runtime", "last_known")
    assert kept[NEXT.isoformat()] == {"rule": "group", "why": "calendar: Youth group", "on": DAY.isoformat()}
    assert kept[AFTER.isoformat()] == {"rule": "weekdays", "why": "Thursday", "on": DAY.isoformat()}
    assert kept["2026-09-26"] == {"rule": None, "why": "", "on": DAY.isoformat()}
    assert len(kept) == 28 and DAY.isoformat() not in kept  # (a rule has taken today)
    assert store.get("runtime:exterior", "last_known")[NEXT.isoformat()]["rule"] == "x_group"
    for e in (main, ext):
        for hh in (3, 9, 15):
            await _read(e, DAY, hh)
    assert written() == []
    _cancel(fake_ha, "Youth group")
    await _read(main, DAY, 16)
    assert written() == ["runtime"] and store.get("runtime", "last_known")[NEXT.isoformat()]["rule"] == "weekdays"
    fake_ha.unanswered_calendars.add(NORTH)
    for hh in (17, 20):
        await _read(main, DAY, hh)
    assert written() == []  # nothing new is known
    await _read(main, NEXT, 0, 0)
    assert min(store.get("runtime", "last_known")) == AFTER.isoformat() and written() == ["runtime"]


async def test_a_day_judged_while_open_is_known_for_no_rule(eng, fake_ha, store):
    _site(eng, GROUP_RULE)
    await _tick(eng, DAY, 0, 5)
    assert store.get("runtime", "last_known")[DAY.isoformat()] == {"rule": None, "why": "", "on": DAY.isoformat()}
    await _tick(eng, NEXT, 0, 5)
    kept = store.get("runtime", "last_known")
    assert DAY.isoformat() not in kept and kept[NEXT.isoformat()]["on"] == NEXT.isoformat() and len(kept) == 29


async def test_a_day_a_switch_gives_to_a_rule_after_decide_by_is_known_for_nothing_else(eng, fake_ha, store):
    group = NamedCondition(id="group", name="Group", conditions=[_cal()])
    _site(eng, GROUP_RULE.model_copy(update={"conditions": [_named("group")]}), named=(group,))
    await _tick(eng, DAY, 0, 5)
    assert eng.switch_condition("group", DAY, True)[0]
    await _tick(eng, DAY, 13, 0)
    await _tick(eng, DAY, 13, 1)
    assert _decision(eng, DAY)[:2] == ["group_in", "standard_day"] and DAY.isoformat() not in store.get("runtime", "last_known")


async def test_nothing_is_kept_or_dropped_before_the_building_is_placed(store, fake_ha, tmp_path):
    load_seed(store, "starter")
    fake_ha.config["time_zone"] = "Etc/GMT+7"
    eng = make_engine(store, fake_ha, tmp_path, connect=False)
    _site(eng, GROUP_RULE, EVERY_DAY)
    await _tick(eng, DAY, 0, 5)
    assert eng._known == {} and store.get("runtime", "last_known") is None
    eng._known = {DAY.isoformat(): GOOD}  # kept before a restart that lost the place: the date may not be the building's yet
    await _tick(eng, NEXT, 1, 0)
    assert eng._known == {DAY.isoformat(): GOOD} and _decision(eng, NEXT) is None


GOOD = {"rule": "group_in", "why": "calendar: Youth group", "on": "2026-09-22"}


@pytest.mark.parametrize(
    "kept",
    [
        "text",
        ["2026-09-23"],
        {"2026-09-23": "group_in"},
        {"2026-09-23": {**GOOD, "rule": 5}},
        {"2026-09-23": {"why": "", "on": "2026-09-22"}},
        {"2026-09-23": {**GOOD, "why": None}},
        {"2026-09-23": {"rule": "group_in", "why": ""}},
        {"2026-09-23": {**GOOD, "on": "yesterday"}},
        {"2026-09-23": {**GOOD, "hand": ["group"]}},
        {"2026-09-23": {**GOOD, "hand": {"group": "on"}}},
        {"2026-09-23": {**GOOD, "hand": {"group": True}, "before": {**GOOD, "on": None}}},
        {"tomorrow": GOOD},
        {"20260923": GOOD},
    ],
)
def test_a_record_that_does_not_read_is_left_out(eng, store, fake_ha, tmp_path, kept):
    store.put("runtime", "last_known", kept)
    assert make_engine(store, fake_ha, tmp_path)._known == {}
    if isinstance(kept, dict):
        both = {**GOOD, "hand": {"group": False}, "before": {**GOOD, "hand": {"quiet": True}}}
        good = {"2026-09-24": {**GOOD, "rule": None}, "2026-09-25": {**GOOD, "hand": {"group": False}}, "2026-09-26": both}
        store.put("runtime", "last_known", {**kept, **good})
        assert make_engine(store, fake_ha, tmp_path)._known == good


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
