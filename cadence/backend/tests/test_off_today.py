"""Cadence has one switch for each storyline, on or off, and off has one option: for the rest of today. Off without it stays off until
somebody switches it on again. Off for the rest of today comes back by itself at the first fixed change of the next morning: a
chapter's start at a set time before noon, or the set end of a chapter of the night; at midnight, where a morning has none. While it
is off nothing is sent that nobody asks for, and the clock goes on: chapters start and end and are remembered, so that switching on
gives the look that is right then.

That it is off has one answer (`Switch.paused`), judged once a tick, before anything asks (`Switch.judge`)."""

from __future__ import annotations

import asyncio
from datetime import date, datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cadence.api.routes import build_router
from cadence.engine.day import rows as rows_module
from cadence.engine.engine import KIND_PLAN, KIND_SCENE, KIND_TEMPLATE, Engine
from cadence.engine.overlays.pause import Paused, ends_at, fixed_changes
from cadence.engine.reporting.publish import STATUS_ENTITY
from cadence.models import (
    CadenceScene,
    ChapterMusic,
    ChapterStart,
    LampColour,
    LampGroup,
    LampLevel,
    LampScene,
    MusicAction,
    ResolvedChapter,
)
from cadence.seed import load_seed
from cadence.services import commands, lamp_editing
from cadence.store import KIND_RUNTIME

from .conftest import FakeHA, make_engine, quick_lamp_checks
from .test_after_midnight import _scene, marked
from .test_away import _setup as _away_setup
from .test_carried_day import DAY, DAY2, ZONE, at
from .test_chapter_ends import _ch, _chapter, _tick, clock
from .test_default_chapter import _def, _lamps, _plan, _tmpl
from .test_engine import _configure
from .test_presence import OFF_LED, SENSOR, _block
from .test_presence import _setup as _presence_setup
from .test_publish import _last, _settle
from .test_quiet_end import HALL, IN_USE, LIGHTS, _faded, _group, _lines, _pressed, _quiet_since, _someone
from .test_storylines import _storyline

BROKEN = {"id": "standard_day", "name": "Broken", "chapters": "none"}  # a stored template that cannot be read
OFF, OFF_FOR_TODAY, ON, BACK = "Cadence switched off", "Cadence switched off until 06:46", "Cadence switched on", "Cadence is back on"
STOP = ("lutron_scene_fade", "stop", None, {"entity_id": LIGHTS})
PLAYLIST = MusicAction(kind="play_playlist", entity_id="media_player.hall", media_content_id="spotify:playlist:evening")
LOUDER = MusicAction(kind="volume_fade", entity_id="media_player.hall", volume=0.3, minutes=20, from_zero=True)


# ------------------------------------------------------------------------------------- when "the rest of today" is over


def _row(cid: str, begins: str, day: int = 22, *, end: str | None = None, end_day: int | None = None, **fields) -> ResolvedChapter:
    """A chapter of the 22nd (or `day`) by the clock, with an end by the clock on the day its start falls on (or `end_day`)."""
    tail = fields.get("tail", False)
    starts = at(begins, day + tail)
    row = {"chapter_id": cid, "name": cid, "kind": "clock", "start": starts.isoformat(), "nominal": starts.isoformat(), **fields}
    if end is not None:
        row = {"end": at(end, end_day or day + tail).isoformat(), "end_kind": "clock", **row}
    return ResolvedChapter(**row)


def _inside_rows(day: int) -> list[ResolvedChapter]:
    waits = {"end_pending": True, "end_kind": "quiet", "end_latest": at("01:30", day + 1).isoformat()}
    return [_row("breakfast", "06:46", day), _row("evening", "18:30", day, **waits)]


def _outside_rows(day: int) -> list[ResolvedChapter]:
    """Dusk, then a chapter after midnight that ends at sunrise."""
    return [_row("dusk", "17:10", day, kind="sun"), _row("small_hours", "01:00", day, end="07:58", end_kind="sun", tail=True)]


def _dusk_rows(day: int) -> list[ResolvedChapter]:
    return [_row("dusk", "17:10", day, kind="sun"), _row("late", "22:00", day, end="23:00")]


def _late_rows(day: int) -> list[ResolvedChapter]:
    return [_row("breakfast", "06:46", day), _row("evening", "18:30", day, end="01:00", end_day=day + 1)]


def _waiting(cid: str, earliest: str, latest: str | None, day: int = 22, *, latest_day: int | None = None, **fields) -> ResolvedChapter:
    by = at(latest, latest_day or day + fields.get("tail", False)).isoformat() if latest else None
    return _row(cid, earliest, day, **{"kind": "sensor", "start": None, "pending_condition": True, "latest": by, **fields})


def _by_light_rows(day: int) -> list[ResolvedChapter]:
    """A start by the sun at 07:10, which on the 22nd came by light at 06:50."""
    return [_row("day", "07:10", day, kind="sun", **({"start": at("06:50").isoformat(), "by": "light"} if day == 22 else {}))]


def _sensed_rows(day: int) -> list[ResolvedChapter]:
    """Breakfast waits for a sensor, which on the 22nd was at 06:30. An evening that nothing takes over from ends at 09:00."""
    came = {"start": at("06:30").isoformat(), "pending_condition": False} if day == 22 else {}
    return [_waiting("breakfast", "06:00", None, day, **came), _row("evening", "18:00", day, end="09:00", end_day=day + 1)]


def _hard_start_rows(day: int) -> list[ResolvedChapter]:
    """Breakfast waits for a sensor, and starts at 07:00 whatever that says: no tick has recorded it yet."""
    return [_waiting("breakfast", "06:00", "07:00", day), _row("late", "11:45", day)]


def _hard_started_rows(day: int) -> list[ResolvedChapter]:
    """The same a tick later, on the 22nd: it is recorded as started at 07:00."""
    came = {"start": at("07:00").isoformat(), "pending_condition": False} if day == 22 else {}
    return [_waiting("breakfast", "06:00", "07:00", day, **came), _row("late", "11:45", day)]


def _never_late_rows(day: int) -> list[ResolvedChapter]:
    """The evening ends at 02:00. Late waits for a sensor that stays quiet, and its hard start, 01:00, comes after midnight: only its
    own date starts a chapter that waits, unless it is marked after midnight, so it never comes."""
    late = _waiting("late", "21:00", "01:00", day, latest_day=day + 1)
    return [_row("breakfast", "06:46", day), _row("evening", "18:30", day, end="02:00", end_day=day + 1), late]


def _never_late_with_an_end_rows(day: int) -> list[ResolvedChapter]:
    """The same, but it is Late that has a set end, 06:00."""
    late = _waiting("late", "21:00", "01:00", day, latest_day=day + 1, end="06:00", end_day=day + 1)
    return [_row("breakfast", "06:46", day), _row("evening", "18:30", day), late]


def _busy_rows(day: int) -> list[ResolvedChapter]:
    return [_row(f"at {hhmm}", hhmm, day) for hhmm in ("06:46", "07:30", "08:30", "11:45", "18:30")]


def _from_midnight_rows(day: int) -> list[ResolvedChapter]:
    return [_row("nightlight", "00:00", day), *_busy_rows(day)]


NOTHING_FIXED = {day: [_waiting("morning", "06:00", "09:00", day)] for day in (21, 22, 23)}


@pytest.mark.parametrize(
    ("rows", "since", "until"),
    [
        (_inside_rows, at("22:00"), at("06:46", 23)),
        (_inside_rows, at("00:30"), at("06:46")),
        (_inside_rows, at("10:00"), at("06:46", 23)),
        (_inside_rows, at("06:46"), at("06:46", 23)),  # as the morning begins: it is the next one's
        (_busy_rows, at("00:30"), at("06:46")),
        (_busy_rows, at("07:00"), at("06:46", 23)),  # (not 07:30, nor 11:45: this morning has begun)
        (_busy_rows, at("10:00"), at("06:46", 23)),
        (_from_midnight_rows, at("22:00"), at("00:00", 23)),
        (_from_midnight_rows, at("00:30"), at("06:46")),  # (a chapter that comes with the day does not begin its morning)
        # a morning begins with its first chapter, whatever started it
        (_by_light_rows, at("07:00"), at("07:10", 23)),
        (_by_light_rows, at("06:40"), at("07:10")),
        (_sensed_rows, at("07:00"), at("09:00", 23)),
        (_sensed_rows, at("00:30"), at("09:00")),  # (breakfast has come since: the time it was off until stands)
        # its hard start passed seconds before the press: the morning has begun, whether or not a tick has recorded it
        (_hard_start_rows, at("07:00").replace(second=20), at("11:45", 23)),
        (_hard_started_rows, at("07:00").replace(second=20), at("11:45", 23)),
        (_hard_start_rows, at("06:59"), at("11:45")),  # (a minute sooner it had not)
        (_hard_started_rows, at("06:59"), at("11:45")),
        (_outside_rows, at("22:00"), at("07:58", 23)),
        (_outside_rows, at("00:30"), at("07:58")),  # (the start at 01:00 is the night's, no morning's)
        (_outside_rows, at("10:00"), at("07:58", 23)),
        (_dusk_rows, at("10:00"), at("00:00", 23)),  # the day's first fixed change is no morning's: the lights stay off this evening
        (_dusk_rows, at("20:00"), at("00:00", 23)),
        (_late_rows, at("22:00"), at("01:00", 23)),  # known, and accepted: a set end in the small hours is one too
        (_late_rows, at("00:30"), at("01:00")),
        (_late_rows, at("02:00"), at("06:46")),
        (_late_rows, at("10:00"), at("01:00", 23)),
        (_never_late_rows, at("22:00"), at("02:00", 23)),  # (a hard start after midnight that never comes takes over from nothing)
        (_never_late_with_an_end_rows, at("22:00"), at("06:46", 23)),  # (nor does what never started end)
        (lambda day: [_row("lunch", "12:00", day)], at("10:00"), at("00:00", 23)),
        (lambda day: [_row("brunch", "11:59", day)], at("10:00"), at("11:59")),
        (NOTHING_FIXED.get, at("22:00"), at("00:00", 23)),
        (lambda day: [], at("00:30"), at("00:00", 23)),
        (lambda day: _inside_rows(day) if day == 23 else [], at("00:30"), at("06:46", 23)),
    ],
)
def test_when_a_pause_ends(rows, since, until):
    changes = [fixed_changes(rows(day), rows(day - 1), date(2026, 9, day), ZONE) for day in (22, 23)]
    assert ends_at(since, *changes, ZONE) == until


@pytest.mark.parametrize(
    ("today", "yesterday", "changes"),
    [
        ([_waiting("a", "06:00", "09:00", 23), _row("b", "10:00", 23)], [], ["10:00"]),  # a start that waits is not fixed
        ([_row("a", "06:00", 23, enabled=False), _row("b", "10:00", 23)], [], ["10:00"]),
        # one that came by light counts from its sun time
        ([_row("a", "07:10", 23, kind="sun", start=at("06:31", 23).isoformat(), by="light")], [], ["07:10"]),
        ([_row("b", "10:00", 23, end="11:00")], [], ["10:00"]),  # (the end of a chapter of the day itself is after its start)
        ([_row("t", "01:00", 23, tail=True)], [], []),  # (one marked after midnight starts on the 24th)
        ([_row("b", "10:00", 23)], [_row("e", "18:00", end="01:00", end_day=23)], ["01:00", "10:00"]),  # last evening's own end
        ([_row("b", "10:00", 23)], [_row("e", "18:00", end="00:00", end_day=23)], ["10:00"]),  # ended with the day
        ([_row("b", "10:00", 23)], [_row("e", "18:00", end="23:00")], ["10:00"]),
        ([_row("b", "10:00", 23)], [_row("e", "18:00", end="01:00", end_day=23, enabled=False)], ["10:00"]),
        # another chapter of the evening takes over from it first, also one that waits, by its hard start
        ([_row("b", "10:00", 23)], [_row("e", "18:00", end="01:00", end_day=23), _row("l", "23:00")], ["10:00"]),
        ([_row("b", "10:00", 23)], [_row("e", "18:00", end="01:00", end_day=23), _waiting("l", "21:00", "23:30")], ["10:00"]),
        # one that waits with no hard start may never come: until it has, the evening ends when it says
        ([_row("b", "10:00", 23)], [_row("e", "18:00", end="01:00", end_day=23), _waiting("l", "21:00", None)], ["01:00", "10:00"]),
        ([_row("b", "10:00", 23)], [_waiting("l", "21:00", None, end="01:00", end_day=23)], ["10:00"]),
        # nor does one whose hard start is after midnight, or as it strikes: only a tick of its own date starts it
        (
            [_row("b", "10:00", 23)],
            [_row("e", "18:00", end="02:00", end_day=23), _waiting("l", "21:00", "01:00", latest_day=23)],
            ["02:00", "10:00"],
        ),
        (
            [_row("b", "10:00", 23)],
            [_row("e", "18:00", end="02:00", end_day=23), _waiting("l", "21:00", "00:00", latest_day=23)],
            ["02:00", "10:00"],
        ),
        ([_row("b", "10:00", 23)], [_waiting("l", "21:00", "01:00", latest_day=23, end="06:00", end_day=23)], ["10:00"]),
        # but one marked after midnight is started by the ticks of that night, and takes over
        (
            [_row("b", "10:00", 23)],
            [_row("e", "18:00", end="02:00", end_day=23), _waiting("t", "00:30", "01:00", tail=True, end="06:00", end_day=23)],
            ["06:00", "10:00"],
        ),
        # two chapters after midnight: the first is over when the second starts
        (
            [_row("b", "10:00", 23)],
            [_row("t", "01:00", end="05:00", tail=True), _row("u", "03:00", end="07:58", tail=True)],
            ["07:58", "10:00"],
        ),
        # one with no end is not carried into a day with no chapter of its own: the evening's own end stands
        ([], [_row("e", "18:00", end="02:00", end_day=23), _row("t", "01:00", tail=True)], ["02:00"]),
        ([_row("b", "10:00", 23)], [_waiting("w", "18:00", "20:00", end_pending=True, end_kind="asleep")], ["10:00"]),  # an end that waits
    ],
)
def test_what_a_fixed_change_is(today, yesterday, changes):
    fixed = fixed_changes(today, yesterday, date(2026, 9, 23), ZONE)
    assert sorted([*fixed.starts, *fixed.ends]) == [at(hhmm, 23) for hhmm in changes]


def test_how_it_is_off_is_worded_once():
    assert Paused(at("22:00"), today=False).off == "off"
    assert Paused(at("22:00"), today=True, until=at("06:46", 23)).off == "off until 06:46"


# ------------------------------------------------------------------------------------- the sites


async def _inside(store, ha: FakeHA, tmp_path, when: str = "22:00", **evening) -> tuple[Engine, FakeHA]:
    """Breakfast (06:46, scene.day_cloudy over 10 minutes) and Evening (18:30, scene.evening over 5), which ends once the building has been
    quiet for 15 minutes, no sooner than 23:00 and at the latest 01:30; beneath is Nightlight (scene.night_quiet over 10). Someone is
    in the hall. It is `when`, on the 22nd, and the look is up and has landed."""
    load_seed(store, "starter")
    ha.config["time_zone"] = "Etc/GMT+7"
    e = make_engine(store, ha, tmp_path)
    _configure(e, ha)
    _scene(e, ha, "night_quiet", "night_quiet")
    ha.lutron_scenes = {f"scene.{s}": LIGHTS for s in ("evening", "night_quiet", "day_sunny", "day_cloudy")}
    _group(e)
    _def(e, "nightlight", "Nightlight", scene="night_quiet", fade_minutes=10)
    waits = ChapterStart(kind="quiet", entity_id=IN_USE, quiet_minutes=15, earliest="23:00", latest="01:30")
    breakfast = _ch("breakfast", clock("06:46"), "day_cloudy", fade_minutes=10)
    row = _ch("evening", clock("18:30"), "evening_dark", end=waits, fade_minutes=5).model_copy(update=evening)
    _tmpl(e, breakfast, row, default="nightlight")
    _quiet_since(ha, "05:00")
    _someone(ha)
    await _tick(e, at("17:00"))
    if when > "18:30":
        await _tick(e, at("18:30"))
        await ha.fire("switch.led_evening", "on")
    if when != "18:30":
        await _tick(e, at(when))
        e.exec.forget_lutron_fades()
    await _settle()  # (the music is started beside the tick)
    ha.calls.clear()
    return e, ha


@pytest.fixture
async def site(store, fake_ha, tmp_path):
    return await _inside(store, fake_ha, tmp_path)


@pytest.fixture
async def site_outside(store, fake_ha, tmp_path):
    """Dusk at sunset, and a chapter after midnight, from 01:00 to sunrise; beneath is Daytime, all off. It is 22:00."""
    load_seed(store, "starter")
    fake_ha.config["time_zone"] = "Etc/GMT+7"
    e = make_engine(store, fake_ha, tmp_path)
    _configure(e, fake_ha)
    _scene(e, fake_ha, "porch", "porch")
    _scene(e, fake_ha, "all_off", "all_off")
    fake_ha.lutron_scenes = {f"scene.{s}": LIGHTS for s in ("evening", "porch", "all_off")}
    _def(e, "daytime", "Daytime", scene="all_off", fade_minutes=2)
    small_hours = _ch("small_hours", marked(kind="clock", time="01:00"), "porch", end=ChapterStart(kind="sun", sun_event="sunrise"), fade_minutes=5)
    _tmpl(e, _ch("dusk", ChapterStart(kind="sun", sun_event="sunset"), "evening_dark"), small_hours, default="daytime")
    for when in (at("12:00"), at("20:00"), at("22:00")):
        await _tick(e, when)
    e.exec.forget_lutron_fades()
    fake_ha.calls.clear()
    return e, fake_ha


async def _all_day(e: Engine, *times: tuple[str, int]) -> None:
    """Ticks at those times: each sends nothing, and Cadence is still off."""
    for hhmm, day in times:
        assert await _tick(e, at(hhmm, day)) == [], (hhmm, day)
        assert e.switch.paused is not None and e.last_status.paused is not None, (hhmm, day)


def _client(e: Engine) -> TestClient:
    app = FastAPI()
    app.include_router(build_router(e))
    return TestClient(app)


def _stored(e: Engine) -> dict:
    return e.store.get(KIND_RUNTIME, "state")


def _events(e: Engine) -> list[tuple]:
    """The journal's events for the switch: (type, whether Cadence was switched off, band)."""
    return [(x["type"], x["off"], x["band"]) for x in e.last_status.events if x["type"] == "pause"]


# ------------------------------------------------------------------------------------- off for the rest of today


async def test_off_today_sends_nothing_until_the_morning_and_then_the_chapter_comes_up(site):
    e, ha = site
    await e.switch.off(today=True)
    assert _lines(e)[-1] == OFF_FOR_TODAY and e.switch.paused == Paused(at("22:00"), today=True, until=at("06:46", 23))
    assert _stored(e)["pause"] == {"since": at("22:00").isoformat(), "today": True}  # (its end is not stored: tomorrow can still change)
    _quiet_since(ha, "22:05")
    await _all_day(e, ("22:01", 22), ("23:20", 22), ("00:00", 23), ("00:05", 23), ("01:30", 23), ("06:45", 23))
    assert e.last_status.paused == {"since": at("22:00").isoformat(), "until": at("06:46", 23).isoformat()}
    said = len(_lines(e))
    assert _faded(await _tick(e, at("06:46", 23))) == [("scene.day_cloudy", 600)]  # as every morning, over its own fade
    assert e.switch.paused is None and "pause" not in _stored(e) and e.last_status.paused is None
    assert _lines(e)[said : said + 2] == [BACK, "Entering 'Breakfast' · On"] and not [x for x in _lines(e) if x.startswith("Resumed")]
    assert await _tick(e, at("06:47", 23)) == [] and _lines(e).count(BACK) == 1


async def test_pressed_after_midnight_it_ends_that_same_morning(site):
    e, _ = site
    await _tick(e, at("00:30", 23))
    assert _chapter(e) == "evening"
    await e.switch.off(today=True)
    assert e.switch.paused.until == at("06:46", 23)
    await _all_day(e, ("00:31", 23), ("06:45", 23))
    assert _faded(await _tick(e, at("06:46", 23))) == [("scene.day_cloudy", 600)] and e.switch.paused is None


async def test_outside_it_ends_at_the_sunrise_that_ends_the_night(site_outside):
    e, _ = site_outside
    sunrise = e.place.sun().event(date(2026, 9, 23), "sunrise")
    await e.switch.off(today=True)
    assert e.switch.paused.until == sunrise and _lines(e)[-1] == f"Cadence switched off until {sunrise:%H:%M}"
    await _all_day(e, ("22:01", 22), ("01:00", 23), ("05:30", 23))
    assert _chapter(e) == "small_hours"
    assert _faded(await _tick(e, sunrise)) == [("scene.all_off", 120)] and _chapter(e) == "default:daytime"
    # Pressed by day it is the next morning's, not this one's nor dusk's.
    await _tick(e, at("10:00", 23))
    await e.switch.off(today=True)
    assert e.switch.paused.until == e.place.sun().event(date(2026, 9, 24), "sunrise")


async def test_outside_pressed_by_day_the_lights_stay_off_that_evening(site_outside):
    """A template that starts at dusk and has nothing in the morning: the rest of today is this evening too, and over at midnight."""
    e, ha = site_outside
    _tmpl(e, _ch("dusk", ChapterStart(kind="sun", sun_event="sunset"), "evening_dark", end=clock("23:00")), default="daytime")
    await _tick(e, at("10:00", 23))
    ha.calls.clear()
    await e.switch.off(today=True)
    assert e.switch.paused.until == at("00:00", 24) and _lines(e)[-1] == "Cadence switched off until 00:00"
    await _all_day(e, ("10:01", 23), ("20:00", 23), ("23:30", 23), ("23:59", 23))
    assert [x["id"] for x in e.last_status.events if x["type"] == "chapter"][-2:] == ["dusk", "default:daytime"]
    assert _faded(await _tick(e, at("00:00", 24))) == [("scene.all_off", 120)] and e.switch.paused is None


async def test_tomorrows_template_changed_during_it_moves_its_end(site):
    e, _ = site
    await e.switch.off(today=True)
    _tmpl(e, _ch("brunch", clock("08:30"), "day_sunny", fade_minutes=10), default="nightlight", tid="other", name="Other")
    _plan(e, DAY2, template_id="other")
    await _tick(e, at("22:10"))
    assert e.last_status.paused["until"] == at("08:30", 23).isoformat() and _lines(e).count(OFF_FOR_TODAY) == 1  # (said once)
    await _all_day(e, ("06:46", 23), ("08:29", 23))
    assert _faded(await _tick(e, at("08:30", 23))) == [("scene.day_sunny", 600)]


async def test_its_end_goes_by_the_days_own_chapters_on_away_lights_too(engine, fake_ha):
    """The Away template starts at 07:00; the day the building would otherwise run starts at 06:46."""
    fake_ha.config["time_zone"] = "Etc/GMT+7"
    engine.on_connection(True)
    _away_setup(engine, fake_ha, at("21:00"))
    _tmpl(engine, _ch("breakfast", clock("06:46"), "day_cloudy"), _ch("evening", clock("18:30"), "evening_dark"), default=None)
    assert _pressed(await _tick(engine, at("21:00"))) == ["scene.away_day"]
    await engine.switch.off(today=True)
    assert engine.switch.paused.until == at("06:46", 23)
    await _all_day(engine, ("22:00", 22), ("06:45", 23))  # (Away's own night came at 22:00, and is remembered)
    assert engine.away_mode.record.state == "away" and _chapter(engine) == "away_night"
    assert _pressed(await _tick(engine, at("06:46", 23))) == ["scene.away_night"]


async def test_a_day_with_nothing_fixed_ends_it_as_the_day_ends_and_the_look_comes_back(store, fake_ha, tmp_path):
    """The default alone, on every day: no chapter starts when it is over, so the look that is on is put back, as when somebody
    switches Cadence on. Else what was changed meanwhile would stay for good."""
    e, ha = await _inside(store, fake_ha, tmp_path)
    _tmpl(e, default="nightlight")
    await _tick(e, at("22:10"))
    assert _chapter(e) == "default:nightlight"
    await e.switch.off(today=True)
    assert e.switch.paused.until == at("00:00", 23)
    ha.calls.clear()
    await _all_day(e, ("22:11", 22), ("23:59", 22))
    calls = await _tick(e, at("00:00", 23))
    assert _pressed(calls) == ["scene.night_quiet"] and _faded(calls) == [] and BACK in _lines(e)


async def test_a_morning_kept_waiting_by_last_nights_chapter_brings_that_ones_look_back(store, fake_ha, tmp_path):
    """The evening's own chapter hold keeps the morning's first chapter back past its time: the switch goes by the time."""
    keeps = {"end": None, "hold": {"entity_id": HALL, "while_state": "on", "latest": "09:00"}}
    evening = _ch("evening", clock("18:30"), "evening_dark", **keeps)
    e, _ = await _inside(store, fake_ha, tmp_path, end=None, hold=evening.hold)
    await e.switch.off(today=True)
    await _all_day(e, ("06:45", 23))
    assert _pressed(await _tick(e, at("06:46", 23))) == ["scene.evening"] and _chapter(e) == "evening"
    assert _faded(await _tick(e, at("09:00", 23))) == [("scene.day_cloudy", 600)]


# ------------------------------------------------------------------------------------- off until somebody switches it on


async def test_switched_off_without_today_it_stays_off_over_two_midnights_and_a_restart(site, store, fake_ha, tmp_path):
    e, ha = site
    await e.switch.off()
    assert _lines(e)[-1] == OFF and e.switch.paused == Paused(at("22:00"), today=False)
    await _all_day(e, ("22:30", 22), ("00:00", 23), ("06:46", 23), ("18:30", 23))
    assert e.last_status.paused == {"since": at("22:00").isoformat(), "until": None}
    await e.stop()
    again = make_engine(store, ha, tmp_path)
    await _all_day(again, ("18:45", 23), ("00:00", 24), ("06:46", 24), ("12:00", 24))
    assert again.switch.paused == Paused(at("22:00"), today=False) and _chapter(again) == "breakfast"
    await again.switch.on()
    assert _lines(again)[-1] == ON
    calls = await _tick(again, at("12:01", 24))
    assert _pressed(calls) == ["scene.day_cloudy"] and _faded(calls) == [] and again.look_on.record["chapter_id"] == "breakfast"
    assert BACK not in _lines(again) and await _tick(again, at("12:02", 24)) == []


async def test_it_survives_a_restart(site, store, fake_ha, tmp_path):
    e, ha = site
    await e.switch.off(today=True)
    await _tick(e, at("22:01"))
    await e.stop()
    ha.connected.clear()
    again = make_engine(store, ha, tmp_path, connect=False)
    await _all_day(again, ("22:10", 22))  # (the first tick after a start runs before Home Assistant answers)
    assert again.last_status.paused == {"since": at("22:00").isoformat(), "until": at("06:46", 23).isoformat()}
    ha.connected.set()
    again.on_connection(True)
    await _all_day(again, ("22:11", 22), ("06:45", 23))
    assert _faded(await _tick(again, at("06:46", 23))) == [("scene.day_cloudy", 600)]


async def test_one_whose_end_came_while_cadence_was_stopped_is_over_on_the_first_tick(site, store, fake_ha, tmp_path):
    e, ha = site
    await e.switch.off(today=True)
    await e.stop()
    ha.connected.clear()
    again = make_engine(store, ha, tmp_path, connect=False)
    assert await _tick(again, at("12:00", 24)) == [] and again.switch.paused is None and _lines(again)[0] == BACK and "pause" not in _stored(again)
    ha.connected.set()
    again.on_connection(True)
    assert _faded(await _tick(again, at("12:01", 24))) == [("scene.day_cloudy", 600)]


@pytest.mark.parametrize("raw", ["off", {}, {"since": "yesterday", "today": True}, {"since": None}, {"since": "2026-09-22T22:00:00", "today": True}])
async def test_a_stored_switch_that_cannot_be_read_is_on(site, store, fake_ha, tmp_path, raw):
    """The last is a time in no time zone, which is no moment: nothing can be compared with it."""
    e, ha = site
    store.put(KIND_RUNTIME, "state", {**_stored(e), "pause": raw})
    again = make_engine(store, ha, tmp_path)
    assert again.switch.paused is None and again.look_on.record == e.look_on.record
    assert await _tick(again, at("22:01")) == [] and again.last_status.paused is None


async def test_it_can_always_be_switched_off(site):
    """Also when what the days run cannot be read: such a day has no fixed change, so "the rest of today" is over at midnight. The
    page is answered as a card is."""
    e, _ = site
    e.store.put(KIND_TEMPLATE, "standard_day", BROKEN)
    assert await commands.handle(e, {"command": "switch", "mode": "off_today"}) and e.switch.paused.until == at("00:00", 23)
    assert e.last_command["message"] == "Cadence is off until 00:00"
    await e.switch.on()
    answer = _client(e).post("/api/engine/switch", json={"mode": "off_today"})
    assert (answer.status_code, answer.json()) == (200, {"ok": True, "message": "Cadence is off until 00:00"})
    await e.switch.on()
    assert await commands.handle(e, {"command": "switch", "mode": "off"}) and "pause" in _stored(e)


async def test_a_template_of_tomorrows_that_cannot_be_read_does_not_stop_the_ticks(store, fake_ha, tmp_path):
    """The ticks of a day off go on as they do while Cadence is on. Once the template can be read again, so can its morning."""
    e, _ = await _inside(store, fake_ha, tmp_path, "17:00")
    whole = e.store.get(KIND_TEMPLATE, "standard_day")
    e.store.put(KIND_TEMPLATE, "broken", {**BROKEN, "id": "broken"})
    _plan(e, DAY2, template_id="broken")
    await _tick(e, at("17:01"))  # (on: it says nothing of tomorrow, and works)
    await e.switch.off(today=True)
    await _all_day(e, ("17:02", 22), ("17:30", 22))
    assert e.last_status.paused["until"] == at("00:00", 23).isoformat()
    e.store.put(KIND_TEMPLATE, "broken", {**whole, "id": "broken"})
    await _all_day(e, ("17:31", 22))
    assert e.last_status.paused["until"] == at("06:46", 23).isoformat()


async def test_a_day_whose_plan_is_no_document_has_no_fixed_change_either(site):
    e, _ = site
    e.store.put(KIND_PLAN, "2026-09-23", ["what"])
    await e.switch.off(today=True)
    assert e.switch.paused.until == at("00:00", 23)


@pytest.mark.parametrize("fault_in", ["the choice of the day's template", "the working out of its rows"])
async def test_a_fault_of_the_code_is_not_taken_for_a_day_that_cannot_be_read(site, monkeypatch, fault_in):
    """It would have said "off until 00:00", and nobody would have known why. It comes out, and nothing is half switched."""
    e, _ = site

    def fault(day, *args, **kwargs):
        raise TypeError("can't compare offset-naive and offset-aware datetimes")

    if fault_in == "the choice of the day's template":
        monkeypatch.setattr(e.decision, "decide", fault)
    else:
        monkeypatch.setattr(rows_module, "resolve_day", fault)
    with pytest.raises(TypeError):
        await e.switch.off(today=True)
    assert e.switch.paused is None and "pause" not in _stored(e)


async def test_a_press_between_a_hard_start_and_the_tick_that_records_it_says_what_that_tick_says(site):
    """Breakfast waits for a sensor, at the latest until 07:00; Lunch is at 11:45. Pressed at 07:00:20, before the tick: this morning
    has begun, so it is not over at 11:45 today."""
    e, _ = site
    waits = ChapterStart(kind="sensor", entity_id=SENSOR, to_state="on", earliest="06:00", latest="07:00")
    _tmpl(e, _ch("breakfast", waits, "day_cloudy"), _ch("lunch", clock("11:45"), "day_sunny"), default="nightlight")
    await _tick(e, at("06:59", 23))
    e.now = lambda: at("07:00", 23).replace(second=20)
    await e.switch.off(today=True)
    said = e.switch.paused.until
    await _tick(e, at("07:00", 23).replace(second=30))
    assert e.remembered.triggered["2026-09-23|breakfast"] == at("07:00", 23).isoformat()
    assert said == e.switch.paused.until == at("11:45", 24)


@pytest.mark.parametrize(
    ("evening_ends", "late_ends", "back"),
    [("02:00", None, "02:00"), (None, "06:00", "06:46")],
    ids=["the evening's end comes", "the end of what never started does not"],
)
async def test_a_hard_start_after_midnight_that_never_comes_changes_nothing_of_the_night(site, evening_ends, late_ends, back):
    """Late waits for a sensor that stays quiet, with its hard start at 01:00 and no mark for after midnight: the tick never starts it,
    and what the press says is when the night really ends."""
    e, _ = site
    waits = ChapterStart(kind="sensor", entity_id=SENSOR, to_state="on", earliest="21:00", latest="01:00")
    evening = _ch("evening", clock("18:30"), "evening_dark", end=clock(evening_ends) if evening_ends else None)
    late = _ch("late", waits, "day_sunny", end=clock(late_ends) if late_ends else None)
    _tmpl(e, _ch("breakfast", clock("06:46"), "day_cloudy"), evening, late, default="nightlight")
    await _tick(e, at("22:00"))
    await e.switch.off(today=True)
    said = e.switch.paused.until
    assert said == at(back, 23)
    for hhmm in ("00:30", "01:01", "01:59", "02:00", "06:00", "06:45", "06:46"):
        await _tick(e, at(hhmm, 23))
        assert (e.switch.paused is None) == (at(hhmm, 23) >= said), hhmm
        assert _chapter(e) != "late"


async def test_off_can_be_changed_to_off_for_today_and_back_without_anything_sent(site):
    e, _ = site
    await e.switch.off()
    await _tick(e, at("22:05"))
    await e.switch.off(today=True)
    assert _lines(e)[-1] == OFF_FOR_TODAY
    await _all_day(e, ("22:06", 22))
    said = len(_lines(e))
    await e.switch.off(today=True)  # as it is already: nothing to say
    assert len(_lines(e)) == said
    await e.switch.off()
    assert _lines(e)[said:] == [OFF] and e.switch.paused == Paused(at("22:06"), today=False)
    await _all_day(e, ("22:07", 22), ("06:46", 23), ("12:00", 23))
    assert _events(e) == []  # (the day before's: it has been off all this day)
    assert [x["type"] for x in e.day_journal.record.events if x["type"] == "pause"] == []


async def test_the_rest_of_today_counts_from_when_it_was_asked_for(site):
    """Off since Tuesday evening; on Thursday afternoon, from then on, for the rest of that day."""
    e, _ = site
    await e.switch.off()
    await _all_day(e, ("12:00", 23), ("15:00", 24))
    await e.switch.off(today=True)
    assert e.switch.paused == Paused(at("15:00", 24), today=True, until=at("06:46", 25))
    await _all_day(e, ("15:01", 24), ("06:45", 25))


# ------------------------------------------------------------------------------------- what it stops


async def test_it_stops_a_fade_under_way(store, fake_ha, tmp_path, monkeypatch):
    """Of the keypad scenes, the lamps and the music's volume, as a manual hold does: the lights stay where they are."""
    quick_lamp_checks(monkeypatch)
    e, ha = await _inside(store, fake_ha, tmp_path, "18:30", fade_minutes=20, music=ChapterMusic(plays=[PLAYLIST], setup=[LOUDER]))
    ha.lamp("light.lamp")
    lamp_editing.save_lamp_group(e, LampGroup(id="lounge", name="Lounge", entities=["light.lamp"]))
    _lamps(e, "glow", "evening_dark", {"light.lamp": 40})
    await _tick(e, at("18:30"))
    await _settle()
    assert e.exec.lutron_fades and e.lamps.fading and e.exec.active_fades == ["media_player.hall"] and e.look_on.transition
    ha.calls.clear()
    await e.switch.off(today=True)
    await _settle()
    assert ha.calls == [STOP] and not e.exec.lutron_fades and not e.lamps.fading and not e.exec.active_fades and e.look_on.transition is None
    ha.calls.clear()
    await _all_day(e, ("18:31", 22), ("18:50", 22))
    assert e.last_status.transition is None and _stored(e)["transition"] is None
    await e.stop()


async def test_music_that_waits_for_its_delay_is_not_started(store, fake_ha, tmp_path):
    soon = PLAYLIST.model_copy(update={"delay_seconds": 0.02})
    e, ha = await _inside(store, fake_ha, tmp_path, "18:30", music=ChapterMusic(plays=[soon]))
    await _tick(e, at("18:30"))
    await e.switch.off()
    await asyncio.sleep(0.05)
    assert not [c for c in ha.calls if c[0] == "media_player"] and not e.exec._delayed


async def test_a_press_in_the_middle_of_a_tick_waits_for_it_and_stops_what_it_began(store, fake_ha, tmp_path):
    """Home Assistant answers late: the look of the evening is half sent. A tick has one answer from beginning to end, so the switch
    waits for it, and then stops the fade that the tick has only just begun."""
    e, ha = await _inside(store, fake_ha, tmp_path, "18:30")
    answered = asyncio.Event()

    async def late(target, data) -> None:
        await answered.wait()

    ha.failing[("lutron_scene_fade", "fade_to_scene")] = late
    e.now = lambda: at("18:30")  # type: ignore[method-assign]
    tick = asyncio.create_task(_locked(e))
    await _settle()
    press = asyncio.create_task(e.switch.off(today=True))
    await _settle()
    assert not press.done() and e.switch.paused is None
    answered.set()
    await tick
    await press
    await _settle()
    assert e.switch.paused is not None and ha.calls[-1] == STOP and not e.exec.lutron_fades


async def _locked(e: Engine) -> None:
    """A tick as the loop runs one (`Site.tick_all`): under the lock."""
    async with e.lock:
        await e.tick()


async def test_a_change_by_hand_is_not_judged_from_the_press_on(site):
    """Also before the next tick: the lights are whoever's who changes them."""
    e, ha = site
    await e.switch.off()
    assert e.overlays.why_not() == "Cadence is off"
    await ha.fire("switch.led_evening", "off")
    assert not e.hold.active and e.keypad_changes.pending is None


async def test_run_only_when_occupied_stops_where_it_is(engine, fake_ha):
    """Nobody has been seen and the lights are fading off: they stay where they are, and the off scene is not pressed at the end."""
    fake_ha.config["time_zone"] = "Etc/GMT+7"
    engine.on_connection(True)
    _presence_setup(engine, fake_ha, at("19:00"), led="off", sensor="on")
    _tmpl(engine, _ch("evening", clock("18:30"), "evening_dark"), default=None, presence=_block())
    fake_ha.lutron_scenes = {f"scene.{s}": LIGHTS for s in ("evening", "all_off")}
    await _tick(engine, at("19:00"))
    engine.exec.forget_lutron_fades()
    fake_ha.set(SENSOR, "off")
    assert _faded(await _tick(engine, at("20:01"))) == [("scene.all_off", 600)]
    fake_ha.calls.clear()
    await engine.switch.off(today=True)
    await _settle()
    assert STOP in fake_ha.calls
    fake_ha.calls.clear()
    await _tick(engine, at("20:02"))
    assert engine.only_occupied.record is None and "Run only when occupied stopped: Cadence is off" in _lines(engine)
    fake_ha.calls.clear()
    await _all_day(engine, ("20:15", 22), ("21:00", 22))
    fake_ha.set(OFF_LED, "on")  # everything was switched off by hand meanwhile: nobody is there, and it stays dark
    await engine.switch.on()
    assert await _tick(engine, at("21:01")) == [] and engine.only_occupied.record.state == "empty"


async def test_a_template_changed_before_the_next_tick_puts_no_light_back(engine, fake_ha):
    """Lights stopped half-way down are put back for a change "from the next chapter", which is to change nothing until then: not
    when it is the switch that stopped them, for nothing is sent while Cadence is off."""
    fake_ha.config["time_zone"] = "Etc/GMT+7"
    engine.on_connection(True)
    _presence_setup(engine, fake_ha, at("19:00"), led="off", sensor="on")
    _tmpl(engine, _ch("evening", clock("18:30"), "evening_dark"), default=None, presence=_block())
    _tmpl(engine, _ch("party", clock("18:00"), "day_sunny"), default=None, tid="other", name="Other")
    await _tick(engine, at("19:00"))
    fake_ha.set(SENSOR, "off")
    await _tick(engine, at("20:01"))
    assert engine.only_occupied.record.state == "fading_off" and engine.only_occupied.record.snapshot
    await engine.switch.off()
    fake_ha.calls.clear()
    assert (await engine.template_change.ask({"template_id": "other", "when": "next_chapter"}))[1].endswith("(saved, Cadence is off)")
    await _settle()
    assert [c for c in fake_ha.calls if c[:2] != STOP[:2]] == [] and engine.only_occupied.record is None


# ------------------------------------------------------------------------------------- what it does not stop


async def test_what_it_does_not_stop(site):
    """A look applied by hand and a Test go out; the clock's starts and ends are remembered, said and written down."""
    e, ha = site
    await e.switch.off()
    assert await e.by_request.look(None, None)
    assert _pressed(ha.calls) == ["scene.evening"]
    ha.calls.clear()
    await e.by_request.try_scene(CadenceScene(**e.store.get(KIND_SCENE, "day_sunny")))
    assert _pressed(ha.calls) == ["scene.day_sunny"]
    ha.calls.clear()
    _quiet_since(ha, "22:05")
    await _all_day(e, ("01:29", 23), ("01:30", 23), ("06:46", 23))
    assert e.remembered.ended == {f"{DAY}|evening": at("01:30", 23).isoformat()} and "'Evening' ended at its latest time" in _lines(e)
    assert [x["id"] for x in e.last_status.events if x["type"] == "chapter"] == ["default:nightlight", "breakfast"]
    assert {x["band"] for x in e.last_status.events} == {"off"} and e.look_on.record["chapter_id"] == "evening"


async def test_a_lamp_scene_tried_goes_out_all_the_same(site, monkeypatch):
    quick_lamp_checks(monkeypatch)
    e, ha = site
    ha.lamp("light.lamp")
    lamp_editing.save_lamp_group(e, LampGroup(id="lounge", name="Lounge", entities=["light.lamp"]))
    await e.switch.off()
    await _tick(e, at("22:01"))
    lamp_editing.lamp_try(e, LampScene(id="glow", name="Glow", tone=LampColour(kelvin=2700), levels={"light.lamp": LampLevel(brightness=40)}))
    await e.lamps.settle()
    assert ha.attr("light.lamp", "brightness") == 102


async def test_a_quiet_evening_under_it_ends_at_its_latest_time_with_nothing_sent(site):
    e, ha = site
    await e.switch.off(today=True)
    _quiet_since(ha, "22:05")
    await _all_day(e, ("23:00", 22), ("23:15", 22), ("01:29", 23))
    assert _chapter(e) == "evening" and e.last_status.closing is None and "closing" not in e.look_on.record
    await _all_day(e, ("01:30", 23))
    assert _chapter(e) == "default:nightlight" and "'Evening' ended at its latest time" in _lines(e)


async def test_switched_off_while_the_evening_fades_out_the_chapter_goes_on(site):
    """The fade has stopped, so nothing is fading out any more, and the record no longer says so: the evening does not end when the
    fade would have been over, with somebody back in the hall. Switched on again, its look comes back."""
    e, ha = site
    _quiet_since(ha, "23:00")
    assert _faded(await _tick(e, at("23:15"))) == [("scene.night_quiet", 600)] and e.last_status.closing
    await e.switch.off()
    assert "closing" not in e.look_on.record and "closing" not in _stored(e)["applied"]
    await _settle()
    ha.calls.clear()
    await _tick(e, at("23:16"))
    assert e.last_status.closing is None
    _someone(ha)
    await _all_day(e, ("23:20", 22), ("23:25", 22), ("23:40", 22))
    assert _chapter(e) == "evening" and e.remembered.ended == {}
    await e.switch.on()
    assert _pressed(await _tick(e, at("23:41"))) == ["scene.evening"]


async def test_switched_on_in_a_quiet_building_the_evening_fades_out_from_there(site):
    e, ha = site
    _quiet_since(ha, "23:00")
    await _tick(e, at("23:15"))
    await e.switch.off()
    await _settle()
    ha.calls.clear()
    await _all_day(e, ("23:30", 22))
    await e.switch.on()
    calls = await _tick(e, at("23:31"))
    assert _faded(calls) == [("scene.night_quiet", 600)] and _pressed(calls) == []
    assert e.last_status.closing == {"since": at("23:31").isoformat(), "until": at("23:41").isoformat()}


async def test_a_manual_hold_in_force_stays_and_goes_at_the_next_chapter(site):
    e, _ = site
    e.hold.begin("The lights were changed by hand")
    await e.switch.off()
    await _all_day(e, ("22:05", 22))
    await e.switch.on()
    assert await _tick(e, at("22:06")) == [] and e.hold.active and e.last_status.paused is None  # (on again: the hold is the person's)
    await e.switch.off(today=True)
    await _all_day(e, ("01:29", 23))
    assert e.hold.active
    await _all_day(e, ("01:30", 23))
    assert not e.hold.active and "Manual hold released at chapter change" in _lines(e)


# ------------------------------------------------------------------------------------- switched on by hand


async def test_ended_by_hand_the_look_comes_back_at_once(store, fake_ha, tmp_path):
    e, ha = await _inside(store, fake_ha, tmp_path, music=ChapterMusic(plays=[PLAYLIST]))
    await e.switch.off(today=True)
    await _tick(e, at("22:01"))
    await ha.fire("switch.led_evening", "off")  # someone switches the lights off meanwhile
    await _all_day(e, ("22:10", 22))
    await e.switch.on()
    assert e.switch.paused is None and _lines(e)[-1] == ON
    calls = await _tick(e, at("22:11"))
    await _settle()
    assert _pressed(calls) == ["scene.evening"] and _faded(calls) == [] and not [c for c in ha.calls if c[0] == "media_player"]
    assert "Resumed: back to 'Evening' · On" in _lines(e) and BACK not in _lines(e)
    assert await _tick(e, at("22:12")) == [] and _events(e) == [("pause", True, "off"), ("pause", False, "lit")]


async def test_a_chapter_that_started_meanwhile_comes_on_at_once_with_its_music(store, fake_ha, tmp_path):
    """Off in the afternoon, on again in the evening: whoever switches it on sees the evening's look, not twenty minutes of nothing."""
    e, ha = await _inside(store, fake_ha, tmp_path, "17:30", music=ChapterMusic(plays=[PLAYLIST]), fade_minutes=20)
    await e.switch.off()
    await _all_day(e, ("18:30", 22), ("20:00", 22))
    assert e.look_on.record["chapter_id"] == "breakfast"
    await e.switch.on()
    calls = await _tick(e, at("20:01"))
    await _settle()
    assert _pressed(calls) == ["scene.evening"] and _faded(calls) == [] and e.look_on.record["chapter_id"] == "evening"
    assert len([c for c in ha.calls if c[0] == "media_player"]) == 1 and e.look_on.transition is None
    assert await _tick(e, at("20:02")) == []


async def test_switched_on_while_home_assistant_is_away_the_look_waits_for_it(site):
    e, ha = site
    await e.switch.off()
    await _tick(e, at("22:01"))
    ha.connected.clear()
    e.on_connection(False)
    await e.switch.on()
    assert await _tick(e, at("22:02")) == []
    ha.connected.set()
    e.on_connection(True)
    assert _pressed(await _tick(e, at("22:03"))) == ["scene.evening"]


async def test_switched_on_when_it_is_on_changes_nothing(site):
    e, _ = site
    said = _lines(e)
    await e.switch.on()
    assert await _tick(e, at("22:01")) == [] and _lines(e) == said and "pause" not in _stored(e)


async def test_a_look_picked_by_hand_just_after_switching_on_stands(site):
    e, ha = site
    await e.switch.off()
    await e.switch.on()
    assert await e.by_request.look("breakfast", None)
    ha.calls.clear()
    assert e.look_back.resumed is None


# ------------------------------------------------------------------------------------- how it is said, asked for and posted


async def test_the_command_and_the_route(site):
    """One way in for both (`Switch.use`), whose modes name how Cadence then is."""
    e, _ = site

    async def command(**data) -> tuple[bool, str]:
        ok = await commands.handle(e, {"command": "switch", **data})
        assert e.last_command["ok"] is ok
        return ok, e.last_command["message"]

    c = _client(e)
    ways = (
        ("off", Paused(at("22:00"), today=False), "Cadence is off"),
        ("off_today", Paused(at("22:00"), today=True, until=at("06:46", 23)), "Cadence is off until 06:46"),
        ("on", None, "Cadence is on"),
    )
    for mode, paused, says in ways:
        assert await command(mode=mode) == (True, says) and e.switch.paused == paused, mode
    assert _lines(e)[-3:] == [OFF, OFF_FOR_TODAY, ON]
    for mode, paused, says in ways:
        assert c.post("/api/engine/switch", json={"mode": mode}).json() == {"ok": True, "message": says} and e.switch.paused == paused, mode
    # as somebody writes it: capitals and spaces aside, and `off` with no quotes, which a script hands over as false
    assert await command(mode=" Off_Today ") == (True, "Cadence is off until 06:46")
    assert await command(mode=True) == (True, "Cadence is on") and await command(mode=False) == (True, "Cadence is off")
    await e.switch.on()
    for bad in ({}, {"mode": "today"}, {"mode": None}):
        ok, message = await command(**bad)
        assert not ok and message.startswith("mode must be on, off or off_today, not") and e.switch.paused is None
    # the route takes what the command takes: `true` and `false`, and it answers in the same words to what is neither
    assert c.post("/api/engine/switch", json={"mode": False}).json() == {"ok": True, "message": "Cadence is off"} and e.switch.paused is not None
    assert c.post("/api/engine/switch", json={"mode": True}).json() == {"ok": True, "message": "Cadence is on"} and e.switch.paused is None
    for body in ({}, {"mode": None}, {"mode": 1}, {"mode": ["off"]}):
        ok, message = await command(**body)
        answer = c.post("/api/engine/switch", json=body)
        assert not ok and (answer.status_code, answer.json()["detail"]) == (400, message) and e.switch.paused is None, body
    refused = c.post("/api/engine/switch", json={"mode": "today"})
    assert refused.status_code == 400 and refused.json()["detail"] == "mode must be on, off or off_today, not 'today'" and e.switch.paused is None


@pytest.mark.parametrize("data", [{"command": "pause", "mode": "on"}, {"command": "pause", "mode": "today"}])
async def test_there_is_no_command_that_says_the_opposite(site, data):
    """"Pause on" would have switched Cadence off. The switch goes by what Cadence then is."""
    e, _ = site
    assert not await commands.handle(e, data) and e.last_command["message"] == "Unknown command 'pause'" and e.switch.paused is None
    assert _client(e).post("/api/engine/pause", json=data).status_code == 404


async def test_who_switched_it_is_kept_with_the_line(site):
    e, _ = site
    await commands.handle(e, {"command": "switch", "mode": "off_today"}, {"user_id": "someone"})
    entry = next(x["entry"] for x in reversed(e.events) if x.get("type") == "log")
    assert (entry["level"], entry["kind"], entry["message"]) == ("info", "switch", OFF_FOR_TODAY)
    assert entry["detail"] == {"user_id": "someone"}


async def test_each_storyline_has_its_own(site, store, fake_ha, tmp_path):
    e, ha = site
    ext = _storyline(store, ha, tmp_path)
    await _tick(ext, at("22:00"))
    ha.calls.clear()
    await ha.emit_event("cadence_command", {"command": "switch", "mode": "off", "storyline": "exterior"})
    await asyncio.gather(*ext.command_tasks)
    assert ext.switch.paused is not None and e.switch.paused is None
    assert "pause" in ext.store.get(KIND_RUNTIME, "state") and "pause" not in _stored(e)
    await _all_day(ext, ("00:00", 23))
    assert _faded(await _tick(e, at("06:46", 23))) == [("scene.day_cloudy", 600)]
    again, ext_again = make_engine(store, ha, tmp_path), _storyline(store, ha, tmp_path)
    assert again.switch.paused is None and ext_again.switch.paused == ext.switch.paused


async def test_paused_is_posted_only_while_it_is(site):
    e, ha = site
    await _settle()

    def posted() -> tuple[str, dict]:
        _, state, attrs = _last(ha, STATUS_ENTITY)
        return state, attrs

    state, on = posted()
    assert state == "running" and "paused" not in on and "paused" not in e.last_status.model_dump()
    for today, until in ((False, None), (True, at("06:46", 23).isoformat())):
        await e.switch.off(today=today)
        await _tick(e, at("22:01"))
        await _settle()
        state, attrs = posted()
        assert state == "off" and attrs["paused"] == {"since": e.switch.paused.since.isoformat(), "until": until}
        assert e.last_status.model_dump()["paused"] == attrs["paused"]
        assert e.day_journal.record.marks["paused"] is True
    await e.switch.on()
    await _tick(e, at("22:02"))
    await _settle()
    state, attrs = posted()
    assert state == "running" and set(attrs) == set(on) and "paused" not in e.day_journal.record.marks
    assert _events(e) == [("pause", True, "off"), ("pause", False, "lit")]


@pytest.mark.parametrize(("today", "off"), [(False, "off"), (True, "off until 06:46")])
async def test_a_template_changed_while_it_is_off_is_saved_and_says_so(site, today, off):
    e, ha = site
    _tmpl(e, _ch("party", clock("18:00"), "day_sunny", fade_minutes=10), default=None, tid="other", name="Other")
    await e.switch.off(today=today)
    assert await e.template_change.ask({"template_id": "other"}) == (True, f"Today switched to Other (saved, Cadence is {off})")
    assert ha.calls == [] and _chapter(e) == "party"
    await e.switch.on()
    assert _pressed(await _tick(e, at("22:01"))) == ["scene.day_sunny"]  # the new template's, at once


async def test_the_day_is_worked_out_once_for_a_tick(site, monkeypatch):
    """What the day runs is asked before Away's step, for the switch, and handed on: today's rows are not worked out twice."""
    e, _ = site
    days: list = []
    resolve = rows_module.resolve_day

    def counted(day: date, *args):
        days.append(day)
        return resolve(day, *args)

    monkeypatch.setattr(rows_module, "resolve_day", counted)
    await _tick(e, at("22:01"))
    on = days.count(date(2026, 9, 22))
    await e.switch.off(today=True)
    days.clear()
    await _tick(e, at("22:02"))
    assert days.count(date(2026, 9, 22)) == on


def test_the_module_is_handed_the_time():
    """It never reads a clock of its own: the engine's is the only one."""
    from cadence.engine.overlays import pause

    assert "now(" not in open(pause.__file__, encoding="utf-8").read() and pause.datetime is datetime
