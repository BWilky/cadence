"""Judging with three answers: named conditions, per-calendar reads, and the sensor mode inside a named condition."""

from __future__ import annotations

from datetime import date

import pytest

from cadence.engine.rules import describe_condition, eval_condition, match_rule, reads_sensor
from cadence.models import NamedCondition, RuleCondition, TemplateRule

DAY = date(2026, 6, 14)  # a Sunday
SAT = date(2026, 6, 13)
STATES = {"input_boolean.door": "on", "input_boolean.gone": "unavailable", "input_boolean.odd": "unknown"}
NUMBERS = {"sensor.crowd": 30.0}


def _ev(summary, calendar="calendar.a", all_day=True):
    return {"calendar": calendar, "summary": summary, "all_day": all_day, "location": None, "description": None}


def _nc(id_, name, conditions=(), by_hand=False):
    return NamedCondition(id=id_, name=name, conditions=list(conditions), by_hand=by_hand)


def _ref(id_, negate=False):
    return RuleCondition(kind="named", condition_id=id_, negate=negate)


SUN = RuleCondition(kind="weekday", weekdays=[6])  # holds on DAY
MON = RuleCondition(kind="weekday", weekdays=[0])  # does not hold on DAY
CAMP = RuleCondition(kind="calendar", terms=["camp"])
NAMED = {
    "holds": _nc("holds", "Sundays", [SUN]),
    "fails": _nc("fails", "Mondays", [MON]),
    "tells": _nc("tells", "Camp", [CAMP]),
    "both": _nc("both", "Sunday camp", [SUN, CAMP]),
    "mixed": _nc("mixed", "Monday camp", [MON, CAMP]),
    "camp_monday": _nc("camp_monday", "Camp on Monday", [CAMP, MON]),
    "ntf": _nc("ntf", "N, T, F", [CAMP, SUN, MON]),
    "hand_with": _nc("hand_with", "Hand with conditions", [SUN], by_hand=True),
    "hand_with_fails": _nc("hand_with_fails", "Hand with failing conditions", [MON], by_hand=True),
    "deep": _nc("deep", "Deep", [_ref("nested")]),
    "hand": _nc("hand", "Group in", by_hand=True),
    "empty": _nc("empty", "Anything"),
    "nested": _nc("nested", "Nested", [_ref("holds")]),
    "door": _nc("door", "Door", [RuleCondition(kind="entity", entity_id="input_boolean.door")]),
    "gone": _nc("gone", "Gone", [RuleCondition(kind="entity", entity_id="input_boolean.gone")]),
    "odd": _nc("odd", "Odd", [RuleCondition(kind="entity", entity_id="input_boolean.odd")]),
    "crowd": _nc("crowd", "Crowd", [RuleCondition(kind="numeric", entity_id="sensor.crowd", above=20)]),
    "nothing": _nc("nothing", "Nothing", [RuleCondition(kind="numeric", entity_id="sensor.nothing", above=20)]),
}


def judge(cond, events=(), by_hand=None, sensors=True, day=DAY):
    return eval_condition(
        cond, day, None if events is None else list(events), STATES.get if sensors else None, NUMBERS.get if sensors else None, NAMED, by_hand
    )


# (id, events, expected plain answer): each written out by hand
TABLE = [
    ("holds", [], True),
    ("fails", [], False),
    ("tells", [_ev("Arrow camp")], True),
    ("tells", [], False),
    ("tells", None, None),  # calendar not loaded
    ("both", [_ev("camp")], True),
    ("both", [], False),
    ("both", None, None),
    ("mixed", None, False),  # a False beats a None
    ("mixed", [_ev("camp")], False),
    ("camp_monday", None, False),  # cannot tell first, does not hold second: False wins
    ("camp_monday", [_ev("camp")], False),
    ("ntf", None, False),  # cannot tell, holds, does not hold
    ("ntf", [_ev("camp")], False),
    ("hand_with", [], True),  # by hand set but not switched, with conditions: its conditions decide
    ("hand_with_fails", [], False),
    ("deep", [], None),  # nesting two deep
    ("empty", [], None),  # nothing to judge, never a vacuous True
    ("hand", [], False),  # by hand only, not switched on
    ("nested", [], None),  # a named condition cannot use another
    ("nowhere", [], None),  # removed
]


@pytest.mark.parametrize(("cid", "events", "expected"), TABLE)
def test_truth_table_plain_and_negated(cid, events, expected):
    assert judge(_ref(cid), events)[0] is expected
    negated = None if expected is None else (not expected)
    assert judge(_ref(cid, negate=True), events)[0] is negated


def test_reasons_for_the_named_kind():
    assert judge(_ref("holds"), []) == (True, "Sunday")
    assert judge(_ref("fails"), []) == (False, "Sunday")
    assert judge(_ref("nowhere"), []) == (None, "the condition was removed")
    assert judge(_ref("hand"), []) == (False, "not switched on")
    assert judge(_ref("nested"), []) == (None, "a condition cannot use another")
    assert judge(_ref("deep"), []) == (None, "a condition cannot use another")
    assert judge(_ref("empty"), []) == (None, "the condition has nothing to judge")
    assert judge(_ref("camp_monday"), None) == (False, "Sunday")
    assert judge(_ref("camp_monday", negate=True), None)[0] is True
    assert judge(_ref("ntf"), None) == (False, "Sunday")
    assert judge(_ref("hand_with"), []) == (True, "Sunday")
    assert judge(_ref("both"), None) == (None, "calendar not loaded")  # the first cannot-tell reason
    # Monday camp: the weekday is the false one even though the calendar could not be read (a weekday's reason is the day's name)
    assert judge(_ref("mixed"), None) == (False, "Sunday")


def test_negated_reasons_name_the_condition():
    assert judge(_ref("holds", negate=True), []) == (False, "Sundays holds: Sunday")
    assert judge(_ref("fails", negate=True), []) == (True, "Mondays does not hold: Sunday")


def test_by_hand_on_off_and_unset():
    assert judge(_ref("hand"), [], {"hand": True}) == (True, "switched on by hand")
    assert judge(_ref("hand"), [], {"hand": False}) == (False, "switched off by hand")
    assert judge(_ref("hand"), [], {}) == (False, "not switched on")
    assert judge(_ref("hand", negate=True), [], {"hand": True})[0] is False
    assert judge(_ref("hand", negate=True), [], {"hand": False})[0] is True
    assert judge(_ref("hand", negate=True), [], None)[0] is True
    # switched by hand overrides what the conditions say, sensors included
    assert judge(_ref("fails"), [], {"fails": True}) == (True, "switched on by hand")
    assert judge(_ref("holds"), [], {"holds": False}) == (False, "switched off by hand")
    assert judge(_ref("gone"), [], {"gone": True}, sensors=False) == (True, "switched on by hand")
    # an answer for another condition changes nothing here
    assert judge(_ref("holds"), [], {"hand": False})[0] is True
    # a removed condition is removed even if an answer is stored for it
    assert judge(_ref("nowhere"), [], {"nowhere": True}) == (None, "the condition was removed")


def test_without_named_given_a_named_condition_cannot_be_told():
    c = _ref("holds")
    assert eval_condition(c, DAY, [], None, None) == (None, "the condition was removed")
    assert eval_condition(_ref("holds", negate=True), DAY, [], None, None)[0] is None


def test_sensor_inside_a_named_condition_that_is_not_answering_cannot_be_told():
    assert judge(_ref("door")) == (True, "input_boolean.door is on")
    assert judge(_ref("gone")) == (None, "input_boolean.gone is not answering")
    assert judge(_ref("odd")) == (None, "input_boolean.odd is not answering")
    assert judge(_ref("gone", negate=True))[0] is None
    assert judge(_ref("crowd")) == (True, "sensor.crowd = 30")
    assert judge(_ref("nothing")) == (None, "sensor.nothing is not answering")
    assert judge(_ref("door"), sensors=False)[0] is None  # judged ahead: cannot tell, as a sensor condition is


def test_the_same_sensor_directly_in_a_rule_reads_as_today():
    gone = RuleCondition(kind="entity", entity_id="input_boolean.gone")
    assert eval_condition(gone, DAY, [], STATES.get, NUMBERS.get) == (False, "input_boolean.gone is unavailable")
    negated = RuleCondition(kind="entity", entity_id="input_boolean.gone", negate=True)
    assert eval_condition(negated, DAY, [], STATES.get, NUMBERS.get) == (True, "not input_boolean.gone is unavailable")
    assert eval_condition(gone, DAY, [], STATES.get, NUMBERS.get, NAMED, {}) == (False, "input_boolean.gone is unavailable")
    odd = RuleCondition(kind="entity", entity_id="input_boolean.odd", negate=True)
    assert eval_condition(odd, DAY, [], STATES.get, NUMBERS.get)[0] is True
    # a sensor the callback has no answer for, directly: None with today's words
    assert eval_condition(RuleCondition(kind="entity", entity_id="x.y"), DAY, [], {}.get, None) == (None, "x.y unavailable")
    assert eval_condition(RuleCondition(kind="numeric", entity_id="x.y", above=1), DAY, [], None, {}.get) == (None, "x.y has no number")


def test_rule_with_named_conditions_three_valued_and():
    def rule(*conds):
        return TemplateRule(id="r", name="r", conditions=list(conds))

    def m(r, events=()):
        return match_rule(r, DAY, None if events is None else list(events), STATES.get, NUMBERS.get, NAMED, {})

    assert m(rule(_ref("holds"), _ref("tells")), [_ev("camp")]) == (True, "Sunday; calendar: camp")
    assert m(rule(_ref("tells"), _ref("fails")), None) == (False, "Sunday")  # False wins over cannot tell
    assert m(rule(_ref("tells"), _ref("holds")), None) == (None, "calendar not loaded; Sunday")
    assert m(rule(_ref("nowhere")), [])[0] is None
    assert m(rule(_ref("hand", negate=True)), [])[0] is True


# ------------------------------------------------------------------------- calendars, per calendar


def _cal(*, calendars=(), negate=False, terms=("camp",)):
    return RuleCondition(kind="calendar", calendars=list(calendars), terms=list(terms), negate=negate)


def _mapped(cond, mapping):
    return eval_condition(cond, DAY, mapping, None, None)


def test_calendar_mapping_truth_table():
    a_hit = [_ev("Summer camp", "calendar.a")]
    b_miss = [_ev("Yoga", "calendar.b")]
    # one read calendar with a match, another not read: holds
    assert _mapped(_cal(), {"calendar.a": a_hit, "calendar.b": None}) == (True, "calendar: Summer camp")
    # one read without a match, another not read: cannot tell
    assert _mapped(_cal(), {"calendar.a": [], "calendar.b": None}) == (None, 'the calendar "calendar.b" could not be read')
    assert _mapped(_cal(), {"calendar.a": [_ev("Yoga")], "calendar.b": None})[0] is None
    # all read, none matching: does not hold
    assert _mapped(_cal(), {"calendar.a": [], "calendar.b": b_miss}) == (False, "no matching event")
    # all read, a match in the second
    assert _mapped(_cal(), {"calendar.a": [], "calendar.b": [_ev("Camp", "calendar.b")]})[0] is True
    # a listed calendar looks only at that one
    only_a = _cal(calendars=["calendar.a"])
    assert _mapped(only_a, {"calendar.a": [], "calendar.b": None}) == (False, "no matching event")
    assert _mapped(only_a, {"calendar.a": None, "calendar.b": a_hit})[0] is None
    # a listed calendar that is not in the mapping is not read
    assert _mapped(_cal(calendars=["calendar.z"]), {"calendar.a": a_hit}) == (None, 'the calendar "calendar.z" could not be read')
    # two unread: no single name
    assert _mapped(_cal(), {"calendar.a": None, "calendar.b": None}) == (None, "the calendar could not be read")
    # an empty mapping looks at nothing: nothing matches, as with no calendars today
    assert _mapped(_cal(), {}) == (False, "no matching event")
    # the key says which calendar an event belongs to
    assert _mapped(only_a, {"calendar.a": [{"summary": "Camp", "all_day": True}]})[0] is True


def test_calendar_mapping_negated_keeps_cannot_tell():
    a_hit = [_ev("Summer camp")]
    assert _mapped(_cal(negate=True), {"calendar.a": a_hit, "calendar.b": None})[0] is False
    assert _mapped(_cal(negate=True), {"calendar.a": [], "calendar.b": None})[0] is None
    assert _mapped(_cal(negate=True), {"calendar.a": [], "calendar.b": []}) == (True, "no matching event")


def test_calendar_mapping_other_fields_still_apply():
    timed = [_ev("Camp", all_day=False)]
    c = RuleCondition(kind="calendar", terms=["camp"], all_day=True)
    assert _mapped(c, {"calendar.a": timed}) == (False, "no matching event")
    c = RuleCondition(kind="calendar", terms=["camp"], all_day=False)
    assert _mapped(c, {"calendar.a": timed})[0] is True


def test_calendar_mapping_inside_a_named_condition():
    r = _ref("tells")
    mapping = {"calendar.a": [], "calendar.b": None}
    assert eval_condition(r, DAY, mapping, None, None, NAMED, {}) == (None, 'the calendar "calendar.b" could not be read')
    mapping = {"calendar.a": [_ev("Camp")], "calendar.b": None}
    assert eval_condition(r, DAY, mapping, None, None, NAMED, {}) == (True, "calendar: Camp")


def test_existing_calendar_forms_unchanged():
    assert _mapped(_cal(), None) == (None, "calendar not loaded")
    assert _mapped(_cal(), []) == (False, "no matching event")  # type: ignore[arg-type]
    assert eval_condition(_cal(), DAY, [_ev("camp")], None, None) == (True, "calendar: camp")
    assert eval_condition(_cal(calendars=["calendar.b"]), DAY, [_ev("camp")], None, None) == (False, "no matching event")


# ------------------------------------------------------------------------- reads_sensor, describe


def test_reads_sensor():
    ent = RuleCondition(kind="entity", entity_id="input_boolean.door")
    num = RuleCondition(kind="numeric", entity_id="sensor.crowd", above=1)
    assert reads_sensor(ent, None) and reads_sensor(num, NAMED)
    for plain in (CAMP, SUN, RuleCondition(kind="date_range", start="06-01", end="06-30")):
        assert not reads_sensor(plain, NAMED)
    assert reads_sensor(_ref("door"), NAMED) and reads_sensor(_ref("crowd", negate=True), NAMED)
    assert not reads_sensor(_ref("holds"), NAMED) and not reads_sensor(_ref("tells"), NAMED)
    assert not reads_sensor(_ref("hand"), NAMED) and not reads_sensor(_ref("nowhere"), NAMED)
    assert not reads_sensor(_ref("door"), None) and not reads_sensor(_ref("door"), {})
    assert reads_sensor(TemplateRule(id="r", name="r", conditions=[CAMP, _ref("door")]), NAMED)
    assert not reads_sensor(TemplateRule(id="r", name="r", conditions=[CAMP, _ref("hand")]), NAMED)
    assert not reads_sensor(TemplateRule(id="r", name="r"), NAMED)


def test_reads_sensor_agrees_with_live_for_rules_with_no_named_condition():
    shapes = [
        [],
        [CAMP],
        [SUN],
        [RuleCondition(kind="date_range", start="06-01", end="06-30")],
        [RuleCondition(kind="entity", entity_id="input_boolean.door")],
        [RuleCondition(kind="entity", entity_id="group:lounge", negate=True)],
        [RuleCondition(kind="numeric", entity_id="sensor.crowd", above=1)],
        [CAMP, SUN],
        [CAMP, RuleCondition(kind="numeric", entity_id="sensor.crowd", below=5)],
        [RuleCondition(kind="entity", entity_id="a.b"), RuleCondition(kind="numeric", entity_id="c.d", above=1)],
    ]
    for conds in shapes:
        rule = TemplateRule(id="r", name="r", conditions=conds)
        assert reads_sensor(rule, NAMED) == rule.live == reads_sensor(rule, None)
        for c in conds:
            assert reads_sensor(c, NAMED) == c.live


def test_describe_named_kind_and_existing_kinds():
    assert describe_condition(_ref("hand"), NAMED) == "Group in"
    assert describe_condition(_ref("hand", negate=True), NAMED) == "not Group in"
    assert describe_condition(_ref("nowhere"), NAMED) == "a condition that was removed"
    assert describe_condition(_ref("nowhere", negate=True), NAMED) == "not a condition that was removed"
    assert describe_condition(_ref("hand"), {}) == "a condition that was removed"
    assert describe_condition(_ref("hand")) == "a named condition"
    assert describe_condition(CAMP, NAMED) == describe_condition(CAMP) == "calendar summary contains camp"
    assert describe_condition(SUN, NAMED) == "Sun"


# ------------------------------------------------------------------------- nothing changes without the new arguments


def _shapes():
    ent = RuleCondition(kind="entity", entity_id="input_boolean.door")
    return [
        TemplateRule(id="r", name="r"),
        TemplateRule(id="r", name="r", enabled=False),
        TemplateRule(id="r", name="r", valid_from="2027-01-01"),
        TemplateRule(id="r", name="r", conditions=[CAMP]),
        TemplateRule(id="r", name="r", conditions=[RuleCondition(kind="calendar", negate=True)]),
        TemplateRule(id="r", name="r", conditions=[RuleCondition(kind="calendar", match="exact", terms=["camp"])]),
        TemplateRule(id="r", name="r", conditions=[RuleCondition(kind="calendar", match="regex", terms=["("])]),
        TemplateRule(id="r", name="r", conditions=[RuleCondition(kind="calendar", calendars=["calendar.b"], all_day=False)]),
        TemplateRule(id="r", name="r", conditions=[SUN]),
        TemplateRule(id="r", name="r", conditions=[MON]),
        TemplateRule(id="r", name="r", conditions=[RuleCondition(kind="date_range", start="06-01", end="06-30", negate=True)]),
        TemplateRule(id="r", name="r", conditions=[ent]),
        TemplateRule(id="r", name="r", conditions=[RuleCondition(kind="entity", entity_id="input_boolean.gone")]),
        TemplateRule(id="r", name="r", conditions=[RuleCondition(kind="entity", entity_id="input_boolean.gone", negate=True)]),
        TemplateRule(id="r", name="r", conditions=[RuleCondition(kind="entity", entity_id="input_boolean.missing")]),
        TemplateRule(id="r", name="r", conditions=[RuleCondition(kind="numeric", entity_id="sensor.crowd", above=20)]),
        TemplateRule(id="r", name="r", conditions=[RuleCondition(kind="numeric", entity_id="sensor.nothing", below=3)]),
        TemplateRule(id="r", name="r", conditions=[CAMP, ent, SUN]),
        TemplateRule(id="r", name="r", conditions=[CAMP, MON]),
    ]


@pytest.mark.parametrize("events", [None, [], [_ev("Camp")], [_ev("Yoga", "calendar.b", all_day=False)]])
@pytest.mark.parametrize("sensors", [True, False])
@pytest.mark.parametrize("day", [DAY, SAT])
def test_existing_rule_shapes_judge_the_same_with_or_without_the_new_arguments(events, sensors, day):
    s, n = (STATES.get, NUMBERS.get) if sensors else (None, None)
    for rule in _shapes():
        plain = match_rule(rule, day, events, s, n)
        assert match_rule(rule, day, events, s, n, named={}, by_hand={}) == plain
        assert match_rule(rule, day, events, s, n, NAMED, {"holds": False}) == plain
        assert match_rule(rule, day, events, s, n, None, None) == plain
        for c in rule.conditions:
            assert eval_condition(c, day, events, s, n, named={}, by_hand={}) == eval_condition(c, day, events, s, n)
