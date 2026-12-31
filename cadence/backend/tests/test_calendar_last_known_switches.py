"""A day whose calendar cannot be read, a condition switched in the app, and two calendars of which one or both are out.

What is kept is what each calendar last said, never what the rules made of it (`test_calendar_last_known.py`): a switch counts as
it stands when the day is judged, and what one calendar says while the other is out counts too.

As there: "Group in" (any event on NORTH, here through the condition "Group"), "Choir" (any event on SOUTH) and "Every day", the
default Vacant."""

from __future__ import annotations

import pytest

from cadence.models import NamedCondition, TemplateRule
from cadence.seed import load_seed
from cadence.services import day_views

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
    assert (await day_views.day_views(eng, NEXT, NEXT))[0].calendar_says == ""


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


# ---------------------------------------------------------------------------------------------------- a day a rule already has

MOVIE = NamedCondition(id="movie", name="Movie", by_hand=True)
BY_MOVIE = TemplateRule(id="movie", name="Movie", template_id="standard_day", conditions=[_named("movie")])


async def _taken(eng, fake_ha, *rules: TemplateRule, **site) -> None:
    """Everything is read on DAY at 22:50, NORTH is out from 23:00, and NEXT is taken at 00:00 as last known."""
    _site(eng, *rules, **site)
    await _tick(eng, DAY, 22, 50)
    await _out(eng, fake_ha)
    await _tick(eng, NEXT, 0, 0)
    assert _marked(eng)


@pytest.mark.parametrize("what", ["made", "cancelled"])
async def test_what_the_calendar_that_answers_says_on_the_day_counts_while_the_other_is_out(eng, fake_ha, what):
    """"Wedding" (NORTH, out) stands above "Choir" (SOUTH, which answers): a booking for "Choir" made or cancelled by 08:00 replaces
    the decision, and is what the day is fixed on at 12:00. "Wedding" is told by what NORTH last said, so the day says so."""
    if what == "cancelled":
        _booking(fake_ha, NEXT, "Rehearsal", SOUTH)
    await _taken(eng, fake_ha, WEDDING, CHOIR, EVERY_DAY)
    assert _decision(eng, NEXT)[0] == ("every_day" if what == "made" else "choir")
    if what == "made":
        _booking(fake_ha, NEXT, "Rehearsal", SOUTH)
        now, line = "choir", "now 'Standard day' (Choir), was 'Vacant' (Every day): calendar: Rehearsal, from the next chapter"
    else:
        _cancel(fake_ha, "Rehearsal")
        now, line = "every_day", "now 'Vacant' (Every day), was 'Standard day' (Choir): every day, at once"
    for hh in (8, 9, 12):
        await _read(eng, NEXT, hh)
        assert _decision(eng, NEXT)[0] == now and _marked(eng)
        assert _said(eng)[1:] == [f"2026-09-23: {line}, {WORDS}"]
    assert eng.last_status.template_reason.endswith(WORDS)


async def test_a_day_whose_booking_is_cancelled_while_the_other_calendar_is_out_goes_to_the_default(eng, fake_ha):
    _booking(fake_ha, NEXT, "Rehearsal", SOUTH)
    await _taken(eng, fake_ha, WEDDING, CHOIR)
    _cancel(fake_ha, "Rehearsal")
    for hh in (8, 9, 13):
        await _read(eng, NEXT, hh)
        assert _decision(eng, NEXT) is None and eng.last_status.template_kind == "default"
    assert _said(eng)[1:] == [f"2026-09-23: now 'Vacant' (the default), was 'Standard day' (Choir): no matching event, at once, {WORDS}"]


async def test_a_day_whose_booking_is_cancelled_while_the_other_calendar_is_out_goes_to_a_sensor_below(eng, fake_ha):
    _booking(fake_ha, NEXT, "Rehearsal", SOUTH)
    await _taken(eng, fake_ha, WEDDING, CHOIR, GUESTS, EVERY_DAY)
    fake_ha.set("input_boolean.guests", "on")
    _cancel(fake_ha, "Rehearsal")
    await _read(eng, NEXT, 8)
    assert _decision(eng, NEXT) == ["guests", "standard_day", False, {}] and _marked(eng)


@pytest.mark.parametrize("above", ["an event", "a pick", "an event, and a sensor below"])
async def test_a_switch_on_a_day_a_rule_has_counts_at_once_while_a_calendar_above_is_out(eng, fake_ha, above):
    """The day is taken by "Every day" on a good read. NORTH, which the rule at the top reads, goes out; "Movie" is switched on in the
    app, and off again: each changes the day on the next tick, as last known, also a day that is settled because a sensor was read
    for it. NORTH answers, and that is certain."""
    words = NamedCondition(id="words", name="Words", by_hand=True, on_words=["Occupied"])
    top = WEDDING.model_copy(update={"conditions": [_named("words")]}) if above == "a pick" else WEDDING
    sensor = [GUESTS] if above == "an event, and a sensor below" else []
    _site(eng, top, BY_MOVIE, *sensor, EVERY_DAY, named=(words, MOVIE))
    await _tick(eng, NEXT, 0, 5)
    await _out(eng, fake_ha, 9, day=NEXT)
    assert _decision(eng, NEXT)[0] == "every_day" and not _marked(eng)
    _switch(eng, True, "movie")
    await _tick(eng, NEXT, 9, 10)
    assert _decision(eng, NEXT)[:2] == ["movie", "standard_day"] and _marked(eng)
    line = "2026-09-23: now 'Standard day' (Movie), was 'Vacant' (Every day): switched on by hand, from the next chapter"
    assert _said(eng)[1:] == [f"{line}, {WORDS}"]
    _switch(eng, None, "movie")
    await _tick(eng, NEXT, 9, 20)
    assert _decision(eng, NEXT)[:2] == ["every_day", "vacant"] and _marked(eng) and len(_said(eng)) == 3
    await _back(eng, fake_ha, NEXT, 9, 45)
    assert _decision(eng, NEXT)[:2] == ["every_day", "vacant"] and not _marked(eng) and len(_said(eng)) == 3


@pytest.mark.parametrize("restart", [False, True], ids=["running", "after a restart"])
@pytest.mark.parametrize("out", ["one", "all"])
async def test_an_edit_to_the_rules_counts_on_a_day_a_rule_has_while_the_calendars_are_out(eng, fake_ha, store, tmp_path, out, restart):
    """"Wednesday", put above "Every day" at 09:20, replaces it on the next tick, whether one calendar is out or no call is answered; and
    nothing is judged again for it on the ticks after."""
    _site(eng, EVERY_DAY)
    await _tick(eng, NEXT, 0, 5)
    if out == "all":
        fake_ha.failing[("calendar", "get_events")] = "no answer"
    await _out(eng, fake_ha, 9, day=NEXT)
    if restart:
        eng = make_engine(store, fake_ha, tmp_path)
        await _tick(eng, NEXT, 9, 10)
    said = len(_said(eng))
    _edit(eng, rules=[TemplateRule(id="wed", name="Wednesday", template_id="standard_day", conditions=[_weekdays(2)]), EVERY_DAY])
    for mm in (20, 21, 40):
        await _tick(eng, NEXT, 9, mm)
        assert _decision(eng, NEXT) == ["wed", "standard_day", True, {}] and not _marked(eng)
        assert _said(eng)[said:] == ["2026-09-23: now 'Standard day' (Wednesday), was 'Vacant' (Every day): Wednesday, from the next chapter"]


async def test_a_rule_paused_while_no_calendar_answers_loses_the_day_it_has(eng, fake_ha):
    """"Group in" has the day as last known; with it paused, what the calendars last said gives the day to "Choir"."""
    _booking(fake_ha, NEXT, "Youth group")
    _booking(fake_ha, NEXT, "Rehearsal", SOUTH)
    await _taken(eng, fake_ha, GROUP_RULE, CHOIR, EVERY_DAY)
    fake_ha.failing[("calendar", "get_events")] = "no answer"
    await _read(eng, NEXT, 9)
    assert _decision(eng, NEXT) == TAKEN and _marked(eng)
    _edit(eng, rules=[GROUP_RULE.model_copy(update={"enabled": False}), CHOIR, EVERY_DAY])
    await _tick(eng, NEXT, 9, 1)
    assert _decision(eng, NEXT)[:2] == ["choir", "standard_day"] and _marked(eng) and len(_said(eng)) == 2


async def test_a_switch_that_changes_nothing_lets_nothing_else_in_while_its_calendar_is_out(eng, fake_ha):
    """"Guests" took the day on its sensor, and is settled; the sensor is off by now. NORTH is out, with nothing booked when it last
    answered: "Group" switched off is what it was, so the day stays."""
    _site(eng, ON_IT, GUESTS, EVERY_DAY, named=(IN,))
    fake_ha.set("input_boolean.guests", "on")
    await _tick(eng, NEXT, 0, 5)
    await _out(eng, fake_ha, 8, day=NEXT)
    fake_ha.set("input_boolean.guests", "off")
    _switch(eng, False)
    await _tick(eng, NEXT, 8, 10)
    assert _decision(eng, NEXT) == ["guests", "standard_day", False, {}] and len(_said(eng)) == 1


async def test_the_mark_stays_until_the_calendar_that_was_out_answers(eng, fake_ha):
    """Judged again on what NORTH last said, the same rule wins: by a new read of SOUTH, and by a switch of a condition below it."""
    _booking(fake_ha, NEXT, "Youth group")
    await _taken(eng, fake_ha, GROUP_RULE, BY_MOVIE, EVERY_DAY, named=(MOVIE,))
    await _read(eng, NEXT, 8)
    assert _decision(eng, NEXT) == TAKEN and _marked(eng)
    _switch(eng, True, "movie")
    await _tick(eng, NEXT, 8, 10)
    assert _decision(eng, NEXT) == TAKEN and _marked(eng) and len(_said(eng)) == 1
    await _back(eng, fake_ha, NEXT, 9)
    assert _decision(eng, NEXT) == TAKEN and not _marked(eng) and len(_said(eng)) == 1


async def test_a_fixed_day_keeps_its_mark_when_a_switch_changes_nothing(eng, fake_ha):
    _booking(fake_ha, NEXT, "Youth group")
    await _taken(eng, fake_ha, GROUP_RULE, BY_MOVIE, EVERY_DAY, named=(MOVIE,))
    await _back(eng, fake_ha, NEXT, 13)
    _switch(eng, True, "movie")
    await _tick(eng, NEXT, 13, 10)
    assert _decision(eng, NEXT) == TAKEN and _marked(eng) and len(_said(eng)) == 1


async def test_a_switch_that_keeps_a_new_booking_out_leaves_the_day_and_its_mark(eng, fake_ha):
    """"Choir" now asks for no "Movie" as well. Its booking is read on the tick that finds "Movie" switched on: without the switch the
    day would change, with it "Every day" goes on, still as last known."""
    choir = CHOIR.model_copy(update={"conditions": [*CHOIR.conditions, _named("movie", negate=True)]})
    await _taken(eng, fake_ha, WEDDING, choir, EVERY_DAY, named=(MOVIE,))
    _booking(fake_ha, NEXT, "Rehearsal", SOUTH)
    _switch(eng, True, "movie")
    await _read(eng, NEXT, 8)
    assert _decision(eng, NEXT)[0] == "every_day" and _marked(eng) and len(_said(eng)) == 1


async def test_a_last_known_day_a_sensor_gave_does_not_follow_the_sensor_during_the_outage(eng, fake_ha):
    """A decision that read a sensor is settled; made as last known, it is judged once more when NORTH answers, not at every read of
    SOUTH in between."""
    _site(eng, WEDDING, GUESTS, EVERY_DAY)
    await _tick(eng, DAY, 22, 50)
    await _out(eng, fake_ha)
    fake_ha.set("input_boolean.guests", "on")
    await _tick(eng, NEXT, 0, 0)
    assert _decision(eng, NEXT)[:3] == ["guests", "standard_day", False] and _marked(eng)
    fake_ha.set("input_boolean.guests", "off")
    for hh in (8, 9):
        await _read(eng, NEXT, hh)
        assert _decision(eng, NEXT)[0] == "guests" and _marked(eng) and len(_said(eng)) == 1
    await _back(eng, fake_ha, NEXT, 10)
    assert _decision(eng, NEXT)[0] == "every_day" and not _marked(eng)


async def test_a_switch_judged_on_an_undecided_day_lets_nothing_in_once_the_day_is_fixed(eng, fake_ha):
    """"Movie" and a booking on NORTH together make a rule. Switched on at 09:00, with NORTH out and nothing booked when it last
    answered, no rule takes the day: the switch is judged. NORTH answers at 13:00 with a booking made since: too late, as any is."""
    both = BY_MOVIE.model_copy(update={"conditions": [_named("movie"), _cal()]})
    _site(eng, both, named=(MOVIE,))
    await _tick(eng, DAY, 22, 50)
    await _out(eng, fake_ha)
    await _tick(eng, NEXT, 0, 0)
    _switch(eng, True, "movie")
    for hh in (9, 12):
        await _read(eng, NEXT, hh)
    _booking(fake_ha, NEXT, "Youth group")
    await _back(eng, fake_ha, NEXT, 13)
    assert _decision(eng, NEXT) is None and _said(eng) == []
