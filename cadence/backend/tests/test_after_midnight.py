"""A start can be marked "after midnight": the chapter then starts on the day after its template's date, and still belongs to
its own day's night (a *tail*). Last night's chapters, its tails included, run in order until the new date's first own
chapter starts; a tail is dated by its own day. A template that marks nothing runs exactly as before: the tick's new step
is never entered for it."""

from __future__ import annotations

import copy
from datetime import date

import pytest

from cadence.chapters import KIND_CHAPTER
from cadence.engine.engine import KIND_SCENE, KIND_TEMPLATE
from cadence.engine.reporting.publish import CHAPTER_ENTITY, STATUS_ENTITY
from cadence.engine.timetable.timetable import Timetable
from cadence.models import CadenceScene, ChapterDef, ChapterHold, ChapterStart, SceneLink
from cadence.services import day_views
from cadence.store import KIND_RUNTIME

from . import test_chapter_ends as ends
from . import test_engine
from .conftest import make_engine, quick_lamp_checks
from .test_away import AWAY_NIGHT
from .test_away import _setup as _away_setup
from .test_chapter_ends import (
    CLOUDY,
    EVENING,
    SUNNY,
    D,
    _asleep,
    _ch,
    _chapter,
    _fresh,
    _journal,
    _logged,
    _tick,
    at,
    clock,
    first_start,
    utc,
)
from .test_default_chapter import OFF, TOMORROW, _def, _ends_day, _grounds, _lamps, _plan, _tmpl, _to
from .test_engine import _configure, _freeze
from .test_lamps_engine import CT
from .test_publish import _last, _settle

LATE = ("scene", "turn_on", {"entity_id": "scene.late"}, None)
OWL = ("scene", "turn_on", {"entity_id": "scene.owl"}, None)
LATE_FADE = ("lutron_scene_fade", "fade_to_scene", None, {"scene": "scene.late", "duration": 600})
NIGHT_ENDS = "2026-09-23T07:00:00-07:00"  # the new date's first own chapter, Morning


def marked(**kw) -> ChapterStart:
    return ChapterStart(after_midnight=True, **kw)


def _scene(engine, fake_ha, sid: str, entity: str) -> None:
    """A Cadence Scene `sid` whose Home Assistant scene is `scene.<entity>`, with its keypad LED `switch.led_<entity>`."""
    sc = CadenceScene(id=sid, name=sid, ha_scenes=[SceneLink(entity_id=f"scene.{entity}", led_entity=f"switch.led_{entity}")])
    engine.store.put(KIND_SCENE, sid, sc.model_dump())
    fake_ha.set(f"switch.led_{entity}", "off")


def _night(engine, fake_ha, late: ChapterStart | None = None, *extra, default: str | None = None, late_end: ChapterStart | None = None) -> None:
    """The day's template: Morning 07:00 (scene.day_sunny), Dusk 17:00 (scene.evening), Overnight 23:30 (scene.day_cloudy)
    and Late, marked after midnight at 01:00 (scene.late, a 10-minute fade); `late` replaces Late's start."""
    _configure(engine, fake_ha)
    _scene(engine, fake_ha, "late_glow", "late")
    _scene(engine, fake_ha, "owl_glow", "owl")
    late = late or marked(kind="clock", time="01:00")
    _tmpl(
        engine,
        _ch("morning", clock("07:00")),
        _ch("dusk", clock("17:00"), "evening_dark"),
        _ch("overnight", clock("23:30"), "day_cloudy"),
        _ch("late", late, "late_glow", fade_minutes=10, end=late_end),
        *extra,
        default=default,
    )


def _sent(calls: list) -> list:
    return [c for c in calls if c[0] == "scene" or (c[0] == "lutron_scene_fade" and c[1] == "fade_to_scene")]


def _spy(monkeypatch) -> list:
    """Every entry into the tick's step for the night."""
    entered: list = []
    step = Timetable._the_night

    def counted(self, *args, **kwargs):
        entered.append(args[0])
        return step(self, *args, **kwargs)

    monkeypatch.setattr(Timetable, "_the_night", counted)
    return entered


# ----------------------------------------------------------------------------------------------- no mark: as before


def _ends_and_default_day(engine) -> None:
    """The ends' whole-day template (a fixed end, a waiting end, a chapter hold, a chapter carried past midnight that ends
    at 02:00), with a default that takes over after each end. Nothing is marked after midnight."""
    _ends_day(engine)
    _def(engine)
    t = engine.store.get(KIND_TEMPLATE, "standard_day")
    t["default_chapter"] = "night"
    engine.store.put(KIND_TEMPLATE, "standard_day", t)


async def test_a_template_with_no_mark_never_enters_the_new_step(tmp_path, monkeypatch):
    """What this proves: on the seed template (its 00:00 chapter), on a day carried over from yesterday into the morning, and
    on a template with ends and a default, each through a whole day with a sensor start, a manual hold, a restart, a chapter
    hold, midnight and the next morning, the tick never enters the night's step. Were its gate dropped, every tick would."""
    entered = _spy(monkeypatch)
    days = [await ends._whole_day(tmp_path, f"seed{late}", late=late) for late in (False, True)]
    monkeypatch.setattr(ends, "_late_day", _ends_and_default_day)
    days.append(await ends._whole_day(tmp_path, "ends", late=True))
    assert entered == []
    for day in days:
        assert any(t["calls"] for t in day) and any(t["hold"]["active"] for t in day)  # (a day that sent, and held)
    assert any(t["carry_over"] for t in days[1])  # (yesterday's last chapter carried into the morning)
    assert any((t["chapter"] or {}).get("id", "").startswith("default:") for t in days[2])  # (the default ran)


# ----------------------------------------------------------------------------------------------- the night


async def test_overnight_carries_until_the_tail_then_the_tail_runs(engine, fake_ha, monkeypatch):
    entered = _spy(monkeypatch)
    _night(engine, fake_ha)
    fake_ha.lutron_scenes = {"scene.late": ["light.bar"]}
    assert _sent(await _tick(engine, at(23, 35))) == [CLOUDY]
    assert await _tick(engine, at(0, 30, day=23)) == []
    assert _chapter(engine) == "overnight" and engine.last_status.carry_over.chapter_id == "overnight"
    calls = await _tick(engine, at(1, 0, day=23))
    assert _sent(calls) == [LATE_FADE]  # Late's look, once, over its own fade
    assert _chapter(engine) == "late" and engine.look_on.record["chapter_id"] == "late"
    assert [e["id"] for e in _journal(engine, "chapter")][-1] == "late"
    assert engine.day_journal.record.marks["chapter"][:2] == [D, "late"]  # the journal's chapter mark: the tail's own day
    assert await _tick(engine, at(1, 5, day=23)) == []
    assert [e["id"] for e in _journal(engine, "chapter")].count("late") == 1  # (so the next tick records it again not)
    assert await _tick(engine, at(6, 59, day=23)) == []
    assert _chapter(engine) == "late"
    assert _sent(await _tick(engine, at(7, 0, day=23))) == [SUNNY]
    assert _chapter(engine) == "morning" and engine.last_status.carry_over.until == NIGHT_ENDS
    assert entered  # (the night's step ran)


async def test_the_tail_is_dated_by_its_own_day(engine, fake_ha):
    _night(engine, fake_ha)
    await _tick(engine, at(23, 35))
    assert LATE in await _tick(engine, at(1, 0, day=23))
    await _tick(engine, at(1, 5, day=23))
    assert (engine.look_on.record["date"], engine.look_on.record["chapter_id"]) == (D, "late")
    assert engine.look_on.record["music"]["key"] == f"{D}|late"  # its music is its own day's
    assert engine.lamps.night == D  # and so is the lamps' night
    _freeze(engine, at(1, 30, day=23))
    engine.hold.begin("The lights were changed by hand")
    applied = copy.deepcopy(engine.look_on.record)
    for minute in range(105, 3 * 60 + 1, 15):  # 01:45 to 03:00
        assert await _tick(engine, at(minute // 60, minute % 60, day=23)) == []  # not a new chapter on each tick
    assert engine.hold.active  # a manual hold begun at 01:30 is still on at 03:00
    assert engine.look_on.record == applied and engine.look_on.record["date"] == D
    assert not _logged(engine, "released at chapter change")


async def test_the_new_dates_own_chapter_stops_the_night(engine, fake_ha):
    """Late is marked at 08:00 and Morning starts at 07:00: Late never runs, nor is it ever named next. (The day before ran
    a template with no mark: on the first evening only tonight's rows hold one.)"""
    _night(engine, fake_ha, marked(kind="clock", time="08:00"))
    _tmpl(engine, _ch("plain", clock("18:00"), "evening_dark"), tid="plain", name="Plain", default=None)
    _plan(engine, "2026-09-21", template_id="plain")
    sent = await _tick(engine, at(23, 45))
    assert engine.last_status.next_chapter["id"] == "morning"  # not Late at 08:00: Morning comes first
    sent += await _tick(engine, at(6, 0, day=23))
    assert _chapter(engine) == "overnight" and engine.last_status.next_chapter["id"] == "morning"
    assert engine.last_status.carry_over.until == NIGHT_ENDS
    for when in (at(7, 0, day=23), at(8, 0, day=23), at(8, 30, day=23)):
        sent += await _tick(engine, when)
        assert _chapter(engine) == "morning"
    assert LATE not in sent and SUNNY in sent


async def test_a_tie_at_midnight_goes_to_the_new_date(engine, fake_ha):
    """Late is marked at 00:00 and the new date has its own chapter at 00:00, Night: Night runs, Late never does."""
    _night(engine, fake_ha, marked(kind="clock", time="00:00"), _ch("night", clock("00:00"), "day_sunny"))
    await _tick(engine, at(23, 35))
    assert engine.last_status.next_chapter["id"] == "night"
    sent = await _tick(engine, at(0, 0, day=23))
    assert _chapter(engine) == "night" and SUNNY in sent and engine.last_status.carry_over is None
    sent += await _tick(engine, at(0, 30, day=23))
    assert _chapter(engine) == "night" and LATE not in sent


async def test_todays_own_tail_does_not_run_in_todays_small_hours(engine, fake_ha):
    """The first night of the template: the day before ran nothing, so at 01:00 nothing runs; Late is tonight's, and runs
    at 01:00 tomorrow."""
    _night(engine, fake_ha)
    _plan(engine, "2026-09-21", chapters=[])  # the day before runs nothing
    sent = []
    for when in (at(0, 30), at(1, 0), at(1, 30)):
        sent += await _tick(engine, when)
        assert _chapter(engine) is None and engine.last_status.next_chapter["id"] == "morning"
    assert sent == [] and engine.look_on.record is None
    assert "late" not in [r.chapter_id for r in engine.last_status.timeline]  # (tonight's, it starts tomorrow)
    assert "late" not in [c["id"] for c in engine.last_status.tomorrow["chapters"]]
    await _tick(engine, at(23, 35))
    assert LATE in await _tick(engine, at(1, 0, day=23))


@pytest.mark.parametrize("asleep_at", [(2, 0), None])
async def test_a_marked_waiting_start_is_reached_after_midnight(engine, fake_ha, asleep_at):
    """Late waits for the building to be asleep, from 00:30 to 05:00, marked after midnight: it starts when the building is
    asleep (02:00) or at 05:00, remembered under its own day."""
    fake_ha.set("binary_sensor.asleep", "off")
    _night(engine, fake_ha, marked(kind="asleep", earliest="00:30", latest="05:00"))
    _asleep(engine)
    await _tick(engine, at(23, 35))
    for when in (at(0, 30, day=23), at(1, 0, day=23), at(1, 45, day=23)):
        assert await _tick(engine, when) == []
        assert _chapter(engine) == "overnight" and engine.remembered.triggered == {}
    assert engine.last_status.next_chapter["id"] == "late" and engine.last_status.next_chapter["pending_condition"]
    if asleep_at:
        fake_ha.set("binary_sensor.asleep", "on")
        when = at(*asleep_at, day=23)
    else:
        assert await _tick(engine, at(4, 45, day=23)) == []
        when = at(5, 0, day=23)
    assert LATE in await _tick(engine, when)
    assert engine.remembered.triggered == {f"{D}|late": when.isoformat()}
    assert engine.store.get(KIND_RUNTIME, "state")["triggered"] == {f"{D}|late": when.isoformat()}
    assert _logged(engine, "'Late' triggered by asleep" + ("" if asleep_at else " (hard start reached)"))
    assert _chapter(engine) == "late" and engine.look_on.record["date"] == D
    assert SUNNY in await _tick(engine, at(7, 0, day=23))


async def test_an_unmarked_waiting_start_is_not(engine, fake_ha, monkeypatch):
    """Late waits for the building to be asleep from 21:00 to 01:00, unmarked, and no chapter starts at 00:00: as before, it
    is not reached after midnight, even on a night whose step runs (Owl, at 03:00, is marked)."""
    entered = _spy(monkeypatch)
    fake_ha.set("binary_sensor.asleep", "off")
    _night(engine, fake_ha)
    _asleep(engine)
    _tmpl(
        engine,
        _ch("morning", clock("07:00")),
        _ch("dusk", clock("17:00"), "evening_dark"),
        _ch("late", ChapterStart(kind="asleep", earliest="21:00", latest="01:00"), "late_glow"),
        _ch("owl", marked(kind="clock", time="03:00"), "owl_glow"),
        default=None,
    )
    sent = await _tick(engine, at(20, 0)) + await _tick(engine, at(23, 0))
    for when in (at(0, 30, day=23), at(1, 0, day=23), at(1, 30, day=23)):
        if when == at(1, 30, day=23):
            fake_ha.set("binary_sensor.asleep", "on")
        sent += await _tick(engine, when)
        assert _chapter(engine) == "dusk"
    assert engine.remembered.triggered == {} and not _logged(engine, "triggered")
    assert LATE not in sent and EVENING in sent
    assert OWL in await _tick(engine, at(3, 0, day=23))
    assert entered


async def test_no_tail_starts_on_the_utc_tick(store, fake_ha, tmp_path):
    """A first start, with no place saved, at 18:00 in the building: the clock reads 01:00 the next day in UTC, past the
    evening's marked 00:50 start and past the hard start of one marked to wait (00:30 to 00:45). Neither starts, nothing is
    armed or saved; once Home Assistant has said where the building is, Dusk runs."""

    def build(e):
        _scene(e, fake_ha, "late_glow", "late")
        _scene(e, fake_ha, "owl_glow", "owl")
        _tmpl(
            e,
            _ch("morning", clock("07:00")),
            _ch("dusk", clock("17:00"), "evening_dark"),
            _ch("overnight", clock("23:30"), "day_cloudy"),
            _ch("late", marked(kind="asleep", earliest="00:30", latest="00:45"), "late_glow"),
            _ch("owl", marked(kind="clock", time="00:50"), "owl_glow"),
            default=None,
        )

    eng = await first_start(store, fake_ha, tmp_path, build)
    _freeze(eng, utc(at(18, 0)))
    await eng.tick()
    assert _chapter(eng) not in ("late", "owl") and eng.last_status.next_chapter["id"] not in ("late", "owl")
    assert eng.remembered.triggered == {} and not _logged(eng, "triggered")
    assert not (store.get(KIND_RUNTIME, "state") or {}).get("triggered")
    fake_ha.connected.set()
    eng.on_connection(True)
    assert EVENING in await _tick(eng, at(18, 5))
    assert _chapter(eng) == "dusk" and eng.remembered.triggered == {}
    await eng.stop()


async def test_no_tails_hold_is_judged_on_the_utc_tick(store, fake_ha, tmp_path):
    """A first start, with no place saved, at 18:00 in the building (01:00 the next day in UTC). Late, marked at 00:30,
    holds the next chapter back while the lounge is on; the lounge is off. By that clock Late has started, but no tail is
    judged then: its hold is not released, remembered, saved or logged. So on its real night, with the lounge on, it holds
    Owl (00:50) back. (What happens when that hold is released after midnight is the holds' step, not this one's.)"""
    fake_ha.set("binary_sensor.lounge", "off")

    def build(e):
        _scene(e, fake_ha, "late_glow", "late")
        _scene(e, fake_ha, "owl_glow", "owl")
        held = ChapterHold(entity_id="binary_sensor.lounge", latest="03:00")
        _tmpl(
            e,
            _ch("morning", clock("07:00")),
            _ch("dusk", clock("17:00"), "evening_dark"),
            _ch("late", marked(kind="clock", time="00:30"), "late_glow", hold=held),
            _ch("owl", marked(kind="clock", time="00:50"), "owl_glow"),
            default=None,
        )

    eng = await first_start(store, fake_ha, tmp_path, build)
    _freeze(eng, utc(at(18, 0)))
    await eng.tick()
    assert eng.remembered.released == {} and not _logged(eng, "hold released")
    assert not (store.get(KIND_RUNTIME, "state") or {}).get("released")
    fake_ha.connected.set()
    eng.on_connection(True)
    assert EVENING in await _tick(eng, at(18, 5))
    fake_ha.set("binary_sensor.lounge", "on")
    assert LATE in await _tick(eng, at(0, 30, day=23))
    for when in (at(0, 50, day=23), at(1, 30, day=23)):
        assert await _tick(eng, when) == []
        assert _chapter(eng) == "late" and f"{D}|late" not in eng.remembered.released  # Owl held back
    await eng.stop()


async def test_last_nights_waiting_tail_keeps_todays_records(engine, fake_ha):
    """Late waits for the building to be asleep, from 00:30, marked after midnight. When it fires at 02:00 the records are
    pruned as of today, not of last night: a key of today (a hold released, music that failed) is kept."""
    fake_ha.set("binary_sensor.asleep", "off")
    _night(engine, fake_ha, marked(kind="asleep", earliest="00:30", latest="05:00"))
    _asleep(engine)
    await _tick(engine, at(23, 35))
    await _tick(engine, at(0, 40, day=23))
    engine.remembered.released[f"{TOMORROW}|morning"] = at(0, 40, day=23).isoformat()
    engine.chapter_music.failed[f"{TOMORROW}|morning"] = "refused"
    fake_ha.set("binary_sensor.asleep", "on")
    assert LATE in await _tick(engine, at(2, 0, day=23))
    assert engine.remembered.triggered == {f"{D}|late": at(2, 0, day=23).isoformat()}
    assert f"{TOMORROW}|morning" in engine.remembered.released and f"{TOMORROW}|morning" in engine.chapter_music.failed
    assert f"{TOMORROW}|morning" in engine.store.get(KIND_RUNTIME, "state")["released"]


async def test_a_restart_before_and_during_the_tail(engine, fake_ha, store, tmp_path):
    _night(engine, fake_ha)
    await _tick(engine, at(23, 35))
    await engine.stop()
    again = make_engine(store, fake_ha, tmp_path)
    assert await _tick(again, at(0, 30, day=23)) == []
    assert _chapter(again) == "overnight"
    assert LATE in await _tick(again, at(1, 0, day=23))
    fake_ha.set("switch.led_late", "on")  # the look landed
    applied = copy.deepcopy(again.look_on.record)
    await again.stop()
    third = make_engine(store, fake_ha, tmp_path)
    assert await _tick(third, at(1, 30, day=23)) == []
    assert _chapter(third) == "late" and third.look_on.record == applied
    assert "switch.led_late" in third.look_watch.active_leds  # the look on is watched again: it is the one the tick runs
    assert await _tick(third, at(1, 45, day=23)) == [] and third.look_on.record == applied
    await third.stop()


async def test_a_tails_hold_counts_its_hard_end_from_its_own_start(engine, fake_ha):
    """Late (01:00, marked) holds the next chapter back while the lounge is on, until 00:30 at the latest: the 00:30 after
    its own start, the next night's, not the one before it. So Morning waits while the lounge is on, and starts when it
    goes off."""
    _night(engine, fake_ha)
    t = engine.store.get(KIND_TEMPLATE, "standard_day")
    next(c for c in t["chapters"] if c["id"] == "late")["hold"] = ChapterHold(entity_id="binary_sensor.lounge", latest="00:30").model_dump()
    engine.store.put(KIND_TEMPLATE, "standard_day", t)
    fake_ha.set("binary_sensor.lounge", "on")
    await _tick(engine, at(23, 35))
    assert LATE in await _tick(engine, at(1, 0, day=23))
    assert await _tick(engine, at(7, 5, day=23)) == []
    assert _chapter(engine) == "late" and engine.last_status.chapter_hold["until"] == "2026-09-24T00:30:00-07:00"
    fake_ha.set("binary_sensor.lounge", "off")
    assert SUNNY in await _tick(engine, at(7, 30, day=23))
    assert _chapter(engine) == "morning"


@pytest.mark.parametrize("today", ["nothing", "default", "switched off"])
async def test_a_day_that_runs_nothing_carries_no_endless_tail(engine, fake_ha, today):
    """The new date runs a template with no chapter; then one with only a default; then one with a default whose own chapter
    is switched off and whose only chapter switched on is marked after midnight (it starts the day after). Late (01:00, no
    end) is not carried into such a day, Owl (02:00, ending at 04:00) runs to its end; Overnight is not carried either, as
    before. Before Owl the gap is the night's own day's, which picks no default: nothing is current, with Owl next; the
    new date's default (if any) takes over only after Owl's end."""
    _night(engine, fake_ha, None, _ch("owl", marked(kind="clock", time="02:00"), "owl_glow", end=clock("04:00")))
    _def(engine, "glow", "Glow", "evening_dark")
    off = [_ch("rest", clock("09:00"), enabled=False), _ch("wee", marked(kind="clock", time="03:30"), "late_glow")]
    _tmpl(engine, *(off if today == "switched off" else ()), tid="quiet", name="Quiet", default=None if today == "nothing" else "glow")
    _plan(engine, TOMORROW, template_id="quiet")
    under = None if today == "nothing" else "default:glow"
    await _tick(engine, at(23, 35))
    assert engine.last_status.next_chapter["id"] == "owl"  # not Late, which has no end: the new date will not carry it
    sent = await _tick(engine, at(0, 30, day=23))
    assert _chapter(engine) is None and EVENING not in sent  # (the night's own day picks no default: nothing in the gap)
    assert await _tick(engine, at(1, 30, day=23)) == [] and _chapter(engine) is None
    assert engine.last_status.next_chapter["id"] == "owl"
    assert _sent(await _tick(engine, at(2, 30, day=23))) == [OWL]
    assert _chapter(engine) == "owl" and engine.look_on.record["date"] == D
    sent = await _tick(engine, at(4, 30, day=23))
    assert _chapter(engine) == under and (EVENING in sent) == bool(under)
    assert await _tick(engine, at(5, 0, day=23)) == [] and _chapter(engine) == under
    if under:
        assert engine.last_status.chapter["start"] == at(4, 0, day=23).isoformat()  # the default, from Owl's end


async def test_away_lights_win_from_midnight(engine, fake_ha):
    """An away period begins on the new date: from midnight the Away template runs, for last night too, and Late does not."""
    _away_setup(engine, fake_ha, at(23, 35), period=(TOMORROW, "2026-09-30"))
    _night(engine, fake_ha)
    assert CLOUDY in await _tick(engine, at(23, 35))
    sent = await _tick(engine, at(0, 5, day=23))
    assert AWAY_NIGHT in sent and engine.last_status.away["state"] == "away"
    for when in (at(1, 0, day=23), at(1, 30, day=23)):
        sent += await _tick(engine, when)
        assert _chapter(engine) == "away_night"
    assert LATE not in sent


async def test_a_template_change_waits_for_the_first_own_chapter(engine, fake_ha):
    """While last night's Late runs, today's template is changed: nothing is sent until the new template's first chapter."""
    _night(engine, fake_ha)
    _tmpl(engine, _ch("bright", clock("07:00"), "evening_dark"), tid="other", name="Other", default=None)
    await _tick(engine, at(23, 35))
    assert LATE in await _tick(engine, at(1, 0, day=23))
    n = len(fake_ha.calls)
    _freeze(engine, at(1, 30, day=23))
    ok, message = await engine.template_change.ask({"template_id": "other"}, source="the app")
    assert ok and message.endswith("its first chapter has not started yet")
    assert fake_ha.calls[n:] == [] and _chapter(engine) == "late"
    assert await _tick(engine, at(6, 59, day=23)) == []
    assert _chapter(engine) == "late" and engine.last_status.next_chapter["id"] == "bright"
    assert EVENING in await _tick(engine, at(7, 0, day=23))
    assert _chapter(engine) == "bright" and engine.look_on.record["date"] == TOMORROW


async def test_next_and_carry_over_name_the_night(engine, fake_ha):
    _night(engine, fake_ha)
    await _tick(engine, at(8, 0))
    assert engine.last_status.next_chapter["id"] == "dusk"  # today's own rows come before tonight's Late
    await _tick(engine, at(23, 45))
    nxt = engine.last_status.next_chapter
    assert (nxt["id"], nxt["at"]) == ("late", "2026-09-23T01:00:00-07:00")  # then Late, at 01:00 tomorrow
    await _tick(engine, at(0, 30, day=23))
    st = engine.last_status
    assert st.chapter["id"] == "overnight"
    assert (st.next_chapter["id"], st.next_chapter["at"]) == ("late", "2026-09-23T01:00:00-07:00")
    assert (st.carry_over.chapter_id, st.carry_over.until) == ("overnight", "2026-09-23T01:00:00-07:00")
    await _tick(engine, at(2, 0, day=23))
    st = engine.last_status
    assert (st.chapter["id"], st.chapter["start"]) == ("late", "2026-09-23T01:00:00-07:00")
    assert (st.next_chapter["id"], st.next_chapter["at"]) == ("morning", NIGHT_ENDS)
    assert (st.carry_over.chapter_id, st.carry_over.until) == ("late", NIGHT_ENDS)
    assert [r.chapter_id for r in st.timeline] == ["morning", "dusk", "overnight"]  # tonight's Late is not on today's timeline
    _freeze(engine, at(2, 10, day=23))
    engine.hold.begin("The lights were changed by hand")
    assert engine.hold.until == NIGHT_ENDS  # held until the night ends, where the hold is released
    engine.hold.release()
    await _tick(engine, at(7, 30, day=23))
    st = engine.last_status
    assert st.chapter["id"] == "morning" and st.next_chapter["id"] == "dusk"
    assert (st.carry_over.chapter_id, st.carry_over.until) == ("late", NIGHT_ENDS)  # the night, as the day's carry-over


# ----------------------------------------------------------------------------------------------- ends, holds and the default

DOOR_OFF = ChapterStart(kind="sensor", entity_id="binary_sensor.door", to_state="off")
GLOW = ("scene", "turn_on", {"entity_id": "scene.glow"}, None)
LOUNGE = ChapterHold(entity_id="binary_sensor.lounge", latest="03:00")


@pytest.fixture
def quick(monkeypatch):
    """The lamp runner's checks a twentieth of a second apart, so a settle is quick."""
    quick_lamp_checks(monkeypatch)


async def _settled(engine, when) -> list:
    """One tick at `when`, the lamps' sends settled: the calls it made."""
    calls = await _tick(engine, when)
    await engine.lamps.settle()
    return calls


def _sunrise(engine):
    """Sunrise on the new date (07:02 on the 23rd), as the schedule resolves it."""
    return engine.place.sun().resolve(date(2026, 9, 23), "sunrise", None, "setting", 0)


def _gap_night(engine, fake_ha, *rows) -> None:
    """The day's template: Morning 08:00 (scene.day_sunny) and `rows`; its default is Night (scene.day_cloudy). The new
    date runs another template, Other: Morning 08:00, with the default Glow (scene.glow)."""
    _configure(engine, fake_ha)
    _scene(engine, fake_ha, "late_glow", "late")
    _scene(engine, fake_ha, "glow", "glow")
    _def(engine)
    _def(engine, "glow", "Glow", "glow")
    _tmpl(engine, _ch("morning", clock("08:00")), *rows)
    _tmpl(engine, _ch("morning", clock("08:00")), tid="other", name="Other", default="glow")
    _plan(engine, TOMORROW, template_id="other")


@pytest.mark.usefixtures("quick")
async def test_a_tail_ends_at_sunrise_and_the_default_takes_over(engine, fake_ha):
    """Late is marked after midnight at 01:00 and ends at sunrise (07:02 on the 23rd); the default is empty; the new date's
    first chapter is at 08:00. At sunrise every lamp goes off, the door light a guest changed under Late among them (the
    night ends), and no keypad scene is pressed. The end is Late's own day's ("'Late' ended" is said for it); the default
    after it, the night's last chapter, is the new date's (here the same chapter), dated by the new date: it is sent
    once and then nothing until the new date's Morning, which the status names next."""
    _grounds(engine, fake_ha)  # light.a left alone once changed; light.b, light.c and switch.d not
    _scene(engine, fake_ha, "late_glow", "late")
    _lamps(engine, "glow", "day_cloudy", {"light.a": 40, "light.b": 40, "switch.d": 100})
    _lamps(engine, "late_lamps", "late_glow", {"light.a": 20, "light.b": 20})
    engine.store.put(KIND_CHAPTER, "dark", ChapterDef(id="dark", name="Dark", variants=[]).model_dump())
    sunrise = ChapterStart(kind="sun", sun_event="sunrise")
    _tmpl(
        engine,
        _ch("morning", clock("08:00"), "evening_dark"),
        _ch("overnight", clock("23:30"), "day_cloudy"),
        _ch("late", marked(kind="clock", time="01:00"), "late_glow", end=sunrise),
        default="dark",
    )
    assert CLOUDY in await _settled(engine, at(23, 35))
    assert LATE in await _settled(engine, at(1, 0, day=23))
    assert fake_ha.attr("light.a", "brightness") == round(20 * 255 / 100) and fake_ha.state("switch.d") == "on"
    _freeze(engine, at(2, 0, day=23))
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=200, **CT)
    assert set(engine.lamps.left) == {"light.a"}
    assert await _settled(engine, at(6, 59, day=23)) == []
    calls = await _settled(engine, at(7, 5, day=23))
    assert _sent(calls) == []  # no keypad scene: the default has none
    assert _chapter(engine) == "default:dark" and engine.lamps.left == {}
    assert engine.lamps.targets == {"light.a": OFF, "light.b": OFF, "light.c": OFF, "switch.d": OFF}
    for eid in ("light.a", "light.b", "light.c", "switch.d"):
        assert fake_ha.state(eid) == "off"
    assert [c[1] for c in _to(fake_ha, "light.a")][-1:] == ["turn_off"]
    assert _logged(engine, "'Late' ended")  # said for the chapter the tick ran: Late of its own day
    assert engine.remembered.ended == {}  # (a fixed end: nothing to remember)
    assert engine.last_status.chapter["start"] == _sunrise(engine).isoformat()
    assert engine.look_on.record["date"] == TOMORROW and engine.timetable.chapter_on == (date(2026, 9, 23), "default:dark")
    assert engine.last_status.next_chapter["id"] == "morning"
    assert await _settled(engine, at(7, 30, day=23)) == []
    assert EVENING in await _settled(engine, at(8, 0, day=23))
    assert _chapter(engine) == "morning" and engine.look_on.record["date"] == TOMORROW


@pytest.mark.usefixtures("quick")
async def test_the_night_ends_on_the_tick_its_last_chapter_is_let_go_and_is_over(engine, fake_ha):
    """Overnight (23:30) keeps Late (marked, 01:00 to 01:30) waiting while the lounge is on, and ends when the door goes off, at
    02:00. On that tick Late starts and is over, its own end past: no row of the night is to come any more, so the new date's
    default takes over, dated by it, and the night ends. The door light a guest changed under Overnight goes off with the rest."""
    _grounds(engine, fake_ha)  # light.a left alone once changed; light.b, light.c and switch.d not
    _scene(engine, fake_ha, "late_glow", "late")
    _lamps(engine, "glow", "day_cloudy", {"light.a": 40, "light.b": 40})
    engine.store.put(KIND_CHAPTER, "dark", ChapterDef(id="dark", name="Dark", variants=[]).model_dump())
    fake_ha.set("binary_sensor.lounge", "on")
    fake_ha.set("binary_sensor.door", "on")
    holds = ChapterHold(entity_id="binary_sensor.lounge", latest="05:00")
    door = ChapterStart(kind="sensor", entity_id="binary_sensor.door", to_state="off")
    _tmpl(
        engine,
        _ch("morning", clock("08:00"), "evening_dark"),
        _ch("overnight", clock("23:30"), "day_cloudy", hold=holds, end=door),
        _ch("late", marked(kind="clock", time="01:00"), "late_glow", end=clock("01:30")),
        default="dark",
    )
    await _settled(engine, at(23, 35))
    _freeze(engine, at(0, 30, day=23))
    await fake_ha.fire("light.a", "on", **fake_ha.lamps["light.a"], brightness=200, **CT)
    assert await _settled(engine, at(1, 45, day=23)) == [] and _chapter(engine) == "overnight"
    assert set(engine.lamps.left) == {"light.a"} and engine.last_status.chapter_hold["chapter_id"] == "overnight"
    fake_ha.set("binary_sensor.door", "off")
    assert _sent(await _settled(engine, at(2, 0, day=23))) == []  # nothing of Late
    assert (_chapter(engine), engine.look_on.record["date"]) == ("default:dark", TOMORROW)
    assert engine.lamps.left == {} and fake_ha.state("light.a") == "off" and fake_ha.state("light.b") == "off"


async def test_a_gap_in_the_night_is_filled_by_the_default(engine, fake_ha):
    """Dusk ends at 23:00 and Late, marked after midnight at 01:00, ends at 03:00. The gap is filled by the night's own
    day's default, Night, past midnight too, though the new date's template picks another (Glow): one run from 23:00,
    dated by its day, sent once, with Late next (not Glow at 00:00). After Late's end, the night's last chapter, the new
    date's default, Glow, takes over from the end, dated by the new date and sent once; the new date's Morning is next."""
    _gap_night(
        engine,
        fake_ha,
        _ch("dusk", clock("17:00"), "evening_dark", end=clock("23:00")),
        _ch("late", marked(kind="clock", time="01:00"), "late_glow", end=clock("03:00")),
    )
    sent = await _tick(engine, at(22, 0))
    assert EVENING in sent
    assert _sent(await _tick(engine, at(23, 5))) == [CLOUDY]
    assert _chapter(engine) == "default:night" and engine.last_status.next_chapter["id"] == "late"
    assert await _tick(engine, at(0, 30, day=23)) == []
    st = engine.last_status
    assert (st.chapter["id"], st.chapter["start"]) == ("default:night", at(23, 0).isoformat())  # one run from 23:00
    assert engine.look_on.record["date"] == D and st.next_chapter["id"] == "late"
    assert _sent(await _tick(engine, at(1, 0, day=23))) == [LATE]
    assert _chapter(engine) == "late"
    nxt = engine.last_status.next_chapter
    assert (nxt["id"], nxt["at"]) == ("default:glow", at(3, 0, day=23).isoformat())  # no chapter of the night after Late
    assert _sent(await _tick(engine, at(3, 5, day=23))) == [GLOW]
    st = engine.last_status
    assert (st.chapter["id"], st.chapter["start"]) == ("default:glow", at(3, 0, day=23).isoformat())
    assert engine.look_on.record["date"] == TOMORROW and engine.timetable.chapter_on == (date(2026, 9, 23), "default:glow")
    assert st.next_chapter["id"] == "morning"
    assert await _tick(engine, at(7, 0, day=23)) == []  # (dated as the tick reads it: not sent again)
    sent = await _tick(engine, at(8, 0, day=23))
    assert _sent(sent) == [SUNNY] and _chapter(engine) == "morning" and engine.look_on.record["date"] == TOMORROW
    assert _sent(fake_ha.calls).count(CLOUDY) == 1 and _sent(fake_ha.calls).count(GLOW) == 1


async def test_an_end_after_midnight_before_a_tail_is_followed_by_the_nights_default(engine, fake_ha):
    """Overnight (23:30) ends at 00:30 and Late is marked at 01:00; the new date picks Glow. The night's own default, Night,
    follows Overnight's end, and the status says so before midnight; it runs from 00:30, dated by its day; then Late."""
    overnight = _ch("overnight", clock("23:30"), "evening_dark", end=clock("00:30"))
    _gap_night(engine, fake_ha, overnight, _ch("late", marked(kind="clock", time="01:00"), "late_glow"))
    assert EVENING in await _tick(engine, at(23, 45))
    nxt = engine.last_status.next_chapter
    assert (nxt["id"], nxt["at"]) == ("default:night", at(0, 30, day=23).isoformat())  # not Glow
    assert _sent(await _tick(engine, at(0, 35, day=23))) == [CLOUDY]
    st = engine.last_status
    assert (st.chapter["id"], st.chapter["start"]) == ("default:night", at(0, 30, day=23).isoformat())
    assert engine.look_on.record["date"] == D and st.next_chapter["id"] == "late"
    assert _sent(await _tick(engine, at(1, 0, day=23))) == [LATE]
    assert GLOW not in fake_ha.calls


async def test_two_days_with_different_defaults_the_nights_in_its_gap_then_the_new_days(engine, fake_ha):
    """Overnight (23:30) ends at 00:30; Late (marked, 01:00) ends at 02:00, Owl (marked, 03:00) at 04:00; the day picks
    Night, the new date Glow. Between Overnight and Late, and between Late and Owl, a row of the night is still to come:
    the night's own default, Night, dated by its day, each gap a run of its own. After Owl, the night's last chapter, the
    new date's default, Glow, dated by the new date, until the new date's Morning. Each change of default is sent, once."""
    _gap_night(
        engine,
        fake_ha,
        _ch("overnight", clock("23:30"), "evening_dark", end=clock("00:30")),
        _ch("late", marked(kind="clock", time="01:00"), "late_glow", end=clock("02:00")),
        _ch("owl", marked(kind="clock", time="03:00"), "owl_glow", end=clock("04:00")),
    )
    _scene(engine, fake_ha, "owl_glow", "owl")
    seen = []
    for when in [at(23, 45)] + [at(h, m, day=23) for h, m in ((0, 35), (0, 50), (1, 0), (2, 5), (2, 30), (3, 0), (4, 5), (5, 0), (8, 0))]:
        sent = await _tick(engine, when)
        st = engine.last_status
        seen.append(
            (f"{when:%H:%M}", _sent(sent), st.chapter["id"], st.chapter["start"][11:16], engine.look_on.record["date"], st.next_chapter["id"])
        )
    assert seen == [
        ("23:45", [EVENING], "overnight", "23:30", D, "default:night"),
        ("00:35", [CLOUDY], "default:night", "00:30", D, "late"),
        ("00:50", [], "default:night", "00:30", D, "late"),
        ("01:00", [LATE], "late", "01:00", D, "default:night"),  # a row of the night after Late: the night's default follows it
        ("02:05", [CLOUDY], "default:night", "02:00", D, "owl"),  # (a run of its own, from Late's end)
        ("02:30", [], "default:night", "02:00", D, "owl"),
        ("03:00", [OWL], "owl", "03:00", D, "default:glow"),  # Owl is the night's last: the new date's default follows it
        ("04:05", [GLOW], "default:glow", "04:00", TOMORROW, "morning"),
        ("05:00", [], "default:glow", "04:00", TOMORROW, "morning"),
        ("08:00", [SUNNY], "morning", "08:00", TOMORROW, "morning"),  # (the next is the day after's Morning)
    ]
    assert _sent(fake_ha.calls).count(CLOUDY) == 2 and _sent(fake_ha.calls).count(GLOW) == 1


async def test_after_the_nights_last_chapter_a_day_with_no_default_runs_nothing_until_its_first(engine, fake_ha):
    """The day picks Night; the new date's template picks no default. Night fills the gap before Late (marked, 01:00 to
    03:00), as a row of the night is still to come. After Late, the night's last chapter, the new date has no default to
    take over: as after any chapter's end on a day with none, nothing is current (nothing is sent, the status is idle)
    until the new date's Morning."""
    _gap_night(
        engine,
        fake_ha,
        _ch("dusk", clock("17:00"), "evening_dark", end=clock("23:00")),
        _ch("late", marked(kind="clock", time="01:00"), "late_glow", end=clock("03:00")),
    )
    _tmpl(engine, _ch("morning", clock("08:00")), tid="other", name="Other", default=None)
    await _tick(engine, at(22, 0))
    assert _sent(await _tick(engine, at(0, 30, day=23))) == [CLOUDY] and _chapter(engine) == "default:night"
    assert _sent(await _tick(engine, at(1, 0, day=23))) == [LATE]
    for when in (at(3, 5, day=23), at(7, 0, day=23)):
        assert await _tick(engine, when) == []
        assert engine.last_status.chapter is None and engine.last_status.next_chapter["id"] == "morning"
    assert _sent(await _tick(engine, at(8, 0, day=23))) == [SUNNY] and engine.look_on.record["date"] == TOMORROW


@pytest.mark.parametrize("new_date", ["only a default", "empty", "no template"])
async def test_a_new_date_with_no_chapter_of_its_own_leaves_the_nights_gaps_to_its_default(engine, fake_ha, new_date):
    """The day picks Night; Dusk ends at 23:00; Late (marked, 01:00) ends at 02:00 and Owl (marked, 03:00) at 04:00. The
    new date runs a template with only a default (Glow), an empty one, or none at all: nothing bounds the night, and the
    rows of it with an end run. Before Late and between Late and Owl a row of the night is still to come: Night fills the
    gaps, dated by its day, with Late next (not "Glow at 00:00"). After Owl, the night's last chapter, the new date's
    default takes over from Owl's end, dated by the new date; with none, nothing is current and nothing is sent."""
    _gap_night(
        engine,
        fake_ha,
        _ch("dusk", clock("17:00"), "evening_dark", end=clock("23:00")),
        _ch("late", marked(kind="clock", time="01:00"), "late_glow", end=clock("02:00")),
        _ch("owl", marked(kind="clock", time="03:00"), "owl_glow", end=clock("04:00")),
    )
    _scene(engine, fake_ha, "owl_glow", "owl")
    if new_date == "only a default":
        _tmpl(engine, tid="other", name="Other", default="glow")
    elif new_date == "empty":
        _tmpl(engine, tid="other", name="Other", default=None)
    else:
        _plan(engine, TOMORROW, template_id="no_such_template")
    await _tick(engine, at(22, 0))
    seen = []
    for when in [at(23, 5)] + [at(h, m, day=23) for h, m in ((0, 30), (1, 0), (2, 5), (2, 30), (3, 0))]:
        sent = await _tick(engine, when)
        st = engine.last_status
        seen.append(
            (f"{when:%H:%M}", _sent(sent), st.chapter["id"], st.chapter["start"][11:16], engine.look_on.record["date"], st.next_chapter["id"])
        )
    after = "default:glow" if new_date == "only a default" else "morning"  # (with no default: the day after's Morning)
    assert seen == [
        ("23:05", [CLOUDY], "default:night", "23:00", D, "late"),
        ("00:30", [], "default:night", "23:00", D, "late"),  # (one run from 23:00, past midnight)
        ("01:00", [LATE], "late", "01:00", D, "default:night"),
        ("02:05", [CLOUDY], "default:night", "02:00", D, "owl"),
        ("02:30", [], "default:night", "02:00", D, "owl"),
        ("03:00", [OWL], "owl", "03:00", D, after),
    ]
    for when in (at(4, 5, day=23), at(5, 0, day=23)):
        sent = await _tick(engine, when)
        if new_date == "only a default":
            assert _sent(sent) == ([GLOW] if when.minute == 5 else [])
            st = engine.last_status
            assert (st.chapter["id"], st.chapter["start"], engine.look_on.record["date"]) == ("default:glow", at(4, 0, day=23).isoformat(), TOMORROW)
        else:
            assert sent == [] and engine.last_status.chapter is None


async def test_a_gap_between_two_tails_of_a_day_with_no_default_is_empty(engine, fake_ha):
    """The day picks no default; the new date picks Glow and has its own Morning (08:00). Late (marked, 01:00 to 02:00) and
    Owl (marked, 03:00 to 04:00). While Late runs, the status names Owl next, not Glow (a row of the night follows Late's
    end); after Late's end nothing is current and nothing is sent, Owl next, as the night's own day has no default.
    Glow follows only Owl, the night's last chapter, from its end, dated by the new date."""
    _gap_night(
        engine,
        fake_ha,
        _ch("dusk", clock("17:00"), "evening_dark", end=clock("23:00")),
        _ch("late", marked(kind="clock", time="01:00"), "late_glow", end=clock("02:00")),
        _ch("owl", marked(kind="clock", time="03:00"), "owl_glow", end=clock("04:00")),
    )
    _scene(engine, fake_ha, "owl_glow", "owl")
    t = engine.store.get(KIND_TEMPLATE, "standard_day")
    t["default_chapter"] = None
    engine.store.put(KIND_TEMPLATE, "standard_day", t)
    await _tick(engine, at(22, 0))
    seen = []
    for when in [at(23, 5)] + [at(h, m, day=23) for h, m in ((0, 30), (1, 0), (2, 5), (2, 30), (3, 0), (4, 5))]:
        sent = await _tick(engine, when)
        st = engine.last_status
        seen.append((f"{when:%H:%M}", _sent(sent), (st.chapter or {}).get("id"), st.next_chapter["id"]))
    assert seen == [
        ("23:05", [], None, "late"),
        ("00:30", [], None, "late"),
        ("01:00", [LATE], "late", "owl"),  # (not Glow at 02:00)
        ("02:05", [], None, "owl"),  # (not Glow from Late's end)
        ("02:30", [], None, "owl"),
        ("03:00", [OWL], "owl", "default:glow"),
        ("04:05", [GLOW], "default:glow", "morning"),
    ]
    assert engine.look_on.record["date"] == TOMORROW and engine.last_status.chapter["start"] == at(4, 0, day=23).isoformat()


async def test_an_armed_tail_waiting_for_its_condition_is_still_to_come(engine, fake_ha):
    """Late is marked after midnight and starts when the building is asleep, from 00:30 (05:00 at the latest), ending at
    sunrise; Dusk ends at 23:00; the new date picks Glow. While Late waits, armed, it is still to come: Night, the night's
    own default, runs on, dated by its day, not Glow. Nobody sleeps: Late starts at 05:00; after it, Glow."""
    _gap_night(
        engine,
        fake_ha,
        _ch("dusk", clock("17:00"), "evening_dark", end=clock("23:00")),
        _ch("late", marked(kind="asleep", earliest="00:30", latest="05:00"), "late_glow", end=ChapterStart(kind="sun", sun_event="sunrise")),
    )
    _asleep(engine)
    fake_ha.set("binary_sensor.asleep", "off")
    await _tick(engine, at(22, 0))
    assert _sent(await _tick(engine, at(23, 5))) == [CLOUDY]
    for when in (at(0, 30, day=23), at(1, 0, day=23), at(3, 0, day=23), at(4, 59, day=23)):
        assert await _tick(engine, when) == []
        st = engine.last_status
        assert (st.chapter["id"], engine.look_on.record["date"], st.next_chapter["id"]) == ("default:night", D, "late")
    assert _sent(await _tick(engine, at(5, 0, day=23))) == [LATE]
    assert _sent(await _tick(engine, at(7, 5, day=23))) == [GLOW] and engine.look_on.record["date"] == TOMORROW
    assert _sent(fake_ha.calls).count(CLOUDY) == 1


async def test_a_hold_that_lets_go_exactly_at_the_bound_leaves_the_tail_unrun(engine, fake_ha):
    """Overnight holds Late (marked, 01:00) back while the lounge is on, until 09:00 at the latest; the new date's Morning is
    at 07:00, the bound. The lounge goes off at 07:00 exactly: a tie goes to the new date, so Morning starts then and Late
    never runs."""
    _night(engine, fake_ha)
    t = engine.store.get(KIND_TEMPLATE, "standard_day")
    next(c for c in t["chapters"] if c["id"] == "overnight")["hold"] = ChapterHold(entity_id="binary_sensor.lounge", latest="09:00").model_dump()
    engine.store.put(KIND_TEMPLATE, "standard_day", t)
    fake_ha.set("binary_sensor.lounge", "on")
    sent = await _tick(engine, at(23, 35)) + await _tick(engine, at(1, 0, day=23)) + await _tick(engine, at(6, 59, day=23))
    assert _chapter(engine) == "overnight" and engine.last_status.chapter_hold["chapter_id"] == "overnight"
    fake_ha.set("binary_sensor.lounge", "off")
    sent += await _tick(engine, at(7, 0, day=23)) + await _tick(engine, at(7, 30, day=23))
    st = engine.last_status
    assert (st.chapter["id"], st.chapter["start"]) == ("morning", at(7, 0, day=23).isoformat()) and st.chapter_hold is None
    assert LATE not in sent and SUNNY in sent


@pytest.mark.parametrize("when", [(0, 30), (1, 30)], ids=["in the gap", "during the tail"])
async def test_the_first_tick_with_no_place_known_ends_releases_and_triggers_nothing_of_the_night(store, fake_ha, tmp_path, when):
    """A first start (no place saved, the clock reads UTC), in the gap of the night (Dusk ended at 23:00, the default) or
    during Late (marked, 01:00, ending when the door has gone off and holding the next chapter back while the lounge is
    on); Owl (marked) waits for the building to be asleep. The door is off, the lounge off, the building asleep: on that
    tick no end comes, no hold is released and no start is triggered, nor is any saved."""
    for eid, state in (("binary_sensor.door", "off"), ("binary_sensor.lounge", "off")):
        fake_ha.set(eid, state)

    def build(e):
        _scene(e, fake_ha, "late_glow", "late")
        _scene(e, fake_ha, "owl_glow", "owl")
        _def(e)
        _tmpl(
            e,
            _ch("morning", clock("08:00")),
            _ch("dusk", clock("17:00"), "evening_dark", end=clock("23:00")),
            _ch("late", marked(kind="clock", time="01:00"), "late_glow", end=DOOR_OFF, hold=LOUNGE),
            _ch("owl", marked(kind="asleep", earliest="00:30", latest="05:00"), "owl_glow", end=clock("06:00")),
        )

    eng = await first_start(store, fake_ha, tmp_path, build)
    fake_ha.set("binary_sensor.asleep", "on")
    _freeze(eng, utc(at(*when, day=23)))
    await eng.tick()
    assert (eng.remembered.ended, eng.remembered.released, eng.remembered.triggered) == ({}, {}, {})
    saved = store.get(KIND_RUNTIME, "state") or {}
    assert not saved.get("ended") and not saved.get("released") and not saved.get("triggered")
    assert eng.gaps.night_default is None and eng.gaps.night_went is None
    await eng.stop()


async def test_away_lights_win_from_midnight_in_the_gap(engine, fake_ha):
    """Dusk ends at 23:00 and Night fills the gap before Late (marked, 01:00); an away period begins on the new date. From
    midnight the Away template runs (its night chapter, carried), not Night and not Late."""
    _away_setup(engine, fake_ha, at(22, 0), period=(TOMORROW, "2026-09-30"))
    _gap_night(
        engine, fake_ha, _ch("dusk", clock("17:00"), "evening_dark", end=clock("23:00")), _ch("late", marked(kind="clock", time="01:00"), "late_glow")
    )
    assert _sent(await _tick(engine, at(23, 5))) == [CLOUDY] and _chapter(engine) == "default:night"
    sent = await _tick(engine, at(0, 5, day=23))
    assert AWAY_NIGHT in sent and engine.last_status.away["state"] == "away"
    for when in (at(0, 30, day=23), at(1, 0, day=23), at(1, 30, day=23)):
        sent += await _tick(engine, when)
        assert _chapter(engine) == "away_night"
    assert LATE not in sent and CLOUDY not in sent


async def test_a_waiting_end_on_a_tail_is_remembered_across_a_restart(engine, fake_ha, store, tmp_path):
    """Late, marked at 01:00, ends when the door has gone off, from 02:00 (until 05:00 at the latest). The door goes off at
    01:30: too early. At 02:00 the end comes, is remembered under Late's own day and saved, and the default follows. A
    restart with the door back on brings Late back neither in the tick nor in what is sent."""
    fake_ha.set("binary_sensor.door", "on")
    quiet = ChapterStart(kind="sensor", entity_id="binary_sensor.door", to_state="off", earliest="02:00", latest="05:00")
    _night(engine, fake_ha, late_end=quiet, default="night")
    _def(engine)
    await _tick(engine, at(23, 35))
    assert LATE in await _tick(engine, at(1, 0, day=23))
    fake_ha.set("binary_sensor.door", "off")
    assert await _tick(engine, at(1, 30, day=23)) == [] and _chapter(engine) == "late"
    assert CLOUDY in await _tick(engine, at(2, 0, day=23))
    came = at(2, 0, day=23).isoformat()
    assert engine.remembered.ended == {f"{D}|late": came} and store.get(KIND_RUNTIME, "state")["ended"] == {f"{D}|late": came}
    assert _logged(engine, "'Late' ended by binary_sensor.door → off")
    assert _chapter(engine) == "default:night"
    await engine.stop()
    fake_ha.set("binary_sensor.door", "on")
    again = make_engine(store, fake_ha, tmp_path)
    assert await _tick(again, at(2, 30, day=23)) == []
    assert _chapter(again) == "default:night" and again.remembered.ended == {f"{D}|late": came}
    await again.stop()


async def test_a_tails_waiting_end_counts_its_earliest_from_its_own_start(engine, fake_ha):
    """Late starts at 01:00 (marked); its end waits for the door to go off from 00:45. At or before the start, so the next
    night's 00:45, as the schedule reads it: the door going off at 01:30 ends nothing tonight."""
    fake_ha.set("binary_sensor.door", "on")
    _night(engine, fake_ha, late_end=ChapterStart(kind="sensor", entity_id="binary_sensor.door", to_state="off", earliest="00:45"))
    await _tick(engine, at(23, 35))
    assert LATE in await _tick(engine, at(1, 0, day=23))
    fake_ha.set("binary_sensor.door", "off")
    for when in (at(1, 30, day=23), at(3, 0, day=23)):
        assert await _tick(engine, when) == []
        assert _chapter(engine) == "late"
    assert engine.remembered.ended == {} and not _logged(engine, "'Late' ended")


async def test_a_tail_held_back_starts_when_the_hold_lets_go_after_midnight(engine, fake_ha):
    """Overnight (23:30) holds the next chapter back while the lounge is on. At 01:00 Late (marked) is due: Overnight runs
    on, and the status says it holds. The lounge goes off at 01:30: Late starts then."""
    _night(engine, fake_ha)
    t = engine.store.get(KIND_TEMPLATE, "standard_day")
    next(c for c in t["chapters"] if c["id"] == "overnight")["hold"] = LOUNGE.model_dump()
    engine.store.put(KIND_TEMPLATE, "standard_day", t)
    fake_ha.set("binary_sensor.lounge", "on")
    assert CLOUDY in await _tick(engine, at(23, 35))
    for when in (at(1, 0, day=23), at(1, 15, day=23)):
        assert await _tick(engine, when) == []
        st = engine.last_status
        assert _chapter(engine) == "overnight" and st.chapter_hold["chapter_id"] == "overnight"
        assert st.chapter_hold["until"] == at(3, 0, day=23).isoformat()
        assert (st.next_chapter["id"], st.next_chapter["pending_condition"]) == ("late", True)
    fake_ha.set("binary_sensor.lounge", "off")
    assert LATE in await _tick(engine, at(1, 30, day=23))
    st = engine.last_status
    assert (st.chapter["id"], st.chapter["start"]) == ("late", at(1, 30, day=23).isoformat()) and st.chapter_hold is None
    assert engine.remembered.released[f"{D}|overnight"] == at(1, 30, day=23).isoformat()
    assert [e["why"] for e in _journal(engine, "chapter_hold_released")] == ["sensor_cleared"]
    assert SUNNY in await _tick(engine, at(7, 0, day=23))


async def test_a_tail_held_back_by_a_tail_starts_when_the_hold_lets_go(engine, fake_ha):
    """Late (marked, 00:30) holds the next chapter back while the lounge is on; Owl (marked, 00:50) waits. The lounge goes
    off at 02:00: Owl starts then."""
    _night(engine, fake_ha, marked(kind="clock", time="00:30"))
    t = engine.store.get(KIND_TEMPLATE, "standard_day")
    next(c for c in t["chapters"] if c["id"] == "late")["hold"] = LOUNGE.model_dump()
    t["chapters"].append(_ch("owl", marked(kind="clock", time="00:50"), "owl_glow").model_dump())
    engine.store.put(KIND_TEMPLATE, "standard_day", t)
    await _tick(engine, at(23, 35))
    fake_ha.set("binary_sensor.lounge", "on")
    assert LATE in await _tick(engine, at(0, 30, day=23))
    for when in (at(0, 50, day=23), at(1, 30, day=23)):
        assert await _tick(engine, when) == []
        assert _chapter(engine) == "late" and engine.last_status.chapter_hold["chapter_id"] == "late"
    fake_ha.set("binary_sensor.lounge", "off")
    assert _sent(await _tick(engine, at(2, 0, day=23))) == [OWL]
    assert (engine.last_status.chapter["id"], engine.last_status.chapter["start"]) == ("owl", at(2, 0, day=23).isoformat())
    assert engine.look_on.record["date"] == D


async def test_a_tail_held_back_until_the_bound_never_runs(engine, fake_ha):
    """Overnight holds Late (marked, 01:00) back while the lounge is on, until 09:00 at the latest. The lounge stays on past
    the new date's first chapter (07:00), which Overnight holds back too: when the lounge goes off at 07:30 Morning
    starts, and Late never does."""
    _night(engine, fake_ha)
    t = engine.store.get(KIND_TEMPLATE, "standard_day")
    next(c for c in t["chapters"] if c["id"] == "overnight")["hold"] = ChapterHold(entity_id="binary_sensor.lounge", latest="09:00").model_dump()
    engine.store.put(KIND_TEMPLATE, "standard_day", t)
    fake_ha.set("binary_sensor.lounge", "on")
    sent = await _tick(engine, at(23, 35)) + await _tick(engine, at(1, 0, day=23)) + await _tick(engine, at(7, 5, day=23))
    assert _chapter(engine) == "overnight" and engine.last_status.chapter_hold["chapter_id"] == "overnight"
    fake_ha.set("binary_sensor.lounge", "off")
    sent += await _tick(engine, at(7, 30, day=23)) + await _tick(engine, at(8, 0, day=23))
    assert _chapter(engine) == "morning" and engine.last_status.chapter["start"] == at(7, 30, day=23).isoformat()
    assert LATE not in sent and SUNNY in sent


async def test_a_tails_hold_keeps_the_mornings_first_chapter_waiting(engine, fake_ha, tmp_path):
    """Late (marked, 01:00) holds the next chapter back while the lounge is on: the new date's Morning (07:00) waits, as
    it would for a chapter of last night carried over. The status says Late holds, Morning waits, and the carry-over runs
    on as a carried holder's does in a night with no mark (its `until` is the next start the holds leave, the same as for
    the same night unmarked); when the lounge goes off at 07:30 Morning starts and the carry-over ends then."""
    _night(engine, fake_ha)
    t = engine.store.get(KIND_TEMPLATE, "standard_day")
    next(c for c in t["chapters"] if c["id"] == "late")["hold"] = ChapterHold(entity_id="binary_sensor.lounge", latest="09:00").model_dump()
    engine.store.put(KIND_TEMPLATE, "standard_day", t)
    fake_ha.set("binary_sensor.lounge", "on")
    await _tick(engine, at(23, 35))
    assert LATE in await _tick(engine, at(1, 0, day=23))
    assert await _tick(engine, at(7, 5, day=23)) == []
    st = engine.last_status
    assert _chapter(engine) == "late" and st.chapter_hold["chapter_id"] == "late"
    assert st.chapter_hold["until"] == at(9, 0, day=23).isoformat()
    assert (st.next_chapter["id"], st.next_chapter["pending_condition"]) == ("morning", True)
    assert next(r for r in st.timeline if r.chapter_id == "morning").held_by == "Late"
    assert st.carry_over.chapter_id == "late" and st.carry_over.until != NIGHT_ENDS  # it runs on past the bound
    # The same night with nothing marked (Late at 23:50 the evening before) carries over the same way.
    twin, ha, _ = _fresh(tmp_path, "twin")
    _night(twin, ha, clock("23:50"))
    t = twin.store.get(KIND_TEMPLATE, "standard_day")
    next(c for c in t["chapters"] if c["id"] == "late")["hold"] = ChapterHold(entity_id="binary_sensor.lounge", latest="09:00").model_dump()
    twin.store.put(KIND_TEMPLATE, "standard_day", t)
    ha.set("binary_sensor.lounge", "on")
    await _tick(twin, at(23, 55))
    await _tick(twin, at(7, 5, day=23))
    assert _chapter(twin) == "late" and twin.last_status.carry_over.until == st.carry_over.until
    await twin.stop()
    fake_ha.set("binary_sensor.lounge", "off")
    assert SUNNY in await _tick(engine, at(7, 30, day=23))
    st = engine.last_status
    assert (st.chapter["id"], st.chapter["start"]) == ("morning", at(7, 30, day=23).isoformat()) and st.chapter_hold is None
    on_the_tick = st.carry_over
    assert on_the_tick.until == at(7, 30, day=23).isoformat()
    await _tick(engine, at(7, 31, day=23))
    assert engine.last_status.carry_over == on_the_tick


@pytest.mark.parametrize(
    "scenario", [test_engine.test_chapter_hold_defers_next_until_sensor_clears, test_engine.test_chapter_hold_carries_past_midnight_then_hard_end]
)
async def test_holds_with_no_tail_are_as_before(engine, fake_ha, monkeypatch, scenario):
    """The two chapter-hold scenarios of the engine's own tests (a hold released by its sensor; one carried past midnight to
    its hard end), unchanged and passing, with the night's step spied on: it is never entered."""
    entered = _spy(monkeypatch)
    await scenario(engine, fake_ha)
    assert entered == []


async def test_a_tail_with_a_hold_and_a_waiting_end(engine, fake_ha):
    """Late (marked, 00:30) holds the next chapter back while the lounge is on, and ends when the door goes off; Owl
    (marked, 00:50) waits. The door goes off at 01:30 with the lounge still on: Late's end ends its hold too, and Owl
    starts on that same tick, from the end. The end is remembered under Late's own day."""
    fake_ha.set("binary_sensor.door", "on")
    _night(engine, fake_ha, marked(kind="clock", time="00:30"), late_end=DOOR_OFF)
    t = engine.store.get(KIND_TEMPLATE, "standard_day")
    next(c for c in t["chapters"] if c["id"] == "late")["hold"] = LOUNGE.model_dump()
    t["chapters"].append(_ch("owl", marked(kind="clock", time="00:50"), "owl_glow").model_dump())
    engine.store.put(KIND_TEMPLATE, "standard_day", t)
    fake_ha.set("binary_sensor.lounge", "on")
    await _tick(engine, at(23, 35))
    assert LATE in await _tick(engine, at(0, 30, day=23))
    assert await _tick(engine, at(1, 0, day=23)) == []
    assert _chapter(engine) == "late" and engine.last_status.chapter_hold["chapter_id"] == "late"
    fake_ha.set("binary_sensor.door", "off")
    assert _sent(await _tick(engine, at(1, 30, day=23))) == [OWL]
    st = engine.last_status
    assert (st.chapter["id"], st.chapter["start"]) == ("owl", at(1, 30, day=23).isoformat()) and st.chapter_hold is None
    assert engine.remembered.ended == {f"{D}|late": at(1, 30, day=23).isoformat()}
    assert _logged(engine, "'Late' hold ended with the chapter")
    assert await _tick(engine, at(1, 45, day=23)) == [] and _chapter(engine) == "owl"


async def test_a_manual_hold_during_a_tails_end(engine, fake_ha):
    """Late (marked, 01:00) ends at 03:00 and the default follows. A manual hold begun at 01:30 is announced until the end,
    and the end releases it, as at any chapter's end; the default's look is sent then."""
    _night(engine, fake_ha, late_end=clock("03:00"), default="night")
    _def(engine)
    await _tick(engine, at(23, 35))
    assert LATE in await _tick(engine, at(1, 0, day=23))
    _freeze(engine, at(1, 30, day=23))
    engine.hold.begin("The lights were changed by hand")
    assert engine.hold.until == at(3, 0, day=23).isoformat()
    assert await _tick(engine, at(2, 0, day=23)) == [] and engine.hold.active
    assert CLOUDY in await _tick(engine, at(3, 5, day=23))
    assert not engine.hold.active and _logged(engine, "Manual hold released at chapter change")
    assert _chapter(engine) == "default:night"


# ----------------------------------------------------------------------------- what the status and the entities say


async def _posted(engine, when) -> tuple[dict, dict]:
    """One tick at `when`, then the two entities' attributes as last posted to Home Assistant."""
    await _tick(engine, when)
    await _settle()
    return _last(engine.ha, STATUS_ENTITY)[2], _last(engine.ha, CHAPTER_ENTITY)[2]


def _carry(attrs: dict) -> dict | None:
    return attrs["carry_over"]


async def test_the_gap_says_the_nights_default_runs_and_what_is_beneath_it(engine, fake_ha):
    """Dusk ends at 23:00 and Late is marked at 01:00 (ends 03:00); the day's default is Night, the new date's Glow. At 00:30 the
    day before's default is what runs: the carry-over names it, until Late starts, and `beneath` is Night, not Glow. From 01:00
    Late is carried, from its own start (`since`, which the cards in buildings do not read: they draw the carry-over from 00:00,
    a column named Late, and the line 'Late from yesterday runs until 03:00'); beneath is then Glow, what follows Late."""
    _gap_night(
        engine,
        fake_ha,
        _ch("dusk", clock("17:00"), "evening_dark", end=clock("23:00")),
        _ch("late", marked(kind="clock", time="01:00"), "late_glow", end=clock("03:00")),
    )
    night = {"id": "night", "name": "Night", "color": "#223344"}
    glow = {"id": "glow", "name": "Glow", "color": "#223344"}
    attrs, _ = await _posted(engine, at(23, 5))
    assert attrs["beneath"] == night
    attrs, _ = await _posted(engine, at(0, 30, day=23))
    assert (engine.last_status.chapter["id"], attrs["chapter"]["id"]) == ("default:night", "default:night")
    assert _carry(attrs) == {"chapter_id": "default:night", "name": "Night", "color": "#223344", "until": at(1, 0, day=23).isoformat()}
    assert attrs["beneath"] == night and engine.last_status.beneath == night
    attrs, _ = await _posted(engine, at(1, 0, day=23))
    assert attrs["chapter"]["id"] == "late"
    assert _carry(attrs) == {
        "chapter_id": "late",
        "name": "Late",
        "color": None,
        "until": at(3, 0, day=23).isoformat(),
        "since": at(1, 0, day=23).isoformat(),
    }
    assert attrs["beneath"] == glow
    attrs, _ = await _posted(engine, at(3, 5, day=23))  # the night's last chapter has ended: the new date's default, Glow
    assert attrs["chapter"]["id"] == "default:glow" and attrs["beneath"] == glow


async def test_a_default_that_began_after_midnight_is_carried_from_then(engine, fake_ha):
    """Overnight ends at 00:30 and the night's default fills the gap before Late (01:00): the carry-over names it with the time it
    began, after midnight, so a page that can draw it does not draw it over the hour Overnight ran."""
    overnight = _ch("overnight", clock("23:30"), "evening_dark", end=clock("00:30"))
    _gap_night(engine, fake_ha, overnight, _ch("late", marked(kind="clock", time="01:00"), "late_glow"))
    attrs, _ = await _posted(engine, at(0, 15, day=23))
    assert _carry(attrs) == {"chapter_id": "overnight", "name": "Overnight", "color": None, "until": at(0, 30, day=23).isoformat()}
    attrs, _ = await _posted(engine, at(0, 45, day=23))
    assert attrs["chapter"]["id"] == "default:night"
    assert _carry(attrs) == {
        "chapter_id": "default:night",
        "name": "Night",
        "color": "#223344",
        "until": at(1, 0, day=23).isoformat(),
        "since": at(0, 30, day=23).isoformat(),
    }
    assert attrs["beneath"] == {"id": "night", "name": "Night", "color": "#223344"}


async def test_the_nights_day_with_no_default_leaves_nothing_beneath_its_gap(engine, fake_ha):
    """The night's own day picks no default while the new date does (Glow): in the gap nothing runs, and nothing is beneath the
    night; once the night's last chapter has ended Glow is."""
    _gap_night(
        engine,
        fake_ha,
        _ch("dusk", clock("17:00"), "evening_dark", end=clock("23:00")),
        _ch("late", marked(kind="clock", time="01:00"), "late_glow", end=clock("03:00")),
    )
    t = engine.store.get(KIND_TEMPLATE, "standard_day")
    t["default_chapter"] = None
    engine.store.put(KIND_TEMPLATE, "standard_day", t)
    attrs, _ = await _posted(engine, at(0, 30, day=23))
    assert attrs["chapter"] is None and "beneath" not in attrs and _carry(attrs) is None
    assert attrs["next"]["id"] == "late"
    attrs, _ = await _posted(engine, at(1, 0, day=23))
    assert attrs["beneath"] == {"id": "glow", "name": "Glow", "color": "#223344"}


async def test_what_is_next_is_the_same_on_the_entities(engine, fake_ha):
    """Next, as the status says it and as both entities post it: the tail in a gap, the new date's default during the night's
    last tail, and the new date's first own chapter after it; `sensor.cadence_chapter`'s `next` and `next_at` follow."""
    _gap_night(
        engine,
        fake_ha,
        _ch("dusk", clock("17:00"), "evening_dark", end=clock("23:00")),
        _ch("late", marked(kind="clock", time="01:00"), "late_glow", end=clock("03:00")),
    )
    seen = []
    for when in (at(23, 45), at(0, 30, day=23), at(1, 30, day=23), at(3, 5, day=23)):
        attrs, chapter = await _posted(engine, when)
        st = engine.last_status.next_chapter
        assert attrs["next"] == {"id": st["id"], "name": st["name"], "at": st["at"], "pending": False}
        assert (chapter["next"], chapter["next_at"]) == (st["name"], st["at"])
        seen.append((f"{when:%H:%M}", st["id"], st["at"][11:16], st["at"][8:10]))
    assert seen == [
        ("23:45", "late", "01:00", "23"),
        ("00:30", "late", "01:00", "23"),
        ("01:30", "default:glow", "03:00", "23"),
        ("03:05", "morning", "08:00", "23"),
    ]


async def test_tails_are_published_apart_from_the_timeline(engine, fake_ha):
    """Today's chapters that start after midnight are on the status entity as `after_midnight`, each with its own day, and on
    neither the timeline nor tomorrow's chapters; the key follows the timeline; with Late running the entity names tonight's
    Late (of the 23rd) the same way."""
    _night(engine, fake_ha)
    attrs, _ = await _posted(engine, at(23, 45))
    assert [r["id"] for r in attrs["timeline"]] == ["morning", "dusk", "overnight"]
    assert [r["id"] for r in attrs["tomorrow"]["chapters"]] == ["morning", "dusk", "overnight"]
    (late,) = attrs["after_midnight"]
    assert late == {
        "id": "late",
        "name": "Late",
        "color": None,
        "kind": "clock",
        "start": at(1, 0, day=23).isoformat(),
        "nominal": at(1, 0, day=23).isoformat(),
        "pending": False,
        "latest": None,
        "enabled": True,
        "fade": 10,
        "held_by": None,
        "forced": None,
        "variants": [{"key": "on", "label": "On"}],
        "music": [],
        "day": D,
    }
    keys = list(attrs)
    assert keys[keys.index("timeline") + 1] == "after_midnight"
    assert [r.chapter_id for r in engine.last_status.after_midnight] == ["late"] and engine.last_status.after_midnight[0].day == D
    attrs, _ = await _posted(engine, at(2, 0, day=23))  # Late running: today is the 23rd, whose own Late starts on the 24th
    assert attrs["chapter"]["id"] == "late" and attrs["chapter"]["start"] == at(1, 0, day=23).isoformat()
    assert [r["id"] for r in attrs["timeline"]] == ["morning", "dusk", "overnight"]
    assert [(r["id"], r["day"], r["start"]) for r in attrs["after_midnight"]] == [("late", "2026-09-23", at(1, 0, day=24).isoformat())]
    assert "after_midnight" in engine.last_status.model_dump()


async def test_a_day_with_no_tail_publishes_no_after_midnight(engine, fake_ha):
    _configure(engine, fake_ha)
    attrs, _ = await _posted(engine, at(9, 0))
    assert "after_midnight" not in attrs and "after_midnight" not in engine.last_status.model_dump()
    assert "since" not in (engine.last_status.carry_over.model_dump() if engine.last_status.carry_over else {})


async def test_apply_again_answers_for_the_night_as_for_a_carried_chapter(engine, fake_ha):
    """"Apply again" applies the chapter running: Overnight before midnight, and through the carry-over; then Late (marked,
    01:00), last night's, as a carried chapter with no mark. Each is dated by the night's own day. Tonight's Late, not yet
    started, is never "the chapter running"."""
    _night(engine, fake_ha)
    for when, look, chapter in (
        (at(23, 45), CLOUDY, "overnight"),
        (at(0, 30, day=23), CLOUDY, "overnight"),
        (at(1, 30, day=23), LATE, "late"),
    ):
        await _tick(engine, when)
        n = len(fake_ha.calls)
        assert await engine.by_request.look(None, None)
        assert _sent(fake_ha.calls[n:]) == [look]
        assert (engine.look_on.record["chapter_id"], engine.look_on.record["date"]) == (chapter, D)


async def test_apply_again_in_a_gap_the_default_fills_applies_the_default(engine, fake_ha):
    """The default that fills a gap of the night is the chapter running, so applying it again is true and is dated by the night's
    own day (the look is not a new night's)."""
    _gap_night(
        engine,
        fake_ha,
        _ch("dusk", clock("17:00"), "evening_dark", end=clock("23:00")),
        _ch("late", marked(kind="clock", time="01:00"), "late_glow", end=clock("03:00")),
    )
    await _tick(engine, at(23, 5))
    await _tick(engine, at(0, 30, day=23))
    n = len(fake_ha.calls)
    assert await engine.by_request.look(None, None)
    assert _sent(fake_ha.calls[n:]) == [CLOUDY]
    assert (engine.look_on.record["chapter_id"], engine.look_on.record["date"]) == ("default:night", D)


@pytest.mark.parametrize(
    ("tomorrow_first", "answer"),
    [
        (None, "Today switched to Other; it takes over at its next chapter, Owl, at 01:00"),
        ("00:30", "Today switched to Other from the next chapter"),
    ],
)
async def test_a_template_change_names_a_chapter_after_midnight_only_when_it_runs(engine, fake_ha, tomorrow_first, answer):
    """At 23:45 the day is switched, from the next chapter, to Other (Morning 07:00 and Owl, marked at 01:00): the answer names
    Owl, at 01:00, when tomorrow lets it run, and says no more than "from the next chapter" when tomorrow's own first chapter
    (00:30) comes first and Owl never runs."""
    _night(engine, fake_ha)
    _tmpl(engine, _ch("morning", clock("07:00")), _ch("owl", marked(kind="clock", time="01:00"), "owl_glow"), tid="other", name="Other", default=None)
    if tomorrow_first:
        _tmpl(engine, _ch("early", clock(tomorrow_first)), tid="soon", name="Soon", default=None)
        _plan(engine, TOMORROW, template_id="soon")
    await _tick(engine, at(23, 45))
    ok, message = await engine.template_change.ask({"template_id": "other", "when": "next_chapter"}, source="the app")
    assert ok and message == answer


async def test_a_template_change_after_midnight_names_no_tail_of_the_new_template(engine, fake_ha):
    """At 00:30, during the carry-over, today is switched to Other, which has only a chapter marked after midnight: that one
    starts tomorrow and Overnight is not carried into a day with no chapter of its own, so the answer says that nothing runs
    (and does not name Owl as if it were next); nothing is sent."""
    _night(engine, fake_ha)
    _tmpl(engine, _ch("owl", marked(kind="clock", time="01:00"), "owl_glow"), tid="other", name="Other", default=None)
    await _tick(engine, at(23, 45))
    await _tick(engine, at(0, 30, day=23))
    n = len(fake_ha.calls)
    ok, message = await engine.template_change.ask({"template_id": "other"}, source="the app")
    assert ok and message == "Today switched to Other; nothing runs right now"
    assert fake_ha.calls[n:] == [] and engine.last_status.chapter is None


async def _days(engine, first=date(2026, 9, 22), last=date(2026, 9, 24)) -> dict:
    return {v.date: v for v in await day_views.day_views(engine, first, last)}


async def test_the_planners_carry_over_follows_the_night(engine, fake_ha):
    """Overnight (23:30) runs into the 23rd, and Late is marked at 01:00. The 23rd's carry-over is Overnight, until Late starts (not
    until the 23rd's Morning, and not Late, which starts at 01:00); each day's own rows come first and its tails after them, each
    with its own day, today's included."""
    _night(engine, fake_ha)
    await _tick(engine, at(9, 0))
    views = await _days(engine)
    assert [(r.chapter_id, r.tail, r.day) for r in views["2026-09-22"].chapters] == [
        ("morning", False, D),
        ("dusk", False, D),
        ("overnight", False, D),
        ("late", True, D),
    ]
    assert [(r.chapter_id, r.tail, r.day) for r in views["2026-09-23"].chapters][-1] == ("late", True, "2026-09-23")
    carry = views["2026-09-23"].carry_over
    assert (carry.chapter_id, carry.until) == ("overnight", "2026-09-23T01:00:00-07:00")
    assert views["2026-09-24"].carry_over.until == "2026-09-24T01:00:00-07:00"
    # with Late running (the engine's own day): the same, from the status
    await _tick(engine, at(2, 0, day=23))
    today = (await _days(engine, date(2026, 9, 23), date(2026, 9, 23)))["2026-09-23"]
    assert [(r.chapter_id, r.tail) for r in today.chapters] == [("morning", False), ("dusk", False), ("overnight", False), ("late", True)]
    assert today.carry_over.chapter_id == "overnight"


async def test_the_planners_carry_over_is_cut_where_the_night_has_its_rows_end(engine, fake_ha):
    """Overnight ends at 00:30: the next day carries it only until then. A tail marked at 00:00 that ends at 03:00 is the row
    covering midnight, carried until its end, also into a day that runs only a default; a day that runs only a default carries
    no chapter that is not such a tail."""
    _gap_night(
        engine,
        fake_ha,
        _ch("overnight", clock("23:30"), "evening_dark", end=clock("00:30")),
        _ch("late", marked(kind="clock", time="01:00"), "late_glow"),
    )
    await _tick(engine, at(9, 0))
    carry = (await _days(engine))["2026-09-23"].carry_over
    assert (carry.chapter_id, carry.until) == ("overnight", "2026-09-23T00:30:00-07:00")
    # Late at 00:00, ending at 03:00, and the 23rd (Other) runs Morning 08:00 with the default Glow
    t = engine.store.get(KIND_TEMPLATE, "standard_day")
    t["chapters"] = [c for c in t["chapters"] if c["id"] != "overnight"]
    next(c for c in t["chapters"] if c["id"] == "late")["start"] = marked(kind="clock", time="00:00").model_dump()
    next(c for c in t["chapters"] if c["id"] == "late")["end"] = clock("03:00").model_dump()
    engine.store.put(KIND_TEMPLATE, "standard_day", t)
    carry = (await _days(engine))["2026-09-23"].carry_over
    assert (carry.chapter_id, carry.until) == ("late", "2026-09-23T03:00:00-07:00")
    _tmpl(engine, tid="only_default", name="Only default", default="glow")
    _plan(engine, TOMORROW, template_id="only_default")
    carry = (await _days(engine))["2026-09-23"].carry_over
    assert (carry.chapter_id, carry.until) == ("late", "2026-09-23T03:00:00-07:00")  # a tail with an end runs to it
    t["chapters"] = [c for c in t["chapters"] if c["id"] != "late"]
    engine.store.put(KIND_TEMPLATE, "standard_day", t)
    assert (await _days(engine))["2026-09-23"].carry_over is None  # a default-only day carries no chapter


# What the Planner's days gave for this week of days that mark nothing, as recorded before the Planner read a night: a template whose
# last chapter ends at 02:00, a day with a chapter at 00:00, one with a chapter late in the day and a default, one that runs
# only a default, and the day after it.
UNMARKED_WEEK = {
    "2026-09-22": ("overnight", "2026-09-22T02:00:00-07:00"),
    "2026-09-23": ("overnight", "2026-09-23T02:00:00-07:00"),
    "2026-09-24": ("overnight", "2026-09-24T02:00:00-07:00"),
    "2026-09-25": None,
    "2026-09-26": ("noon", "2026-09-26T22:00:00-07:00"),
    "2026-09-27": None,
    "2026-09-28": None,
}


async def test_the_planners_carry_over_for_days_that_mark_nothing_is_what_it_was(engine, fake_ha):
    _configure(engine, fake_ha)
    _def(engine)
    _tmpl(engine, _ch("morning", clock("07:00")), _ch("overnight", clock("23:30"), "day_cloudy", end=clock("02:00")), default=None)
    _tmpl(engine, _ch("zero", clock("00:00")), _ch("noon", clock("12:00")), tid="zero", name="Zero", default=None)
    _tmpl(engine, _ch("late", clock("22:00"), "day_cloudy"), tid="lateonly", name="Lateonly", default="night")
    _tmpl(engine, tid="deflt", name="Deflt", default="night")
    _plan(engine, "2026-09-25", template_id="zero")
    _plan(engine, "2026-09-26", template_id="lateonly")
    _plan(engine, "2026-09-27", template_id="deflt")
    await _tick(engine, at(9, 0))
    views = await day_views.day_views(engine, date(2026, 9, 22), date(2026, 9, 28))
    got = {v.date: (v.carry_over.chapter_id, v.carry_over.until) if v.carry_over else None for v in views}
    assert got == UNMARKED_WEEK
    assert all(
        "since" not in v.carry_over.model_dump() and not any(r.tail or "end_earliest" in r.model_dump() for r in v.chapters)
        for v in views
        if v.carry_over
    )


async def test_the_planners_carry_over_for_the_seed_template_for_a_week(engine, fake_ha):
    """The seed template has a chapter at 00:00 on every day: no day carries anything into it, as always."""
    _configure(engine, fake_ha)
    await _tick(engine, at(9, 0))
    views = await day_views.day_views(engine, date(2026, 9, 22), date(2026, 9, 28))
    assert len(views) == 7 and all(v.carry_over is None for v in views)
    assert all(v.chapters[0].start.endswith("T00:00:00-07:00") and not any(r.tail for r in v.chapters) for v in views)


# ----------------------------------------------------------------------------------------------- a row its night's hold kept


async def _held_past_midnight(engine, fake_ha, overnight_end: ChapterStart | None = None) -> None:
    """The night template with Late marked at 08:00 (after Morning's 07:00: the night does not run it). Last night's Dusk held
    while the meeting was on, keeping Overnight (23:30, not marked) waiting past midnight; the meeting ends at 05:30."""
    _night(engine, fake_ha, marked(kind="clock", time="08:00"))
    t = engine.store.get(KIND_TEMPLATE, "standard_day")
    dusk = next(c for c in t["chapters"] if c["id"] == "dusk")
    dusk["hold"] = ChapterHold(entity_id="binary_sensor.meeting").model_dump()
    if overnight_end is not None:
        next(c for c in t["chapters"] if c["id"] == "overnight")["end"] = overnight_end.model_dump()
    engine.store.put(KIND_TEMPLATE, "standard_day", t)
    fake_ha.set("binary_sensor.meeting", "off")
    await _tick(engine, at(16, 0))
    fake_ha.set("binary_sensor.meeting", "on")
    await _tick(engine, at(23, 35))
    await _tick(engine, at(5, 29, day=23))
    assert _chapter(engine) == "dusk" and engine.last_status.chapter_hold["chapter_id"] == "dusk"
    fake_ha.set("binary_sensor.meeting", "off")


def _entering(engine, name: str) -> list[str]:
    return [m for m in _logged(engine, f"Entering '{name}'")]


async def test_a_row_its_nights_hold_kept_waiting_is_entered_once(engine, fake_ha):
    """Overnight starts at 05:30 when last night's hold lets it go, and is entered once: one Entering line, one send; every
    later tick to 05:40 sends nothing, `applied` and the lamps' night stay as they were, and the journal has one chapter event.
    It is dated by its own day, like the marked rows it runs beside. (In the previous release it was entered again on every
    tick: dated by its start, today, while the tick read it as last night's.)"""
    await _held_past_midnight(engine, fake_ha)
    assert _sent(await _tick(engine, at(5, 30, day=23))) == [CLOUDY] and _chapter(engine) == "overnight"
    applied, night = copy.deepcopy(engine.look_on.record), engine.lamps.night
    assert (applied["date"], applied["chapter_id"]) == (D, "overnight") and night == D
    for m in range(31, 41):
        assert await _tick(engine, at(5, m, day=23)) == [] and _chapter(engine) == "overnight"
    assert engine.look_on.record == applied and engine.lamps.night == night
    assert len(_entering(engine, "Overnight")) == 1
    assert [e["id"] for e in _journal(engine, "chapter") if e["id"] == "overnight"] == ["overnight"]


async def test_a_row_its_nights_hold_kept_waiting_is_not_entered_again_after_a_restart(engine, fake_ha, store, tmp_path):
    await _held_past_midnight(engine, fake_ha)
    await _tick(engine, at(5, 30, day=23))
    applied = copy.deepcopy(engine.look_on.record)
    await engine.stop()
    again = make_engine(store, fake_ha, tmp_path)
    for m in range(35, 41):
        assert _sent(await _tick(again, at(5, m, day=23))) == [] and _chapter(again) == "overnight"
    assert again.look_on.record == applied and _entering(again, "Overnight") == []
    await again.stop()


async def test_a_row_its_nights_hold_kept_waiting_gives_way_to_the_days_first_chapter(engine, fake_ha):
    await _held_past_midnight(engine, fake_ha)
    await _tick(engine, at(5, 30, day=23))
    sent = []
    for m in range(5 * 60 + 31, 7 * 60 + 2, 5):
        sent += _sent(await _tick(engine, at(m // 60, m % 60, day=23)))
    sent += _sent(await _tick(engine, at(7, 0, day=23)))
    assert sent == [SUNNY] and _chapter(engine) == "morning" and len(_entering(engine, "Overnight")) == 1


async def test_a_row_its_nights_hold_kept_waiting_ends_as_usual(engine, fake_ha):
    """Overnight ends at 06:00 (read against its start, 23:30: the next morning's): it is entered once at 05:30 and ends at
    06:00, after which nothing is current until Morning."""
    await _held_past_midnight(engine, fake_ha, overnight_end=clock("06:00"))
    assert _sent(await _tick(engine, at(5, 30, day=23))) == [CLOUDY]
    for m in range(31, 60, 5):
        assert await _tick(engine, at(5, m, day=23)) == [] and _chapter(engine) == "overnight"
    assert await _tick(engine, at(6, 0, day=23)) == [] and _chapter(engine) is None
    for m in range(5, 60, 10):
        assert await _tick(engine, at(6, m, day=23)) == [] and _chapter(engine) is None
    assert len(_entering(engine, "Overnight")) == 1


async def test_a_manual_hold_under_a_row_its_nights_hold_kept_waiting_lasts(engine, fake_ha):
    """A manual hold begun at 05:32 under Overnight is still on at 05:50: no tick is a new chapter (in the previous release every
    tick was, and released it)."""
    await _held_past_midnight(engine, fake_ha)
    await _tick(engine, at(5, 30, day=23))
    _freeze(engine, at(5, 32, day=23))
    engine.hold.begin("The lights were changed by hand")
    for m in range(33, 51):
        assert await _tick(engine, at(5, m, day=23)) == []
    assert engine.hold.active and not _logged(engine, "released at chapter change")
