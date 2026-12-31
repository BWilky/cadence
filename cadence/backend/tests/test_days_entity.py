"""sensor.cadence_days: the coming four weeks' templates, for a phone card that gives any of those days a template."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import date, datetime

from fastapi import FastAPI
from fastapi.testclient import TestClient

from cadence.api.routes import build_router
from cadence.engine.engine import KIND_TEMPLATE
from cadence.engine.reporting.publish import DAYS_ENTITY, STATUS_ENTITY, build_days
from cadence.models import RuleCondition, TemplateRule
from cadence.services import away_periods, commands, planner

from .test_away import _setup as _away_setup
from .test_engine import TZ, _configure, _freeze
from .test_storylines import _posted, _storyline
from .test_template_command import NINE, _swap, _templates


async def _settle():
    # The publisher posts from a background task.
    for _ in range(5):
        await asyncio.sleep(0)


def _days_posts(fake_ha, eid=DAYS_ENTITY) -> list[tuple]:
    return [p for p in getattr(fake_ha, "posted", []) if p[0] == eid]


def _by_date(engine) -> dict[str, dict]:
    return {d["date"]: d for d in engine.days_ahead.coming(engine.now().date(), engine.settings())}


def _client(engine) -> TestClient:
    app = FastAPI()
    app.include_router(build_router(engine))
    return TestClient(app)


async def _posted_days(engine, fake_ha) -> dict[str, dict]:
    """Tick at the same moment as the last tick (the list is otherwise kept for a minute) and read the days posted."""
    await engine.tick()
    await _settle()
    return {d["date"]: d for d in _days_posts(fake_ha)[-1][2]["days"]}


def _rules(engine, *rules: TemplateRule, calendars: list[str] | None = None) -> None:
    s = engine.settings()
    s.rules = list(rules)
    if calendars is not None:
        s.calendars = calendars
    engine.save_settings(s)


def test_build_days_counts_the_chosen_days():
    days = [
        {"date": "2026-10-01", "template": "A", "template_id": "a", "kind": "custom", "pending": False, "away": False},
        {"date": "2026-10-02", "template": "B", "template_id": "b", "kind": "default", "pending": False, "away": False},
    ]
    state, attrs = build_days(days)[DAYS_ENTITY]
    assert state == "1" and attrs["days"] == days and attrs["dropped"] == 0
    assert attrs["friendly_name"] == "Cadence days" and attrs["icon"] == "mdi:calendar-range"
    assert "storyline" not in attrs


def test_build_days_names_another_storyline():
    entities = build_days([], storyline="exterior", storyline_name="Exterior")
    assert list(entities) == ["sensor.cadence_exterior_days"]
    state, attrs = entities["sensor.cadence_exterior_days"]
    assert state == "0" and attrs["friendly_name"] == "Cadence days (Exterior)" and attrs["days"] == []


def test_build_days_cuts_from_the_far_end():
    days = [
        {"date": f"2026-10-{n:02d}", "template": "x" * 2000, "template_id": "x", "kind": "default", "pending": False, "away": False}
        for n in range(1, 29)
    ]
    _, attrs = build_days(days)[DAYS_ENTITY]
    assert len(json.dumps(attrs)) <= 14000 and attrs["dropped"] == 28 - len(attrs["days"]) > 0
    assert attrs["days"][0]["date"] == "2026-10-01"
    assert [d["date"] for d in attrs["days"]] == [d["date"] for d in days[: len(attrs["days"])]]
    assert len(days) == 28  # the caller's list is left as it was


async def test_coming_days_start_tomorrow_and_run_28(engine, fake_ha):
    _configure(engine, fake_ha)
    _freeze(engine, NINE)  # 2026-09-22
    days = engine.days_ahead.coming(engine.now().date(), engine.settings())
    assert [days[0]["date"], days[-1]["date"], len(days)] == ["2026-09-23", "2026-10-20", 28]
    assert [d["date"] for d in days] == sorted(d["date"] for d in days)
    default = engine.settings().default_template_id
    assert default and days[0]["kind"] == "default" and days[0]["template_id"] == default
    assert days[0]["template"] == engine.templates()[default].name
    assert set(days[0]) == {"date", "template", "template_id", "kind", "pending", "away"}
    assert days[0]["pending"] is False and days[0]["away"] is False


async def test_a_chosen_day_a_rule_day_and_an_own_day(engine, fake_ha):
    _templates(engine, fake_ha)  # Standard day is the default; "Occupied Day" is the other template
    assert await commands.handle(engine, _swap(date="2026-09-25"))  # a Friday, chosen by hand
    _rules(engine, TemplateRule(id="sat", name="Saturdays", template_id="occupied", conditions=[RuleCondition(kind="weekday", weekdays=[5])]))
    planner.detach_day(engine, date(2026, 9, 27))  # a Sunday with its own chapters, as POST /plans/{day}/detach makes it
    by = _by_date(engine)
    assert by["2026-09-25"] == {**by["2026-09-25"], "kind": "custom", "template_id": "occupied", "template": "Occupied Day"}
    assert by["2026-09-27"] == {**by["2026-09-27"], "kind": "own", "template_id": None, "template": None}
    rule_day = by["2026-09-26"]  # a Saturday
    assert rule_day["kind"] == "rule" and rule_day["template_id"] == "occupied" and rule_day["pending"] is False
    assert by["2026-10-03"]["kind"] == "rule"  # the next Saturday too
    assert by["2026-09-24"]["kind"] == "default" and by["2026-09-24"]["template_id"] == "standard_day"


async def test_a_sensor_rule_marks_days_pending(engine, fake_ha):
    _templates(engine, fake_ha)
    sensor = RuleCondition(kind="entity", entity_id="input_boolean.occ", state="on")
    occ = TemplateRule(id="occ", name="Occupied", template_id="occupied", conditions=[sensor])
    _rules(engine, occ)
    fake_ha.set("input_boolean.occ", "on")  # on now, but a coming day's sensor can only be judged on the day
    days = list(_by_date(engine).values())
    assert len(days) == 28
    assert all(d["kind"] == "default" and d["template_id"] == "standard_day" and d["pending"] is True for d in days)


async def test_no_default_and_no_rules(engine, fake_ha):
    _configure(engine, fake_ha)
    _freeze(engine, NINE)
    s = engine.settings()
    s.default_template_id = None
    s.rules = []
    engine.save_settings(s)
    days = list(_by_date(engine).values())
    assert len(days) == 28
    assert all(d["kind"] == "none" and d["template"] is None and d["template_id"] is None and d["pending"] is False for d in days)


async def test_an_away_period_keeps_the_days_own_template(engine, fake_ha):
    _away_setup(engine, fake_ha)  # Away set up, an away period 2026-09-20 to 2026-09-30, at 09:00 on 2026-09-22
    by = _by_date(engine)
    for iso in ("2026-09-23", "2026-09-30"):
        assert by[iso]["away"] is True
        assert by[iso]["template_id"] == "standard_day" and by[iso]["kind"] == "default"  # not the Away template
    assert by["2026-10-01"]["away"] is False and by["2026-10-01"]["template_id"] == "standard_day"
    # Tomorrow on the status entity names the Away template; the days entity names what someone walking in gets.
    assert engine.days_ahead.tomorrow(engine.now().date(), engine.settings())["template_id"] == "away"


async def test_an_away_period_away_will_not_run_on_is_not_marked(engine, fake_ha):
    _away_setup(engine, fake_ha)
    s = engine.settings()
    s.away.template_id = None  # Away is no longer set up: the period is not run
    engine.save_settings(s)
    assert not any(d["away"] for d in _by_date(engine).values())


async def test_the_entity_is_posted_and_not_reposted(engine, fake_ha):
    _configure(engine, fake_ha)
    _freeze(engine, NINE)
    await engine.tick()
    await _settle()
    posts = _days_posts(fake_ha)
    assert len(posts) == 1
    _, state, attrs = posts[0]
    assert state == "0" and len(attrs["days"]) == 28 and attrs["days"][0]["date"] == "2026-09-23" and attrs["dropped"] == 0
    assert attrs["friendly_name"] == "Cadence days"
    _freeze(engine, datetime(2026, 9, 22, 9, 1, tzinfo=TZ))  # a minute later: worked out again, and the same
    await engine.tick()
    await _settle()
    assert len(_days_posts(fake_ha)) == 1


async def test_the_list_is_kept_between_minutes_and_follows_the_date(engine, fake_ha, monkeypatch):
    _configure(engine, fake_ha)
    _freeze(engine, NINE)
    worked = []
    real = engine.days_ahead.coming
    monkeypatch.setattr(engine.days_ahead, "coming", lambda day, s: worked.append(day) or real(day, s))
    await engine.tick()
    _freeze(engine, datetime(2026, 9, 22, 9, 0, 30, tzinfo=TZ))
    await engine.tick()
    assert worked == [date(2026, 9, 22)]  # within the minute: the last list is kept
    _freeze(engine, datetime(2026, 9, 23, 0, 0, 10, tzinfo=TZ))
    await engine.tick()
    await _settle()
    assert worked == [date(2026, 9, 22), date(2026, 9, 23)]  # a new date: worked out again at once
    assert _days_posts(fake_ha)[-1][2]["days"][0]["date"] == "2026-09-24"


async def test_a_command_for_a_coming_day_shows_on_the_next_tick(engine, fake_ha):
    _templates(engine, fake_ha)
    await engine.tick()
    await _settle()
    assert _days_posts(fake_ha)[-1][1] == "0"
    assert await commands.handle(engine, _swap(date="2026-09-25"))
    await engine.tick()  # the same minute: the saved plan makes the list be worked out again
    await _settle()
    _, state, attrs = _days_posts(fake_ha)[-1]
    by = {d["date"]: d for d in attrs["days"]}
    assert state == "1" and by["2026-09-25"]["kind"] == "custom" and by["2026-09-25"]["template_id"] == "occupied"


async def test_a_failure_does_not_stop_the_tick(engine, fake_ha, monkeypatch, caplog):
    _configure(engine, fake_ha)
    _freeze(engine, NINE)
    await engine.tick()
    await _settle()
    good = _days_posts(fake_ha)[-1]

    def broken(day, s):
        raise RuntimeError("no days today")

    monkeypatch.setattr(engine.days_ahead, "coming", broken)
    fake_ha.posted.clear()
    engine.on_connection(True)  # everything is posted again
    with caplog.at_level(logging.WARNING):
        _freeze(engine, datetime(2026, 9, 22, 9, 1, tzinfo=TZ))
        await engine.tick()
        await _settle()
        _freeze(engine, datetime(2026, 9, 22, 9, 2, tzinfo=TZ))
        await engine.tick()  # fails again: not logged again
        await _settle()
    assert _days_posts(fake_ha, STATUS_ENTITY)
    warned = [r for r in caplog.records if r.levelno == logging.WARNING and "coming days" in r.getMessage()]
    assert len(warned) == 1
    assert _days_posts(fake_ha) == [good]  # the last good list stays posted


async def test_two_storylines_post_two_entities(engine, store, fake_ha, tmp_path):
    ext = _storyline(store, fake_ha, tmp_path)
    await engine.tick()
    await ext.tick()
    await asyncio.sleep(0.05)  # the publishers post in the background
    posted = _posted(fake_ha)
    state, attrs = posted["sensor.cadence_exterior_days"]
    assert attrs["friendly_name"] == "Cadence days (Exterior)" and "storyline" not in attrs
    assert state == "0" and len(attrs["days"]) == 28 and all(d["template_id"] == "x_day" for d in attrs["days"])
    _, main_attrs = posted[DAYS_ENTITY]
    assert main_attrs["friendly_name"] == "Cadence days" and all(d["template_id"] != "x_day" for d in main_attrs["days"])


async def test_calendar_rules_reach_the_far_days(engine, fake_ha):
    _templates(engine, fake_ha)
    camp = TemplateRule(id="camp", name="Camp", template_id="occupied", conditions=[RuleCondition(kind="calendar", terms=["camp"])])
    _rules(engine, camp, calendars=["calendar.bookings"])
    fake_ha.add_event("calendar.bookings", "2026-10-15", "Camp")
    await engine.tick()
    await _settle()
    fetches = [c for c in fake_ha.calls if c[:2] == ("calendar", "get_events")]
    assert len(fetches) == 1 and fetches[0][3]["start_date_time"][:10] == "2026-09-21" and fetches[0][3]["end_date_time"][:10] == "2026-10-21"
    by = {d["date"]: d for d in _days_posts(fake_ha)[-1][2]["days"]}
    assert by["2026-10-15"]["kind"] == "rule" and by["2026-10-15"]["template_id"] == "occupied"
    assert by["2026-10-14"]["kind"] == "default" and by["2026-10-15"]["pending"] is False
    await engine.tick()  # the cache is fresh: no second fetch
    assert len([c for c in fake_ha.calls if c[:2] == ("calendar", "get_events")]) == 1


async def test_a_day_detached_shows_on_the_next_tick(engine, fake_ha):
    _templates(engine, fake_ha)
    assert (await _posted_days(engine, fake_ha))["2026-09-27"]["kind"] == "default"
    planner.detach_day(engine, date(2026, 9, 27))
    assert (await _posted_days(engine, fake_ha))["2026-09-27"]["kind"] == "own"


async def test_a_template_renamed_shows_on_the_next_tick(engine, fake_ha):
    _templates(engine, fake_ha)
    assert (await _posted_days(engine, fake_ha))["2026-09-23"]["template"] == engine.templates()["standard_day"].name
    body = engine.store.get(KIND_TEMPLATE, "standard_day")
    body["name"] = "Renamed day"
    assert _client(engine).put("/api/templates/standard_day", json=body).status_code == 200
    days = await _posted_days(engine, fake_ha)
    assert days["2026-09-23"]["template"] == "Renamed day" and days["2026-09-23"]["template_id"] == "standard_day"


async def test_a_new_default_template_shows_on_the_next_tick(engine, fake_ha):
    _templates(engine, fake_ha)
    assert (await _posted_days(engine, fake_ha))["2026-09-23"]["template_id"] == "standard_day"
    body = engine.settings().model_dump(mode="json")
    body["default_template_id"] = "occupied"
    assert _client(engine).put("/api/settings", json=body).status_code == 200
    days = await _posted_days(engine, fake_ha)
    assert days["2026-09-23"]["template_id"] == "occupied" and days["2026-09-23"]["template"] == "Occupied Day"


async def test_an_away_period_added_or_removed_shows_on_the_next_tick(engine, fake_ha):
    _away_setup(engine, fake_ha, period=None)  # Away set up, no period yet
    by = await _posted_days(engine, fake_ha)
    assert not by["2026-09-25"]["away"]
    ok, _ = away_periods.away_add(engine, "2026-09-24", "2026-09-26")
    assert ok
    by = await _posted_days(engine, fake_ha)  # the same minute
    assert by["2026-09-25"]["away"] and not by["2026-09-27"]["away"]
    period = engine.away_mode.periods()[0]
    assert away_periods.away_remove(engine, period.id)[0]
    assert not (await _posted_days(engine, fake_ha))["2026-09-25"]["away"]


async def test_ending_the_running_away_period_shows_on_the_next_tick(engine, fake_ha):
    _away_setup(engine, fake_ha)  # a period 2026-09-20 to 2026-09-30, running now
    assert (await _posted_days(engine, fake_ha))["2026-09-25"]["away"]
    assert away_periods.away_end(engine)[0]
    assert not (await _posted_days(engine, fake_ha))["2026-09-25"]["away"]


async def test_a_reconnect_works_the_days_out_again(engine, fake_ha, monkeypatch):
    _configure(engine, fake_ha)
    _freeze(engine, NINE)
    worked = []
    real = engine.days_ahead.coming
    monkeypatch.setattr(engine.days_ahead, "coming", lambda day, s: worked.append(day) or real(day, s))
    await engine.tick()
    engine.on_connection(True)  # Home Assistant came back within the minute
    await engine.tick()
    assert len(worked) == 2
