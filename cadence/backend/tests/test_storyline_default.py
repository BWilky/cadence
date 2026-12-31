"""A storyline can have a default beneath every day (`Settings.default_chapter`, one of its shared chapters): it is the default
of a template, or of a day with chapters of its own, that picks none, and it runs all day on a day with no chapters. Which
default a day has is still said in one place (`DayDefaults.picked`), so whatever reads a default follows it. A storyline that has
none runs as before."""

from __future__ import annotations

from datetime import date, datetime

import pytest

from cadence.engine.day.defaults import DayDefaults
from cadence.engine.engine import KIND_SETTINGS, Engine
from cadence.models import ChapterDef, ChapterOverride, Settings, Template
from cadence.seed import load_seed
from cadence.services import day_views

from .conftest import make_engine, quick_lamp_checks
from .test_after_midnight import marked
from .test_carried_day import AT_ONE, DAY, DAY2, ENDS, _evening, _next_day, at
from .test_chapter_ends import CLOUDY, EVENING, SUNNY, _ch, _chapter, _logged, _tick, clock
from .test_default_chapter import OFF, _at, _def, _grounds, _lamps, _plan, _tmpl
from .test_engine import _configure, _freeze
from .test_lamps_engine import CT
from .test_quiet_end import _faded, _pressed, _quiet_since
from .test_quiet_end import _site as _quiet_site
from .test_rejudge import BOOKED, WEEKDAYS, _booking, _cancel, _said, _site, _stale
from .test_rejudge import DAY as TODAY
from .test_rejudge import _tick as _rules_tick
from .test_storylines import _storyline
from .test_storylines_api import _site_client

DAY3 = "2026-09-24"
NIGHT = {"id": "night", "name": "Night", "color": "#223344"}
GLOW = {**NIGHT, "id": "glow", "name": "Glow"}
GONE = "The storyline's default chapter cannot be read: running without one"


def _beneath_every_day(e: Engine, chapter_id: str | None) -> None:
    s = e.settings()
    s.default_chapter = chapter_id
    e.save_settings(s)


@pytest.fixture
def site(store, fake_ha, tmp_path) -> Engine:
    """A site in a fixed zone whose storyline's default is Night (scene.day_cloudy). It has another shared chapter, Glow
    (scene.day_sunny), and no template for a day that is given none."""
    load_seed(store, "starter")
    fake_ha.config["time_zone"] = "Etc/GMT+7"
    e = make_engine(store, fake_ha, tmp_path)
    _configure(e, fake_ha)
    _def(e)
    _def(e, "glow", "Glow", "day_sunny")
    s = e.settings()
    s.default_template_id = None
    e.save_settings(s)
    _beneath_every_day(e, "night")
    return e


@pytest.fixture
def eng(store, fake_ha, tmp_path) -> Engine:
    """A site in a fixed zone whose rules a test sets (`_site`)."""
    load_seed(store, "starter")
    fake_ha.config["time_zone"] = "Etc/GMT+7"
    return make_engine(store, fake_ha, tmp_path)


# --------------------------------------------------------------------------------------------------------- when it runs


async def test_a_template_that_picks_none_runs_the_storylines_default_after_an_end(site):
    _evening(site, clock("23:00"))  # (it picks no default, and nor does the next day's template)
    _next_day(site, _ch("coffee", clock("06:45")))
    assert EVENING in await _tick(site, at("18:00"))
    assert site.last_status.beneath == NIGHT and site.last_status.next_chapter["id"] == "default:night"
    assert await _tick(site, at("23:00")) == [CLOUDY] and _chapter(site) == "default:night"
    assert site.last_status.chapter["start"] == at("23:00").isoformat()
    for when in ("00:00", "06:44"):  # one run across midnight, as with one default on both templates
        assert await _tick(site, at(when, 23)) == [] and _chapter(site) == "default:night" and site.look_on.record["date"] == DAY, when
    assert await _tick(site, at("06:45", 23)) == [SUNNY] and _chapter(site) == "coffee"


async def test_a_template_that_picks_its_own_keeps_its_own(site):
    """Also when its own cannot be read: it has picked one, and runs without."""
    _tmpl(site, _ch("evening", clock("18:00"), "evening_dark", end=clock("23:00")), default="glow", tid="occupied", name="Occupied")
    _plan(site, DAY, template_id="occupied")
    _next_day(site, _ch("coffee", clock("06:45"), end=clock("09:00")), default="gone")
    await _tick(site, at("18:00"))
    assert site.last_status.beneath == GLOW
    assert await _tick(site, at("23:00")) == [SUNNY] and _chapter(site) == "default:glow"
    await _tick(site, at("06:45", 23))
    assert await _tick(site, at("09:00", 23)) == [] and _chapter(site) is None and site.last_status.beneath is None
    assert _logged(site, "cannot be read") == ["The default chapter of 'Vacant' cannot be read: running without one"]


async def test_the_storylines_default_takes_over_at_midnight_from_a_templates_own(site):
    _tmpl(site, _ch("evening", clock("18:00"), "evening_dark", end=clock("23:00")), default="glow", tid="occupied", name="Occupied")
    _plan(site, DAY, template_id="occupied")
    _next_day(site, _ch("coffee", clock("06:45")))
    await _tick(site, at("18:00"))
    await _tick(site, at("23:00"))
    assert site.last_status.next_chapter == {**site.last_status.next_chapter, "id": "default:night", "at": at("00:00", 23).isoformat()}
    assert await _tick(site, at("00:00", 23)) == [CLOUDY] and _chapter(site) == "default:night" and site.look_on.record["date"] == DAY2


@pytest.mark.parametrize("own, beneath, sent", [(None, "default:night", CLOUDY), ("glow", "default:glow", SUNNY)])
async def test_a_day_with_chapters_of_its_own_takes_it_when_it_picks_none(site, own, beneath, sent):
    _plan(site, DAY, chapters=[_ch("evening", clock("18:00"), "evening_dark", end=clock("23:00"))], default_chapter=own)
    await _tick(site, at("18:00"))
    assert await _tick(site, at("23:00")) == [sent] and _chapter(site) == beneath


NO_CHAPTERS = pytest.mark.parametrize(
    "day", ["no template", "a template with nothing in it", "a template with its one chapter off", "a day of its own with nothing in it"]
)


def _with_no_chapters(e: Engine, day: str) -> None:
    """The 23rd has no chapters, in each of the ways a day can have none."""
    if day.startswith("a day of its own"):
        _plan(e, DAY2, chapters=[])
    elif day != "no template":
        _next_day(e, *([_ch("morning", clock("07:00"), enabled=False)] if "off" in day else []))


@NO_CHAPTERS
async def test_a_day_with_no_template_runs_the_storylines_default_all_day(site, day):
    _evening(site, None)  # (with no end: it is not carried into a day with no chapters)
    _with_no_chapters(site, day)
    await _tick(site, at("18:00"))
    assert await _tick(site, at("23:59")) == [] and _chapter(site) == "evening"
    assert await _tick(site, at("00:00", 23)) == [CLOUDY] and _chapter(site) == "default:night"
    status = site.last_status
    assert status.beneath == NIGHT and status.chapter["beneath"] is True and status.chapter["start"] == at("00:00", 23).isoformat()
    assert site.look_on.record["date"] == DAY2 and status.carry_over is None and site.lamps.running
    for when in (at("07:00", 23), at("23:59", 23), at("00:00", 24), at("12:00", 24)):  # (the 24th has no template: the same run)
        assert await _tick(site, when) == [] and _chapter(site) == "default:night" and site.look_on.record["date"] == DAY2, when


@ENDS
@NO_CHAPTERS
async def test_an_evening_with_an_end_carries_into_such_a_day_and_the_default_follows_it(site, end, day):
    site.ha.set("binary_sensor.door", "on")
    _evening(site, end)
    _with_no_chapters(site, day)
    assert EVENING in await _tick(site, at("18:00"))
    for when in (at("23:59"), at("00:00", 23), at("00:59", 23)):
        assert await _tick(site, when) == [] and _chapter(site) == "evening", when
    assert site.last_status.carry_over.until == at("01:00", 23).isoformat() and site.last_status.beneath == NIGHT
    assert await _tick(site, at("01:00", 23)) == [CLOUDY] and _chapter(site) == "default:night"
    assert site.look_on.record["date"] == DAY2 and site.last_status.chapter["start"] == at("01:00", 23).isoformat()
    assert await _tick(site, at("23:59", 23)) == [] and _chapter(site) == "default:night"


async def test_a_quiet_evening_fades_out_to_the_storylines_default(store, fake_ha, tmp_path):
    e, ha = await _quiet_site(store, fake_ha, tmp_path, default=None)  # (Nightlight, scene.night_quiet, fades over 10 minutes)
    _beneath_every_day(e, "nightlight")
    _quiet_since(ha, "21:40")
    assert _faded(await _tick(e, at("21:55"))) == [("scene.night_quiet", 600)] and _chapter(e) == "evening"
    await _tick(e, at("22:05"))
    assert _chapter(e) == "default:nightlight"


async def test_it_fills_a_gap_of_the_night_as_a_templates_own_does(site):
    """Before a chapter after midnight the gap is the night's own day's: its template picks none, so the storyline's."""
    _evening(site, clock("23:00"), _ch("late", marked(kind="clock", time="01:00"), end=clock("03:00")))
    await _tick(site, at("18:00"))
    found = []
    for when in (at("23:00"), at("00:30", 23), at("01:00", 23), at("03:00", 23)):
        sent = await _tick(site, when)
        found.append((when.strftime("%H:%M"), _chapter(site), site.look_on.record["date"], sent))
    assert found == [
        ("23:00", "default:night", DAY, [CLOUDY]),
        ("00:30", "default:night", DAY, []),
        ("01:00", "late", DAY, [SUNNY]),
        ("03:00", "default:night", DAY2, [CLOUDY]),
    ]


# (a chapter after midnight that waits for the door to go off, which it does not)
LATE_WAITS = marked(kind="sensor", entity_id="binary_sensor.door", to_state="off", earliest="00:30")


async def test_a_night_whose_last_chapter_never_comes_runs_on_until_the_mornings_first(site):
    site.ha.set("binary_sensor.door", "on")
    _evening(site, clock("23:00"), _ch("late", LATE_WAITS, end=clock("03:00")))
    _next_day(site, _ch("coffee", clock("06:45")))
    await _tick(site, at("18:00"))
    assert await _tick(site, at("23:00")) == [CLOUDY]
    for when in (at("00:10", 23), at("00:30", 23), at("03:00", 23), at("06:44", 23)):
        assert await _tick(site, when) == [] and (_chapter(site), site.look_on.record["date"]) == ("default:night", DAY), when
    assert await _tick(site, at("06:45", 23)) == [SUNNY] and _chapter(site) == "coffee"


async def test_a_night_with_nothing_more_to_come_hands_over_to_the_new_day_though_the_default_is_the_same(site, monkeypatch):
    """At 00:20 the chapter after midnight is skipped, and no end says when the night is over: the tick that finds it so does.
    That is a change of chapter as after the night's last chapter, also from the storyline's default to itself: its look is
    sent again, a manual hold is released and the lights left alone for the night are taken back. Once."""
    quick_lamp_checks(monkeypatch)
    ha = site.ha
    _grounds(site, ha)
    _lamps(site, "glow", "day_cloudy", {"light.a": 40})
    ha.set("binary_sensor.door", "on")
    _evening(site, clock("23:00"), _ch("late", LATE_WAITS, end=clock("03:00")))
    _next_day(site, _ch("coffee", clock("06:45")))
    await _tick(site, at("18:00"))
    await _tick(site, at("23:00"))
    await site.lamps.settle()
    await ha.fire("light.a", "on", **ha.lamps["light.a"], brightness=200, **CT)  # a guest, at the door
    _freeze(site, at("00:10", 23))
    site.hold.begin("The lights were changed by hand")
    assert await _tick(site, at("00:15", 23)) == [] and site.hold.active and set(site.lamps.left) == {"light.a"}
    _plan(site, DAY, template_id="occupied", chapter_overrides=[ChapterOverride(chapter_id="late", enabled=False)])
    assert _pressed(await _tick(site, at("00:30", 23))) == ["scene.day_cloudy"]
    status = site.last_status
    assert (status.chapter["id"], status.chapter["start"]) == ("default:night", at("00:30", 23).isoformat()) and site.look_on.record["date"] == DAY2
    assert not site.hold.active and site.lamps.left == {}
    await site.lamps.settle()
    for when in (at("00:31", 23), at("06:44", 23)):
        assert await _tick(site, when) == [] and _chapter(site) == "default:night" and site.look_on.record["date"] == DAY2, when


# ------------------------------------------------------------------------------------------- the lamps a look does not name


@pytest.mark.parametrize(
    "unnamed, targets",
    [("default", {"light.a": _at(40), "light.b": _at(20), "light.c": OFF, "switch.d": OFF}), ("leave", {"light.a": _at(40)})],
)
async def test_the_lamps_a_look_does_not_name_go_by_the_storylines_default(site, monkeypatch, unnamed, targets):
    """A template that picks no default and gives such lamps the default lays its looks over the storyline's: every lamp off, then
    the default's look, then the chapter's. One that leaves them sends the look's own alone."""
    quick_lamp_checks(monkeypatch)
    _grounds(site, site.ha)
    _lamps(site, "evening", "evening_dark", {"light.a": 40})
    _lamps(site, "glow", "day_cloudy", {"light.a": 10, "light.b": 20})
    _evening(site, None, unnamed_lamps=unnamed)
    assert _pressed(await _tick(site, at("18:00"))) == ["scene.evening"]  # (the default's keypad scene is not pressed)
    assert _chapter(site) == "evening" and site.lamps.targets == targets
    await site.lamps.settle()


# ------------------------------------------------------------------------------------------------- one that cannot be read


async def test_a_storyline_default_that_is_gone_is_no_default_and_is_said_once(site, store, fake_ha, tmp_path):
    _beneath_every_day(site, "gone")
    _evening(site, clock("23:00"))
    _next_day(site, _ch("coffee", clock("06:45")))
    await _tick(site, at("18:00"))
    for when in (at("23:00"), at("00:00", 23), at("06:44", 23)):
        assert await _tick(site, when) == [] and _chapter(site) is None and site.last_status.beneath is None, when
    for when in (at("06:45", 23), at("00:00", 24), at("12:00", 24)):  # (the 24th has no template)
        await _tick(site, when)
    assert _chapter(site) is None and _logged(site, "cannot be read") == [GONE]
    again = make_engine(store, fake_ha, tmp_path)
    await _tick(again, at("12:01", 24))
    await _tick(again, at("12:02", 24))
    assert _logged(again, "cannot be read") == [GONE]  # once per start


# --------------------------------------------------------------------------------------- what a day with no template is called

# (what the storyline has: its default's chapter, how a line that quotes a template's name then writes a day with none, and how
# one that does not. Night can be read; the other two run nothing, and every line is word for word as it was.)
NO_TEMPLATE = "no template, with Night beneath"
NAMED = pytest.mark.parametrize(
    "chapter, quoted, bare", [("night", NO_TEMPLATE, NO_TEMPLATE), (None, "'nothing'", "nothing"), ("gone", "'nothing'", "nothing")]
)


@NAMED
async def test_a_change_to_no_template_says_that_the_storylines_default_runs(site, chapter, quoted, bare):
    """The answer and Activity name it. A storyline with none, or with one that is gone, runs nothing and says so as before."""
    _beneath_every_day(site, chapter)
    _evening(site, None)
    _, tomorrow = await site.template_change.ask({"template_id": "default", "date": DAY2}, source="the app")
    assert _logged(site, "cannot be read") == []  # (naming it says nothing of one that is gone: that is the tick's to say)
    await _tick(site, at("18:00"))
    _, today = await site.template_change.ask({"template_id": "default"}, source="the app")
    runs, comma = chapter == "night", "," if chapter == "night" else ""
    assert _chapter(site) == ("default:night" if runs else None)
    assert today == f"Today switched to {bare}" + ("" if runs else "; nothing runs right now")
    assert tomorrow == f"{DAY2} set to {bare}"
    assert _logged(site, "from the app") == [f"{DAY2} set to {quoted}{comma} from the app", f"{DAY} switched to {quoted}{comma} from the app"]


@NAMED
async def test_a_rule_that_gives_a_day_no_template_says_that_the_storylines_default_runs(eng, fake_ha, chapter, quoted, bare):
    """When it takes the day, when its decision is replaced, and when a fixed day says what the calendar would now give it."""
    closed = BOOKED.model_copy(update={"id": "closed", "name": "Closed", "template_id": None})
    _site(eng, closed, WEEKDAYS)
    _def(eng)
    _beneath_every_day(eng, chapter)
    _booking(fake_ha, TODAY, "Closed for the day")
    await _rules_tick(eng, TODAY, 0, 5)
    _cancel(fake_ha, "Closed for the day")
    _stale(eng)
    await _rules_tick(eng, TODAY, 9)
    assert _said(eng) == [
        f"'Closed' takes 2026-09-22: {bare} (calendar: Closed for the day)",
        f"2026-09-22: now 'Vacant' (Weekdays), was {quoted} (Closed): Tuesday, at once",
    ]
    _booking(fake_ha, TODAY, "Closed after all")
    _stale(eng)
    await _rules_tick(eng, TODAY, 13)
    text = f"the calendar and the rules now give {quoted} (Closed); today stays as decided"
    assert (await day_views.day_views(eng, TODAY, TODAY))[0].calendar_says == text and _logged(eng, "stays as decided") == [f"2026-09-22: {text}"]


async def test_a_fixed_day_names_another_default_once_it_is_chosen(eng, fake_ha):
    """What it says of the calendar names what would run beneath, so it is worked out again when that is another."""
    _site(eng, BOOKED, default=None)
    _def(eng)
    _booking(fake_ha, TODAY, "Group visit")
    await _rules_tick(eng, TODAY, 0, 5)
    _cancel(fake_ha, "Group visit")
    _stale(eng)
    await _rules_tick(eng, TODAY, 13)
    _beneath_every_day(eng, "night")
    for minute in (1, 2):
        await _rules_tick(eng, TODAY, 13, minute)
    text = "2026-09-22: the calendar and the rules now give {} (the default); today stays as decided"
    assert _logged(eng, "stays as decided") == [text.format("'nothing'"), text.format(NO_TEMPLATE)]


# (while Evening, with an end of its own, runs on from yesterday nothing of today's can take over before it is over)
ON_UNTIL_IT_ENDS = "; Evening runs on from yesterday until it ends"
STAYS = "; the lights stay as they are until the next chapter"


@pytest.mark.parametrize("when", ["now", "next_chapter"])
@pytest.mark.parametrize("beneath, bare", [("night", NO_TEMPLATE), (None, "nothing")])
async def test_leaving_today_without_a_template_while_yesterdays_evening_runs_on_says_so(site, beneath, bare, when):
    """At 00:20, with an evening until 01:00. "Its first chapter has not started yet" was said of a day that has none."""
    _beneath_every_day(site, beneath)
    _evening(site, AT_ONE)
    _next_day(site, _ch("coffee", clock("06:45")))
    await _tick(site, at("18:00"))
    await _tick(site, at("00:20", 23))
    ask = {"template_id": "default", "when": when}
    assert await site.template_change.ask(ask) == (True, f"Today switched to {bare}{ON_UNTIL_IT_ENDS}") and _chapter(site) == "evening"
    assert await site.template_change.ask(ask) == (True, f"Today already runs {bare}{ON_UNTIL_IT_ENDS}")
    assert await _tick(site, at("00:59", 23)) == [] and _chapter(site) == "evening"
    assert await _tick(site, at("01:00", 23)) == ([CLOUDY] if beneath else []) and _chapter(site) == ("default:night" if beneath else None)


async def test_the_answer_names_what_runs_on_from_yesterday_only_when_today_has_no_chapter_to_come(site):
    _evening(site, AT_ONE)
    _tmpl(site, _ch("coffee", clock("06:45"), enabled=False), default=None, tid="off", name="Off")
    _tmpl(site, _ch("coffee", clock("06:45")), default=None, tid="open", name="Open")
    await _tick(site, at("18:00"))
    await _tick(site, at("00:20", 23))
    assert (await site.template_change.ask({"template_id": "off"}))[1] == "Today switched to Off" + ON_UNTIL_IT_ENDS
    assert (await site.template_change.ask({"template_id": "open"}))[1] == "Today switched to Open; its first chapter has not started yet"


async def test_leaving_today_without_a_template_in_a_gap_of_last_night_says_what_runs_on(site):
    """At 00:30 the storyline's default fills the gap before last night's Late."""
    _evening(site, clock("23:00"), _ch("late", marked(kind="clock", time="01:00"), end=clock("03:00")))
    _next_day(site, _ch("coffee", clock("06:45")))
    for when in (at("18:00"), at("23:00"), at("00:30", 23)):
        await _tick(site, when)
    _, message = await site.template_change.ask({"template_id": "default"})
    assert message == f"Today switched to {NO_TEMPLATE}; Night runs on from yesterday"
    await _tick(site, at("01:00", 23))
    assert _chapter(site) == "late"


async def test_no_template_from_the_next_chapter_says_that_the_lights_stay_until_then(site):
    """An evening with no end is not carried into a day with no chapters, so the default is what runs at once; but nothing is
    sent, as asked, and today has no next chapter: not even the default's look comes up."""
    _evening(site, None)
    _next_day(site, _ch("coffee", clock("06:45")))
    await _tick(site, at("18:00"))
    await _tick(site, at("00:20", 23))
    _, message = await site.template_change.ask({"template_id": "default", "when": "next_chapter"})
    assert message == f"Today switched to {NO_TEMPLATE}{STAYS}" and _chapter(site) == "default:night"
    for when in ("00:21", "06:45", "23:59"):
        assert await _tick(site, at(when, 23)) == [], when


NOTHING_ON = "; nothing runs right now"


@pytest.mark.parametrize(
    "ends, before, today, at_the_change, tail",
    [
        (None, None, None, ("08:00", "coffee"), NOTHING_ON),  # by day
        (None, None, None, ("00:20", "evening"), NOTHING_ON),  # yesterday's Evening has no end: nothing would stop it on such a day
        (clock("23:00"), "night", "night", ("00:30", "default:night"), NOTHING_ON),  # the templates' own default, since yesterday
        (AT_ONE, None, None, ("00:20", "evening"), ON_UNTIL_IT_ENDS),
    ],
)
async def test_with_no_default_beneath_every_day_nothing_is_on_that_could_stay(site, ends, before, today, at_the_change, tail):
    """Today is left without a template, from the next chapter: then nothing of today's is on, so the answer is never that the
    lights stay as they are until the next chapter."""
    _beneath_every_day(site, None)
    _tmpl(site, _ch("evening", clock("18:00"), "evening_dark", end=ends), default=before, tid="occupied", name="Occupied")
    _plan(site, DAY, template_id="occupied")
    _next_day(site, _ch("coffee", clock("06:45")), default=today)
    await _tick(site, at("18:00"))
    await _tick(site, at("23:00"))
    when, on = at_the_change
    await _tick(site, at(when, 23))
    assert _chapter(site) == on
    n = len(site.ha.calls)
    assert await site.template_change.ask({"template_id": "default", "when": "next_chapter"}) == (True, f"Today switched to nothing{tail}")
    assert site.ha.calls[n:] == [] and _chapter(site) == ("evening" if tail == ON_UNTIL_IT_ENDS else None)


# ------------------------------------------------------------------------------------------------- whose it is, and none


@pytest.fixture
def two_storylines(store, fake_ha, tmp_path) -> tuple[Engine, Engine]:
    """The first storyline and Exterior, each with a template whose one chapter ends at 12:00 and that picks no default, and each
    with a shared chapter of its own: Glow (scene.day_cloudy) and Porch glow (scene.x_late)."""
    load_seed(store, "starter")
    first = make_engine(store, fake_ha, tmp_path)
    _configure(first, fake_ha)
    _def(first, "glow", "Glow", "day_cloudy")
    _tmpl(first, _ch("day", clock("08:00"), end=clock("12:00")), default=None)
    other = _storyline(store, fake_ha, tmp_path)
    _def(other, "x_glow", "Porch glow", "x_late")
    x_day = other.store.get("template", "x_day")
    x_day["chapters"][0]["end"] = {"kind": "clock", "time": "12:00"}
    other.store.put("template", "x_day", x_day)
    return first, other


async def test_each_storyline_has_its_own(two_storylines, fake_ha, store):
    first, other = two_storylines
    noon = datetime(2026, 9, 22, 12, 5, tzinfo=first.place.tz())

    async def runs(e: Engine) -> tuple[str | None, list]:
        fake_ha.calls.clear()
        calls = await _tick(e, noon)
        return _chapter(e), [t["entity_id"] for d, sv, t, _ in calls if (d, sv) == ("scene", "turn_on")]

    _beneath_every_day(first, "glow")
    assert await runs(first) == ("default:glow", ["scene.day_cloudy"])
    assert other.settings().default_chapter is None and await runs(other) == (None, [])
    _beneath_every_day(other, "glow")  # the first storyline's chapter: not one Exterior can read
    assert await runs(other) == (None, []) and _logged(other, "cannot be read") == [GONE]
    _beneath_every_day(other, "x_glow")
    assert await runs(other) == ("default:x_glow", ["scene.x_late"])
    assert await runs(first) == ("default:glow", []) and _logged(first, "cannot be read") == []
    assert store.get("settings", "main")["default_chapter"] == "glow"
    assert store.get("storyline", "exterior")["settings"]["default_chapter"] == "x_glow"


async def test_with_none_set_nothing_is_read_or_sent_that_was_not_before(site, monkeypatch):
    """From settings that 0.29.0 stored, with no such key. A chapter with an end into a day with nothing, whichever way that is
    asked about: no default is read, nothing is current in the gaps, and nothing is sent but the chapters' own looks."""
    stored = {k: v for k, v in site.store.get(KIND_SETTINGS, "main").items() if k != "default_chapter"}
    site.store.put(KIND_SETTINGS, "main", stored)
    assert site.settings().default_chapter is None
    read: list[str] = []
    monkeypatch.setattr(DayDefaults, "read_default", lambda self, ref: read.append(ref))
    _evening(site, clock("23:00"))
    sent = []
    for when in (at("17:00"), at("18:00"), at("23:00"), at("00:00", 23), at("12:00", 23), at("12:00", 24)):
        sent += [(when, c) for c in await _tick(site, when)]
        assert _chapter(site) == ("evening" if when == at("18:00") else None) and site.last_status.beneath is None, when
    assert sent == [(at("18:00"), EVENING)]
    views = await day_views.day_views(site, date(2026, 9, 22), date(2026, 9, 24))
    preview = day_views.preview_template(site, Template(id="new", name="New"), date(2026, 9, 24))
    assert [v.beneath for v in views] == [None, None, None] and preview["beneath"] is None
    assert read == [] and _logged(site, "default") == []


# ------------------------------------------------------------------------------------------------------- what is drawn


async def test_the_planner_and_a_templates_page_draw_it(site):
    _evening(site, AT_ONE)
    _tmpl(site, default="glow", tid="own", name="Own")
    _plan(site, DAY3, template_id="own")
    await _tick(site, at("18:00"))
    views = await day_views.day_views(site, date(2026, 9, 22), date(2026, 9, 24))  # Evening; no template; a template with its own
    assert [v.beneath for v in views] == [NIGHT, NIGHT, GLOW]
    assert (views[1].carry_over.chapter_id, views[1].carry_over.until) == ("evening", at("01:00", 23).isoformat())
    assert day_views.preview_template(site, Template(id="new", name="New"), date(2026, 9, 24))["beneath"] == NIGHT
    assert day_views.preview_template(site, Template(id="new", name="New", default_chapter="glow"), date(2026, 9, 24))["beneath"] == GLOW


# --------------------------------------------------------------------------------------------------------- what is saved


@pytest.fixture
def client(store, fake_ha, tmp_path):
    """The web API of a site with two storylines: Night is a chapter of the first, Porch night one of Exterior."""
    _, c = _site_client(store, fake_ha, tmp_path)
    for params, cid, name in (({}, "night", "Night"), (EXTERIOR, "x_night", "Porch night")):
        assert c.put(f"/api/chapters/{cid}", json=ChapterDef(id=cid, name=name).model_dump(), params=params).status_code == 200
    return c


EXTERIOR = {"storyline": "exterior"}
BOTH = pytest.mark.parametrize("params, chapter", [({}, "night"), (EXTERIOR, "x_night")], ids=["the first", "another"])


def _put(c, params: dict, **changes):
    """Save the settings as they are, with these changes."""
    return c.put("/api/settings", json={**c.get("/api/settings", params=params).json(), **changes}, params=params)


def _stored(c, params: dict) -> str | None:
    return c.get("/api/settings", params=params).json()["default_chapter"]


@BOTH
def test_a_settings_save_without_the_key_keeps_the_stored_default(client, params, chapter):
    other = {} if params else EXTERIOR
    body = client.get("/api/settings", params=params).json()
    assert body["default_chapter"] is None
    r = _put(client, params, default_chapter=chapter)
    assert r.status_code == 200 and r.json()["default_chapter"] == _stored(client, params) == chapter
    assert _stored(client, other) is None
    old = {k: v for k, v in body.items() if k != "default_chapter"}  # a page left open from 0.29.0
    r = client.put("/api/settings", json={**old, "tick_seconds": 20}, params=params)
    assert r.status_code == 200 and r.json()["default_chapter"] == _stored(client, params) == chapter
    assert client.get("/api/settings", params=params).json()["tick_seconds"] == 20
    assert _put(client, params, default_chapter=None).status_code == 200 and _stored(client, params) is None


@BOTH
def test_an_empty_choice_is_stored_as_none(client, store, params, chapter):
    assert _put(client, params, default_chapter=chapter).status_code == 200
    r = _put(client, params, default_chapter="")
    assert r.status_code == 200 and r.json()["default_chapter"] is None
    stored = store.get("storyline", "exterior")["settings"] if params else store.get(KIND_SETTINGS, "main")
    assert stored["default_chapter"] is None


@BOTH
def test_a_default_that_is_no_chapter_of_the_storyline_is_refused(client, store, params, chapter):
    for wrong in ("nope", "x_night" if chapter == "night" else "night"):  # (another storyline's is none of this one's)
        r = _put(client, params, default_chapter=wrong, tick_seconds=20)
        assert (r.status_code, r.json()["detail"]) == (400, f"unknown chapter: {wrong}")
    assert _stored(client, params) is None and client.get("/api/settings").json()["tick_seconds"] == 15
    assert _put(client, params, default_chapter=chapter).status_code == 200
    store.delete("chapter", chapter)  # (as a damaged document would leave it)
    assert _put(client, params, tick_seconds=20).status_code == 200 and _stored(client, params) == chapter  # the stored one is let through


@BOTH
def test_the_storylines_default_cannot_be_deleted(client, params, chapter):
    assert _put(client, params, default_chapter=chapter).status_code == 200
    r = client.delete(f"/api/chapters/{chapter}", params=params)
    assert (r.status_code, r.json()["detail"]) == (409, "chapter is the storyline's default")
    template = {"id": "t1", "name": "Quiet day", "chapters": [], "default_chapter": chapter}
    assert client.put("/api/templates/t1", json=template, params=params).status_code == 200
    r = client.delete(f"/api/chapters/{chapter}", params=params)
    assert r.json()["detail"] == "chapter is the default of template(s): Quiet day; chapter is the storyline's default"
    assert client.put("/api/templates/t1", json={**template, "default_chapter": None}, params=params).status_code == 200
    assert _put(client, params, default_chapter=None).status_code == 200
    assert client.delete(f"/api/chapters/{chapter}", params=params).json() == {"deleted": True}


def test_settings_from_before_have_none():
    assert Settings().default_chapter is None and Settings(**{"rules": []}).model_dump()["default_chapter"] is None
