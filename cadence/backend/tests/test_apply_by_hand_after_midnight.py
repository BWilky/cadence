"""A look applied by hand ("Re-apply current chapter", a look picked in the app or on a card) goes to the chapter that is
running, as the tick last found it: also yesterday's, running on after midnight. It is applied with its own row and dated by
its own day, so the tick finds it on and does not enter it again. Any other chapter named is one of today's."""

from __future__ import annotations

import copy

import pytest

from cadence.models import ChapterMusic, MusicAction, Variant, VariantCondition

from .conftest import make_engine, quick_lamp_checks
from .test_after_midnight import LATE, _entering, _held_past_midnight, _night, _scene, _sent
from .test_chapter_ends import CLOUDY, EVENING, SUNNY, D, _ch, _chapter, _template, _tick, at, clock
from .test_default_chapter import TOMORROW, _def, _grounds, _lamps, _plan, _tmpl
from .test_engine import _configure, _freeze
from .test_publish import _settle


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
    assert _chapter(engine) == "evening" and engine.applied["date"] == D
    engine.ha.calls.clear()
    _freeze(engine, at(0, 31, day=23))
    return engine


@pytest.fixture
async def site(engine, fake_ha):
    _evening_day(engine, fake_ha)
    return await _past_midnight(engine)


@pytest.fixture
async def site_with_evening_music(engine, fake_ha):
    _evening_day(engine, fake_ha, music=ChapterMusic(plays=[MusicAction(kind="play", entity_id="media_player.hall")]))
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
    return engine.applied["date"], engine.applied["chapter_id"], engine.applied["variant_key"]


def _music(calls: list) -> list:
    return [c for c in calls if c[0] == "media_player"]


async def test_apply_again_under_yesterdays_evening_sends_its_look(site):
    assert await site.manual_apply(None, None) is True
    assert _sent(site.ha.calls) == [EVENING] and _of(site) == (D, "evening", "on")
    assert await _ten_ticks(site, 0, 32) == []
    await site.handle_command({"command": "apply"})  # (the same from a card)
    assert site.last_command["message"] == "Applied" and _of(site) == (D, "evening", "on")


async def test_a_look_picked_for_it_is_dated_by_its_own_day_and_entered_once(site):
    """Both days have an Evening, and the app and the cards send only its id: it is the one running, not the one at 18:30."""
    assert await site.manual_apply("evening", "low")
    assert _sent(site.ha.calls) == [CLOUDY] and _of(site) == (D, "evening", "low")
    assert await _ten_ticks(site, 0, 32) == [] and _of(site) == (D, "evening", "low")
    assert len(_entering(site, "Evening")) == 1  # (at 19:00)
    assert _sent(await _tick(site, at(7, 0, day=23))) == [SUNNY]
    assert _sent(await _tick(site, at(18, 30, day=23))) == [EVENING] and _of(site) == (TOMORROW, "evening", "on")


async def test_its_music_is_not_started_again(site_with_evening_music):
    """A look picked changes the lights only. With no look picked the chapter's music starts again, once, as by day."""
    site = site_with_evening_music
    assert await site.manual_apply("evening", "low")
    await _settle()
    assert _sent(site.ha.calls) == [CLOUDY] and _music(site.ha.calls) == []
    assert await _ten_ticks(site, 0, 32) == []
    site.ha.calls.clear()
    assert await site.manual_apply(None, None)
    await _settle()
    assert len(_music(site.ha.calls)) == 1 and site.applied["music"]["key"] == f"{D}|evening"
    assert await _ten_ticks(site, 0, 43) == []


async def test_another_chapter_named_is_found_among_todays_as_before(site):
    assert await site.manual_apply("morning", None)
    assert _sent(site.ha.calls) == [SUNNY] and _of(site) == (TOMORROW, "morning", "on")
    assert _sent(await _tick(site, at(0, 32, day=23))) == [EVENING] and _of(site) == (D, "evening", "on")  # the schedule's again
    applied = copy.deepcopy(site.applied)
    site.ha.calls.clear()
    assert await site.manual_apply("none_such", None) is False
    assert site.ha.calls == [] and site.applied == applied


@pytest.mark.parametrize("named", [None, "late"])
async def test_under_a_night_with_a_row_after_midnight_the_running_row_is_applied(site_night, named):
    """Last night's Late runs, and tonight's is still to come: the one running is applied, and the night goes on."""
    night = site_night.lamps.night
    assert await site_night.manual_apply(named, None)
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
    assert await engine.manual_apply(None, None)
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
    assert await engine.manual_apply(None, None)
    await engine.lamps.settle()
    assert (fake_ha.attr("light.b", "brightness"), fake_ha.attr("light.c", "brightness")) == (102, 76)


async def test_before_any_tick_nothing_runs_and_the_answer_is_as_before(store, engine, fake_ha, tmp_path):
    """After a start, until the first tick has found what runs, a press is answered from today's rows alone."""
    _evening_day(engine, fake_ha)
    again = make_engine(store, fake_ha, tmp_path)
    _freeze(again, at(0, 31, day=23))
    assert await again.manual_apply(None, None) is False and fake_ha.calls == []
    _freeze(again, at(12, 0, day=23))
    assert await again.manual_apply(None, None)
    assert _sent(fake_ha.calls) == [SUNNY] and _of(again) == (TOMORROW, "morning", "on")
    await again.stop()
