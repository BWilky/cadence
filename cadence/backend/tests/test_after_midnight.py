"""A start can be marked "after midnight": the chapter then starts on the day after its template's date, and still belongs to
its own day's night (a *tail*). Last night's chapters, its tails included, run in order until the new date's first own
chapter starts; a tail is dated by its own day. A template that marks nothing runs exactly as before: the tick's new step
is never entered for it."""

from __future__ import annotations

import copy

import pytest

from cadence.engine.engine import KIND_RUNTIME, KIND_SCENE, KIND_TEMPLATE, Engine
from cadence.models import CadenceScene, ChapterHold, ChapterStart, SceneLink

from . import test_chapter_ends as ends
from .conftest import make_engine
from .test_away import AWAY_NIGHT
from .test_away import _setup as _away_setup
from .test_chapter_ends import CLOUDY, EVENING, SUNNY, D, _asleep, _ch, _chapter, _journal, _logged, _tick, at, clock, first_start, utc
from .test_default_chapter import TOMORROW, _def, _ends_day, _plan, _tmpl
from .test_engine import _configure, _freeze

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
    step = Engine._the_night

    def counted(self, *args, **kwargs):
        entered.append(args[0])
        return step(self, *args, **kwargs)

    monkeypatch.setattr(Engine, "_the_night", counted)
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
    assert _chapter(engine) == "late" and engine.applied["chapter_id"] == "late"
    assert [e["id"] for e in _journal(engine, "chapter")][-1] == "late"
    assert engine.journal.marks["chapter"][:2] == [D, "late"]  # the journal's chapter mark: the tail's own day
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
    assert (engine.applied["date"], engine.applied["chapter_id"]) == (D, "late")
    assert engine.applied["music"]["key"] == f"{D}|late"  # its music is its own day's
    assert engine.lamps.night == D  # and so is the lamps' night
    _freeze(engine, at(1, 30, day=23))
    engine._begin_hold("The lights were changed by hand")
    applied = copy.deepcopy(engine.applied)
    for minute in range(105, 3 * 60 + 1, 15):  # 01:45 to 03:00
        assert await _tick(engine, at(minute // 60, minute % 60, day=23)) == []  # not a new chapter on each tick
    assert engine.hold.active  # a manual hold begun at 01:30 is still on at 03:00
    assert engine.applied == applied and engine.applied["date"] == D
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
    assert sent == [] and engine.applied is None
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
        assert _chapter(engine) == "overnight" and engine.triggered == {}
    assert engine.last_status.next_chapter["id"] == "late" and engine.last_status.next_chapter["pending_condition"]
    if asleep_at:
        fake_ha.set("binary_sensor.asleep", "on")
        when = at(*asleep_at, day=23)
    else:
        assert await _tick(engine, at(4, 45, day=23)) == []
        when = at(5, 0, day=23)
    assert LATE in await _tick(engine, when)
    assert engine.triggered == {f"{D}|late": when.isoformat()}
    assert engine.store.get(KIND_RUNTIME, "state")["triggered"] == {f"{D}|late": when.isoformat()}
    assert _logged(engine, "'Late' triggered by asleep" + ("" if asleep_at else " (hard start reached)"))
    assert _chapter(engine) == "late" and engine.applied["date"] == D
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
    assert engine.triggered == {} and not _logged(engine, "triggered")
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
    assert eng.triggered == {} and not _logged(eng, "triggered")
    assert not (store.get(KIND_RUNTIME, "state") or {}).get("triggered")
    fake_ha.connected.set()
    eng._on_connection(True)
    assert EVENING in await _tick(eng, at(18, 5))
    assert _chapter(eng) == "dusk" and eng.triggered == {}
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
    assert eng.released == {} and not _logged(eng, "hold released")
    assert not (store.get(KIND_RUNTIME, "state") or {}).get("released")
    fake_ha.connected.set()
    eng._on_connection(True)
    assert EVENING in await _tick(eng, at(18, 5))
    fake_ha.set("binary_sensor.lounge", "on")
    assert LATE in await _tick(eng, at(0, 30, day=23))
    for when in (at(0, 50, day=23), at(1, 30, day=23)):
        assert await _tick(eng, when) == []
        assert _chapter(eng) == "late" and f"{D}|late" not in eng.released  # Owl held back
    await eng.stop()


async def test_last_nights_waiting_tail_keeps_todays_records(engine, fake_ha):
    """Late waits for the building to be asleep, from 00:30, marked after midnight. When it fires at 02:00 the records are
    pruned as of today, not of last night: a key of today (a hold released, music that failed) is kept."""
    fake_ha.set("binary_sensor.asleep", "off")
    _night(engine, fake_ha, marked(kind="asleep", earliest="00:30", latest="05:00"))
    _asleep(engine)
    await _tick(engine, at(23, 35))
    await _tick(engine, at(0, 40, day=23))
    engine.released[f"{TOMORROW}|morning"] = at(0, 40, day=23).isoformat()
    engine.music_failed[f"{TOMORROW}|morning"] = "refused"
    fake_ha.set("binary_sensor.asleep", "on")
    assert LATE in await _tick(engine, at(2, 0, day=23))
    assert engine.triggered == {f"{D}|late": at(2, 0, day=23).isoformat()}
    assert f"{TOMORROW}|morning" in engine.released and f"{TOMORROW}|morning" in engine.music_failed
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
    applied = copy.deepcopy(again.applied)
    await again.stop()
    third = make_engine(store, fake_ha, tmp_path)
    assert await _tick(third, at(1, 30, day=23)) == []
    assert _chapter(third) == "late" and third.applied == applied
    assert "switch.led_late" in third.active_leds  # the look on is watched again: it is the one the tick runs
    assert await _tick(third, at(1, 45, day=23)) == [] and third.applied == applied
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
    before."""
    _night(engine, fake_ha, None, _ch("owl", marked(kind="clock", time="02:00"), "owl_glow", end=clock("04:00")))
    _def(engine, "glow", "Glow", "evening_dark")
    off = [_ch("rest", clock("09:00"), enabled=False), _ch("wee", marked(kind="clock", time="03:30"), "late_glow")]
    _tmpl(engine, *(off if today == "switched off" else ()), tid="quiet", name="Quiet", default=None if today == "nothing" else "glow")
    _plan(engine, TOMORROW, template_id="quiet")
    under = None if today == "nothing" else "default:glow"
    await _tick(engine, at(23, 35))
    assert engine.last_status.next_chapter["id"] == "owl"  # not Late, which has no end: the new date will not carry it
    sent = await _tick(engine, at(0, 30, day=23))
    assert _chapter(engine) == under and (EVENING in sent) == bool(under)
    assert await _tick(engine, at(1, 30, day=23)) == [] and _chapter(engine) == under
    assert engine.last_status.next_chapter["id"] == "owl"
    assert _sent(await _tick(engine, at(2, 30, day=23))) == [OWL]
    assert _chapter(engine) == "owl" and engine.applied["date"] == D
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
    ok, message = await engine.swap_template({"template_id": "other"}, source="the app")
    assert ok and message.endswith("its first chapter has not started yet")
    assert fake_ha.calls[n:] == [] and _chapter(engine) == "late"
    assert await _tick(engine, at(6, 59, day=23)) == []
    assert _chapter(engine) == "late" and engine.last_status.next_chapter["id"] == "bright"
    assert EVENING in await _tick(engine, at(7, 0, day=23))
    assert _chapter(engine) == "bright" and engine.applied["date"] == TOMORROW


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
    engine._begin_hold("The lights were changed by hand")
    assert engine.hold.until == NIGHT_ENDS  # held until the night ends, where the hold is released
    engine.release_hold()
    await _tick(engine, at(7, 30, day=23))
    st = engine.last_status
    assert st.chapter["id"] == "morning" and st.next_chapter["id"] == "dusk"
    assert (st.carry_over.chapter_id, st.carry_over.until) == ("late", NIGHT_ENDS)  # the night, as the day's carry-over

