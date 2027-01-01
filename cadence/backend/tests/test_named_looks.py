"""Looks by a named condition (rule 9 of 0.26.0), and a site whose looks use none choosing exactly as before.

A look's `conditions` must all hold, beside whatever else its `when` asks, for the look to be chosen. They are judged for
the chapter's own day (a chapter carried past midnight, or one marked after it, is its night's, never the wall clock's
date), with the site's named conditions, what is switched by hand for that day, the calendars as read for that day, and
sensors as they are now. One that cannot be told (a calendar not read, a condition since removed) passes the look over:
the next look is tried, the chapter's default is the fallback. A look is judged again only where the chapter changes look
while it runs, exactly as its other conditions are; a chapter that picks its look once keeps it until its next start. A
look that reads a calendar through a named condition makes the calendars asked for again once a minute while one is not
read, as a rule does. Music choices by a named condition are in `test_chapter_music.py`."""

from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from cadence.config import Options
from cadence.engine.engine import KIND_SCENE, KIND_TEMPLATE
from cadence.engine.reporting.publish import STATUS_ENTITY
from cadence.engine.site import Site
from cadence.models import Chapter, ChapterMusic, ChapterStart, NamedCondition, RuleCondition, Template, TemplateRule, Variant, VariantCondition
from cadence.seed import load_seed
from cadence.services import commands, conditions

from .conftest import make_engine
from .test_chapter_ends import _ch, clock
from .test_default_chapter import OFF, _def, _grounds, _lamps, _tmpl, quick_checks  # noqa: F401 (a fixture)
from .test_default_chapter import _at as _level
from .test_engine import _configure, _freeze

TZ = ZoneInfo("Etc/GMT+7")
NORTH = "calendar.north_hall"
SOUTH = "calendar.south_rooms"
DAY = date(2026, 9, 22)  # a Tuesday
NEXT = DAY + timedelta(days=1)


def _cal(*terms: str, calendars: tuple[str, ...] = (NORTH,)) -> RuleCondition:
    return RuleCondition(kind="calendar", terms=list(terms), calendars=list(calendars))


def _named(cid: str, negate: bool = False) -> RuleCondition:
    return RuleCondition(kind="named", condition_id=cid, negate=negate)


GROUP_IN = NamedCondition(id="group_in", name="Group in", conditions=[_cal()])
WEDDING = NamedCondition(id="wedding", name="Wedding", conditions=[_cal("wedding", calendars=(SOUTH,))])
QUIET = NamedCondition(id="quiet_week", name="Quiet week", by_hand=True)
GUESTS_IN = NamedCondition(id="guests_in", name="Guests in", conditions=[RuleCondition(kind="entity", entity_id="input_boolean.guests")])
ALL_NAMED = (GROUP_IN, WEDDING, QUIET, GUESTS_IN)

PLAIN = Variant(key="plain", label="Plain", scene_ids=["evening_dark"])  # the default look: scene.evening


def _look(*conds: RuleCondition, key: str = "group", label: str = "Group", scene: str = "day_sunny", **when) -> Variant:
    return Variant(key=key, label=label, scene_ids=[scene], when=VariantCondition(conditions=list(conds), **when))


def _chapter(cid: str, name: str, time: str, *looks: Variant, reevaluate: bool = True, after_midnight: bool = False, music=None) -> Chapter:
    start = ChapterStart(kind="clock", time=time, after_midnight=after_midnight)
    return Chapter(id=cid, name=name, start=start, variants=[*looks, PLAIN], reevaluate=reevaluate, music=music)


def _hall(*looks: Variant, reevaluate: bool = True, music: ChapterMusic | None = None) -> Chapter:
    """One chapter all day, from 00:00."""
    return _chapter("hall", "Hall", "00:00", *looks, reevaluate=reevaluate, music=music)


def _site(eng, *chapters: Chapter, named: tuple = ALL_NAMED) -> None:
    """Every day runs "Hall day" (these chapters); two calendars; no rule; the asleep and guests switches off."""
    _configure(eng, eng.ha)
    eng.store.put(KIND_TEMPLATE, "hall_day", Template(id="hall_day", name="Hall day", chapters=list(chapters)).model_dump())
    s = eng.settings()
    s.calendars = [NORTH, SOUTH]
    s.rules = []
    s.default_template_id = "hall_day"
    s.named_conditions = list(named)
    s.asleep_entity = "input_boolean.asleep"
    eng.save_settings(s)
    eng.ha.set("input_boolean.guests", "off")
    eng.ha.set("input_boolean.asleep", "off")


@pytest.fixture
def eng(store, fake_ha, tmp_path):
    load_seed(store, "starter")
    fake_ha.config["time_zone"] = "Etc/GMT+7"
    return make_engine(store, fake_ha, tmp_path)


def _at(d: date, hh: int, mm: int = 0, ss: int = 0) -> datetime:
    return datetime(d.year, d.month, d.day, hh, mm, ss, tzinfo=TZ)


async def _tick(eng, d: date, hh: int, mm: int = 0, ss: int = 0) -> None:
    _freeze(eng, _at(d, hh, mm, ss))
    await eng.tick()
    for _ in range(5):  # the publisher posts from a background task
        await asyncio.sleep(0)


def _booking(fake_ha, day: date, summary: str, calendar: str = NORTH) -> None:
    fake_ha.calendar_events.append({"calendar": calendar, "summary": summary, "start": day.isoformat(), "end": (day + timedelta(days=1)).isoformat()})


def _stale(eng) -> None:
    """Every cached day past its 15 minutes: the next tick reads the calendars again."""
    for k, (t, v) in list(eng.calendars.calendar_cache.items()):
        eng.calendars.calendar_cache[k] = (t - 901, v)


def _scenes(fake_ha, since: int = 0) -> list[str]:
    """The keypad scenes sent since call number `since`."""
    return [c[2]["entity_id"] for c in fake_ha.calls[since:] if c[:2] == ("scene", "turn_on")]


def _reads(fake_ha) -> int:
    return sum(1 for c in fake_ha.calls if c[:2] == ("calendar", "get_events"))


def _lines(eng, kind: str = "chapter") -> list[str]:
    return [e["entry"]["message"] for e in eng.events if e.get("type") == "log" and e["entry"]["kind"] == kind]


def _warnings(eng) -> list[str]:
    return [e["entry"]["message"] for e in eng.events if e.get("type") == "log" and e["entry"]["level"] in ("warning", "error")]


def _on(eng, fake_ha) -> tuple:
    """The look that is on (`applied`), the one the status names, and the one the posted status entity names."""
    posted = next(p for p in reversed(fake_ha.posted) if p[0] == STATUS_ENTITY)[2]
    return (eng.look_on.record["variant_key"], (eng.last_status.variant or {}).get("key"), (posted.get("variant") or {}).get("key"))


# ---------------------------------------------------------------------------------------------------- holds, or not


async def test_a_look_is_chosen_while_its_named_condition_holds(eng, fake_ha):
    _site(eng, _hall(_look(_named("group_in"))))
    _booking(fake_ha, DAY, "Choir visit")
    await _tick(eng, DAY, 9)
    assert _scenes(fake_ha) == ["scene.day_sunny"]
    assert _on(eng, fake_ha) == ("group", "group", "group")
    assert _lines(eng) == ["Entering 'Hall' · Group"]
    # The booking is cancelled: once read, the chapter (it changes look while it runs) changes look, as for any condition.
    fake_ha.calendar_events.clear()
    _stale(eng)
    n = len(fake_ha.calls)
    await _tick(eng, DAY, 9, 20)
    assert _scenes(fake_ha, n) == ["scene.evening"]
    assert _on(eng, fake_ha) == ("plain", "plain", "plain")
    assert _lines(eng)[1:] == ["Variant change → 'Hall' · Plain"]
    assert _warnings(eng) == []


async def test_a_look_is_passed_over_while_its_named_condition_does_not_hold(eng, fake_ha):
    _site(eng, _hall(_look(_named("group_in"))))
    _booking(fake_ha, NEXT, "Choir visit")  # tomorrow: not today's
    await _tick(eng, DAY, 9)
    assert _scenes(fake_ha) == ["scene.evening"]
    assert _on(eng, fake_ha) == ("plain", "plain", "plain")
    assert _lines(eng) == ["Entering 'Hall' · Plain"]


async def test_not_a_named_condition(eng, fake_ha):
    """"Not Group in" holds on a day with no booking, and not on one with a booking."""
    _site(eng, _hall(_look(_named("group_in", negate=True), key="free", label="Free", scene="day_cloudy")))
    await _tick(eng, DAY, 9)
    assert _scenes(fake_ha) == ["scene.day_cloudy"] and _on(eng, fake_ha)[0] == "free"
    _booking(fake_ha, DAY, "Choir visit")
    _stale(eng)
    await _tick(eng, DAY, 9, 20)
    assert _on(eng, fake_ha) == ("plain", "plain", "plain")


async def test_every_named_condition_of_a_look_must_hold(eng, fake_ha):
    _site(eng, _hall(_look(_named("group_in"), _named("wedding"))))
    _booking(fake_ha, DAY, "Choir visit")
    await _tick(eng, DAY, 9)
    assert _on(eng, fake_ha) == ("plain", "plain", "plain")  # Group in holds, Wedding does not
    _booking(fake_ha, DAY, "Wedding reception", calendar=SOUTH)
    _stale(eng)
    n = len(fake_ha.calls)
    await _tick(eng, DAY, 9, 20)
    assert _scenes(fake_ha, n) == ["scene.day_sunny"] and _on(eng, fake_ha) == ("group", "group", "group")


async def test_a_named_condition_beside_another_part_of_the_look(eng, fake_ha):
    """The look asks for the building asleep and Group in: both must hold."""
    _site(eng, _hall(_look(_named("group_in"), asleep=True)))
    _booking(fake_ha, DAY, "Choir visit")
    await _tick(eng, DAY, 9)
    assert _on(eng, fake_ha)[0] == "plain"  # Group in holds, the building is not asleep
    fake_ha.set("input_boolean.asleep", "on")
    await _tick(eng, DAY, 9, 5)
    assert _on(eng, fake_ha) == ("group", "group", "group")
    fake_ha.calendar_events.clear()
    _stale(eng)
    await _tick(eng, DAY, 9, 20)
    assert _on(eng, fake_ha)[0] == "plain"  # asleep, but Group in no longer holds


async def test_a_sensor_inside_a_named_condition_is_read_as_it_is_now(eng, fake_ha):
    """"Guests in" reads a switch: the look follows it in a chapter that changes look while it runs; unavailable is
    "cannot tell", and the look is passed over."""
    _site(eng, _hall(_look(_named("guests_in"))))
    await _tick(eng, DAY, 9)
    assert _on(eng, fake_ha)[0] == "plain"
    fake_ha.set("input_boolean.guests", "on")
    await _tick(eng, DAY, 9, 5)
    assert _on(eng, fake_ha)[0] == "group"
    fake_ha.set("input_boolean.guests", "unavailable")
    await _tick(eng, DAY, 9, 10)
    assert _on(eng, fake_ha)[0] == "plain"
    assert _lines(eng) == ["Entering 'Hall' · Plain", "Variant change → 'Hall' · Group", "Variant change → 'Hall' · Plain"]


# ---------------------------------------------------------------------------------------------------- cannot tell


async def test_a_look_that_cannot_be_told_is_passed_over_and_taken_on_a_later_tick(eng, fake_ha):
    """The north calendar is not answered: Group in cannot be told, so the default look comes on; the calendars are asked
    for again once a minute, and once the calendar answers the chapter changes look on that tick."""
    _site(eng, _hall(_look(_named("group_in"))))
    _booking(fake_ha, DAY, "Choir visit")
    fake_ha.unanswered_calendars = {NORTH}
    await _tick(eng, DAY, 9)
    assert _scenes(fake_ha) == ["scene.evening"] and _on(eng, fake_ha) == ("plain", "plain", "plain") and _reads(fake_ha) == 1
    await _tick(eng, DAY, 9, 0, 30)
    assert _reads(fake_ha) == 1  # under a minute since the last call
    await _tick(eng, DAY, 9, 1)
    assert _reads(fake_ha) == 2 and _on(eng, fake_ha)[0] == "plain"  # asked again; still not answered
    fake_ha.unanswered_calendars = set()
    n = len(fake_ha.calls)
    await _tick(eng, DAY, 9, 2)
    assert _reads(fake_ha) == 3
    assert _scenes(fake_ha, n) == ["scene.day_sunny"] and _on(eng, fake_ha) == ("group", "group", "group")
    assert _lines(eng) == ["Entering 'Hall' · Plain", "Variant change → 'Hall' · Group"]
    for mm in (3, 4, 5, 6):
        await _tick(eng, DAY, 9, mm)
    assert _reads(fake_ha) == 3  # every calendar read: its fifteen minutes, as before


async def test_a_chapter_that_picks_its_look_once_keeps_it_until_its_next_start(eng, fake_ha):
    """The same, in chapters that pick their look once: the calendar answering mid-chapter changes nothing sent; the next
    chapter's start takes the look."""
    group = _look(_named("group_in"))
    _site(eng, _chapter("morning", "Morning", "00:00", group, reevaluate=False), _chapter("noon", "Noon", "12:00", group, reevaluate=False))
    _booking(fake_ha, DAY, "Choir visit")
    fake_ha.unanswered_calendars = {NORTH}
    await _tick(eng, DAY, 9)
    assert _scenes(fake_ha) == ["scene.evening"] and eng.look_on.record["variant_key"] == "plain"
    fake_ha.unanswered_calendars = set()
    n = len(fake_ha.calls)
    for mm in (1, 2, 10, 30):
        await _tick(eng, DAY, 9, mm)
    assert _reads(fake_ha) >= 2  # read meanwhile
    assert _scenes(fake_ha, n) == [] and eng.look_on.record["variant_key"] == "plain"
    assert _lines(eng) == ["Entering 'Morning' · Plain"]
    await _tick(eng, DAY, 12)
    assert _scenes(fake_ha, n) == ["scene.day_sunny"] and _on(eng, fake_ha) == ("group", "group", "group")
    assert _lines(eng) == ["Entering 'Morning' · Plain", "Entering 'Noon' · Group"]


async def test_a_look_that_reads_no_calendar_asks_for_none_again(eng, fake_ha):
    """A look on a condition switched by hand only, with the north calendar not answered: no call beyond the usual."""
    _site(eng, _hall(_look(_named("quiet_week"))))
    fake_ha.unanswered_calendars = {NORTH}
    for mm in range(0, 10):
        await _tick(eng, DAY, 9, mm)
    assert _reads(fake_ha) == 1


async def test_a_look_that_reads_a_calendar_says_a_failing_call_once(eng, fake_ha):
    """A storyline whose only calendar condition is in a look (through a named condition) says a failing call once per
    outage, as one with a calendar rule does, from the tick after the look was first judged."""
    _site(eng, _hall(_look(_named("group_in"))))
    await _tick(eng, DAY, 9)
    fake_ha.failing[("calendar", "get_events")] = "boom"
    for mm in (20, 21, 22):
        _stale(eng)
        await _tick(eng, DAY, 9, mm)
    assert _lines(eng, "calendar") == ["The calendars could not be read: boom"]
    assert _on(eng, fake_ha)[0] == "plain"
    del fake_ha.failing[("calendar", "get_events")]
    await _tick(eng, DAY, 9, 23)
    assert _lines(eng, "calendar") == ["The calendars could not be read: boom", "The calendars are being read again"]


# ---------------------------------------------------------------------------------------------------- the chapter's own day


@pytest.mark.parametrize("booked", [DAY, NEXT])
async def test_a_chapter_carried_past_midnight_judges_its_own_day(eng, fake_ha, booked):
    """Night (22:00) runs on past midnight until Morning (07:00): it is the night's of the 22nd. A booking on the 23rd does
    not give it the Group look at 01:00; a booking on the 22nd keeps it."""
    _site(eng, _chapter("morning", "Morning", "07:00"), _chapter("night", "Night", "22:00", _look(_named("group_in"))))
    _booking(fake_ha, booked, "Choir visit")
    want = "group" if booked == DAY else "plain"
    await _tick(eng, DAY, 22, 5)
    assert _on(eng, fake_ha) == (want, want, want)
    n = len(fake_ha.calls)
    for hh, mm in ((0, 0), (0, 30), (1, 0)):
        await _tick(eng, NEXT, hh, mm)
    assert eng.last_status.chapter["id"] == "night" and eng.look_on.record["date"] == DAY.isoformat()
    assert _scenes(fake_ha, n) == [] and _on(eng, fake_ha) == (want, want, want)
    assert _lines(eng) == [f"Entering 'Night' · {want.title()}"]


@pytest.mark.parametrize("booked", [DAY, NEXT])
async def test_a_chapter_marked_after_midnight_judges_its_own_day(eng, fake_ha, booked):
    """Late starts at 01:00 on the 23rd and belongs to the 22nd: its look is judged for the 22nd."""
    late = _chapter("late", "Late", "01:00", _look(_named("group_in")), after_midnight=True)
    _site(eng, _chapter("morning", "Morning", "07:00"), _chapter("evening", "Evening", "18:00"), late)
    _booking(fake_ha, booked, "Choir visit")
    want = "group" if booked == DAY else "plain"
    await _tick(eng, DAY, 23)
    n = len(fake_ha.calls)
    await _tick(eng, NEXT, 1, 30)
    assert eng.last_status.chapter["id"] == "late" and eng.look_on.record["date"] == DAY.isoformat()
    assert _scenes(fake_ha, n) == [{"group": "scene.day_sunny", "plain": "scene.evening"}[want]]
    assert _on(eng, fake_ha) == (want, want, want)
    await _tick(eng, NEXT, 2)
    assert _on(eng, fake_ha)[0] == want and _lines(eng)[-1] == f"Entering 'Late' · {want.title()}"


# ---------------------------------------------------------------------------------------------------- removed, by hand


async def test_a_look_naming_a_condition_that_does_not_exist_is_passed_over(eng, fake_ha):
    """A look naming a condition the site does not have (stored by an import, or an old page): cannot tell, the look is
    passed over, nothing is said and nothing stops the tick."""
    _site(eng, _hall(_look(_named("gone"))))
    await _tick(eng, DAY, 9)
    assert _on(eng, fake_ha) == ("plain", "plain", "plain") and _warnings(eng) == []


async def test_a_condition_removed_while_a_look_uses_it(eng, fake_ha):
    _site(eng, _hall(_look(_named("group_in"))))
    _booking(fake_ha, DAY, "Choir visit")
    await _tick(eng, DAY, 9)
    assert _on(eng, fake_ha)[0] == "group"
    s = eng.settings()
    s.named_conditions = [WEDDING]  # saved past the guard
    eng.save_settings(s)
    await _tick(eng, DAY, 9, 5)
    assert _on(eng, fake_ha) == ("plain", "plain", "plain")
    assert _lines(eng)[-1] == "Variant change → 'Hall' · Plain" and _warnings(eng) == []


async def test_a_condition_by_hand_only_switched_on_for_the_day(eng, fake_ha):
    """Not switched on: it does not hold. Switched on for today: the chapter takes the look at its next tick; switched
    on for tomorrow: today is unchanged; switched off: back to the default look."""
    _site(eng, _hall(_look(_named("quiet_week"), key="quiet", label="Quiet", scene="day_cloudy")))
    await _tick(eng, DAY, 9)
    assert _on(eng, fake_ha)[0] == "plain"
    assert conditions.switch_condition(eng, "quiet_week", NEXT, True)[0]
    await _tick(eng, DAY, 9, 5)
    assert _on(eng, fake_ha)[0] == "plain"
    n = len(fake_ha.calls)
    assert conditions.switch_condition(eng, "quiet_week", DAY, True)[0]
    assert _scenes(fake_ha, n) == []  # the switch itself sends nothing
    await _tick(eng, DAY, 9, 6)
    assert _scenes(fake_ha, n) == ["scene.day_cloudy"] and _on(eng, fake_ha) == ("quiet", "quiet", "quiet")
    assert conditions.switch_condition(eng, "quiet_week", DAY, False)[0]
    await _tick(eng, DAY, 9, 7)
    assert _on(eng, fake_ha)[0] == "plain"
    assert _lines(eng) == ["Entering 'Hall' · Plain", "Variant change → 'Hall' · Quiet", "Variant change → 'Hall' · Plain"]
    assert _lines(eng, "condition") == [
        "Quiet week: switched on by hand for Sep 23",
        "Quiet week: switched on by hand for Sep 22",
        "Quiet week: switched off by hand for Sep 22",
    ]


async def test_switched_off_by_hand_beats_the_calendar(eng, fake_ha):
    _site(eng, _hall(_look(_named("group_in"))))
    _booking(fake_ha, DAY, "Choir visit")
    await _tick(eng, DAY, 9)
    assert _on(eng, fake_ha)[0] == "group"
    assert conditions.switch_condition(eng, "group_in", DAY, False)[0]
    await _tick(eng, DAY, 9, 1)
    assert _on(eng, fake_ha)[0] == "plain"


async def test_a_switch_mid_chapter_in_a_chapter_that_picks_once(eng, fake_ha):
    quiet = _look(_named("quiet_week"), key="quiet", label="Quiet", scene="day_cloudy")
    _site(eng, _chapter("morning", "Morning", "00:00", quiet, reevaluate=False), _chapter("noon", "Noon", "12:00", quiet, reevaluate=False))
    await _tick(eng, DAY, 9)
    n = len(fake_ha.calls)
    assert conditions.switch_condition(eng, "quiet_week", DAY, True)[0]
    for mm in (1, 30):
        await _tick(eng, DAY, 10, mm)
    assert _scenes(fake_ha, n) == [] and eng.look_on.record["variant_key"] == "plain"
    await _tick(eng, DAY, 12)
    assert _scenes(fake_ha, n) == ["scene.day_cloudy"] and _on(eng, fake_ha) == ("quiet", "quiet", "quiet")


async def test_nothing_is_judged_before_the_building_is_placed(store, fake_ha, tmp_path):
    """A first start: before Home Assistant has said where the building is, the clock is not the building's, so a look's
    named condition is not judged (passed over); once placed, it is."""
    load_seed(store, "starter")
    fake_ha.config["time_zone"] = "Etc/GMT+7"
    eng = make_engine(store, fake_ha, tmp_path, connect=False)
    fake_ha.connected.clear()  # the first tick after a start runs before Home Assistant answers
    _site(eng, _hall(_look(_named("quiet_week"))))
    store.put("by_hand", "main", {DAY.isoformat(): {"quiet_week": True}})  # switched on for the day
    assert eng.place.where is None
    await _tick(eng, DAY, 9)
    assert eng.last_status.variant["key"] == "plain" and _scenes(fake_ha) == []
    fake_ha.connected.set()
    eng.on_connection(True)
    await _tick(eng, DAY, 9, 1)
    assert _on(eng, fake_ha) == ("group", "group", "group") and _scenes(fake_ha) == ["scene.day_sunny"]


# ---------------------------------------------------------------------------------------------------- other paths


async def test_a_look_applied_by_hand_with_none_named_is_chosen_the_same_way(eng, fake_ha):
    """"Start this chapter now" chooses its look as the tick does."""
    _site(eng, _hall(_look(_named("group_in"))))
    await _tick(eng, DAY, 9)
    assert _on(eng, fake_ha)[0] == "plain"
    assert conditions.switch_condition(eng, "group_in", DAY, True)[0]
    n = len(fake_ha.calls)
    assert await commands.handle(eng, {"command": "apply", "chapter_id": "hall"})
    assert _scenes(fake_ha, n) == ["scene.day_sunny"] and eng.look_on.record["variant_key"] == "group"
    assert _lines(eng)[-1] == "Manual apply 'Hall' · Group"


@pytest.mark.usefixtures("quick_checks")
@pytest.mark.parametrize("switched", [True, False])
async def test_the_default_beneath_a_chapter_judges_its_look_for_the_chapter_s_day(eng, fake_ha, switched):
    """A template whose chapters' looks leave the rest of the lamps to the default: the default's look laid beneath
    Evening's is chosen by its named condition too ("Quiet": light.b at 20 %; else "Dark": no lamp)."""
    _grounds(eng, fake_ha)
    _lamps(eng, "evening", "day_sunny", {"light.a": 40})
    _lamps(eng, "night", "day_cloudy", {"light.a": 10, "light.b": 20})
    _def(eng, variants=[_look(_named("quiet_week"), key="quiet", label="Quiet", scene="day_cloudy"), Variant(key="dark", label="Dark")])
    _tmpl(eng, _ch("evening", clock("18:00"), "day_sunny"), unnamed_lamps="default")
    s = eng.settings()
    s.named_conditions = [QUIET]
    eng.save_settings(s)
    await _tick(eng, DAY, 17)
    if switched:
        assert conditions.switch_condition(eng, "quiet_week", DAY, True)[0]
    await _tick(eng, DAY, 19)
    await eng.lamps.settle()
    assert eng.look_on.record["chapter_id"] == "evening"
    assert eng.lamps.targets == {"light.a": _level(40), "light.b": _level(20) if switched else OFF, "light.c": OFF, "switch.d": OFF}


async def test_two_storylines_share_the_site_s_named_conditions(store, fake_ha, tmp_path):
    """One booking, and one switch by hand, reach both storylines' looks; each chooses among its own."""
    load_seed(store, "starter")
    fake_ha.config["time_zone"] = "Etc/GMT+7"
    store.put("storyline", "exterior", {"id": "exterior", "name": "Exterior"})
    site = Site(fake_ha, store, Options(dry_run=False, data_dir=tmp_path), lambda e: None)  # type: ignore[arg-type]
    main, ext = site.main, site.engine("exterior")
    for e in (main, ext):
        e.on_connection(True)
    _site(main, _hall(_look(_named("group_in"))), named=(GROUP_IN,))
    for sid in ("x_dim", "x_bright"):
        ext.store.put("scene", sid, {"id": sid, "name": sid, "ha_scenes": [{"entity_id": f"scene.{sid}", "led_entity": f"switch.led_{sid}"}]})
        fake_ha.set(f"switch.led_{sid}", "off")
    looks = [_look(_named("group_in"), key="lit", label="Lit", scene="x_bright"), Variant(key="dim", label="Dim", scene_ids=["x_dim"])]
    ch = Chapter(id="paths", name="Paths", start=ChapterStart(kind="clock", time="00:00"), variants=looks)
    ext.store.put(KIND_TEMPLATE, "x_day", Template(id="x_day", name="Exterior day", chapters=[ch]).model_dump())
    s = ext.settings()
    assert [n.id for n in s.named_conditions] == ["group_in"] and s.calendars == [NORTH, SOUTH]  # the site's
    s.default_template_id, s.rules = "x_day", []
    ext.save_settings(s)
    _booking(fake_ha, DAY, "Choir visit")
    for e in (main, ext):
        await _tick(e, DAY, 9)
    assert main.look_on.record["variant_key"] == "group" and ext.look_on.record["variant_key"] == "lit"
    assert ("scene", "turn_on", {"entity_id": "scene.x_bright"}, None) in fake_ha.calls
    assert conditions.switch_condition(main, "group_in", DAY, False)[0]
    for e in (main, ext):
        await _tick(e, DAY, 9, 5)
    assert main.look_on.record["variant_key"] == "plain" and ext.look_on.record["variant_key"] == "dim"


# ---------------------------------------------------------------------------------------------------- the promise


def _promise_site(eng, case: str) -> None:
    """The starter's Standard day (looks by sky, daylight and motion; Breakfast changed to pick its look once), two
    calendars with a booking, an asleep switch; for "rule", a named condition the rules use and no look uses."""
    _configure(eng, eng.ha)
    for sid in eng.scenes():  # every look sends something
        sc = eng.store.get(KIND_SCENE, sid)
        if not sc["ha_scenes"]:
            sc["ha_scenes"] = [{"entity_id": f"scene.{sid}", "led_entity": f"switch.led_{sid}"}]
            eng.store.put(KIND_SCENE, sid, sc)
            eng.ha.set(f"switch.led_{sid}", "off")
    t = Template(**eng.store.get(KIND_TEMPLATE, "standard_day"))
    next(c for c in t.chapters if c.id == "breakfast").reevaluate = False
    eng.store.put(KIND_TEMPLATE, "standard_day", t.model_dump())
    s = eng.settings()
    s.sky.smooth_minutes = 0
    s.sky.min_stay_minutes = 0
    s.calendars = [NORTH, SOUTH]
    s.asleep_entity = "input_boolean.asleep"
    s.default_template_id = "standard_day"
    if case == "rule":
        s.named_conditions = [GROUP_IN]
        s.rules = [TemplateRule(id="group", name="Group", template_id="standard_day", conditions=[_named("group_in")], set_occupied=True)]
    eng.save_settings(s)
    eng.ha.set("input_boolean.asleep", "off")
    _booking(eng.ha, DAY, "Choir visit")


def _lux(hh: int, mm: int) -> int:
    t = hh * 60 + mm
    return 0 if t < 7 * 60 + 40 or t > 19 * 60 + 30 else 600 if 10 * 60 <= t < 12 * 60 or 14 * 60 <= t < 16 * 60 else 120


async def _promise_trace(eng, fake_ha, store, monkeypatch, case: str) -> dict:
    """A day and a night every 10 minutes, the sky, motion and asleep changing, the calendars read again every 15 minutes:
    what is chosen, sent and said, the calendar calls, and the store's reads by kind."""
    _promise_site(eng, case)
    reads: dict[str, int] = {}
    for name in ("get", "list", "list_range", "keyed"):
        real = getattr(store, name)

        def counted(kind, *a, _real=real, **k):
            reads[kind] = reads.get(kind, 0) + 1
            return _real(kind, *a, **k)

        monkeypatch.setattr(store, name, counted)
    looks: list = []
    start = _at(DAY, 0, 0)
    for i in range(6 * 26):
        t = start + timedelta(minutes=10 * i)
        fake_ha.set("sensor.lux", str(_lux(t.hour, t.minute)), device_class="illuminance")
        moving = t.hour in (5, 13, 22) and t.minute < 30
        fake_ha.set("binary_sensor.motion", "on" if moving else "off", _age_s=0 if moving else 3600)
        if not moving:
            eng.sensors.motion_last_on.clear()  # the motion hold is on the real clock: the simulated day does not wait for it
        fake_ha.set("input_boolean.asleep", "on" if t.hour >= 22 or t.hour < 6 else "off")
        if i % 2 == 0:
            _stale(eng)
        _freeze(eng, t)
        await eng.tick()
        for _ in range(5):
            await asyncio.sleep(0)
        a = eng.look_on.record or {}
        seen = [t.strftime("%d %H:%M"), a.get("chapter_id"), a.get("variant_key"), (eng.last_status.variant or {}).get("key")]
        if not looks or looks[-1][1:] != seen[1:]:
            looks.append(seen)
    monkeypatch.undo()
    sent = [c for c in fake_ha.calls if c[:2] != ("calendar", "get_events")]
    said = [(e["entry"]["level"], e["entry"]["kind"], e["entry"]["message"]) for e in eng.events if e.get("type") == "log"]
    digest = hashlib.sha256(json.dumps([sent, said], default=str).encode()).hexdigest()
    return {"looks": looks, "sent": len(sent), "said": len(said), "digest": digest, "calendar_calls": _reads(fake_ha), "reads": reads}


# Recorded at ca5cfae (the commit before this task) from a `git archive` export, with this test's own `_promise_trace`. Since
# 0.29.0 the templates are read less (624 and 576 times): a past day no rule took is no longer judged again on every tick. Since
# 0.30.0 the plans are read 312 times less, the templates and the settings 156: which default today has is worked out from those
# already read. Since 0.31.0 the same holds of yesterday's (the plans 348 times less, the templates 174), the steps of
# a tick go by the settings it began with (1764 times less), and what is posted of each template no longer asks for the day's own
# hours (the plans 156 times less, once a tick).
# 0.35.0: one more read of the templates a tick (156), for sensor.cadence_playlists.
AS_BEFORE: dict[str, dict] = {
    "no_named": {
        "looks": [
            ["22 00:00", "nightlight_early", "quiet", "quiet"],
            ["22 05:00", "nightlight_early", "motion", "motion"],
            ["22 05:30", "nightlight_early", "quiet", "quiet"],
            ["22 06:50", "coffee", "dark", "dark"],
            ["22 07:30", "breakfast", "dark", "dark"],
            ["22 07:40", "breakfast", "dark", "light"],
            ["22 08:30", "daytime_am", "cloudy", "cloudy"],
            ["22 10:00", "daytime_am", "sunny", "sunny"],
            ["22 11:50", "meal_lunch", "sunny", "sunny"],
            ["22 12:00", "meal_lunch", "cloudy", "cloudy"],
            ["22 13:20", "daytime_pm", "cloudy", "cloudy"],
            ["22 14:00", "daytime_pm", "sunny", "sunny"],
            ["22 16:00", "daytime_pm", "cloudy", "cloudy"],
            ["22 17:00", "meal_dinner", "cloudy", "cloudy"],
            ["22 18:30", "evening", "daylight", "daylight"],
            ["22 19:40", "late_night", "on", "on"],
            ["22 22:00", "nightlight_late", "motion", "motion"],
            ["22 22:30", "nightlight_late", "quiet", "quiet"],
            ["23 00:00", "nightlight_early", "quiet", "quiet"],
        ],
        "sent": 18,
        "said": 48,
        "digest": "f2442a79be30e7cc92e09ee1b4f23ad452434fdd8457b58ae0f6ef473d530a21",
        "calendar_calls": 78,
        "reads": {"away": 312, "lamp_group": 54, "lamp_scene": 18, "plan": 7752, "scene": 192, "settings": 738, "template": 6900},
    },
    "rule": {
        "looks": [
            ["22 00:00", "nightlight_early", "quiet", "quiet"],
            ["22 05:00", "nightlight_early", "motion", "motion"],
            ["22 05:30", "nightlight_early", "quiet", "quiet"],
            ["22 06:50", "coffee", "dark", "dark"],
            ["22 07:30", "breakfast", "dark", "dark"],
            ["22 07:40", "breakfast", "dark", "light"],
            ["22 08:30", "daytime_am", "cloudy", "cloudy"],
            ["22 10:00", "daytime_am", "sunny", "sunny"],
            ["22 11:50", "meal_lunch", "sunny", "sunny"],
            ["22 12:00", "meal_lunch", "cloudy", "cloudy"],
            ["22 13:20", "daytime_pm", "cloudy", "cloudy"],
            ["22 14:00", "daytime_pm", "sunny", "sunny"],
            ["22 16:00", "daytime_pm", "cloudy", "cloudy"],
            ["22 17:00", "meal_dinner", "cloudy", "cloudy"],
            ["22 18:30", "evening", "daylight", "daylight"],
            ["22 19:40", "late_night", "on", "on"],
            ["22 22:00", "nightlight_late", "motion", "motion"],
            ["22 22:30", "nightlight_late", "quiet", "quiet"],
            ["23 00:00", "nightlight_early", "quiet", "quiet"],
        ],
        "sent": 18,
        "said": 49,
        "digest": "d58c9b0bd5fbe20052e5ce60979a43117eab03c5fc693730235d46e157644ee7",
        "calendar_calls": 78,
        "reads": {"away": 312, "by_hand": 1, "lamp_group": 54, "lamp_scene": 18, "plan": 7607, "scene": 192, "settings": 738, "template": 6804},
    },
}


@pytest.mark.parametrize("case", ["no_named", "rule"])
async def test_a_site_whose_looks_use_no_named_condition_chooses_as_before(eng, fake_ha, store, monkeypatch, case):
    trace = await _promise_trace(eng, fake_ha, store, monkeypatch, case)
    assert trace == AS_BEFORE[case]
