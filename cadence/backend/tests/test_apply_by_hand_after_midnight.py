"""A look applied by hand ("Re-apply current chapter", a look picked in the app or on a card) goes to the chapter that is
running: also yesterday's, running on after midnight. It is applied with its own row and dated by its own day, so the tick
finds it on and does not enter it again. Any other chapter named is one of today's. What runs is judged at the press, by the
tick's own judgement (`Timetable.what_runs`), so a press between two ticks gets the answer a tick at that moment would."""

from __future__ import annotations

import copy
from datetime import datetime, timedelta

import pytest

from cadence.models import ChapterMusic, ChapterStart, MusicAction, Variant, VariantCondition
from cadence.services import commands

from .conftest import make_engine, quick_lamp_checks
from .test_after_midnight import LATE, _entering, _held_past_midnight, _night, _scene, _sent
from .test_chapter_ends import CLOUDY, EVENING, SUNNY, D, _ch, _chapter, _fresh, _journal, _logged, _template, _tick, at, clock
from .test_default_chapter import TOMORROW, _def, _grounds, _lamps, _plan, _tmpl
from .test_engine import _configure, _freeze
from .test_publish import _settle
from .test_quiet_end import _pressed, _quiet_since
from .test_quiet_end import _site as _quiet_site

HALL_MUSIC = ChapterMusic(plays=[MusicAction(kind="play", entity_id="media_player.hall")])


def _evening_day(engine, fake_ha, **evening) -> None:
    """Every day: Morning 07:00 (scene.day_sunny) and Evening 18:30, which has no end and keeps the look it was given: On
    (scene.evening), or Low (scene.day_cloudy), which is picked by hand only here (the building is not asleep)."""
    _configure(engine, fake_ha)
    looks = [
        Variant(key="low", label="Low", when=VariantCondition(asleep=True), scene_ids=["day_cloudy"]),
        Variant(key="on", label="On", scene_ids=["evening_dark"]),
    ]
    _template(engine, _ch("morning", clock("07:00")), _ch("evening", clock("18:30"), variants=looks, reevaluate=False, **evening))


async def _past_midnight(engine):
    """The 22nd's Evening comes on, and still runs at 00:30 on the 23rd; the clock is then at 00:31, between two ticks."""
    await _tick(engine, at(19))
    await _settle()
    await _tick(engine, at(0, 30, day=23))
    assert _chapter(engine) == "evening" and engine.look_on.record["date"] == D
    engine.ha.calls.clear()
    _freeze(engine, at(0, 31, day=23))
    return engine


@pytest.fixture
async def site(engine, fake_ha):
    _evening_day(engine, fake_ha)
    return await _past_midnight(engine)


@pytest.fixture
async def site_with_evening_music(engine, fake_ha):
    _evening_day(engine, fake_ha, music=HALL_MUSIC)
    return await _past_midnight(engine)


@pytest.fixture
async def site_night(engine, fake_ha):
    """The night of `test_after_midnight`: Late is marked after midnight, at 01:00, and is running at 01:31."""
    _night(engine, fake_ha)
    for when in (at(23, 35), at(1, 0, day=23), at(1, 30, day=23)):
        await _tick(engine, when)
    assert _chapter(engine) == "late"
    fake_ha.calls.clear()
    _freeze(engine, at(1, 31, day=23))
    return engine


async def _ten_ticks(engine, hour: int, minute: int) -> list:
    """What the ten ticks after a press send, one a minute from the given time on the 23rd."""
    sent = []
    for m in range(minute, minute + 10):
        sent += await _tick(engine, at(hour, m, day=23))
        await _settle()
    return sent


def _of(engine) -> tuple:
    return engine.look_on.record["date"], engine.look_on.record["chapter_id"], engine.look_on.record["variant_key"]


def _music(calls: list) -> list:
    return [c for c in calls if c[0] == "media_player"]


async def test_apply_again_under_yesterdays_evening_sends_its_look(site):
    assert await site.by_request.look(None, None) is True
    assert _sent(site.ha.calls) == [EVENING] and _of(site) == (D, "evening", "on")
    assert await _ten_ticks(site, 0, 32) == []
    await commands.handle(site, {"command": "apply"})  # (the same from a card)
    assert site.last_command["message"] == "Applied" and _of(site) == (D, "evening", "on")


async def test_a_look_picked_for_it_is_dated_by_its_own_day_and_entered_once(site):
    """Both days have an Evening, and the app and the cards send only its id: it is the one running, not the one at 18:30."""
    assert await site.by_request.look("evening", "low")
    assert _sent(site.ha.calls) == [CLOUDY] and _of(site) == (D, "evening", "low")
    assert await _ten_ticks(site, 0, 32) == [] and _of(site) == (D, "evening", "low")
    assert len(_entering(site, "Evening")) == 1  # (at 19:00)
    assert _sent(await _tick(site, at(7, 0, day=23))) == [SUNNY]
    assert _sent(await _tick(site, at(18, 30, day=23))) == [EVENING] and _of(site) == (TOMORROW, "evening", "on")


async def test_its_music_is_not_started_again(site_with_evening_music):
    """A look picked changes the lights only. With no look picked the chapter's music starts again, once, as by day."""
    site = site_with_evening_music
    assert await site.by_request.look("evening", "low")
    await _settle()
    assert _sent(site.ha.calls) == [CLOUDY] and _music(site.ha.calls) == []
    assert await _ten_ticks(site, 0, 32) == []
    site.ha.calls.clear()
    assert await site.by_request.look(None, None)
    await _settle()
    assert len(_music(site.ha.calls)) == 1 and site.look_on.record["music"]["key"] == f"{D}|evening"
    assert await _ten_ticks(site, 0, 43) == []


async def test_another_chapter_named_is_found_among_todays_as_before(site):
    assert await site.by_request.look("morning", None)
    assert _sent(site.ha.calls) == [SUNNY] and _of(site) == (TOMORROW, "morning", "on")
    assert _sent(await _tick(site, at(0, 32, day=23))) == [EVENING] and _of(site) == (D, "evening", "on")  # the schedule's again
    applied = copy.deepcopy(site.look_on.record)
    site.ha.calls.clear()
    assert await site.by_request.look("none_such", None) is False
    assert site.ha.calls == [] and site.look_on.record == applied


@pytest.mark.parametrize("named", [None, "late"])
async def test_under_a_night_with_a_row_after_midnight_the_running_row_is_applied(site_night, named):
    """Last night's Late runs, and tonight's is still to come: the one running is applied, and the night goes on."""
    night = site_night.lamps.night
    assert await site_night.by_request.look(named, None)
    assert _sent(site_night.ha.calls) == [LATE] and _of(site_night) == (D, "late", "on")
    assert await _ten_ticks(site_night, 1, 32) == [] and _of(site_night) == (D, "late", "on")
    assert site_night.lamps.night == night == D and len(_entering(site_night, "Late")) == 1


async def test_a_row_its_nights_hold_kept_waiting_is_applied_as_last_nights(engine, fake_ha):
    """Overnight (23:30, not marked) was kept waiting by last night's hold and started at 05:30: a row of last night that
    starts today. Applied by hand it is still last night's, and is not entered again."""
    await _held_past_midnight(engine, fake_ha)
    await _tick(engine, at(5, 30, day=23))
    fake_ha.calls.clear()
    _freeze(engine, at(5, 31, day=23))
    assert await engine.by_request.look(None, None)
    assert _sent(fake_ha.calls) == [CLOUDY] and _of(engine) == (D, "overnight", "on")
    assert await _ten_ticks(engine, 5, 32) == [] and len(_entering(engine, "Overnight")) == 1


async def test_its_look_is_laid_over_the_default_of_its_own_day(engine, fake_ha, monkeypatch):
    """The lamps a look does not name get the default of the chapter's own day: yesterday's (Night, light.c at 30%), not that of
    the template today runs (Glow, 70%)."""
    quick_lamp_checks(monkeypatch)
    _grounds(engine, fake_ha)
    _scene(engine, fake_ha, "glow", "glow")
    for lsid, scene, levels in (
        ("evening", "evening_dark", {"light.b": 40}),
        ("night", "day_cloudy", {"light.c": 30}),
        ("glowing", "glow", {"light.c": 70}),
    ):
        _lamps(engine, lsid, scene, levels)
    _def(engine)
    _def(engine, "glow", "Glow", "glow")
    _tmpl(engine, _ch("evening", clock("18:30"), "evening_dark", end=clock("02:00")), unnamed_lamps="default")
    _tmpl(engine, _ch("evening", clock("18:30"), "evening_dark"), tid="other", name="Other", default="glow", unnamed_lamps="default")
    _plan(engine, TOMORROW, template_id="other")
    await _past_midnight(engine)
    await engine.lamps.settle()
    assert await engine.by_request.look(None, None)
    await engine.lamps.settle()
    assert (fake_ha.attr("light.b", "brightness"), fake_ha.attr("light.c", "brightness")) == (102, 76)


async def test_before_any_tick_a_press_finds_what_runs(store, engine, fake_ha, tmp_path):
    """After a restart, before the first tick has run: yesterday's Evening at 00:31, today's Morning at noon."""
    _evening_day(engine, fake_ha)
    for when, look, on in (
        (at(0, 31, day=23), EVENING, (D, "evening", "on")),
        (at(12, 0, day=23), SUNNY, (TOMORROW, "morning", "on")),
    ):
        again = make_engine(store, fake_ha, tmp_path)
        fake_ha.calls.clear()
        _freeze(again, when)
        assert await again.by_request.look(None, None)
        assert _sent(fake_ha.calls) == [look] and _of(again) == on
        assert await _tick(again, when + timedelta(seconds=10)) == []
        await again.stop()


# ----------------------------------------------------------------------------------------------- between two ticks


async def _press_just_after(engine, moment) -> bool:
    """A tick ten seconds before `moment`, and "Re-apply current chapter" five seconds after it: whether there was one to apply.
    `ha.calls` then holds what the press sent."""
    await _tick(engine, moment - timedelta(seconds=10))
    await _settle()
    engine.ha.calls.clear()
    _freeze(engine, moment + timedelta(seconds=5))
    ok = await engine.by_request.look(None, None)
    await _settle()
    return ok


DOOR = ChapterStart(kind="sensor", entity_id="binary_sensor.door", to_state="off", latest="12:00")


@pytest.mark.parametrize("end", [clock("12:00"), DOOR], ids=["at a set time", "at the latest time of one that waits"])
async def test_just_after_an_end_there_is_nothing_to_apply(engine, fake_ha, end):
    """Day has ended and no default is beneath: its look and its music are not sent again, which nothing would undo until
    Evening, at 18:00. The end is said once."""
    _configure(engine, fake_ha)
    fake_ha.set("binary_sensor.door", "on")
    _template(engine, _ch("day", clock("08:00"), end=end, music=HALL_MUSIC), _ch("evening", clock("18:00"), "evening_dark"))
    assert await _press_just_after(engine, at(12)) is False
    assert await _tick(engine, at(12, 1)) == [] and _chapter(engine) is None
    assert fake_ha.calls == [] and len(_logged(engine, "'Day' ended")) == 1


async def test_just_after_the_end_of_a_chapter_of_last_night_there_is_nothing_to_apply(engine, fake_ha):
    """Yesterday's Evening, which ends at 02:00; and, two nights on, Late, marked after midnight at 01:00, which ends at 03:00."""
    _evening_day(engine, fake_ha, end=clock("02:00"), music=HALL_MUSIC)
    await _tick(engine, at(19))
    assert await _press_just_after(engine, at(2, day=23)) is False and fake_ha.calls == []
    _night(engine, fake_ha, late_end=clock("03:00"))
    await _tick(engine, at(23, 35, day=24))
    assert await _press_just_after(engine, at(3, day=25)) is False and fake_ha.calls == []


async def test_just_after_midnight_an_evening_is_not_carried_into_a_day_with_no_chapters(engine, fake_ha):
    _evening_day(engine, fake_ha, music=HALL_MUSIC)
    _plan(engine, TOMORROW, chapters=[])
    assert await _press_just_after(engine, at(0, day=23)) is False and fake_ha.calls == []


async def test_just_after_an_end_the_default_that_follows_is_applied(engine, fake_ha):
    _configure(engine, fake_ha)
    _def(engine)
    _tmpl(engine, _ch("day", clock("08:00"), end=clock("12:00"), music=HALL_MUSIC), _ch("evening", clock("18:00"), "evening_dark"))
    assert await _press_just_after(engine, at(12)) is True
    assert fake_ha.calls == [CLOUDY] and _of(engine) == (D, "default:night", "on")
    assert await _tick(engine, at(12, 1)) == [] and _chapter(engine) == "default:night"


async def test_just_after_a_start_the_chapter_that_started_is_applied(engine, fake_ha):
    """Its music starts with the press, once: the tick finds the chapter on."""
    _evening_day(engine, fake_ha, music=HALL_MUSIC)
    assert await _press_just_after(engine, at(18, 30)) is True
    assert _sent(fake_ha.calls) == [EVENING] and len(_music(fake_ha.calls)) == 1 and _of(engine) == (D, "evening", "on")
    assert await _tick(engine, at(18, 31)) == [] and _chapter(engine) == "evening"
    assert [e["id"] for e in _journal(engine, "chapter")][-1] == "evening"  # (the tick writes the journal, as ever)


@pytest.mark.parametrize(
    ("quiet", "press", "look", "chapter"),
    [
        (None, at(23, 30), "scene.night_quiet", "default:nightlight"),  # somebody is there: it ends at its latest time
        ("21:40", at(22, 5), "scene.night_quiet", "default:nightlight"),  # its fade-out, from 21:55, is over
        ("21:40", at(22, 0), "scene.evening", "evening"),  # half-way through that fade-out it still runs
        ("23:10", at(23, 30), "scene.evening", "evening"),  # and so past its latest time, until the fade-out from 23:25 is over
    ],
)
async def test_a_quiet_end_is_judged_as_the_tick_judges_it(store, fake_ha, tmp_path, quiet, press, look, chapter):
    """Evening ends when the building has been quiet for 15 minutes, at 23:30 at the latest; Nightlight fades over 10."""
    engine, ha = await _quiet_site(store, fake_ha, tmp_path)
    if quiet:
        _quiet_since(ha, quiet)
        await _tick(engine, datetime.fromisoformat(f"{D}T{quiet}:00-07:00") + timedelta(minutes=15))
        assert engine.last_status.closing is not None
    assert await _press_just_after(engine, press) is True
    assert _pressed(ha.calls) == [look] and engine.look_on.record["chapter_id"] == chapter


@pytest.mark.parametrize(
    "moment",
    [at(7), at(18, 30), at(23, 30), at(0, day=23), at(1, day=23), at(3, day=23), at(7, day=23)],
    ids=lambda m: f"{m:%d %H:%M}",
)
async def test_a_press_and_a_tick_at_one_moment_give_one_answer(tmp_path, moment):
    """Two buildings alike, just after each start and end of a night with a chapter marked after midnight and a default beneath:
    at one somebody presses, at the other Cadence ticks. What runs, its start and its day are the same, and so is all that is
    remembered of it."""
    answers = []
    for name in ("press", "tick"):
        engine, ha, store = _fresh(tmp_path, name)
        _night(engine, ha, default="night", late_end=clock("03:00"))
        _def(engine)
        for when in (moment - timedelta(hours=2), moment - timedelta(seconds=10)):
            await _tick(engine, when)
        _freeze(engine, moment + timedelta(seconds=5))
        if name == "press":
            assert await engine.by_request.look(None, None)
        else:
            await engine.tick()
        run = engine.timetable.running
        answers.append(
            (
                run.chapter.id,
                run.row.start,
                run.day,
                run.of_the_night,
                engine.hold.chapter_end,
                engine.remembered.ended,
                engine.remembered.triggered,
                _of(engine),
            )
        )
        await engine.stop()
        store.close()
    assert answers[0] == answers[1]
