"""A chapter can end before the next one starts: a fixed end (clock or sun), or an end that waits (asleep, a sensor, the
chapter's motion going quiet). After an end nothing is current, as before a day's first chapter with nothing carried
over, until the next chapter starts. A template whose chapters have no ends runs exactly as before."""

from __future__ import annotations

import asyncio
import copy
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from cadence.engine.by_hand import hands
from cadence.engine.engine import KIND_PLAN, KIND_TEMPLATE, Engine
from cadence.engine.timetable import timetable as timetable_module
from cadence.engine.timetable.ends import Ends
from cadence.engine.timetable.timetable import Timetable
from cadence.models import Chapter, ChapterHold, ChapterMusic, ChapterStart, DayPlan, MusicAction, Template, Variant, VariantCondition
from cadence.seed import load_seed
from cadence.services import commands, day_views
from cadence.store import KIND_RUNTIME, Store

from .conftest import FakeHA, make_engine
from .test_engine import TZ, _configure, _freeze
from .test_presence import OFF_LED, _block
from .test_presence import _setup as _presence_setup
from .test_storylines import _storyline

D = "2026-09-22"
SUNNY = ("scene", "turn_on", {"entity_id": "scene.day_sunny"}, None)
CLOUDY = ("scene", "turn_on", {"entity_id": "scene.day_cloudy"}, None)
EVENING = ("scene", "turn_on", {"entity_id": "scene.evening"}, None)


def at(h, m=0, day=22):
    return datetime(2026, 9, day, h, m, tzinfo=TZ)


def clock(hhmm: str) -> ChapterStart:
    return ChapterStart(kind="clock", time=hhmm)


def _ch(cid: str, start: ChapterStart, scene: str = "day_sunny", *, end: ChapterStart | None = None, **fields) -> Chapter:
    variants = fields.pop("variants", None) or [Variant(key="on", label="On", scene_ids=[scene])]
    return Chapter(id=cid, name=cid.capitalize(), start=start, end=end, variants=variants, **fields)


def _template(engine, *chapters: Chapter) -> None:
    """The day's template (the starter's default, `standard_day`), written out in full."""
    engine.store.put(KIND_TEMPLATE, "standard_day", Template(id="standard_day", name="Ends", chapters=list(chapters)).model_dump())


async def _tick(engine, when: datetime) -> list:
    """One tick at `when`: the calls it made."""
    n = len(engine.ha.calls)
    _freeze(engine, when)
    await engine.tick()
    return engine.ha.calls[n:]


def _chapter(engine) -> str | None:
    st = engine.last_status.chapter
    return st["id"] if st else None


def _logged(engine, text: str) -> list[str]:
    return [e["entry"]["message"] for e in engine.events if e.get("type") == "log" and text in e["entry"]["message"]]


def _journal(engine, type_: str) -> list[dict]:
    return [e for e in engine.day_journal.record.events if e["type"] == type_]


def _asleep(engine) -> None:
    s = engine.settings()
    s.asleep_entity = "binary_sensor.asleep"
    engine.save_settings(s)


# ----------------------------------------------------------------------------------------------- no ends: as before


def _fresh(tmp_path, name: str) -> tuple[Engine, FakeHA, Store]:
    """An engine of its own, on the starter seed, as the `engine` and `fake_ha` fixtures make one."""
    store = Store(tmp_path / f"{name}.db")
    load_seed(store, "starter")
    ha = FakeHA()
    ha.set("sun.sun", "above_horizon", elevation=30.0)
    ha.set("sensor.lux", "500", device_class="illuminance")
    ha.set("binary_sensor.motion", "off", _age_s=3600)
    for led in ("switch.led_day_sunny", "switch.led_day_cloudy", "switch.led_evening"):
        ha.set(led, "off")
    ha.set("binary_sensor.asleep", "off")
    ha.set("binary_sensor.occ", "off", _age_s=3600)
    ha.set("binary_sensor.lounge", "off")
    eng = make_engine(store, ha, tmp_path)
    _configure(eng, ha)
    _asleep(eng)
    return eng, ha, store


def _late_day(engine) -> None:
    """A template with no 00:00 chapter, so yesterday's last chapter is carried over into the morning; with a start that
    waits on a sensor, one that waits for the building to be asleep, a chapter hold, and looks that follow the sky."""
    sky = [
        Variant(key="sunny", label="Sunny", when=VariantCondition(sky=["sunny"]), scene_ids=["day_sunny"]),
        Variant(key="cloudy", label="Cloudy", scene_ids=["day_cloudy"]),
    ]
    _template(
        engine,
        _ch("morning", clock("07:00"), variants=sky, fade_minutes=20),
        _ch("coffee", ChapterStart(kind="sensor", entity_id="binary_sensor.occ", earliest="08:00", latest="09:00"), "day_cloudy"),
        _ch("evening", clock("18:00"), "evening_dark", hold=ChapterHold(entity_id="binary_sensor.lounge", latest="01:30")),
        _ch("late", ChapterStart(kind="asleep", earliest="21:00", latest="01:00"), "day_cloudy"),
    )


async def _whole_day(tmp_path, name: str, *, late: bool) -> list[dict]:
    """Tick every 15 minutes from 00:00 to 03:00 the next morning, with a sensor start, a manual hold, a restart, a sky
    change, a chapter hold and the building falling asleep on the way. What each tick leaves: the calls it made in order,
    the Activity lines it wrote, `applied`, the status's chapter, look, next chapter, carry-over, manual hold, chapter hold
    and timeline, the journal and the saved runtime record."""
    hands.forget_own()
    eng, ha, store = _fresh(tmp_path, name)
    if late:
        _late_day(eng)
    out = []
    when = at(0, 0)
    while when <= at(3, 0, day=23):
        hhmm = when.strftime("%d %H:%M")
        if hhmm == "22 08:30":
            ha.set("binary_sensor.occ", "on")
        elif hhmm == "22 09:30":
            _freeze(eng, when)
            eng.hold.begin("The lights were changed by hand")
        elif hhmm == "22 12:00":  # a restart
            await eng.stop()
            eng = make_engine(store, ha, tmp_path)
        elif hhmm == "22 14:00":
            ha.set("sensor.lux", "100", device_class="illuminance")
        elif hhmm == "22 20:00":
            ha.set("binary_sensor.lounge", "on")
        elif hhmm == "22 22:00":
            ha.set("binary_sensor.asleep", "on")
        elif hhmm == "22 23:30":
            ha.set("binary_sensor.lounge", "off")
        said = len(eng.events)
        calls = await _tick(eng, when)
        st = eng.last_status
        out.append(
            {
                "at": when.isoformat(),
                "calls": calls,
                "activity": [
                    (e["entry"]["level"], e["entry"]["kind"], e["entry"]["message"], e["entry"]["detail"])
                    for e in eng.events[said:]
                    if e.get("type") == "log"
                ],
                "applied": copy.deepcopy(eng.look_on.record),
                "chapter": st.chapter,
                "variant": st.variant,
                "next": st.next_chapter,
                "carry_over": st.carry_over.model_dump() if st.carry_over else None,
                "hold": st.hold.model_dump(),
                "chapter_hold": st.chapter_hold,
                "timeline": [r.model_dump() for r in st.timeline],
                "journal": eng.day_journal.record.dump(),
                "saved": store.get(KIND_RUNTIME, "state"),
            }
        )
        when += timedelta(minutes=15)
    await eng.stop()
    return out


async def test_with_no_ends_the_ends_step_is_never_entered_and_nothing_ended_is_saved(tmp_path, monkeypatch):
    """What this proves: for a template whose chapters have no ends, the gate in front of the tick's ends step stays
    closed all day (the step is never entered), forcing the gate shut changes nothing the day sends, says, records or
    saves, and no `ended` is ever saved. It does not compare with an earlier release: `tests/test_as_before.py` does, against
    days recorded on 0.30.0, which ran them as 0.22.0 did."""
    entered = []
    step = Timetable._chapter_ends

    def counted(self, *args, **kwargs):
        entered.append(args)
        return step(self, *args, **kwargs)

    monkeypatch.setattr(Timetable, "_chapter_ends", counted)
    for late in (False, True):  # the starter day, with its 00:00 chapter; a day carried over from yesterday
        with monkeypatch.context() as off:
            off.setattr(timetable_module, "has_ends", lambda rows: False)  # the tick's new step forced off
            before = await _whole_day(tmp_path, f"off{late}", late=late)
        now = await _whole_day(tmp_path, f"on{late}", late=late)
        assert now == before
        assert any(t["calls"] for t in now) and any(t["activity"] for t in now)  # (a day that sent and said something)
        if late:  # (yesterday's last chapter carried into the morning, and today's into the next)
            assert all(t["carry_over"] for t in now[:4]) and now[-1]["chapter"]["id"] == "late" and now[-1]["carry_over"]
            assert any(t["chapter_hold"] for t in now)  # (the evening's hold kept the late chapter waiting)
        assert all("ended" not in t["saved"] for t in now)  # the record is the one 0.22.0 saved
    assert entered == []  # no chapter has an end: the step is never entered


# ----------------------------------------------------------------------------------------------- fixed ends


async def test_a_clock_end_leaves_nothing_current(engine, fake_ha):
    _configure(engine, fake_ha)
    fake_ha.lutron_scenes = {"scene.day_cloudy": ["light.bar"]}
    _template(engine, _ch("day", clock("08:00"), end=clock("12:00")), _ch("evening", clock("18:00"), "day_cloudy", fade_minutes=10))
    assert SUNNY in await _tick(engine, at(11, 0))
    assert _chapter(engine) == "day"
    assert await _tick(engine, at(12, 5)) == []  # nothing sent at the end
    assert engine.last_status.chapter is None and engine.last_status.variant is None
    assert engine.last_status.next_chapter["id"] == "evening"
    assert engine.look_on.record["chapter_id"] == "day"  # the building stays as the chapter left it
    assert _logged(engine, "'Day' ended")
    assert not engine.lamps.running
    # The next chapter starts on time, as a chapter change: its look, over its own fade.
    calls = await _tick(engine, at(18, 0))
    assert ("lutron_scene_fade", "fade_to_scene", None, {"scene": "scene.day_cloudy", "duration": 600}) in calls
    assert _chapter(engine) == "evening" and engine.look_on.record["chapter_id"] == "evening"
    assert [e["id"] for e in _journal(engine, "chapter")][-1] == "evening"


async def test_the_look_is_not_sent_again_after_the_end(engine, fake_ha):
    _configure(engine, fake_ha)
    sky = [
        Variant(key="sunny", label="Sunny", when=VariantCondition(sky=["sunny"]), scene_ids=["day_sunny"]),
        Variant(key="cloudy", label="Cloudy", scene_ids=["day_cloudy"]),
    ]
    _template(engine, _ch("day", clock("08:00"), end=clock("12:00"), variants=sky), _ch("evening", clock("18:00"), "evening_dark"))
    s = engine.settings()
    s.sky.smooth_minutes = 0
    s.sky.min_stay_minutes = 0
    engine.save_settings(s)
    assert SUNNY in await _tick(engine, at(11, 0))
    applied = copy.deepcopy(engine.look_on.record)
    await _tick(engine, at(12, 5))
    fake_ha.set("sensor.lux", "100", device_class="illuminance")  # the look would change, were the chapter running
    fake_ha.set("binary_sensor.motion", "on")
    for when in (at(12, 20), at(13, 0), at(15, 0), at(17, 59)):
        assert await _tick(engine, when) == []
        assert engine.last_status.chapter is None
    assert engine.look_on.record == applied


async def test_apply_again_after_an_end_finds_nothing_to_apply(engine, fake_ha):
    """"Re-apply the current chapter" (the Now page's button; the `apply` command naming no chapter) after Day has ended,
    with no default: nothing is current, so the answer is the one before a day's first chapter, and nothing of the ended
    chapter is sent, its music included. The same after a waiting end that came."""
    _configure(engine, fake_ha)
    door = ChapterStart(kind="sensor", entity_id="binary_sensor.door", to_state="off")
    for day, end, after in ((22, clock("12:00"), at(12, 5)), (23, door, at(10, 5, day=23))):
        fake_ha.set("binary_sensor.door", "on")
        music = ChapterMusic(plays=[MusicAction(kind="play_playlist", entity_id="media_player.hall", media_content_id="spotify:playlist:A")])
        _template(engine, _ch("day", clock("08:00"), end=end, music=music), _ch("evening", clock("18:00"), "evening_dark"))
        assert SUNNY in await _tick(engine, at(9, 0, day=day))
        await asyncio.sleep(0.05)  # (its music, started in tasks of its own)
        fake_ha.set("binary_sensor.door", "off")
        assert await _tick(engine, after) == [] and _chapter(engine) is None
        applied = copy.deepcopy(engine.look_on.record)
        n = len(fake_ha.calls)
        _freeze(engine, after + timedelta(minutes=5))
        assert not await engine.by_request.look(None, None)
        assert not await commands.handle(engine, {"command": "apply"})
        assert engine.last_command["message"] == "Nothing to apply"
        await asyncio.sleep(0.05)
        assert fake_ha.calls[n:] == [] and engine.look_on.record == applied
        assert await _tick(engine, after + timedelta(minutes=6)) == []


async def test_apply_again_with_no_ends_answers_as_before(engine, fake_ha):
    """With no chapter that ends, the chapter re-applied is the one started last, as before: nothing before the day's first
    chapter, the running chapter's look after it."""
    _configure(engine, fake_ha)
    _template(engine, _ch("day", clock("08:00")), _ch("evening", clock("18:00"), "evening_dark"))
    engine.store.put(KIND_PLAN, "2026-09-21", DayPlan(date="2026-09-21", chapters=[]).model_dump())  # nothing carried
    await _tick(engine, at(5, 0))
    _freeze(engine, at(5, 5))
    assert not await engine.by_request.look(None, None)
    await _tick(engine, at(12, 0))
    n = len(fake_ha.calls)
    _freeze(engine, at(12, 5))
    assert await engine.by_request.look(None, None)
    assert SUNNY in fake_ha.calls[n:] and (engine.look_on.record["chapter_id"], engine.look_on.record["date"]) == ("day", D)
    assert _journal(engine, "applied")[-1]["name"] == "Day"


async def test_a_start_beats_an_end(engine, fake_ha):
    _configure(engine, fake_ha)
    _template(engine, _ch("day", clock("08:00"), end=clock("14:00")), _ch("lunch", clock("12:00"), "day_cloudy"))
    await _tick(engine, at(9, 0))
    assert CLOUDY in await _tick(engine, at(12, 0))
    assert _chapter(engine) == "lunch"
    assert await _tick(engine, at(14, 5)) == []
    assert _chapter(engine) == "lunch"  # the day's end was never used


async def test_a_waiting_end_is_not_armed_once_the_next_chapter_starts(engine, fake_ha):
    _configure(engine, fake_ha)
    fake_ha.set("binary_sensor.door", "on")
    door = ChapterStart(kind="sensor", entity_id="binary_sensor.door", to_state="off")
    _template(engine, _ch("day", clock("08:00"), end=door), _ch("lunch", clock("12:00"), "day_cloudy"))
    await _tick(engine, at(9, 0))
    await _tick(engine, at(12, 5))
    fake_ha.set("binary_sensor.door", "off")
    assert await _tick(engine, at(12, 10)) == []
    assert _chapter(engine) == "lunch"
    assert engine.remembered.ended == {}
    day = next(r for r in engine.last_status.timeline if r.chapter_id == "day")
    assert day.end is None and day.end_pending  # it never came


# ----------------------------------------------------------------------------------------------- waiting ends


async def test_an_asleep_end_fires_when_the_building_is_asleep(engine, fake_ha):
    _configure(engine, fake_ha)
    _asleep(engine)
    fake_ha.set("binary_sensor.asleep", "on")  # asleep already, before the end is armed
    asleep = ChapterStart(kind="asleep", earliest="21:00", latest="01:00")
    _template(engine, _ch("morning", clock("07:00"), "day_cloudy"), _ch("evening", clock("18:00"), end=asleep))
    assert SUNNY in await _tick(engine, at(18, 0))
    await _tick(engine, at(20, 55))
    assert _chapter(engine) == "evening"  # not before its earliest
    assert engine.remembered.ended == {}
    assert await _tick(engine, at(21, 5)) == []
    assert engine.last_status.chapter is None
    assert engine.remembered.ended == {f"{D}|evening": at(21, 5).isoformat()}
    assert _logged(engine, "'Evening' ended by asleep")


async def test_a_waiting_end_fires_at_its_latest(engine, fake_ha):
    _configure(engine, fake_ha)
    fake_ha.set("binary_sensor.door", "on")
    door = ChapterStart(kind="sensor", entity_id="binary_sensor.door", to_state="off", earliest="21:00", latest="23:00")
    _template(engine, _ch("morning", clock("07:00"), "day_cloudy"), _ch("evening", clock("18:00"), end=door))
    await _tick(engine, at(22, 59))
    assert _chapter(engine) == "evening"
    assert await _tick(engine, at(23, 5)) == []
    assert engine.last_status.chapter is None
    assert engine.remembered.ended == {f"{D}|evening": at(23, 0).isoformat()}  # the hard end, not the tick that saw it
    assert _logged(engine, "(hard end reached)")


async def test_a_sensor_end_wakes_the_tick(engine, fake_ha):
    _configure(engine, fake_ha)
    fake_ha.set("binary_sensor.door", "on")
    door = ChapterStart(kind="sensor", entity_id="binary_sensor.door", to_state="off")
    _template(engine, _ch("morning", clock("07:00"), "day_cloudy"), _ch("evening", clock("18:00"), end=door))
    await _tick(engine, at(21, 30))
    _freeze(engine, at(21, 31))
    engine._wake.clear()
    await fake_ha.fire("binary_sensor.door", "off")
    assert engine._wake.is_set()  # the next tick comes now, not in 15 seconds
    await engine.tick()
    assert engine.last_status.chapter is None
    assert engine.remembered.ended == {f"{D}|evening": at(21, 31).isoformat()}


async def test_a_sensor_that_cannot_be_read_ends_nothing(engine, fake_ha):
    _configure(engine, fake_ha)
    door = ChapterStart(kind="sensor", entity_id="binary_sensor.door", to_state="off")
    _template(engine, _ch("morning", clock("07:00"), "day_cloudy"), _ch("evening", clock("18:00"), end=door))
    fake_ha.set("binary_sensor.door", "unavailable")
    await _tick(engine, at(21, 30))
    assert _chapter(engine) == "evening" and engine.remembered.ended == {}


async def test_a_motion_end_fires_when_the_chapters_motion_goes_quiet(engine, fake_ha):
    _configure(engine, fake_ha)
    fake_ha.set("binary_sensor.hall", "on")
    quiet = ChapterStart(kind="motion")  # no earliest: armed from the chapter's start
    hall = _ch("hall", clock("08:00"), end=quiet, motion_entity="binary_sensor.hall", motion_hold_minutes=0)
    _template(engine, hall, _ch("evening", clock("18:00")))
    await _tick(engine, at(8, 0))
    await _tick(engine, at(9, 0))
    assert _chapter(engine) == "hall"  # motion seen: it runs on
    fake_ha.set("binary_sensor.hall", "off")
    await _tick(engine, at(9, 15))
    assert engine.last_status.chapter is None
    assert engine.remembered.ended == {f"{D}|hall": at(9, 15).isoformat()}


async def test_a_motion_end_waits_while_motion_cannot_be_read(engine, fake_ha):
    _configure(engine, fake_ha)
    quiet = ChapterStart(kind="motion")
    hall = _ch("hall", clock("08:00"), end=quiet, motion_entity="binary_sensor.hall", motion_hold_minutes=0)
    _template(engine, hall, _ch("evening", clock("18:00")))
    await _tick(engine, at(9, 0))  # binary_sensor.hall is not known to Home Assistant
    assert _chapter(engine) == "hall" and engine.remembered.ended == {}


async def test_a_waiting_end_with_no_earliest_can_end_its_chapter_as_it_starts(engine, fake_ha):
    """Armed from the chapter's start: when its condition already holds then, the chapter ends at once and its look is
    never sent (the reading that sends less)."""
    _configure(engine, fake_ha)
    fake_ha.set("binary_sensor.door", "off")
    door = ChapterStart(kind="sensor", entity_id="binary_sensor.door", to_state="off")
    _template(engine, _ch("morning", clock("07:00"), "day_cloudy"), _ch("evening", clock("18:00"), "evening_dark", end=door))
    await _tick(engine, at(17, 0))
    assert EVENING not in await _tick(engine, at(18, 0))
    assert engine.last_status.chapter is None


async def test_an_end_that_fired_survives_a_restart(engine, fake_ha, store, tmp_path):
    _configure(engine, fake_ha)
    fake_ha.set("binary_sensor.door", "on")
    door = ChapterStart(kind="sensor", entity_id="binary_sensor.door", to_state="off")
    motion = [
        Variant(key="motion", label="Motion", when=VariantCondition(motion=True), scene_ids=["day_cloudy"]),
        Variant(key="quiet", label="Quiet", scene_ids=["day_sunny"]),
    ]
    _template(engine, _ch("day", clock("08:00"), end=door, variants=motion), _ch("evening", clock("18:00"), "evening_dark"))
    assert SUNNY in await _tick(engine, at(9, 0))
    fake_ha.set("binary_sensor.door", "off")
    await _tick(engine, at(10, 0))
    assert engine.last_status.chapter is None
    assert store.get(KIND_RUNTIME, "state")["ended"] == {f"{D}|day": at(10, 0).isoformat()}
    # The door is open again, and someone walks by: were the end forgotten, Day would be back with its motion look.
    fake_ha.set("binary_sensor.door", "on")
    fake_ha.set("binary_sensor.motion", "on")
    await engine.stop()
    again = make_engine(store, fake_ha, tmp_path)
    assert await _tick(again, at(10, 15)) == []
    assert again.last_status.chapter is None
    day = next(r for r in again.last_status.timeline if r.chapter_id == "day")
    assert day.end == at(10, 0).isoformat() and not day.end_pending


async def test_ended_is_kept_for_today_and_yesterday_only(engine, fake_ha):
    _configure(engine, fake_ha)
    fake_ha.set("binary_sensor.door", "off")
    engine.remembered.ended = {"2026-09-20|day": at(10, 0, day=20).isoformat(), "2026-09-21|day": at(10, 0, day=21).isoformat()}
    door = ChapterStart(kind="sensor", entity_id="binary_sensor.door", to_state="off", earliest="09:00")
    _template(engine, _ch("day", clock("08:00"), end=door), _ch("evening", clock("18:00"), "evening_dark"))
    await _tick(engine, at(9, 30))
    assert engine.remembered.ended == {"2026-09-21|day": at(10, 0, day=21).isoformat(), f"{D}|day": at(9, 30).isoformat()}


# ----------------------------------------------------------------------------------------------- after midnight


def _late_end(engine, end: ChapterStart) -> None:
    """No 00:00 chapter: yesterday's 23:30 chapter is carried into the morning, until 07:00 or its end."""
    _template(engine, _ch("morning", clock("07:00"), "day_cloudy"), _ch("late", clock("23:30"), "evening_dark", end=end))


async def test_yesterdays_chapter_ends_after_midnight(engine, fake_ha):
    _configure(engine, fake_ha)
    _late_end(engine, clock("02:00"))
    assert EVENING in await _tick(engine, at(23, 45))
    assert await _tick(engine, at(1, 0, day=23)) == []
    assert _chapter(engine) == "late"  # carried over from yesterday
    assert engine.last_status.carry_over.until == at(2, 0, day=23).isoformat()  # until its end, not the first chapter
    assert await _tick(engine, at(2, 5, day=23)) == []
    assert engine.last_status.chapter is None
    assert CLOUDY in await _tick(engine, at(7, 0, day=23))
    assert _chapter(engine) == "morning"


async def test_a_carry_over_that_ended_last_night_is_none(engine, fake_ha):
    _configure(engine, fake_ha)
    _late_end(engine, clock("23:50"))
    await _tick(engine, at(23, 45))
    await _tick(engine, at(23, 55))
    assert engine.last_status.chapter is None
    assert await _tick(engine, at(1, 0, day=23)) == []
    assert engine.last_status.chapter is None and engine.last_status.carry_over is None


async def test_the_planners_day_after_a_waiting_end_carries_it_no_later_than_its_latest(engine, fake_ha):
    """The Planner's days: the day after a chapter whose end waits carries that chapter into the morning until the end's
    hard latest at the most, not on to the day's first start; one whose latest comes before midnight is not carried."""
    from datetime import date

    _configure(engine, fake_ha)
    fake_ha.set("binary_sensor.door", "on")
    door = ChapterStart(kind="sensor", entity_id="binary_sensor.door", to_state="off", earliest="23:00", latest="01:00")
    for latest, until in (("01:00", at(1, 0, day=23).isoformat()), ("23:30", None)):
        _template(engine, _ch("morning", clock("07:00")), _ch("late", clock("22:00"), "evening_dark", end=door.model_copy(update={"latest": latest})))
        await _tick(engine, at(9, 0))
        views = {v.date: v for v in await day_views.day_views(engine, date(2026, 9, 22), date(2026, 9, 23))}
        carry = views["2026-09-23"].carry_over
        assert (carry.until if carry else None) == until, latest


async def test_yesterdays_waiting_end_is_remembered_under_yesterday(engine, fake_ha, store, tmp_path):
    _configure(engine, fake_ha)
    fake_ha.set("binary_sensor.door", "on")
    _late_end(engine, ChapterStart(kind="sensor", entity_id="binary_sensor.door", to_state="off"))
    await _tick(engine, at(23, 45))
    await _tick(engine, at(0, 30, day=23))
    assert _chapter(engine) == "late"
    fake_ha.set("binary_sensor.door", "off")
    assert await _tick(engine, at(1, 0, day=23)) == []
    assert engine.last_status.chapter is None
    assert engine.remembered.ended == {f"{D}|late": at(1, 0, day=23).isoformat()}  # the chapter's own day
    fake_ha.set("binary_sensor.door", "on")
    await engine.stop()
    again = make_engine(store, fake_ha, tmp_path)
    assert await _tick(again, at(1, 15, day=23)) == []
    assert again.last_status.chapter is None


# ----------------------------------------------------------------------------------------------- holds


async def test_an_end_releases_a_manual_hold(engine, fake_ha):
    _configure(engine, fake_ha)
    _template(engine, _ch("day", clock("08:00"), end=clock("12:00")), _ch("evening", clock("18:00"), "evening_dark"))
    await _tick(engine, at(9, 0))
    _freeze(engine, at(9, 30))
    engine.hold.begin("The lights were changed by hand")
    await _tick(engine, at(11, 0))
    assert engine.hold.active
    assert await _tick(engine, at(12, 5)) == []
    assert not engine.hold.active
    assert _logged(engine, "Manual hold released at chapter change")
    assert [e["why"] for e in _journal(engine, "hold_released")] == ["chapter"]


async def test_a_hold_begun_after_the_end_lasts_until_the_next_chapter(engine, fake_ha):
    """Nothing is current after the end, as before a day's first chapter: a hold begun then is released by the next
    chapter, as it would be there."""
    _configure(engine, fake_ha)
    _template(engine, _ch("day", clock("08:00"), end=clock("12:00")), _ch("evening", clock("18:00"), "evening_dark"))
    await _tick(engine, at(9, 0))
    await _tick(engine, at(12, 5))
    _freeze(engine, at(13, 0))
    engine.hold.begin("The lights were changed by hand")
    await _tick(engine, at(13, 15))
    assert engine.hold.active
    assert EVENING in await _tick(engine, at(18, 0))
    assert not engine.hold.active


async def _hold_under(engine, when, *chapters: Chapter) -> None:
    """The template `chapters`, a tick at `when`, and a hold begun by hand five minutes later; it says its line."""
    engine.hold.release()
    _template(engine, *chapters)
    await _tick(engine, when)
    _freeze(engine, when + timedelta(minutes=5))
    engine.hold.begin("The lights were changed by hand")


async def test_a_hold_is_announced_until_the_end_when_that_comes_first(engine, fake_ha):
    """A hold that is not timed lasts until whichever comes first, the chapter's fixed end or the next chapter's start; with
    a waiting end that can come first, until the chapter ends. It never names a time already past."""
    _configure(engine, fake_ha)
    evening = _ch("evening", clock("18:00"), "evening_dark")
    # A fixed end before the next start: until the end.
    await _hold_under(engine, at(9, 0), _ch("day", clock("08:00"), end=clock("12:00")), evening)
    assert (engine.hold.until, engine.hold.timed) == (at(12, 0).isoformat(), False)
    assert _logged(engine, "The lights were changed by hand: holding until 12:00")
    assert _journal(engine, "hold")[-1]["until"] == at(12, 0).isoformat()
    # The next start before the end: a start beats an end.
    await _hold_under(engine, at(9, 0), _ch("day", clock("08:00"), end=clock("19:00")), evening)
    assert engine.hold.until == at(18, 0).isoformat()
    # A waiting end that can come first: when is not known.
    fake_ha.set("binary_sensor.door", "on")
    door = ChapterStart(kind="sensor", entity_id="binary_sensor.door", to_state="off")
    await _hold_under(engine, at(9, 0), _ch("day", clock("08:00"), end=door), evening)
    assert engine.hold.until is None
    assert _logged(engine, "The lights were changed by hand: holding until the chapter ends")
    # A waiting end that cannot come before the next start: until the next start, as before.
    late_door = door.model_copy(update={"earliest": "19:00"})
    await _hold_under(engine, at(9, 0), _ch("day", clock("08:00"), end=late_door), evening)
    assert engine.hold.until == at(18, 0).isoformat()
    # The chapter's own hold keeps Wind down (22:00) waiting: its start is past and not known.
    fake_ha.set("binary_sensor.lounge", "on")
    lounge = ChapterHold(entity_id="binary_sensor.lounge", latest="01:30")
    wind = _ch("wind", clock("22:00"), "day_cloudy")
    await _hold_under(engine, at(22, 30), _ch("late", clock("20:00"), "evening_dark", hold=lounge, end=clock("23:00")), wind)
    assert engine.last_status.chapter_hold and engine.hold.until == at(23, 0).isoformat()  # the end, not 22:00
    await _hold_under(engine, at(22, 30), _ch("late", clock("20:00"), "evening_dark", hold=lounge, end=door), wind)
    assert engine.hold.until is None and _logged(engine, "holding until the chapter ends")
    # With no end, as before (it names Wind down's start, though it has passed).
    await _hold_under(engine, at(22, 30), _ch("late", clock("20:00"), "evening_dark", hold=lounge), wind)
    assert engine.hold.until == at(22, 0).isoformat()
    # A timed hold keeps its minutes.
    await _hold_under(engine, at(9, 0), _ch("day", clock("08:00"), end=clock("12:00"), on_hand_change="hold_for", hold_minutes=30), evening)
    assert (engine.hold.until, engine.hold.timed) == (at(9, 35).isoformat(), True)


async def test_a_hold_begun_just_after_an_end_is_not_announced_until_a_time_already_past(engine, fake_ha):
    """The last tick saw Day running to 12:00; a change by hand comes at 12:00:03, before the next tick. The end has
    passed: the hold is announced as for a chapter with no end, until the next chapter, and lasts until then."""
    _configure(engine, fake_ha)
    _template(engine, _ch("day", clock("08:00"), end=clock("12:00")), _ch("evening", clock("18:00"), "evening_dark"))
    await _tick(engine, at(11, 59) + timedelta(seconds=58))
    _freeze(engine, at(12, 0) + timedelta(seconds=3))
    engine.hold.begin("The lights were changed by hand")
    assert engine.hold.until == at(18, 0).isoformat()
    assert _logged(engine, "The lights were changed by hand: holding until 18:00")
    assert not _logged(engine, "holding until 12:00")
    for when in (at(12, 1), at(15, 0)):
        await _tick(engine, when)
        assert engine.hold.active and engine.hold.until == at(18, 0).isoformat()
    await _tick(engine, at(18, 1))
    assert not engine.hold.active  # released when Evening starts
    # A waiting end whose hard latest (12:00) passed before the next tick: not "until the chapter ends" either.
    engine.hold.release()
    fake_ha.set("binary_sensor.door", "on")
    door = ChapterStart(kind="sensor", entity_id="binary_sensor.door", to_state="off", latest="12:00")
    _template(engine, _ch("day", clock("08:00"), end=door), _ch("evening", clock("18:00"), "evening_dark"))
    await _tick(engine, at(11, 59, day=23) + timedelta(seconds=58))
    assert engine.hold.chapter_end == {"until": None, "by": at(12, 0, day=23).isoformat()}
    _freeze(engine, at(12, 0, day=23) + timedelta(seconds=3))
    engine.hold.begin("The lights were changed by hand")
    assert engine.hold.until == at(18, 0, day=23).isoformat()


async def test_a_hold_the_tick_begins_as_an_end_passes_is_announced_as_after_it(engine, fake_ha):
    """Run only when occupied: the building is empty under Day (ending 12:00) and a light is switched on; the tick that
    finds it is the first after the end. The hold it begins is announced until the next chapter, not until 12:00."""
    from cadence.models import PresenceConfig

    _presence_setup(engine, fake_ha, at(9, 0))  # empty: the off scene's LED on, nobody on the sensor
    chapters = [_ch("day", clock("08:00"), end=clock("12:00")), _ch("evening", clock("18:00"), "evening_dark")]
    t = Template(id="standard_day", name="Ends", chapters=chapters)
    t.presence = PresenceConfig(**_block())
    engine.store.put(KIND_TEMPLATE, "standard_day", t.model_dump())
    await _tick(engine, at(9, 0))
    await _tick(engine, at(11, 59) + timedelta(seconds=58))
    assert engine.only_occupied.record.state == "empty" and engine.hold.chapter_end == {"until": at(12, 0).isoformat()}
    fake_ha.set(OFF_LED, "off")  # someone switched a light on
    await _tick(engine, at(12, 0) + timedelta(seconds=5))
    assert engine.hold.active and engine.hold.until == at(18, 0).isoformat()
    assert not _logged(engine, "holding until 12:00")
    # A waiting end that comes on the very tick that begins the hold: not "until the chapter ends", for it has ended.
    engine.hold.release()
    await _tick(engine, at(19, 0))
    fake_ha.set(OFF_LED, "on")
    fake_ha.set("binary_sensor.door", "on")
    door = ChapterStart(kind="sensor", entity_id="binary_sensor.door", to_state="off")
    chapters = [_ch("day", clock("08:00"), end=door), _ch("evening", clock("18:00"), "evening_dark")]
    engine.store.put(KIND_TEMPLATE, "standard_day", t.model_copy(update={"chapters": chapters}).model_dump())
    for when in (at(9, 0, day=23), at(9, 15, day=23)):
        await _tick(engine, when)
    assert _chapter(engine) == "day" and engine.only_occupied.record.state == "empty" and engine.hold.chapter_end == {"until": None}
    fake_ha.set("binary_sensor.door", "off")  # the end comes
    fake_ha.set(OFF_LED, "off")  # and a light is switched on
    await _tick(engine, at(9, 20, day=23))
    assert _chapter(engine) is None and engine.hold.active
    assert engine.hold.until == at(18, 0, day=23).isoformat() and not _logged(engine, "holding until the chapter ends")


async def test_a_hold_ends_by_the_hard_start_of_a_next_chapter_waiting_for_its_condition(engine, fake_ha):
    """Lunch is armed from 10:00 and starts at 11:00 whatever happens; Day ends at 12:00. A hold begun at 10:30 is
    announced until 11:00, by when Lunch has started, at the latest."""
    _configure(engine, fake_ha)
    fake_ha.set("binary_sensor.door", "off")
    lunch = _ch("lunch", ChapterStart(kind="sensor", entity_id="binary_sensor.door", earliest="10:00", latest="11:00"), "day_cloudy")
    await _hold_under(engine, at(10, 25), _ch("day", clock("08:00"), end=clock("12:00")), lunch, _ch("evening", clock("18:00"), "evening_dark"))
    assert engine.hold.until == at(11, 0).isoformat()
    assert _logged(engine, "The lights were changed by hand: holding until 11:00")


async def test_a_hold_names_the_end_while_the_chapters_own_hold_can_keep_an_armed_next_back(engine, fake_ha):
    """The same, but Day's own chapter hold keeps the next chapter waiting while the lounge is on: Lunch's hard start
    (11:00) does not bound it, for Day's hold can keep Lunch back past it. The hold begun at 10:30 is announced until the
    end, 12:00, and it is the end that releases it."""
    _configure(engine, fake_ha)
    fake_ha.set("binary_sensor.door", "off")
    fake_ha.set("binary_sensor.lounge", "on")
    lunch = _ch("lunch", ChapterStart(kind="sensor", entity_id="binary_sensor.door", earliest="10:00", latest="11:00"), "day_cloudy")
    day = _ch("day", clock("08:00"), end=clock("12:00"), hold=ChapterHold(entity_id="binary_sensor.lounge"))
    await _hold_under(engine, at(10, 25), day, lunch, _ch("evening", clock("18:00"), "evening_dark"))
    assert engine.hold.until == at(12, 0).isoformat()
    assert _logged(engine, "The lights were changed by hand: holding until 12:00")
    for when in (at(11, 0), at(11, 30)):
        await _tick(engine, when)
        assert _chapter(engine) == "day" and engine.last_status.chapter_hold and engine.hold.active, when
    await _tick(engine, at(12, 1))
    assert not engine.hold.active


async def test_a_hold_with_no_end_in_sight_is_announced_as_before(engine, fake_ha):
    """A day whose chapters have no ends: "until HH:MM" of the next start, and "until the next chapter" when that is not
    known, exactly as before."""
    _configure(engine, fake_ha)
    await _hold_under(engine, at(9, 0), _ch("day", clock("08:00")), _ch("evening", clock("18:00"), "evening_dark"))
    assert engine.hold.until == at(18, 0).isoformat() and engine.hold.chapter_end is None
    engine.store.put(KIND_PLAN, "2026-09-23", DayPlan(date="2026-09-23", chapters=[]).model_dump())
    await _hold_under(engine, at(9, 0), _ch("day", clock("08:00")))
    assert engine.hold.until is None
    assert _logged(engine, "The lights were changed by hand: holding until the next chapter")


async def test_the_carry_over_on_the_tick_a_carried_holder_ends_is_the_next_ticks(engine, fake_ha):
    """Yesterday's Late holds this morning's first chapter back and ends when the door goes off: on that tick the day is
    worked out again with the end in place, and the carry-over it shows is the one the next tick works out."""
    _configure(engine, fake_ha)
    fake_ha.set("binary_sensor.lounge", "on")
    fake_ha.set("binary_sensor.door", "on")
    late = _ch("late", clock("23:00"), "evening_dark", hold=ChapterHold(entity_id="binary_sensor.lounge", latest="09:00"))
    late.end = ChapterStart(kind="sensor", entity_id="binary_sensor.door", to_state="off")
    _template(engine, _ch("early", clock("05:00"), "day_cloudy"), _ch("morning", clock("07:00"), "day_sunny"), late)
    await _tick(engine, at(23, 30))
    await _tick(engine, at(5, 30, day=23))
    assert _chapter(engine) == "late" and engine.last_status.chapter_hold  # Early waits on the lounge
    fake_ha.set("binary_sensor.door", "off")
    assert CLOUDY in await _tick(engine, at(6, 0, day=23))
    assert _chapter(engine) == "early"
    on_the_tick = engine.last_status.carry_over
    await _tick(engine, at(6, 1, day=23))
    assert on_the_tick == engine.last_status.carry_over
    assert on_the_tick.until == at(6, 0, day=23).isoformat()


async def test_an_end_ends_the_chapters_own_hold(engine, fake_ha):
    _configure(engine, fake_ha)
    fake_ha.set("binary_sensor.lounge", "on")
    hold = ChapterHold(entity_id="binary_sensor.lounge", latest="01:30")
    _template(
        engine,
        _ch("morning", clock("07:00"), "day_sunny"),
        _ch("late", clock("20:00"), "evening_dark", hold=hold, end=clock("23:00")),
        _ch("wind", clock("22:00"), "day_cloudy"),
    )
    await _tick(engine, at(22, 30))
    assert _chapter(engine) == "late" and engine.last_status.chapter_hold  # Wind down waits on the lounge
    calls = await _tick(engine, at(23, 5))
    assert _chapter(engine) == "wind"
    assert engine.last_status.chapter["start"] == at(23, 0).isoformat()  # it starts at the end
    assert CLOUDY in calls
    assert engine.last_status.chapter_hold is None
    assert [e["why"] for e in _journal(engine, "chapter_hold_released")] == ["hard_end"]


async def test_a_waiting_end_ends_the_chapters_own_hold_on_the_same_tick(engine, fake_ha):
    _configure(engine, fake_ha)
    fake_ha.set("binary_sensor.lounge", "on")
    fake_ha.set("binary_sensor.door", "on")
    hold = ChapterHold(entity_id="binary_sensor.lounge", latest="01:30")
    door = ChapterStart(kind="sensor", entity_id="binary_sensor.door", to_state="off")
    _template(
        engine,
        _ch("morning", clock("07:00"), "day_sunny"),
        _ch("late", clock("20:00"), "evening_dark", hold=hold, end=door),
        _ch("wind", clock("22:00"), "day_cloudy"),
    )
    await _tick(engine, at(22, 30))
    assert _chapter(engine) == "late"
    fake_ha.set("binary_sensor.door", "off")
    assert await _tick(engine, at(22, 40)) == [CLOUDY]  # the chapter kept waiting, on the tick the end came
    assert _chapter(engine) == "wind" and engine.last_status.chapter["start"] == at(22, 40).isoformat()
    assert engine.remembered.ended == {f"{D}|late": at(22, 40).isoformat()}
    assert engine.last_status.chapter_hold is None
    assert next(r for r in engine.last_status.timeline if r.chapter_id == "wind").held_by is None
    assert [e["why"] for e in _journal(engine, "chapter_hold_released")] == ["hard_end"]
    assert await _tick(engine, at(22, 41)) == []


async def test_a_waiting_end_on_a_holder_sends_nothing_of_the_ended_chapter(engine, fake_ha):
    """A motion end with looks that follow motion: the chapter's quiet look is the one its conditions pick exactly when
    the end comes. It must not be sent on the way to the chapter the hold kept waiting."""
    _configure(engine, fake_ha)
    fake_ha.set("binary_sensor.lounge", "on")
    fake_ha.set("binary_sensor.hall", "on")
    hold = ChapterHold(entity_id="binary_sensor.lounge", latest="01:30")
    motion = [
        Variant(key="busy", label="Busy", when=VariantCondition(motion=True), scene_ids=["evening_dark"]),
        Variant(key="quiet", label="Quiet", scene_ids=["day_sunny"]),
    ]
    quiet = ChapterStart(kind="motion", earliest="22:00")
    late = _ch("late", clock("20:00"), hold=hold, end=quiet, variants=motion, motion_entity="binary_sensor.hall", motion_hold_minutes=0)
    _template(engine, _ch("morning", clock("07:00"), "day_sunny"), late, _ch("wind", clock("22:00"), "day_cloudy"))
    assert EVENING in await _tick(engine, at(22, 30))
    assert _chapter(engine) == "late"
    fake_ha.set("binary_sensor.hall", "off")
    calls = await _tick(engine, at(22, 40))
    assert SUNNY not in calls  # the ended chapter's quiet look
    assert calls == [CLOUDY] and _chapter(engine) == "wind"
    assert SUNNY not in await _tick(engine, at(22, 41))


# ----------------------------------------------------------------------------------------------- elsewhere


async def test_a_day_with_its_own_chapters_can_end_them(engine, fake_ha):
    _configure(engine, fake_ha)
    own = [_ch("own_day", clock("08:00"), end=clock("10:00")), _ch("own_evening", clock("18:00"), "evening_dark")]
    engine.store.put(KIND_PLAN, D, DayPlan(date=D, chapters=own).model_dump())
    assert SUNNY in await _tick(engine, at(9, 0))
    assert _chapter(engine) == "own_day"
    assert await _tick(engine, at(10, 5)) == []
    assert engine.last_status.chapter is None
    assert EVENING in await _tick(engine, at(18, 0))


async def test_the_timeline_rows_carry_their_ends(engine, fake_ha):
    _configure(engine, fake_ha)
    fake_ha.set("binary_sensor.door", "on")
    door = ChapterStart(kind="sensor", entity_id="binary_sensor.door", to_state="off", earliest="21:00", latest="23:00")
    _template(engine, _ch("day", clock("08:00"), end=clock("12:00")), _ch("evening", clock("18:00"), "evening_dark", end=door))
    await _tick(engine, at(19, 0))
    rows = {r.chapter_id: r for r in engine.last_status.timeline}
    assert (rows["day"].end, rows["day"].end_pending, rows["day"].end_latest, rows["day"].end_kind) == (at(12, 0).isoformat(), False, None, "clock")
    ev = rows["evening"]
    assert (ev.end, ev.end_pending, ev.end_latest, ev.end_kind) == (None, True, at(23, 0).isoformat(), "sensor")
    fake_ha.set("binary_sensor.door", "off")
    await _tick(engine, at(21, 30))
    ev = next(r for r in engine.last_status.timeline if r.chapter_id == "evening")
    assert (ev.end, ev.end_pending, ev.end_latest, ev.end_kind) == (at(21, 30).isoformat(), False, at(23, 0).isoformat(), "sensor")


async def test_an_end_is_the_storylines_own(engine, store, fake_ha, tmp_path):
    """Two storylines, each with a chapter `night`: the main one's ends on the door, the other's has no end."""
    _configure(engine, fake_ha)
    fake_ha.set("binary_sensor.door", "on")
    door = ChapterStart(kind="sensor", entity_id="binary_sensor.door", to_state="off")
    _template(engine, _ch("night", clock("00:00"), end=door), _ch("evening", clock("18:00"), "evening_dark"))
    ext = _storyline(store, fake_ha, tmp_path)
    for eng in (engine, ext):
        await _tick(eng, at(9, 0))
    fake_ha.set("binary_sensor.door", "off")
    for eng in (engine, ext):
        await _tick(eng, at(9, 15))
    assert engine.last_status.chapter is None and engine.remembered.ended == {f"{D}|night": at(9, 15).isoformat()}
    assert _chapter(ext) == "night" and ext.remembered.ended == {}
    assert "ended" not in ext.store.get(KIND_RUNTIME, "state")
    await ext.stop()
    ext = _storyline(store, fake_ha, tmp_path)  # a restart of the other storyline
    await _tick(ext, at(9, 30))
    assert _chapter(ext) == "night"


async def test_yesterdays_end_counts_when_today_has_none(engine, fake_ha):
    _configure(engine, fake_ha)
    _late_end(engine, clock("00:30"))
    tomorrow = "2026-09-23"
    engine.store.put(KIND_PLAN, tomorrow, DayPlan(date=tomorrow, chapters=[_ch("own_morning", clock("07:00"), "day_cloudy")]).model_dump())
    await _tick(engine, at(23, 45))
    assert await _tick(engine, at(1, 0, day=23)) == []
    assert engine.last_status.chapter is None


async def test_an_earliest_at_or_before_the_chapter_is_the_next_morning(engine, fake_ha):
    _configure(engine, fake_ha)
    _asleep(engine)
    fake_ha.set("binary_sensor.asleep", "on")
    _late_end(engine, ChapterStart(kind="asleep", earliest="01:00"))
    await _tick(engine, at(23, 45))
    await _tick(engine, at(0, 30, day=23))
    assert _chapter(engine) == "late"
    await _tick(engine, at(1, 5, day=23))
    assert engine.last_status.chapter is None
    assert engine.remembered.ended == {f"{D}|late": at(1, 5, day=23).isoformat()}


async def test_a_hard_end_passed_before_a_late_start_ends_it_as_it_starts(engine, fake_ha):
    _configure(engine, fake_ha)
    _asleep(engine)
    fake_ha.set("binary_sensor.door", "on")
    late = ChapterStart(kind="asleep", earliest="21:00", latest="23:30")
    door = ChapterStart(kind="sensor", entity_id="binary_sensor.door", to_state="off", latest="22:00")
    _template(engine, _ch("morning", clock("07:00"), "day_cloudy"), _ch("late", late, "evening_dark", end=door))
    await _tick(engine, at(23, 35))
    assert engine.last_status.chapter is None
    assert engine.remembered.ended == {f"{D}|late": at(23, 30).isoformat()}  # not before it began


async def test_an_end_keeps_a_hold_before_home_assistant_has_said_where_the_building_is(engine, fake_ha):
    """On a first start the clock is UTC until Home Assistant connects: a chapter boundary releases no hold then."""
    _configure(engine, fake_ha)
    _template(engine, _ch("day", clock("08:00"), end=clock("12:00")), _ch("evening", clock("18:00"), "evening_dark"))
    await _tick(engine, at(9, 0))
    _freeze(engine, at(9, 30))
    engine.hold.begin("The lights were changed by hand")
    engine.place.where = None
    await _tick(engine, at(12, 5))
    assert engine.last_status.chapter is None and engine.hold.active


async def first_start(store, fake_ha, tmp_path, build) -> Engine:
    """An engine on its first start (a new install, a new storyline: no runtime record, so no place saved), before Home
    Assistant has answered: its clock reads UTC. `build(engine)` sets the storyline up first, on an engine that ran."""
    load_seed(store, "starter")
    setup = make_engine(store, fake_ha, tmp_path)
    _configure(setup, fake_ha)
    fake_ha.set("binary_sensor.asleep", "off")
    _asleep(setup)
    build(setup)
    await setup.stop()
    store.put(KIND_RUNTIME, "state", {})
    eng = make_engine(store, fake_ha, tmp_path, connect=False)
    fake_ha.connected.clear()
    assert eng.place.where is None
    return eng


def utc(when: datetime) -> datetime:
    """`when` in the building, as the clock reads it before Home Assistant has said where the building is."""
    return when.astimezone(ZoneInfo("UTC"))


async def test_a_first_tick_on_utc_judges_no_waiting_end(store, fake_ha, tmp_path):
    """At 18:00 in the building the UTC clock reads 01:00 the next day, past the evening's hard end. No end is armed, judged
    or recorded on that tick: once Home Assistant has said where the building is, the evening starts and its look is sent."""
    end = ChapterStart(kind="asleep", earliest="21:00", latest="01:00")
    eng = await first_start(
        store, fake_ha, tmp_path, lambda e: _template(e, _ch("morning", clock("07:00")), _ch("evening", clock("18:30"), "evening_dark", end=end))
    )
    _freeze(eng, utc(at(18, 0)))
    await eng.tick()
    assert eng.remembered.ended == {} and not _logged(eng, "ended")
    assert "ended" not in (store.get(KIND_RUNTIME, "state") or {})  # nothing saved for the restart to replay
    fake_ha.connected.set()
    eng.on_connection(True)
    assert EVENING in await _tick(eng, at(18, 35))
    assert _chapter(eng) == "evening" and eng.remembered.ended == {}
    await eng.stop()


async def test_a_first_tick_on_utc_does_not_end_a_chapter_hold_at_the_chapters_end(store, fake_ha, tmp_path):
    """Day (08:00 to 17:00) holds while the lounge is on, and Evening is due at 16:00. At 10:00 in the building the UTC clock
    reads 17:00, past Day's end. On that tick Day's end does not end its hold: nothing is written, saved or said. Once Home
    Assistant has said where the building is, Day holds Evening back while the lounge is on, until Day ends at 17:00."""
    hold = ChapterHold(entity_id="binary_sensor.lounge")
    fake_ha.set("binary_sensor.lounge", "on")
    eng = await first_start(
        store,
        fake_ha,
        tmp_path,
        lambda e: _template(e, _ch("day", clock("08:00"), end=clock("17:00"), hold=hold), _ch("evening", clock("16:00"), "evening_dark")),
    )
    _freeze(eng, utc(at(10, 0)))
    await eng.tick()
    assert eng.remembered.released == {} and not _logged(eng, "hold ended with the chapter")
    assert not (store.get(KIND_RUNTIME, "state") or {}).get("released")
    fake_ha.connected.set()
    eng.on_connection(True)
    await _tick(eng, at(10, 5))
    assert _chapter(eng) == "day"
    assert EVENING not in await _tick(eng, at(16, 5))
    assert _chapter(eng) == "day" and eng.last_status.chapter_hold and f"{D}|day" not in eng.remembered.released  # (yesterday's ended)
    assert EVENING in await _tick(eng, at(17, 5))
    assert _chapter(eng) == "evening" and _logged(eng, "'Day' hold ended with the chapter")
    await eng.stop()


def _second_template(engine, day: Chapter) -> None:
    """Template `t2`, chosen by hand for today: a chapter `day` of its own, with the look `day_cloudy`."""
    t2 = Template(id="t2", name="Second", chapters=[day, _ch("evening", clock("18:00"), "evening_dark")])
    engine.store.put(KIND_TEMPLATE, "t2", t2.model_dump())
    engine.store.put(KIND_PLAN, D, DayPlan(date=D, template_id="t2").model_dump())


async def test_an_end_that_came_does_nothing_to_a_chapter_with_no_end(engine, fake_ha):
    """A waiting end came on a chapter `day`; the day then moves to another template whose chapter `day` has no end. That
    one runs: the end remembered for the first is no end of its."""
    _configure(engine, fake_ha)
    fake_ha.set("binary_sensor.door", "on")
    door = ChapterStart(kind="sensor", entity_id="binary_sensor.door", to_state="off")
    _template(engine, _ch("day", clock("08:00"), end=door), _ch("evening", clock("18:00"), "evening_dark"))
    await _tick(engine, at(9, 0))
    fake_ha.set("binary_sensor.door", "off")
    await _tick(engine, at(10, 0))
    assert engine.remembered.ended == {f"{D}|day": at(10, 0).isoformat()}
    _second_template(engine, _ch("day", clock("08:00"), "day_cloudy", variants=[Variant(key="t2", label="T2", scene_ids=["day_cloudy"])]))
    assert CLOUDY in await _tick(engine, at(10, 15))
    assert _chapter(engine) == "day" and engine.look_on.record["variant_key"] == "t2"
    row = next(r for r in engine.last_status.timeline if r.chapter_id == "day")
    assert row.end is None and not row.end_pending


async def test_an_end_that_came_stays_through_a_template_change(engine, fake_ha):
    """The rule: an end that came is the day's, by chapter id, as a start that came is. A chapter with the same id and a
    waiting end on the template the day moves to stays ended that day, even with its sensor back."""
    _configure(engine, fake_ha)
    fake_ha.set("binary_sensor.door", "on")
    door = ChapterStart(kind="sensor", entity_id="binary_sensor.door", to_state="off")
    _template(engine, _ch("day", clock("08:00"), end=door), _ch("evening", clock("18:00"), "evening_dark"))
    await _tick(engine, at(9, 0))
    fake_ha.set("binary_sensor.door", "off")
    await _tick(engine, at(10, 0))
    fake_ha.set("binary_sensor.door", "on")
    _second_template(engine, _ch("day", clock("08:00"), "day_cloudy", end=door))
    assert await _tick(engine, at(10, 15)) == []
    assert engine.last_status.chapter is None
    row = next(r for r in engine.last_status.timeline if r.chapter_id == "day")
    assert row.end == at(10, 0).isoformat() and not row.end_pending


def _holder_then(engine, fake_ha, wind_end: ChapterStart | None, *, late_end: ChapterStart | None = None, wind_hold=None, night=None):
    """Late (20:00) keeps the chapters after it waiting while the lounge is on, and ends when the door goes off (or at
    `late_end`); Wind down (22:00) has an end of its own."""
    _configure(engine, fake_ha)
    fake_ha.set("binary_sensor.lounge", "on")
    fake_ha.set("binary_sensor.door", "on")
    late = _ch("late", clock("20:00"), "evening_dark", hold=ChapterHold(entity_id="binary_sensor.lounge", latest="01:30"))
    late.end = late_end or ChapterStart(kind="sensor", entity_id="binary_sensor.door", to_state="off")
    chapters = [_ch("morning", clock("07:00"), "day_cloudy"), late, _ch("wind", clock("22:00"), "day_cloudy", end=wind_end, hold=wind_hold)]
    _template(engine, *chapters, *([night] if night else []))


WDOOR = ChapterStart(kind="sensor", entity_id="binary_sensor.wdoor", to_state="off")


async def test_the_chapter_a_holder_hands_to_has_its_own_end_judged_on_the_same_tick(engine, fake_ha, store, tmp_path):
    """Wind down's end (no earliest) already holds when Late's end lets it start: on the ordinary path it ends as it starts
    and its look is never sent (see the control below). The same on the tick the holder ends."""
    _holder_then(engine, fake_ha, WDOOR)
    fake_ha.set("binary_sensor.wdoor", "off")
    await _tick(engine, at(22, 30))
    assert _chapter(engine) == "late"
    fake_ha.set("binary_sensor.door", "off")
    assert await _tick(engine, at(22, 40)) == []  # nothing of Wind down's look
    assert engine.last_status.chapter is None
    assert engine.remembered.ended == {f"{D}|late": at(22, 40).isoformat(), f"{D}|wind": at(22, 40).isoformat()}
    await engine.stop()
    again = make_engine(store, fake_ha, tmp_path)  # a restart on the next tick
    fake_ha.set("binary_sensor.door", "on")
    fake_ha.set("binary_sensor.wdoor", "on")
    assert await _tick(again, at(22, 41)) == []
    assert again.last_status.chapter is None


async def test_the_same_chapter_released_by_its_holders_sensor_ends_as_it_starts(engine, fake_ha):
    """The control: the hold let go by its own sensor, the ordinary path."""
    _holder_then(engine, fake_ha, WDOOR)
    fake_ha.set("binary_sensor.wdoor", "off")
    await _tick(engine, at(22, 30))
    fake_ha.set("binary_sensor.lounge", "off")
    assert await _tick(engine, at(22, 40)) == []
    assert engine.last_status.chapter is None
    assert engine.remembered.ended == {f"{D}|wind": at(22, 40).isoformat()}


async def test_a_chain_of_holders_that_end_settles_on_one_tick(engine, fake_ha):
    """Late's end comes at its hard end, 22:30, which lets Wind down start then; Night (22:45) is due, and Wind down's own
    hold keeps it waiting; Wind down's end already holds. On the one tick at 22:50 both end and Night is current."""
    night = _ch("night", clock("22:45"), "day_sunny")
    _holder_then(
        engine,
        fake_ha,
        WDOOR,
        late_end=ChapterStart(kind="sensor", entity_id="binary_sensor.door", to_state="off", latest="22:30"),
        wind_hold=ChapterHold(entity_id="binary_sensor.lounge2", latest="01:30"),
        night=night,
    )
    fake_ha.set("binary_sensor.lounge2", "on")
    fake_ha.set("binary_sensor.wdoor", "off")
    await _tick(engine, at(22, 20))
    assert _chapter(engine) == "late"
    assert await _tick(engine, at(22, 50)) == [SUNNY]  # Night's look only
    assert _chapter(engine) == "night" and engine.last_status.chapter["start"] == at(22, 50).isoformat()
    assert engine.remembered.ended == {f"{D}|late": at(22, 30).isoformat(), f"{D}|wind": at(22, 50).isoformat()}
    assert [e["why"] for e in _journal(engine, "chapter_hold_released")] == ["hard_end", "hard_end"]
    assert await _tick(engine, at(22, 51)) == []


async def test_settling_the_ends_is_bounded(engine, fake_ha, monkeypatch, caplog):
    """Each pass ends a chapter that had not ended, so it cannot go on; were an end ever to come again and again, the
    step stops after one pass per row (and one more) and says so once."""
    _holder_then(engine, fake_ha, None)
    await _tick(engine, at(22, 30))
    monkeypatch.setattr(Ends, "arm", lambda self, *args: True)  # an end that "comes" and is never remembered
    await _tick(engine, at(22, 40))
    said = [r for r in caplog.records if "could not be settled" in r.getMessage()]
    assert len(said) == 1 and "in 4 passes" in said[0].getMessage()  # three rows, plus one
