"""The points 0.26.0's reviews left for the last round, each pinned: a winning rule edited before "decide by" is applied; a
chapter after midnight that tomorrow will not let run is not "still to start"; today's calendar conditions while Home
Assistant is away; the days entity after a switch for a date ahead; a blank value from a script; the switch's own guards
(the runtime save, the read on the same tick, the comparison with the stored decision); "start this chapter now" under
the night's default; the days entity and today's sensor; references saved as stored, and two rules sharing a name."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from cadence.engine.engine import KIND_PLAN, KIND_TEMPLATE
from cadence.models import Chapter, ChapterStart, NamedCondition, Template, TemplateRule, Variant
from cadence.seed import load_seed
from cadence.services import commands, conditions, planner

from .conftest import make_engine
from .test_condition_by_hand import GROUP, GROUP_IN, _put
from .test_engine import _freeze, _security_template
from .test_named_conditions_api import _chapter, _detail, _inline_template, _look, _rule, _save
from .test_named_conditions_api import _named as _named_dict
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
    _client,
    _decision,
    _extras,
    _named,
    _said,
    _sensor,
    _sent,
    _site,
    _stale,
    _tick,
    _weekdays,
)
from .test_storylines_api import _site_client

ISO = DAY.isoformat()
NEXT = DAY + timedelta(days=1)
WD = "wedding_day"
BOOKED_SOUTH = TemplateRule(id="booked", name="Booked", template_id=WD, conditions=[_cal("wedding", calendars=(SOUTH,))])


@pytest.fixture
def eng(store, fake_ha, tmp_path):
    load_seed(store, "starter")
    fake_ha.config["time_zone"] = "Etc/GMT+7"
    return make_engine(store, fake_ha, tmp_path)


def _edit(eng, *rules: TemplateRule, at: datetime | None = None) -> None:
    s = eng.settings()
    s.rules = list(rules)
    if at is not None:
        _freeze(eng, at)
    eng.save_settings(s)


# ---------------------------------------------------------------------------------------------------- 1. the winning rule edited


async def test_the_winning_rule_s_template_edited_before_decide_by_replaces_the_decision(eng, fake_ha):
    """Decided "Weekdays" (Vacant) at 00:05; at 10:00 Weekdays is set to run Standard day. The same rule still wins, but the
    day must run what it now says: replaced like any other, from the next chapter, with one line."""
    _site(eng, BOOKED, WEEKDAYS)
    await _tick(eng, DAY, 0, 5)
    await _tick(eng, DAY, 9, 59)
    _edit(eng, BOOKED, WEEKDAYS.model_copy(update={"template_id": "standard_day"}), at=_at(DAY, 10, 0))
    n = len(fake_ha.calls)
    await _tick(eng, DAY, 10, 0)
    assert _decision(eng) == ["weekdays", "standard_day", True, {"occupied": False, "note": "Quiet day"}]
    assert _extras(eng) == [False, "Quiet day"]
    assert _said(eng)[1:] == ["2026-09-22: now 'Standard day' (Weekdays), was 'Vacant' (Weekdays): Tuesday, from the next chapter"]
    assert _sent(fake_ha, n) == [] and eng.look_on.record["deferred"]
    for mm in (1, 20):
        _stale(eng)
        await _tick(eng, DAY, 10, mm)
    assert len(_said(eng)) == 2  # once


@pytest.mark.parametrize(
    "edit, decision, extras",
    [
        ({"note": "Very quiet day"}, {"occupied": False, "note": "Very quiet day"}, [False, "Very quiet day"]),
        ({"set_occupied": None}, {"note": "Quiet day"}, [None, "Quiet day"]),
    ],
    ids=["note", "occupied"],
)
async def test_what_the_winning_rule_sets_beside_it_edited_before_decide_by_replaces_the_decision(eng, fake_ha, edit, decision, extras):
    """Only what Weekdays sets beside its template is edited: the old is taken back and the new applied, in one line; the
    template does not change, so nothing is sent and nothing waits for a chapter."""
    _site(eng, BOOKED, WEEKDAYS)
    await _tick(eng, DAY, 0, 5)
    await _tick(eng, DAY, 9, 59)
    applied = dict(eng.look_on.record)
    _edit(eng, BOOKED, WEEKDAYS.model_copy(update=edit), at=_at(DAY, 10, 0))
    n = len(fake_ha.calls)
    await _tick(eng, DAY, 10, 0)
    assert _decision(eng) == ["weekdays", "vacant", True, decision]
    assert _extras(eng) == extras
    assert _said(eng)[1:] == ["2026-09-22: now 'Vacant' (Weekdays), was 'Vacant' (Weekdays): Tuesday"]
    assert _sent(fake_ha, n) == [] and eng.look_on.record == applied
    _stale(eng)
    await _tick(eng, DAY, 10, 20)
    assert len(_said(eng)) == 2


async def test_nothing_edited_in_the_winning_rule_changes_nothing(eng, fake_ha, monkeypatch):
    """The rules saved again with Weekdays as it was (another rule renamed), and a person's own change of what Weekdays had
    set (occupied, the note reworded): judged, and nothing is saved or said. A field the rule set and the person changed is
    not an edit of the rule."""
    _site(eng, BOOKED, WEEKDAYS)
    await _tick(eng, DAY, 0, 5)
    planner.set_occupied(eng, DAY, True)
    p = eng.plan(DAY)
    p.notes = "A quiet day"
    eng.store.put(KIND_PLAN, ISO, p.model_dump())
    _edit(eng, BOOKED.model_copy(update={"name": "Booked hall"}), WEEKDAYS, at=_at(DAY, 10, 0))
    puts: list = []
    put = eng.store.put
    monkeypatch.setattr(eng.store, "put", lambda kind, key, body: (puts.append(kind), put(kind, key, body))[1])
    took: list = []
    take = eng.rules_today.take
    monkeypatch.setattr(eng.rules_today, "take", lambda d, s, hand=None: (took.append(d), take(d, s, hand))[1])
    await _tick(eng, DAY, 10, 0)
    assert took == [DAY]
    assert KIND_PLAN not in puts and len(_said(eng)) == 1
    assert _decision(eng) == ["weekdays", "vacant", True, {"occupied": False, "note": "Quiet day"}]
    assert _extras(eng) == [True, "A quiet day"]


async def test_a_field_the_rule_found_taken_is_not_an_edit(eng, fake_ha):
    """The day was set occupied by a person before Weekdays took it, so Weekdays could not set its "vacant": its decision
    records no occupancy. Judged again (the calendars read, the rules saved), nothing differs: no replacement, no line."""
    _site(eng, BOOKED, WEEKDAYS)
    _freeze(eng, _at(DAY, 0, 1))
    planner.set_occupied(eng, DAY, True)
    await _tick(eng, DAY, 0, 5)
    assert _decision(eng) == ["weekdays", "vacant", True, {"note": "Quiet day"}]
    _edit(eng, BOOKED.model_copy(update={"name": "Booked hall"}), WEEKDAYS, at=_at(DAY, 10, 0))
    for mm in (0, 20):
        _stale(eng)
        await _tick(eng, DAY, 10, mm)
    assert len(_said(eng)) == 1 and _extras(eng) == [True, "Quiet day"]


async def test_the_winning_rule_edited_after_decide_by_changes_nothing(eng, fake_ha):
    _site(eng, BOOKED, WEEKDAYS)
    await _tick(eng, DAY, 0, 5)
    _edit(eng, BOOKED, WEEKDAYS.model_copy(update={"template_id": "standard_day", "note": "Open"}), at=_at(DAY, 13, 0))
    await _tick(eng, DAY, 13, 0)
    assert _decision(eng) == ["weekdays", "vacant", True, {"occupied": False, "note": "Quiet day"}] and len(_said(eng)) == 1


async def test_the_winning_rule_of_a_decision_that_read_a_sensor_edited_changes_nothing(eng, fake_ha):
    _site(eng, GUESTS, WEEKDAYS)
    await _tick(eng, DAY, 0, 5)
    assert _decision(eng)[:3] == ["weekdays", "vacant", False]
    _edit(eng, GUESTS, WEEKDAYS.model_copy(update={"template_id": "standard_day", "note": "Open"}), at=_at(DAY, 10, 0))
    await _tick(eng, DAY, 10, 0)
    assert _decision(eng) == ["weekdays", "vacant", False, {"occupied": False, "note": "Quiet day"}] and len(_said(eng)) == 1


# ---------------------------------------------------------------------------------------------------- 2. after midnight, tomorrow's say


def _late_day(eng) -> None:
    """"Late day": Day at 06:00, and Late marked after midnight at 01:00: past 06:00 only Late is left of it today."""
    looks = [Variant(key="on", label="On", scene_ids=["day_sunny"])]
    day = Chapter(id="day", name="Day", start=ChapterStart(kind="clock", time="06:00"), variants=looks)
    late = Chapter(id="late", name="Late", start=ChapterStart(kind="clock", time="01:00", after_midnight=True), variants=looks)
    eng.store.put(KIND_TEMPLATE, "late_day", Template(id="late_day", name="Late day", chapters=[day, late]).model_dump())


@pytest.mark.parametrize("tomorrow, comes", [("vacant", "at once"), ("late_day", "from the next chapter")])
async def test_a_chapter_after_midnight_that_tomorrow_will_not_let_run_is_not_still_to_start(eng, fake_ha, tomorrow, comes):
    """A booking at 10:00 replaces "Weekdays" with "Late day", whose only chapter left is Late (01:00 after midnight).
    Tomorrow runs Vacant, whose chapter starts at 00:00, so Late will not run: nothing of Late day is left to start today and
    it comes in at once. When tomorrow runs Late day too (its first chapter at 06:00), Late runs: from the next chapter."""
    booked = BOOKED.model_copy(update={"template_id": "late_day"})
    _site(eng, booked, WEEKDAYS)
    _late_day(eng)
    if tomorrow == "late_day":
        eng.store.put(KIND_PLAN, NEXT.isoformat(), {"date": NEXT.isoformat(), "template_id": "late_day"})
    await _tick(eng, DAY, 0, 5)
    await _tick(eng, DAY, 9, 0)
    _booking(fake_ha, DAY, "Group visit")
    _stale(eng)
    await _tick(eng, DAY, 10, 0)
    assert _decision(eng)[:2] == ["booked", "late_day"]
    assert _said(eng)[1:] == [f"2026-09-22: now 'Late day' (Booked), was 'Vacant' (Weekdays): calendar: Group visit, {comes}"]
    assert bool(eng.look_on.record.get("deferred")) is (tomorrow == "late_day")


# ---------------------------------------------------------------------------------------------------- 3. today while Home Assistant is away


def _cond(cid: str, name: str, answer: str, why: str, by_hand: bool | None = None) -> dict:
    return {"id": cid, "name": name, "answer": answer, "why": why, "by_hand": by_hand}


async def test_today_s_calendar_conditions_cannot_tell_while_home_assistant_is_away(eng, fake_ha):
    """Read at 09:00 with a booking today; Home Assistant goes away. Today's conditions that read a calendar cannot tell, as
    the tick's own judging says; a switch, a date and a sensor still answer; tomorrow is judged on the calendars as read."""
    tuesday = NamedCondition(id="tuesday", name="Tuesday", conditions=[_weekdays(1)])
    guests = NamedCondition(id="guests_in", name="Guests in", conditions=[_sensor()])
    quiet = NamedCondition(id="quiet_week", name="Quiet week", by_hand=True)
    _site(eng, GROUP, WEEKDAYS, named=(GROUP_IN, tuesday, guests, quiet))
    _booking(fake_ha, DAY, "Group visit")
    await _tick(eng, DAY, 9, 0)
    c = _client(eng)
    assert _put(c, "quiet_week", ISO, True).status_code == 200
    fake_ha.connected.clear()
    days = {d["date"]: d["conditions"] for d in c.get("/api/days", params={"start": ISO, "end": NEXT.isoformat()}).json()}
    assert days == {
        ISO: [
            _cond("group_in", "Group in", "cannot tell", "calendar not loaded"),
            _cond("tuesday", "Tuesday", "holds", "Tuesday"),
            _cond("guests_in", "Guests in", "does not hold", "input_boolean.guests is off"),
            _cond("quiet_week", "Quiet week", "holds", "switched on by hand", True),
        ],
        NEXT.isoformat(): [
            _cond("group_in", "Group in", "does not hold", "no matching event"),
            _cond("tuesday", "Tuesday", "does not hold", "Wednesday"),
            _cond("guests_in", "Guests in", "cannot tell", "it reads a sensor, so it can only be told on the day"),
            _cond("quiet_week", "Quiet week", "does not hold", "not switched on"),
        ],
    }
    assert eng.rules_today.take(DAY, eng.settings())[1] is True  # the tick's judging: the day cannot be told either
    fake_ha.connected.set()
    days = {d["date"]: d["conditions"] for d in c.get("/api/days", params={"start": ISO, "end": ISO}).json()}
    assert days[ISO][0] == _cond("group_in", "Group in", "holds", "calendar: Group visit")


# ---------------------------------------------------------------------------------------------------- 4. a switch for a date ahead


async def test_a_switch_for_a_date_ahead_shows_on_the_days_entity_at_the_next_tick(eng, fake_ha):
    quiet = NamedCondition(id="quiet_week", name="Quiet week", by_hand=True)
    _site(eng, WEEKDAYS, named=(quiet,))
    await _tick(eng, DAY, 9, 0)
    ahead = (DAY + timedelta(days=3)).isoformat()
    assert _put(_client(eng), "quiet_week", ahead, True).status_code == 200
    await _tick(eng, DAY, 9, 0)  # the same moment: only a days list marked stale is worked out again
    days = [p[2] for p in fake_ha.posted if p[0] == "sensor.cadence_days"][-1]["days"]
    assert [(d["date"], d.get("holds")) for d in days if "holds" in d] == [(ahead, ["Quiet week"])]


# ---------------------------------------------------------------------------------------------------- 5. a blank value


@pytest.mark.parametrize("blank", ["", "  "])
async def test_a_blank_value_from_a_script_is_missing(eng, fake_ha, store, blank):
    _site(eng, GROUP, WEEKDAYS, named=(GROUP_IN,))
    await _tick(eng, DAY, 9, 0)
    assert not await commands.handle(eng, {"command": "condition", "id": "group_in", "value": blank})
    assert eng.last_command["message"] == "value is missing: send on, off or auto"
    warned = [e["message"] for e in store.recent_log(100) if e["kind"] == "command" and e["level"] == "warning"]
    assert warned == ["Condition command refused: value is missing: send on, off or auto"]


# ---------------------------------------------------------------------------------------------------- 6. a switch's own guards


async def test_a_booking_read_on_the_tick_of_a_switch_with_no_effect_is_still_judged(eng, fake_ha):
    """Before "decide by", a booking for "Booked" is read on the very tick a switch with no effect is judged ("Group in"
    switched off on a day it does not hold): the booking must still replace the decision."""
    _site(eng, BOOKED_SOUTH, GROUP, WEEKDAYS, named=(GROUP_IN,))
    _security_template(eng, WD, "Wedding day")
    await _tick(eng, DAY, 0, 5)
    await _tick(eng, DAY, 11, 40)
    _booking(fake_ha, DAY, "wedding", calendar=SOUTH)
    _stale(eng)
    assert _put(_client(eng), "group_in", ISO, False).status_code == 200
    await _tick(eng, DAY, 11, 50)
    await _tick(eng, DAY, 12, 5)
    assert _decision(eng)[:2] == ["booked", WD]


async def test_a_switch_with_no_effect_then_a_restart_lets_no_booking_in(eng, fake_ha, store, tmp_path):
    """After "decide by" "Group in" is switched off on a day it does not hold; then bookings arrive for "Booked" (below Group)
    and for Group itself; then a restart. What was seen of the switch was saved: the switch is not judged again from an old
    baseline, which would bring the bookings in."""
    _site(eng, GROUP, BOOKED_SOUTH, WEEKDAYS, named=(GROUP_IN,))
    _security_template(eng, WD, "Wedding day")
    await _tick(eng, DAY, 0, 5)
    await _tick(eng, DAY, 13, 0)
    assert _put(_client(eng), "group_in", ISO, False).status_code == 200
    await _tick(eng, DAY, 13, 1)
    assert store.get("runtime", "state")["hand_seen"] == [ISO, {"group_in": False}]
    _booking(fake_ha, DAY, "wedding", calendar=SOUTH)
    _booking(fake_ha, DAY, "group", calendar=NORTH)
    _stale(eng)
    await _tick(eng, DAY, 13, 20)
    again = make_engine(store, fake_ha, tmp_path)
    _stale(again)
    await _tick(again, DAY, 13, 40)
    await _tick(again, DAY, 13, 41)
    assert _decision(again)[:2] == ["weekdays", "vacant"] and _said(again) == []


def _wedding_site(eng, fake_ha):
    wedding = NamedCondition(id="wedding", name="Wedding", conditions=[_cal("wedding", calendars=(SOUTH,))])
    wed = TemplateRule(id="wed", name="Wedding", template_id=WD, conditions=[_named("wedding")])
    _site(eng, wed, WEEKDAYS, named=(wedding,))
    _security_template(eng, WD, "Wedding day")
    return wed


@pytest.mark.parametrize(
    "edit, decision",
    [
        ({"template_id": "standard_day"}, ["weekdays", "standard_day", True, {"occupied": False, "note": "Quiet day"}]),
        ({"note": "Very quiet day"}, ["weekdays", "vacant", True, {"occupied": False, "note": "Very quiet day"}]),
    ],
    ids=["template", "note"],
)
async def test_a_switch_that_brings_back_the_decided_rule_edited_since_brings_the_day_up_to_date(eng, fake_ha, edit, decision):
    """Decided "Weekdays"; after "decide by" the south calendar stops answering, so "Wedding" (above) cannot tell; Weekdays
    is edited; "Wedding" switched off: with the old switches the day could not be decided, with the new ones Weekdays wins.
    The winners differ, so the day is brought up to date: Weekdays as it now stands, its template or its note."""
    wed = _wedding_site(eng, fake_ha)
    await _tick(eng, DAY, 0, 5)
    assert _decision(eng)[:2] == ["weekdays", "vacant"]
    fake_ha.unanswered_calendars.add(SOUTH)
    _stale(eng)
    await _tick(eng, DAY, 13, 0)
    _edit(eng, wed, WEEKDAYS.model_copy(update=edit), at=_at(DAY, 13, 1))
    await _tick(eng, DAY, 13, 1)
    assert _decision(eng)[:2] == ["weekdays", "vacant"]  # after "decide by": the edit alone changes nothing
    assert _put(_client(eng), "wedding", ISO, False).status_code == 200
    await _tick(eng, DAY, 13, 2)
    assert _decision(eng) == decision
    assert len(_said(eng)) == 2


# ---------------------------------------------------------------------------------------------------- 7. "start this chapter now" at night


async def test_starting_the_night_s_default_by_hand_after_midnight_judges_the_night_s_own_day(store, fake_ha, tmp_path):
    """Dusk ends at 23:00 and Late is marked after midnight at 01:00: at 00:30 the night's own default (of the 22nd) fills
    the gap. Its look "Quiet" asks for "Quiet week", switched on for the 22nd only. Applied again by hand, the look is
    judged for the night's day, the 22nd, as the tick judges it: Quiet, not the plain look of the 23rd."""
    from .test_after_midnight import _gap_night, marked
    from .test_chapter_ends import _ch, clock
    from .test_default_chapter import _def

    load_seed(store, "starter")
    fake_ha.config["time_zone"] = "Etc/GMT+7"
    eng = make_engine(store, fake_ha, tmp_path)
    dusk = _ch("dusk", clock("17:00"), "evening_dark", end=clock("23:00"))
    _gap_night(eng, fake_ha, dusk, _ch("late", marked(kind="clock", time="01:00"), "late_glow", end=clock("03:00")))
    quiet = NamedCondition(id="quiet_week", name="Quiet week", by_hand=True)
    looks = [
        Variant(key="quiet", label="Quiet", scene_ids=["day_sunny"], when={"conditions": [_named("quiet_week")]}),
        Variant(key="on", label="On", scene_ids=["day_cloudy"]),
    ]
    _def(eng, variants=looks)
    s = eng.settings()
    s.named_conditions = [quiet]
    eng.save_settings(s)
    _freeze(eng, _at(DAY, 22, 0))
    assert conditions.switch_condition(eng, "quiet_week", DAY, True)[0]
    await _tick(eng, DAY, 23, 5)
    await _tick(eng, NEXT, 0, 30)
    assert (eng.look_on.record["chapter_id"], eng.look_on.record["date"], eng.look_on.record["variant_key"]) == ("default:night", ISO, "quiet")
    n = len(fake_ha.calls)
    assert await eng.by_request.look(None, None)
    assert [c[2]["entity_id"] for c in fake_ha.calls[n:] if c[:2] == ("scene", "turn_on")] == ["scene.day_sunny"]
    assert (eng.look_on.record["chapter_id"], eng.look_on.record["date"], eng.look_on.record["variant_key"]) == ("default:night", ISO, "quiet")


# ---------------------------------------------------------------------------------------------------- 8. the days entity, and today's sensor


async def test_the_days_entity_judges_a_sensor_condition_only_by_its_switch(eng, fake_ha):
    """"Guests in" reads a switch that is on now; it is switched on by hand for one day ahead. Days ahead cannot read the
    sensor, so only that day names it, and the list is not posted again as the sensor flips."""
    guests = NamedCondition(id="guests_in", name="Guests in", conditions=[_sensor()])
    _site(eng, WEEKDAYS, named=(guests,))
    eng.ha.set("input_boolean.guests", "on")
    ahead = (DAY + timedelta(days=2)).isoformat()
    eng.switches.switch(ahead, "guests_in", True, oldest=ISO, known={"guests_in"})
    await _tick(eng, DAY, 9, 0)
    posts = [p[2] for p in fake_ha.posted if p[0] == "sensor.cadence_days"]
    assert [(d["date"], d["holds"]) for d in posts[-1]["days"] if "holds" in d] == [(ahead, ["Guests in"])]
    for mm in (1, 2, 3):
        eng.ha.set("input_boolean.guests", "off" if mm % 2 else "on")
        await _tick(eng, DAY, 9, mm)
    assert len([p for p in fake_ha.posted if p[0] == "sensor.cadence_days"]) == len(posts)


async def test_a_sensor_unavailable_today_says_it_is_not_answering(eng, fake_ha):
    guests = NamedCondition(id="guests_in", name="Guests in", conditions=[_sensor()])
    _site(eng, WEEKDAYS, named=(guests,))
    await _tick(eng, DAY, 9, 0)
    eng.ha.set("input_boolean.guests", "unavailable")
    days = _client(eng).get("/api/days", params={"start": ISO, "end": NEXT.isoformat()}).json()
    assert [d["conditions"] for d in days] == [
        [_cond("guests_in", "Guests in", "cannot tell", "input_boolean.guests is not answering")],
        [_cond("guests_in", "Guests in", "cannot tell", "it reads a sensor, so it can only be told on the day")],
    ]


# ---------------------------------------------------------------------------------------------------- 9. saved as stored, and two rules of one name


def test_a_stored_reference_to_a_removed_condition_in_a_template_s_or_a_day_s_own_chapter_still_saves(store, fake_ha, tmp_path):
    """What a removal (or a hand edit) left in a template's or a day's chapter written out in full: saved unchanged, it
    passes; the same missing condition new in another look, or another missing one, is refused."""
    import copy

    site, c = _site_client(store, fake_ha, tmp_path)
    store.put("template", "t1", _inline_template([_look("default", "Default", _named_dict("gone"))]))
    body = store.get("template", "t1")
    more = copy.deepcopy(body)
    more["chapters"][0]["variants"].append(_look("night", "Night", _named_dict("gone")))  # the same missing one, new there
    assert c.put("/api/templates/t1", json=more).status_code == 400
    assert c.put("/api/templates/t1", json={**body, "name": "Quiet day, renamed"}).status_code == 200
    day = (site.main.now().date() + timedelta(days=3)).isoformat()
    for key in ("chapters", "extra_chapters"):
        own = _chapter("am", "Daytime", [_look("default", "Default", _named_dict("gone"))])
        store.put("plan", day, {"date": day, "chapters": [], key: [{**own, "start": {"kind": "clock", "time": "08:00"}}]})
        stored = store.get("plan", day)
        other = copy.deepcopy(stored)
        other[key][0]["variants"][0]["when"]["conditions"][0]["condition_id"] = "also_gone"
        assert c.put(f"/api/plans/{day}", json=other).status_code == 400, key
        assert c.put(f"/api/plans/{day}", json={**stored, "notes": "Kept"}).status_code == 200, key


def test_two_rules_sharing_a_name_both_show_in_a_refusal(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    group = {"id": "group_in", "name": "Group in", "description": "", "conditions": [{"kind": "calendar", "terms": ["group"]}], "by_hand": False}
    ruled = [_rule("r1", "Group day", _named_dict("group_in")), _rule("r2", "Group day", _named_dict("group_in", True))]
    assert _save(c, [group], rules=ruled).status_code == 200
    r = _save(c, [])
    assert r.status_code == 409 and _detail(r) == 'condition "Group in" is used by rule(s): Group day, Group day'

