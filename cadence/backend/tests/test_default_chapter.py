"""A template's default: one of the storyline's shared chapters, run whenever the day's template runs and no chapter does
(before the first chapter, after a chapter ends, all day when the template has no chapter switched on). It runs as an
ordinary chapter under an id of its own, `default:<chapter id>`, that carries no date, so a default that runs across
midnight is one run. A template with no default runs exactly as before."""

from __future__ import annotations

import asyncio
import copy
import time
from datetime import timedelta

import pytest

from cadence.chapters import KIND_CHAPTER
from cadence.engine.by_hand import hands
from cadence.engine.day.defaults import DayDefaults
from cadence.engine.engine import KIND_PLAN, KIND_SCENE, KIND_TEMPLATE
from cadence.engine.reporting.publish import CHAPTER_ENTITY, STATUS_ENTITY
from cadence.engine.sending.lamp_runner import LampRunner
from cadence.engine.sending.lamps import LampTarget
from cadence.engine.sending.look_lamps import LookLamps
from cadence.engine.timetable.gaps import Gaps
from cadence.models import (
    CadenceScene,
    ChapterDef,
    ChapterHold,
    ChapterOverride,
    ChapterStart,
    DayPlan,
    LampColour,
    LampGroup,
    LampLevel,
    LampScene,
    PresenceConfig,
    Template,
    Variant,
    VariantCondition,
)
from cadence.services import day_views, lamp_editing

from . import test_chapter_ends as ends
from .conftest import make_engine, quick_lamp_checks
from .test_away import AWAY_DAY, AWAY_NIGHT
from .test_away import _setup as _away_setup
from .test_chapter_ends import CLOUDY, EVENING, SUNNY, D, _ch, _chapter, _journal, _logged, _tick, at, clock
from .test_engine import _configure, _freeze
from .test_lamps_engine import CT, _give
from .test_lamps_left import _door, _lamp_calls
from .test_presence import FADE_OFF, SENSOR, _block
from .test_presence import _setup as _presence_setup
from .test_publish import _settle

TOMORROW = "2026-09-23"
DAY3 = "2026-09-24"
YESTERDAY = "2026-09-21"
DOOR = ChapterStart(kind="sensor", entity_id="binary_sensor.door", to_state="off")
CHAPTER_KEYS = {"id", "name", "start", "fade_minutes", "color", "note", "kind"}  # what the status's chapter has


def _def(engine, cid: str = "night", name: str = "Night", scene: str = "day_cloudy", **kw) -> None:
    """A shared chapter in the engine's storyline. Its look is `scene` (Night: scene.day_cloudy)."""
    variants = kw.pop("variants", None) or [Variant(key="on", label="On", scene_ids=[scene])]
    doc = ChapterDef(id=cid, name=name, color="#223344", variants=variants, **kw).model_dump()
    engine.store.put(KIND_CHAPTER, cid, doc)


def _tmpl(engine, *chapters, default: str | None = "night", tid: str = "standard_day", name: str = "Ends", **kw) -> None:
    """A template written out in full (the starter's default template, unless `tid` says otherwise) with a default."""
    doc = Template(id=tid, name=name, chapters=list(chapters), default_chapter=default, **kw).model_dump()
    engine.store.put(KIND_TEMPLATE, tid, doc)


def _plan(engine, day: str, **kw) -> None:
    engine.store.put(KIND_PLAN, day, DayPlan(date=day, **kw).model_dump())


def _scene_calls(calls: list) -> list:
    return [c for c in calls if c[0] in ("scene", "lutron_scene_fade")]


async def _evening_then_night(engine, fake_ha, **night) -> None:
    """Evening (18:00, scene.day_sunny) ends at 23:00; the default, Night (scene.day_cloudy), takes over at 23:05."""
    _configure(engine, fake_ha)
    _def(engine, **night)
    _tmpl(engine, _ch("morning", clock("07:00"), "evening_dark"), _ch("evening", clock("18:00"), "day_sunny", end=clock("23:00")))
    assert SUNNY in await _tick(engine, at(22, 0))
    assert CLOUDY in await _tick(engine, at(23, 5))
    assert _chapter(engine) == "default:night"


# ----------------------------------------------------------------------------------------------- no default: as before


def _ends_day(engine) -> None:
    """The whole-day template of the ends' comparison, with ends: a fixed end, a waiting end that comes at its latest,
    a fixed end on a chapter whose look follows the sky, a chapter hold, and a chapter carried past midnight that ends
    at 02:00. No default."""
    sky = [
        Variant(key="sunny", label="Sunny", when=VariantCondition(sky=["sunny"]), scene_ids=["day_sunny"]),
        Variant(key="cloudy", label="Cloudy", scene_ids=["day_cloudy"]),
    ]
    occ_off = ChapterStart(kind="sensor", entity_id="binary_sensor.occ", to_state="off", earliest="10:00", latest="11:00")
    ends._template(
        engine,
        _ch("morning", clock("07:00"), variants=sky, fade_minutes=20, end=clock("08:00")),
        _ch("coffee", ChapterStart(kind="sensor", entity_id="binary_sensor.occ", earliest="08:00", latest="09:00"), "day_cloudy", end=occ_off),
        _ch("afternoon", clock("13:00"), variants=sky, end=clock("17:00")),
        _ch("evening", clock("18:00"), "evening_dark", hold=ChapterHold(entity_id="binary_sensor.lounge", latest="01:30")),
        _ch("late", ChapterStart(kind="asleep", earliest="21:00", latest="01:00"), "day_cloudy", end=clock("02:00")),
    )


async def test_with_no_default_the_default_takes_over_nowhere_and_ends_no_night(tmp_path, monkeypatch):
    """What this proves: for a template whose chapters have ends and that picks no default, the ends step is entered (it
    has ends), the default's part of it finds nothing on every tick and ends no lamp night, and forcing that part off
    changes nothing the day sends, says, records or saves. It does not compare with 0.22.0 (this template has ends, which
    0.22.0 did not know); `tests/test_as_before.py` compares a template with neither against a day recorded from it."""
    monkeypatch.setattr(ends, "_late_day", _ends_day)
    read = DayDefaults.default_for
    step = Gaps.fill
    found: list = []
    entered: list = []

    def reading(self, *args):
        found.append(read(self, *args))
        return found[-1]

    def stepping(self, *args):
        entered.append(step(self, *args))
        return entered[-1]

    with monkeypatch.context() as off:
        off.setattr(DayDefaults, "default_for", lambda self, pick, s: None)  # the default's part forced off
        off.setattr(DayDefaults, "picks_default", lambda self, day, s: False)
        before = await ends._whole_day(tmp_path, "off", late=True)
    monkeypatch.setattr(DayDefaults, "default_for", reading)
    monkeypatch.setattr(Gaps, "fill", stepping)
    nights: list[int] = []
    end_night = LampRunner.end_night
    monkeypatch.setattr(LampRunner, "end_night", lambda self: (nights.append(1), end_night(self))[1])
    now = await ends._whole_day(tmp_path, "on", late=True)
    assert now == before
    assert nights == []  # the night is never ended for a day with no default
    assert entered and all(b is None for b in entered)  # the step ran (the chapters end), and found no default
    assert found and all(d is None for d in found)
    assert any(t["chapter"] is None for t in now)  # (there were gaps with nothing current)
    assert any("ended" in t["saved"] for t in now)  # (a waiting end came)
    for t in now:
        assert not (t["chapter"] or {}).get("id", "").startswith("default:") and "beneath" not in (t["chapter"] or {})
        assert not (t["next"] or {}).get("beneath")
        assert not str((t["applied"] or {}).get("chapter_id")).startswith("default:")


# ----------------------------------------------------------------------------------------------- when the default runs


async def test_the_default_runs_before_the_first_chapter(engine, fake_ha):
    _configure(engine, fake_ha)
    _def(engine)
    _tmpl(engine, _ch("morning", clock("07:00")))
    _plan(engine, YESTERDAY, chapters=[])  # yesterday ran nothing: nothing is carried
    assert _scene_calls(await _tick(engine, at(5, 0))) == [CLOUDY]
    st = engine.last_status
    assert set(st.chapter) == CHAPTER_KEYS | {"beneath"}
    assert st.chapter["id"] == "default:night" and st.chapter["beneath"] is True
    assert (st.chapter["name"], st.chapter["color"], st.chapter["kind"]) == ("Night", "#223344", "clock")
    assert st.chapter["start"] == at(0, 0).isoformat()  # it took over at midnight
    assert st.beneath == {"id": "night", "name": "Night", "color": "#223344"}
    assert st.next_chapter["id"] == "morning"
    assert all(not r.chapter_id.startswith("default:") for r in st.timeline)  # not a row of the day
    assert (engine.look_on.record["chapter_id"], engine.look_on.record["date"]) == ("default:night", D)
    assert await _tick(engine, at(5, 15)) == []  # applied once
    assert SUNNY in await _tick(engine, at(7, 0))
    assert _chapter(engine) == "morning" and "beneath" not in engine.last_status.chapter


async def test_yesterdays_last_chapter_still_carries_over_a_default(engine, fake_ha):
    _configure(engine, fake_ha)
    _def(engine)
    _tmpl(engine, _ch("morning", clock("07:00")), _ch("evening", clock("18:00"), "evening_dark"))
    assert EVENING in await _tick(engine, at(23, 0))
    assert await _tick(engine, at(1, 0, day=23)) == []
    st = engine.last_status
    assert _chapter(engine) == "evening" and st.carry_over.chapter_id == "evening"  # carried over, as before
    assert st.next_chapter["id"] == "morning"  # it has no end: the next chapter is next
    assert st.beneath == {"id": "night", "name": "Night", "color": "#223344"}
    assert SUNNY in await _tick(engine, at(7, 0, day=23))


async def test_the_default_takes_over_when_a_chapter_ends(engine, fake_ha):
    _configure(engine, fake_ha)
    fake_ha.lutron_scenes = {"scene.day_cloudy": ["light.bar"]}
    _def(engine, fade_minutes=10)
    _tmpl(engine, _ch("day", clock("08:00"), end=clock("12:00")), _ch("evening", clock("18:00"), "evening_dark"))
    assert SUNNY in await _tick(engine, at(9, 0))
    _freeze(engine, at(9, 30))
    engine.hold.begin("The lights were changed by hand")
    calls = await _tick(engine, at(12, 5))
    assert ("lutron_scene_fade", "fade_to_scene", None, {"scene": "scene.day_cloudy", "duration": 600}) in calls  # its own fade
    assert not engine.hold.active and [e["why"] for e in _journal(engine, "hold_released")] == ["chapter"]
    event = _journal(engine, "chapter")[-1]
    assert (event["id"], event["name"], event["color"]) == ("default:night", "Night", "#223344")
    assert _logged(engine, "Entering 'Night'")
    assert engine.last_status.chapter["start"] == at(12, 0).isoformat()
    assert (engine.look_on.record["chapter_id"], engine.look_on.record["date"]) == ("default:night", D)
    assert await _tick(engine, at(12, 20)) == []
    assert EVENING in await _tick(engine, at(18, 0))  # the next chapter starts as a chapter change
    assert _chapter(engine) == "evening" and _journal(engine, "chapter")[-1]["id"] == "evening"


async def test_the_defaults_looks_follow_motion(engine, fake_ha):
    _configure(engine, fake_ha)
    looks = [
        Variant(key="busy", label="Busy", when=VariantCondition(motion=True), scene_ids=["day_sunny"]),
        Variant(key="quiet", label="Quiet", scene_ids=["day_cloudy"]),
    ]
    _def(engine, variants=looks, motion_entity="binary_sensor.hall", motion_hold_minutes=0)
    fake_ha.set("binary_sensor.hall", "off", _age_s=3600)
    _tmpl(engine, _ch("day", clock("08:00"), "evening_dark", end=clock("12:00")), _ch("evening", clock("18:00"), "evening_dark"))
    await _tick(engine, at(9, 0))
    assert CLOUDY in await _tick(engine, at(12, 5))
    _freeze(engine, at(12, 10))
    engine._wake.clear()
    await fake_ha.fire("binary_sensor.hall", "on")
    assert engine._wake.is_set()  # its motion sensor wakes the tick
    assert SUNNY in await _tick(engine, at(12, 10))
    assert engine.last_status.variant["key"] == "busy" and engine.last_status.motion["entity"] == "binary_sensor.hall"
    assert (engine.look_on.record["chapter_id"], engine.look_on.record["variant_key"]) == ("default:night", "busy")


async def test_one_run_across_midnight(engine, fake_ha):
    """The same default on both dates: one run. Nothing at midnight is a chapter change, and the run keeps the date it
    took over on, through a change of its look after midnight too; a lamp left alone in the evening stays so."""
    _door(engine, fake_ha)  # light.a left alone once changed
    looks = [
        Variant(key="busy", label="Busy", when=VariantCondition(motion=True), scene_ids=["day_sunny"]),
        Variant(key="quiet", label="Quiet", scene_ids=["day_cloudy"]),
    ]
    fake_ha.set("binary_sensor.hall", "off", _age_s=3600)
    await _evening_then_night(engine, fake_ha, variants=looks, motion_entity="binary_sensor.hall", motion_hold_minutes=0)
    await engine.lamps.settle()
    _freeze(engine, at(23, 30))
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=200, **CT)
    assert set(engine.lamps.left) == {"light.a"}
    applied = copy.deepcopy(engine.look_on.record)
    assert applied["date"] == D
    said = len(engine.events)
    when = at(23, 50)
    while when <= at(0, 10, day=23):
        if when == at(23, 55):
            _freeze(engine, when)
            engine.hold.begin("The lights were changed by hand")
            engine.put_back.chapter_restores = 2
        assert await _tick(engine, when) == [], when
        assert _chapter(engine) == "default:night" and engine.last_status.chapter["start"] == at(23, 0).isoformat()
        assert engine.hold.active == (when >= at(23, 55)), when
        when += timedelta(minutes=5)
    await engine.lamps.settle()
    assert engine.look_on.record == applied  # its date is still the date it took over on
    assert engine.put_back.chapter_restores == 2  # the same chapter run: the put-back count goes on
    assert set(engine.lamps.left) == {"light.a"}  # still left alone: the night did not end at midnight
    assert not [e for e in engine.day_journal.record.events if e["type"] in ("chapter", "hold_released", "applied", "variant")]
    assert not [e for e in engine.events[said:] if e.get("type") == "log" and e["entry"]["kind"] == "chapter"]
    # A look change of the default after midnight: the same run, under the date it took over on.
    engine.hold.release()
    _freeze(engine, at(0, 15, day=23))
    await fake_ha.fire("binary_sensor.hall", "on")
    assert _scene_calls(await _tick(engine, at(0, 15, day=23))) == [SUNNY]
    await engine.lamps.settle()
    assert (engine.look_on.record["chapter_id"], engine.look_on.record["variant_key"], engine.look_on.record["date"]) == ("default:night", "busy", D)
    assert engine.last_status.chapter["start"] == at(23, 0).isoformat()
    assert not _journal(engine, "chapter") and set(engine.lamps.left) == {"light.a"}


async def test_another_default_takes_over_at_midnight(engine, fake_ha):
    await _evening_then_night(engine, fake_ha)
    _def(engine, "glow", "Glow", "day_sunny")
    _tmpl(engine, _ch("morning", clock("07:00"), "evening_dark"), default="glow", tid="other", name="Other")
    _plan(engine, TOMORROW, template_id="other")
    _freeze(engine, at(23, 55))
    engine.hold.begin("The lights were changed by hand")
    calls = await _tick(engine, at(0, 5, day=23))
    assert SUNNY in calls
    assert _chapter(engine) == "default:glow" and engine.last_status.chapter["start"] == at(0, 0, day=23).isoformat()
    assert (engine.look_on.record["chapter_id"], engine.look_on.record["date"]) == ("default:glow", TOMORROW)
    assert not engine.hold.active and _journal(engine, "hold_released")[-1]["why"] == "chapter"
    assert _journal(engine, "chapter")[-1]["id"] == "default:glow"
    assert engine.last_status.beneath == {"id": "glow", "name": "Glow", "color": "#223344"}


async def test_yesterdays_default_runs_on_when_today_picks_none(engine, fake_ha):
    await _evening_then_night(engine, fake_ha)
    _tmpl(engine, _ch("morning", clock("07:00"), "evening_dark"), default=None, tid="plain", name="Plain")
    _plan(engine, TOMORROW, template_id="plain")
    assert await _tick(engine, at(1, 0, day=23)) == []
    assert _chapter(engine) == "default:night" and engine.last_status.chapter["start"] == at(23, 0).isoformat()
    assert engine.last_status.beneath is None  # today's template picks none
    assert "plain" not in engine.template_runs.by_template  # yesterday's default: today's template has not run yet
    assert EVENING in await _tick(engine, at(7, 0, day=23))
    assert _chapter(engine) == "morning" and "plain" in engine.template_runs.by_template


async def test_a_day_that_runs_nothing_has_no_default(engine, fake_ha):
    await _evening_then_night(engine, fake_ha)
    s = engine.settings()
    s.default_template_id = None
    engine.save_settings(s)
    _plan(engine, D, template_id="standard_day")  # today keeps its template; tomorrow runs nothing
    assert await _tick(engine, at(23, 30)) == []
    assert await _tick(engine, at(0, 5, day=23)) == []
    st = engine.last_status
    assert st.chapter is None and st.beneath is None and st.next_chapter is None
    assert engine.look_on.record["chapter_id"] == "default:night"  # the building is left as it is


async def test_a_default_with_no_chapters_runs_all_day(engine, fake_ha):
    _configure(engine, fake_ha)
    _def(engine)
    _tmpl(engine)
    assert _scene_calls(await _tick(engine, at(3, 0))) == [CLOUDY]
    for when in (at(12, 0), at(23, 0), at(3, 0, day=23)):
        assert await _tick(engine, when) == []
        assert _chapter(engine) == "default:night"


async def test_a_template_with_a_default_and_no_chapter_switched_on_carries_nothing_into_its_day(engine, fake_ha):
    _configure(engine, fake_ha)
    _def(engine)
    _tmpl(engine, _ch("evening", clock("18:00"), "evening_dark"), default=None)
    _tmpl(engine, _ch("evening", clock("18:00"), "evening_dark", enabled=False), tid="quiet", name="Quiet")
    _plan(engine, TOMORROW, template_id="quiet")
    assert EVENING in await _tick(engine, at(22, 0))
    assert CLOUDY in await _tick(engine, at(1, 0, day=23))  # its default, all day: yesterday's evening is not carried
    assert _chapter(engine) == "default:night" and engine.last_status.chapter["start"] == at(0, 0, day=23).isoformat()
    assert engine.last_status.carry_over is None


@pytest.mark.parametrize("stored", [None, {"id": "night", "name": "Night", "variants": "not a list"}])
async def test_a_missing_default_chapter_is_no_default(engine, fake_ha, stored):
    _configure(engine, fake_ha)
    if stored is not None:
        engine.store.put(KIND_CHAPTER, "night", stored)
    _tmpl(engine, _ch("day", clock("08:00"), end=clock("12:00")), _ch("evening", clock("18:00"), "evening_dark"))
    assert SUNNY in await _tick(engine, at(9, 0))
    assert engine.last_status.next_chapter["id"] == "evening"
    for when in (at(12, 5), at(12, 20), at(13, 0)):
        assert await _tick(engine, when) == []  # never "every lamp off"
        assert engine.last_status.chapter is None and engine.last_status.beneath is None
    said = "The default chapter of 'Ends' cannot be read: running without one"
    assert _logged(engine, "default chapter") == [said]  # once
    assert next(e["entry"]["level"] for e in engine.events if e.get("type") == "log" and e["entry"]["message"] == said) == "warning"


async def test_the_away_templates_default_runs_on_away_lights(engine, fake_ha):
    _away_setup(engine, fake_ha)
    away = engine.store.get(KIND_TEMPLATE, "away")
    away["chapters"][0]["end"] = clock("12:00").model_dump()
    away["default_chapter"] = "away_glow"
    engine.store.put(KIND_TEMPLATE, "away", away)
    _def(engine, "away_glow", "Away glow", "away_night")
    _def(engine)  # the day's own template's default, which the away lights do not run
    day = engine.store.get(KIND_TEMPLATE, "standard_day")
    day["default_chapter"] = "night"
    engine.store.put(KIND_TEMPLATE, "standard_day", day)
    await engine.tick()
    assert engine.last_status.away["state"] == "away" and engine.look_on.record["chapter_id"] == "away_day"
    calls = await _tick(engine, at(12, 5))
    assert AWAY_NIGHT in calls and CLOUDY not in calls and AWAY_DAY not in calls
    assert _chapter(engine) == "default:away_glow"
    assert engine.last_status.beneath == {"id": "away_glow", "name": "Away glow", "color": "#223344"}


async def test_tomorrow_on_away_lights_shows_the_away_templates_default(engine, fake_ha):
    """Tomorrow is inside the away period and has chapters of its own with a default of its own (Night). On away lights
    the Away template runs, so tomorrow on the status shows Away's default (Away glow), not the day's."""
    _away_setup(engine, fake_ha)
    away = engine.store.get(KIND_TEMPLATE, "away")
    away["default_chapter"] = "away_glow"
    engine.store.put(KIND_TEMPLATE, "away", away)
    _def(engine, "away_glow", "Away glow", "away_night")
    _def(engine)
    _plan(engine, "2026-09-23", chapters=[_ch("own", clock("08:00"))], default_chapter="night")
    await engine.tick()
    tomorrow = engine.last_status.tomorrow
    assert tomorrow["away"] and tomorrow["template_id"] == "away"
    assert tomorrow["beneath"] == {"id": "away_glow", "name": "Away glow", "color": "#223344"}


# ----------------------------------------------------------------------------------------------- an ordinary chapter to the rest


async def test_taking_over_ends_the_night_for_left_lamps(engine, fake_ha):
    _door(engine, fake_ha)  # light.a left alone once changed; every look sets light.a and light.b to 40 %
    _def(engine)
    _tmpl(engine, _ch("morning", clock("07:00")), _ch("evening", clock("18:00"), "evening_dark", end=clock("23:00")))
    await _tick(engine, at(19, 0))
    await engine.lamps.settle()
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=200, **CT)
    assert set(engine.lamps.left) == {"light.a"}  # left alone until the night ends
    fake_ha.calls.clear()
    await _tick(engine, at(23, 5))
    await engine.lamps.settle()
    assert engine.lamps.left == {} and "light.a" not in engine.lamps.by_hand
    assert _lamp_calls(fake_ha, "light.a") and fake_ha.attr("light.a", "brightness") == 102


async def test_a_lamp_marked_under_the_default_is_taken_by_the_next_chapter(engine, fake_ha):
    _door(engine, fake_ha)
    _def(engine)
    _tmpl(engine, _ch("day", clock("08:00"), end=clock("12:00")), _ch("afternoon", clock("16:30"), "evening_dark"))
    await _tick(engine, at(9, 0))
    await _tick(engine, at(12, 5))
    await engine.lamps.settle()
    assert _chapter(engine) == "default:night"
    _freeze(engine, at(15, 0))
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=200, **CT)
    assert set(engine.lamps.left) == {"light.a"}
    fake_ha.calls.clear()
    await _tick(engine, at(16, 30))  # the same date: a new night begins all the same
    await engine.lamps.settle()
    assert _chapter(engine) == "afternoon"
    assert _lamp_calls(fake_ha, "light.a") and fake_ha.attr("light.a", "brightness") == 102 and engine.lamps.left == {}


async def test_a_hand_applied_look_goes_to_the_default_when_it_runs(engine, fake_ha):
    _configure(engine, fake_ha)
    looks = [
        Variant(key="bright", label="Bright", when=VariantCondition(asleep=True), scene_ids=["day_sunny"]),
        Variant(key="on", label="On", scene_ids=["day_cloudy"]),
    ]
    _def(engine, variants=looks, reevaluate=False)
    _tmpl(engine, _ch("day", clock("08:00"), "evening_dark", end=clock("12:00")), _ch("evening", clock("18:00"), "evening_dark"))
    await _tick(engine, at(9, 0))
    assert CLOUDY in await _tick(engine, at(12, 5))
    fake_ha.calls.clear()
    _freeze(engine, at(12, 10))
    assert await engine.by_request.look(None, "bright")  # no chapter named: the one running, the default
    assert SUNNY in fake_ha.calls
    assert (engine.look_on.record["chapter_id"], engine.look_on.record["variant_key"], engine.look_on.record["date"]) == (
        "default:night", "bright", D
    )
    assert _journal(engine, "applied")[-1]["name"] == "Night"
    assert await _tick(engine, at(12, 15)) == []  # the look picked by hand stays, as on any chapter that keeps its look
    assert await engine.by_request.look("default:night", "on")
    assert CLOUDY in fake_ha.calls
    assert EVENING in await _tick(engine, at(18, 0))
    assert not await engine.by_request.look("default:night", None)  # not started by hand while a chapter runs


async def test_a_change_by_hand_under_the_default_follows_its_choice(engine, fake_ha, monkeypatch):
    """After an end with no default a change at a keypad holds until the next chapter (`test_chapter_ends`). With the
    default running there, the default is the chapter the tick found running, and its own choice applies."""
    monkeypatch.setattr(hands, "SETTLE_S", 0.05)
    monkeypatch.setattr(hands, "BLIND_S", 0)
    _configure(engine, fake_ha)
    _def(engine, on_hand_change="carry_on")
    _tmpl(engine, _ch("day", clock("08:00"), "evening_dark", end=clock("12:00")), _ch("evening", clock("18:00"), "evening_dark"))
    await _tick(engine, at(9, 0))
    assert CLOUDY in await _tick(engine, at(12, 5))
    assert engine.timetable.chapter.id == "default:night"
    await fake_ha.fire("switch.led_day_cloudy", "on")  # its look's LED lights as expected
    for k in list(engine.look_watch.expected_leds):
        engine.look_watch.expected_leds[k] = (engine.look_watch.expected_leds[k][0], time.time() - 1)
    await fake_ha.fire("switch.led_day_cloudy", "off")  # someone changed the lights
    assert not engine.hold.active  # "carry on": no hold (a chapter that holds would hold here, at once)
    await asyncio.sleep(0.2)
    assert engine.telling.hand_change["outcome"] == "carry_on" and not engine.hold.active


async def test_a_pickup_and_the_fade_off_under_the_default_are_a_chapters(engine, fake_ha):
    _presence_setup(engine, fake_ha, at(9, 0))  # empty: the off scene's LED on, nobody on the sensor
    fake_ha.lutron_scenes["scene.evening"] = ["light.bar"]
    _def(engine)
    chapters = [_ch("day", clock("08:00"), "evening_dark", end=clock("12:00")), _ch("evening", clock("18:00"), "evening_dark")]
    _tmpl(engine, *chapters, presence=PresenceConfig(**_block()))
    assert await _tick(engine, at(12, 5)) == []  # nothing is sent to an empty building
    assert engine.look_on.record["chapter_id"] == "default:night" and engine.look_on.record["noted"]
    _freeze(engine, at(12, 6))
    await fake_ha.fire(SENSOR, "on")
    calls = await _tick(engine, at(12, 6))
    assert _scene_calls(calls) == [CLOUDY]  # at once, pressed, not faded
    assert _logged(engine, "In use (") and engine.only_occupied.record.state == "in_use"
    engine.exec.forget_lutron_fades()
    fake_ha.set("switch.led_all_off", "off")  # the lights are on
    await fake_ha.fire(SENSOR, "off")
    fake_ha.calls.clear()
    calls = await _tick(engine, at(13, 10))  # quiet for longer than the hour's time
    assert engine.only_occupied.record.state == "fading_off" and FADE_OFF in calls


async def test_the_default_does_not_take_over_before_home_assistant_has_said_where_the_building_is(store, fake_ha, tmp_path):
    """A first start at 18:00 in the building: by the UTC clock (01:00 the next day) the evening ended at 23:00 and the
    morning is hours away, so the default would take over. It does not on that tick: nothing is current, no night ends
    and no chapter is noted for the night to be judged against. Once Home Assistant has answered, the evening starts, and
    the default takes over at its end, ending the night once."""

    def build(engine) -> None:
        _def(engine)
        _tmpl(engine, _ch("morning", clock("07:00")), _ch("evening", clock("18:30"), "evening_dark", end=clock("23:00")))

    eng = await ends.first_start(store, fake_ha, tmp_path, build)
    nights: list[int] = []
    real = eng.lamps.end_night
    eng.lamps.end_night = lambda: (nights.append(1), real())[1]
    _freeze(eng, ends.utc(at(18, 0)))
    await eng.tick()
    assert _chapter(eng) is None and eng.lamp_night.seen is None and eng.gaps.took is None
    assert eng.look_on.record is None and eng.remembered.ended == {}
    fake_ha.connected.set()
    eng.on_connection(True)
    assert EVENING in await _tick(eng, at(18, 35))
    assert _chapter(eng) == "evening" and nights == []
    assert CLOUDY in await _tick(eng, at(23, 5))
    assert _chapter(eng) == "default:night" and nights == [1]
    await eng.stop()


async def test_a_first_tick_on_utc_notes_no_chapter_for_the_night(store, fake_ha, tmp_path):
    """At 03:00 in the building the default runs (the morning ended at noon the day before); the UTC clock (10:00) finds the
    morning running. That chapter is not noted for the night to be judged against, so the default the tick finds once Home
    Assistant has answered is no change from it: no night ends."""

    def build(engine) -> None:
        _def(engine)
        _tmpl(engine, _ch("morning", clock("07:00"), end=clock("12:00")))

    eng = await ends.first_start(store, fake_ha, tmp_path, build)
    nights: list[int] = []
    real = eng.lamps.end_night
    eng.lamps.end_night = lambda: (nights.append(1), real())[1]
    _freeze(eng, ends.utc(at(3, 0)))
    await eng.tick()
    assert _chapter(eng) == "morning" and eng.lamp_night.seen is None
    fake_ha.connected.set()
    eng.on_connection(True)
    assert CLOUDY in await _tick(eng, at(3, 5))
    assert _chapter(eng) == "default:night" and nights == []
    await eng.stop()


async def test_a_restart_under_the_default_sends_nothing(engine, fake_ha, store, tmp_path):
    await _evening_then_night(engine, fake_ha)
    _freeze(engine, at(23, 10))
    engine.hold.begin("The lights were changed by hand")
    await engine.stop()
    again = make_engine(store, fake_ha, tmp_path)
    assert await _tick(again, at(23, 20)) == []
    assert await _tick(again, at(0, 5, day=23)) == []  # and across midnight
    assert _chapter(again) == "default:night" and again.hold.active
    assert (again.look_on.record["chapter_id"], again.look_on.record["date"]) == ("default:night", D)


async def test_next_names_the_default_at_the_end(engine, fake_ha):
    _configure(engine, fake_ha)
    _def(engine)
    _tmpl(engine, _ch("day", clock("08:00"), end=clock("12:00")), _ch("evening", clock("18:00"), "evening_dark"))
    await _tick(engine, at(9, 0))
    nxt = {"id": "default:night", "name": "Night", "at": at(12, 0).isoformat(), "kind": "clock", "beneath": True}
    assert engine.last_status.next_chapter == nxt
    _freeze(engine, at(9, 30))
    engine.hold.begin("The lights were changed by hand")
    assert engine.hold.until == at(12, 0).isoformat()  # held until the end, where the hold is released
    engine.hold.release()
    # A waiting end: when it comes is not known.
    fake_ha.set("binary_sensor.door", "on")
    _tmpl(engine, _ch("day", clock("08:00"), end=DOOR), _ch("evening", clock("18:00"), "evening_dark"))
    await _tick(engine, at(9, 45))
    assert engine.last_status.next_chapter == {**nxt, "at": at(8, 0).isoformat(), "kind": "sensor", "pending_condition": True}
    # An end that cannot come before the next start: the next chapter is next.
    late_door = DOOR.model_copy(update={"earliest": "19:00"})
    for end in (clock("19:00"), late_door):
        _tmpl(engine, _ch("day", clock("08:00"), end=end), _ch("evening", clock("18:00"), "evening_dark"))
        await _tick(engine, at(10, 0))
        assert engine.last_status.next_chapter["id"] == "evening" and "beneath" not in engine.last_status.next_chapter
    # While the default runs, the next chapter is next.
    _tmpl(engine, _ch("day", clock("08:00"), end=clock("12:00")), _ch("evening", clock("18:00"), "evening_dark"))
    await _tick(engine, at(12, 5))
    assert engine.last_status.next_chapter["id"] == "evening"


async def test_the_default_is_current_on_the_tick_a_holders_end_settles_with_nothing(engine, fake_ha):
    """The ends' holder case (`test_chapter_ends`): the door ends Late, whose hold kept Wind down waiting, and Wind down's
    own end already holds, so once the step has worked the day out again nothing is current. The default is, on that tick:
    its look is the one thing sent, never Wind down's."""
    ends._holder_then(engine, fake_ha, ends.WDOOR)
    _def(engine, scene="day_sunny")
    day = engine.store.get(KIND_TEMPLATE, "standard_day")
    day["default_chapter"] = "night"
    engine.store.put(KIND_TEMPLATE, "standard_day", day)
    fake_ha.set("binary_sensor.wdoor", "off")
    await _tick(engine, at(22, 30))
    assert _chapter(engine) == "late"
    fake_ha.set("binary_sensor.door", "off")
    assert _scene_calls(await _tick(engine, at(22, 40))) == [SUNNY]
    assert _chapter(engine) == "default:night" and engine.last_status.chapter["start"] == at(22, 40).isoformat()
    assert engine.remembered.ended == {f"{D}|late": at(22, 40).isoformat(), f"{D}|wind": at(22, 40).isoformat()}
    assert await _tick(engine, at(22, 45)) == []


async def test_a_day_that_runs_nothing_breaks_the_defaults_run(engine, fake_ha):
    """The default ran all of one day; the next ran nothing; the day after picks the same default. It was not running at
    midnight, so it takes over again: a chapter change, with its look, its journal line and a hold released."""
    _configure(engine, fake_ha)
    _def(engine)
    _tmpl(engine)  # no chapters: the default all day
    s = engine.settings()
    s.default_template_id = None  # a day with no template of its own runs nothing
    engine.save_settings(s)
    _plan(engine, D, template_id="standard_day")
    _plan(engine, DAY3, template_id="standard_day")
    assert _scene_calls(await _tick(engine, at(3, 0))) == [CLOUDY]
    assert await _tick(engine, at(12, 0, day=23)) == []
    assert engine.last_status.chapter is None
    _freeze(engine, at(12, 5, day=23))
    engine.hold.begin("The lights were changed by hand")
    said = len(_journal(engine, "chapter"))
    assert CLOUDY in await _tick(engine, at(0, 5, day=24))
    assert _chapter(engine) == "default:night" and engine.last_status.chapter["start"] == at(0, 0, day=24).isoformat()
    assert (engine.look_on.record["chapter_id"], engine.look_on.record["date"]) == ("default:night", DAY3)
    assert not engine.hold.active and _journal(engine, "hold_released")[-1]["why"] == "chapter"
    assert [e["id"] for e in _journal(engine, "chapter")[said:]] == ["default:night"]


async def test_the_night_ends_when_a_chapter_starts_on_an_empty_building_under_the_default(engine, fake_ha):
    """Run only when occupied: a lamp left alone is changed under the default by day; the building empties, and the next
    chapter starts with its look only noted. The night ends at that change, so the look that comes up when someone walks
    in takes the lamp again. It is ended once, at the change, not again at the look."""
    _door(engine, fake_ha)
    _presence_setup(engine, fake_ha, at(9, 0), led="off", sensor="on")
    _def(engine, fade_minutes=0)
    chapters = [_ch("day", clock("08:00"), fade_minutes=0, end=clock("12:00")), _ch("afternoon", clock("16:30"), "evening_dark", fade_minutes=0)]
    _tmpl(engine, *chapters, presence=PresenceConfig(**_block()))
    ended: list[int] = []
    real = engine.lamps.end_night
    engine.lamps.end_night = lambda: (ended.append(1), real())[1]
    await _tick(engine, at(9, 0))
    assert ended == []  # (the day's first chapter: no default before it, nothing carried)
    await _tick(engine, at(12, 5))
    await engine.lamps.settle()
    assert _chapter(engine) == "default:night" and len(ended) == 1  # the takeover
    _freeze(engine, at(15, 0))
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=200, **CT)
    assert set(engine.lamps.left) == {"light.a"}
    await fake_ha.fire(SENSOR, "off")
    for when in (at(16, 10), at(16, 25)):
        await _tick(engine, when)
    await _tick(engine, at(16, 30))
    assert engine.only_occupied.record.state in ("empty", "fading_off")
    assert (engine.look_on.record["chapter_id"], bool(engine.look_on.record.get("noted"))) == ("afternoon", True)
    assert len(ended) == 2 and engine.lamps.left == {}  # at the change, the look only noted
    fake_ha.calls.clear()
    _freeze(engine, at(17, 0))
    await fake_ha.fire(SENSOR, "on")
    calls = await _tick(engine, at(17, 0))
    await engine.lamps.settle()
    assert EVENING in calls and engine.only_occupied.record.state == "in_use"
    assert _lamp_calls(fake_ha, "light.a") and fake_ha.attr("light.a", "brightness") == 102 and engine.lamps.left == {}
    assert len(ended) == 2  # not again at the look


async def test_the_night_ends_once_for_a_change_that_waits_to_be_sent(engine, fake_ha):
    """Home Assistant away as the default takes over: nothing is sent or recorded, and the change waits. The night ends
    once, at the change, not on every tick until the look goes out, nor again when it does."""
    _configure(engine, fake_ha)
    _def(engine)
    _tmpl(engine, _ch("day", clock("08:00"), end=clock("12:00")), _ch("evening", clock("18:00"), "evening_dark"))
    ended: list[int] = []
    real = engine.lamps.end_night
    engine.lamps.end_night = lambda: (ended.append(1), real())[1]
    await _tick(engine, at(9, 0))
    fake_ha.connected.clear()
    for when in (at(12, 5), at(12, 10), at(12, 15)):
        assert await _tick(engine, when) == []
        assert _chapter(engine) == "default:night" and engine.look_on.record["chapter_id"] == "day"
    assert len(ended) == 1
    fake_ha.connected.set()
    assert CLOUDY in await _tick(engine, at(12, 20))
    assert engine.look_on.record["chapter_id"] == "default:night" and len(ended) == 1
    assert EVENING in await _tick(engine, at(18, 0))
    assert len(ended) == 2  # the next change ends it again


async def _left_under_the_default(engine, fake_ha) -> list[int]:
    """The door group (light.a left alone); Day (08:00 to 12:00), the default after it, Afternoon at 16:30. The default
    takes over at 12:05 (and is found current again at 12:10) and light.a is changed at 15:00. Returns the list `end_night` adds to from then on."""
    _door(engine, fake_ha)
    _def(engine, fade_minutes=0)
    _tmpl(engine, _ch("day", clock("08:00"), fade_minutes=0, end=clock("12:00")), _ch("afternoon", clock("16:30"), "evening_dark", fade_minutes=0))
    await _tick(engine, at(9, 0))
    await _tick(engine, at(12, 5))
    await engine.lamps.settle()
    await _tick(engine, at(12, 10))
    _freeze(engine, at(15, 0))
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=200, **CT)
    assert set(engine.lamps.left) == {"light.a"}
    await _tick(engine, at(15, 1))
    ended: list[int] = []
    real = engine.lamps.end_night
    engine.lamps.end_night = lambda: (ended.append(1), real())[1]
    return ended


async def test_a_look_applied_by_hand_under_the_default_neither_ends_nor_begins_a_night(engine, fake_ha):
    """Day's look applied by hand while the default runs, then the tick's return to the default: the same run, no new
    night, so the lamp left alone stays so and is sent nothing, as after any look applied by hand on a chapter."""
    ended = await _left_under_the_default(engine, fake_ha)
    fake_ha.calls.clear()
    _freeze(engine, at(15, 5))
    assert await engine.by_request.look("day", None)
    await engine.lamps.settle()
    assert engine.look_on.record["chapter_id"] == "day"
    assert CLOUDY in await _tick(engine, at(15, 6))  # back to the default's look
    await engine.lamps.settle()
    assert _chapter(engine) == "default:night" and engine.look_on.record["chapter_id"] == "default:night"
    assert ended == [] and set(engine.lamps.left) == {"light.a"}
    assert not _lamp_calls(fake_ha, "light.a") and fake_ha.attr("light.a", "brightness") == 200


async def test_a_chapter_applied_by_hand_under_the_default_still_ends_the_night_when_it_starts(engine, fake_ha):
    """The mirror: Afternoon's look applied by hand while the default runs ends no night; Afternoon starting at 16:30 on
    the schedule does, once, and its look takes the lamp."""
    ended = await _left_under_the_default(engine, fake_ha)
    _freeze(engine, at(15, 5))
    assert await engine.by_request.look("afternoon", None)
    await _tick(engine, at(15, 6))  # the schedule's chapter is still the default
    await engine.lamps.settle()
    assert ended == [] and set(engine.lamps.left) == {"light.a"}
    fake_ha.calls.clear()
    assert EVENING in await _tick(engine, at(16, 30))
    await engine.lamps.settle()
    assert _chapter(engine) == "afternoon" and ended == [1]
    assert _lamp_calls(fake_ha, "light.a") and fake_ha.attr("light.a", "brightness") == 102 and engine.lamps.left == {}
    await _tick(engine, at(16, 45))
    assert ended == [1]


@pytest.mark.parametrize("last", [(9, 23), (9, 24)])
async def test_a_look_applied_by_hand_under_a_long_running_default_ends_no_night(engine, fake_ha, last):
    """A template with no chapter switched on runs its default from the 22nd on, across one midnight or two. A door light
    is changed under it, then Day's look is applied by hand and the tick goes back to the default. The run is judged by what
    the tick last found running, not by a date worked out again from what was last applied, so the return is the same run:
    no night ends, and the door light stays left alone and is sent nothing. The same once `applied` is cleared (a template
    change that could not be applied)."""
    hour, day = last
    _door(engine, fake_ha)
    _def(engine, fade_minutes=0)
    _tmpl(engine, _ch("day", clock("08:00"), fade_minutes=0, enabled=False))
    await _tick(engine, at(9, 0))
    await engine.lamps.settle()
    assert _chapter(engine) == "default:night"
    for when in (at(23, 0), at(1, 0, day=23), at(12, 0, day=23), at(1, 0, day=24), at(9, 0, day=24)):
        if when <= at(hour, 0, day=day):
            await _tick(engine, when)
    taken = engine.last_status.chapter["start"]
    _freeze(engine, at(hour, 30, day=day))
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=200, **CT)
    assert set(engine.lamps.left) == {"light.a"}
    await _tick(engine, at(hour, 31, day=day))
    ended: list[int] = []
    real = engine.lamps.end_night
    engine.lamps.end_night = lambda: (ended.append(1), real())[1]
    fake_ha.calls.clear()
    _freeze(engine, at(hour, 35, day=day))
    assert await engine.by_request.look("day", None)
    await engine.lamps.settle()
    assert CLOUDY in await _tick(engine, at(hour, 36, day=day))  # back to the default's look
    await engine.lamps.settle()
    assert ended == [] and set(engine.lamps.left) == {"light.a"}
    assert not _lamp_calls(fake_ha, "light.a") and fake_ha.attr("light.a", "brightness") == 200
    assert _chapter(engine) == "default:night" and engine.last_status.chapter["start"] == taken
    engine.look_on.record = None  # a template change that could not be applied forgets what was
    await _tick(engine, at(hour, 40, day=day))
    await engine.lamps.settle()
    assert engine.last_status.chapter["start"] == taken and ended == [] and set(engine.lamps.left) == {"light.a"}


async def test_the_defaults_first_look_after_an_outage_leaves_a_lamp_marked_since_the_takeover(engine, fake_ha):
    """Evening (the 22nd's night) ends at 07:00 while Home Assistant is away: the default takes over then, the night ends,
    and nothing is sent. Meanwhile the door light is set by hand, and the reconnect finds it changed: left alone. The
    default's first look, sent once Home Assistant is back, begins no night of its own (it carries none): the door light
    is left as it was set and sent nothing."""
    _door(engine, fake_ha)
    _def(engine, fade_minutes=0)
    _tmpl(engine, _ch("morning", clock("09:00"), fade_minutes=0), _ch("evening", clock("18:00"), "evening_dark", fade_minutes=0, end=clock("07:00")))
    await _tick(engine, at(19, 0))
    await engine.lamps.settle()
    assert _chapter(engine) == "evening" and engine.lamps.night == D and fake_ha.attr("light.a", "brightness") == 102
    fake_ha.connected.clear()
    engine.on_connection(False)
    assert _scene_calls(await _tick(engine, at(7, 5, day=23))) == []
    assert _chapter(engine) == "default:night"
    fake_ha.set("light.a", "on", **fake_ha.lamps["light.a"], brightness=200, **CT)  # set by hand while Cadence could not hear
    fake_ha.connected.set()
    engine.on_connection(True)
    await engine.lamps.settle()
    assert set(engine.lamps.left) == {"light.a"}
    fake_ha.calls.clear()
    assert CLOUDY in await _tick(engine, at(7, 10, day=23))
    await engine.lamps.settle()
    assert set(engine.lamps.left) == {"light.a"} and not _lamp_calls(fake_ha, "light.a")
    assert fake_ha.attr("light.a", "brightness") == 200 and _lamp_calls(fake_ha, "light.b")


async def test_a_default_first_found_after_a_day_that_started_nothing_is_dated_the_day_it_is_found(engine, fake_ha, store, tmp_path):
    """Cadence first finds the default on the 22nd at 09:00; no chapter started the day before, so when it took over is not
    known. Its run is dated 00:00 of the day it is found, not of the day before, in `applied` and in its start; and it is
    one run across the next midnight, and after a restart too."""
    _configure(engine, fake_ha)
    _def(engine)
    _tmpl(engine, _ch("day", clock("08:00"), enabled=False))
    assert CLOUDY in await _tick(engine, at(9, 0))
    assert engine.last_status.chapter["start"] == at(0, 0).isoformat()
    assert (engine.look_on.record["chapter_id"], engine.look_on.record["date"]) == ("default:night", D)
    assert await _tick(engine, at(1, 0, day=23)) == []
    assert engine.last_status.chapter["start"] == at(0, 0).isoformat() and engine.look_on.record["date"] == D
    await engine.stop()
    again = make_engine(store, fake_ha, tmp_path)  # a restart: nothing in memory, the run read from `applied`
    assert await _tick(again, at(1, 30, day=23)) == []
    assert _chapter(again) == "default:night" and again.last_status.chapter["start"] == at(0, 0).isoformat()
    assert again.look_on.record["date"] == D
    await again.stop()


# ----------------------------------------------------------------------------------------------- lamps beneath


@pytest.fixture
def quick_checks(monkeypatch):
    """The lamp runner's checks a twentieth of a second apart, as the lamp tests have them, so a settle is quick."""
    quick_lamp_checks(monkeypatch)


def _grounds(engine, fake_ha) -> None:
    """Group "door" (light.a, left alone once changed) and group "path" (light.b, light.c and switch.d), all off."""
    _configure(engine, fake_ha)
    for eid in ("light.a", "light.b", "light.c"):
        fake_ha.lamp(eid)
    fake_ha.switch("switch.d")
    lamp_editing.save_lamp_group(engine, LampGroup(id="door", name="Door", entities=["light.a"], leave_alone=True))
    lamp_editing.save_lamp_group(engine, LampGroup(id="path", name="Path", entities=["light.b", "light.c", "switch.d"]))


def _lamps(engine, lsid: str, scene: str, levels: dict[str, int]) -> None:
    """A lamp scene `lsid` (at 2700 K) with these levels, given to the Cadence scene `scene`."""
    tone = LampColour(kelvin=2700)
    lamp_editing.save_lamp_scene(
        engine, LampScene(id=lsid, name=lsid.capitalize(), tone=tone, levels={e: LampLevel(brightness=b) for e, b in levels.items()})
    )
    _give(engine, scene, lsid)


def _at(level: int) -> LampTarget:
    return LampTarget(level, LampColour(kelvin=2700))


OFF = LampTarget(0, None)


def _to(fake_ha, eid: str) -> list[tuple]:
    """The light and switch calls that named `eid`."""
    return [c for c in fake_ha.calls if c[0] in ("light", "switch") and eid in c[2]["entity_id"]]


@pytest.mark.usefixtures("quick_checks")
@pytest.mark.parametrize("looks", [[], [Variant(key="dark", label="Dark", scene_ids=[])]], ids=["no looks", "a look with no scenes"])
async def test_an_empty_default_switches_every_lamp_off(engine, fake_ha, looks):
    """The exterior's night: its default is empty, and when the evening ends every lamp of the storyline goes off. The
    light and the switch the evening's look had on, a lamp no look names that someone switched on, and the door light
    someone changed, left alone until the night ended: the takeover ends the night before the default's look goes out."""
    _grounds(engine, fake_ha)
    _lamps(engine, "evening", "day_sunny", {"light.a": 40, "light.b": 40, "switch.d": 100})
    engine.store.put(KIND_CHAPTER, "dark", ChapterDef(id="dark", name="Dark", variants=looks).model_dump())
    _tmpl(engine, _ch("morning", clock("07:00"), "evening_dark"), _ch("evening", clock("18:00"), "day_sunny", end=clock("23:00")), default="dark")
    await _tick(engine, at(19, 0))
    await engine.lamps.settle()
    assert fake_ha.attr("light.b", "brightness") == 102 and fake_ha.state("switch.d") == "on"
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=200, **CT)
    await fake_ha.fire("light.c", "on", **fake_ha.lamps["light.c"], brightness=128, **CT)
    assert set(engine.lamps.left) == {"light.a"}
    fake_ha.calls.clear()
    assert _scene_calls(await _tick(engine, at(23, 5))) == []  # no keypad scene: the default has none
    await engine.lamps.settle()
    assert _chapter(engine) == "default:dark" and engine.lamps.left == {}
    assert engine.lamps.targets == {"light.a": OFF, "light.b": OFF, "light.c": OFF, "switch.d": OFF}
    for eid in ("light.a", "light.b", "light.c", "switch.d"):
        assert fake_ha.state(eid) == "off"
        assert [c[1] for c in _to(fake_ha, eid)][:1] == ["turn_off"]


@pytest.mark.usefixtures("quick_checks")
async def test_the_default_sends_off_to_a_lamp_its_look_does_not_name(engine, fake_ha):
    _grounds(engine, fake_ha)
    _lamps(engine, "evening", "day_sunny", {"light.a": 40, "light.b": 40, "light.c": 40})
    _lamps(engine, "night", "day_cloudy", {"light.b": 10})
    _def(engine)  # Night: day_cloudy
    _tmpl(engine, _ch("morning", clock("07:00"), "evening_dark"), _ch("evening", clock("18:00"), "day_sunny", end=clock("23:00")))
    await _tick(engine, at(19, 0))
    await engine.lamps.settle()
    assert fake_ha.attr("light.c", "brightness") == 102
    fake_ha.calls.clear()
    assert CLOUDY in await _tick(engine, at(23, 5))  # the default's own keypad scene, while it runs
    await engine.lamps.settle()
    assert engine.lamps.targets == {"light.a": OFF, "light.b": _at(10), "light.c": OFF, "switch.d": OFF}
    assert fake_ha.state("light.a") == "off" and fake_ha.state("light.c") == "off"
    assert fake_ha.attr("light.b", "brightness") == round(10 * 255 / 100)


def _beneath_day(engine, fake_ha, unnamed: str, **night) -> None:
    """Evening (18:00) has light.a at 40 % (day_sunny); the default, Night, has light.a at 10 % and light.b at 20 %
    (day_cloudy); light.c is on, set so by someone, and no look names it; switch.d is in no look either."""
    _grounds(engine, fake_ha)
    _lamps(engine, "evening", "day_sunny", {"light.a": 40})
    _lamps(engine, "night", "day_cloudy", {"light.a": 10, "light.b": 20})
    fake_ha.lamp("light.c", "on", brightness=200, **CT)
    _def(engine, **night)
    _tmpl(engine, _ch("evening", clock("18:00"), "day_sunny"), unnamed_lamps=unnamed)


@pytest.mark.usefixtures("quick_checks")
async def test_take_the_default_lays_the_look_over_it(engine, fake_ha):
    """With "take the default": light.a from the chapter's look (which wins over the default's), light.b from the default's,
    light.c and switch.d, which neither names, off. Only lamps are laid over: the default's keypad scene is not pressed."""
    _beneath_day(engine, fake_ha, "default")
    calls = await _tick(engine, at(19, 0))
    await engine.lamps.settle()
    assert _chapter(engine) == "evening"
    assert _scene_calls(calls) == [SUNNY] and CLOUDY not in fake_ha.calls
    assert engine.lamps.targets == {"light.a": _at(40), "light.b": _at(20), "light.c": OFF, "switch.d": OFF}
    assert fake_ha.attr("light.a", "brightness") == 102 and fake_ha.attr("light.b", "brightness") == 51
    assert fake_ha.state("light.c") == "off" and _to(fake_ha, "light.c")


@pytest.mark.usefixtures("quick_checks")
async def test_leave_them_sends_only_the_looks_own_lamps(engine, fake_ha):
    _beneath_day(engine, fake_ha, "leave")
    await _tick(engine, at(19, 0))
    await engine.lamps.settle()
    assert _chapter(engine) == "evening"
    assert engine.lamps.targets == {"light.a": _at(40)}
    assert not _to(fake_ha, "light.b") and not _to(fake_ha, "light.c") and not _to(fake_ha, "switch.d")
    assert fake_ha.attr("light.c", "brightness") == 200


@pytest.mark.usefixtures("quick_checks")
@pytest.mark.parametrize("gone", ["missing", "unreadable"])
async def test_a_missing_default_never_switches_lamps_off(engine, fake_ha, gone):
    """With "take the default" and a default that is gone, or does not read: as "leave them"."""
    _grounds(engine, fake_ha)
    _lamps(engine, "evening", "day_sunny", {"light.a": 40})
    fake_ha.lamp("light.c", "on", brightness=200, **CT)
    if gone == "unreadable":
        engine.store.put(KIND_CHAPTER, "night", {"id": "night", "variants": "not a list"})
    _tmpl(engine, _ch("evening", clock("18:00"), "day_sunny"), unnamed_lamps="default")
    await _tick(engine, at(19, 0))
    await engine.lamps.settle()
    assert _chapter(engine) == "evening" and engine.last_status.beneath is None
    assert engine.lamps.targets == {"light.a": _at(40)}
    assert not _to(fake_ha, "light.b") and not _to(fake_ha, "light.c") and not _to(fake_ha, "switch.d")
    assert fake_ha.attr("light.c", "brightness") == 200


@pytest.mark.usefixtures("quick_checks")
async def test_a_left_lamp_is_not_sent_to_by_a_look_laid_over_the_default(engine, fake_ha):
    """light.a (the door, left alone once changed) is named by the default's look only. Marked under Afternoon, it is
    sent nothing by Evening, the same night, though Evening's look, laid over the default, gives it a level."""
    _grounds(engine, fake_ha)
    _lamps(engine, "path", "day_sunny", {"light.b": 40})
    _give(engine, "evening_dark", "path")
    _lamps(engine, "night", "day_cloudy", {"light.a": 30})
    _def(engine)
    _tmpl(engine, _ch("afternoon", clock("13:00"), "day_sunny"), _ch("evening", clock("18:00"), "evening_dark"), unnamed_lamps="default")
    await _tick(engine, at(14, 0))
    await engine.lamps.settle()
    assert engine.lamps.targets["light.a"] == _at(30) and fake_ha.state("light.a") == "on"
    _freeze(engine, at(15, 0))
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=200, **CT)
    assert set(engine.lamps.left) == {"light.a"}
    fake_ha.calls.clear()
    assert EVENING in await _tick(engine, at(18, 5))
    await engine.lamps.settle()
    assert _chapter(engine) == "evening" and set(engine.lamps.left) == {"light.a"}
    assert not _to(fake_ha, "light.a") and fake_ha.attr("light.a", "brightness") == 200
    assert _to(fake_ha, "light.b")  # (the look did go out)


@pytest.mark.usefixtures("quick_checks")
async def test_the_look_beneath_is_chosen_with_the_chapters_context_at_its_apply(engine, fake_ha):
    """The default's look under a chapter is the one the chapter's context picks when the chapter's look is applied: a
    change of sky that changes only the default's choice sends nothing; the next apply (here, by hand) takes it."""
    s = engine.settings()
    s.sky.smooth_minutes, s.sky.min_stay_minutes = 0, 0
    engine.save_settings(s)
    looks = [
        Variant(key="bright", label="Bright", when=VariantCondition(sky=["sunny"]), scene_ids=["day_cloudy"]),
        Variant(key="dim", label="Dim", scene_ids=["evening_dark"]),
    ]
    _beneath_day(engine, fake_ha, "default", variants=looks)
    _lamps(engine, "dim", "evening_dark", {"light.b": 5})
    await _tick(engine, at(19, 0))
    await engine.lamps.settle()
    assert engine.lamps.targets["light.b"] == _at(20)  # sunny: the default's bright look beneath
    fake_ha.set("sensor.lux", "100")
    fake_ha.calls.clear()
    assert await _tick(engine, at(19, 20)) == []  # cloudy now: the chapter's look is the same, so nothing is sent
    await engine.lamps.settle()
    assert fake_ha.calls == [] and engine.lamps.targets["light.b"] == _at(20)
    _freeze(engine, at(19, 25))
    assert await engine.by_request.look("evening", None)
    await engine.lamps.settle()
    assert engine.lamps.targets == {"light.a": _at(40), "light.b": _at(5), "light.c": OFF, "switch.d": OFF}
    assert fake_ha.attr("light.b", "brightness") == round(5 * 255 / 100)
    assert EVENING not in fake_ha.calls and CLOUDY not in fake_ha.calls  # the default's keypad scenes: never


@pytest.mark.usefixtures("quick_checks")
async def test_a_look_applied_by_hand_is_laid_over_the_default(engine, fake_ha):
    """A chapter's look applied by hand on a template that takes the default is the same look: laid over the default."""
    _beneath_day(engine, fake_ha, "default")
    tmpl = engine.store.get(KIND_TEMPLATE, "standard_day")
    tmpl["chapters"].append(_ch("late", clock("21:00"), "evening_dark").model_dump())
    engine.store.put(KIND_TEMPLATE, "standard_day", tmpl)
    _lamps(engine, "late", "evening_dark", {"light.a": 60})
    await _tick(engine, at(19, 0))
    await engine.lamps.settle()
    await fake_ha.fire("light.c", "on", **fake_ha.lamps["light.c"], brightness=128, **CT)  # someone switches it on
    fake_ha.calls.clear()
    _freeze(engine, at(19, 30))
    assert await engine.by_request.look("late", None)
    await engine.lamps.settle()
    assert engine.look_on.record["chapter_id"] == "late"
    assert engine.lamps.targets == {"light.a": _at(60), "light.b": _at(20), "light.c": OFF, "switch.d": OFF}
    assert fake_ha.state("light.c") == "off" and fake_ha.attr("light.a", "brightness") == 153
    assert _scene_calls(fake_ha.calls) == [EVENING]


@pytest.mark.usefixtures("quick_checks")
async def test_the_default_applied_by_hand_sends_the_rest_off(engine, fake_ha):
    """The default's look applied by hand while it runs: every lamp its look does not name goes off, as when it took over."""
    _grounds(engine, fake_ha)
    _lamps(engine, "night", "day_cloudy", {"light.b": 20})
    _def(engine)
    _tmpl(engine, _ch("evening", clock("18:00"), "evening_dark", end=clock("23:00")))
    await _tick(engine, at(23, 5))
    await engine.lamps.settle()
    assert _chapter(engine) == "default:night"
    await fake_ha.fire("light.c", "on", **fake_ha.lamps["light.c"], brightness=128, **CT)
    fake_ha.calls.clear()
    _freeze(engine, at(23, 10))
    assert await engine.by_request.look(None, None)
    await engine.lamps.settle()
    assert engine.look_on.record["chapter_id"] == "default:night"
    assert engine.lamps.targets == {"light.a": OFF, "light.b": _at(20), "light.c": OFF, "switch.d": OFF}
    assert fake_ha.state("light.c") == "off" and _to(fake_ha, "light.c")


@pytest.mark.usefixtures("quick_checks")
async def test_the_default_takes_over_over_its_own_fade(engine, fake_ha, monkeypatch):
    """The default's look, with every other lamp off, goes out over the default's own fade, as any look over its
    chapter's: the lamp runner is handed the targets and the fade, and a switch going off waits for the fade's end."""
    _grounds(engine, fake_ha)
    _lamps(engine, "evening", "day_sunny", {"light.b": 40, "switch.d": 100})
    _def(engine, fade_minutes=2)
    _tmpl(engine, _ch("evening", clock("18:00"), "day_sunny", end=clock("23:00")))
    handed: list[tuple] = []
    real = LampRunner.apply

    def apply(self, targets, seconds=0.0, night=None):
        handed.append((dict(targets), seconds))
        return real(self, targets, seconds, night)

    monkeypatch.setattr(LampRunner, "apply", apply)
    now = [time.time()]
    engine.lamps.clock = lambda: now[0]  # the fade runs on the clock the test moves
    await _tick(engine, at(19, 0))
    await engine.lamps.settle()
    assert fake_ha.state("switch.d") == "on"
    handed.clear()
    start, before = now[0], len(_to(fake_ha, "switch.d"))
    await _tick(engine, at(23, 5))
    assert handed == [({"light.a": OFF, "light.b": OFF, "light.c": OFF, "switch.d": OFF}, 120.0)]
    assert engine.lamps.look_under_way
    for t, lo, hi in ((start + 60, 51, 51), (start + 119, 1, 50)):  # half way down the line (20 %), then a second before it lands
        now[0] = t
        await engine.lamps.step(t)
        await engine.lamps.settle()
        assert lo <= fake_ha.attr("light.b", "brightness") <= hi
        assert fake_ha.state("switch.d") == "on" and not _to(fake_ha, "switch.d")[before:]  # not before the landing
    now[0] = start + 120
    await engine.lamps.step(now[0])
    await engine.lamps.settle()
    assert fake_ha.state("light.b") == "off" and fake_ha.state("switch.d") == "off"
    assert [c[1] for c in _to(fake_ha, "switch.d")[before:]] == ["turn_off"]  # once, as the fade lands
    assert not engine.lamps.look_under_way


# ------------------------------------------------------------------------------- lamps beneath: which day decides


def _carried(engine, fake_ha, *, yday: str, today: str) -> None:
    """The day (D) runs "standard_day", whose Evening (18:00) has light.a at 40 %; the next day runs "other", whose
    Morning is at 07:00. `yday` and `today` say what each template gives the lamps a look does not name; the one that
    says "default" picks Night (light.b at 20 %)."""
    _grounds(engine, fake_ha)
    _lamps(engine, "evening", "day_sunny", {"light.a": 40})
    _lamps(engine, "night", "day_cloudy", {"light.b": 20})
    _def(engine)
    pick = {"default": "night", "leave": None}
    _tmpl(engine, _ch("evening", clock("18:00"), "day_sunny"), default=pick[yday], unnamed_lamps=yday)
    _tmpl(engine, _ch("morning", clock("07:00"), "evening_dark"), tid="other", name="Other", default=pick[today], unnamed_lamps=today)
    _plan(engine, TOMORROW, template_id="other")


@pytest.mark.usefixtures("quick_checks")
async def test_a_carried_chapter_from_a_day_that_leaves_them_sends_no_zeros(engine, fake_ha):
    """Yesterday's Evening, carried into a day whose template takes the default, is yesterday's template's chapter: its
    lamps are as that template says, so the lamps its look does not name are left."""
    _carried(engine, fake_ha, yday="leave", today="default")
    await _tick(engine, at(1, 0, day=23))
    await engine.lamps.settle()
    assert _chapter(engine) == "evening" and engine.last_status.carry_over.chapter_id == "evening"
    assert engine.last_status.beneath["id"] == "night"  # (today's template does pick a default)
    assert engine.lamps.targets == {"light.a": _at(40)}
    assert not _to(fake_ha, "light.b") and not _to(fake_ha, "light.c") and not _to(fake_ha, "switch.d")


@pytest.mark.usefixtures("quick_checks")
async def test_a_carried_chapter_from_a_day_that_takes_the_default_is_laid_over_it(engine, fake_ha):
    """The reverse: Evening's template takes the default, the next day's leaves them. Carried over, Evening's look is
    laid over its own template's default."""
    _carried(engine, fake_ha, yday="default", today="leave")
    await _tick(engine, at(1, 0, day=23))
    await engine.lamps.settle()
    assert _chapter(engine) == "evening" and engine.last_status.carry_over.chapter_id == "evening"
    assert engine.lamps.targets == {"light.a": _at(40), "light.b": _at(20), "light.c": OFF, "switch.d": OFF}
    assert _scene_calls(fake_ha.calls) == [SUNNY]


@pytest.mark.usefixtures("quick_checks")
@pytest.mark.parametrize("unnamed", ["default", None])
async def test_a_day_with_its_own_chapters_says_for_itself(engine, fake_ha, unnamed):
    """A day with its own chapters keeps its own say on the lamps, whatever its template says: "default" (with a pick)
    lays its chapters' looks over the default; none (as a day detached before this release has) leaves them."""
    _grounds(engine, fake_ha)
    _lamps(engine, "evening", "day_sunny", {"light.a": 40})
    _lamps(engine, "night", "day_cloudy", {"light.b": 20})
    _def(engine)
    template_says = "leave" if unnamed == "default" else "default"  # the template says the other thing
    _tmpl(engine, _ch("evening", clock("18:00"), "day_cloudy"), default="night", unnamed_lamps=template_says)
    _plan(engine, D, chapters=[_ch("evening", clock("18:00"), "day_sunny")], default_chapter="night", unnamed_lamps=unnamed)
    await _tick(engine, at(19, 0))
    await engine.lamps.settle()
    assert _chapter(engine) == "evening" and engine.look_on.record["scenes"] == ["day_sunny"]  # (the day's own chapter)
    if unnamed == "default":
        assert engine.lamps.targets == {"light.a": _at(40), "light.b": _at(20), "light.c": OFF, "switch.d": OFF}
    else:
        assert engine.lamps.targets == {"light.a": _at(40)}
        assert not _to(fake_ha, "light.b") and not _to(fake_ha, "switch.d")


@pytest.mark.usefixtures("quick_checks")
async def test_the_away_template_says_on_away_lights(engine, fake_ha):
    """On away lights the Away template's chapters run, and it is the Away template that says: it takes the default (its
    own, Away glow), while the day's template leaves them."""
    _grounds(engine, fake_ha)
    _away_setup(engine, fake_ha)
    _lamps(engine, "away_up", "away_day", {"light.a": 40})
    _lamps(engine, "glow", "away_night", {"light.b": 20})
    away = engine.store.get(KIND_TEMPLATE, "away")
    away["default_chapter"], away["unnamed_lamps"] = "away_glow", "default"
    engine.store.put(KIND_TEMPLATE, "away", away)
    _def(engine, "away_glow", "Away glow", "away_night")
    await engine.tick()
    await engine.lamps.settle()
    assert engine.last_status.away["state"] == "away" and engine.look_on.record["chapter_id"] == "away_day"
    assert engine.lamps.targets == {"light.a": _at(40), "light.b": _at(20), "light.c": OFF, "switch.d": OFF}
    assert AWAY_NIGHT not in fake_ha.calls  # the default's keypad scene: not pressed


@pytest.mark.usefixtures("quick_checks")
async def test_a_look_forced_for_the_day_is_the_chapters_alone(engine, fake_ha):
    """The day forces Evening's "dim" look. The default beneath it has a look with that key too, but its look is chosen
    as its own: the day's forced look is the chapter's, not the default's."""
    _grounds(engine, fake_ha)
    engine.store.put(KIND_SCENE, "lamps_dim", CadenceScene(id="lamps_dim", name="Lamps dim").model_dump())
    _lamps(engine, "evening", "day_sunny", {"light.a": 40})
    _lamps(engine, "evening_dim", "evening_dark", {"light.a": 10})
    _lamps(engine, "night", "day_cloudy", {"light.b": 20})
    _lamps(engine, "night_dim", "lamps_dim", {"light.b": 5})
    _def(engine, variants=[Variant(key="dim", label="Dim", scene_ids=["lamps_dim"]), Variant(key="on", label="On", scene_ids=["day_cloudy"])])
    looks = [Variant(key="on", label="On", scene_ids=["day_sunny"]), Variant(key="dim", label="Dim", scene_ids=["evening_dark"])]
    _tmpl(engine, _ch("evening", clock("18:00"), variants=looks), unnamed_lamps="default")
    _plan(engine, D, chapter_overrides=[ChapterOverride(chapter_id="evening", variant_key="dim")])
    calls = await _tick(engine, at(19, 0))
    await engine.lamps.settle()
    assert engine.last_status.variant["key"] == "dim" and _scene_calls(calls) == [EVENING]  # the chapter's forced look
    assert engine.lamps.targets == {"light.a": _at(10), "light.b": _at(20), "light.c": OFF, "switch.d": OFF}  # its own "on"


# ------------------------------------------------------------------------------- lamps beneath: no default, as before


async def _lamps_day(tmp_path, name: str, unnamed: str, default: str | None) -> list[dict]:
    """A day and the morning after of a template that picks no default (or one that cannot be read), with lamps: a look
    that follows the sky and changes with it, a look with no lamps, a lamp changed by hand and one left alone, lamps no
    look names, a look applied by hand and a night that ends the next morning. Ticks every half hour from 06:00 to 08:00
    the next day. What each step leaves: the lamp calls, the lamp runner's targets, its marks and `applied`."""
    hands.forget_own()
    eng, ha, _ = ends._fresh(tmp_path, name)
    s = eng.settings()
    s.sky.smooth_minutes, s.sky.min_stay_minutes = 0, 0
    eng.save_settings(s)
    _grounds(eng, ha)
    _lamps(eng, "bright", "day_sunny", {"light.a": 40, "light.b": 40})
    _lamps(eng, "dull", "day_cloudy", {"light.b": 10})
    _lamps(eng, "late", "evening_dark", {"light.a": 20, "switch.d": 100})
    sky = [
        Variant(key="sunny", label="Sunny", when=VariantCondition(sky=["sunny"]), scene_ids=["day_sunny"]),
        Variant(key="cloudy", label="Cloudy", scene_ids=["day_cloudy"]),
    ]
    noon = _ch("noon", clock("12:00"), "no_such_scene")  # a look with no lamps (and no scene)
    chapters = [_ch("morning", clock("07:00"), variants=sky), noon, _ch("evening", clock("18:00"), "evening_dark")]
    _tmpl(eng, *chapters, default=default, unnamed_lamps=unnamed)
    out = []
    when = at(6, 0)
    while when <= at(8, 0, day=23):
        hhmm = when.strftime("%d %H:%M")
        _freeze(eng, when)
        if hhmm == "22 09:00":
            await ha.fire("light.a", "on", **ha.lamps["light.a"], brightness=200, **CT)  # left alone for the night
            await ha.fire("light.c", "on", **ha.lamps["light.c"], brightness=128, **CT)  # named by no look
        elif hhmm == "22 10:00":
            ha.set("sensor.lux", "100", device_class="illuminance")
        elif hhmm == "22 14:00":
            assert await eng.by_request.look("morning", "sunny")
            await eng.lamps.settle()
        n = len(ha.calls)
        await eng.tick()
        await eng.lamps.settle()
        out.append(
            {
                "at": hhmm,
                "lamp_calls": [c for c in ha.calls[n:] if c[0] in ("light", "switch")],
                "targets": dict(eng.lamps.targets),
                "left": dict(eng.lamps.left),
                "by_hand": set(eng.lamps.by_hand),
                "applied": copy.deepcopy(eng.look_on.record),
            }
        )
        when += timedelta(minutes=30)
    await eng.stop()
    return out


@pytest.mark.usefixtures("quick_checks")
@pytest.mark.parametrize(("unnamed", "default"), [("leave", None), ("default", None), ("leave", "gone"), ("default", "gone")])
async def test_a_template_with_no_default_sends_its_lamps_as_before(tmp_path, monkeypatch, unnamed, default):
    """What this proves: for a template with no default that can be read, whatever it says of the lamps a look does not
    name, every look's lamp targets and every call the lamp runner makes are the same, step by step, as with the new
    step forced off (the targets of the look's own lamp scenes, as in 0.22.0); and each look's targets are exactly those."""
    with monkeypatch.context() as off:
        off.setattr(LookLamps, "for_look", lambda self, run, chosen, ctx, t: self.targets(chosen))
        before = await _lamps_day(tmp_path, "off", unnamed, default)
    looked: list[tuple] = []
    look = LookLamps.for_look

    def spied(self, run, chosen, ctx, t):
        got = look(self, run, chosen, ctx, t)
        looked.append((got, self.targets(chosen)))
        return got

    monkeypatch.setattr(LookLamps, "for_look", spied)
    now = await _lamps_day(tmp_path, "on", unnamed, default)
    assert now == before
    assert len(looked) >= 5 and all(got == own for got, own in looked)
    assert any(t["lamp_calls"] for t in now) and any(t["left"] for t in now)  # (lamps were sent, and one left alone)
    assert not any("light.c" in c[2]["entity_id"] for t in now for c in t["lamp_calls"])  # named by no look: never sent


# ----------------------------------------------------------------------------------------------- what people and cards see

# What 0.22.0 posts, key for key and in order. A day with no default and no ends must post exactly these.
MAIN_STATUS_KEYS = (
    "friendly_name", "icon", "version", "date", "timezone", "dry_run", "ha_connected",
    "template", "template_kind",
    "template_reason", "chapter", "variant", "scenes", "next", "hold", "chapter_hold", "carry_over", "sky", "sky_mode",
    "sky_sensor", "weather", "motion", "presence", "away", "occupied", "occupied_reason", "asleep", "sunrise", "sunset",
    "timeline", "show", "template_id", "templates", "day_detached", "last_command", "events", "events_dropped",
    "transition", "tomorrow",
)  # fmt: skip
MAIN_ROW_KEYS = ("id", "name", "color", "kind", "start", "nominal", "pending", "latest", "enabled", "fade", "held_by", "forced", "variants", "music")
MAIN_CHAPTER_ENTITY_KEYS = (
    "friendly_name", "icon", "chapter_id", "color", "since", "variant", "next", "next_at", "template", "template_id",
)  # fmt: skip
MAIN_TOMORROW_KEYS = ("date", "template", "template_id", "template_kind", "pending", "away", "chapters")
MAIN_TOMORROW_ROW_KEYS = ("id", "name", "color", "kind", "nominal", "latest", "fade")
NIGHT = {"id": "night", "name": "Night", "color": "#223344"}
GLOW = {"id": "glow", "name": "Glow", "color": "#223344"}
DAY4 = "2026-09-25"
DAY5 = "2026-09-26"


def _posted(fake_ha, entity_id: str) -> tuple[str, dict]:
    _, state, attrs = next(p for p in reversed(fake_ha.posted) if p[0] == entity_id)
    return state, attrs


async def test_the_status_entity_names_what_is_beneath(engine, fake_ha):
    _configure(engine, fake_ha)
    _def(engine)
    fake_ha.set("binary_sensor.door", "on")
    evening = _ch("evening", clock("18:00"), "evening_dark", end=DOOR.model_copy(update={"earliest": "21:00"}))
    _tmpl(engine, _ch("morning", clock("07:00"), "evening_dark"), _ch("day", clock("08:00"), end=clock("12:00")), evening)
    await _tick(engine, at(9, 0))
    await _settle()
    _, attrs = _posted(fake_ha, STATUS_ENTITY)
    assert attrs["beneath"] == NIGHT
    assert [k for k in attrs if k not in MAIN_STATUS_KEYS] == ["beneath"]  # nothing else is new, nothing renamed
    rows = {r["id"]: r for r in attrs["timeline"]}
    assert (rows["day"]["end"], rows["day"]["end_pending"]) == (at(12, 0).isoformat(), False)
    assert (rows["evening"]["end"], rows["evening"]["end_pending"]) == (None, True)
    assert tuple(rows["morning"]) == MAIN_ROW_KEYS  # a row with no end is posted as it was
    assert set(attrs["chapter"]) == {"id", "name", "color", "start", "kind"}
    assert attrs["next"] == {"id": "default:night", "name": "Night", "at": at(12, 0).isoformat(), "pending": False}
    # The pages' status: the running chapter's end, only for a chapter that has one.
    assert (engine.last_status.chapter["end"], engine.last_status.chapter["end_pending"]) == (at(12, 0).isoformat(), False)
    await _tick(engine, at(12, 5))
    assert _chapter(engine) == "default:night" and set(engine.last_status.chapter) == CHAPTER_KEYS | {"beneath"}
    await _tick(engine, at(18, 30))
    assert (engine.last_status.chapter["end"], engine.last_status.chapter["end_pending"]) == (None, True)
    # The default's chapter is gone: no default, and no key at all.
    engine.store.delete(KIND_CHAPTER, "night")
    await _tick(engine, at(18, 45))
    await _settle()
    _, attrs = _posted(fake_ha, STATUS_ENTITY)
    assert "beneath" not in attrs and engine.last_status.beneath is None


async def test_next_after_a_waiting_end_is_shown_as_a_waiting_start(engine, fake_ha):
    """The default after a waiting end is next as a chapter waiting for its start is: from the end's earliest (the chapter's
    start when it has none), and pending, on the status and on both entities. After a fixed end it is not pending: the
    entities' `pending` is always true or false."""
    _configure(engine, fake_ha)
    _def(engine)
    fake_ha.set("binary_sensor.door", "on")
    evening = _ch("evening", clock("18:00"), "evening_dark")
    _tmpl(engine, _ch("day", clock("08:00"), end=DOOR.model_copy(update={"earliest": "10:00"})), evening)
    await _tick(engine, at(9, 0))
    await _settle()
    at10 = at(10, 0).isoformat()
    waiting = {"id": "default:night", "name": "Night", "at": at10, "kind": "sensor", "beneath": True, "pending_condition": True}
    assert engine.last_status.next_chapter == waiting
    assert _posted(fake_ha, STATUS_ENTITY)[1]["next"] == {"id": "default:night", "name": "Night", "at": at10, "pending": True}
    _, chapter = _posted(fake_ha, CHAPTER_ENTITY)
    assert (chapter["next"], chapter["next_at"]) == ("Night", at10)
    await _tick(engine, at(10, 30))  # armed, the door still open: as an armed start, its earliest
    assert engine.last_status.next_chapter["at"] == at10 and engine.last_status.next_chapter["pending_condition"] is True
    _tmpl(engine, _ch("day", clock("08:00"), end=clock("12:00")), evening)
    await _tick(engine, at(10, 45))
    await _settle()
    assert _posted(fake_ha, STATUS_ENTITY)[1]["next"] == {"id": "default:night", "name": "Night", "at": at(12, 0).isoformat(), "pending": False}


async def test_the_chapter_entity_reads_the_defaults_name(engine, fake_ha):
    _configure(engine, fake_ha)
    _def(engine)
    _tmpl(engine, _ch("day", clock("08:00"), end=clock("12:00")), _ch("evening", clock("18:00"), "evening_dark"))
    await _tick(engine, at(12, 5))
    await _settle()
    state, attrs = _posted(fake_ha, CHAPTER_ENTITY)
    assert state == "Night"
    assert (attrs["chapter_id"], attrs["color"], attrs["since"], attrs["beneath"]) == ("default:night", "#223344", at(12, 0).isoformat(), True)
    assert (attrs["next"], attrs["next_at"]) == ("Evening", at(18, 0).isoformat())
    assert tuple(attrs) == (*MAIN_CHAPTER_ENTITY_KEYS, "beneath")
    state, status = _posted(fake_ha, STATUS_ENTITY)
    assert state == "running" and (status["chapter"]["id"], status["chapter"]["name"]) == ("default:night", "Night")
    assert EVENING in await _tick(engine, at(18, 0))
    await _settle()
    state, attrs = _posted(fake_ha, CHAPTER_ENTITY)
    assert state == "Evening" and tuple(attrs) == MAIN_CHAPTER_ENTITY_KEYS


async def test_a_one_storyline_site_with_no_default_publishes_as_before(engine, fake_ha):
    """The starter's day, which has no default and no ends, across a whole day, a manual hold and the next morning: every
    entity posted has exactly the keys 0.22.0 posts, in its order, and no row carries an end."""
    _configure(engine, fake_ha)
    when = at(0, 0)
    while when <= at(2, 0, day=23):
        if when == at(9, 30):
            _freeze(engine, when)
            engine.hold.begin("The lights were changed by hand")
        if when == at(11, 0):
            engine.hold.release()
        await _tick(engine, when)
        await _settle()
        st = engine.last_status
        assert st.beneath is None and all(r.end is None and not r.end_pending for r in st.timeline), when
        assert st.chapter is None or set(st.chapter) == CHAPTER_KEYS, when
        state, attrs = _posted(fake_ha, STATUS_ENTITY)
        assert tuple(attrs) == MAIN_STATUS_KEYS, when
        assert all(tuple(r)[: len(MAIN_ROW_KEYS)] == MAIN_ROW_KEYS and set(r) <= {*MAIN_ROW_KEYS, "music_name"} for r in attrs["timeline"])
        assert attrs["chapter"] is None or tuple(attrs["chapter"]) == ("id", "name", "color", "start", "kind"), when
        assert attrs["next"] is None or tuple(attrs["next"]) == ("id", "name", "at", "pending"), when
        assert tuple(attrs["tomorrow"]) == MAIN_TOMORROW_KEYS and all(tuple(r) == MAIN_TOMORROW_ROW_KEYS for r in attrs["tomorrow"]["chapters"])
        _, chapter = _posted(fake_ha, CHAPTER_ENTITY)
        assert tuple(chapter) == MAIN_CHAPTER_ENTITY_KEYS, when
        assert engine.hold.chapter_end is None, when
        when += timedelta(minutes=30)
    assert engine.hold.until is None or not engine.hold.active


async def test_each_storylines_status_entity_names_its_own_default(engine, store, fake_ha, tmp_path):
    from .test_storylines import _storyline

    _configure(engine, fake_ha)
    _def(engine, "glow", "Glow", "day_cloudy")
    _tmpl(engine, _ch("day", clock("08:00"), end=clock("12:00")), default="glow")
    ext = _storyline(store, fake_ha, tmp_path)  # its day picks no default
    for eng in (engine, ext):
        _freeze(eng, at(12, 5))
        await eng.tick()
    await _settle()
    assert _posted(fake_ha, STATUS_ENTITY)[1]["beneath"] == GLOW
    state, attrs = _posted(fake_ha, CHAPTER_ENTITY)
    assert state == "Glow" and attrs["beneath"] is True
    assert "beneath" not in _posted(fake_ha, "sensor.cadence_exterior_status")[1]
    state, attrs = _posted(fake_ha, "sensor.cadence_exterior_chapter")
    assert state == "Night" and "beneath" not in attrs


async def test_tomorrow_on_the_status_names_its_default_and_ends(engine, fake_ha):
    _configure(engine, fake_ha)
    _def(engine, "glow", "Glow", "day_sunny")
    _tmpl(engine, _ch("morning", clock("07:00")), _ch("day", clock("08:00"), end=clock("12:00")), default="glow", tid="other", name="Other")
    _plan(engine, TOMORROW, template_id="other")
    await _tick(engine, at(9, 0))
    await _settle()
    t = engine.last_status.tomorrow
    assert t["beneath"] == GLOW
    rows = {r["id"]: r for r in t["chapters"]}
    assert tuple(rows["morning"]) == MAIN_TOMORROW_ROW_KEYS
    assert (rows["day"]["end"], rows["day"]["end_pending"]) == (at(12, 0, day=23).isoformat(), False)
    assert _posted(fake_ha, STATUS_ENTITY)[1]["tomorrow"] == t
    # A tomorrow whose template picks a chapter that is gone has none, and says nothing (today's tick says it, on the day).
    _tmpl(engine, _ch("morning", clock("07:00")), default="gone", tid="other", name="Other")
    await _tick(engine, at(9, 15))
    assert "beneath" not in engine.last_status.tomorrow and not _logged(engine, "cannot be read")


async def test_the_planners_days_carry_them(engine, fake_ha):
    """Each day's view names its own template's default, or the day's own when it has its own chapters, past days and
    coming ones alike, and its rows carry their ends; the time carried over from the day before ends with that chapter."""
    from datetime import date

    _configure(engine, fake_ha)
    _def(engine)
    _def(engine, "glow", "Glow", "day_sunny")
    _tmpl(engine, _ch("day", clock("08:00"), end=clock("12:00")), _ch("late", clock("23:30"), "evening_dark", end=clock("02:00")))
    _tmpl(engine, _ch("morning", clock("07:00")), default="glow", tid="other", name="Other")
    _tmpl(engine, _ch("morning", clock("07:00")), default="gone", tid="lost", name="Lost")
    _tmpl(engine, _ch("evening", clock("18:00"), "evening_dark", enabled=False), tid="quiet", name="Quiet")
    _tmpl(engine, _ch("morning", clock("07:00")), default=None, tid="plain", name="Plain")
    _plan(engine, YESTERDAY, template_id="plain")
    _plan(engine, TOMORROW, template_id="other")
    _plan(engine, DAY3, chapters=[_ch("own", clock("09:00"), end=clock("10:00"))], default_chapter="glow")
    _plan(engine, DAY4, template_id="lost")
    _plan(engine, DAY5, template_id="quiet")
    await _tick(engine, at(9, 0))
    said = len(engine.events)
    views = {v.date: v for v in await day_views.day_views(engine, date.fromisoformat(YESTERDAY), date.fromisoformat(DAY5))}
    assert views[YESTERDAY].beneath is None  # its own template's, not today's
    assert views[D].beneath == NIGHT
    rows = {r.chapter_id: r for r in views[D].chapters}
    assert (rows["day"].end, rows["day"].end_pending) == (at(12, 0).isoformat(), False)
    assert rows["late"].end == at(2, 0, day=23).isoformat()
    assert views[TOMORROW].beneath == GLOW
    assert views[TOMORROW].carry_over.chapter_id == "late" and views[TOMORROW].carry_over.until == at(2, 0, day=23).isoformat()
    assert views[DAY3].detached and views[DAY3].beneath == GLOW  # the day's own
    assert next(r for r in views[DAY3].chapters if r.chapter_id == "own").end == at(10, 0, day=24).isoformat()
    assert views[DAY4].beneath is None  # a chapter that is gone is no default; nothing is said
    assert views[DAY5].beneath == NIGHT and views[DAY5].carry_over is None  # its default runs all day: nothing carried in
    assert engine.events[said:] == []
    dumped = views[D].model_dump()
    assert dumped["beneath"] == NIGHT and "end" in dumped["chapters"][0]


async def test_next_names_tomorrows_default_for_a_waiting_end_that_can_only_come_after_midnight(engine, fake_ha):
    _configure(engine, fake_ha)
    _def(engine)
    _def(engine, "glow", "Glow", "day_sunny")
    fake_ha.set("binary_sensor.door", "on")
    _tmpl(engine, _ch("morning", clock("07:00"), "evening_dark"), default="glow", tid="other", name="Other")
    _plan(engine, TOMORROW, template_id="other")
    after_midnight = DOOR.model_copy(update={"earliest": "01:00"})  # at or before the chapter's start: the next morning
    _tmpl(engine, _ch("morning", clock("07:00"), "evening_dark"), _ch("late", clock("22:00"), "evening_dark", end=after_midnight))
    await _tick(engine, at(22, 30))
    after = {"id": "default:glow", "name": "Glow", "at": at(1, 0, day=23).isoformat(), "kind": "sensor", "beneath": True, "pending_condition": True}
    assert engine.last_status.next_chapter == after
    # One that can come before midnight: today's default follows it.
    _tmpl(engine, _ch("morning", clock("07:00"), "evening_dark"), _ch("late", clock("22:00"), "evening_dark", end=DOOR))
    await _tick(engine, at(22, 45))
    assert engine.last_status.next_chapter["id"] == "default:night"


async def test_a_hold_begun_just_after_an_end_with_the_default_after_it_names_no_past_time(engine, fake_ha):
    """The last tick named the default (12:00) as next; a change by hand comes at 12:00:03, before the next tick. No time
    already past is named: the hold is "until the next chapter", and the default's takeover on the next tick ends it."""
    _configure(engine, fake_ha)
    _def(engine)
    _tmpl(engine, _ch("day", clock("08:00"), end=clock("12:00")), _ch("evening", clock("18:00"), "evening_dark"))
    await _tick(engine, at(11, 59) + timedelta(seconds=58))
    assert engine.last_status.next_chapter["at"] == at(12, 0).isoformat()
    _freeze(engine, at(12, 0) + timedelta(seconds=3))
    engine.hold.begin("The lights were changed by hand")
    assert engine.hold.active and engine.hold.until is None
    assert _logged(engine, "The lights were changed by hand: holding until the next chapter")
    await _tick(engine, at(12, 0) + timedelta(seconds=10))
    assert _chapter(engine) == "default:night" and not engine.hold.active


async def test_a_look_ahead_to_tomorrows_default_says_nothing(engine, fake_ha):
    """The default runs this evening before a chapter tomorrow; tomorrow's template names a default that cannot be read.
    Looking ahead to it says nothing: it is said once, when tomorrow's own tick finds it."""
    _configure(engine, fake_ha)
    _def(engine)
    _tmpl(engine, _ch("day", clock("08:00"), end=clock("12:00")))
    _tmpl(engine, _ch("day", clock("08:00")), tid="other", name="Other", default="lost")
    _plan(engine, "2026-09-23", template_id="other")
    for when in (at(12, 5), at(20, 0), at(23, 50)):
        await _tick(engine, when)
    assert _chapter(engine) == "default:night" and not _logged(engine, "cannot be read")
    await _tick(engine, at(0, 5, day=23))
    assert len(_logged(engine, "The default chapter of 'Other' cannot be read")) == 1


async def test_next_names_another_default_that_takes_over_at_midnight(engine, fake_ha):
    """While the default runs and tomorrow's template picks another, that one takes over at 00:00: it is next, a hold is
    announced until then, and the sky is quiet before it as before a chapter."""
    from .test_sky_engine import quick

    _configure(engine, fake_ha)
    quick(engine)
    sky = [
        Variant(key="sunny", label="Sunny", when=VariantCondition(sky=["sunny"]), scene_ids=["day_sunny"]),
        Variant(key="cloudy", label="Cloudy", scene_ids=["day_cloudy"]),
    ]
    _def(engine, variants=sky)
    _def(engine, "glow", "Glow", "evening_dark")
    _tmpl(engine, _ch("morning", clock("07:00"), "evening_dark"), _ch("evening", clock("18:00"), "evening_dark", end=clock("23:00")))
    _tmpl(engine, _ch("morning", clock("07:00"), "evening_dark"), default="glow", tid="other", name="Other")
    assert SUNNY in await _tick(engine, at(23, 5))
    assert engine.last_status.next_chapter["id"] == "morning"  # tomorrow picks the same default: one run
    fake_ha.set("sensor.lux", "100")
    assert await _tick(engine, at(23, 15)) == [CLOUDY]  # the sky moves the default's look, far from 07:00
    fake_ha.set("sensor.lux", "5000")
    assert await _tick(engine, at(23, 20)) == [SUNNY]
    _plan(engine, TOMORROW, template_id="other")
    await _tick(engine, at(23, 25))
    midnight = at(0, 0, day=23).isoformat()
    assert engine.last_status.next_chapter == {"id": "default:glow", "name": "Glow", "at": midnight, "kind": "clock", "beneath": True}
    _freeze(engine, at(23, 30))
    engine.hold.begin("The lights were changed by hand")
    assert engine.hold.until == midnight
    engine.hold.release()
    fake_ha.set("sensor.lux", "100")
    assert await _tick(engine, at(23, 40)) == []  # twenty minutes before the other default
    assert engine.last_status.sky["held"] == "chapter_end"
    assert EVENING in await _tick(engine, at(0, 5, day=23))
    assert _chapter(engine) == "default:glow"


async def test_a_default_over_two_midnights_started_when_it_took_over(engine, fake_ha, store, tmp_path):
    """The default takes over at 23:00 and runs through two midnights (the days after run it all day): it started at 23:00,
    not at 00:00 of its first day. A restart forgets when, and it reads 00:00 of that day (known and accepted)."""
    await _evening_then_night(engine, fake_ha)
    _tmpl(engine, tid="allnight", name="All night")  # no chapters: the default all day
    _plan(engine, TOMORROW, template_id="allnight")
    _plan(engine, DAY3, template_id="allnight")
    for when in (at(1, 0, day=23), at(12, 0, day=23), at(1, 0, day=24), at(12, 0, day=24)):
        assert await _tick(engine, when) == [], when
        assert _chapter(engine) == "default:night" and engine.last_status.chapter["start"] == at(23, 0).isoformat(), when
    assert engine.look_on.record["date"] == D
    await engine.stop()
    again = make_engine(store, fake_ha, tmp_path)
    assert await _tick(again, at(12, 5, day=24)) == []
    assert again.last_status.chapter["start"] == at(0, 0).isoformat()
