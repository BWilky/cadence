"""The two tools that check the rules against the calendar: try an event, and what the coming events matched.

Both only read. Trying an event judges the rules as saved on a day with that event alone: no switch in the app, no sensor
(`rule_checks.try_event`, `POST /api/rules/try-event`). The coming matches list, from today to the last of the coming days, the
events each rule matched and the calendar picks, from what the calendars said, one that cannot be read as it last said
(`rule_checks.coming_matches`, `GET /api/rules/coming`). Neither has a judging or a matcher of its own: the events a condition
matches come from `rules.matching_events`, which the judging itself takes the first of."""

from __future__ import annotations

from datetime import timedelta
from operator import attrgetter

import pytest

from cadence.engine.day.calendars import DAYS_AHEAD
from cadence.engine.day.conditions import ON_THE_DAY
from cadence.engine.day.rules import _calendar, matching_events, rule_events
from cadence.models import NamedCondition, RuleCondition, TemplateRule
from cadence.seed import load_seed
from cadence.services import conditions

from . import test_condition_by_hand as two
from .conftest import make_engine
from .test_engine import _freeze
from .test_rejudge import (
    BOOKED,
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
    _sensor,
    _site,
    _stale,
    _tick,
    _weekdays,
)

ISO = DAY.isoformat()
GROUP_IN = NamedCondition(id="group_in", name="Group in", conditions=[_cal()], on_words=["Occupied"], off_words=["Vacant"])
GROUP = TemplateRule(id="group", name="Group", template_id="standard_day", conditions=[_named("group_in")])
VISITS = TemplateRule(id="visits", name="Visits", template_id="standard_day", conditions=[_cal("visit"), _weekdays()])
WEDDING = TemplateRule(id="wedding", name="Wedding", template_id="vacant", conditions=[_cal("wedding", calendars=())])
OFF = {"id": "group_in", "name": "Group in", "on": False}
ON = {"id": "group_in", "name": "Group in", "on": True}


@pytest.fixture
def eng(store, fake_ha, tmp_path):
    load_seed(store, "starter")
    fake_ha.config["time_zone"] = "Etc/GMT+7"
    return make_engine(store, fake_ha, tmp_path)


def _try(eng, title: str, **body) -> dict:
    r = _client(eng).post("/api/rules/try-event", json={"title": title, "date": ISO, **body})
    assert r.status_code == 200, r.text
    return r.json()


def _said_of(tried: dict) -> dict[str, tuple[str, str]]:
    return {r["id"]: (r["answer"], r["why"]) for r in tried["rules"]}


def _coming(eng) -> dict:
    r = _client(eng).get("/api/rules/coming")
    assert r.status_code == 200, r.text
    return r.json()


def _events_of(coming: dict) -> dict[str, list[tuple]]:
    return {r["id"]: [(e["date"], e["title"], e["takes"]) for e in r["events"]] for r in coming["rules"]}


def _on(n: int) -> str:
    return (DAY + timedelta(days=n)).isoformat()


def _pause(rule: TemplateRule) -> TemplateRule:
    return rule.model_copy(update={"enabled": False})


# ---------------------------------------------------------------------------------------------------- try an event


async def test_each_rule_says_what_it_makes_of_an_event(eng, fake_ha):
    _site(eng, GUESTS, BOOKED, WEEKDAYS)
    fake_ha.set("input_boolean.guests", "on")  # (never read here: the rule on it is told on the day)
    standard = {"enabled": True, "template": "Standard day"}
    assert _try(eng, "Group visit") == {
        "date": "2026-09-22",
        "pick": None,
        "rules": [
            {"id": "guests", "name": "Guests", **standard, "answer": "cannot tell", "why": ON_THE_DAY, "counts": False},
            {"id": "booked", "name": "Booked", **standard, "answer": "holds", "why": "calendar: Group visit", "counts": True},
            {"id": "weekdays", "name": "Weekdays", "enabled": True, "template": "Vacant", "answer": "holds", "why": "Tuesday", "counts": False},
        ],
        "winner": "booked",
        "runs": "Standard day",
    }


async def test_with_no_rule_that_holds_the_default_runs_and_a_rule_may_run_nothing(eng, fake_ha):
    nothing = TemplateRule(id="nothing", name="Nothing", template_id=None, conditions=[_cal("closed")])
    _site(eng, nothing, default="vacant")
    tried = _try(eng, "Group visit")
    assert _said_of(tried) == {"nothing": ("does not hold", "no matching event")} and tried["rules"][0]["template"] is None
    assert (tried["winner"], tried["runs"]) == (None, "Vacant")
    tried = _try(eng, "Closed for the week")
    assert (tried["winner"], tried["runs"]) == ("nothing", None)
    _site(eng, default=None)
    assert _try(eng, "Group visit") == {"date": ISO, "pick": None, "rules": [], "winner": None, "runs": None}


async def test_a_paused_rule_is_shown_and_never_wins(eng, fake_ha):
    outside = TemplateRule(id="june", name="June", template_id="vacant", enabled=False, valid_from="06-01", valid_until="06-30")
    _site(eng, _pause(BOOKED), outside, WEEKDAYS)
    tried = _try(eng, "Group visit")
    assert _said_of(tried) == {
        "booked": ("holds", "calendar: Group visit"),
        "june": ("does not hold", "outside validity window"),
        "weekdays": ("holds", "Tuesday"),
    }
    assert [r["enabled"] for r in tried["rules"]] == [False, False, True]
    assert (tried["winner"], tried["runs"]) == ("weekdays", "Vacant")
    assert [r.enabled for r in eng.settings().rules] == [False, False, True]


@pytest.mark.parametrize(
    ("condition", "meets", "misses"),
    [
        (RuleCondition(field="location", terms=["north hall"]), {"location": "The North Hall"}, {"location": "The kitchen"}),
        (RuleCondition(field="description", match="regex", terms=[r"\d+ people"]), {"description": "For 40 people"}, {"description": "For people"}),
        (RuleCondition(all_day=True), {}, {"all_day": False}),
        (RuleCondition(all_day=False), {"all_day": False}, {"all_day": True}),
        (_cal(calendars=(SOUTH,)), {"calendar": SOUTH}, {"calendar": NORTH}),
    ],
    ids=["location", "description", "all day", "timed", "calendar"],
)
async def test_location_description_all_day_and_calendar_count(eng, fake_ha, condition, meets, misses):
    _site(eng, TemplateRule(id="r", name="R", template_id="standard_day", conditions=[condition]))
    assert _said_of(_try(eng, "Visit", **meets)) == {"r": ("holds", "calendar: Visit")}
    assert _said_of(_try(eng, "Visit", **misses)) == {"r": ("does not hold", "no matching event")}


async def test_with_no_calendar_chosen_the_event_is_on_every_one(eng, fake_ha):
    each = [TemplateRule(id=cal, name=cal, template_id="vacant", conditions=[_cal(calendars=(cal,))]) for cal in (NORTH, SOUTH)]
    _site(eng, *each)
    assert [r["answer"] for r in _try(eng, "Visit")["rules"]] == ["holds", "holds"]
    assert [r["answer"] for r in _try(eng, "Visit", calendar=NORTH)["rules"]] == ["holds", "does not hold"]


async def test_a_title_that_is_a_pick_says_what_it_switches(eng, fake_ha):
    _site(eng, GROUP, named=(GROUP_IN,))
    tried = _try(eng, "Cadence: vacant")
    assert tried["pick"] == {"word": "Vacant", "switches": [OFF]}
    assert _said_of(tried) == {"group": ("does not hold", "switched off by the calendar: Cadence: vacant")}
    assert (tried["winner"], tried["runs"]) == (None, "Vacant")
    tried = _try(eng, "Cadence: Occupied", calendar=SOUTH)
    assert tried["pick"] == {"word": "Occupied", "switches": [ON]}
    assert _said_of(tried) == {"group": ("holds", "switched on by the calendar: Cadence: Occupied")} and tried["winner"] == "group"


async def test_a_pick_is_an_event_too_and_both_are_said(eng, fake_ha):
    """A rule for any event on the calendar takes "Cadence: Vacant" for a booking: the trial says so beside what it switches."""
    _site(eng, GROUP, BOOKED, named=(GROUP_IN,))
    tried = _try(eng, "Cadence: Vacant")
    assert tried["pick"]["switches"] == [OFF]
    assert _said_of(tried) == {
        "group": ("does not hold", "switched off by the calendar: Cadence: Vacant"),
        "booked": ("holds", "calendar: Cadence: Vacant"),
    }
    assert tried["winner"] == "booked"


async def test_a_rule_says_whether_the_event_counts_for_it(eng, fake_ha):
    """By a calendar condition of its own, or of a named condition; not of one a pick switches, which is not told by its own
    conditions then. Whether the rule holds is another matter."""
    booked_in = GROUP_IN.model_copy(update={"id": "booked_in", "name": "Booked in", "on_words": [], "off_words": []})
    by_name = TemplateRule(id="by_name", name="By name", template_id="vacant", conditions=[_named("booked_in")])
    empty = TemplateRule(id="empty", name="Empty", template_id="vacant", conditions=[_cal(negate=True)])
    sunday = TemplateRule(id="sunday", name="Sunday", template_id="vacant", conditions=[_cal(), _weekdays(6)])
    _site(eng, GROUP, by_name, BOOKED, empty, sunday, WEEKDAYS, named=(GROUP_IN, booked_in))

    def counts(title: str, **body) -> dict[str, tuple[str, bool]]:
        return {r["id"]: (r["answer"], r["counts"]) for r in _try(eng, title, **body)["rules"]}

    beside = {"by_name": ("holds", True), "booked": ("holds", True), "empty": ("does not hold", False), "sunday": ("does not hold", True)}
    assert counts("Group visit") == {"group": ("holds", True), **beside, "weekdays": ("holds", False)}
    assert counts("Cadence: Occupied") == {"group": ("holds", False), **beside, "weekdays": ("holds", False)}
    assert not any(c for _, c in counts("Group visit", calendar=SOUTH).values())


async def test_a_pick_whose_word_no_condition_has_is_shown_as_switching_nothing(eng, fake_ha):
    _site(eng, GROUP, named=(GROUP_IN,))
    assert _try(eng, "Cadence: Vacnt")["pick"] == {"word": "Vacnt", "switches": []}
    _booking(fake_ha, DAY, "Cadence: Vacnt", SOUTH)
    await _tick(eng, DAY, 9, 0)
    coming = _coming(eng)
    assert coming["picks"] == [{"date": ISO, "calendar": SOUTH, "title": "Cadence: Vacnt", "word": "Vacnt", "switches": []}]
    assert _events_of(coming) == {"group": []}  # (on another calendar than the condition's own)


async def test_a_rule_that_reads_a_sensor_says_so_only_while_it_cannot_be_told(eng, fake_ha):
    """Through a named condition too. Where the event settles it, the reason is what settled it."""
    hosted = GROUP_IN.model_copy(update={"conditions": [_cal(), _sensor()]})
    _site(eng, GROUP, named=(hosted,))
    assert _said_of(_try(eng, "Group visit")) == {"group": ("cannot tell", ON_THE_DAY)}
    assert _said_of(_try(eng, "Group visit", calendar=SOUTH)) == {"group": ("does not hold", "no matching event")}
    assert _said_of(_try(eng, "Cadence: Occupied")) == {"group": ("holds", "switched on by the calendar: Cadence: Occupied")}


async def test_the_app_s_switches_do_not_colour_a_trial(eng, fake_ha):
    """Nor does what is on the calendar that day."""
    _site(eng, GROUP, named=(GROUP_IN,))
    _booking(fake_ha, DAY, "Cadence: Occupied", SOUTH)
    _booking(fake_ha, DAY, "Wedding")
    await _tick(eng, DAY, 9, 0)
    assert conditions.switch_condition(eng, "group_in", DAY, True)[0]
    assert _said_of(_try(eng, "Meeting", calendar=SOUTH)) == {"group": ("does not hold", "no matching event")}
    assert _said_of(_try(eng, "Cadence: Vacant")) == {"group": ("does not hold", "switched off by the calendar: Cadence: Vacant")}
    assert conditions.switch_condition(eng, "group_in", DAY, False)[0]
    assert _said_of(_try(eng, "Group visit")) == {"group": ("holds", "calendar: Group visit")}


async def test_the_day_tried_is_today_when_none_is_given_and_a_calendar_not_set_up_is_refused(eng, fake_ha):
    _site(eng, WEEKDAYS)
    _freeze(eng, _at(DAY, 9))
    c = _client(eng)
    r = c.post("/api/rules/try-event", json={"title": "Group visit"})
    assert r.status_code == 200 and r.json()["date"] == ISO
    saturday = c.post("/api/rules/try-event", json={"title": "Group visit", "date": _on(4)}).json()
    assert saturday["date"] == _on(4) and _said_of(saturday) == {"weekdays": ("does not hold", "Saturday")}
    r = c.post("/api/rules/try-event", json={"title": "Group visit", "calendar": "calendar.elsewhere"})
    assert (r.status_code, r.json()["detail"]) == (400, "unknown calendar: calendar.elsewhere")
    assert c.post("/api/rules/try-event", json={"title": "Group visit", "date": "tomorrow"}).status_code == 400
    assert c.post("/api/rules/try-event", json={}).status_code == 422


async def test_each_storyline_answers_with_its_own_rules(store, fake_ha, tmp_path):
    site = two._two(store, fake_ha, tmp_path)
    c = two._site_client(site)
    for query, first in (({}, "weekdays"), ({"storyline": "exterior"}, "x_every")):
        tried = c.post("/api/rules/try-event", params=query, json={"title": "Meeting", "date": ISO, "calendar": SOUTH})
        assert tried.status_code == 200 and tried.json()["winner"] == first
        coming = c.get("/api/rules/coming", params=query)
        assert coming.status_code == 200 and first in [r["id"] for r in coming.json()["rules"]]


# ---------------------------------------------------------------------------------------------------- on the calendar, the coming days


async def test_the_coming_days_list_each_rule_s_events(eng, fake_ha):
    """A three-day visit from Thursday: Saturday fails the rule's weekdays. The wedding over it on Friday has that day."""
    retreat = TemplateRule(id="retreat", name="Retreat", template_id="standard_day", conditions=[_cal("retreat")])
    _site(eng, WEDDING, VISITS, retreat, EVERY_DAY)
    _booking(fake_ha, DAY - timedelta(days=1), "Yesterday's visit")
    _booking(fake_ha, DAY, "First visit")
    _booking(fake_ha, DAY + timedelta(days=2), "Group visit", days=3)
    _booking(fake_ha, DAY + timedelta(days=3), "Wedding", SOUTH)
    _booking(fake_ha, DAY + timedelta(days=6), "Retreat", days=3)
    last = _on(DAYS_AHEAD)
    fake_ha.calendar_events.append({"calendar": NORTH, "summary": "Last visit", "start": f"{last}T10:00:00", "end": f"{last}T11:00:00"})
    _booking(fake_ha, DAY + timedelta(days=DAYS_AHEAD + 1), "Visit too far off")
    await _tick(eng, DAY, 9, 0)
    assert _decision(eng)[0] == "visits"
    coming = _coming(eng)
    assert (coming["from"], coming["to"], coming["unread"], coming["picks"]) == (ISO, _on(28), [], [])
    assert [(r["id"], r["name"], r["enabled"]) for r in coming["rules"]] == [
        ("wedding", "Wedding", True),
        ("visits", "Visits", True),
        ("retreat", "Retreat", True),
        ("every_day", "Every day", True),
    ]
    assert _events_of(coming) == {
        "wedding": [(_on(3), "Wedding", True)],
        "visits": [(ISO, "First visit", True), (_on(2), "Group visit", True), (_on(3), "Group visit", False), (_on(28), "Last visit", True)],
        "retreat": [(_on(n), "Retreat", True) for n in (6, 7, 8)],
        "every_day": [],
    }
    assert coming["rules"][0]["events"] == [{"date": _on(3), "calendar": SOUTH, "title": "Wedding", "all_day": True, "takes": True}]
    assert [e["all_day"] for e in coming["rules"][1]["events"]] == [True, True, True, False]


async def test_a_day_planned_by_hand_or_told_only_on_the_day_is_taken_by_no_rule(eng, fake_ha):
    """A rule that also reads a sensor does not fail ahead: its event is listed, and it does not have the day."""
    hosted = TemplateRule(id="hosted", name="Hosted", template_id="standard_day", conditions=[_cal("visit"), _sensor()])
    _site(eng, hosted, VISITS)
    _booking(fake_ha, DAY + timedelta(days=1), "Group visit", days=2)
    await _tick(eng, DAY, 9, 0)
    assert _client(eng).put(f"/api/plans/{_on(2)}", json={"date": _on(2), "template_id": "vacant"}).status_code == 200
    assert _events_of(_coming(eng)) == {
        "hosted": [(_on(1), "Group visit", False), (_on(2), "Group visit", False)],
        "visits": [(_on(1), "Group visit", True), (_on(2), "Group visit", False)],
    }


async def test_a_paused_rule_lists_what_it_would_match_and_takes_no_day(eng, fake_ha):
    _site(eng, _pause(BOOKED), VISITS)
    _booking(fake_ha, DAY + timedelta(days=1), "Group visit")
    await _tick(eng, DAY, 9, 0)
    coming = _coming(eng)
    assert [r["enabled"] for r in coming["rules"]] == [False, True]
    assert _events_of(coming) == {"booked": [(_on(1), "Group visit", False)], "visits": [(_on(1), "Group visit", True)]}


async def test_a_rule_paused_after_it_took_today_still_has_it(eng, fake_ha):
    _site(eng, BOOKED)
    _booking(fake_ha, DAY, "Group visit", days=2)
    await _tick(eng, DAY, 9, 0)
    s = eng.settings()
    s.rules = [_pause(BOOKED)]
    eng.save_settings(s)
    await _tick(eng, DAY, 13, 0)  # fixed: a rule paused now changes only the days to come
    coming = _coming(eng)
    assert not coming["rules"][0]["enabled"]
    assert _events_of(coming) == {"booked": [(ISO, "Group visit", True), (_on(1), "Group visit", False)]}


async def test_the_coming_picks_say_what_they_switched(eng, fake_ha):
    _site(eng, GROUP, BOOKED, named=(GROUP_IN,))
    for n, word in ((1, "Occupied"), (2, "Occupied"), (3, "Occupied"), (3, "vacant"), (4, "Vacant"), (4, "Vacant")):
        _booking(fake_ha, DAY + timedelta(days=n), f"Cadence: {word}", SOUTH)
    _booking(fake_ha, DAY + timedelta(days=5), "Cadence: Vacant")  # on the calendar the bookings are on
    await _tick(eng, DAY, 9, 0)
    assert conditions.switch_condition(eng, "group_in", DAY + timedelta(days=2), False)[0]
    coming = _coming(eng)
    assert coming["picks"][0] == {
        "date": _on(1),
        "calendar": SOUTH,
        "title": "Cadence: Occupied",
        "word": "Occupied",
        "switches": [{**ON, "used": True}],
    }
    assert [(p["date"], p["title"], p["word"], [(x["on"], x["used"]) for x in p["switches"]]) for p in coming["picks"]] == [
        (_on(1), "Cadence: Occupied", "Occupied", [(True, True)]),
        (_on(2), "Cadence: Occupied", "Occupied", [(True, False)]),  # the app's switch wins
        (_on(3), "Cadence: Occupied", "Occupied", [(True, True)]),
        (_on(3), "Cadence: vacant", "Vacant", [(False, False)]),  # "on" wins
        (_on(4), "Cadence: Vacant", "Vacant", [(False, True)]),  # on the calendar twice: said once
        (_on(5), "Cadence: Vacant", "Vacant", [(False, True)]),
    ]
    # Switched off, "Group" fails on the fifth day, and the rule for any event takes the pick for a booking.
    assert _events_of(coming) == {"group": [], "booked": [(_on(5), "Cadence: Vacant", True)]}


async def test_a_pick_is_no_event_of_the_rule_whose_condition_it_switches(eng, fake_ha):
    """As when it is tried alone. It is one for a rule that takes any event, and a booking on the same day is one for both."""
    _site(eng, GROUP, BOOKED, named=(GROUP_IN,))
    for n in (1, 2):
        _booking(fake_ha, DAY + timedelta(days=n), "Cadence: Occupied")
    _booking(fake_ha, DAY + timedelta(days=2), "Group visit")
    await _tick(eng, DAY, 9, 0)
    coming = _coming(eng)
    assert [(p["date"], p["switches"][0]["used"]) for p in coming["picks"]] == [(_on(1), True), (_on(2), True)]
    assert _events_of(coming) == {
        "group": [(_on(2), "Group visit", True)],
        "booked": [(_on(1), "Cadence: Occupied", False), (_on(2), "Cadence: Occupied", False), (_on(2), "Group visit", False)],
    }
    assert {r["id"]: r["counts"] for r in _try(eng, "Cadence: Occupied")["rules"]} == {"group": False, "booked": True}


async def test_a_day_a_rule_has_through_a_pick_alone_is_said(eng, fake_ha):
    """Not where an event of the rule is listed for the day, where it does not have the day, where the app's switch wins over the
    pick, or where a pick only left the day to it: "Weekdays" has the day "Group" was switched off for. By a pick that switches
    off too, for a rule that wants just that."""
    empty = TemplateRule(id="empty", name="Empty", template_id="vacant", conditions=[_named("group_in", negate=True), _weekdays(6)])
    _site(eng, empty, GROUP, WEEKDAYS, named=(GROUP_IN,))
    for n, title in ((1, "Cadence: Occupied"), (2, "Cadence: Occupied"), (2, "Group visit"), (3, "Cadence: Vacant"), (5, "Cadence: Vacant")):
        _booking(fake_ha, DAY + timedelta(days=n), title, SOUTH if "Cadence" in title else NORTH)
    _booking(fake_ha, DAY + timedelta(days=6), "Cadence: Occupied", SOUTH, days=2)
    await _tick(eng, DAY, 9, 0)
    assert _client(eng).put(f"/api/plans/{_on(6)}", json={"date": _on(6), "template_id": "vacant"}).status_code == 200
    assert conditions.switch_condition(eng, "group_in", DAY + timedelta(days=7), True)[0]
    assert eng.decision.decide(DAY + timedelta(days=7), eng.settings(), None).rule_id == "group"
    coming = _coming(eng)
    assert {r["id"]: r["by_pick"] for r in coming["rules"]} == {"empty": [_on(5)], "group": [_on(1)], "weekdays": []}
    assert _events_of(coming) == {"empty": [], "group": [(_on(2), "Group visit", True)], "weekdays": []}


async def test_a_pick_turned_round_once_today_is_fixed_is_not_how_a_rule_has_it(eng, fake_ha):
    """"Group" took today through "Cadence: Occupied". That becomes "Cadence: Vacant" too late to change the day."""
    _site(eng, GROUP, named=(GROUP_IN,))
    _booking(fake_ha, DAY, "Cadence: Occupied", SOUTH)
    await _tick(eng, DAY, 9, 0)
    assert _coming(eng)["rules"][0]["by_pick"] == [ISO]
    _cancel(fake_ha, "Cadence: Occupied")
    _booking(fake_ha, DAY, "Cadence: Vacant", SOUTH)
    _stale(eng)
    await _tick(eng, DAY, 13, 0)
    assert _decision(eng)[0] == "group" and _coming(eng)["rules"][0]["by_pick"] == []


async def test_while_a_calendar_cannot_be_read_what_it_last_said_is_listed_and_marked(eng, fake_ha):
    """As the rules go by it: for 48 hours, and not a day longer. The other calendar's events carry no mark."""
    _site(eng, WEDDING, VISITS, named=(GROUP_IN,))
    for n in (1, 3):
        _booking(fake_ha, DAY + timedelta(days=n), "Wedding", SOUTH)
        _booking(fake_ha, DAY + timedelta(days=n), "Cadence: Occupied", SOUTH)
        _booking(fake_ha, DAY + timedelta(days=n), "Group visit")
    await _tick(eng, DAY, 9, 0)
    fake_ha.unanswered_calendars.add(SOUTH)
    _stale(eng)
    await _tick(eng, DAY, 9, 20)
    coming = _coming(eng)
    assert coming["unread"] == []
    wedding = {"calendar": SOUTH, "title": "Wedding", "all_day": True, "takes": True, "as_last_known": True}
    assert coming["rules"][0]["events"] == [{"date": _on(1), **wedding}, {"date": _on(3), **wedding}]
    visit = {"calendar": NORTH, "title": "Group visit", "all_day": True, "takes": False}
    assert coming["rules"][1]["events"] == [{"date": _on(1), **visit}, {"date": _on(3), **visit}]
    assert [(p["date"], p["as_last_known"], p["switches"][0]["used"]) for p in coming["picks"]] == [(_on(1), True, True), (_on(3), True, True)]
    _stale(eng)
    await _tick(eng, DAY + timedelta(days=2), 9, 20)
    coming = _coming(eng)
    assert coming["unread"] == [SOUTH] and coming["picks"] == []
    assert _events_of(coming) == {"wedding": [], "visits": [(_on(3), "Group visit", True)]}  # as the Planner predicts that day
    assert eng.decision.decide(DAY + timedelta(days=3), eng.settings(), None).pending[0].rule_id == "wedding"


async def test_while_home_assistant_is_away_every_calendar_is_as_it_last_said(eng, fake_ha):
    _site(eng, BOOKED)
    _booking(fake_ha, DAY, "Group visit", days=2)
    await _tick(eng, DAY, 9, 0)
    fake_ha.connected.clear()
    _stale(eng)
    await _tick(eng, DAY, 9, 20)
    coming = _coming(eng)
    assert coming["unread"] == []
    assert [(e["date"], e["takes"], e["as_last_known"]) for e in coming["rules"][0]["events"]] == [(ISO, True, True), (_on(1), True, True)]


async def test_before_anything_was_read_every_calendar_is_unread(eng, fake_ha):
    _site(eng, BOOKED, EVERY_DAY)
    _booking(fake_ha, DAY, "Group visit")
    fake_ha.connected.clear()
    eng.place.where = None
    _freeze(eng, _at(DAY, 9))
    coming = _coming(eng)
    assert coming["unread"] == [NORTH, SOUTH] and coming["picks"] == [] and _events_of(coming) == {"booked": [], "every_day": []}


# ---------------------------------------------------------------------------------------------------- they only read


def _nothing(*_a, **_k):
    raise AssertionError("a checking tool only reads the rules and the calendars")


async def test_today_while_no_rule_has_it_yet_is_listed_with_no_sensor_read(eng, fake_ha, monkeypatch):
    hosted = TemplateRule(id="hosted", name="Hosted", template_id="standard_day", conditions=[_cal("visit"), _sensor()])
    _site(eng, hosted)
    _booking(fake_ha, DAY, "Group visit")
    await _tick(eng, DAY, 9, 0)
    assert eng.plan(DAY) is None
    monkeypatch.setattr(eng.sensors, "state", _nothing)
    assert _events_of(_coming(eng)) == {"hosted": [(ISO, "Group visit", False)]}


@pytest.mark.parametrize("asked", [False, True])
async def test_nothing_is_asked_written_or_left_to_ask(eng, fake_ha, store, monkeypatch, asked):
    _site(eng, GUESTS, GROUP, BOOKED, _pause(WEDDING), WEEKDAYS, named=(GROUP_IN,))
    fake_ha.unanswered_calendars.add(SOUTH)
    _booking(fake_ha, DAY, "Group visit", days=3)
    _booking(fake_ha, DAY + timedelta(days=1), "Cadence: Vacant")
    await _tick(eng, DAY, 9, 0)
    eng.calendars.asked = asked

    for name in ("put", "delete"):
        monkeypatch.setattr(store, name, _nothing)
    monkeypatch.setattr(eng.sensors, "state", _nothing)
    monkeypatch.setattr(fake_ha, "numeric", _nothing)
    stands = (
        "calendars.calendar_cache",
        "calendars.last_read",
        "rules_today.judged",
        "rules_today.judged_on",
        "fixed_day.compared",
        "fixed_day.says",
        "calendars.tried_at",
        "rules_today.hand_seen",
    )

    def _state() -> tuple:
        return len(fake_ha.calls), len(fake_ha.posted), len(eng.events), eng.calendars.asked, {k: repr(attrgetter(k)(eng)) for k in stands}

    before = _state()
    tried, coming = _try(eng, "Cadence: Vacant"), _coming(eng)
    assert _state() == before and before[3] is asked
    assert coming["unread"] == [SOUTH] and tried["winner"] == "booked"
    assert _events_of(coming)["group"][0] == (ISO, "Group visit", True) and _events_of(coming)["booked"][0] == (ISO, "Group visit", False)


# ---------------------------------------------------------------------------------------------------- one matcher


def _ev(calendar: str, summary: str, **more) -> dict:
    return {"calendar": calendar, "summary": summary, "all_day": True, **more}


def test_the_first_match_and_its_reason_are_as_before():
    """What the judging goes by, over the day's one list and over the calendars apart, is the first of what the condition
    matches: in the list's order; by calendar, in the condition's own order, or the read's when it names none."""
    north, south = _ev("n", "North visit"), _ev("s", "South visit")
    any_of, south_first = RuleCondition(terms=["visit"]), RuleCondition(terms=["visit"], calendars=["s", "n"])
    first_north, first_south = (True, "calendar: North visit"), (True, "calendar: South visit")
    for cond in (any_of, south_first):
        assert _calendar(cond, [north, south]) == first_north
        assert _calendar(cond, [south, north]) == first_south
    assert _calendar(any_of, {"n": [north], "s": [south]}) == first_north
    assert _calendar(any_of, {"s": [south], "n": [north]}) == first_south
    assert _calendar(south_first, {"n": [north], "s": [south]}) == first_south
    # A calendar not read: a match on another still counts, and without one it cannot be told.
    assert _calendar(any_of, {"n": None, "s": [south]}) == first_south
    assert _calendar(any_of, {"n": None, "s": []}) == (None, 'the calendar "n" could not be read')
    assert _calendar(south_first, {}) == (None, "the calendar could not be read")
    assert _calendar(RuleCondition(calendars=["n"]), [south]) == (False, "no matching event")
    assert _calendar(RuleCondition(calendars=["n"]), {"n": [], "s": None}) == (False, "no matching event")
    assert _calendar(any_of, None) == (False, "no matching event")


def test_every_event_a_condition_matches_in_the_order_looked_at():
    north, south, other = _ev("n", "North visit"), _ev("s", "South visit"), _ev("n", "Choir")
    cond = RuleCondition(terms=["visit"])
    assert list(matching_events(cond, [south, other, north])) == [(south, "calendar: South visit"), (north, "calendar: North visit")]
    by_calendar = {"n": [other, north], "s": [south], "x": None}
    assert [ev for ev, _ in matching_events(cond, by_calendar)] == [north, south]
    assert [ev for ev, _ in matching_events(RuleCondition(calendars=["s", "x", "n"]), by_calendar)] == [south, other, north]
    assert list(matching_events(cond, None)) == [] == list(matching_events(cond, {"n": None}))


def test_the_events_of_a_rule_are_those_its_conditions_ask_for_each_once():
    """Its own conditions' and those of the named ones it uses; what must not be there is no match, on either level."""
    visit, wedding, choir = _ev("n", "Visit"), _ev("n", "Wedding visit"), _ev("n", "Choir")
    events = [visit, wedding, choir, _ev("n", "Visit")]
    named = {
        "party": NamedCondition(id="party", name="Party", conditions=[_any("wedding"), _any("choir", negate=True), _weekdays()]),
        "sung": NamedCondition(id="sung", name="Sung", conditions=[_any("choir")]),
    }

    def of(*conditions: RuleCondition) -> list[dict]:
        return rule_events(TemplateRule(id="r", name="R", conditions=list(conditions)), events, named)

    assert of(_any("visit"), _any("wedding")) == [visit, wedding, visit]  # two events alike are two events
    assert of(_named("party"), _any("wedding")) == [wedding]
    assert of(_named("sung", negate=True), _any("choir", negate=True), _weekdays(), _sensor(), _named("gone")) == []
    assert rule_events(TemplateRule(id="r", name="R", conditions=[_any("visit")]), None, named) == []


def _any(*terms: str, negate: bool = False) -> RuleCondition:
    return _cal(*terms, calendars=(), negate=negate)
