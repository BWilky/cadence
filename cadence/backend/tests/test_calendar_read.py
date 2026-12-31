"""Calendars that cannot be read: a calendar Home Assistant did not answer for is "cannot tell", never "no event".

The engine keeps, for each day, each calendar's events or the fact that it was not read, and gives the rules exactly that
(`rules.Events`); a site whose calendars all answer is read exactly as before."""

from __future__ import annotations

import json
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from cadence.engine.day import decision
from cadence.models import Chapter, ChapterMusic, ChapterStart, MusicChoice, RuleCondition, TemplateRule
from cadence.seed import load_seed
from cadence.services import day_views, rule_checks

from .conftest import make_engine
from .test_engine import _configure, _freeze, _security_template

TZ = ZoneInfo("Etc/GMT+7")
ALPHA = "calendar.alpha_bookings"
BETA = "calendar.beta_events"
DAY = date(2026, 9, 22)  # a Tuesday


@pytest.fixture
def eng(store, fake_ha, tmp_path):
    load_seed(store, "starter")
    fake_ha.config["time_zone"] = "Etc/GMT+7"
    return make_engine(store, fake_ha, tmp_path)


def _at(d: date, hh: int, mm: int) -> datetime:
    return datetime(d.year, d.month, d.day, hh, mm, tzinfo=TZ)


def _cal(*terms: str, calendars: tuple[str, ...] = (), negate: bool = False, all_day: bool | None = None) -> RuleCondition:
    return RuleCondition(kind="calendar", terms=list(terms), calendars=list(calendars), negate=negate, all_day=all_day)


def _site(eng, *rules: TemplateRule, calendars: tuple[str, ...] = (ALPHA, BETA), default: str | None = "standard_day") -> None:
    _configure(eng, eng.ha)
    _security_template(eng)
    s = eng.settings()
    s.calendars = list(calendars)
    s.rules = list(rules)
    s.default_template_id = default
    eng.save_settings(s)


def _all_day(fake_ha, calendar: str, day: date, summary: str, days: int = 1) -> None:
    end = (day + timedelta(days=days)).isoformat()
    fake_ha.calendar_events.append({"calendar": calendar, "summary": summary, "start": day.isoformat(), "end": end})


def _fetches(fake_ha) -> list[tuple]:
    return [c for c in fake_ha.calls if c[:2] == ("calendar", "get_events")]


def _activity(eng, *kinds: str) -> list[tuple[str, str, str]]:
    return [
        (e["entry"]["level"], e["entry"]["kind"], e["entry"]["message"]) for e in eng.events if e.get("type") == "log" and e["entry"]["kind"] in kinds
    ]


def _age(eng, seconds: float) -> None:
    """Every cached day read `seconds` earlier than it was."""
    for k, (t, v) in list(eng.calendars.calendar_cache.items()):
        eng.calendars.calendar_cache[k] = (t - seconds, v)


def _ids(matches) -> list[str]:
    return [m.rule_id for m in matches]


# ---------------------------------------------------------------------------------------------------- as before


async def test_calendars_that_always_answer_are_read_as_before(eng, fake_ha):
    """Cross-check, written to run at the commit before this change too: a site with calendar rules whose calendars always
    answer makes the same calls, at the same moments, and reaches the same decisions, reasons, previews, music choices and
    Activity lines. (Two calendars both match on one day, for a rule that lists them in the other order.)"""
    fridays = TemplateRule(
        id="fridays",
        name="Fridays",
        template_id="vacant",
        conditions=[_cal("retreat", calendars=(BETA, ALPHA)), RuleCondition(kind="weekday", weekdays=[4])],
    )
    retreat = TemplateRule(
        id="retreat", name="Retreat", template_id="standard_day", conditions=[_cal("retreat", calendars=(ALPHA,))], set_occupied=True, note="Retreat"
    )
    choir = TemplateRule(id="choir", name="Choir", template_id="standard_day", conditions=[_cal(calendars=(BETA,), all_day=True)])
    quiet = TemplateRule(
        id="quiet", name="Quiet Sunday", template_id="vacant", conditions=[_cal(negate=True), RuleCondition(kind="weekday", weekdays=[6])]
    )
    guests = TemplateRule(
        id="guests", name="Guests", template_id="standard_day", conditions=[RuleCondition(kind="entity", entity_id="input_boolean.guests")]
    )
    _site(eng, fridays, retreat, choir, quiet, guests)
    fake_ha.set("input_boolean.guests", "off", 3600)
    _all_day(fake_ha, ALPHA, DAY, "Spring retreat")
    _all_day(fake_ha, BETA, DAY + timedelta(days=1), "Choir")
    fake_ha.calendar_events.append(
        {"calendar": BETA, "summary": "Retreat planning", "start": "2026-09-25T10:00:00-07:00", "end": "2026-09-25T11:00:00-07:00"}
    )
    _all_day(fake_ha, ALPHA, DAY + timedelta(days=3), "Retreat weekend", days=3)
    music = Chapter(
        id="m",
        name="M",
        start=ChapterStart(kind="clock", time="09:00"),
        music=ChapterMusic(
            choices=[
                MusicChoice(id="choir", name="Choir", when=[_cal("choir", calendars=(BETA,))]),
                MusicChoice(id="none", name="Nothing on", when=[_cal(negate=True)]),
            ]
        ),
    )
    trace: list = []

    def step(name: str) -> None:
        trace.append([name, len(_fetches(fake_ha))])

    def decision(d: date) -> list | None:
        p = eng.plan(d)
        dec = p.decision if p else None
        return [dec.rule_id, dec.template_id, dec.why, dec.matched, p.occupied, p.notes] if dec else None

    _freeze(eng, _at(DAY, 0, 5))
    await eng.tick()
    step("first tick")
    trace.append(decision(DAY))
    _freeze(eng, _at(DAY, 0, 6))
    await eng.tick()
    step("fresh")
    _age(eng, 901)
    _freeze(eng, _at(DAY, 0, 21))
    await eng.tick()
    step("stale")
    for v in await day_views.day_views(eng, DAY, DAY + timedelta(days=12)):
        trace.append(
            [
                v.date,
                v.template_kind,
                v.template_id,
                v.template_reason,
                _ids(v.pending_rules),
                [(c.rule_id, c.why) for c in v.conflicts],
                v.predicted,
                v.decided,
                [e["summary"] for e in v.events],
                v.occupied,
            ]
        )
    step("day views")
    for r in (fridays, retreat, choir, quiet):
        trace.append([r.id, await rule_checks.preview_rule(eng, r, DAY - timedelta(days=1), DAY + timedelta(days=13))])
    step("previews")
    s = eng.settings()
    trace.append(
        [(d.isoformat(), (c.id if (c := eng.choices.music(music, d, s, live=False)) else None)) for d in (DAY + timedelta(days=n) for n in range(13))]
    )
    for n in range(-1, 14):
        m, p = eng.decision.match_rules(DAY + timedelta(days=n), s, live=False)
        trace.append([n, [(x.rule_id, x.why) for x in m], [(x.rule_id, x.why) for x in p]])
    _all_day(fake_ha, BETA, DAY + timedelta(days=2), "Choir extra")
    _freeze(eng, _at(DAY + timedelta(days=1), 0, 5))
    await eng.tick()
    step("next day")
    trace.append(decision(DAY + timedelta(days=1)))
    trace.append([[c[2], c[3]] for c in _fetches(fake_ha)])
    trace.append([list(x) for x in _activity(eng, "rule", "calendar")])
    trace = json.loads(json.dumps(trace))
    assert trace == AS_BEFORE


# Recorded at the commit before this change (3d7710a) by the test above, and checked there again after it (see the report).
AS_BEFORE = [
    ["first tick", 1],
    ["retreat", "standard_day", "calendar: Spring retreat", ["retreat"], True, "Retreat"],
    ["fresh", 1],
    ["stale", 2],
    ["2026-09-22", "rule", "standard_day", "Retreat · calendar: Spring retreat", [], [], False, True, ["Spring retreat"], True],
    ["2026-09-23", "rule", "standard_day", "Choir · calendar: Choir", [], [], True, False, ["Choir"], True],
    ["2026-09-24", "default", "standard_day", "default", ["guests"], [], True, False, [], True],
    [
        "2026-09-25",
        "rule",
        "vacant",
        "Fridays · calendar: Retreat weekend; Friday",
        [],
        [["retreat", "calendar: Retreat weekend"]],
        True,
        False,
        ["Retreat weekend", "Retreat planning"],
        True,
    ],
    ["2026-09-26", "rule", "standard_day", "Retreat · calendar: Retreat weekend", [], [], True, False, ["Retreat weekend"], True],
    ["2026-09-27", "rule", "standard_day", "Retreat · calendar: Retreat weekend", [], [], True, False, ["Retreat weekend"], True],
    ["2026-09-28", "default", "standard_day", "default", ["guests"], [], True, False, [], True],
    ["2026-09-29", "default", "standard_day", "default", ["guests"], [], True, False, [], True],
    ["2026-09-30", "default", "standard_day", "default", ["guests"], [], True, False, [], True],
    ["2026-10-01", "default", "standard_day", "default", ["guests"], [], True, False, [], True],
    ["2026-10-02", "default", "standard_day", "default", ["guests"], [], True, False, [], True],
    ["2026-10-03", "default", "standard_day", "default", ["guests"], [], True, False, [], True],
    ["2026-10-04", "rule", "vacant", "Quiet Sunday · no matching event; Sunday", [], [], True, False, [], True],
    ["day views", 3],
    ["fridays", [{"date": "2026-09-25", "day_of": False, "why": "calendar: Retreat weekend; Friday"}]],
    [
        "retreat",
        [
            {"date": "2026-09-22", "day_of": False, "why": "calendar: Spring retreat"},
            {"date": "2026-09-25", "day_of": False, "why": "calendar: Retreat weekend"},
            {"date": "2026-09-26", "day_of": False, "why": "calendar: Retreat weekend"},
            {"date": "2026-09-27", "day_of": False, "why": "calendar: Retreat weekend"},
        ],
    ],
    ["choir", [{"date": "2026-09-23", "day_of": False, "why": "calendar: Choir"}]],
    ["quiet", [{"date": "2026-10-04", "day_of": False, "why": "no matching event; Sunday"}]],
    ["previews", 7],
    [
        ["2026-09-22", None],
        ["2026-09-23", "choir"],
        ["2026-09-24", "none"],
        ["2026-09-25", None],
        ["2026-09-26", None],
        ["2026-09-27", None],
        ["2026-09-28", "none"],
        ["2026-09-29", "none"],
        ["2026-09-30", "none"],
        ["2026-10-01", "none"],
        ["2026-10-02", "none"],
        ["2026-10-03", "none"],
        ["2026-10-04", "none"],
    ],
    [-1, [], [["guests", "input_boolean.guests is on"]]],
    [0, [["retreat", "calendar: Spring retreat"]], [["guests", "input_boolean.guests is on"]]],
    [1, [["choir", "calendar: Choir"]], [["guests", "input_boolean.guests is on"]]],
    [2, [], [["guests", "input_boolean.guests is on"]]],
    [3, [["fridays", "calendar: Retreat weekend; Friday"], ["retreat", "calendar: Retreat weekend"]], [["guests", "input_boolean.guests is on"]]],
    [4, [["retreat", "calendar: Retreat weekend"]], [["guests", "input_boolean.guests is on"]]],
    [5, [["retreat", "calendar: Retreat weekend"]], [["guests", "input_boolean.guests is on"]]],
    [6, [], [["guests", "input_boolean.guests is on"]]],
    [7, [], [["guests", "input_boolean.guests is on"]]],
    [8, [], [["guests", "input_boolean.guests is on"]]],
    [9, [], [["guests", "input_boolean.guests is on"]]],
    [10, [], [["guests", "input_boolean.guests is on"]]],
    [11, [], [["guests", "input_boolean.guests is on"]]],
    [12, [["quiet", "no matching event; Sunday"]], [["guests", "input_boolean.guests is on"]]],
    [13, [], [["guests", "input_boolean.guests is on"]]],
    ["next day", 8],
    ["choir", "standard_day", "calendar: Choir", ["choir"], None, ""],
    [
        [
            {"entity_id": ["calendar.alpha_bookings", "calendar.beta_events"]},
            {"end_date_time": "2026-10-21T00:00:00-07:00", "start_date_time": "2026-09-21T00:00:00-07:00"},
        ],
        [
            {"entity_id": ["calendar.alpha_bookings", "calendar.beta_events"]},
            {"end_date_time": "2026-10-21T00:00:00-07:00", "start_date_time": "2026-09-21T00:00:00-07:00"},
        ],
        [
            {"entity_id": ["calendar.alpha_bookings", "calendar.beta_events"]},
            {"end_date_time": "2026-10-05T00:00:00-07:00", "start_date_time": "2026-09-22T00:00:00-07:00"},
        ],
        [
            {"entity_id": ["calendar.alpha_bookings", "calendar.beta_events"]},
            {"end_date_time": "2026-10-06T00:00:00-07:00", "start_date_time": "2026-09-21T00:00:00-07:00"},
        ],
        [
            {"entity_id": ["calendar.alpha_bookings", "calendar.beta_events"]},
            {"end_date_time": "2026-10-06T00:00:00-07:00", "start_date_time": "2026-09-21T00:00:00-07:00"},
        ],
        [
            {"entity_id": ["calendar.alpha_bookings", "calendar.beta_events"]},
            {"end_date_time": "2026-10-06T00:00:00-07:00", "start_date_time": "2026-09-21T00:00:00-07:00"},
        ],
        [
            {"entity_id": ["calendar.alpha_bookings", "calendar.beta_events"]},
            {"end_date_time": "2026-10-06T00:00:00-07:00", "start_date_time": "2026-09-21T00:00:00-07:00"},
        ],
        [
            {"entity_id": ["calendar.alpha_bookings", "calendar.beta_events"]},
            {"end_date_time": "2026-10-22T00:00:00-07:00", "start_date_time": "2026-09-22T00:00:00-07:00"},
        ],
    ],
    [
        ["info", "rule", "'Retreat' takes 2026-09-22: Standard day (calendar: Spring retreat)"],
        ["info", "rule", "'Choir' takes 2026-09-23: Standard day (calendar: Choir)"],
    ],
]


# ---------------------------------------------------------------------------------------------------- not read


def _rules_seen(monkeypatch) -> list[tuple[str, date, object]]:
    """What the engine gives the rules: (rule id, day, the events argument), for every rule it judges."""
    seen: list[tuple[str, date, object]] = []
    real = decision.match_rule

    def spy(rule, day, events, *args, **kwargs):
        seen.append((rule.id, day, events))
        return real(rule, day, events, *args, **kwargs)

    for module in (decision, rule_checks):  # (the day's judging, and the rule preview's)
        monkeypatch.setattr(module, "match_rule", spy)
    return seen


RETREAT = TemplateRule(id="retreat", name="Retreat", template_id="vacant", conditions=[_cal("retreat", calendars=(ALPHA,))])
CHOIR = TemplateRule(id="choir", name="Choir", template_id="vacant", conditions=[_cal(calendars=(BETA,))])
QUIET = TemplateRule(id="quiet", name="Nothing booked", template_id="vacant", conditions=[_cal(negate=True)])
BETA_UNREAD = f'the calendar "{BETA}" could not be read'
BETA_OUT = f'The calendar "{BETA}" could not be read'
BETA_BACK = f'The calendar "{BETA}" is being read again'


async def test_a_calendar_left_out_of_the_answer_is_not_read(eng, fake_ha, monkeypatch):
    _site(eng, RETREAT, CHOIR)
    _all_day(fake_ha, ALPHA, DAY, "Spring retreat")
    fake_ha.unanswered_calendars.add(BETA)
    _freeze(eng, _at(DAY, 0, 5))
    await eng.tick()
    assert len(_fetches(fake_ha)) == 1
    when, per = eng.calendars.calendar_cache[DAY.isoformat()]
    assert per == {ALPHA: [{**per[ALPHA][0], "summary": "Spring retreat"}], BETA: None}
    seen = _rules_seen(monkeypatch)
    matches, pending = eng.decision.match_rules(DAY + timedelta(days=1), eng.settings(), live=False)
    assert matches == [] and [(p.rule_id, p.why) for p in pending] == [("choir", BETA_UNREAD)]  # cannot tell, not "does not hold"
    assert seen == [("retreat", DAY + timedelta(days=1), {ALPHA: [], BETA: None}), ("choir", DAY + timedelta(days=1), {ALPHA: [], BETA: None})]
    matches, pending = eng.decision.match_rules(DAY, eng.settings(), live=False)
    assert _ids(matches) == ["retreat"] and _ids(pending) == ["choir"]  # the calendar that answered is read as ever


@pytest.mark.parametrize("state", ["unavailable", "unknown"])
async def test_a_calendar_unavailable_or_unknown_is_not_read(eng, fake_ha, state):
    """Home Assistant leaves an unavailable calendar out of its answer; one whose state is unknown is answered for, but
    what it says is not taken."""
    _site(eng, RETREAT, CHOIR)
    fake_ha.set(BETA, state)
    _all_day(fake_ha, BETA, DAY, "Choir")
    _freeze(eng, _at(DAY, 0, 5))
    await eng.tick()
    assert eng.calendars.calendar_cache[DAY.isoformat()][1] == {ALPHA: [], BETA: None}
    _, pending = eng.decision.match_rules(DAY + timedelta(days=1), eng.settings(), live=False)
    assert [(p.rule_id, p.why) for p in pending] == [("choir", BETA_UNREAD)]
    assert eng.plan(DAY) is None  # the choir rule did not take the day


async def test_a_rule_that_cannot_tell_does_not_take_the_day_until_the_calendar_answers(eng, fake_ha):
    """ "Nothing booked" on a day one calendar could not be read: before, it read as no event and the rule took the day."""
    _site(eng, QUIET)
    fake_ha.unanswered_calendars.add(BETA)
    _freeze(eng, _at(DAY, 0, 5))
    await eng.tick()
    assert eng.plan(DAY) is None and eng.last_status.template_kind == "default"
    assert _activity(eng, "rule") == []
    views = await day_views.day_views(eng, DAY, DAY)
    assert _ids(views[0].pending_rules) == ["quiet"] and views[0].pending_rules[0].why == BETA_UNREAD
    fake_ha.unanswered_calendars.clear()
    _freeze(eng, _at(DAY, 0, 6))
    await eng.tick()  # read again at once, not in 15 minutes
    assert eng.plan(DAY).decision.rule_id == "quiet"
    assert _activity(eng, "rule") == [("info", "rule", "'Nothing booked' takes 2026-09-22: Vacant (no matching event)")]


async def _tick_every(eng, fake_ha, start: datetime, seconds: int, step: int = 5, *engines) -> list[int]:
    """Tick every `step` seconds from `start` for `seconds` (the end not included); the offsets of the ticks that called."""
    called = []
    for t in range(0, seconds, step):
        before = len(_fetches(fake_ha))
        for e in (eng, *engines):
            _freeze(e, start + timedelta(seconds=t))
            await e.tick()
        if len(_fetches(fake_ha)) > before:
            called.append(t)
    return called


async def test_a_calendar_not_read_is_asked_for_again_once_a_minute_until_it_answers(eng, fake_ha):
    """A calendar gone for good, read by a rule: ten minutes of ticks every five seconds make ten calls, a minute apart
    (not 120). Once it answers, the rule is judged within the minute, and the days live their 15 minutes again."""
    choir = TemplateRule(id="choir", name="Choir", template_id="vacant", conditions=[_cal("choir", calendars=(BETA,))])
    _site(eng, choir)
    fake_ha.unanswered_calendars.add(BETA)
    called = await _tick_every(eng, fake_ha, _at(DAY, 0, 5), 600)
    assert called == list(range(0, 600, 60))  # the first read (a day not read), then once a minute
    _all_day(fake_ha, BETA, DAY, "Choir")
    fake_ha.unanswered_calendars.clear()
    assert eng.plan(DAY) is None
    called = await _tick_every(eng, fake_ha, _at(DAY, 0, 15), 180)
    assert called == [0]  # the minute since the last call was up: asked at once, then not again
    assert eng.plan(DAY).decision.rule_id == "choir"
    assert _activity(eng, "calendar") == [("warning", "calendar", BETA_OUT), ("info", "calendar", BETA_BACK)]  # once an outage


async def test_a_calendar_not_read_that_no_condition_reads_is_not_asked_for_again(eng, fake_ha):
    _site(eng, RETREAT)  # reads alpha only; beta is gone
    fake_ha.unanswered_calendars.add(BETA)
    assert await _tick_every(eng, fake_ha, _at(DAY, 0, 5), 600) == [0]


async def test_once_a_minute_slows_nothing_else(eng, fake_ha):
    """The limit is on asking again for a calendar not read, only: a day past its 15 minutes, a failing call, the first
    tick after Home Assistant is back, a new date, and the Planner's and the preview's own calls are as before."""
    _site(eng, CHOIR)
    fake_ha.unanswered_calendars.add(BETA)
    start = _at(DAY, 23, 59)
    assert await _tick_every(eng, fake_ha, start, 10) == [0]
    _age(eng, 901)
    assert await _tick_every(eng, fake_ha, start + timedelta(seconds=10), 5) == [0]  # stale: asked at once
    await day_views.day_views(eng, DAY, DAY)
    await rule_checks.preview_rule(eng, CHOIR, DAY, DAY)
    assert len(_fetches(fake_ha)) == 4  # the Planner and the preview ask as before
    tried = []
    fake_ha.failing[("calendar", "get_events")] = lambda target, data: tried.append(data) or "boom"
    _age(eng, 901)
    await _tick_every(eng, fake_ha, start + timedelta(seconds=15), 15)
    assert len(tried) == 3  # a failing call is tried on every tick
    del fake_ha.failing[("calendar", "get_events")]
    await _tick_every(eng, fake_ha, start + timedelta(seconds=30), 5)
    fake_ha.connected.clear()
    eng._on_connection(False)
    _age(eng, 901)
    fake_ha.connected.set()
    eng._on_connection(True)
    assert await _tick_every(eng, fake_ha, start + timedelta(seconds=35), 5) == [0]  # the first tick back
    assert await _tick_every(eng, fake_ha, _at(DAY + timedelta(days=1), 0, 0), 5) == [0]  # 25 s later, a new date: a new day


async def test_each_storyline_keeps_its_own_minute(eng, fake_ha, store, tmp_path):
    from .test_storylines import _storyline

    _site(eng, CHOIR)
    ext = _storyline(store, fake_ha, tmp_path)
    s = ext.settings()
    s.rules = [CHOIR]
    ext.save_settings(s)
    fake_ha.unanswered_calendars.add(BETA)
    by: dict[str, list[int]] = {"main": [], "ext": []}
    start = _at(DAY, 0, 5)
    for t in range(0, 150, 5):
        for name, e in (("main", eng), ("ext", ext)):
            before = len(_fetches(fake_ha))
            _freeze(e, start + timedelta(seconds=t + (30 if name == "ext" else 0)))
            await e.tick()
            if len(_fetches(fake_ha)) > before:
                by[name].append(t)
    assert by == {"main": [0, 60, 120], "ext": [0, 60, 120]}  # each its own calls, a minute apart on its own clock


async def test_while_not_connected_nothing_is_asked_nor_kept_as_empty(eng, fake_ha, monkeypatch):
    _site(eng, CHOIR)
    _freeze(eng, _at(DAY, 0, 5))
    fake_ha.connected.clear()
    await eng.tick()
    views = await day_views.day_views(eng, DAY, DAY + timedelta(days=2))
    assert _fetches(fake_ha) == [] and eng.calendars.calendar_cache == {}
    assert [v.events for v in views] == [[], [], []] and _ids(views[1].pending_rules) == ["choir"]
    seen = _rules_seen(monkeypatch)
    _, pending = eng.decision.match_rules(DAY + timedelta(days=1), eng.settings(), live=False)
    assert seen == [("choir", DAY + timedelta(days=1), None)] and pending[0].why == "calendar not loaded"  # not read yet
    preview = await rule_checks.preview_rule(eng, CHOIR, DAY, DAY + timedelta(days=1))
    assert preview == [{"date": d, "why": BETA_UNREAD, "day_of": True} for d in ("2026-09-22", "2026-09-23")]


async def test_a_day_read_before_home_assistant_went_away_is_kept(eng, fake_ha):
    _site(eng, CHOIR)
    _all_day(fake_ha, BETA, DAY + timedelta(days=1), "Choir")
    _freeze(eng, _at(DAY, 0, 5))
    await eng.tick()
    fake_ha.connected.clear()
    views = await day_views.day_views(eng, DAY, DAY + timedelta(days=1))
    assert views[1].events == []  # the Planner is told nothing was read
    assert eng.calendars.calendar_cache[(DAY + timedelta(days=1)).isoformat()][1][BETA][0]["summary"] == "Choir"  # nor is it forgotten
    matches, _ = eng.decision.match_rules(DAY + timedelta(days=1), eng.settings(), live=False)
    assert _ids(matches) == ["choir"]


async def test_a_failing_call_is_tried_each_tick_and_said_once_per_outage(eng, fake_ha):
    _site(eng, CHOIR)
    tried = []
    fake_ha.failing[("calendar", "get_events")] = lambda target, data: tried.append(data) or "boom"
    for minute in range(5, 8):
        _freeze(eng, _at(DAY, 0, minute))
        await eng.tick()
    assert len(tried) == 3  # tried again on each tick, as before
    assert _activity(eng, "calendar") == [("warning", "calendar", "The calendars could not be read: boom")]
    _, pending = eng.decision.match_rules(DAY, eng.settings(), live=False)
    assert [(p.rule_id, p.why) for p in pending] == [("choir", "calendar not loaded")]
    views = await day_views.day_views(eng, DAY, DAY)
    assert views[0].events == [] and len(tried) == 4 and len(_activity(eng, "calendar")) == 1
    del fake_ha.failing[("calendar", "get_events")]
    for minute in range(8, 10):
        _freeze(eng, _at(DAY, 0, minute))
        await eng.tick()
    assert len(_fetches(fake_ha)) == 1
    assert _activity(eng, "calendar")[1:] == [("info", "calendar", "The calendars are being read again")]
    _, pending = eng.decision.match_rules(DAY, eng.settings(), live=False)
    assert pending == []  # read: no event, so the rule does not hold
    fake_ha.failing[("calendar", "get_events")] = "down again"
    _age(eng, 901)
    _freeze(eng, _at(DAY, 0, 30))
    await eng.tick()
    assert _activity(eng, "calendar")[2:] == [("warning", "calendar", "The calendars could not be read: down again")]


async def test_a_calendar_out_beside_one_that_answers_is_said_once_an_outage(eng, fake_ha):
    """Left out of the answer, or answered for with its state unknown. A call that then fails is another outage, of them all;
    once one is read again, the other is said only when it is back too. One taken out of Settings meanwhile is not back."""

    async def read(minute: int) -> list[str]:
        _age(eng, 901)
        _freeze(eng, _at(DAY, 9, minute))
        before = len(_activity(eng, "calendar"))
        await eng.tick()
        return [message for _, _, message in _activity(eng, "calendar")[before:]]

    _site(eng, CHOIR)
    assert await read(0) == []
    fake_ha.unanswered_calendars.add(BETA)
    assert [await read(m) for m in (1, 2, 3)] == [[BETA_OUT], [], []]
    fake_ha.unanswered_calendars.clear()
    assert [await read(m) for m in (4, 5)] == [[BETA_BACK], []]
    fake_ha.set(BETA, "unknown")
    assert await read(6) == [BETA_OUT]
    fake_ha.failing[("calendar", "get_events")] = "boom"
    assert [await read(m) for m in (7, 8)] == [["The calendars could not be read: boom"], []]
    fake_ha.failing.clear()
    assert [await read(m) for m in (9, 10)] == [["The calendars are being read again"], []]
    fake_ha.set(BETA, "off")
    assert await read(11) == [BETA_BACK]
    fake_ha.set(BETA, "unknown")
    assert await read(12) == [BETA_OUT]
    s = eng.settings()
    s.calendars = [ALPHA]
    eng.save_settings(s)
    assert await read(13) == []


async def test_a_site_with_no_calendar_condition_calls_and_says_as_before(eng, fake_ha):
    """Calendars set up and no rule or music choice reads one: the same calls and the same lines as before."""
    weekday = TemplateRule(id="tue", name="Tuesdays", template_id="vacant", conditions=[RuleCondition(kind="weekday", weekdays=[1])])
    _site(eng, weekday)
    fake_ha.unanswered_calendars.add(BETA)
    for minute in range(5, 8):
        _freeze(eng, _at(DAY, 0, minute))
        await eng.tick()
    assert len(_fetches(fake_ha)) == 1  # a calendar left out is not asked for again before its 15 minutes
    assert eng.plan(DAY).decision.rule_id == "tue"
    fake_ha.failing[("calendar", "get_events")] = "boom"
    _age(eng, 901)
    for minute in range(20, 23):
        _freeze(eng, _at(DAY, 0, minute))
        await eng.tick()
    del fake_ha.failing[("calendar", "get_events")]
    _freeze(eng, _at(DAY, 0, 23))
    await eng.tick()
    assert len(_fetches(fake_ha)) == 2
    assert _activity(eng, "calendar") == [("warning", "calendar", "calendar.get_events failed: boom")] * 3  # each time, as before


async def test_the_cache_keeps_its_days_and_its_fifteen_minutes(eng, fake_ha):
    _site(eng, RETREAT, CHOIR)
    _freeze(eng, _at(DAY, 0, 5))
    await eng.tick()
    assert sorted(eng.calendars.calendar_cache) == [(DAY + timedelta(days=n)).isoformat() for n in range(-1, 29)]
    assert all(isinstance(t, float) and per == {ALPHA: [], BETA: []} for t, per in eng.calendars.calendar_cache.values())
    _age(eng, 899)
    await eng.tick()
    assert len(_fetches(fake_ha)) == 1
    _age(eng, 2)
    await eng.tick()
    assert len(_fetches(fake_ha)) == 2


async def test_a_music_choice_that_cannot_be_told_is_passed_over(eng, fake_ha):
    _site(eng)
    _all_day(fake_ha, BETA, DAY, "Choir")
    fake_ha.unanswered_calendars.add(BETA)
    ch = Chapter(
        id="m",
        name="M",
        start=ChapterStart(kind="clock", time="09:00"),
        music=ChapterMusic(
            choices=[
                MusicChoice(id="choir", name="Choir", when=[_cal("choir", calendars=(BETA,))]),
                MusicChoice(id="none", name="Nothing on", when=[_cal(negate=True)]),
            ]
        ),
    )
    _freeze(eng, _at(DAY, 0, 5))
    await eng.tick()
    assert eng.choices.music(ch, DAY, eng.settings(), live=False) is None  # neither can be told: the chapter's own music
    fake_ha.unanswered_calendars.clear()
    _freeze(eng, _at(DAY, 0, 6))
    await eng.tick()  # the music choice asked: read again on this tick
    assert len(_fetches(fake_ha)) == 2
    assert eng.choices.music(ch, DAY, eng.settings(), live=False).id == "choir"


async def test_a_calendar_no_longer_set_up_reads_as_before_and_one_newly_set_up_is_not_read_yet(eng, fake_ha):
    gone = TemplateRule(id="gone", name="Old calendar", template_id="vacant", conditions=[_cal(calendars=("calendar.gamma_old",), negate=True)])
    _site(eng, gone, CHOIR)
    fake_ha.unanswered_calendars.add(BETA)
    _freeze(eng, _at(DAY, 0, 5))
    await eng.tick()
    matches, pending = eng.decision.match_rules(DAY + timedelta(days=1), eng.settings(), live=False)
    assert _ids(matches) == ["gone"] and _ids(pending) == ["choir"]  # no event on a calendar no longer set up, as before
    fake_ha.unanswered_calendars.clear()
    for minute in (6, 7):
        _freeze(eng, _at(DAY, 0, minute))
        await eng.tick()
    assert len(_fetches(fake_ha)) == 2  # BETA answered on the first: nothing more to ask
    s = eng.settings()
    s.calendars = [ALPHA, BETA, "calendar.delta_new"]
    s.rules = [TemplateRule(id="delta", name="Delta", template_id="vacant", conditions=[_cal(calendars=("calendar.delta_new",))])]
    eng.save_settings(s)
    _, pending = eng.decision.match_rules(DAY + timedelta(days=1), eng.settings(), live=False)
    assert [(p.rule_id, p.why) for p in pending] == [("delta", 'the calendar "calendar.delta_new" could not be read')]
    _freeze(eng, _at(DAY, 0, 8))
    await eng.tick()  # the days read before it was set up are asked for again
    _, pending = eng.decision.match_rules(DAY + timedelta(days=1), eng.settings(), live=False)
    assert pending == [] and len(_fetches(fake_ha)) == 3


async def test_two_storylines_each_read_and_say_their_own(eng, fake_ha, store, tmp_path):
    from .test_storylines import _storyline

    _site(eng, CHOIR)
    ext = _storyline(store, fake_ha, tmp_path)
    s = ext.settings()
    s.rules = [QUIET]
    ext.save_settings(s)
    assert ext.settings().calendars == [ALPHA, BETA]  # the site's list
    fake_ha.failing[("calendar", "get_events")] = "boom"
    for minute in range(5, 7):
        _freeze(eng, _at(DAY, 0, minute))
        _freeze(ext, _at(DAY, 0, minute))
        await eng.tick()
        await ext.tick()
    said = [("warning", "calendar", "The calendars could not be read: boom")]
    assert _activity(eng, "calendar") == said and _activity(ext, "calendar") == said
    del fake_ha.failing[("calendar", "get_events")]
    _freeze(eng, _at(DAY, 0, 7))
    await eng.tick()
    assert eng.calendars.calendar_cache and not ext.calendars.calendar_cache  # each its own cache
    assert _activity(eng, "calendar")[1:] == [("info", "calendar", "The calendars are being read again")] and _activity(ext, "calendar") == said


async def test_nothing_is_asked_early_before_the_building_is_placed(store, fake_ha, tmp_path):
    """Before Home Assistant has said where the building is, the calendars are asked for only as before (when a day is
    stale), never again early for a calendar that was not read."""
    load_seed(store, "starter")
    fake_ha.config["time_zone"] = "Etc/GMT+7"
    eng = make_engine(store, fake_ha, tmp_path, connect=False)
    _site(eng, CHOIR)
    fake_ha.unanswered_calendars.add(BETA)
    _freeze(eng, _at(DAY, 0, 5))
    await eng.tick()
    assert len(_fetches(fake_ha)) == 1 and eng._place is None
    eng.decision.match_rules(DAY, eng.settings(), live=False)  # a calendar condition judged on a day BETA was not read for
    _freeze(eng, _at(DAY, 0, 6))
    await eng.tick()
    assert len(_fetches(fake_ha)) == 1
    eng._on_connection(True)
    eng.decision.match_rules(DAY, eng.settings(), live=False)
    _freeze(eng, _at(DAY, 0, 7))
    await eng.tick()
    assert len(_fetches(fake_ha)) == 2


async def test_the_rules_are_given_the_events_in_home_assistants_order(eng, fake_ha, monkeypatch):
    """The site lists beta first; Home Assistant answers alpha first: the one list keeps Home Assistant's order, as before."""
    both = TemplateRule(id="both", name="Both", template_id="vacant", conditions=[_cal("retreat")])
    _site(eng, both, calendars=(BETA, ALPHA))
    _all_day(fake_ha, ALPHA, DAY, "Alpha retreat")
    _all_day(fake_ha, BETA, DAY, "Beta retreat")
    _freeze(eng, _at(DAY, 0, 5))
    seen = _rules_seen(monkeypatch)
    await eng.tick()
    assert [e["summary"] for e in seen[0][2]] == ["Alpha retreat", "Beta retreat"]
    assert eng.plan(DAY).decision.why == "calendar: Alpha retreat"
    views = await day_views.day_views(eng, DAY, DAY)
    assert [e["summary"] for e in views[0].events] == ["Alpha retreat", "Beta retreat"]


async def test_a_disabled_rule_is_no_calendar_condition(eng, fake_ha):
    """A storyline whose only calendar rule is paused says a failing call as before, each time."""
    paused = TemplateRule(id="paused", name="Paused", template_id="vacant", conditions=[_cal(calendars=(BETA,))], enabled=False)
    _site(eng, paused)
    fake_ha.failing[("calendar", "get_events")] = "boom"
    await _tick_every(eng, fake_ha, _at(DAY, 0, 5), 15)
    assert _activity(eng, "calendar") == [("warning", "calendar", "calendar.get_events failed: boom")] * 3


async def test_a_day_beyond_the_coming_days_is_not_a_reason_to_ask(eng, fake_ha):
    """A calendar not read on a day the tick does not keep (a far day the Planner asked for) does not make the tick ask."""
    _site(eng, CHOIR)
    await _tick_every(eng, fake_ha, _at(DAY, 0, 5), 5)
    far = DAY + timedelta(days=40)
    eng.calendars.calendar_cache[far.isoformat()] = (time.time(), {ALPHA: [], BETA: None})
    _, pending = eng.decision.match_rules(far, eng.settings(), live=False)
    assert _ids(pending) == ["choir"]
    assert await _tick_every(eng, fake_ha, _at(DAY, 0, 7), 60) == []


async def test_back_is_said_only_once_a_calendar_is_read(eng, fake_ha):
    _site(eng, CHOIR)
    fake_ha.failing[("calendar", "get_events")] = "boom"
    await _tick_every(eng, fake_ha, _at(DAY, 0, 5), 5)
    del fake_ha.failing[("calendar", "get_events")]
    fake_ha.set(ALPHA, "unknown")
    fake_ha.set(BETA, "unknown")
    await _tick_every(eng, fake_ha, _at(DAY, 0, 6), 5)  # answered, but neither calendar can be taken
    assert len(_fetches(fake_ha)) == 1
    assert _activity(eng, "calendar") == [("warning", "calendar", "The calendars could not be read: boom")]
    fake_ha.set(ALPHA, "off")
    await _tick_every(eng, fake_ha, _at(DAY, 0, 7), 5)
    assert _activity(eng, "calendar")[1:] == [("info", "calendar", "The calendars are being read again")]
