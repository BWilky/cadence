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
from cadence.engine import hands
from cadence.engine.engine import KIND_PLAN, KIND_TEMPLATE, Engine
from cadence.engine.lamp_runner import LampRunner
from cadence.models import ChapterDef, ChapterHold, ChapterStart, DayPlan, PresenceConfig, Template, Variant, VariantCondition

from . import test_chapter_ends as ends
from .conftest import make_engine
from .test_away import AWAY_DAY, AWAY_NIGHT
from .test_away import _setup as _away_setup
from .test_chapter_ends import CLOUDY, EVENING, SUNNY, D, _ch, _chapter, _journal, _logged, _tick, at, clock
from .test_engine import _configure, _freeze
from .test_lamps_engine import CT
from .test_lamps_left import _door, _lamp_calls
from .test_presence import FADE_OFF, SENSOR, _block
from .test_presence import _setup as _presence_setup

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


async def test_a_template_with_no_default_is_as_before(tmp_path, monkeypatch):
    """What this proves: for a template whose chapters have ends and that picks no default, the step is entered (it has
    ends) and the default's part of it finds nothing on every tick, and the day runs the same, tick by tick, with that part
    forced off, in everything it sends, says, records and saves (the ends' own comparison, `test_chapter_ends`, with
    ends in the template). The lines a template with neither runs are guarded by the ends' comparison, which still finds
    the step never entered."""
    monkeypatch.setattr(ends, "_late_day", _ends_day)
    read = Engine._default_for
    step = Engine._beneath_step
    found: list = []
    entered: list = []

    def reading(self, *args):
        found.append(read(self, *args))
        return found[-1]

    def stepping(self, *args):
        entered.append(step(self, *args))
        return entered[-1]

    with monkeypatch.context() as off:
        off.setattr(Engine, "_default_for", lambda self, tmpl, plan: None)  # the default's part forced off
        off.setattr(Engine, "_picks_default", lambda self, day: False)
        before = await ends._whole_day(tmp_path, "off", late=True)
    monkeypatch.setattr(Engine, "_default_for", reading)
    monkeypatch.setattr(Engine, "_beneath_step", stepping)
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
    assert (engine.applied["chapter_id"], engine.applied["date"]) == ("default:night", D)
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
    engine._begin_hold("The lights were changed by hand")
    calls = await _tick(engine, at(12, 5))
    assert ("lutron_scene_fade", "fade_to_scene", None, {"scene": "scene.day_cloudy", "duration": 600}) in calls  # its own fade
    assert not engine.hold.active and [e["why"] for e in _journal(engine, "hold_released")] == ["chapter"]
    event = _journal(engine, "chapter")[-1]
    assert (event["id"], event["name"], event["color"]) == ("default:night", "Night", "#223344")
    assert _logged(engine, "Entering 'Night'")
    assert engine.last_status.chapter["start"] == at(12, 0).isoformat()
    assert (engine.applied["chapter_id"], engine.applied["date"]) == ("default:night", D)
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
    assert (engine.applied["chapter_id"], engine.applied["variant_key"]) == ("default:night", "busy")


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
    applied = copy.deepcopy(engine.applied)
    assert applied["date"] == D
    said = len(engine.events)
    when = at(23, 50)
    while when <= at(0, 10, day=23):
        if when == at(23, 55):
            _freeze(engine, when)
            engine._begin_hold("The lights were changed by hand")
            engine._chapter_restores = 2
        assert await _tick(engine, when) == [], when
        assert _chapter(engine) == "default:night" and engine.last_status.chapter["start"] == at(23, 0).isoformat()
        assert engine.hold.active == (when >= at(23, 55)), when
        when += timedelta(minutes=5)
    await engine.lamps.settle()
    assert engine.applied == applied  # its date is still the date it took over on
    assert engine._chapter_restores == 2  # the same chapter run: the put-back count goes on
    assert set(engine.lamps.left) == {"light.a"}  # still left alone: the night did not end at midnight
    assert not [e for e in engine.journal.events if e["type"] in ("chapter", "hold_released", "applied", "variant")]
    assert not [e for e in engine.events[said:] if e.get("type") == "log" and e["entry"]["kind"] == "chapter"]
    # A look change of the default after midnight: the same run, under the date it took over on.
    engine.release_hold()
    _freeze(engine, at(0, 15, day=23))
    await fake_ha.fire("binary_sensor.hall", "on")
    assert _scene_calls(await _tick(engine, at(0, 15, day=23))) == [SUNNY]
    await engine.lamps.settle()
    assert (engine.applied["chapter_id"], engine.applied["variant_key"], engine.applied["date"]) == ("default:night", "busy", D)
    assert engine.last_status.chapter["start"] == at(23, 0).isoformat()
    assert not _journal(engine, "chapter") and set(engine.lamps.left) == {"light.a"}


async def test_another_default_takes_over_at_midnight(engine, fake_ha):
    await _evening_then_night(engine, fake_ha)
    _def(engine, "glow", "Glow", "day_sunny")
    _tmpl(engine, _ch("morning", clock("07:00"), "evening_dark"), default="glow", tid="other", name="Other")
    _plan(engine, TOMORROW, template_id="other")
    _freeze(engine, at(23, 55))
    engine._begin_hold("The lights were changed by hand")
    calls = await _tick(engine, at(0, 5, day=23))
    assert SUNNY in calls
    assert _chapter(engine) == "default:glow" and engine.last_status.chapter["start"] == at(0, 0, day=23).isoformat()
    assert (engine.applied["chapter_id"], engine.applied["date"]) == ("default:glow", TOMORROW)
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
    assert "plain" not in engine.template_runs  # yesterday's default: today's template has not run yet
    assert EVENING in await _tick(engine, at(7, 0, day=23))
    assert _chapter(engine) == "morning" and "plain" in engine.template_runs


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
    assert engine.applied["chapter_id"] == "default:night"  # the building is left as it is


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
    assert engine.last_status.away["state"] == "away" and engine.applied["chapter_id"] == "away_day"
    calls = await _tick(engine, at(12, 5))
    assert AWAY_NIGHT in calls and CLOUDY not in calls and AWAY_DAY not in calls
    assert _chapter(engine) == "default:away_glow"
    assert engine.last_status.beneath == {"id": "away_glow", "name": "Away glow", "color": "#223344"}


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
    assert await engine.manual_apply(None, "bright")  # no chapter named: the one running, the default
    assert SUNNY in fake_ha.calls
    assert (engine.applied["chapter_id"], engine.applied["variant_key"], engine.applied["date"]) == ("default:night", "bright", D)
    assert _journal(engine, "applied")[-1]["name"] == "Night"
    assert await _tick(engine, at(12, 15)) == []  # the look picked by hand stays, as on any chapter that keeps its look
    assert await engine.manual_apply("default:night", "on")
    assert CLOUDY in fake_ha.calls
    assert EVENING in await _tick(engine, at(18, 0))
    assert not await engine.manual_apply("default:night", None)  # not started by hand while a chapter runs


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
    assert engine._hold_chapter.id == "default:night"
    await fake_ha.fire("switch.led_day_cloudy", "on")  # its look's LED lights as expected
    for k in list(engine.expected_leds):
        engine.expected_leds[k] = (engine.expected_leds[k][0], time.time() - 1)
    await fake_ha.fire("switch.led_day_cloudy", "off")  # someone changed the lights
    assert not engine.hold.active  # "carry on": no hold (a chapter that holds would hold here, at once)
    await asyncio.sleep(0.2)
    assert engine.hand_change["outcome"] == "carry_on" and not engine.hold.active


async def test_a_pickup_and_the_fade_off_under_the_default_are_a_chapters(engine, fake_ha):
    _presence_setup(engine, fake_ha, at(9, 0))  # empty: the off scene's LED on, nobody on the sensor
    fake_ha.lutron_scenes["scene.evening"] = ["light.bar"]
    _def(engine)
    chapters = [_ch("day", clock("08:00"), "evening_dark", end=clock("12:00")), _ch("evening", clock("18:00"), "evening_dark")]
    _tmpl(engine, *chapters, presence=PresenceConfig(**_block()))
    assert await _tick(engine, at(12, 5)) == []  # nothing is sent to an empty building
    assert engine.applied["chapter_id"] == "default:night" and engine.applied["noted"]
    _freeze(engine, at(12, 6))
    await fake_ha.fire(SENSOR, "on")
    calls = await _tick(engine, at(12, 6))
    assert _scene_calls(calls) == [CLOUDY]  # at once, pressed, not faded
    assert _logged(engine, "In use (") and engine.presence.state == "in_use"
    engine.exec.forget_lutron_fades()
    fake_ha.set("switch.led_all_off", "off")  # the lights are on
    await fake_ha.fire(SENSOR, "off")
    fake_ha.calls.clear()
    calls = await _tick(engine, at(13, 10))  # quiet for longer than the hour's time
    assert engine.presence.state == "fading_off" and FADE_OFF in calls


async def test_a_restart_under_the_default_sends_nothing(engine, fake_ha, store, tmp_path):
    await _evening_then_night(engine, fake_ha)
    _freeze(engine, at(23, 10))
    engine._begin_hold("The lights were changed by hand")
    await engine.stop()
    again = make_engine(store, fake_ha, tmp_path)
    assert await _tick(again, at(23, 20)) == []
    assert await _tick(again, at(0, 5, day=23)) == []  # and across midnight
    assert _chapter(again) == "default:night" and again.hold.active
    assert (again.applied["chapter_id"], again.applied["date"]) == ("default:night", D)


async def test_next_names_the_default_at_the_end(engine, fake_ha):
    _configure(engine, fake_ha)
    _def(engine)
    _tmpl(engine, _ch("day", clock("08:00"), end=clock("12:00")), _ch("evening", clock("18:00"), "evening_dark"))
    await _tick(engine, at(9, 0))
    nxt = {"id": "default:night", "name": "Night", "at": at(12, 0).isoformat(), "kind": "clock", "beneath": True}
    assert engine.last_status.next_chapter == nxt
    _freeze(engine, at(9, 30))
    engine._begin_hold("The lights were changed by hand")
    assert engine.hold.until == at(12, 0).isoformat()  # held until the end, where the hold is released
    engine.release_hold()
    # A waiting end: when it comes is not known.
    fake_ha.set("binary_sensor.door", "on")
    _tmpl(engine, _ch("day", clock("08:00"), end=DOOR), _ch("evening", clock("18:00"), "evening_dark"))
    await _tick(engine, at(9, 45))
    assert engine.last_status.next_chapter == {**nxt, "at": None, "kind": "sensor"}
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
    assert engine.ended == {f"{D}|late": at(22, 40).isoformat(), f"{D}|wind": at(22, 40).isoformat()}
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
    engine._begin_hold("The lights were changed by hand")
    said = len(_journal(engine, "chapter"))
    assert CLOUDY in await _tick(engine, at(0, 5, day=24))
    assert _chapter(engine) == "default:night" and engine.last_status.chapter["start"] == at(0, 0, day=24).isoformat()
    assert (engine.applied["chapter_id"], engine.applied["date"]) == ("default:night", DAY3)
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
    assert engine.presence.state in ("empty", "fading_off")
    assert (engine.applied["chapter_id"], bool(engine.applied.get("noted"))) == ("afternoon", True)
    assert len(ended) == 2 and engine.lamps.left == {}  # at the change, the look only noted
    fake_ha.calls.clear()
    _freeze(engine, at(17, 0))
    await fake_ha.fire(SENSOR, "on")
    calls = await _tick(engine, at(17, 0))
    await engine.lamps.settle()
    assert EVENING in calls and engine.presence.state == "in_use"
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
        assert _chapter(engine) == "default:night" and engine.applied["chapter_id"] == "day"
    assert len(ended) == 1
    fake_ha.connected.set()
    assert CLOUDY in await _tick(engine, at(12, 20))
    assert engine.applied["chapter_id"] == "default:night" and len(ended) == 1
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
    assert await engine.manual_apply("day", None)
    await engine.lamps.settle()
    assert engine.applied["chapter_id"] == "day"
    assert CLOUDY in await _tick(engine, at(15, 6))  # back to the default's look
    await engine.lamps.settle()
    assert _chapter(engine) == "default:night" and engine.applied["chapter_id"] == "default:night"
    assert ended == [] and set(engine.lamps.left) == {"light.a"}
    assert not _lamp_calls(fake_ha, "light.a") and fake_ha.attr("light.a", "brightness") == 200


async def test_a_chapter_applied_by_hand_under_the_default_still_ends_the_night_when_it_starts(engine, fake_ha):
    """The mirror: Afternoon's look applied by hand while the default runs ends no night; Afternoon starting at 16:30 on
    the schedule does, once, and its look takes the lamp."""
    ended = await _left_under_the_default(engine, fake_ha)
    _freeze(engine, at(15, 5))
    assert await engine.manual_apply("afternoon", None)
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
