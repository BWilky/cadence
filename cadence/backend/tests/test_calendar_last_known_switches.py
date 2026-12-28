"""A day whose calendar cannot be read, a condition switched in the app, and two calendars of which one or both are out.

What is kept is what each calendar last said, never what the rules made of it (`test_calendar_last_known.py`): a switch counts as
it stands when the day is judged, and what one calendar says while the other is out counts too.

As there: "Group in" (any event on NORTH, here through the condition "Group"), "Choir" (any event on SOUTH) and "Every day", the
default Vacant."""

from __future__ import annotations

import pytest

from cadence.models import NamedCondition, TemplateRule
from cadence.seed import load_seed

from .conftest import make_engine
from .test_calendar_last_known import (
    CHOIR,
    GROUP_RULE,
    IN,
    NEXT,
    ON_IT,
    TAKEN,
    WEDDING,
    WORDS,
    _ahead,
    _back,
    _edit,
    _evening,
    _marked,
    _out,
    _read,
    _switch,
)
from .test_engine import _freeze
from .test_rejudge import (
    DAY,
    EVERY_DAY,
    GUESTS,
    NORTH,
    SOUTH,
    _at,
    _booking,
    _cal,
    _cancel,
    _decision,
    _named,
    _said,
    _sensor,
    _site,
    _stale,
    _tick,
    _weekdays,
)


@pytest.fixture
def eng(store, fake_ha, tmp_path):
    load_seed(store, "starter")
    fake_ha.config["time_zone"] = "Etc/GMT+7"
    return make_engine(store, fake_ha, tmp_path)


# ---------------------------------------------------------------------------------------------------- switched in the app


@pytest.mark.parametrize("value", [True, False], ids=["on", "off"])
async def test_a_switch_taken_back_during_the_outage_no_longer_decides_the_day(eng, fake_ha, value):
    """"Group" switched on for a day with no booking, or off for a booked one, while the calendar is read; the calendar goes out and
    the switch is taken back. The day goes by what the calendar last said: the booked night is booked."""
    _site(eng, ON_IT, EVERY_DAY, named=(IN,))
    if not value:
        _booking(fake_ha, NEXT, "Youth group")
    await _tick(eng, DAY, 22, 40)
    _switch(eng, value)
    await _read(eng, DAY, 22, 50)
    assert _ahead(eng, NEXT)["rule_id"] == ("group_in" if value else "every_day")
    await _out(eng, fake_ha)
    _switch(eng, None)
    await _tick(eng, DAY, 23, 10)
    now = "every_day" if value else "group_in"
    assert _ahead(eng, NEXT)["rule_id"] == now and _ahead(eng, NEXT)["reason"].endswith(WORDS)
    await _tick(eng, NEXT, 0, 0)
    assert _decision(eng, NEXT)[0] == now and _marked(eng)
    await _back(eng, fake_ha, NEXT, 0, 45)
    assert _decision(eng, NEXT)[0] == now and not _marked(eng) and len(_said(eng)) == 1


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


async def test_a_switch_that_still_stands_counts_while_a_calendar_above_is_out(eng, fake_ha):
    """"Choir" stands above, and SOUTH goes out; "Group" is still switched on for the day. "Choir" is told by what SOUTH last said,
    "Group" by its switch. "Quiet", switched on during the outage, is in no rule."""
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
async def test_a_switch_counts_as_it_stands_during_the_outage(eng, fake_ha, value):
    """"Group" was switched off for the day while everything was read. Taken back, the booking read on SOUTH since takes the day;
    switched on, "Group in" does."""
    rules = (ON_IT, CHOIR, EVERY_DAY) if value is None else (WEDDING, ON_IT, EVERY_DAY)
    _site(eng, *rules, named=(IN,))
    await _tick(eng, DAY, 22, 40)
    _switch(eng, False)
    await _tick(eng, DAY, 22, 50)
    await _out(eng, fake_ha)
    _switch(eng, value)
    _booking(fake_ha, NEXT, "Rehearsal", SOUTH)
    await _read(eng, NEXT, 0, 0)
    assert _decision(eng, NEXT)[0] == ("choir" if value is None else "group_in") and _marked(eng)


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
    """The switch alone made the day certain while no calendar could be read: that is no judging of the day."""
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


@pytest.mark.parametrize("what", ["made", "cancelled"])
async def test_what_one_calendar_says_while_the_other_is_out_is_kept(eng, fake_ha, what):
    """No switch at all: NORTH goes out, SOUTH is read once more with a booking made or cancelled, then SOUTH goes out too."""
    if what == "cancelled":
        _booking(fake_ha, NEXT, "Rehearsal", SOUTH)
    _site(eng, GROUP_RULE, CHOIR, EVERY_DAY)
    await _tick(eng, DAY, 20, 0)
    await _out(eng, fake_ha, 20, 30)
    if what == "cancelled":
        _cancel(fake_ha, "Rehearsal")
    else:
        _booking(fake_ha, NEXT, "Rehearsal", SOUTH)
    await _read(eng, DAY, 21, 0)
    await _south_out(eng, fake_ha)
    assert _decision(eng, NEXT)[0] == ("choir" if what == "made" else "every_day") and _marked(eng)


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
    assert _decision(eng, NEXT)[0] == "every_day" and _marked(eng)


async def test_a_booking_read_while_a_switch_stood_takes_the_day_once_it_is_taken_back(eng, fake_ha):
    """With "Group" switched off, SOUTH shows a booking for "Choir". Then SOUTH is out too and the switch is taken back: "Choir"
    takes the day, not "Guests" below it, whose sensor is on."""
    await _north_out(eng, fake_ha, ON_IT, CHOIR, GUESTS, value=False)
    _booking(fake_ha, NEXT, "Rehearsal", SOUTH)
    await _read(eng, DAY, 21, 0)
    fake_ha.unanswered_calendars.add(SOUTH)
    _switch(eng, None)
    fake_ha.set("input_boolean.guests", "on")
    await _south_out(eng, fake_ha)
    assert _decision(eng, NEXT)[:2] == ["choir", "standard_day"] and _marked(eng)


async def test_a_night_switched_on_with_its_calendar_never_read_stays_on(eng, fake_ha):
    fake_ha.unanswered_calendars.add(NORTH)
    await _north_out(eng, fake_ha, CHOIR, ON_IT, value=True)
    await _read(eng, DAY, 21, 0)
    await _south_out(eng, fake_ha)
    assert _decision(eng, NEXT) == TAKEN and _marked(eng)


async def test_a_booked_night_switched_off_stays_off_and_is_booked_again_once_taken_back(eng, fake_ha):
    _booking(fake_ha, NEXT, "Youth group")
    await _north_out(eng, fake_ha, CHOIR, ON_IT, EVERY_DAY, value=False)
    await _read(eng, DAY, 21, 0)
    fake_ha.unanswered_calendars.add(SOUTH)
    await _read(eng, DAY, 23, 0)
    assert _ahead(eng, NEXT)["reason"] == f"Every day · every day · {WORDS}"
    _switch(eng, None)
    await _tick(eng, DAY, 23, 10)
    assert _ahead(eng, NEXT)["reason"] == f"Group in · calendar: Youth group · {WORDS}"
    await _tick(eng, NEXT, 0, 0)
    assert _decision(eng, NEXT) == TAKEN and _marked(eng)


async def test_a_night_switched_on_that_nobody_could_judge_stays_on(eng, fake_ha):
    """Nothing booked before NORTH went out; "Group" switched on since. Home Assistant is away through the whole open time, and
    neither calendar answers when it is back."""
    await _north_out(eng, fake_ha, CHOIR, ON_IT, EVERY_DAY, value=True, decide_by="00:30")
    await _read(eng, DAY, 21, 0)
    fake_ha.connected.clear()
    await _read(eng, NEXT, 0, 0)
    fake_ha.unanswered_calendars.add(SOUTH)
    fake_ha.connected.set()
    await _tick(eng, NEXT, 0, 45)
    assert _decision(eng, NEXT) == TAKEN and _marked(eng)


async def test_one_switch_taken_back_and_another_that_stands(eng, fake_ha):
    """"Quiet" is switched off for the night throughout, above the booked "Group in"; "Group" is switched off and back during the
    outage."""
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


async def test_two_switches_taken_back_leave_what_the_calendar_last_said(eng, fake_ha):
    """"Quiet" switched off while everything is read, "Group" during the outage; both are taken back."""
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
    assert _ahead(eng, NEXT)["reason"] == f"Group in · calendar: Youth group · {WORDS}"


@pytest.mark.parametrize("cancelled", [False, True], ids=["still booked", "cancelled meanwhile"])
async def test_two_switches_for_two_calendars_taken_back_one_after_the_other(eng, fake_ha, cancelled):
    """"Wedding" (a condition on SOUTH) stands above "Group in" (NORTH). NORTH goes out and "Group" is switched off, SOUTH goes out and
    "Wedding" is switched off; then both are taken back. NORTH answers for a moment in between, and that is what counts."""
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
    assert _ahead(eng, NEXT)["reason"] == ("Every day · every day" if cancelled else "Group in · calendar: Youth group") + f" · {WORDS}"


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
    """While the switch stands the day is certain; taken back, it goes by what the calendar last said."""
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
async def test_a_booking_cancelled_and_read_so_in_the_morning_does_not_come_back(eng, fake_ha, above):
    """The evening before, "Choir" (SOUTH) had a booking; it is cancelled overnight, and read so with the day open. Above it stands
    a rule that no calendar holds back: a condition whose sensor does not answer, switched off for the day; or one that fails on its
    own sensor while NORTH is out, and the day waits for "Hosted" alone. SOUTH goes out at 11:00: no old booking comes back. It answers
    at 12:00 with a new one: the day was judged while it was open, and is fixed."""
    hosted = NamedCondition(id="hosted", name="Hosted", conditions=[_sensor("input_boolean.hosted")])
    conditions = [_named("hosted")] if above == "a sensor that does not answer" else [_sensor(), _cal()]
    first = TemplateRule(id="first", name="First", template_id="vacant", conditions=conditions)
    last = TemplateRule(id="last", name="Last", template_id="vacant", conditions=[_named("hosted")])
    _site(eng, first, CHOIR, last, named=(hosted,))
    _booking(fake_ha, NEXT, "Rehearsal", SOUTH)
    await _tick(eng, DAY, 22, 50)
    assert _ahead(eng, NEXT)["rule_id"] == "choir"
    _cancel(fake_ha, "Rehearsal")
    if above == "a sensor that does not answer":
        _switch(eng, False, "hosted")
    else:
        fake_ha.unanswered_calendars.add(NORTH)
    await _read(eng, NEXT, 0, 5)
    fake_ha.unanswered_calendars.add(SOUTH)
    await _read(eng, NEXT, 11)
    assert _decision(eng, NEXT) is None
    fake_ha.unanswered_calendars.discard(SOUTH)
    _booking(fake_ha, NEXT, "Rehearsal", SOUTH)
    await _read(eng, NEXT, 12)
    assert _decision(eng, NEXT) is None
